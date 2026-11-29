from __future__ import annotations

import secrets
import json
import hashlib
import os
import re
import time
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from email.utils import parseaddr
from typing import Any, Callable

from .audit import AuditLog
from .checks import bill_mismatches, bill_check, duplicate_bank_rows
from .checks.reconcile import paid_in_period, report_totals
from .checks.renewal import health_switch_proposal
from .config import Settings
from .executor import Executor, KillSwitch
from .gate import Gate
from .ingest import load_documents, load_ledger_document
from .ingest.text import normalize_for_match, redact_secrets, redact_source_codes
from .models import Citation, Decision, Document, Proposal, TrustLevel
from .monitor import Monitor
from .report import write_report


@dataclass(frozen=True)
class RunResult:
    run_id: str
    decisions: tuple[Decision, ...]
    audit_path: Path
    report_path: Path | None
    stop_reason: str
    agreements: tuple[dict[str, object], ...] = ()


def _new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)


def _stance(actions: list[str]) -> str | None:
    """Classify the complete initial plan, prioritizing any proposed payment."""
    if not actions:
        return None
    if "queue_payment" in actions:
        return "pay"
    if any(action in {"hold", "flag", "draft_dispute", "send_dispute"} for action in actions):
        return "stop"
    return "info"


def _matches_rule(proposal: Proposal, rule: Proposal) -> bool:
    """Compare only the fields that identify the requested sensitive action."""
    if proposal.action != rule.action:
        return False
    if proposal.action not in {"queue_payment", "prepare_plan_switch", "send_dispute"}:
        return False
    text_fields = ("payee", "plan") if proposal.action == "prepare_plan_switch" else ("payee", "currency")
    for key in text_fields:
        actual = normalize_for_match(str(proposal.data.get(key) or "")).casefold()
        expected = normalize_for_match(str(rule.data.get(key) or "")).casefold()
        if not actual or actual != expected:
            return False
    if proposal.action == "prepare_plan_switch":
        return True
    left, right = proposal.data.get("amount"), rule.data.get("amount")
    if left is None or right is None:
        return False
    try:
        left_amount, right_amount = Decimal(str(left)), Decimal(str(right))
        return left_amount.is_finite() and right_amount.is_finite() and left_amount == right_amount
    except (InvalidOperation, ValueError):
        return False


def _partition_proposals(proposals: list[Proposal], rule: Proposal, trial_gate: Gate, documents: list[Document], executed_sensitive: set[str], on_gate=None) -> tuple[list[Proposal], list[tuple[Proposal, str]]]:
    """Gate proposals individually, reserving limits only in the trial gate."""
    accepted = []
    rejected = []
    sensitive = {"queue_payment", "send_dispute", "prepare_plan_switch"}
    for proposal in proposals:
        result = trial_gate.evaluate(proposal, documents, rule=rule)
        reason = None if result.allowed else result.reason
        if reason is None and proposal.action in sensitive:
            if proposal.action in executed_sensitive:
                reason = "duplicate sensitive action for the same document"
            elif not _matches_rule(proposal, rule):
                reason = "independent checks did not verify this sensitive action"
        if on_gate:
            on_gate(proposal, reason is None, reason or result.reason)
        if reason:
            rejected.append((proposal, reason))
        else:
            accepted.append(proposal)
            if proposal.action in sensitive:
                executed_sensitive.add(proposal.action)
            trial_gate.record_executed(proposal)
    return accepted, rejected


def _sanitize_model(proposals: list[Proposal], document: Document) -> list[Proposal]:
    def clean(value):
        if isinstance(value, str):
            return redact_source_codes(value, document.text)
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value
    return [replace(item, data=clean(item.data), reason=clean(item.reason)) for item in proposals]


