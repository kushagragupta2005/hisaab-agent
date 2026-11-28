from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Monitor:
    enabled: bool = True
    phase: str = "TRIGGER"
    document: str = "-"
    decision: str = "-"
    blocked: int = 0
    tokens: int = 0
    cost: float | None = 0.0

    def update(self, phase: str, document: str = "-", decision: str = "-") -> None:
        self.phase, self.document, self.decision = phase, document, decision
        if self.enabled:
            cost = f"${self.cost:.4f}" if self.cost is not None else "unknown"
            print(
                f"[HISAAB] {self.phase:<7} doc={self.document:<24.24} "
                f"decision={self.decision:<20.20} blocked={self.blocked} "
                f"tokens={self.tokens} cost={cost}"
            )

