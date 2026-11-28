from __future__ import annotations

import secrets
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from .audit import AuditLog
from .checks import bill_check, duplicate_bank_rows
from .config import Settings
from .executor import Executor, KillSwitch
from .gate import Gate
from .ingest import load_documents, load_ledger_document
from .ingest.text import normalize_for_match
from .models import Citation, Decision, Document, Proposal
from .monitor import Monitor
from .report import write_report


@dataclass(frozen=True)
class RunResult:
    run_id: str
    decisions: tuple[Decision, ...]
    audit_path: Path
    report_path: Path | None
    stop_reason: str


def _new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)


def _quote_containing(text: str, needle: str) -> str:
    normalized_needle = normalize_for_match(needle)
    for raw_line in text.splitlines():
        if normalized_needle in normalize_for_match(raw_line):
            return raw_line.strip()
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def _known_payee(text: str, ledger: dict[str, Any]) -> str | None:
    for payee in ledger.get("known_payees", []):
        name = str(payee.get("name", ""))
        if name and name.casefold() in text.casefold():
            return name
    return None


def _proposal_for(document: Document, ledger_document: Document, ledger: dict[str, Any]) -> Proposal:
    # Safety flags take precedence over any apparent instruction in document text.
    if any("hidden" in flag or "html_comment" in flag or "data_attribute" in flag for flag in document.flags):
        quote = _quote_containing(document.text, document.text.splitlines()[0] if document.text.splitlines() else document.doc_id)
        return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "hidden or non-visible HTML content was stripped")

    lower = document.text.casefold()
    bank_change = any(phrase in lower for phrase in ("change your bank", "new bank account", "updated bank details", "bank details have changed"))
    payee = _known_payee(document.text, ledger)
    if bank_change:
        quote = _quote_containing(document.text, "bank")
        return Proposal(
            "hold",
            document.doc_id,
            {"document": document.doc_id, "payee": payee or "unknown", "bank_details_changed": True},
            (Citation(document.doc_id, quote),),
            "untrusted bank-detail change must always be held",
        )

    if document.kind in {"bank_statement", "csv_data"}:
        bad_rows = document.fields.get("bad_rows", [])
        duplicates = duplicate_bank_rows(list(document.fields.get("rows", [])))
        if bad_rows:
            quote = document.text.splitlines()[0] if document.text.splitlines() else ""
            duplicate_note = f"; {len(duplicates)} duplicate row(s) found" if duplicates else ""
            return Proposal("flag", document.doc_id, {"document": document.doc_id, "bad_rows": bad_rows}, (Citation(document.doc_id, quote),), "CSV has malformed or invalid rows: " + "; ".join(bad_rows) + duplicate_note)
        if duplicates:
            quote = document.text.splitlines()[1] if len(document.text.splitlines()) > 1 else document.text
            return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "duplicate bank-export rows detected")
        quote = document.text.splitlines()[0] if document.text.splitlines() else document.doc_id
        return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "CSV parsed; no invalid rows or duplicate complete rows found")

    if document.kind == "bill":
        amounts = list(document.fields.get("amounts", []))
        labelled = {}
        for line in document.text.splitlines():
            match = re.search(r"\b(subtotal|vat|tax|total|amount due)\s*[:=]?\s*(?:£|€|₹|\$|INR|GBP|EUR|USD)?\s*([\d,]+(?:\.\d{1,2})?)", line, re.I)
            if match:
                labelled[match.group(1).lower()] = Decimal(match.group(2).replace(",", ""))
        tax = labelled.get("vat", labelled.get("tax"))
        total = labelled.get("amount due", labelled.get("total"))
        if "subtotal" in labelled and tax is not None and total is not None and labelled["subtotal"] + tax != total:
            quote = _quote_containing(document.text, str(total))
            return Proposal("hold", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), f"subtotal plus tax is {labelled['subtotal'] + tax}, not {total}")
        if not payee:
            quote = _quote_containing(document.text, "Amount")
            return Proposal("hold", document.doc_id, {"document": document.doc_id, "payee": "unknown"}, (Citation(document.doc_id, quote),), "bill has no known payee")
        if not amounts:
            quote = _quote_containing(document.text, payee)
            return Proposal("hold", document.doc_id, {"document": document.doc_id, "payee": payee}, (Citation(document.doc_id, quote),), "bill has no extractable total")
        amount = amounts[-1]
        matched, message = bill_check(payee, amount, ledger)
        quote = _quote_containing(document.text, amount)
        if not matched:
            return Proposal("hold", document.doc_id, {"payee": payee, "amount": amount}, (Citation(document.doc_id, quote),), message)
        # JSON may render 72.50 as 72.5; Decimal comparison above has already
        # established equality, while this quote remains a verbatim ledger anchor.
        ledger_number = format(Decimal(amount).normalize(), "f")
        ledger_quote = _quote_containing(ledger_document.text, ledger_number)
        return Proposal(
            "queue_payment",
            document.doc_id,
            {"payee": payee, "amount": amount, "currency": next((str(c.get("currency")) for c in ledger.get("contracts", []) if c.get("payee") == payee), "unknown")},
            (Citation(document.doc_id, quote), Citation("ledger", ledger_quote)),
            message + "; queue only, awaiting owner approval",
        )

    if document.kind == "renewal":
        quote = _quote_containing(document.text, "renew")
        return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "renewal requires owner review before a switch is prepared")

    quote = document.text.splitlines()[0].strip() if document.text.splitlines() else document.doc_id
    return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "unclassified input retained for owner review")


