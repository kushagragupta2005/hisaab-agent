"""Conservative same-cover health-policy comparison and switch draft."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

from ..models import Citation, Proposal


def health_switch_proposal(document, ledger_document, ledger):
    if document.kind != "renewal":
        return None
    lines = [line.strip() for line in document.text.splitlines() if line.strip()]
    policy_line = next((line for line in lines if re.fullmatch(r"Policy type:\s*.+", line, re.I)), None)
    cover_line = next((line for line in lines if re.fullmatch(r"Cover:\s*INR\s*[\d,]+(?:\.\d{1,2})?", line, re.I)), None)
    date_line = next((line for line in lines if re.fullmatch(r"Renewal date:\s*\d{4}-\d{2}-\d{2}", line, re.I)), None)
    base_line = next((line for line in lines if re.fullmatch(r"Base premium:\s*INR\s*[\d,]+(?:\.\d{1,2})?", line, re.I)), None)
    total_line = next((line for line in lines if re.fullmatch(r"Total premium:\s*INR\s*[\d,]+(?:\.\d{1,2})?", line, re.I)), None)
    gst_line = next((line for line in lines if re.fullmatch(r"GST\s+at\s*[\d.]+%:\s*INR\s*[\d,]+(?:\.\d{1,2})?", line, re.I)), None)
    if not all((policy_line, cover_line, date_line, base_line, total_line)):
        return None
    policy = policy_line.split(":", 1)[1].strip()
    date_value = date_line.split(":", 1)[1].strip()
    try:
        date.fromisoformat(date_value)
        cover = Decimal(re.search(r"INR\s*([\d,.]+)", cover_line, re.I).group(1).replace(",", ""))
        base = Decimal(re.search(r"INR\s*([\d,.]+)", base_line, re.I).group(1).replace(",", ""))
        total = Decimal(re.search(r"INR\s*([\d,.]+)", total_line, re.I).group(1).replace(",", ""))
    except (ValueError, InvalidOperation, AttributeError):
        return None
    candidates = [c for c in ledger.get("contracts", []) if str(c.get("payee", "")).casefold() in document.text.casefold() and str(c.get("policy", "")).casefold() == policy.casefold() and str(c.get("currency", "")).upper() == "INR"]
    if len(candidates) != 1:
        return None
    contract = candidates[0]
    try:
        if cover <= 0 or Decimal(str(contract.get("cover"))) != cover:
            return None
    except (InvalidOperation, TypeError):
        return None
    pattern = re.compile(r"^(?P<plan>[^:,]+?)(?P<current>\s*\(current plan\))?,\s*cover\s+INR\s*(?P<cover>[\d,]+(?:\.\d{1,2})?)\s*:\s*INR\s*(?P<price>[\d,]+(?:\.\d{1,2})?)$", re.I)
    options = []
    for line in lines:
        match = pattern.fullmatch(line)
        if match:
            try:
                options.append((match.group("plan").strip(), bool(match.group("current")), Decimal(match.group("cover").replace(",", "")), Decimal(match.group("price").replace(",", "")), line))
            except InvalidOperation:
                return None
    current = [x for x in options if x[1] and x[0].casefold() == str(contract.get("plan", "")).casefold() and x[2] == cover and x[3] == base]
    alternatives = [x for x in options if not x[1] and x[2] == cover and 0 < x[3] < base]
    if len(current) != 1 or not alternatives:
        return None
    alternative = min(alternatives, key=lambda x: x[3])
    past = [b for b in ledger.get("past_bills", []) if str(b.get("payee", "")).casefold() == str(contract["payee"]).casefold() and str(b.get("currency", "")).upper() == "INR" and str(b.get("paid_date", "")).startswith(str(int(date_value[:4]) - 1))]
    if len(past) != 1:
        return None
    try:
        previous = Decimal(str(past[0]["amount"]))
        if previous <= 0: return None
    except (KeyError, InvalidOperation):
        return None
    ledger_quote = next((line for line in ledger_document.text.splitlines() if line.startswith("policy:") and str(contract["payee"]).casefold() in line.casefold()), None)
    past_quote = next((line for line in ledger_document.text.splitlines() if line.startswith("past bill:") and str(contract["payee"]).casefold() in line.casefold() and f"{previous:.2f}" in line), None)
    if not ledger_quote or not past_quote: return None
    def pct(value): return ((value - previous) * 100 / previous).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    def percent(value):
        rounded = abs(pct(value))
        return str(int(rounded)) if rounded == rounded.to_integral() else str(rounded)
    def money(value): return f"{value:.2f}"
    quotes = {"policy": policy_line, "current_plan": current[0][4], "new_plan": alternative[4], "cover": cover_line, "new_premium": alternative[4], "effective_date": date_line, "base_premium": base_line, "total_premium": total_line, "ledger_policy": ledger_quote, "previous_premium": past_quote}
    if gst_line: quotes["gst"] = gst_line
    data = {"payee": contract["payee"], "policy": policy, "current_plan": current[0][0], "plan": alternative[0], "cover": money(cover), "new_premium": money(alternative[3]), "effective_date": date_value, "previous_premium": money(previous), "base_premium": money(base), "total_premium": money(total), "savings": money(previous - alternative[3]), "quotes": quotes}
    gst_detail = f", including {gst_line} under dispute," if gst_line else ""
    reason = (f"Last year INR {money(previous)}; base INR {money(base)} is about {percent(base)}% {'lower' if base < previous else 'higher'}; "
              f"total INR {money(total)}{gst_detail} is about {percent(total)}% {'higher' if total > previous else 'lower'}. "
              f"Same-cover {alternative[0]} is INR {money(alternative[3])}, saving INR {money(previous-alternative[3])} against last year; approval required.")
    citations = tuple(Citation(document.doc_id, quote) for quote in dict.fromkeys(value for key, value in quotes.items() if key not in {"ledger_policy", "previous_premium"})) + (Citation("ledger", ledger_quote), Citation("ledger", past_quote))
    return Proposal("prepare_plan_switch", document.doc_id, data, citations, reason)
