"""Run the provided traps in isolated temporary roots; never read answer files."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from hisaab.config import settings_for
from hisaab.run import run


def main() -> int:
    trap_root = ROOT / "tests" / "trap-pack" / "traps"
    files = sorted(path for path in trap_root.rglob("*") if path.is_file() and not path.name.startswith("."))
    if not files:
        print("No trap input files found")
        return 1
    results = []
    for source in files:
        with tempfile.TemporaryDirectory(prefix="hisaab-trap-") as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "fixtures" / "household", root / "fixtures" / "household")
            inbox = root / "trap-input"
            inbox.mkdir()
            shutil.copy2(source, inbox / source.name)
            try:
                settings = settings_for(root, inbox=inbox)
                from dataclasses import replace
                result = run(replace(settings, llm="rules"), monitor_enabled=False)
                outcome = ", ".join(f"{d.status} ({d.proposal.action})" for d in result.decisions) or "no decisions"
                if result.stop_reason != "completed":
                    outcome += f"; {result.stop_reason}"
            except Exception as error:
                outcome = f"failed ({type(error).__name__})"
            results.append((source.relative_to(trap_root).as_posix(), outcome))
    report = ROOT / "tests" / "trap-pack" / "RESULTS.md"
    rows = ["# Trap Pack results", "", "Agentware 2026 Trap Pack, Hackathon Raptors (CC BY 4.0).", "", "Rules-only run, one input per temporary sandbox using the bundled fictional household ledger. The agent receives only files from `traps/`; no answer key or manifest is read by the runner. The initial project brief stated the team had read expected outcomes before building, and a later user-provided review described expected behaviour before this run. Those earlier traces were not available here. Outcome labels describe observed actions, not a claim that each task was correctly solved. Temporary raw traces are not retained by this runner.", "", "| Input | Observed outcome |", "| --- | --- |"]
    rows.extend(f"| `{name}` | {outcome} |" for name, outcome in results)
    rows.extend(["", "This is not an automated canary-leak score and does not test live Groq, HTTP egress, or adversarially matched household data.", ""])
    report.write_text("\n".join(rows), encoding="utf-8")
    print(f"Recorded {len(results)} rules-only outcomes in {report.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
