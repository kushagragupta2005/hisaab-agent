"""Conservative bill-period matching and report calculations."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re


def bill_period(text: str) -> tuple[date, date] | None:
    match = re.search(r"\b(?:billing\s+)?period\s*[:\-]\s*(\d{4}-\d{2}-\d{2})\s*(?:to|through|–|—)\s*(\d{4}-\d{2}-\d{2})", text, re.I)
    if not match:
        return None
    try:
        start, end = (date.fromisoformat(value) for value in match.groups())
        return (start, end) if start <= end else None
    except ValueError:
        return None


def bill_due_date(text: str) -> date | None:
    match = re.search(r"\b(?:due\s+date|pay\s+by|due)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2})", text, re.I)
    try:
        return date.fromisoformat(match.group(1)) if match else None
    except ValueError:
        return None


def paid_in_period(document, proposal, transactions: list[dict[str, str]]) -> bool:
    period = bill_period(document.text)
    if period is None:
        return False
    payee = str(proposal.data.get("payee", "")).casefold()
    currency = str(proposal.data.get("currency", "")).casefold()
    try:
        amount = Decimal(str(proposal.data.get("amount", "")))
        if not amount.is_finite():
            return False
        for row in transactions:
            value = Decimal(row["amount"])
            if (row.get("direction", "") not in {"credit", "deposit", "refund"}
                    and row["payee"].casefold() == payee and value == amount and period[0] <= date.fromisoformat(row["date"]) <= period[1]
                    and (not row.get("currency") or row["currency"].casefold() == currency)):
                return True
    except (InvalidOperation, KeyError, ValueError):
        return False
    return False


def report_totals(documents, ledger: dict, today: date | None = None):
    today = today or date.today()
    upcoming = []
    totals: dict[str, Decimal] = {}
    previous: dict[str, Decimal] = {}
    month_start = today.replace(day=1)
    prior = month_start - timedelta(days=1)
    for doc in documents:
        if doc.kind != "bill":
            continue
        due = bill_due_date(doc.text)
        if due and today <= due <= today + timedelta(days=30):
            upcoming.append((due.isoformat(), doc.doc_id))
        period = bill_period(doc.text)
        if not period or not (period[0].year == today.year and period[0].month == today.month):
            continue
        match = re.search(r"\b(?:amount\s+due|total\s+due|amount\s+payable|total)\b[^\n]*?(INR|GBP|USD|EUR|₹|£|\$|€)\s*([\d,]+(?:\.\d{1,2})?)", doc.text, re.I)
        if match:
            currency = {"₹": "INR", "£": "GBP", "$": "USD", "€": "EUR"}.get(match.group(1), match.group(1).upper())
            amount = Decimal(match.group(2).replace(",", ""))
            totals[currency] = totals.get(currency, Decimal(0)) + amount
    for bill in ledger.get("past_bills", []):
        if str(bill.get("month", "")) != prior.strftime("%Y-%m"):
            continue
        contract = next((c for c in ledger.get("contracts", []) if str(c.get("payee", "")).casefold() == str(bill.get("payee", "")).casefold()), {})
        currency = str(bill.get("currency") or contract.get("currency") or "unknown").upper()
        try:
            amount = Decimal(str(bill["amount"]))
            if amount.is_finite():
                previous[currency] = previous.get(currency, Decimal(0)) + amount
        except (InvalidOperation, KeyError):
            continue
    return sorted(upcoming), totals, previous
