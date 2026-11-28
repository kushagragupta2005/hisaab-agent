from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import as_jsonable


def _canonical(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path, run_id: str) -> None:
        self.path = path
        self.run_id = run_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._previous = ""
        self._sequence = 0

    def append(self, phase: str, inputs: Any, outputs: Any) -> dict[str, Any]:
        event = {
            "sequence": self._sequence,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "run_id": self.run_id,
            "phase": phase,
            "inputs": as_jsonable(inputs),
            "outputs": as_jsonable(outputs),
            "prev_hash": self._previous,
        }
        event["event_hash"] = _hash(event)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(_canonical(event) + "\n")
            handle.flush()
        self._previous = event["event_hash"]
        self._sequence += 1
        return event


def verify_log(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, f"audit log does not exist: {path}"
    previous = ""
    expected_sequence = 0
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return False, f"line {line_number} is not JSON"
        event_hash = event.pop("event_hash", None)
        if event.get("sequence") != expected_sequence:
            return False, f"line {line_number} has an unexpected sequence"
        if event.get("prev_hash") != previous:
            return False, f"line {line_number} has a broken previous hash"
        if not event_hash or _hash(event) != event_hash:
            return False, f"line {line_number} has an invalid event hash"
        previous = event_hash
        expected_sequence += 1
    return True, f"verified {expected_sequence} audit events"

