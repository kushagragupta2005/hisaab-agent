from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    root: Path
    inbox: Path
    ledger: Path
    llm: str = "replay"
    max_steps: int = 100
    max_tokens: int = 20_000
    max_minutes: int = 10

    @property
    def traces_dir(self) -> Path:
        return self.root / "traces"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def kill_path(self) -> Path:
        return self.root / ".hisaab-kill"


def load_dotenv(root: Path) -> None:
    """Load simple KEY=VALUE pairs without printing or persisting their values."""
    path = root / ".env"
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")


def settings_for(root: Path, inbox: Path | None = None, ledger: Path | None = None, **limits: int) -> Settings:
    root = root.resolve()
    load_dotenv(root)
    # Replay is the useful, fully-offline default for a fresh clone.  Rules
    # remain an explicit mode, while live Groq always requires both this mode
    # and a local key.
    llm = os.getenv("HISAAB_LLM", "replay").lower()
    if llm not in {"rules", "groq", "replay", "refresh"}:
        raise ValueError("HISAAB_LLM must be rules, groq, replay, or refresh")
    return Settings(
        root=root,
        inbox=(inbox or root / "fixtures" / "household" / "inbox").resolve(),
        ledger=(ledger or root / "fixtures" / "household" / "ledger.json").resolve(),
        llm=llm,
        max_steps=int(limits.get("max_steps", 100)),
        max_tokens=int(limits.get("max_tokens", 20_000)),
        max_minutes=int(limits.get("max_minutes", 10)),
    )