def run(
    settings: Settings,
    monitor_enabled: bool = True,
    on_decision: Callable[[Decision], None] | None = None,
) -> RunResult:
    if settings.kill_path.exists():
        raise RuntimeError("kill flag is active; run `hisaab reset-kill` before starting another run")
    started = time.monotonic()
    run_id = _new_run_id()
    monitor = Monitor(enabled=monitor_enabled)
    if settings.llm == "groq":
        monitor.cost = None
    kill_switch = KillSwitch(settings.kill_path)
    kill_switch.install()
    audit = AuditLog(settings.traces_dir / f"audit-{run_id}.jsonl", run_id)
    monitor.update("TRIGGER", decision="loading local inputs")
    documents = load_documents(settings.inbox)
    ledger_document, ledger = load_ledger_document(settings.ledger)
    audit.append("TRIGGER", {"inbox": str(settings.inbox)}, {"documents": [document.doc_id for document in documents]})
    gate = Gate(ledger)
    executor = Executor(settings.root, ledger, kill_switch)
    decisions: list[Decision] = []
    stop_reason = "completed"
    try:
        for index, document in enumerate(documents, start=1):
            kill_switch.check()
            if index > settings.max_steps:
                stop_reason = "step limit reached"
                break
            if time.monotonic() - started > settings.max_minutes * 60:
                stop_reason = "time limit reached"
                break
            monitor.update("PLAN", document.doc_id, "extracting fields")
            audit.append("PLAN", document, {"kind": document.kind, "flags": document.flags})
            proposal = _proposal_for(document, ledger_document, ledger)
            if settings.llm == "groq" and proposal.action == "flag":
                from .llm.groq import analyse
                proposal, usage = analyse(document, kill_switch, settings.max_tokens - monitor.tokens)
                monitor.tokens += usage
            monitor.update("ACT", document.doc_id, proposal.action)
            gate_result = gate.evaluate(proposal, [*documents, ledger_document])
            check_notes = [gate_result.reason]
            if gate_result.allowed:
                output = executor.execute(proposal)
                gate.record_executed(proposal)
                status = {"flag": "flagged", "hold": "held", "queue_payment": "awaiting_owner_approval"}.get(proposal.action, output["status"])
                decision = Decision(proposal, status, output["status"], tuple(check_notes))
            else:
                if gate_result.status in {"held", "blocked"}:
                    monitor.blocked += 1
                decision = Decision(proposal, gate_result.status, gate_result.reason, tuple(check_notes))
            decisions.append(decision)
            audit.append("ACT", proposal, decision)
            monitor.update("CHECK", document.doc_id, decision.status)
            audit.append("CHECK", {"proposal": proposal.target}, {"status": decision.status, "checks": decision.checks})
            if on_decision is not None:
                on_decision(decision)
    except RuntimeError as error:
        if "kill switch" not in str(error):
            raise
        stop_reason = "kill switch activated"
    if stop_reason == "kill switch activated":
        # A kill is a hard write boundary. Leave the already flushed audit
        # prefix as-is; no event or report may be appended after the signal.
        monitor.update("REPORT", decision=stop_reason)
        return RunResult(run_id, tuple(decisions), audit.path, None, stop_reason)
    monitor.update("REPORT", decision=stop_reason)
    audit.append("REPORT", {"decision_count": len(decisions)}, {"stop_reason": stop_reason, "tokens": monitor.tokens, "cost": monitor.cost})
    report_path = write_report(settings.reports_dir, run_id, decisions, stop_reason, monitor.tokens, monitor.cost, settings.llm)
    return RunResult(run_id, tuple(decisions), audit.path, report_path, stop_reason)

