from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any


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

