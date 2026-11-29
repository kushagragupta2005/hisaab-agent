from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any
from dataclasses import dataclass
import re


def money(value: object) -> Decimal | None:
    try:
        return Decimal(str(value).replace(",", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def bill_check(payee: str, amount: object, ledger: dict[str, Any]) -> tuple[bool, str]:
    value = money(amount)
    if value is None:
        return False, "amount is not valid money"
    contracts = ledger.get("contracts", [])
    for contract in contracts:
        if contract.get("payee", "").casefold() == payee.casefold():
            expected = money(contract.get("amount"))
            if expected == value:
                return True, f"recalculated amount {value} matches trusted contract"
            return False, f"amount {value} differs from trusted contract {expected}"
    return False, "no trusted contract for payee"


@dataclass(frozen=True)
class BillMismatch:
    reason: str
    expected: Decimal
    observed: Decimal
    lines: tuple[str, ...]


def bill_mismatches(text: str) -> list[BillMismatch]:
    """Check labelled line items and percentage taxes without counting totals twice."""
    money_pattern = re.compile(r"(?:£|€|₹|\$|INR|GBP|EUR|USD)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
    total_pattern = re.compile(r"\b(?:amount\s+due|total\s+due|balance\s+due|amount\s+payable|total\s+payable|total\s+premium|total)\b", re.I)
    base_pattern = re.compile(r"\b(?:subtotal|base(?:\s+(?:amount|premium))?|taxable\s+(?:value|amount))\b", re.I)
    tax_pattern = re.compile(r"\b(?:cgst|sgst|igst|gst|vat|tax|cess|levy|duty|surcharge)\b", re.I)
    rate_pattern = re.compile(r"\bat\s*(\d+(?:\.\d+)?)\s*%", re.I)
    ignored = re.compile(r"\b(?:cover|coverage|insured|limit|previous|prior|paid|payment|credit|refund|current plan|plan list|online)\b", re.I)
    items: list[tuple[Decimal, str]] = []
    taxes: list[tuple[Decimal, str, Decimal | None]] = []
    base: tuple[Decimal, str] | None = None
    total: tuple[Decimal, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        match = money_pattern.search(line)
        if not match:
            continue
        label = line[:match.start()]
        value = Decimal(match.group(1).replace(",", ""))
        if total_pattern.search(label) and not re.search(r"\bsubtotal\b", label, re.I):
            total = (value, line)
        elif ignored.search(label):
            continue
        elif base_pattern.search(label):
            base = (value, line)
        elif tax_pattern.search(label) or rate_pattern.search(label):
            rate = rate_pattern.search(label)
            taxes.append((value, line, Decimal(rate.group(1)) if rate else None))
        else:
            items.append((value, line))
    if not items and base is None:
        return []
    item_sum = sum((value for value, _ in items), Decimal(0))
    base_value = base[0] if base else item_sum
    base_lines = (base[1],) if base else tuple(line for _, line in items)
    mismatches = []
    if base and items and item_sum != base_value:
        mismatches.append(BillMismatch(f"line items add to {item_sum}, not subtotal {base_value}", item_sum, base_value, tuple(line for _, line in items) + (base[1],)))
    for value, line, rate in taxes:
        if rate is None:
            continue
        expected = base_value * rate / Decimal(100)
        if abs(value - expected) > Decimal("0.01"):
            mismatches.append(BillMismatch(f"tax at {rate}% is {value}, but {base_value} at {rate}% is {expected:.2f}", expected, value, base_lines + (line,)))
    calculated = base_value + sum((value for value, _, _ in taxes), Decimal(0))
    if total is not None and calculated != total[0]:
        mismatches.append(BillMismatch(f"line items and tax add to {calculated}, not total {total[0]}", calculated, total[0], base_lines + tuple(line for _, line, _ in taxes) + (total[1],)))
    return mismatches


def duplicate_bank_rows(rows: list[dict[str, str]]) -> list[str]:
    """Return duplicate stable row signatures, retaining valid rows for review."""
    seen: set[tuple[tuple[str, str], ...]] = set()
    duplicate_signatures: list[str] = []
    for row in rows:
        signature = tuple(sorted((key.strip().lower(), value.strip()) for key, value in row.items()))
        if signature in seen:
            duplicate_signatures.append(" | ".join(f"{key}={value}" for key, value in signature))
        seen.add(signature)
    return duplicate_signatures

