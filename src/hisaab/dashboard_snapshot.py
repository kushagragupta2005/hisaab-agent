"""Build the version-2 dashboard snapshot from local run outputs."""
from __future__ import annotations

import json
import time
from pathlib import Path

OUTCOME_BY_STATUS = {
    "held": "held",
    "flagged": "flagged",
    "summarized": "summarized",
    "awaiting_owner_approval": "awaiting",
    "queued": "awaiting",
    "drafted": "flagged",
    "recorded": "summarized",
    "reminder_set": "summarized",
    "noted": "summarized",
    "blocked": "held",
    "verification_failed": "failed",
}
SEVERITY = {"waiting": 0, "reading": 0, "summarized": 1, "paid": 2, "paying": 3, "awaiting": 4, "already_paid": 4, "flagged": 5, "failed": 6, "held": 7, "voided": 7}


def _more_severe(current: str, candidate: str) -> bool:
    return SEVERITY.get(candidate, 0) > SEVERITY.get(current, 0)


def _mtime(path: Path) -> int:
    return path.stat().st_mtime_ns


def build_snapshot(root: Path, token: str) -> dict:
    root = Path(root)
    snap: dict = {
        "version": 2,
        "status": "idle",          # idle | running | finished | killed
        "run_id": None,
        "mode": "rules",
        "phase": "IDLE",           # TRIGGER PLAN TOOL ACT CHECK RECONCILE GATE BANK VERIFY REPORT KILL
        "document": "-",
        "documents": [],           # one row per document, see _doc()
        "feed": [],                # [{t, kind, text}] kind: read tool gate bank model egress kill info
        "tokens": 0,
        "budget": None,
        "payments": [],            # sandbox/state.json payments, unchanged
        "kill_report": None,
        "killed": (root / ".hisaab-kill").exists(),
        "token": token,
        "now": time.time(),
    }
    docs: dict[str, dict] = {}

    def _doc(doc_id: str) -> dict:
        if doc_id not in docs:
            docs[doc_id] = {"id": doc_id, "kind": "", "outcome": "waiting", "action": "",
                            "reason": "", "rules": [], "tools": 0, "payee": "", "amount": ""}
        return docs[doc_id]

    def _feed(event: dict, kind: str, text: str) -> None:
        snap["feed"].append({"t": event.get("timestamp", "")[11:19], "kind": kind, "text": text})

    logs = sorted((path for path in (root / "traces").glob("audit-*.jsonl") if not path.name.startswith("audit-showtime-")), key=_mtime)
    if logs:
        latest = logs[-1]
        snap["status"] = "running"
        for line in latest.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
                phase, data, out = event["phase"], event.get("inputs", {}), event.get("outputs", {})
            except (ValueError, KeyError, TypeError):
                continue
            snap["run_id"] = event.get("run_id", snap["run_id"])
            if phase in {"TRIGGER", "PLAN", "ACT", "CHECK", "RECONCILE", "GATE", "VERIFY", "REPORT", "KILL", "TOOL", "BANK"}:
                snap["phase"] = phase
            if phase == "TRIGGER":
                snap["mode"] = out.get("mode", "rules")
                snap["budget"] = out.get("token_budget")
                for name in out.get("documents", []):
                    _doc(name)
                _feed(event, "info", f"trigger: {len(out.get('documents', []))} documents in the inbox")
            elif phase == "PLAN" and "doc_id" in data:
                row = _doc(data["doc_id"])
                row["kind"] = data.get("kind", "")
                if row["outcome"] == "waiting":
                    row["outcome"] = "reading"
                snap["document"] = data["doc_id"]
                flags = data.get("flags") or []
                _feed(event, "read", f"read {data['doc_id']} ({data.get('kind', '?')}, {data.get('length', '?')} chars)"
                      + (f" flags: {', '.join(map(str, flags))}" if flags else ""))
            elif phase == "PLAN" and out.get("fallback") == "rules":
                doc_id = data.get("document", snap["document"])
                row = _doc(doc_id)
                if "model unavailable" in str(out.get("reason", "")):
                    row["model_unavailable"] = True
                    _feed(event, "model", f"{doc_id}: model unavailable; using rules")
            elif phase == "TOOL":
                if data.get("operation") == "egress_blocked":
                    _feed(event, "egress", f"BLOCKED outbound request to {out.get('host', 'unknown')}")
                elif data.get("operation") == "tool_phase_retry":
                    _feed(event, "model", f"Groq tool phase: {out.get('status')} (attempt {out.get('attempt')})")
                elif "tool" in data:
                    doc_id = data.get("document") or snap["document"]
                    if doc_id in docs:
                        docs[doc_id]["tools"] += 1
                        if data["tool"] == "check_official_rule":
                            docs[doc_id]["official_verified"] = bool(out.get("result", {}).get("verified"))
                    size = len(json.dumps(out.get("result")).encode())
                    _feed(event, "tool", f"{data['tool']}({json.dumps(data.get('arguments', {}))[:80]}) -> {size} bytes")
            elif phase == "USAGE":
                snap["tokens"] = out.get("tokens", snap["tokens"])
            elif phase == "ACT":
                cites = data.get("citations") or [{}]
                doc_id = cites[0].get("doc_id") or data.get("target") or snap["document"]
                row = _doc(doc_id)
                action = data.get("action", "")
                status = str(out.get("status", ""))
                # A subsequent dispute draft is an action on the held notice,
                # not a replacement for the reason the notice was held.
                if action == "prepare_plan_switch" and status == "awaiting_owner_approval" and row["outcome"] == "held":
                    row["action"] = action
                    row["reason"] += "; cheaper same-cover plan drafted for your approval"
                elif _more_severe(row["outcome"], OUTCOME_BY_STATUS.get(status, row["outcome"])):
                    row["action"] = action
                    row["reason"] = str(out.get("finding", out.get("reason", "")))
                    row["outcome"] = OUTCOME_BY_STATUS.get(status, row["outcome"])
                    if action == "hold" and "individual health policy" in row["reason"] and row.get("official_verified"):
                        row["reason"] = "GST charged on an individual health policy (exempt since 22 Sep 2025, verified on the official page)"
                snap["document"] = doc_id
                _feed(event, "gate", f"{doc_id}: {action} -> {status}")
            elif phase == "CHECK" and "proposal" in data:
                row = _doc(data["proposal"])
                checks = out.get("checks") or []
                row["rules"] = list(dict.fromkeys(row["rules"] + [part.strip() for item in checks for part in str(item).split(";") if part.strip()]))
            elif phase == "CHECK" and data.get("check") == "model_rules_agreement":
                row = _doc(data.get("document", "-"))
                row["model"] = out.get("model_actions") or []
            elif phase == "RECONCILE":
                row = _doc(data.get("document", "-"))
                row["outcome"] = "already_paid" if "paid" in str(out.get("reason", "")) else row["outcome"]
                row["reason"] = str(out.get("reason", row["reason"]))
                _feed(event, "gate", f"{data.get('document')}: {out.get('reason')}")
            elif phase == "GATE":
                row = _doc(data.get("document", "-"))
                if data.get("action") == "pay" and out.get("allowed") and _more_severe(row["outcome"], "paying"):
                    row["outcome"] = "paying"
                checks = [part.strip() for part in str(out.get("reason", "")).split(";") if part.strip()]
                if data.get("action") == "pay":
                    row["rules"] = list(dict.fromkeys(row["rules"] + checks))
                    _feed(event, "gate", f"pay {data.get('document')}: {'allowed' if out.get('allowed') else 'blocked'} ({len(checks)} checks)")
                else:
                    _feed(event, "gate", f"{data.get('action')} {data.get('document')}: {'allowed' if out.get('allowed') else 'blocked'} — {out.get('reason', '')}")
            elif phase == "BANK" and data.get("operation") == "mail" and data.get("phase") == "response" and out.get("status") in (200, 201):
                recipient = (out.get("result") or {}).get("to", "unknown")
                _feed(event, "mail", f"dispute sent to {recipient} (sandbox)")
                row = docs.get(data.get("document"))
                if row:
                    row["reason"] += "; dispute sent"
            elif phase == "BANK" and data.get("operation") == "payment":
                result = out.get("result") or {}
                payment = result.get("payment") or {}
                if data.get("phase") == "response":
                    if out.get("error"):
                        _feed(event, "bank", f"no reply from the bank (attempt {out.get('attempt')}): {out.get('error')} - retrying with the same idempotency key")
                    elif payment:
                        _feed(event, "bank", f"FAKE INR {payment.get('amount')} to {payment.get('payee_upi')}: {payment.get('status')} (HTTP {out.get('status')}, attempt {out.get('attempt')})")
            elif phase == "REPORT":
                snap["status"] = "finished"
                _feed(event, "info", "morning report written")
            elif phase == "KILL":
                snap["status"] = "killed"
                _feed(event, "kill", f"KILL: {out.get('voided', 0)} fake payments voided, {out.get('cancelled', 0)} model calls cancelled, {out.get('elapsed_ms', '?')} ms")

    try:
        snap["payments"] = json.loads((root / "sandbox/state.json").read_text()).get("payments", [])
    except (OSError, ValueError):
        pass
    for payment in snap["payments"]:
        doc_id = str(payment.get("reference", "")).split(":", 1)[0]
        if doc_id in docs:
            row = docs[doc_id]
            row["amount"] = payment.get("amount", "")
            row["payee"] = payment.get("payee_upi", "")
            candidate = {"settled": "paid", "pending": "paying", "voided": "voided"}.get(payment.get("status"), row["outcome"])
            # Payment status advances naturally, but never hides a hold or flag.
            if row["outcome"] in {"waiting", "reading", "summarized", "awaiting", "paying", "paid"} or _more_severe(row["outcome"], candidate):
                row["outcome"] = candidate

    reports = sorted((root / "reports").glob("kill-*.json"), key=_mtime)
    if reports:
        try:
            report = json.loads(reports[-1].read_text())
            if report.get("run_id") in (None, snap["run_id"]):
                snap["kill_report"] = report
                snap["status"] = "killed"
        except (OSError, ValueError):
            pass

    snap["documents"] = list(docs.values())
    try:
        deliveries = [json.loads(line) for line in (root / "data/showtime-deliveries.jsonl").read_text(encoding="utf-8").splitlines()]
        snap["feed"].extend(event for event in deliveries if isinstance(event, dict))
    except (OSError, ValueError):
        pass
    if snap["killed"]:
        snap["status"] = "killed"
    snap["feed"] = snap["feed"][-80:]
    return snap
