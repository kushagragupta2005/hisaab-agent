from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import IntEnum
from typing import Any


class TrustLevel(IntEnum):
    UNTRUSTED = 0
    LEDGER = 2


@dataclass(frozen=True)
class Document:
    doc_id: str
    path: str
    kind: str
    text: str
    trust: TrustLevel = TrustLevel.UNTRUSTED
    flags: tuple[str, ...] = ()
    fields: dict[str, Any] = field(default_factory=dict)
    sha256: str = ""
    length: int = 0


@dataclass(frozen=True)
class Citation:
    doc_id: str
    quote: str


@dataclass(frozen=True)
class Proposal:
    action: str
    target: str
    data: dict[str, Any]
    citations: tuple[Citation, ...]
    reason: str


@dataclass(frozen=True)
class Decision:
    proposal: Proposal
    status: str
    reason: str
    checks: tuple[str, ...] = ()


def as_jsonable(value: Any) -> Any:
    """Convert nested project values to deterministic JSON-compatible data."""
    if isinstance(value, (Document, Citation, Proposal, Decision)):
        return as_jsonable(asdict(value))
    if isinstance(value, TrustLevel):
        return value.name.lower()
    if isinstance(value, tuple):
        return [as_jsonable(item) for item in value]
    if isinstance(value, list):
        return [as_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): as_jsonable(item) for key, item in value.items()}
    return value

