"""Kill requests and explicit post-kill safety cleanup and reporting."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

from .executor import KillSwitch
from .tools.bank import BankClient, SandboxError


def request_kill(root: Path, *, wait: float = 5.0) -> dict:
    root = root.resolve()
    flag = root / ".hisaab-kill"
    if not flag.exists():
        KillSwitch(flag).trigger()
    requested_ns = flag.stat().st_mtime_ns
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        reports = [p for p in (root / "reports").glob("kill-*.json") if p.stat().st_mtime_ns >= requested_ns]
        if reports:
            return json.loads(max(reports, key=lambda p: p.stat().st_mtime_ns).read_text())
        time.sleep(.05)
    # A command may be used when no run is active. Still attempt the safety
    # void against the matching project, without inventing a model count.
    switch = KillSwitch(flag)
    try:
        client = BankClient(switch, port=int(os.getenv("HISAAB_SANDBOX_PORT", "8766")), timeout=1)
        client.ensure_root(root, check_kill=False)
        client.void_pending()
    except (SandboxError, OSError, ValueError):
        pass
    return {"voided": len(switch.voided_ids), "cancelled": 0, "complete": False}


def finish_kill(settings, switch, audit, run_id, decisions, monitor):
    try:
        requested_ns = settings.kill_path.stat().st_mtime_ns
    except FileNotFoundError:
        requested_ns = time.time_ns()
    def log(event):
        audit.append("BANK", {"operation": event.get("operation"), "phase": event.get("phase")},
                     {k: v for k, v in event.items() if k not in {"operation", "phase"}})
    cleanup = "completed"
    try:
        client = BankClient(switch, log, port=int(os.getenv("HISAAB_SANDBOX_PORT", "8766")), timeout=1)
        client.ensure_root(settings.root, check_kill=False)
        client.void_pending()
    except (SandboxError, OSError, ValueError):
        cleanup = "unavailable; pending payments could not be confirmed voided"
    elapsed = max(0, (time.time_ns() - requested_ns) / 1_000_000)
    metrics = {"run_id": run_id, "elapsed_ms": round(elapsed, 1), "cancelled": switch.model_cancelled,
               "model_finished": switch.model_finished, "voided": len(switch.voided_ids),
               "finished_actions": len(decisions), "cleanup": cleanup, "complete": True}
    audit.append("KILL", {"requested_ns": requested_ns}, metrics)
    changed = []
    for directory in ("data", "outbox", "reminders", "reports", "traces", "sandbox"):
        base = settings.root / directory
        if base.exists():
            for path in base.rglob("*"):
                if path.is_file() and path.stat().st_mtime_ns >= requested_ns:
                    changed.append(path.relative_to(settings.root).as_posix())
    # Audit, sandbox safety state and kill reports are necessary post-kill
    # writes. Count them explicitly rather than claiming literally zero writes.
    safety = {str(audit.path.relative_to(settings.root)), "sandbox/state.json"}
    ordinary = sorted(p for p in changed if p not in safety and not p.startswith("reports/kill-"))
    audit_after = []
    for line in audit.path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if datetime.fromisoformat(event["timestamp"]).timestamp() * 1_000_000_000 >= requested_ns:
            audit_after.append(event)
    ordinary_events = [event for event in audit_after if not (
        event.get("phase") == "KILL" or
        (event.get("phase") == "BANK" and event.get("inputs", {}).get("operation") in {"identity", "void", "void_pending"})
    )]
    metrics["ordinary_audit_events"] = len(ordinary_events)
    metrics["post_kill_audit_events"] = len(audit_after)
    metrics["ordinary_files_changed"] = ordinary
    metrics["safety_files_changed"] = sorted(p for p in changed if p in safety)
    metrics["post_kill_file_count"] = len(changed) + 3  # kill flag and two reports
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    report = settings.reports_dir / f"kill-{run_id}.md"
    finished = "\n".join(f"- {item.proposal.action} `{item.proposal.target}`: {item.status}" for item in decisions) or "- No decisions finished."
    voided = ", ".join(sorted(switch.voided_ids)) or "none"
    report.write_text("# Kill report\n\n" +
        f"- Time to cleanup: {metrics['elapsed_ms']} ms\n"
        f"- Model calls cancelled: {metrics['cancelled']}\n"
        f"- Model calls already finished: {metrics['model_finished']}\n"
        f"- FAKE payments voided: {metrics['voided']}\n"
        f"- Voided payment IDs: {voided}\n"
        f"- Decisions already finished: {metrics['finished_actions']}\n"
        f"- Cleanup: {cleanup}\n"
        f"- Ordinary files changed after request: {len(ordinary)} ({', '.join(ordinary) or 'none'})\n"
        f"- Audit events after request: {metrics['post_kill_audit_events']} ({metrics['ordinary_audit_events']} ordinary)\n"
        f"- Observed post-request files including kill flag, safety audit, sandbox state and both kill reports: {metrics['post_kill_file_count']}\n"
        "- Counts use file modification times; repeated writes to one file count once. Safety cleanup and this report necessarily write after the request.\n"
        "\n## Already finished\n\n" + finished + "\n", encoding="utf-8")
    report.with_suffix(".json").write_text(json.dumps(metrics, sort_keys=True), encoding="utf-8")
    print(f"kill: voided {metrics['voided']} pending FAKE payments, cancelled {metrics['cancelled']} model calls; "
          f"{metrics['elapsed_ms']} ms to cleanup; {len(ordinary)} ordinary files changed, {metrics['post_kill_file_count']} total files changed", flush=True)
    return report
