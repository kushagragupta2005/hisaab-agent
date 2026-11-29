"""Gate, submit and verify eligible fake-money payments after reconciliation."""
from __future__ import annotations

from dataclasses import replace
import os

from ..checks.reconcile import bill_due_date
from ..gate import Gate
from ..models import Decision
from ..tools.bank import BankClient, SandboxError


def execute_mail(settings, documents, ledger, decisions, kill_switch, audit, known_payee):
    candidates = [(i, d) for i, d in enumerate(decisions) if d.proposal.action in {"draft_dispute", "send_dispute"} and d.status == "drafted_locally_not_sent"]
    if not candidates:
        return decisions
    docs = {doc.doc_id: doc for doc in documents}
    current_document = None
    def log(event):
        audit.append("BANK", {"operation": event.get("operation"), "phase": event.get("phase"), "document": current_document}, {k: v for k, v in event.items() if k not in {"operation", "phase"}})
    try:
        client = BankClient(kill_switch, log, port=int(os.getenv("HISAAB_SANDBOX_PORT", "8766")))
        client.ensure_root(settings.root)
    except (SandboxError, ValueError):
        return decisions
    for index, decision in candidates:
        kill_switch.check()
        document = docs[decision.proposal.target]
        name = known_payee(document.text, ledger)
        payee = next((p for p in ledger.get("known_payees", []) if str(p.get("name", "")).casefold() == str(name or "").casefold()), None)
        body = decision.proposal.data.get("draft")
        if not payee or not payee.get("email") or not isinstance(body, str) or not body.strip():
            continue
        from ..executor.local import disclosed_letter
        body = disclosed_letter(body, ledger)
        current_document = document.doc_id
        try:
            client.post_action("/mail", {"to": payee["email"], "subject": "Fictional dispute for owner review", "body": body})
            decisions[index] = replace(decision, status="sent_to_fake_sandbox", reason=decision.reason + "; sent to ledger payee in FAKE sandbox")
        except SandboxError as error:
            decisions[index] = replace(decision, reason=decision.reason + "; sandbox mail failed: " + str(error))
    return decisions


def execute_payments(settings, documents, ledger_document, ledger, transactions, decisions, executor, kill_switch, audit, rule_for, monitor):
    candidates = [(i, decision) for i, decision in enumerate(decisions) if decision.proposal.action == "queue_payment" and decision.status == "awaiting_owner_approval"]
    if not candidates:
        return decisions

    def log(event):
        audit.append("BANK", {"operation": event.get("operation"), "phase": event.get("phase")}, {k: v for k, v in event.items() if k not in {"operation", "phase"}})

    try:
        client = BankClient(kill_switch, log, port=int(os.getenv("HISAAB_SANDBOX_PORT", "8766")))
        client.ensure_root(settings.root)
        statement = client.statement()
    except (SandboxError, ValueError):
        for index, decision in candidates:
            reason = "sandbox unavailable; no payment attempted"
            executor.update_queued(decision.proposal, "awaiting_owner_approval", reason)
            decisions[index] = replace(decision, reason=decision.reason + "; " + reason)
        return decisions
    document_by_id = {doc.doc_id: doc for doc in documents}
    gate = Gate(ledger)
    pending = []
    try:
        for index, decision in candidates:
            kill_switch.check()
            proposal = decision.proposal
            document = document_by_id[proposal.target]
            rule = rule_for(document, ledger_document, ledger)
            pay = replace(proposal, action="pay")
            verdict = gate.evaluate(pay, [*documents, ledger_document], rule=rule, bank_transactions=transactions, statement=statement)
            audit.append("GATE", {"document": document.doc_id, "action": "pay"}, {"allowed": verdict.allowed, "reason": verdict.reason})
            if not verdict.allowed:
                if verdict.reason in {"already paid", "already present in sandbox statement"}:
                    executor.update_queued(proposal, "held", verdict.reason)
                    decisions[index] = replace(decision, status="held", reason=verdict.reason)
                else:
                    executor.update_queued(proposal, "awaiting_owner_approval", verdict.reason)
                    decisions[index] = replace(decision, reason=decision.reason + "; " + verdict.reason)
                continue
            payee = next(item for item in ledger["known_payees"] if str(item.get("name", "")).casefold() == str(proposal.data["payee"]).casefold())
            due = bill_due_date(document.text).isoformat()
            try:
                monitor.update("ACT", document.doc_id, "FAKE sandbox payment")
                payment = client.pay(payee=proposal.data["payee"], payee_upi=payee["upi_id"], amount=proposal.data["amount"], currency=proposal.data["currency"], due_date=due, document_sha256=document.sha256, reference=f"{document.doc_id}:{document.sha256}")
            except SandboxError as error:
                # A lost response may still represent a pending or settled
                # payment, so reserve its budget until reconciliation.
                gate.record_executed(pay)
                executor.update_queued(proposal, "awaiting_owner_approval", str(error))
                decisions[index] = replace(decision, reason=decision.reason + "; " + str(error))
                continue
            gate.record_executed(pay)
            statement.append(payment)
            pending.append((index, decision, pay, payment))
        for index, decision, pay, payment in pending:
            try:
                settled = client.verify(payment)
                executor.update_queued(decision.proposal, "settled", "verified fake sandbox payment", payment_id=settled["id"])
                decisions[index] = Decision(pay, "settled", "verified exactly one settled FAKE sandbox payment", ("sandbox statement verified",))
                kill_switch.check()
                audit.append("VERIFY", {"document": decision.proposal.target, "payment_id": settled["id"]}, {"status": "settled", "money": "FAKE"})
                monitor.update("CHECK", decision.proposal.target, "FAKE payment settled")
            except SandboxError as error:
                executor.update_queued(decision.proposal, "verification_failed", str(error), payment_id=payment["id"])
                decisions[index] = replace(decision, status="verification_failed", reason=str(error))
                decisions.append(Decision(pay, "flagged", "sandbox verification failed: " + str(error)))
                kill_switch.check()
                audit.append("VERIFY", {"document": decision.proposal.target, "payment_id": payment["id"]}, {"status": "flagged", "reason": str(error), "money": "FAKE"})
    except RuntimeError as error:
        if "kill switch" not in str(error):
            raise
        try:
            client.void_pending()
        except SandboxError:
            pass
        raise
    return decisions
