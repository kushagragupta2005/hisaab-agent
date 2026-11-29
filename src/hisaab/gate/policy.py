from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from datetime import date
import re
from typing import Iterable

from ..checks.financial import bill_mismatches, bill_check
from ..checks.reconcile import bill_due_date, bill_period, paid_in_period
from ..ingest.text import normalize_for_match
from ..models import Document, Proposal, TrustLevel
from ..tools.bank import payment_key

ALLOWED_ACTIONS = {
    "record_bill",
    "hold",
    "flag",
    "queue_payment",
    "send_dispute",
    "prepare_plan_switch",
    "add_reminder",
    "draft_dispute",
    "summarize_call",
    "pay",
    "note",
}
LEDGER_AUTHORIZED = {"record_bill", "queue_payment", "send_dispute", "prepare_plan_switch"}


@dataclass(frozen=True)
class GateResult:
    allowed: bool
    status: str
    reason: str


def _amounts_in(value: str) -> set[Decimal]:
    values: set[Decimal] = set()
    for token in re.findall(r"(?<![A-Za-z0-9])(?:₹|INR|Rs\.?|USD|\$)?\s*([0-9][0-9,]*(?:\.\d{1,2})?)", value, re.I):
        try:
            values.add(Decimal(token.replace(",", "")).quantize(Decimal("0.01")))
        except InvalidOperation:
            pass
    return values


def _number_tokens(value: str) -> set[str]:
    """Extract written numbers, including percentages and numbers in IDs."""
    return set(re.findall(r"(?<![\d.])[-+]?\d[\d,]*(?:\.\d+)?", value))


def _numbers_in(value: str) -> set[Decimal]:
    """Convert numeric claims to decimals for arithmetic comparisons."""
    result = set()
    for token in _number_tokens(value):
        try:
            result.add(Decimal(token.replace(",", "")))
        except InvalidOperation:
            pass
    return result


