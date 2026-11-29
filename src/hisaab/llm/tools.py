"""Bounded, read-only lookup tools over this run's trusted inputs."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Callable


TOOL_NAMES = ("lookup_payee", "past_bills", "bank_transactions", "check_official_rule")
TOOL_SCHEMAS = [{"type": "function", "function": {"name": name, "description": description, "parameters": {"type": "object", "properties": {"payee": {"type": "string", "description": "Exact known payee name"}}, "required": ["payee"], "additionalProperties": False}}} for name, description in (
    ("lookup_payee", "Look up a known payee and its ledger contracts."),
    ("past_bills", "Look up past bills for a known payee in the ledger."),
    ("bank_transactions", "Look up already parsed bank transactions for a known payee."),
)]
TOOL_SCHEMAS.append({"type": "function", "function": {"name": "check_official_rule", "description": "Check a trusted official rule by topic.", "parameters": {"type": "object", "properties": {"topic": {"type": "string", "enum": ["individual_health_insurance_gst"]}}, "required": ["topic"], "additionalProperties": False}}})


def safe_transactions(documents) -> list[dict[str, str]]:
    rows = []
    for document in documents:
        if document.kind not in {"bank_statement", "csv_data"}:
            continue
        for raw in document.fields.get("rows", []):
            values = {str(k).strip().casefold().replace(" ", "_"): str(v).strip() for k, v in raw.items()}
            payee = values.get("payee", "")
            stamp = values.get("date", values.get("transaction_date", ""))
            amount = values.get("amount", "")
            try:
                try:
                    stamp = date.fromisoformat(stamp).isoformat()
                except ValueError:
                    stamp = next(datetime.strptime(stamp, fmt).date().isoformat() for fmt in ("%d/%m/%Y", "%Y/%m/%d") if _valid_date(stamp, fmt))
                number = Decimal(amount.replace(",", ""))
                if not number.is_finite():
                    continue
            except (ValueError, InvalidOperation, StopIteration):
                continue
            if payee:
                currency = values.get("currency", "").upper()
                row = {"payee": payee, "date": stamp, "amount": str(number), "currency": currency if re.fullmatch(r"[A-Z]{3}", currency) else ""}
                direction = values.get("direction", values.get("type", "")).casefold()
                if direction in {"debit", "credit", "payment", "deposit", "refund", "withdrawal"}:
                    row["direction"] = direction
                rows.append(row)
    return rows


def _valid_date(value: str, fmt: str) -> bool:
    try:
        datetime.strptime(value, fmt)
        return True
    except ValueError:
        return False


class ToolSession:
    def __init__(self, ledger: dict[str, Any], transactions: list[dict[str, str]], audit: Callable | None = None, official: Callable | None = None):
        self.ledger, self.transactions, self.audit = ledger, transactions, audit
        self.official = official
        self.events: list[dict[str, Any]] = []

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if len(self.events) >= 4:
            raise RuntimeError("per-document tool call limit reached")
        if name == "check_official_rule":
            topic = arguments.get("topic") if isinstance(arguments, dict) else None
            if topic != "individual_health_insurance_gst" or set(arguments) != {"topic"} or self.official is None:
                result = {"error": "unknown official-rule topic"}
                clean_arguments = {"topic": "unknown"}
            else:
                result = self.official(topic)
                clean_arguments = {"topic": topic}
            event = {"tool": name, "arguments": clean_arguments, "result": result}
            self.events.append(event)
            if self.audit: self.audit(event)
            return result
        requested = arguments.get("payee", "") if isinstance(arguments, dict) else ""
        payee = next((str(item.get("name", "")) for item in self.ledger.get("known_payees", []) if isinstance(requested, str) and requested.casefold() == str(item.get("name", "")).casefold()), "")
        result: dict[str, Any]
        if name not in TOOL_NAMES or not payee or set(arguments) != {"payee"}:
            result = {"error": "unknown tool or payee, or invalid arguments"}
        elif name == "lookup_payee":
            result = {"payee": payee, "contracts": [{k: c[k] for k in ("payee", "amount", "currency", "plan", "period") if k in c} for c in self.ledger.get("contracts", []) if str(c.get("payee", "")).casefold() == payee.casefold()]}
        elif name == "past_bills":
            result = {"payee": payee, "bills": [{k: b[k] for k in ("payee", "amount", "currency", "month") if k in b} for b in self.ledger.get("past_bills", []) if str(b.get("payee", "")).casefold() == payee.casefold()]}
        else:
            result = {"payee": payee, "transactions": [r for r in self.transactions if r["payee"].casefold() == payee.casefold()]}
        event = {"tool": name if name in TOOL_NAMES else "unknown", "arguments": {"payee": payee or "unknown"}, "result": result}
        self.events.append(event)
        if self.audit:
            self.audit(event)
        return result
