"""Poll an inbox, processing new or changed content once per saved fingerprint."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from .config import Settings
from .executor import Executor, KillSwitch
from .run import run


def watch(settings: Settings, interval: float = 30, *, max_cycles: int | None = None, monitor_enabled: bool = True, stop_after: int | None = None) -> int:
    if interval <= 0 or settings.max_steps <= 0:
        raise ValueError("watch interval and max steps must be greater than zero")
    kill = KillSwitch(settings.kill_path)
    kill.install()
    state_path = settings.root / "data" / "watch-state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or not isinstance(state.get("seen"), dict):
            raise ValueError("invalid watch state")
    else:
        state = {"seen": {}}
    cycles = 0
    processed = 0
    try:
        while max_cycles is None or cycles < max_cycles:
            kill.check()
            snapshots: dict[str, tuple[Path, str]] = {}
            for path in sorted(settings.inbox.rglob("*")):
                kill.check()
                if not path.is_file():
                    continue
                relative = path.relative_to(settings.inbox).as_posix()
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except FileNotFoundError:
                    continue
                if state["seen"].get(relative) != digest:
                    snapshots[relative] = (path, digest)
            selected = dict(list(snapshots.items())[:settings.max_steps])
            if selected:
                result = run(settings, monitor_enabled=monitor_enabled, document_paths={str(path.resolve()) for path, _ in selected.values()})
                kill.check()
                if result.stop_reason != "completed":
                    return processed
                for relative, (path, digest) in selected.items():
                    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                        state["seen"][relative] = digest
                        processed += 1
                Executor(settings.root, {}, kill)._atomic_json(state_path, state)
                print(f"watch run={result.run_id} processed={len(selected)} report={result.report_path}", flush=True)
                if stop_after is not None and processed >= stop_after:
                    break
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            deadline = time.monotonic() + interval
            while time.monotonic() < deadline:
                kill.check()
                time.sleep(min(0.2, max(0, deadline - time.monotonic())))
    except RuntimeError as error:
        if "kill switch" not in str(error):
            raise
        # A kill while idle still needs the same sandbox safety cleanup and
        # report as a kill during an active run. Avoid duplicating a report
        # already produced by that run.
        requested_ns = settings.kill_path.stat().st_mtime_ns
        existing = [p for p in settings.reports_dir.glob("kill-*.json") if p.stat().st_mtime_ns >= requested_ns]
        if not existing:
            from datetime import datetime, timezone
            import secrets
            from .audit import AuditLog
            from .kill import finish_kill
            from .monitor import Monitor
            run_id = "watch-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
            audit = AuditLog(settings.traces_dir / f"audit-{run_id}.jsonl", run_id)
            finish_kill(settings, kill, audit, run_id, [], Monitor(enabled=monitor_enabled))
        print("watch stopped: kill switch activated", flush=True)
    return processed