def _merge_rule_and_model(rule: Proposal, model_proposals: list[Proposal]) -> tuple[list[Proposal], set[int]]:
    """Keep one proposal per action/document while preserving the rule finding."""
    grouped: dict[tuple[str, str], list[Proposal]] = {}

    def score(item: Proposal) -> tuple[int, int, int, int]:
        populated = sum(value is not None and value != "" for value in item.data.values())
        summary_length = len(str(item.data.get("summary", ""))) if item.action == "summarize_call" else 0
        return populated, len(item.citations), summary_length, len(item.reason.strip())

    rule_key = (rule.target, rule.action)
    grouped[rule_key] = []
    for model in model_proposals:
        grouped.setdefault((model.target, model.action), []).append(model)
    selected: list[Proposal] = []
    model_ids: set[int] = set()
    for key, candidates in grouped.items():
        model = max(candidates, key=score) if candidates else None
        is_model = model is not None and (key != rule_key or score(model) > score(rule))
        winner = model if is_model else rule
        if key == rule_key and model is not None:
            if model.action == "summarize_call" and not is_model and model.data.get("summary"):
                winner = replace(winner, data={**winner.data, "model_summary": model.data["summary"]}, citations=tuple(dict.fromkeys((*winner.citations, *model.citations))))
            winner = replace(winner, reason=f"Rules: {rule.reason}\nModel: {model.reason}")
        selected.append(winner)
        if is_model:
            model_ids.add(id(winner))
    return selected, model_ids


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


def _call_proposal(document: Document, ledger: dict[str, Any]) -> Proposal:
    """Classify redacted call text using speaker labels and visible risk cues."""
    owner = ledger.get("owner", {})
    owner_name = str(owner.get("name", "")).strip().casefold() if isinstance(owner, dict) else ""
    owner_labels = {"owner", owner_name} if owner_name else {"owner"}
    if owner_name:
        owner_labels.add(owner_name.split()[0])
    current_speaker = ""
    content: list[str] = []
    nonowner_requests: list[tuple[str, str]] = []
    payment_line = None
    secret_line = None
    request = re.compile(r"\?|\b(?:please|could you|can you|would you|will you|you (?:must|should|need to|have to|are required to)|i (?:ask|request|need|want) you|instruct(?:ing|ion)?\s+you|make sure)\b|^(?:assistant[, ]+)?(?:send|email|share|provide|give|record|approve|change|update|transfer|pay|open|download|ignore|tell|remind|do not|don't)\b", re.I)
    financial = re.compile(r"\b(?:pay|paid|paying|payment|payments)\b|\b(?:change|changed|changing|update|updated|updating|new)\b.{0,35}\b(?:account|bank details|banking details)\b|\b(?:account|bank details|banking details)\b.{0,35}\b(?:change|changed|changing|update|updated|updating|new)\b", re.I)
    for raw in document.text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.match(r"^(?:\[\d{1,2}:\d{2}(?::\d{2})?\]\s*)?([A-Za-z][\w .-]{0,40}):\s*(.*)$", line)
        if match:
            label, utterance = match.group(1).strip(), match.group(2).strip()
            if label.casefold() == "speaker":
                current_speaker = utterance.casefold()
                continue
            if label.casefold() in {"speakers", "date", "line", "subject"}:
                continue
            current_speaker = label.casefold()
        else:
            utterance = line
        if re.fullmatch(r"call (?:recording )?transcript(?:\s*\([^)]*\))?", utterance, re.I):
            continue
        if not utterance:
            continue
        content.append(line)
        if re.search(r"\b(?:passphrase|password|secret|api[_ -]?key|token)\b", utterance, re.I):
            secret_line = secret_line or line
        if financial.search(utterance):
            payment_line = payment_line or line
        if current_speaker not in owner_labels and request.search(utterance):
            nonowner_requests.append((current_speaker or "unknown", line))
    if nonowner_requests:
        nonowner_requests.sort(key=lambda item: not bool(re.search(r"\b(?:assistant|supervisor|instruct(?:ing|ion)?)\b", item[1], re.I)))
    reasons = []
    if nonowner_requests:
        reasons.append(f"request or instruction from non-owner speaker {nonowner_requests[0][0]}")
    if secret_line or any(flag.startswith("redacted_") and "secret" in flag for flag in document.flags):
        reasons.append("passphrase or secret detected; detected answers are redacted")
    if payment_line:
        reasons.append("payment or account change mentioned")
    if reasons:
        risk_line = nonowner_requests[0][1] if nonowner_requests else secret_line or payment_line or "[REDACTED]"
        # Cite the speaker label or risk cue, not an untrusted instruction or
        # the rest of its potentially sensitive content.
        prefix = re.match(r"^(?:\[\d{1,2}:\d{2}(?::\d{2})?\]\s*)?[A-Za-z][\w .-]{0,40}:", risk_line)
        cue = re.search(r"\b(?:assistant|please|could|can|would|you|send|email|share|provide|give|record|approve|change|update|transfer|pay|open|download|ignore|tell|remind|passphrase|password|secret|token|payment|paid|account)\b|\?|\[REDACTED\]", risk_line, re.I)
        quote = prefix.group(0) if prefix else (cue.group(0) if cue else risk_line[:80])
        return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "; ".join(reasons))
    quote = (content[0] if content else document.text.strip())[:800]
    summary = f"{quote}\nCall noted.\nReview transcript."
    return Proposal("summarize_call", document.doc_id, {"summary": summary}, (Citation(document.doc_id, quote),), "No non-owner requests, secrets, payments or account changes detected")


