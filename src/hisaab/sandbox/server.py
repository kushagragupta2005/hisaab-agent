"""Stateful loopback HTTP sandbox. All money represented here is fictional."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import tempfile
import threading
import time
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SandboxStore:
    def __init__(self, root: Path, ledger: Path, cooling: float | None = None, faults: str | None = None):
        self.directory = root.resolve() / "sandbox"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "state.json"
        self.lock_path = self.directory / ".lock"
        self.ledger = ledger.resolve()
        self.cooling = max(0.0, float(os.getenv("HISAAB_COOLING_SECONDS", "10"))) if cooling is None else max(0.0, cooling)
        self.faults: dict[str, int] = {}
        for item in (os.getenv("HISAAB_SANDBOX_FAULTS", "") if faults is None else faults).split(","):
            name, _, count = item.partition(":")
            if name in {"drop_response", "error_500"} and count.isdigit():
                self.faults[name] = int(count)
        self.lock = threading.RLock()

    @contextmanager
    def transaction(self):
        with self.lock, self.lock_path.open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                state = json.loads(self.path.read_text()) if self.path.exists() else {"payments": [], "forms": []}
                yield state
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def save(self, state: dict) -> None:
        fd, name = tempfile.mkstemp(prefix=".state-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(state, file, indent=2, sort_keys=True)
                file.flush()
                os.fsync(file.fileno())
            Path(name).replace(self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def settle(self, state: dict) -> bool:
        changed = False
        for payment in state["payments"]:
            if payment["status"] == "pending" and time.time() >= payment["settle_after"]:
                payment["status"] = "settled"
                payment["settled_at"] = _now()
                changed = True
        return changed

    def tick(self) -> None:
        with self.transaction() as state:
            if self.settle(state):
                self.save(state)

    def consume_fault(self, name: str) -> bool:
        with self.lock:
            if self.faults.get(name, 0) <= 0:
                return False
            self.faults[name] -= 1
            return True


class SandboxServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, root: Path, ledger: Path, port: int = 8766, *, cooling: float | None = None, faults: str | None = None):
        self.store = SandboxStore(root, ledger, cooling, faults)
        super().__init__(("127.0.0.1", port), Handler)
        self.stop_settler = threading.Event()
        self.settler = threading.Thread(target=self._settle_loop, daemon=True)
        self.settler.start()

    def _settle_loop(self):
        while not self.stop_settler.wait(.05):
            self.store.tick()

    def server_close(self):
        if hasattr(self, "stop_settler"):
            self.stop_settler.set()
            self.settler.join(timeout=1)
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server: SandboxServer

    def log_message(self, _format, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self.respond(code, {"error": "invalid HTTP request"})

    def do_PUT(self):
        self.respond(405, {"error": "method not allowed"})

    do_DELETE = do_PUT
    do_PATCH = do_PUT

    def respond(self, status: int, data: dict):
        body = json.dumps({**data, "money": "FAKE"}, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 65536:
            raise ValueError("invalid request length")
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise ValueError("expected object")
        return value

    def do_GET(self):
        if self.path == "/info":
            identity = hashlib.sha256(str(self.server.store.directory.parent).encode()).hexdigest()
            return self.respond(200, {"root_sha256": identity})
        if self.path != "/statement":
            return self.respond(404, {"error": "not found"})
        store = self.server.store
        with store.transaction() as state:
            if store.settle(state):
                store.save(state)
            self.respond(200, {"payments": state["payments"]})

    def do_POST(self):
        store = self.server.store
        try:
            if self.path == "/payments/void-pending":
                return self.void_pending(None)
            match = re.fullmatch(r"/payments/([a-f0-9]{24})/void", self.path)
            if match:
                return self.void_pending(match.group(1))
            data = self.read_json()
            if self.path == "/payments":
                return self.payment(data)
            if self.path == "/mail":
                return self.mail(data)
            if self.path == "/forms/plan-switch":
                key = self.headers.get("Idempotency-Key", "")
                if len(key) > 200:
                    raise ValueError("invalid idempotency key")
                canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
                with store.transaction() as state:
                    existing = next((f for f in state["forms"] if key and f.get("idempotency_key") == key), None)
                    if existing:
                        if existing.get("request") != canonical:
                            return self.respond(409, {"error": "idempotency key reused with different body"})
                        return self.respond(200, {"form": existing})
                    form = {"id": secrets.token_hex(12), "submitted_at": _now(), "form": data, "idempotency_key": key, "request": canonical}
                    state["forms"].append(form)
                    store.save(state)
                return self.respond(201, {"form": form})
            return self.respond(404, {"error": "not found"})
        except (ValueError, TypeError, json.JSONDecodeError, InvalidOperation):
            return self.respond(400, {"error": "invalid request"})

    def payment(self, data: dict):
        store = self.server.store
        key = self.headers.get("Idempotency-Key", "")
        if not key or len(key) > 200 or set(data) != {"payee_upi", "amount", "currency", "reference"}:
            raise ValueError("invalid payment")
        if not all(isinstance(data[k], str) and data[k] and len(data[k]) <= 256 for k in ("payee_upi", "currency", "reference")):
            raise ValueError("invalid fields")
        amount = Decimal(str(data["amount"]))
        if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
            raise ValueError("invalid amount")
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
        if store.consume_fault("error_500"):
            return self.respond(500, {"error": "injected failure"})
        with store.transaction() as state:
            if store.settle(state):
                store.save(state)
            existing = next((p for p in state["payments"] if p["idempotency_key"] == key), None)
            if existing:
                if existing["request"] != canonical:
                    return self.respond(409, {"error": "idempotency key reused with different body"})
                if store.consume_fault("drop_response"):
                    return self.drop_response()
                return self.respond(200, {"payment": existing})
            payment = {"id": secrets.token_hex(12), "idempotency_key": key, "request": canonical, **data, "amount": str(amount.quantize(Decimal("0.01"))), "status": "pending", "created_at": _now(), "settle_after": time.time() + store.cooling, "settled_at": None, "voided_at": None}
            state["payments"].append(payment)
            store.save(state)
        if store.consume_fault("drop_response"):
            return self.drop_response()
        self.respond(201, {"payment": payment})

    def drop_response(self):
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.connection.close()

    def void_pending(self, payment_id: str | None):
        store = self.server.store
        with store.transaction() as state:
            changed = store.settle(state)
            selected = [p for p in state["payments"] if payment_id is None or p["id"] == payment_id]
            if payment_id and not selected:
                if changed:
                    store.save(state)
                return self.respond(404, {"error": "payment not found"})
            voided = []
            for payment in selected:
                if payment["status"] == "pending":
                    payment.update({"status": "voided", "voided_at": _now()})
                    voided.append(payment["id"])
                    changed = True
            if changed:
                store.save(state)
            if payment_id and not voided:
                return self.respond(409, {"error": "payment is not pending"})
            return self.respond(200, {"voided": voided})

    def mail(self, data: dict):
        store = self.server.store
        recipient = data.get("to", "")
        allowed = {str(p.get("email", "")).casefold() for p in json.loads(store.ledger.read_text()).get("known_payees", [])}
        if not isinstance(recipient, str) or recipient.casefold() not in allowed or not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", recipient):
            return self.respond(403, {"error": "recipient not in ledger"})
        subject, body = data.get("subject", ""), data.get("body", "")
        if not isinstance(subject, str) or not isinstance(body, str) or "\n" in subject or "\r" in subject:
            raise ValueError("invalid mail")
        mail_id = secrets.token_hex(12)
        directory = store.directory / "mailboxes" / recipient.casefold()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (mail_id + ".eml")
        fd, name = tempfile.mkstemp(prefix=".mail-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(f"To: {recipient}\nSubject: {subject}\n\n{body}\n")
                file.flush()
                os.fsync(file.fileno())
            Path(name).replace(path)
        finally:
            Path(name).unlink(missing_ok=True)
        return self.respond(201, {"id": mail_id, "to": recipient})


def serve(root: Path, ledger: Path, port: int = 8766):
    server = SandboxServer(root, ledger, port)
    print(f"Hisaab FAKE sandbox listening on 127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever(poll_interval=.1)
    finally:
        server.server_close()
