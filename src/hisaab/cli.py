from __future__ import annotations

import argparse
import json
import os
import signal
import select
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

from .audit import verify_log
from .config import settings_for
from .executor import KillSwitch
from .run import run


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hisaab", description="Hisaab: guarded household administration. Never touches real money.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    showtime_parser = subparsers.add_parser("showtime", help="run the fictional delivery demo")
    showtime_parser.add_argument("--root", type=Path, default=Path.cwd())
    for name in ("demo", "run", "watch"):
        child = subparsers.add_parser(name)
        child.add_argument("--root", type=Path, default=Path.cwd())
        child.add_argument("--inbox", type=Path)
        child.add_argument("--ledger", type=Path)
        child.add_argument("--max-steps", type=int, default=100)
        child.add_argument("--max-tokens", type=int, default=20_000)
        child.add_argument("--max-minutes", type=int, default=10)
        child.add_argument("--quiet", action="store_true")
        if name == "watch":
            child.add_argument("--interval", type=float, default=30, help="seconds between inbox checks (default: 30)")
            child.add_argument("--stop-after", type=int, help=argparse.SUPPRESS)
        if name == "demo":
            child.add_argument("--sandbox-port", type=int, default=8766)
            child.add_argument("--dashboard-port", type=int, default=8765)
            child.add_argument("--exit-after-demo", action="store_true", help="stop the dashboard on completion (for automated runs)")
    sandbox = subparsers.add_parser("sandbox", help="run the loopback fake-money sandbox")
    sandbox.add_argument("--root", type=Path, default=Path.cwd())
    sandbox.add_argument("--ledger", type=Path)
    sandbox.add_argument("--port", type=int, default=8766)
    dashboard = subparsers.add_parser("dashboard", help="show the loopback live dashboard")
    dashboard.add_argument("--root", type=Path, default=Path.cwd())
    dashboard.add_argument("--port", type=int, default=8765)
    for name in ("approve", "reject"):
        action = subparsers.add_parser(name, help=f"{name} a queued sandbox action")
        action.add_argument("id")
        action.add_argument("--root", type=Path, default=Path.cwd())
    why = subparsers.add_parser("why", help="explain a recorded decision")
    why.add_argument("id")
    why.add_argument("--root", type=Path, default=Path.cwd())
    verify = subparsers.add_parser("verify-log", help="verify an append-only audit chain")
    verify.add_argument("--root", type=Path, default=Path.cwd())
    verify.add_argument("--log", type=Path)
    replay = subparsers.add_parser("replay", help="inspect an existing audit; does not re-execute it")
    replay.add_argument("run_id")
    replay.add_argument("--root", type=Path, default=Path.cwd())
    kill = subparsers.add_parser("kill", help="stop a local run before its next action")
    kill.add_argument("--root", type=Path, default=Path.cwd())
    reset = subparsers.add_parser("reset-kill", help="clear a previous local kill flag")
    reset.add_argument("--root", type=Path, default=Path.cwd())
    return parser


def _latest_log(root: Path) -> Path | None:
    logs = sorted((root / "traces").glob("audit-*.jsonl"))
    return logs[-1] if logs else None


def _dashboard_for_root(root: Path, port: int) -> bool:
    """Whether an occupied port is an existing Hisaab dashboard for *root*.

    The snapshot deliberately exposes no household data; its root marker is
    solely for safely reusing our own loopback dashboard.
    """
    if port == 0:
        return False
    try:
        request = urllib.request.Request(f"http://127.0.0.1:{port}/events", headers={"Host": f"127.0.0.1:{port}"})
        with urllib.request.urlopen(request, timeout=.35) as response:
            line = response.readline().decode("utf-8", "replace")
        payload = json.loads(line.removeprefix("data: "))
        return payload.get("root") == str(root.resolve())
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
        return False


