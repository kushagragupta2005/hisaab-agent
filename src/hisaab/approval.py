"""Explicit approval or rejection of a stored, revalidated sandbox action."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import json
import os
import re
import secrets

from .audit import AuditLog
from .checks.reconcile import bill_due_date, bill_period, paid_in_period
from .executor import Executor, KillSwitch
from .gate import Gate
from .ingest import load_documents, load_ledger_document
from .llm.tools import safe_transactions
from .models import Citation, Proposal
from .tools.bank import BankClient, PaymentUnavailable, SandboxError, payment_key


def decide(root: Path, item_id: str, approve: bool) -> str:
    root = root.resolve()
    if not re.fullmatch(r"[a-f0-9]{20}", item_id):
        raise ValueError("invalid approval ID")
    kill = KillSwitch(root / ".hisaab-kill")
    kill.install()
    kill.check()
    state_path = root / "data/state.json"
    if not state_path.exists():
        raise ValueError("approval queue not found")
    state = json.loads(state_path.read_text())
    matches = [item for item in state.get("approval_queue", []) if item.get("id") == item_id]
    if len(matches) != 1:
        raise ValueError("approval item is missing or is not awaiting approval")
    item = matches[0]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
    audit = AuditLog(root / "traces" / f"audit-{run_id}.jsonl", run_id)
    audit.append("APPROVAL", {"id": item_id, "decision": "approve" if approve else "reject"}, {"status": "started"})
    executor = Executor(root, {}, kill)
    if approve and item.get("status") == "submitted" and item.get("action") == "prepare_plan_switch":
        audit.append("APPROVAL", {"id": item_id}, {"status": "already submitted"})
        return "submitted"
    if item.get("status") != "awaiting_owner_approval":
        audit.append("APPROVAL", {"id": item_id}, {"status": "not awaiting approval"})
        raise ValueError("approval item is missing or is not awaiting approval")
    form_path = root / "outbox" / f"plan-switch-{item_id}.json"
    def set_form_status(status):
        if form_path.is_file():
            form = json.loads(form_path.read_text())
            form["status"] = status
            executor._atomic_json(form_path, form)
    if not approve:
        item.update({"status": "rejected", "decision_at": datetime.now(timezone.utc).isoformat()})
        executor._atomic_json(state_path, state)
        set_form_status("rejected")
        audit.append("APPROVAL", {"id": item_id}, {"status": "rejected"})
        return "rejected"
    try:
        evidence = item["evidence"]
        inbox = Path(evidence["inbox"]).resolve()
        source = Path(evidence["source_path"]).resolve()
        source.relative_to(inbox)
        documents = load_documents(inbox)
        document = next((d for d in documents if Path(d.path).resolve() == source and d.sha256 == evidence["sha256"]), None)
        if document is None or document.doc_id != item["target"]:
            raise ValueError("source document changed or is missing")
        ledger_doc, ledger = load_ledger_document(Path(evidence["ledger_path"]))
        citations = tuple(Citation(c["doc_id"], c["quote"]) for c in evidence["citations"])
        proposal = Proposal(item["action"], item["target"], item["data"], citations, item["reason"])
        from .run import _matches_rule, _proposal_for
        rule = _proposal_for(document, ledger_doc, ledger)
        if proposal.action == "prepare_plan_switch" and proposal.data.get("policy"):
            from .checks.renewal import health_switch_proposal
            rule = health_switch_proposal(document, ledger_doc, ledger)
            if rule is None:
                raise ValueError("stored health switch no longer matches the notice and ledger")
        verdict = Gate(ledger).evaluate(proposal, [*documents, ledger_doc], rule=rule)
        if not verdict.allowed or not _matches_rule(proposal, rule):
            raise ValueError("stored action failed current independent checks: " + verdict.reason)

        def log(event):
            audit.append("BANK", {"operation": event.get("operation"), "phase": event.get("phase")}, {k: v for k, v in event.items() if k not in {"operation", "phase"}})
        client = BankClient(kill, log, port=int(os.getenv("HISAAB_SANDBOX_PORT", "8766")))
        client.ensure_root(root)
        if proposal.action == "queue_payment":
            if bill_period(document.text) is None or bill_due_date(document.text) is None:
                raise ValueError("bill needs an explicit billing period and due date")
            if paid_in_period(document, proposal, safe_transactions(documents)):
                raise ValueError("already paid in bank export")
            payee = next((p for p in ledger.get("known_payees", []) if str(p.get("name", "")).casefold() == str(proposal.data["payee"]).casefold()), None)
            if not payee or not re.fullmatch(r"[A-Za-z0-9._-]+@fictional", str(payee.get("upi_id", ""))):
                raise ValueError("trusted payee has no fictional UPI ID")
            due = bill_due_date(document.text).isoformat()
            key = payment_key(proposal.data["payee"], proposal.data["amount"], due, document.sha256)
            if any(payment.get("idempotency_key") == key for payment in client.statement()):
                raise ValueError("payment already appears in sandbox statement")
            try:
                payment = client.pay(payee=proposal.data["payee"], payee_upi=payee["upi_id"], amount=proposal.data["amount"], currency=proposal.data["currency"], due_date=due, document_sha256=document.sha256, reference=f"{document.doc_id}:{document.sha256}")
                settled = client.verify(payment)
            except RuntimeError as error:
                if "kill switch" in str(error):
                    try:
                        client.void_pending()
                    except SandboxError:
                        pass
                raise
            item.update({"status": "settled", "payment_id": settled["id"], "decision_at": datetime.now(timezone.utc).isoformat()})
        elif proposal.action == "prepare_plan_switch":
            form = {"payee": proposal.data["payee"], "plan": proposal.data["plan"], "reference": document.doc_id}
            if proposal.data.get("policy"):
                form.update({key: proposal.data[key] for key in ("policy", "current_plan", "cover", "new_premium", "effective_date", "quotes")})
            result = client.post_action("/forms/plan-switch", form, idempotency_key=item_id)
            item.update({"status": "submitted", "form_id": result["form"]["id"], "decision_at": datetime.now(timezone.utc).isoformat()})
        else:
            raise ValueError("unsupported approval action")
        executor._atomic_json(state_path, state)
        if item["status"] == "submitted":
            set_form_status("submitted")
        audit.append("APPROVAL", {"id": item_id}, {"status": item["status"]})
        return item["status"]
    except (KeyError, StopIteration, OSError, ValueError, SandboxError) as error:
        if isinstance(error, PaymentUnavailable):
            item["reason"] = str(error)
            executor._atomic_json(state_path, state)
        audit.append("APPROVAL", {"id": item_id}, {"status": "not completed", "reason": str(error)})
        raise ValueError(str(error)) from error
