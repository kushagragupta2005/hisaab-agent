"""Run the fictional inbox delivery demo with a persistent dashboard."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time

from .audit import AuditLog, verify_log
from .config import load_dotenv
from .dashboard import DashboardServer
from .sandbox.server import SandboxServer


def _watch_environment(root: Path, sandbox_port: int) -> dict[str, str]:
    load_dotenv(root)
    env = dict(os.environ)
    env["HISAAB_LLM"] = env.get("HISAAB_LLM", "replay")
    if env["HISAAB_LLM"].lower() == "groq" and not env.get("GROQ_API_KEY"):
        env["HISAAB_LLM"] = "replay"
        print("Groq key not configured; using offline replay.", flush=True)
    env["HISAAB_SANDBOX_PORT"] = str(sandbox_port)
    env["HISAAB_OFFICIAL_OFFLINE"] = "1" if env["HISAAB_LLM"] == "replay" else env.get("HISAAB_OFFICIAL_OFFLINE", "0")
    env["PYTHONUNBUFFERED"] = "1"
    return env


def showtime(root: Path, *, delivery_interval: float = 4, cooling: float = 20, dashboard_port: int = 8765, sandbox_port: int = 8766, keep_open: bool = True) -> tuple[Path | None, Path | None]:
    root = root.resolve()
    source = root / "fixtures/household/inbox"
    ledger = root / "fixtures/household/ledger.json"
    if (root / ".hisaab-kill").exists():
        raise RuntimeError("kill flag is active; clear it before starting showtime")
    files = sorted(p for p in source.iterdir() if p.is_file())
    # The bank export must be available before subsequent bills are processed.
    files.sort(key=lambda p: (p.name != "bank-export.csv", p.name))
    if not files or not ledger.is_file():
        raise RuntimeError("fictional household inputs are missing")
    dashboard = DashboardServer(root, dashboard_port)
    probe = socket.socket()
    try:
        probe.bind(("127.0.0.1", sandbox_port))
    except BaseException:
        dashboard.server_close()
        raise
    finally:
        probe.close()
    # Preserve prior local state rather than deleting it. Never move traces.
    backup = root / "showtime-backups" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    for name in ("sandbox", "data", "outbox", "reports", "reminders"):
        path = root / name
        if path.is_symlink():
            dashboard.server_close()
            raise RuntimeError(f"refusing to reset symlink: {name}")
    backup.mkdir(parents=True)
    for name in ("sandbox", "data", "outbox", "reports", "reminders"):
        path = root / name
        if path.exists():
            shutil.move(str(path), str(backup / name))
    inbox = root / "data/showtime-inbox"
    inbox.mkdir(parents=True)
    existing = set((root / "traces").glob("audit-*.jsonl"))
    try:
        server = SandboxServer(root, ledger, sandbox_port, cooling=cooling)
    except BaseException:
        # Restore the prior state if a competing process claimed the port.
        for name in ("sandbox", "data", "outbox", "reports", "reminders"):
            saved = backup / name
            target = root / name
            if saved.exists() and not target.exists():
                shutil.move(str(saved), str(target))
        dashboard.server_close()
        raise
    threads = [threading.Thread(target=obj.serve_forever, kwargs={"poll_interval": .05}, daemon=True) for obj in (dashboard, server)]
    for thread in threads: thread.start()
    print(f"dashboard: http://127.0.0.1:{dashboard.server_port}", flush=True)
    env = _watch_environment(root, server.server_port)
    watcher = subprocess.Popen([sys.executable, "-m", "hisaab", "watch", "--root", str(root), "--inbox", str(inbox), "--interval", ".2", "--stop-after", str(len(files))], env=env)
    report = trace = None
    try:
        for index, source_file in enumerate(files):
            if (root / ".hisaab-kill").exists() or watcher.poll() is not None:
                break
            shutil.copy2(source_file, inbox / source_file.name)
            delivery = {"t": datetime.now().strftime("%H:%M:%S"), "kind": "info", "text": f"simulated mail delivery: {source_file.name}"}
            if not (root / ".hisaab-kill").exists():
                with (root / "data/showtime-deliveries.jsonl").open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(delivery) + "\n")
            print(delivery["text"], flush=True)
            if index + 1 < len(files):
                deadline = time.monotonic() + delivery_interval
                while time.monotonic() < deadline and not (root / ".hisaab-kill").exists() and watcher.poll() is None:
                    time.sleep(min(.1, max(0, deadline - time.monotonic())))
        watcher.wait()
        if watcher.returncode != 0 and not (root / ".hisaab-kill").exists():
            raise RuntimeError(f"watcher exited with status {watcher.returncode}")
        if not (root / ".hisaab-kill").exists() and watcher.returncode == 0:
            state_path = root / "data/watch-state.json"
            state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
            if not all(file.name in state.get("seen", {}) for file in files):
                raise RuntimeError("watcher stopped before every delivery was processed")
            run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            logs = sorted(set((root / "traces").glob("audit-*.jsonl")) - existing)
            trace = root / "traces" / f"audit-showtime-{run_id}.jsonl"
            combined = AuditLog(trace, "showtime-" + run_id)
            for path in logs:
                if (root / ".hisaab-kill").exists():
                    raise RuntimeError("kill switch activated during trace preparation")
                if not verify_log(path)[0]:
                    raise RuntimeError(f"child audit failed verification: {path.name}")
                for line in path.read_text(encoding="utf-8").splitlines():
                    if (root / ".hisaab-kill").exists():
                        raise RuntimeError("kill switch activated during trace preparation")
                    event = json.loads(line)
                    combined.append("CHILD", {"source": path.name, "sequence": event["sequence"]}, event)
            reports = sorted((root / "reports").glob("morning-*.md"))
            report = root / "reports" / f"morning-showtime-{run_id}.md"
            waiting = []
            sections = []
            for item in reports:
                if (root / ".hisaab-kill").exists():
                    raise RuntimeError("kill switch activated during report preparation")
                text = item.read_text(encoding="utf-8")
                if "## Waiting for you\n\n" in text:
                    waiting.extend(line for line in text.split("## Waiting for you\n\n", 1)[1].split("\n## ", 1)[0].splitlines() if line.startswith("- "))
                sections.append(f"## {item.name}\n\n{text}")
            if (root / ".hisaab-kill").exists():
                raise RuntimeError("kill switch activated during report preparation")
            report.write_text("# Hisaab showtime morning report\n\n## Waiting for you\n\n" + ("\n".join(waiting) if waiting else "No actions are awaiting approval.") + "\n\n" + "\n\n".join(sections) + "\n", encoding="utf-8")
            print(f"trace={trace.relative_to(root)}\nreport={report.relative_to(root)}", flush=True)
            print(report.read_text(encoding="utf-8"), flush=True)
        if keep_open:
            print("Dashboard remains available; press Ctrl-C to exit.", flush=True)
            while True: time.sleep(.5)
    except KeyboardInterrupt:
        if watcher.poll() is None:
            from .kill import request_kill
            request_kill(root)
            watcher.wait(timeout=10)
    finally:
        if watcher.poll() is None:
            watcher.terminate()
            watcher.wait(timeout=10)
        for obj in (dashboard, server): obj.shutdown(); obj.server_close()
        for thread in threads: thread.join(timeout=2)
    return trace, report
