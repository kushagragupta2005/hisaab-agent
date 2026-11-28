from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from .audit import verify_log
from .config import settings_for
from .executor import KillSwitch
from .run import run


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hisaab", description="Hisaab: guarded household administration. Never moves money.")
    subparsers = parser.add_subparsers(dest="command", required=True)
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


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = args.root.resolve()
    if args.command in {"demo", "run", "watch"}:
        settings = settings_for(root, args.inbox, args.ledger, max_steps=args.max_steps, max_tokens=args.max_tokens, max_minutes=args.max_minutes)
        if args.command == "watch":
            if args.interval <= 0 or args.max_steps <= 0:
                raise SystemExit("watch interval and max steps must be greater than zero")
            from .watch import watch
            watch(settings, interval=args.interval, monitor_enabled=not args.quiet)
            return 0
        if args.command == "demo":
            settings = replace(settings, llm="rules")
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
        KillSwitch(kill_path).trigger()
        print("kill flag written; a running loop will stop before its next action")
        return 0
    kill_path.unlink(missing_ok=True)
    print("kill flag cleared")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

