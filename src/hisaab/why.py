"""Explain recorded decisions without re-executing them."""
from __future__ import annotations

import json
from pathlib import Path

from .audit import verify_log


def explain(root: Path, query: str) -> str:
    root = root.resolve()
    state_path = root / "data/state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    queue = state.get("approval_queue", [])
    selected = next((item for item in queue if item.get("id") == query), None)
    target = selected.get("target") if selected else query
    traces = sorted((root / "traces").glob("audit-*.jsonl"), key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in traces:
        valid, _ = verify_log(path)
        if not valid:
            continue
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        plan = next((event for event in events if event.get("phase") == "PLAN" and event.get("inputs", {}).get("doc_id") == target), None)
        if not plan:
            continue
        if selected and selected.get("run_id") and selected["run_id"] != plan.get("run_id"):
            continue
        run_id = plan["run_id"]
        reports = list((root / "reports").glob(f"morning-*-{run_id}.md"))
        lines = [f"Document: {target}", f"SHA256: {plan['inputs'].get('sha256', 'unavailable')}", f"Verified audit: {path}"]
        if selected:
            lines.append(f"Action ID: {query}")
        lines.extend(["", "Decision, citations, ledger facts, gate rules and reasons:"])
        if reports:
            content = reports[0].read_text(encoding="utf-8")
            sections = [part for part in content.split("\n### ") if f"`{target}`" in part.split("\n", 1)[0]]
            lines.extend("### " + part.strip() for part in sections)
            if not sections:
                lines.append("Not available in this report.")
        else:
            lines.append("Morning report not available.")
        lines.extend(["", "Tool calls and recorded sandbox responses:"])
        selected_events = [event for event in events if event.get("phase") in {"TOOL", "BANK", "VERIFY"} and (event.get("inputs", {}).get("document") == target or target in json.dumps(event.get("outputs", {}), ensure_ascii=False))]
        lines.extend(json.dumps({"phase": event["phase"], "inputs": event["inputs"], "outputs": event["outputs"]}, ensure_ascii=False, sort_keys=True) for event in selected_events)
        if not selected_events:
            lines.append("None recorded for this document.")
        return "\n".join(lines) + "\n"
    raise ValueError(f"No verified decision found for {query}")
