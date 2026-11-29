"""Pinned-loopback client for fake-money sandbox actions."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
import http.client
import json
import time
from typing import Callable
from ..egress import call_http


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
            def send():
                connection.request(method, path, body=body, headers=request_headers)
                return connection.getresponse()
            response = call_http("http://127.0.0.1", send, self._log)
            data = json.loads(response.read(1024 * 1024))
            if not isinstance(data, dict) or data.get("money") != "FAKE":
                raise SandboxError("endpoint did not identify itself as the fake-money sandbox")
            return response.status, data
        finally:
            connection.close()

    def statement(self, *, quiet: bool = False):
        if not quiet:
            self._log({"operation": "statement", "phase": "attempt"})
        try:
            status, result = self._request("GET", "/statement")
        except (OSError, http.client.HTTPException, ValueError) as error:
            if not quiet:
                self._log({"operation": "statement", "phase": "response", "error": type(error).__name__})
            raise SandboxError("sandbox statement unavailable") from error
        if not quiet:
            self._log({"operation": "statement", "phase": "response", "status": status})
        if status != 200:
            raise SandboxError("sandbox statement unavailable")
        payments = result.get("payments")
        if not isinstance(payments, list) or any(not isinstance(item, dict) for item in payments):
            raise SandboxError("sandbox statement is invalid")
        return payments

    def ensure_root(self, root, *, check_kill: bool = True):
        self._log({"operation": "identity", "phase": "attempt"})
        try:
            status, result = self._request("GET", "/info", check_kill=check_kill)
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._log({"operation": "identity", "phase": "response", "error": type(error).__name__})
            raise SandboxError("local sandbox unavailable") from error
        self._log({"operation": "identity", "phase": "response", "status": status, "result": result})
        expected = hashlib.sha256(str(root.resolve()).encode()).hexdigest()
        if status != 200 or result.get("root_sha256") != expected:
            raise SandboxError("sandbox belongs to a different project root")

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
                    payment = result.get("payment")
                    if not isinstance(payment, dict) or payment.get("idempotency_key") != key or not isinstance(payment.get("id"), str):
                        raise PaymentUnavailable("sandbox payment response is invalid; outcome unknown")
                    return payment
                if status == 409:
                    raise SandboxError("sandbox rejected an idempotency key conflict")
            except (OSError, http.client.HTTPException, ValueError) as error:
                self._log({"operation": "payment", "phase": "response", "attempt": attempt, "error": type(error).__name__})
            if attempt < 3:
                deadline = time.monotonic() + .2 * attempt
                while time.monotonic() < deadline:
                    self.kill_switch.check()
                    time.sleep(min(.05, deadline - time.monotonic()))
        reason = "sandbox outcome unknown after three attempts; keep queued and reconcile"
        try:
            matches = [payment for payment in self.statement() if payment.get("idempotency_key") == key]
            if len(matches) == 1 and matches[0].get("status") == "pending":
                status, _ = self.void(matches[0]["id"])
                if status == 200:
                    reason = "pending sandbox payment voided after three unconfirmed attempts"
        except SandboxError:
            pass
        raise PaymentUnavailable(reason)

    def void(self, payment_id: str):
        # A void is the explicitly authorized safety action after a kill.
        self._log({"operation": "void", "phase": "attempt", "payment_id": payment_id})
        try:
            status, result = self._request("POST", f"/payments/{payment_id}/void", check_kill=False)
            if status == 200 and hasattr(self.kill_switch, "voided_ids"):
                self.kill_switch.voided_ids.update(result.get("voided", []))
            self._log({"operation": "void", "phase": "response", "status": status, "result": result})
            return status, result
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._log({"operation": "void", "phase": "response", "error": type(error).__name__})
            raise SandboxError("could not void pending sandbox payment") from error

    def void_pending(self):
        self._log({"operation": "void_pending", "phase": "attempt"})
        try:
            status, result = self._request("POST", "/payments/void-pending", check_kill=False)
            self._log({"operation": "void_pending", "phase": "response", "status": status, "result": result})
            if status != 200:
                raise SandboxError("sandbox refused pending-payment cleanup")
            if hasattr(self.kill_switch, "voided_ids"):
                self.kill_switch.voided_ids.update(result.get("voided", []))
            return result
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._log({"operation": "void_pending", "phase": "response", "error": type(error).__name__})
            raise SandboxError("could not void pending sandbox payments") from error

    def post_action(self, path: str, payload: dict, *, idempotency_key: str | None = None):
        if path not in {"/mail", "/forms/plan-switch"}:
            raise ValueError("unknown local sandbox action")
        operation = "mail" if path == "/mail" else "plan_switch"
        self._log({"operation": operation, "phase": "attempt"})
        try:
            headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
            status, result = self._request("POST", path, payload, headers)
        except (OSError, http.client.HTTPException, ValueError) as error:
            self._log({"operation": operation, "phase": "response", "error": type(error).__name__})
            raise SandboxError("sandbox action unavailable") from error
        self._log({"operation": operation, "phase": "response", "status": status, "result": result})
        if status not in (200, 201):
            raise SandboxError("sandbox refused the action")
        return result

    def verify(self, payment: dict, *, timeout: float | None = None):
        if timeout is None:
            timeout = max(30.0, float(payment.get("settle_after", 0)) - time.time() + 5)
        deadline = time.monotonic() + timeout
        old_status = None
        while time.monotonic() < deadline:
            try:
                self.kill_switch.check()
            except RuntimeError:
                try:
                    self.void(payment["id"])
                except SandboxError:
                    pass
                raise
            entries = self.statement(quiet=True)
            matches = [p for p in entries if p.get("reference") == payment["reference"]]
            if len(matches) != 1:
                raise SandboxError("statement does not contain exactly one matching payment")
            actual = matches[0]
            if actual.get("status") != old_status:
                self._log({"operation": "payment_status", "payment_id": actual.get("id"), "old_status": old_status, "new_status": actual.get("status")})
                old_status = actual.get("status")
            try:
                amount_matches = Decimal(str(actual.get("amount"))) == Decimal(str(payment["amount"]))
            except (InvalidOperation, ValueError, TypeError) as error:
                raise SandboxError("statement contains an invalid amount") from error
            if (actual.get("idempotency_key") != payment["idempotency_key"] or actual.get("payee_upi") != payment["payee_upi"] or not amount_matches or actual.get("currency") != payment["currency"]):
                raise SandboxError("statement payment details do not match")
            if actual.get("status") == "settled":
                return actual
            if actual.get("status") != "pending":
                raise SandboxError("payment did not settle")
            next_poll = time.monotonic() + 1.0
            while time.monotonic() < next_poll:
                try:
                    self.kill_switch.check()
                except RuntimeError:
                    try:
                        self.void(payment["id"])
                    except SandboxError:
                        pass
                    raise
                time.sleep(min(.05, max(0, next_poll - time.monotonic())))
        raise SandboxError("payment did not settle before verification timeout")
