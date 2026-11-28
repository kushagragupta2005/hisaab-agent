from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterable

from ..models import Decision


def write_report(directory: Path, run_id: str, decisions: Iterable[Decision], stop_reason: str, tokens: int, cost: float | None, mode: str = "rules", model_accepted: int = 0, model_blocked: int = 0) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"morning-{date.today().isoformat()}-{run_id}.md"
    decisions = list(decisions)
    attempted = model_accepted + model_blocked
    rate = f"{100 * model_accepted / attempted:.1f}%" if attempted else "not available (no model proposals)"
    lines = [
        "# Hisaab morning report",
        "",
        f"- Run: `{run_id}`",
        f"- Mode: `{mode}`",
        f"- Stop reason: {stop_reason}",
        f"- Token use: {tokens}",
        f"- Estimated cost: {'unknown' if cost is None else f'${cost:.4f}'}",
        f"- model proposals: {model_accepted} accepted, {model_blocked} blocked by the gate",
        f"- model acceptance rate: {rate}",
        "",
        "## Decisions",
        "",
    ]
    if not decisions:
        lines.append("No actions were considered.")
    for decision in decisions:
        proposal = decision.proposal
        lines.extend(
            [
                f"### {decision.status.upper()} — {proposal.action} `{proposal.target}`",
                "",
                f"Reason: {decision.reason}",
                f"Proposal rationale: {proposal.reason}",
                "",
                "Citations:",
            ]
        )
        lines.extend(f"- `{citation.doc_id}`: “{citation.quote}”" for citation in proposal.citations)
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path