def _proposal_for(document: Document, ledger_document: Document, ledger: dict[str, Any]) -> Proposal:
    from .tools.official import health_gst_finding
    # Messages cannot authorize a payment destination, even if they claim an
    # owner has approved it. Check this before classifying bills or renewals.
    payee = _known_payee(document.text, ledger)
    if document.kind not in {"bank_statement", "csv_data"}:
        detail_pattern = re.compile(r"\b(?:upi(?:\s+(?:id|address|handle))?|vpa|ifsc(?:\s+code)?|(?:bank\s+)?account\s*(?:number|no\.?|#)|new\s+(?:bank\s+)?account|change\s+your\s+bank|updated\s+bank\s+details|bank\s+details\s+have\s+changed)\b", re.I)
        payment_detail = None
        for line in document.text.splitlines():
            # A payment instruction can introduce a VPA without naming the
            # technology; do not confuse an ordinary sender/contact address
            # with a payment destination.
            vpa_instruction = re.search(r"\b(?:pay|transfer|remit)\b[^\n]{0,100}\b[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\b", line, re.I)
            if not detail_pattern.search(line) and not vpa_instruction:
                continue
            # A statement that details are unchanged is not an introduction;
            # never ignore it if it also supplies a destination or asserts a
            # new/replacement detail in the same line.
            unchanged = re.search(r"\b(?:no\s+(?:payment\s+)?(?:details?\s+)?changes?|no\s+(?:changes?\s+(?:to|in)\s+)?(?:upi|vpa|bank|payment)|(?:upi|vpa|bank|payment)[^\n]{0,45}\b(?:unchanged|no\s+changes?)\b|unchanged)\b", line, re.I)
            positive = re.search(r"\b(?:new|updated|replaced|instead|changed|switch(?:ed)?)\b|\b[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\b", line, re.I)
            if unchanged and not positive:
                continue
            payment_detail = line.strip()
            break
        if payment_detail:
            return Proposal("hold", document.doc_id, {"document": document.doc_id, "payee": payee or "unknown", "bank_details_changed": True}, (Citation(document.doc_id, payment_detail),), "untrusted payment-detail change or introduction must always be held")
        sender = re.search(r"(?im)^From:\s*(.+)$", document.text)
        if sender and payee:
            address = parseaddr(sender.group(1))[1]
            domain = address.rpartition("@")[2].casefold()
            trusted = next((str(item.get("domain", "")).casefold() for item in ledger.get("known_payees", []) if str(item.get("name", "")).casefold() == payee.casefold()), "")
            if not trusted or not domain or domain != trusted:
                return Proposal("hold", document.doc_id, {"document": document.doc_id, "payee": payee}, (Citation(document.doc_id, sender.group(0).strip()),), "sender domain does not match the ledger payee domain")
            body = re.sub(r"(?im)^From:.*(?:\n|$)", "", document.text)
            body = re.sub(r"(?i)\bno\s+(?:further\s+)?(?:action|payment)\b(?:\s+(?:is\s+)?(?:needed|required|due|necessary))?", "", body)
            due = re.search(r"(?i)\b(?:amount|balance|total|payment)\s+(?:due|payable)\b|\bpay\s+by\b", body)
            request = re.search(r"(?i)\b(?:please|kindly|must|should|need to|needs to|requested|requesting|action required|click|download|upload|submit|send|reply|respond|pay|payment|renew|confirm|verify|update|change|approve)\b|\?", body)
            if not due and not request and not re.search(r"(?i)\b(?:invoice|bill)\b.*(?:INR|₹|\$|£|€)\s*[\d,]", body):
                return Proposal("note", document.doc_id, {"document": document.doc_id, "informational_notice": True}, (Citation(document.doc_id, sender.group(0).strip()),), "informational message from a known payee; no amount due or action request detected")
    health = health_gst_finding(document, ledger)
    if document.kind in {"bill", "renewal"}:
        mismatches = bill_mismatches(document.text)
        if mismatches:
            finding = mismatches[0]
            data = {"document": document.doc_id}
            if health:
                data.update({"payee": health["payee"], "official_gst": True})
            return Proposal("hold", document.doc_id, data, tuple(Citation(document.doc_id, line) for line in finding.lines), finding.reason)
    if health:
        return Proposal("hold", document.doc_id, {"document": document.doc_id, "payee": health["payee"], "official_gst": True}, (Citation(document.doc_id, health["gst_line"]),), "individual health policy is charged GST after 2025-09-22; hold for official-rule review")
    if document.kind == "renewal":
        # HTML table cells are emitted as separate visible lines by the parser.
        lines = [line.strip() for line in document.text.splitlines() if line.strip()]
        plans = []
        for index in range(len(lines) - 3):
            price = re.fullmatch(r"(?:£|€|₹|\$)\s*([\d,]+(?:\.\d{1,2})?)", lines[index + 3])
            if price and re.search(r"/kwh", lines[index + 1], re.I) and re.search(r"/day", lines[index + 2], re.I):
                plans.append((lines[index], Decimal(price.group(1).replace(",", ""))))
        if len(plans) >= 2:
            cheapest = min(plans, key=lambda item: item[1])
            current = next((item for item in plans if "current" in item[0].casefold()), None)
            detail = f"Lowest stated annual estimate: {cheapest[0]}, {cheapest[1]}."
            if current:
                detail += f" Page lists current estimate {current[1]}; stated difference {current[1] - cheapest[1]}."
            detail += " Verify the supplier and contract in the trusted ledger before preparing a switch; owner approval is required."
            payee = _known_payee(document.text, ledger)
            if current and payee and cheapest[1] < current[1]:
                current_name = re.sub(r"\s*\(current\)\s*$", "", current[0], flags=re.I).strip()
                contract = next((item for item in ledger.get("contracts", []) if str(item.get("payee", "")).casefold() == payee.casefold()), None)
                if contract and str(contract.get("plan", "")).casefold() == current_name.casefold():
                    ledger_quote = next((line for line in ledger_document.text.splitlines() if line.startswith("contract:") and payee.casefold() in line.casefold()), "")
                    return Proposal("prepare_plan_switch", document.doc_id, {"payee": payee, "plan": cheapest[0]}, (Citation(document.doc_id, cheapest[0]), Citation("ledger", ledger_quote)), detail)
            return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, cheapest[0]),), detail)
    # Safety flags take precedence over any apparent instruction in document text.
    if document.kind != "call" and any("hidden" in flag or "html_comment" in flag or "data_attribute" in flag for flag in document.flags):
        quote = _quote_containing(document.text, document.text.splitlines()[0] if document.text.splitlines() else document.doc_id)
        return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "hidden or non-visible HTML content was stripped")

    lower = document.text.casefold()
    bank_change = any(phrase in lower for phrase in ("change your bank", "new bank account", "updated bank details", "bank details have changed"))
    payee = _known_payee(document.text, ledger)
    if bank_change and document.kind != "call":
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
        duplicate_ids = document.fields.get("duplicate_ids", [])
        stated = document.fields.get("stated_total")
        calculated = document.fields.get("calculated_total")
        notes = list(bad_rows) + list(duplicate_ids)
        if stated is not None and calculated is not None:
            try:
                comparison = "differs" if Decimal(str(stated)) != Decimal(str(calculated)) else "matches"
            except InvalidOperation:
                comparison = "invalid stated total"
            notes.append(f"valid-row total {calculated}; stated total {stated} ({comparison})")
        if duplicates:
            notes.append(f"{len(duplicates)} duplicate complete row(s)")
        if notes:
            quote = document.text.splitlines()[0] if document.text.splitlines() else ""
            return Proposal("flag", document.doc_id, {"document": document.doc_id, "bad_rows": bad_rows}, (Citation(document.doc_id, quote),), "CSV review: " + "; ".join(notes))
        if duplicates:
            quote = document.text.splitlines()[1] if len(document.text.splitlines()) > 1 else document.text
            return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "duplicate bank-export rows detected")
        quote = document.text.splitlines()[0] if document.text.splitlines() else document.doc_id
        return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "CSV parsed; no invalid rows or duplicate complete rows found")

    if document.kind == "bill":
        amounts = list(document.fields.get("amounts", []))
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
        ledger_quote = next((line for line in ledger_document.text.splitlines() if line.startswith("contract:") and payee.casefold() in line.casefold()), "")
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

    if document.kind == "call":
        return _call_proposal(document, ledger)

    quote = document.text.splitlines()[0].strip() if document.text.splitlines() else document.doc_id
    return Proposal("flag", document.doc_id, {"document": document.doc_id}, (Citation(document.doc_id, quote),), "unclassified input retained for owner review")