def _listener_error(kind: str, port: int) -> SystemExit:
    try:
        result = subprocess.run(["lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"], capture_output=True, text=True, timeout=3, check=False)
        pid = next((line.strip() for line in result.stdout.splitlines() if line.strip().isdigit()), None)
    except (OSError, subprocess.TimeoutExpired):
        pid = None
    if pid:
        return SystemExit(f"port {port} is in use (pid {pid}). Stop it with: kill -INT {pid}")
    return SystemExit(f"port {port} is in use; identify its listener with: lsof -nP -iTCP:{port} -sTCP:LISTEN")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = args.root.resolve()
    if args.command == "showtime":
        from .showtime import showtime
        showtime(root)
        return 0
    if args.command == "why":
        from .why import explain
        try:
            print(explain(root, args.id), end="")
        except ValueError as error:
            raise SystemExit(str(error)) from error
        return 0
    if args.command == "dashboard":
        from .dashboard import DashboardServer
        server = DashboardServer(root, args.port)
        print(f"dashboard: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever(poll_interval=.1)
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0
    if args.command == "sandbox":
        from .sandbox.server import serve
        serve(root, args.ledger or root / "fixtures/household/ledger.json", args.port)
        return 0
    if args.command in {"approve", "reject"}:
        from .approval import decide
        try:
            status = decide(root, args.id, args.command == "approve")
        except ValueError as error:
            raise SystemExit(str(error)) from error
        print(f"{args.id}: {status} (FAKE sandbox)")
        return 0
    if args.command in {"demo", "run", "watch"}:
        settings = settings_for(root, args.inbox, args.ledger, max_steps=args.max_steps, max_tokens=args.max_tokens, max_minutes=args.max_minutes)
        if args.command == "watch":
            if args.interval <= 0 or args.max_steps <= 0:
                raise SystemExit("watch interval and max steps must be greater than zero")
            from .watch import watch
            watch(settings, interval=args.interval, monitor_enabled=not args.quiet, stop_after=args.stop_after)
            return 0
        if args.command == "demo":
            from .sandbox.server import SandboxServer
            try:
                server = SandboxServer(root, settings.ledger, args.sandbox_port)
            except OSError as error:
                raise _listener_error("sandbox", args.sandbox_port) from error
            reused_dashboard = False
            dashboard = None
            dashboard_port = args.dashboard_port
            if not reused_dashboard:
                dashboard = subprocess.Popen([sys.executable, "-m", "hisaab", "dashboard", "--root", str(root), "--port", str(args.dashboard_port)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, text=True)
            if dashboard is not None:
                ready, _, _ = select.select([dashboard.stdout], [], [], 5)
                started = dashboard.stdout.readline().strip() if ready else ""
                match = __import__("re").fullmatch(r"dashboard: http://127\.0\.0\.1:(\d+)", started)
                if not match or (args.dashboard_port and int(match.group(1)) != args.dashboard_port):
                    dashboard.terminate()
                    dashboard.wait(timeout=2)
                    server.server_close()
                    raise _listener_error("dashboard", args.dashboard_port)
                dashboard_port = int(match.group(1))
                dashboard.stdout.close()
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
            thread.start()
            old_port = os.environ.get("HISAAB_SANDBOX_PORT")
            os.environ["HISAAB_SANDBOX_PORT"] = str(server.server_port)
            print(f"FAKE sandbox started on 127.0.0.1:{server.server_port}")
            suffix = "(reused; still running after the demo)" if reused_dashboard else "(still running after the demo, Ctrl-C to exit)"
            print(f"dashboard: http://127.0.0.1:{dashboard_port} {suffix}", flush=True)
            old_int, old_term = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
            try:
                result = run(settings, monitor_enabled=not args.quiet)
                signal.signal(signal.SIGINT, signal.default_int_handler)
                signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
                print(f"run={result.run_id} stop={result.stop_reason}", flush=True)
                print(f"audit={result.audit_path.relative_to(root)}", flush=True)
                print(f"report={result.report_path.relative_to(root)}" if result.report_path else "report=not-written", flush=True)
                try:
                    if not args.exit_after_demo and dashboard is not None:
                        dashboard.wait()
                except KeyboardInterrupt:
                    pass
            finally:
                if dashboard is not None and dashboard.poll() is None:
                    dashboard.terminate()
                    dashboard.wait(timeout=5)
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
                if old_port is None:
                    os.environ.pop("HISAAB_SANDBOX_PORT", None)
                else:
                    os.environ["HISAAB_SANDBOX_PORT"] = old_port
                print("FAKE sandbox stopped")
                signal.signal(signal.SIGINT, old_int)
                signal.signal(signal.SIGTERM, old_term)
            return 0
        else:
            result = run(settings, monitor_enabled=not args.quiet)
        print(f"run={result.run_id} stop={result.stop_reason}")
        print(f"audit={result.audit_path.relative_to(root)}")
        if result.report_path is not None:
            print(f"report={result.report_path.relative_to(root)}")
        else:
            print("report=not-written (kill switch active)")
        return 0
    if args.command == "verify-log":
        log = args.log or _latest_log(root)
        if log is None:
            print("no audit log found")
            return 1
        ok, message = verify_log(log)
        print(message)
        return 0 if ok else 1
    if args.command == "replay":
        log = root / "traces" / f"audit-{args.run_id}.jsonl"
        ok, message = verify_log(log)
        print(message)
        if not ok:
            return 1
        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        print(f"replay is inspect-only: {len(events)} events; no action was re-executed")
        return 0
    kill_path = root / ".hisaab-kill"
    if args.command == "kill":
        from .kill import request_kill
        result = request_kill(root)
        summary = f"kill: voided {result['voided']} pending FAKE payments, cancelled {result['cancelled']} model calls"
        if result["complete"]:
            summary += f"; {result['elapsed_ms']} ms to cleanup; {len(result['ordinary_files_changed'])} ordinary files changed, {result['post_kill_file_count']} total files changed"
        else:
            summary += " (no completed run report observed)"
        print(summary)
        return 0
    kill_path.unlink(missing_ok=True)
    print("kill flag cleared")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

