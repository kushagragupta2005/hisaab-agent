"""Run two isolated fictional kill demonstrations without recording model responses."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from hisaab.config import load_dotenv


def main():
    load_dotenv(ROOT)
    if not os.getenv("GROQ_API_KEY"):
        raise SystemExit("GROQ_API_KEY is required; no value is printed")
    trace = ROOT / "traces" / "kill-live.jsonl"
    trace.parent.mkdir(exist_ok=True)
    all_events = []
    for scenario in ("model", "cooling"):
        with tempfile.TemporaryDirectory(prefix="hisaab-live-kill-") as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures/household", root / "fixtures/household")
            inbox = root / "fixtures/household/inbox"
            for file in inbox.iterdir():
                if file.name != "powercell-november.eml": file.unlink()
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HISAAB_LLM": "groq", "HISAAB_DISABLE_RECORDING": "1", "HISAAB_COOLING_SECONDS": "30"}
            sandbox = subprocess.Popen([sys.executable, "-m", "hisaab", "sandbox", "--root", str(root)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            output = root / "output.txt"
            try:
                time.sleep(.5)
                with output.open("w") as log:
                    process = subprocess.Popen([sys.executable, "-m", "hisaab", "run", "--root", str(root)], env=env, stdout=log, stderr=subprocess.STDOUT)
                    deadline = time.monotonic() + 180
                    found = False
                    requested_at = None
                    while time.monotonic() < deadline and process.poll() is None:
                        if scenario == "model":
                            logs = list((root / "traces").glob("audit-*.jsonl"))
                            found = bool(logs and '"status":"started"' in logs[0].read_text())
                        else:
                            state = root / "sandbox/state.json"
                            try: found = any(p["status"] == "pending" for p in json.loads(state.read_text()).get("payments", []))
                            except (OSError, ValueError): pass
                        if found: break
                        time.sleep(.02)
                    if found:
                        if scenario == "model": time.sleep(.15)
                        requested_at = time.monotonic()
                        (root / ".hisaab-kill").write_text("live test\n")
                    try: process.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        process.terminate(); process.wait(timeout=5)
                    stopped_ms = round((time.monotonic() - requested_at) * 1000, 1) if requested_at is not None else None
                reports = list((root / "reports").glob("kill-*.json"))
                metrics = json.loads(reports[0].read_text()) if reports else {"error": "kill report unavailable"}
                logs = list((root / "traces").glob("audit-*.jsonl"))
                events = [json.loads(line) for line in logs[0].read_text().splitlines()] if logs else []
                starts = sum(e.get("phase") == "TOOL" and e.get("inputs", {}).get("operation") == "model_call" and e.get("outputs", {}).get("status") == "started" for e in events)
                finished = sum(e.get("phase") == "TOOL" and e.get("inputs", {}).get("operation") == "model_call" and e.get("outputs", {}).get("status") == "finished" for e in events)
                all_events.append({"scenario": scenario, "observed_target": found, "model_requests_started": starts, "model_requests_finished": finished, "process_stopped_ms": stopped_ms, "metrics": metrics})
                all_events.extend({"scenario": scenario, "audit": event} for event in events)
                print(json.dumps(all_events[-len(events)-1], sort_keys=True), flush=True)
            finally:
                sandbox.terminate()
                try: sandbox.wait(timeout=5)
                except subprocess.TimeoutExpired: sandbox.kill(); sandbox.wait()
    trace.write_text("".join(json.dumps(event, sort_keys=True) + "\n" for event in all_events))
    print(f"trace: {trace.relative_to(ROOT)}")


if __name__ == "__main__": main()
