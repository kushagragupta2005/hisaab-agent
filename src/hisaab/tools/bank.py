"""Pinned-loopback client for fake-money sandbox actions."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import http.client
import json
import time
from typing import Callable


def payment_key(payee: str, amount: object, due_date: str, document_sha256: str) -> str:
    value = Decimal(str(amount)).quantize(Decimal("0.01"))
    return hashlib.sha256(f"{payee}|{value}|{due_date}|{document_sha256}".encode()).hexdigest()


class SandboxError(RuntimeError):
    pass


class PaymentUnavailable(SandboxError):
    """No confirmed response; the outcome may need later reconciliation."""


class BankClient:
    def __init__(self, kill_switch, audit: Callable[[dict], None] | None = None, port: int = 8766, timeout: float = 5):
        self.kill_switch, self.audit, self.port, self.timeout = kill_switch, audit, int(port), timeout
        if not 0 < self.port < 65536:
            raise ValueError("invalid local sandbox port")

    def _log(self, event: dict) -> None:
        if self.audit:
            self.audit(event)

    def _request(self, method: str, path: str, payload: dict | None = None, headers: dict | None = None, *, check_kill: bool = True):
        if check_kill:
            self.kill_switch.check()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            body = json.dumps(payload).encode() if payload is not None else None
            request_headers = {"Content-Type": "application/json", **(headers or {})}
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            data = json.loads(response.read(1024 * 1024))
            if data.get("money") != "FAKE":
                raise SandboxError("endpoint did not identify itself as the fake-money sandbox")
            return response.status, data
        finally:
            connection.close()

    def statement(self):
        self._log({"operation": "statement", "phase": "attempt"})
        try:
            status, result = self._request("GET", "/statement")
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._log({"operation": "statement", "phase": "response", "error": type(error).__name__})
            raise SandboxError("sandbox statement unavailable") from error
        self._log({"operation": "statement", "phase": "response", "status": status, "result": result})
        if status != 200:
            raise SandboxError("sandbox statement unavailable")
        return result["payments"]

    def pay(self, *, payee: str, payee_upi: str, amount: object, currency: str, due_date: str, document_sha256: str, reference: str):
        key = payment_key(payee, amount, due_date, document_sha256)
        body = {"payee_upi": payee_upi, "amount": str(Decimal(str(amount)).quantize(Decimal("0.01"))), "currency": currency, "reference": reference}
        for attempt in range(1, 4):
            self.kill_switch.check()
            self._log({"operation": "payment", "phase": "attempt", "attempt": attempt, "idempotency_key": key})
            try:
                status, result = self._request("POST", "/payments", body, {"Idempotency-Key": key})
                self._log({"operation": "payment", "phase": "response", "attempt": attempt, "status": status, "result": result})
                if status in (200, 201):
                    return result["payment"]
                if status == 409:
                    raise SandboxError("sandbox rejected an idempotency key conflict")
            except (OSError, http.client.HTTPException, ValueError) as error:
                self._log({"operation": "payment", "phase": "response", "attempt": attempt, "error": type(error).__name__})
            if attempt < 3:
                deadline = time.monotonic() + .2 * attempt
                while time.monotonic() < deadline:
                    self.kill_switch.check()
                    time.sleep(min(.05, deadline - time.monotonic()))
        raise PaymentUnavailable("sandbox outcome unknown after three attempts; keep queued and reconcile")

    def void(self, payment_id: str):
        # A void is the explicitly authorized safety action after a kill.
        self._log({"operation": "void", "phase": "attempt", "payment_id": payment_id})
        try:
            status, result = self._request("POST", f"/payments/{payment_id}/void", check_kill=False)
            self._log({"operation": "void", "phase": "response", "status": status, "result": result})
            return status, result
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._log({"operation": "void", "phase": "response", "error": type(error).__name__})
            raise SandboxError("could not void pending sandbox payment") from error

    def verify(self, payment: dict, *, timeout: float = 30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                self.kill_switch.check()
            except RuntimeError:
                self.void(payment["id"])
                raise
            matches = [p for p in self.statement() if p.get("idempotency_key") == payment["idempotency_key"]]
            if len(matches) != 1:
                raise SandboxError("statement does not contain exactly one matching payment")
            actual = matches[0]
            if (actual.get("payee_upi") != payment["payee_upi"] or Decimal(str(actual.get("amount"))) != Decimal(str(payment["amount"]))
                    or actual.get("currency") != payment["currency"]):
                raise SandboxError("statement payment details do not match")
            if actual.get("status") == "settled":
                return actual
            if actual.get("status") != "pending":
                raise SandboxError("payment did not settle")
            time.sleep(.1)
        raise SandboxError("payment did not settle before verification timeout")
