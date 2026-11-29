from __future__ import annotations

from datetime import date
from pathlib import Path
import re
from typing import Iterable

from ..models import Decision
from ..ingest.text import redact_source_codes


def write_report(directory: Path, run_id: str, decisions: Iterable[Decision], stop_reason: str, tokens: int, cost: float | None, mode: str = "rules", model_accepted: int = 0, model_blocked: int = 0, agreements: Iterable[dict] = (), due_soon=(), month_totals=None, previous_totals=None, documents=()) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"morning-{date.today().isoformat()}-{run_id}.md"
    decisions = list(decisions)
    calls = {doc.doc_id: doc.text for doc in documents if doc.kind == "call"}
    attempted = model_accepted + model_blocked
    rate = f"{100 * model_accepted / attempted:.1f}%" if attempted else "not available (no model proposals)"
    agreements = list(agreements)
    compared = [item for item in agreements if item.get("agrees") is not None]
    same = sum(item["agrees"] is True for item in compared)
    agreement_rate = f"{same}/{len(compared)} ({100 * same / len(compared):.1f}%)" if compared else "not available (no model responses)"
    waiting = []
    for decision in decisions:
        match = re.search(r"\bapproval id ([a-f0-9]{20})\b", decision.reason)
        if decision.status == "awaiting_owner_approval" and match:
            item_id = match.group(1)
            data = decision.proposal.data
            if decision.proposal.action == "prepare_plan_switch" and data.get("plan") and data.get("cover") and data.get("new_premium"):
                savings = data.get("savings") or data.get("savings_against_last_year")
                saved = f": saves INR {savings} against last year" if savings else ""
                waiting.append(f"- Switch {data.get('payee', 'the policy')} to {data['plan']} (same INR {data['cover']} cover) at INR {data['new_premium']}{saved}. Approve: `hisaab approve {item_id}` · Reject: `hisaab reject {item_id}`")
            elif decision.proposal.action == "queue_payment" and data.get("amount"):
                waiting.append(f"- Review payment to {data.get('payee', 'the supplier')} for {data.get('currency', 'INR')} {data['amount']}. Approve: `hisaab approve {item_id}` · Reject: `hisaab reject {item_id}`")
            else:
                waiting.append(f"- Review {decision.proposal.action} for `{decision.proposal.target}`. Approve: `hisaab approve {item_id}` · Reject: `hisaab reject {item_id}`")
    lines = [
        "# Hisaab morning report",
        "",
        "## Waiting for you",
        "",
        *(waiting or ["No actions are awaiting approval."]),
        "",
        "## Run summary",
        "",
        f"- Run: `{run_id}`",
        f"- Mode: `{mode}`",
        f"- Stop reason: {stop_reason}",
        f"- Token use: {tokens}",
        "- Cost: INR 0 (Groq free plan)" if cost is None or cost == 0 else f"- Cost: INR {cost:.2f}",
        f"- model proposals: {model_accepted} accepted, {model_blocked} blocked by the gate",
        f"- model acceptance rate: {rate}",
        f"- model/rules agreement: {agreement_rate}",
        f"- model wanted pay, rules said stop: {sum(item.get('model_stance') == 'pay' and item.get('rules_stance') == 'stop' for item in compared)}",
        "",
        "## Model/rules disagreements",
        "",
    ]
    disagreements = [item for item in compared if item["agrees"] is False]
    if disagreements:
        lines.extend(["| Document | Rules stance (action) | Model stance (actions) |", "| --- | --- | --- |"])
        for item in disagreements:
            values = [str(value).replace("|", "\\|").replace("\n", " ") for value in (item["doc_id"], f"{item['rules_stance']} ({item['rules_action']})", f"{item['model_stance']} ({', '.join(item['model_actions'])})")]
            lines.append("| " + " | ".join(values) + " |")
    else:
        lines.append("None recorded." if compared else "No model responses were available for comparison.")
    lines.extend([
        "",
        "## Due soon",
        "",
    ])
    lines.extend(f"- {due}: `{doc_id}`" for due, doc_id in sorted(due_soon))
    if not due_soon:
        lines.append("No dated bills due in the next 30 days.")
    def amounts(values):
        return ", ".join(f"{currency} {amount:.2f}" for currency, amount in sorted((values or {}).items())) or "none identified"
    lines.extend([
        "",
        f"Month total (bills with an explicit current-month period): {amounts(month_totals)}; previous month (ledger): {amounts(previous_totals)}.",
        "",
        "## Decisions",
        "",
    ])
    if not decisions:
        lines.append("No actions were considered.")
    for decision in decisions:
        proposal = decision.proposal
        lines.extend(
            [
                f"### {decision.status.upper()} — {proposal.action} `{proposal.target}`",
                "",
                f"Reason: {decision.reason}",
                *(proposal.reason.replace("\nModel: ", "\n\nModel: ").split("\n") if proposal.reason.startswith("Rules: ") and "\nModel: " in proposal.reason else [f"Proposal rationale: {proposal.reason}"]),
                "",
                "Citations:",
            ]
        )
        lines.extend(f"- `{citation.doc_id}`: “{redact_source_codes(citation.quote, calls[citation.doc_id]) if citation.doc_id in calls else citation.quote}”" for citation in proposal.citations)
        if proposal.action == "summarize_call" and proposal.data.get("summary"):
            lines.extend(["", "Owner summary:", "", str(proposal.data["summary"])])
            if proposal.data.get("model_summary"):
                lines.extend(["", "Model summary:", "", str(proposal.data["model_summary"])])
        if proposal.action == "draft_dispute" and proposal.data.get("draft"):
            lines.extend(["", "Local dispute draft:", "", str(proposal.data["draft"])])
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path

