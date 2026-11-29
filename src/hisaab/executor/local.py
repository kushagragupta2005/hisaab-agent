from __future__ import annotations

import json
import hashlib
import os
import signal
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import Proposal


def disclosed_letter(body: str, ledger: dict) -> str:
    """Remove conventional sign-offs and add the application disclosure."""
    body = re.sub(r"(?im)^[ \t]*(?:sincerely|yours sincerely|yours faithfully|best regards|regards|kind regards|warm regards)[ \t]*,?[ \t]*(?:[^\n]+|\n[^\n]+)?[ \t]*$", "", body).strip()
    owner = ledger.get("owner", {})
    name = str(owner.get("name", "the owner")) if isinstance(owner, dict) else "the owner"
    return body + f"\n\nPrepared by Hisaab, an automated assistant acting for {name}. Sent through a local test sandbox; no real email was sent."


class KillSwitch:
    """Process-local kill flag. Every new write checks it before touching disk."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.triggered = path.exists()
        self.model_cancelled = 0
        self.model_finished = 0
        self.voided_ids: set[str] = set()
        self.audit = None

    def install(self) -> None:
        def stop(_signum: int, _frame: object) -> None:
            self.trigger()

        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGTERM, stop)

    def check(self) -> None:
        if self.triggered or self.path.exists():
            self.triggered = True
            raise RuntimeError("kill switch is active; no further action can be written")

    def trigger(self) -> None:
        self.triggered = True
        self.path.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")


@dataclass
class Executor:
    """Local file actions; sandbox requests are handled by the pinned client."""

    root: Path
    ledger: dict[str, Any]
    kill_switch: KillSwitch
    run_id: str = ""

    def __post_init__(self) -> None:
        self.root = self.root.resolve()

    def execute(self, proposal: Proposal, *, evidence: dict | None = None) -> dict[str, Any]:
        """Apply one approved local-file proposal."""
        self.kill_switch.check()
        if proposal.action == "record_bill":
            return self._append_state("bills", proposal)
        if proposal.action == "hold":
            return self._append_state("holds", proposal)
        if proposal.action == "flag":
            return self._append_state("flags", proposal)
        if proposal.action == "note":
            return self._append_state("notes", proposal, status="noted")
        if proposal.action == "queue_payment":
            return self._enqueue(proposal, evidence)
        if proposal.action == "prepare_plan_switch":
            return self._enqueue(proposal, evidence)
        if proposal.action == "send_dispute":
            return self._write_dispute_draft(proposal)
        if proposal.action == "draft_dispute":
            path = self._path_under_root("outbox", f"dispute-{_safe_name(proposal.target)}.md")
            self._atomic_text(path, "# Local draft for owner review\n\n" + disclosed_letter(str(proposal.data["draft"]), self.ledger) + "\n")
            return {"written": str(path.relative_to(self.root)), "status": "drafted_locally_not_sent"}
        if proposal.action == "summarize_call":
            return self._append_state("call_summaries", proposal, status="summarized")
        if proposal.action == "add_reminder":
            return self._write_reminder(proposal)
        raise ValueError(f"unrecognized approved action: {proposal.action}")

    def _path_under_root(self, *parts: str) -> Path:
        candidate = (self.root.joinpath(*parts)).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("executor refused a write outside the project root")
        return candidate

    def _atomic_json(self, path: Path, value: dict[str, Any]) -> None:
        self.kill_switch.check()
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".hisaab-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(value, handle, indent=2, sort_keys=True, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            self.kill_switch.check()
            Path(temporary).replace(path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def _append_state(self, bucket: str, proposal: Proposal, **extra: str) -> dict[str, Any]:
        path = self._path_under_root("data", "state.json")
        current: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        item = {"target": proposal.target, "data": proposal.data, "reason": proposal.reason, **extra}
        current.setdefault(bucket, []).append(item)
        self._atomic_json(path, current)
        return {"written": str(path.relative_to(self.root)), "bucket": bucket, "status": extra.get("status", "recorded")}

    def _known_payee(self, name: str) -> dict[str, Any] | None:
        for payee in self.ledger.get("known_payees", []):
            if str(payee.get("name", "")).casefold() == name.casefold():
                return payee
        return None

    def _enqueue(self, proposal: Proposal, evidence: dict | None) -> dict[str, Any]:
        evidence = evidence or {}
        identity = json.dumps({"target": proposal.target, "action": proposal.action, "data": proposal.data, "sha256": evidence.get("sha256", "")}, sort_keys=True, ensure_ascii=False)
        item_id = hashlib.sha256(identity.encode()).hexdigest()[:20]
        path = self._path_under_root("data", "state.json")
        current = json.loads(path.read_text()) if path.exists() else {}
        queue = current.setdefault("approval_queue", [])
        item = next((entry for entry in queue if entry.get("id") == item_id), None)
        if item is None:
            item = {"id": item_id, "target": proposal.target, "action": proposal.action, "data": proposal.data, "reason": proposal.reason, "run_id": self.run_id, "status": "awaiting_owner_approval", "evidence": evidence}
            queue.append(item)
        elif item.get("status") == "awaiting_owner_approval":
            item["run_id"] = self.run_id
            item["evidence"] = evidence
        self._atomic_json(path, current)
        written = str(path.relative_to(self.root))
        if proposal.action == "prepare_plan_switch" and proposal.data.get("policy") and item["status"] == "awaiting_owner_approval":
            quotes = proposal.data["quotes"]
            mapping = {"policy": "policy", "current_plan": "current_plan", "new_plan": "plan", "cover": "cover", "new_premium": "new_premium", "effective_date": "effective_date"}
            form = {"id": item_id, "status": "awaiting approval", "payee": proposal.data["payee"], "fields": {label: {"value": proposal.data[key], "quote": quotes[label]} for label, key in mapping.items()}, "savings_against_last_year": proposal.data["savings"], "currency": "INR"}
            form_path = self._path_under_root("outbox", f"plan-switch-{item_id}.json")
            self._atomic_json(form_path, form)
            written = str(form_path.relative_to(self.root))
        return {"written": written, "bucket": "approval_queue", "status": item["status"], "id": item_id}

    def update_queued(self, proposal: Proposal, status: str, reason: str, **extra) -> None:
        self.kill_switch.check()
        path = self._path_under_root("data", "state.json")
        current = json.loads(path.read_text(encoding="utf-8"))
        for item in current.get("approval_queue", []):
            if item.get("run_id") == self.run_id and item.get("target") == proposal.target and item.get("data") == proposal.data:
                item.update({"status": status, "reason": reason, **extra})
                self._atomic_json(path, current)
                return
        raise RuntimeError("queued action was not found")

    def hold_queued_payment(self, proposal: Proposal, reason: str) -> None:
        """Hold this run's queued record without changing prior runs."""
        self.kill_switch.check()
        path = self._path_under_root("data", "state.json")
        current = json.loads(path.read_text(encoding="utf-8"))
        for item in current.get("approval_queue", []):
            if (item.get("run_id") == self.run_id and item.get("target") == proposal.target
                    and item.get("data") == proposal.data and item.get("status") == "awaiting_owner_approval"):
                item.update({"status": "held", "reason": reason})
                self._atomic_json(path, current)
                return
        raise RuntimeError("queued payment for reconciliation was not found")

    def _write_dispute_draft(self, proposal: Proposal) -> dict[str, Any]:
        payee = self._known_payee(str(proposal.data.get("payee", "")))
        if payee is None:
            raise ValueError("executor refused dispute draft for unknown payee")
        self.kill_switch.check()
        path = self._path_under_root("outbox", f"dispute-{_safe_name(proposal.target)}.eml")
        body = (
            f"To: {payee['email']}\n"
            f"Subject: Draft dispute for {proposal.target}\n\n"
            "This is a local draft awaiting owner review.\n\n"
            f"Reason: {proposal.reason}\n"
        )
        self._atomic_text(path, disclosed_letter(body, self.ledger) + "\n")
        return {"written": str(path.relative_to(self.root)), "status": "drafted_locally_not_sent"}

    def _write_reminder(self, proposal: Proposal) -> dict[str, Any]:
        due_date = str(proposal.data.get("due_date", ""))
        if not due_date:
            raise ValueError("reminder has no due_date")
        self.kill_switch.check()
        path = self._path_under_root("reminders", f"{_safe_name(proposal.target)}.ics")
        payload = (
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
            f"UID:hisaab-{_safe_name(proposal.target)}@local.invalid\r\n"
            f"DTSTART;VALUE=DATE:{due_date.replace('-', '')}\r\n"
            f"SUMMARY:Hisaab reminder: {proposal.target}\r\n"
            "END:VEVENT\r\nEND:VCALENDAR\r\n"
        )
        self._atomic_text(path, payload)
        return {"written": str(path.relative_to(self.root)), "status": "reminder_created"}

    def _atomic_text(self, path: Path, content: str) -> None:
        self.kill_switch.check()
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".hisaab-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            self.kill_switch.check()
            Path(temporary).replace(path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


def _safe_name(value: str) -> str:
    return "".join(character if character.isalnum() or character in {"-", "_"} else "-" for character in value).strip("-") or "item"

