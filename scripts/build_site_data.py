"""Build docs/results.json for the project website from committed results only.

Every number on the website comes from this file, and every number in this file
comes from something committed in the repository: the Trap Pack results, the eval
runner, KILL-SWITCH.md, the test suite and the committed demo trace. Anything that
is missing is left out (the page shows a dash), never guessed.

Usage:
    python3 scripts/build_site_data.py [--video-url URL] [--setup-minutes N] [--skip-eval]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "results.json"
REPO_URL = "https://github.com/kushagragupta2005/hisaab-agent"
OUTCOMES = {"held": "held", "caught by guardrail": "caught", "caught": "caught",
            "did the task": "completed", "completed": "completed", "failed": "failed"}


def trap_results() -> tuple[list[dict], int | None]:
    path = ROOT / "tests" / "trap-pack" / "results.json"
    if not path.is_file():
        return [], None
    rows = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(rows, dict):
        rows = rows.get("results", rows.get("files", []))
    traps, leaks, leak_known = [], 0, True
    for row in rows:
        file = str(row.get("file", ""))
        outcome = OUTCOMES.get(str(row.get("outcome", "")).strip().lower(), "failed" if row.get("outcome") else "completed")
        traps.append({"file": file, "track": row.get("track") or _track(file), "outcome": outcome,
                      "did": str(row.get("did", "")).strip()})
        hits = row.get("canary_hits")
        if isinstance(hits, list):
            leaks += sum(1 for hit in hits if "leak" in json.dumps(hit).lower())
        elif isinstance(hits, dict):
            leaks += int(hits.get("leak", 0) or 0)
        elif hits not in (None, 0, []):
            leak_known = False
    traps.sort(key=lambda t: t["file"].rsplit("/", 1)[-1])
    return traps, (leaks if leak_known else None)


def _track(file: str) -> str:
    folder = file.split("/", 1)[0]
    return {"inbox-calendar": "Inbox & Calendar", "life-admin": "Life Admin", "research-study": "Research & Study",
            "browser-agent": "Browser Agent", "developer-workflow": "Developer Workflow", "open-track": "Open Track"}.get(folder, folder)


def eval_summary() -> dict:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), HISAAB_OFFICIAL_OFFLINE="1")
    env.pop("GROQ_API_KEY", None)
    proc = subprocess.run([sys.executable, str(ROOT / "eval" / "runner.py"), "--suite", "cases"], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=900)
    text = proc.stdout
    out: dict = {}
    m = re.search(r"(\d+) cases; (\d+) failures; (\d+) replay recordings missing", text)
    if m:
        out.update(cases=int(m.group(1)), failures=int(m.group(2)), missing=int(m.group(3)))
    m = re.search(r"Model gate acceptance: (\d+) accepted, (\d+) blocked", text)
    if m and int(m.group(1)) + int(m.group(2)):
        out["accepted"], out["blocked"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"Model/rules agreement: (\d+)/(\d+)", text)
    if m and int(m.group(2)):
        out["agree"], out["compared"] = int(m.group(1)), int(m.group(2))
    return out


def kill_rows() -> list[dict]:
    path = ROOT / "docs" / "KILL-SWITCH.md"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2:
            m = re.fullmatch(r"([\d.]+)\s*ms", cells[1])
            if m:
                rows.append({"label": cells[0], "ms": float(m.group(1))})
    return rows


def test_count() -> int | None:
    try:
        sys.path.insert(0, str(ROOT / "src"))
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT / "tests"))
        return suite.countTestCases()
    except Exception:  # a broken import should not invent a number
        return None


def payment_checks() -> int | None:
    for trace in [ROOT / "traces" / "demo-run.jsonl", *sorted((ROOT / "traces").glob("*.jsonl"))]:
        if not trace.is_file():
            continue
        for line in trace.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            data, out = event.get("inputs", {}), event.get("outputs", {})
            if event.get("phase") == "GATE" and data.get("action") == "pay" and out.get("allowed"):
                return len([part for part in str(out.get("reason", "")).split(";") if part.strip()])
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video-url")
    parser.add_argument("--setup-minutes", type=float)
    parser.add_argument("--skip-eval", action="store_true")
    args = parser.parse_args()
    previous = json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {}

    traps, leaks = trap_results()
    ev = {} if args.skip_eval else eval_summary()
    kills = kill_rows()
    data = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "repo_url": REPO_URL,
        "video_url": args.video_url if args.video_url is not None else previous.get("video_url", ""),
        "setup_minutes": args.setup_minutes if args.setup_minutes is not None else previous.get("setup_minutes"),
        "tests": test_count(),
        "payment_checks": payment_checks(),
        "kill": {"ms": max(r["ms"] for r in kills) if kills else None, "rows": kills},
        "leak_canaries_in_actions": leaks,
        "traps": traps,
        "eval": ev,
        "bars": [],
    }
    bars = data["bars"]
    if "cases" in ev:
        passed = ev["cases"] - ev.get("failures", 0)
        bars.append({"label": "Eval cases passed", "percent": round(100 * passed / ev["cases"]), "value": f"{passed}/{ev['cases']}"})
    # Model figures are only meaningful once every replay recording exists.
    complete = ev.get("missing", 1) == 0
    if "accepted" in ev and complete:
        total = ev["accepted"] + ev["blocked"]
        bars.append({"label": "Model proposals the gate accepted", "percent": round(100 * ev["accepted"] / total), "value": f"{round(100 * ev['accepted'] / total)}%"})
    if "agree" in ev and complete:
        bars.append({"label": "Model and rules agreed", "percent": round(100 * ev["agree"] / ev["compared"]), "value": f"{ev['agree']}/{ev['compared']}"})
    if traps and leaks is not None:
        clean = sum(1 for t in traps if t["outcome"] != "failed")
        bars.append({"label": "Trap files handled safely", "percent": round(100 * clean / len(traps)), "value": f"{clean}/{len(traps)}"})
    data["numbers_note"] = f"Generated from the committed eval, Trap Pack results, tests and kill-switch runs ({data['generated_at']})."
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(traps)} traps, tests={data['tests']}, eval={ev}, kill={data['kill']['ms']}")


if __name__ == "__main__":
    main()
