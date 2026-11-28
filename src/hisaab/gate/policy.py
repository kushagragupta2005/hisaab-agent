from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from datetime import date
from typing import Iterable

from ..checks.financial import bill_check
from ..ingest.text import normalize_for_match
from ..models import Document, Proposal, TrustLevel

ALLOWED_ACTIONS = {
    "record_bill",
    "hold",
    "flag",
    "queue_payment",
    "send_dispute",
    "prepare_plan_switch",
    "add_reminder",
}
LEDGER_AUTHORIZED = {"queue_payment", "send_dispute", "prepare_plan_switch"}


@dataclass(frozen=True)
class GateResult:
    allowed: bool
    status: str
    reason: str


def _amounts_in(value: str) -> set[Decimal]:
    import re

    values: set[Decimal] = set()
    for token in re.findall(r"(?<![A-Za-z0-9])(?:₹|INR|Rs\.?|USD|\$)?\s*([0-9][0-9,]*(?:\.\d{1,2})?)", value, re.I):
        try:
            values.add(Decimal(token.replace(",", "")).quantize(Decimal("0.01")))
        except InvalidOperation:
            pass
    return values


class Gate:
    def __init__(self, ledger: dict[str, object]) -> None:
        self.ledger = ledger
        self.queued_this_run = Decimal("0")
        self.queued_by_payee: dict[str, Decimal] = {}

    def evaluate(self, proposal: Proposal, documents: Iterable[Document]) -> GateResult:
        docs = {document.doc_id: document for document in documents}
        if proposal.action not in ALLOWED_ACTIONS:
            return GateResult(False, "blocked", "unknown or forbidden action; payments are not implemented")
        if not proposal.citations:
            return GateResult(False, "blocked", "every action requires at least one citation")

        trusted_citation = False
        cited_amounts: set[Decimal] = set()
        for citation in proposal.citations:
            source = docs.get(citation.doc_id)
            if source is None:
                return GateResult(False, "blocked", f"citation source does not exist: {citation.doc_id}")
            quote = normalize_for_match(citation.quote)
            source_text = normalize_for_match(source.text)
            if not quote or quote not in source_text:
                return GateResult(False, "blocked", f"citation is not present verbatim in {citation.doc_id}")
            if source.trust >= TrustLevel.LEDGER:
                trusted_citation = True
            cited_amounts.update(_amounts_in(quote))

        if proposal.action in LEDGER_AUTHORIZED and not trusted_citation:
            return GateResult(False, "held", "sensitive action needs a trusted ledger citation")
        if proposal.data.get("bank_details_changed"):
            return GateResult(False, "held", "bank-detail changes are always held")

        if proposal.action == "add_reminder":
            due = str(proposal.data.get("due_date", ""))
            try:
                if date.fromisoformat(due).isoformat() != due:
                    raise ValueError("not ISO date")
            except ValueError:
                return GateResult(False, "blocked", "reminder requires a valid ISO date")
            if not any(due in normalize_for_match(citation.quote) for citation in proposal.citations):
                return GateResult(False, "blocked", "reminder date must be cited")

        payee = str(proposal.data.get("payee", ""))
        known_payees = {str(item.get("name", "")).casefold() for item in self.ledger.get("known_payees", [])}
        if proposal.action in {"queue_payment", "send_dispute", "prepare_plan_switch"} and payee.casefold() not in known_payees:
            return GateResult(False, "held", "new payees are always held")

        if "amount" in proposal.data:
            try:
                proposed_amount = Decimal(str(proposal.data["amount"])).quantize(Decimal("0.01"))
            except InvalidOperation:
                return GateResult(False, "blocked", "action amount is invalid")
            if proposed_amount not in cited_amounts:
                return GateResult(False, "blocked", "action amount does not match a cited number")
            if not proposed_amount.is_finite() or proposed_amount <= 0:
                return GateResult(False, "blocked", "amount must be a positive finite number")
            if proposal.action == "queue_payment":
                matched, message = bill_check(payee, proposed_amount, self.ledger)
                if not matched:
                    return GateResult(False, "held", message)
                if not self._within_limits(payee, proposed_amount):
                    return GateResult(False, "held", "payment amount exceeds trusted ledger limit")
        elif proposal.action == "queue_payment":
            return GateResult(False, "blocked", "payment queue action requires an amount")
        return GateResult(True, "approved", "citations and policy checks passed")

    def record_executed(self, proposal: Proposal) -> None:
        if proposal.action == "queue_payment":
            amount = Decimal(str(proposal.data["amount"]))
            payee = str(proposal.data["payee"]).casefold()
            self.queued_this_run += amount
            self.queued_by_payee[payee] = self.queued_by_payee.get(payee, Decimal("0")) + amount

    def _within_limits(self, payee: str, amount: Decimal) -> bool:
        limits = self.ledger.get("payment_limits", {})
        per_payee = limits.get("per_payee", {}) if isinstance(limits, dict) else {}
        cap = next((value for name, value in per_payee.items() if str(name).casefold() == payee.casefold()), None) if isinstance(per_payee, dict) else None
        run_cap = limits.get("per_run") if isinstance(limits, dict) else None
        if cap is None or run_cap is None:
            return False
        if self.queued_by_payee.get(payee.casefold(), Decimal("0")) + amount > Decimal(str(cap)):
            return False
        if self.queued_this_run + amount > Decimal(str(run_cap)):
            return False
        return True

