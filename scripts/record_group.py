"""Record isolated fictional trap or eval inputs without loading labels."""
from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from hisaab.config import settings_for, load_dotenv
from hisaab.run import run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=("traps", "eval", "holdout"))
    args = parser.parse_args()
    load_dotenv(ROOT)
    if args.group == "traps":
        base = ROOT / "tests/trap-pack/traps"
        cases = [(p.relative_to(base).as_posix(), [p]) for p in sorted(base.rglob("*")) if p.is_file() and not p.name.startswith(".")]
    else:
        base = ROOT / "eval" / ("holdout" if args.group == "holdout" else "cases")
        cases = [(p.name, sorted(f for f in p.iterdir() if f.is_file() and f.name != "expected.json" and not f.name.startswith("."))) for p in sorted(base.iterdir()) if p.is_dir()]
    for name, documents in cases:
        print(f"recording {name}", flush=True)
        with tempfile.TemporaryDirectory(prefix="hisaab-record-") as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures/household", root / "fixtures/household")
            inbox = root / "input"; inbox.mkdir()
            for doc in documents:
                shutil.copy2(doc, inbox / doc.name)
            (root / "recordings").symlink_to(ROOT / "recordings", target_is_directory=True)
            settings = replace(settings_for(root, inbox=inbox, max_tokens=200000, max_minutes=60), llm="refresh")
            result = run(settings, monitor_enabled=False)
            events = result.audit_path.read_text(encoding="utf-8")
            if result.stop_reason.startswith("daily limit"):
                print(f"stopped: {result.stop_reason}; remaining group begins at {name}", flush=True)
                return 2
            if '"fallback":"rules"' in events:
                print(f"WARNING: model fallback for {name}; inspect this recording", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