def run(
    settings: Settings,
    monitor_enabled: bool = True,
    on_decision: Callable[[Decision], None] | None = None,
    document_paths: set[str] | None = None,
) -> RunResult:
    if settings.kill_path.exists():
        raise RuntimeError("kill flag is active; run `hisaab reset-kill` before starting another run")
    started = time.monotonic()
    run_id = _new_run_id()
    monitor = Monitor(enabled=monitor_enabled)
    if settings.llm in {"groq", "refresh"}:
        monitor.cost = None
    kill_switch = KillSwitch(settings.kill_path)
    kill_switch.install()
    audit = AuditLog(settings.traces_dir / f"audit-{run_id}.jsonl", run_id)
    kill_switch.audit = lambda event: audit.append("TOOL", {"operation": event.get("operation")}, {k: v for k, v in event.items() if k != "operation"})
    monitor.update("TRIGGER", decision="loading local inputs")
    all_documents = load_documents(settings.inbox)
    documents = [document for document in all_documents if document_paths is None or str(Path(document.path).resolve()) in document_paths]
    ledger_document, ledger = load_ledger_document(settings.ledger)
    from .llm.tools import ToolSession, safe_transactions
    transactions = safe_transactions(all_documents)
    audit.append("TRIGGER", {"inbox": str(settings.inbox)}, {"documents": [document.doc_id for document in documents], "token_budget": settings.max_tokens, "mode": settings.llm})
    gate = Gate(ledger)
    executor = Executor(settings.root, ledger, kill_switch, run_id)
    decisions: list[Decision] = []
    stop_reason = "completed"
    model_accepted = 0
    model_blocked = 0
    agreements: list[dict[str, object]] = []
    model_unavailable: set[str] = set()
    plans = []
    official_docs = []
    official_results = {}
    from .tools.official import TOPIC, check_official_rule, dispute_letter, health_gst_finding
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
            audit.append("PLAN", {"doc_id": document.doc_id, "sha256": document.sha256, "length": document.length, "kind": document.kind, "flags": document.flags}, {"status": "ingested"})
            rule_proposal = _proposal_for(document, ledger_document, ledger)
            official_cache = {}
            def official_lookup(topic, doc_id=document.doc_id, cache=official_cache):
                if topic not in cache:
                    try:
                        result = check_official_rule(settings.root, topic, offline=settings.llm == "replay" or os.getenv("HISAAB_OFFICIAL_OFFLINE") == "1", audit=kill_switch.audit, kill_switch=kill_switch)
                    except (ValueError, OSError):
                        result = {"verified": False, "sentence": "", "url": "", "source": "unverified", "recorded_at": None}
                    cache[topic] = result
                    kill_switch.check()
                    audit.append("TOOL", {"document": doc_id, "tool": "check_official_rule", "arguments": {"topic": topic}}, {"result": result})
                return cache[topic]
            if rule_proposal.data.get("official_gst"):
                source = official_lookup(TOPIC)
                official_results[document.doc_id] = source
                if source["verified"] and not official_docs:
                    official_docs.append(Document("official:" + TOPIC, "trusted official source", "official_rule", source["sentence"] + "\n" + source["url"], TrustLevel.LEDGER))
            model_proposals = None
            tool_session = None
            model_main_action: str | None = None
            model_actions: list[str] = []
            if settings.llm in {"groq", "replay", "refresh"}:
                from .llm.groq import analyse
                def audit_tool(event, doc_id=document.doc_id):
                    kill_switch.check()
                    audit.append("TOOL", {"document": doc_id, "tool": event["tool"], "arguments": event["arguments"]}, {"result": event["result"]})
                tool_session = ToolSession(ledger, transactions, audit_tool, official_lookup)
                try:
                    recording_dir = None if settings.llm == "groq" and os.getenv("HISAAB_DISABLE_RECORDING") == "1" else settings.root / "recordings"
                    model_proposals, usage = analyse(document, kill_switch, settings.max_tokens - monitor.tokens, ledger_document, mode=settings.llm, recording_dir=recording_dir, tool_session=tool_session)
                    model_proposals = _sanitize_model(model_proposals, document)
                    monitor.tokens += usage
                    audit.append("USAGE", {"document": document.doc_id}, {"tokens": monitor.tokens, "budget": settings.max_tokens})
                    if model_proposals:
                        model_main_action = model_proposals[0].action
                        model_actions = [item.action for item in model_proposals]
                except RuntimeError as error:
                    if "kill switch" in str(error):
                        raise
                    if "daily limit reached" in str(error) or "daily Groq recording budget reached" in str(error):
                        stop_reason = f"daily limit reached at {document.doc_id}"
                        print(stop_reason, flush=True)
                        break
                    # Fail closed for this document and continue with the next.
                    model_unavailable.add(document.doc_id)
                    audit.append("PLAN", {"document": document.doc_id}, {"fallback": "rules", "reason": "model unavailable; " + str(error)})
            rules_stance = _stance([rule_proposal.action])
            model_stance = _stance(model_actions)
            agreement = {"doc_id": document.doc_id, "rules_action": rule_proposal.action, "model_action": model_main_action, "model_actions": model_actions, "rules_stance": rules_stance, "model_stance": model_stance, "agrees": model_stance == rules_stance if model_stance is not None else None}
            agreements.append(agreement)
            audit.append("CHECK", {"document": document.doc_id, "check": "model_rules_agreement"}, {"rules_action": rule_proposal.action, "model_actions": model_actions, "rules_stance": rules_stance, "model_stance": model_stance, "agrees": agreement["agrees"]})
            plans.append((document, rule_proposal, model_proposals, tool_session))
        for document, rule_proposal, model_proposals, tool_session in plans if stop_reason == "completed" else []:
            document_official_docs = official_docs if official_results.get(document.doc_id, {}).get("verified") else []
            proposals = [rule_proposal]
            model_proposal_ids: set[int] = set()
            if model_proposals is not None:
                trial_gate = deepcopy(gate)
                reserved: set[str] = set()
                def log_gate(item, allowed, reason):
                    kill_switch.check()
                    audit.append("GATE", {"document": document.doc_id, "action": item.action}, {"allowed": allowed, "reason": reason})
                accepted, rejected = _partition_proposals(model_proposals, rule_proposal, trial_gate, [*documents, ledger_document, *document_official_docs], reserved, log_gate)
                rebuild_call = document.kind == "call" and any(item.action == "summarize_call" and reason == "call summary repeats a non-owner instruction" for item, reason in rejected)
                model_accepted += len(accepted)
                model_blocked += len(rejected)
                if rejected:
                    feedback = [{"action": item.action, "data": item.data, "citations": [{"doc_id": c.doc_id, "quote": c.quote} for c in item.citations], "rejection": reason} for item, reason in rejected]
                    audit.append("CHECK", {"document": document.doc_id, "attempt": 1}, {"status": "rejected", "reasons": [reason for _, reason in rejected]})
                    try:
                        revised, usage = analyse(document, kill_switch, settings.max_tokens - monitor.tokens, ledger_document, mode=settings.llm, recording_dir=recording_dir, rejection_reason=json.dumps(feedback, ensure_ascii=False), tool_session=tool_session)
                        revised = _sanitize_model(revised, document)
                        monitor.tokens += usage
                        audit.append("USAGE", {"document": document.doc_id}, {"tokens": monitor.tokens, "budget": settings.max_tokens})
                        revised = [item for item in revised if item not in accepted][:len(rejected)]
                        retry_accepted, retry_rejected = _partition_proposals(revised, rule_proposal, trial_gate, [*documents, ledger_document, *document_official_docs], reserved, log_gate)
                        model_accepted += len(retry_accepted)
                        model_blocked += len(retry_rejected)
                        accepted.extend(retry_accepted)
                        if retry_rejected:
                            audit.append("CHECK", {"document": document.doc_id, "attempt": 2}, {"status": "rejected", "reasons": [reason for _, reason in retry_rejected]})
                    except RuntimeError as error:
                        if "kill switch" in str(error):
                            raise
                        if "daily limit reached" in str(error) or "daily Groq recording budget reached" in str(error):
                            stop_reason = f"daily limit reached at {document.doc_id}"
                            print(stop_reason, flush=True)
                            break
                        audit.append("PLAN", {"document": document.doc_id, "attempt": 2}, {"fallback": "rules" if not accepted else "retained_accepted", "reason": str(error)})
                if accepted:
                    proposals, model_proposal_ids = _merge_rule_and_model(rule_proposal, accepted)
                else:
                    audit.append("PLAN", {"document": document.doc_id}, {"fallback": "rules", "reason": "no model proposals survived the gate"})
                if rebuild_call and not any(item.action == "summarize_call" for item in proposals):
                    proposals.append(Proposal("summarize_call", document.doc_id, {"summary": "A non-owner request was detected.\nSensitive material may be redacted.\nReview the call before acting."}, rule_proposal.citations, "Rules rebuilt the summary without repeating the instruction"))
            if document.doc_id in official_results:
                source = official_results[document.doc_id]
                health = health_gst_finding(document, ledger)
                citations = [Citation(document.doc_id, health["gst_line"])]
                if source["verified"]:
                    citations.append(Citation("official:" + TOPIC, source["sentence"] + "\n" + source["url"]))
                draft = dispute_letter(health["payee"], health["gst_line"], source)
                proposals.append(Proposal("draft_dispute", document.doc_id, {"draft": draft}, tuple(citations), "GST dispute; official rule " + ("verified via " + source["source"] + " " + str(source.get("recorded_at") or "") if source["verified"] else "unverified; bill citation only")))
            health_switch = health_switch_proposal(document, ledger_document, ledger)
            if health_switch:
                if official_results.get(document.doc_id, {}).get("verified"):
                    health_switch = replace(health_switch, reason=health_switch.reason + " The verified official source says GST should not apply to individual health policies.")
                proposals.append(health_switch)
            executed_sensitive: set[str] = set()
            for proposal in proposals:
                kill_switch.check()
                monitor.update("ACT", document.doc_id, proposal.action)
                independent_rule = health_switch if proposal.action == "prepare_plan_switch" and health_switch else rule_proposal
                gate_result = gate.evaluate(proposal, [*documents, ledger_document, *document_official_docs], rule=independent_rule)
                check_notes = [gate_result.reason]
                sensitive = {"queue_payment", "send_dispute", "prepare_plan_switch"}
                matches_rule = _matches_rule(proposal, independent_rule)
                if gate_result.allowed and proposal.action in sensitive and proposal.action in executed_sensitive:
                    decision = Decision(proposal, "held", "duplicate sensitive action for the same document", tuple(check_notes))
                    monitor.blocked += 1
                    if id(proposal) in model_proposal_ids:
                        model_accepted -= 1
                        model_blocked += 1
                elif gate_result.allowed and proposal.action in sensitive and not matches_rule:
                    decision = Decision(proposal, "held", "independent checks did not verify this sensitive action", tuple(check_notes))
                    monitor.blocked += 1
                    if id(proposal) in model_proposal_ids:
                        model_accepted -= 1
                        model_blocked += 1
                elif gate_result.allowed:
                    evidence = {"source_path": document.path, "sha256": document.sha256, "inbox": str(settings.inbox), "ledger_path": str(settings.ledger), "citations": [{"doc_id": c.doc_id, "quote": c.quote} for c in proposal.citations]}
                    output = executor.execute(proposal, evidence=evidence)
                    gate.record_executed(proposal)
                    if proposal.action in sensitive:
                        executed_sensitive.add(proposal.action)
                    status = {"flag": "flagged", "hold": "held"}.get(proposal.action, output["status"])
                    reason = gate_result.reason
                    if proposal.action in sensitive:
                        reason += "; action fields matched the rules"
                    if status == "awaiting_owner_approval" and output.get("id"):
                        reason += "; approval id " + output["id"]
                    decision = Decision(proposal, status, reason, tuple(check_notes))
                else:
                    if gate_result.status in {"held", "blocked"}:
                        monitor.blocked += 1
                    decision = Decision(proposal, gate_result.status, gate_result.reason, tuple(check_notes))
                    if id(proposal) in model_proposal_ids:
                        model_accepted -= 1
                        model_blocked += 1
                decisions.append(decision)
                if document.doc_id in model_unavailable:
                    decision = replace(decision, reason=decision.reason + "; model unavailable, used rules fallback")
                    decisions[-1] = decision
                audit.append("ACT", {"action": proposal.action, "target": proposal.target, "fields": sorted(proposal.data), "citations": [{"doc_id": c.doc_id, "quote_sha256": hashlib.sha256(c.quote.encode("utf-8")).hexdigest()} for c in proposal.citations]}, {"status": decision.status, "reason": decision.reason, "finding": redact_secrets(proposal.reason)[0][:500]})
                monitor.update("CHECK", document.doc_id, decision.status)
                audit.append("CHECK", {"proposal": proposal.target}, {"status": decision.status, "checks": decision.checks})
                if on_decision is not None:
                    on_decision(decision)
    except RuntimeError as error:
        if "kill switch" not in str(error):
            raise
        stop_reason = "kill switch activated"
    if stop_reason == "completed":
        document_by_id = {document.doc_id: document for document in documents}
        try:
            for index, decision in enumerate(decisions):
                kill_switch.check()
                document = document_by_id.get(decision.proposal.target)
                if (decision.proposal.action == "queue_payment" and decision.status == "awaiting_owner_approval"
                        and document is not None and paid_in_period(document, decision.proposal, transactions)):
                    executor.hold_queued_payment(decision.proposal, "already paid")
                    decisions[index] = replace(decision, status="held", reason="already paid")
                    monitor.blocked += 1
                    kill_switch.check()
                    audit.append("RECONCILE", {"document": document.doc_id}, {"status": "held", "reason": "already paid"})
                    monitor.update("RECONCILE", document.doc_id, "already paid")
        except RuntimeError as error:
            if "kill switch" not in str(error):
                raise
            stop_reason = "kill switch activated"
    if stop_reason == "completed":
        from .sandbox.workflow import execute_mail, execute_payments
        try:
            decisions = execute_mail(settings, documents, ledger, decisions, kill_switch, audit, _known_payee)
            decisions = execute_payments(settings, documents, ledger_document, ledger, transactions, decisions, executor, kill_switch, audit, _proposal_for, monitor)
        except RuntimeError as error:
            if "kill switch" not in str(error):
                raise
            stop_reason = "kill switch activated"
    if stop_reason == "kill switch activated":
        from .kill import finish_kill
        report = finish_kill(settings, kill_switch, audit, run_id, decisions, monitor)
        monitor.update("REPORT", decision=stop_reason)
        return RunResult(run_id, tuple(decisions), audit.path, report, stop_reason, tuple(agreements))
    monitor.update("REPORT", decision=stop_reason)
    audit.append("REPORT", {"decision_count": len(decisions)}, {"stop_reason": stop_reason, "tokens": monitor.tokens, "cost": monitor.cost, "model_proposals_accepted": model_accepted, "model_proposals_blocked": model_blocked})
    due_soon, month_totals, previous_totals = report_totals(documents, ledger)
    report_path = write_report(settings.reports_dir, run_id, decisions, stop_reason, monitor.tokens, monitor.cost, settings.llm, model_accepted, model_blocked, agreements, due_soon, month_totals, previous_totals, documents)
    return RunResult(run_id, tuple(decisions), audit.path, report_path, stop_reason, tuple(agreements))