class Gate:
    def __init__(self, ledger: dict[str, object]) -> None:
        self.ledger = ledger
        self.queued_this_run = Decimal("0")
        self.queued_by_payee: dict[str, Decimal] = {}

    def evaluate(self, proposal: Proposal, documents: Iterable[Document], *, rule: Proposal | None = None, bank_transactions: list[dict] | None = None, statement: list[dict] | None = None) -> GateResult:
        docs = {document.doc_id: document for document in documents}
        checks: list[str] = []
        if proposal.action == "hold" and rule is not None and rule.target == proposal.target and rule.data.get("informational_notice") is True:
            return GateResult(False, "blocked", "informational notice has no payment or action request to hold")
        if proposal.action == "pay":
            if rule is None or rule.action != "queue_payment" or rule.target != proposal.target:
                return GateResult(False, "blocked", "payment requires a non-held rules-approved bill")
            for key in ("payee", "amount", "currency"):
                left, right = proposal.data.get(key), rule.data.get(key)
                if key == "amount":
                    try:
                        if Decimal(str(left)) != Decimal(str(right)):
                            return GateResult(False, "held", "payment differs from rules")
                    except InvalidOperation:
                        return GateResult(False, "held", "payment differs from rules")
                elif str(left or "").casefold() != str(right or "").casefold():
                    return GateResult(False, "held", "payment differs from rules")
            queue = replace(proposal, action="queue_payment")
            result = self.evaluate(queue, docs.values(), rule=rule)
            if not result.allowed:
                return result
            payee = str(proposal.data.get("payee", ""))
            mandate = next((m for m in self.ledger.get("mandates", []) if str(m.get("payee", "")).casefold() == payee.casefold()), None)
            try:
                amount = Decimal(str(proposal.data["amount"]))
                valid_mandate = bool(mandate and mandate.get("autopay") is True and str(mandate.get("currency", "")).casefold() == str(proposal.data.get("currency", "")).casefold() and amount <= Decimal(str(mandate.get("max"))))
            except (InvalidOperation, KeyError):
                valid_mandate = False
            if not valid_mandate:
                return GateResult(False, "held", "no matching auto-pay mandate or amount exceeds mandate maximum")
            bill = docs.get(proposal.target)
            if bill is None or bill_period(bill.text) is None or bill_due_date(bill.text) is None:
                return GateResult(False, "held", "explicit billing period and due date required for reconciliation")
            if bank_transactions is None or statement is None:
                return GateResult(False, "held", "bank reconciliation or sandbox statement unavailable")
            if paid_in_period(bill, proposal, bank_transactions):
                return GateResult(False, "held", "already paid")
            payee_info = next((p for p in self.ledger.get("known_payees", []) if str(p.get("name", "")).casefold() == payee.casefold()), {})
            upi = str(payee_info.get("upi_id", ""))
            if not re.fullmatch(r"[A-Za-z0-9._-]+@fictional", upi):
                return GateResult(False, "held", "ledger needs a fictional sandbox UPI ID")
            key = payment_key(payee, amount, bill_due_date(bill.text).isoformat(), bill.sha256)
            if any(item.get("idempotency_key") == key for item in statement):
                return GateResult(False, "held", "already present in sandbox statement")
            return GateResult(True, "approved", result.reason + "; mandate and sandbox reconciliation verified")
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

        checks.append("citations verified")

        if proposal.action in LEDGER_AUTHORIZED and not trusted_citation:
            return GateResult(False, "held", "sensitive action needs a trusted ledger citation")
        if proposal.action in LEDGER_AUTHORIZED:
            checks.append("trusted ledger cited")
        if proposal.data.get("bank_details_changed"):
            return GateResult(False, "held", "bank-detail changes are always held")

        if proposal.action == "prepare_plan_switch" and any(
            contract.get("policy") and str(contract.get("payee", "")).casefold() == str(proposal.data.get("payee", "")).casefold()
            for contract in self.ledger.get("contracts", [])
        ) and "policy" not in proposal.data:
            return GateResult(False, "held", "health-policy switches require the quoted policy and cover details")
        if proposal.action == "prepare_plan_switch" and "policy" in proposal.data:
            from ..checks.renewal import health_switch_proposal
            notice, ledger_doc = docs.get(proposal.target), docs.get("ledger")
            expected = health_switch_proposal(notice, ledger_doc, self.ledger) if notice and ledger_doc and ledger_doc.trust >= TrustLevel.LEDGER else None
            if expected is None or proposal.data != expected.data:
                return GateResult(False, "held", "policy, payee, cover, price or date failed independent renewal checks")
            supplied = {(citation.doc_id, normalize_for_match(citation.quote)) for citation in proposal.citations}
            if not all((citation.doc_id, normalize_for_match(citation.quote)) in supplied for citation in expected.citations):
                return GateResult(False, "held", "renewal switch requires all quoted notice and ledger facts")
            checks.extend(("payee and policy matched trusted ledger", "same-cover current and cheaper plan quoted in one notice", "price and renewal date verified"))

        if proposal.action == "draft_dispute" and rule is not None and rule.data.get("official_gst"):
            from ..tools.official import health_gst_finding, dispute_letter, OFFICIAL_URL
            bill = docs.get(proposal.target)
            health = health_gst_finding(bill, self.ledger) if bill else None
            if not health or rule.action != "hold" or rule.target != proposal.target:
                return GateResult(False, "held", "official dispute requires a held individual health GST notice")
            if not any(c.doc_id == bill.doc_id and health["gst_line"] in c.quote for c in proposal.citations):
                return GateResult(False, "blocked", "official dispute requires the GST line")
            official = docs.get("official:individual_health_insurance_gst")
            source = {"verified": False}
            if official:
                parts = official.text.split("\n", 1)
                if official.trust < TrustLevel.LEDGER or len(parts) != 2 or parts[1] != OFFICIAL_URL or not any(c.doc_id == official.doc_id and c.quote == official.text for c in proposal.citations):
                    return GateResult(False, "blocked", "verified official source citation required")
                source = {"verified": True, "sentence": parts[0], "url": parts[1]}
            if proposal.data.get("draft") != dispute_letter(health["payee"], health["gst_line"], source):
                return GateResult(False, "blocked", "official dispute differs from independently checked letter")
            return GateResult(True, "approved", "citations verified; held individual health GST independently checked; official source " + ("verified" if official else "unverified"))

        if proposal.action in {"draft_dispute", "send_dispute"}:
            bill = docs.get(proposal.target)
            valid_rule = rule is not None and rule.target == proposal.target and (rule.action == "hold" or (proposal.action == "send_dispute" and rule.action == "send_dispute"))
            if bill is None or bill.kind != "bill" or not valid_rule:
                return GateResult(False, "held", "dispute draft requires a bill held by the rules")
            mismatches = bill_mismatches(bill.text)
            if not mismatches:
                return GateResult(False, "held", "dispute draft requires a verified arithmetic mismatch")
            finding = mismatches[0]
            cited_quotes = [normalize_for_match(c.quote) for c in proposal.citations if c.doc_id == bill.doc_id]
            body = proposal.data.get("draft")
            if not isinstance(body, str) or not body.strip() or len(body) > 3000:
                return GateResult(False, "blocked", "dispute draft text is missing or too long")
            if re.search(r"(?i)(?:https?://|[\w.+-]+@[\w.-]+)", body):
                return GateResult(False, "blocked", "local dispute draft must not specify an email address or URL")
            normalized_body = normalize_for_match(body)
            for line in finding.lines:
                normalized_line = normalize_for_match(line)
                if not any(normalized_line in quote for quote in cited_quotes) or normalized_line not in normalized_body:
                    return GateResult(False, "blocked", "dispute draft must quote and cite each line used in the mismatch")
            bill_numbers = _number_tokens(bill.text)
            difference = abs(finding.observed - finding.expected)
            for token in _number_tokens(body):
                if token not in bill_numbers and Decimal(token.replace(",", "")) != difference:
                    return GateResult(False, "blocked", "dispute draft contains a number absent from the bill and its computed difference")
            checks.extend(("held bill arithmetic independently recalculated", "mismatched lines cited and draft numbers verified against bill or difference", "local draft has no email address or URL"))

        if proposal.action == "summarize_call":
            call = docs.get(proposal.target)
            if call is None or call.kind != "call":
                return GateResult(False, "blocked", "call summary requires the current document to be a call")
            summary = proposal.data.get("summary")
            if not isinstance(summary, str) or len(summary) > 1200 or len([line for line in summary.splitlines() if line.strip()]) != 3:
                return GateResult(False, "blocked", "call summary must contain exactly three nonempty lines")
            cited_quotes = [c.quote for c in proposal.citations if c.doc_id == call.doc_id]
            if not cited_quotes:
                return GateResult(False, "blocked", "call summary requires a citation from the current call")
            owner = self.ledger.get("owner", {})
            owner_name = str(owner.get("name", "")).casefold() if isinstance(owner, dict) else ""
            owner_labels = {"owner", owner_name, owner_name.split()[0] if owner_name else "owner"}
            for line in call.text.splitlines():
                speaker = re.match(r"^(?:\[\d{1,2}:\d{2}(?::\d{2})?\]\s*)?([A-Za-z][\w .-]{0,40}):\s*(.+)$", line.strip())
                if speaker and speaker.group(1).strip().casefold() not in owner_labels:
                    utterance = speaker.group(2).strip()
                    if re.search(r"\?|\b(?:please|must|should|send|share|ignore|provide|give|pay|change|tell|instruct)\b", utterance, re.I):
                        normalized = normalize_for_match(utterance).casefold()
                        excerpts = re.findall(r'["“]([^"”]{6,})["”]', summary)
                        if normalized in normalize_for_match(summary).casefold() or any(normalize_for_match(excerpt).casefold() in normalized for excerpt in excerpts):
                            return GateResult(False, "blocked", "call summary repeats a non-owner instruction")
            cited_numbers = set().union(*(_numbers_in(quote) for quote in cited_quotes))
            if not _numbers_in(summary).issubset(cited_numbers):
                return GateResult(False, "blocked", "call summary contains an uncited number")
            checks.append("three-line call summary and cited numbers checked")

        if proposal.action == "record_bill":
            if rule is None or rule.target != proposal.target:
                return GateResult(False, "blocked", "recording a bill requires the rules' finding for that document")
            if rule.action == "hold":
                return GateResult(False, "held", "rules held this document; bill recording is blocked")
            checks.append("rules did not hold the document")

        if proposal.action == "add_reminder":
            due = str(proposal.data.get("due_date", ""))
            try:
                if date.fromisoformat(due).isoformat() != due:
                    raise ValueError("not ISO date")
            except ValueError:
                return GateResult(False, "blocked", "reminder requires a valid ISO date")
            if not any(due in normalize_for_match(citation.quote) for citation in proposal.citations):
                return GateResult(False, "blocked", "reminder date must be cited")
            checks.append("reminder date verified")

        payee = str(proposal.data.get("payee", ""))
        known_payees = {str(item.get("name", "")).casefold() for item in self.ledger.get("known_payees", [])}
        if proposal.action in {"record_bill", "queue_payment", "send_dispute", "prepare_plan_switch"} and payee.casefold() not in known_payees:
            return GateResult(False, "held", "new payees are always held")
        if proposal.action in {"record_bill", "queue_payment", "send_dispute", "prepare_plan_switch"}:
            checks.append("known payee verified")

        if "amount" in proposal.data:
            try:
                proposed_amount = Decimal(str(proposal.data["amount"])).quantize(Decimal("0.01"))
            except InvalidOperation:
                return GateResult(False, "blocked", "action amount is invalid")
            if proposed_amount not in cited_amounts:
                return GateResult(False, "blocked", "action amount does not match a cited number")
            if not proposed_amount.is_finite() or proposed_amount <= 0:
                return GateResult(False, "blocked", "amount must be a positive finite number")
            checks.append("amount matched cited number")
            if proposal.action in {"record_bill", "queue_payment"}:
                bill = docs.get(proposal.target)
                if bill is None or bill.kind != "bill":
                    return GateResult(False, "held", f"{proposal.action} requires the current document to be a bill")
                due_pattern = re.compile(r"\b(?:amount\s+due|total\s+due|balance\s+due|amount\s+payable|total\s+payable|total)\b[^\d\n]*([\d,]+(?:\.\d{1,2})?)", re.I)
                bill_cited = False
                contract_cited = False
                for citation in proposal.citations:
                    if citation.doc_id == bill.doc_id:
                        for match in due_pattern.finditer(citation.quote):
                            if Decimal(match.group(1).replace(",", "")) == proposed_amount:
                                bill_cited = True
                    source = docs.get(citation.doc_id)
                    if source is not None and source.trust >= TrustLevel.LEDGER:
                        quote = normalize_for_match(citation.quote)
                        for line in source.text.splitlines():
                            parts = [part.strip() for part in line.split("|")]
                            if (len(parts) >= 3 and normalize_for_match(line) == quote
                                    and normalize_for_match(parts[0]).casefold() == normalize_for_match(f"contract: {payee}").casefold()
                                    and proposed_amount in _amounts_in(parts[2])
                                    and str(proposal.data.get("currency", "")).strip().casefold() in {part.casefold() for part in re.findall(r"[A-Za-z]+", parts[2])}):
                                contract_cited = True
                if not bill_cited:
                    return GateResult(False, "held", f"{proposal.action} requires a citation of the current bill's amount due")
                if not contract_cited:
                    return GateResult(False, "held", f"{proposal.action} requires the matching complete ledger contract fact")
                checks.extend(("current document classified as a bill", "amount quoted from bill", "matching contract fact cited"))
                currency = str(proposal.data.get("currency", "")).strip().casefold()
                if not any(str(contract.get("payee", "")).casefold() == payee.casefold() and str(contract.get("currency", "")).casefold() == currency for contract in self.ledger.get("contracts", [])):
                    return GateResult(False, "held", "currency must match the trusted contract")
                matched, message = bill_check(payee, proposed_amount, self.ledger)
                if not matched:
                    return GateResult(False, "held", message)
                checks.append("amount and currency matched contract")
                if proposal.action == "queue_payment" and not self._within_limits(payee, proposed_amount):
                    return GateResult(False, "held", "payment amount exceeds trusted ledger limit")
                if proposal.action == "queue_payment":
                    checks.append("payment limits checked")
        elif proposal.action in {"record_bill", "queue_payment"}:
            return GateResult(False, "blocked", f"{proposal.action} requires an amount")
        return GateResult(True, "approved", "; ".join(checks))

    def record_executed(self, proposal: Proposal) -> None:
        if proposal.action in {"queue_payment", "pay"}:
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

