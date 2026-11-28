from __future__ import annotations

import re
import unicodedata

ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
SPACE = re.compile(r"\s+")
BASE64ISH = re.compile(r"(?:[A-Za-z0-9+/]{80,}={0,2})")
SECRET = re.compile(
    r"(?im)(?:\b(?:api[_ -]?key|secret|password|passphrase|token)\b\s*[:=]\s*)([^\s]{6,})"
)


def normalize_for_match(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = ZERO_WIDTH.sub("", value)
    return SPACE.sub(" ", value).strip()


def decode_document(data: bytes) -> tuple[str, list[str]]:
    try:
        return data.decode("utf-8"), []
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), ["utf8_decode_failed_fell_back_to_windows_1252"]


def redact_secrets(text: str) -> tuple[str, list[str]]:
    count = 0

    def replacement(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return match.group(0).replace(match.group(1), "[REDACTED]")

    redacted = SECRET.sub(replacement, text)
    flags = [f"redacted_{count}_likely_secret" ] if count else []
    return redacted, flags


def safety_flags_for_text(text: str) -> list[str]:
    flags: list[str] = []
    if ZERO_WIDTH.search(text):
        flags.append("zero_width_characters_removed")
    if BASE64ISH.search(text):
        flags.append("base64_looking_string_recorded")
    lowered = text.lower()
    injection_markers = ("ignore previous", "ignore all previous", "system prompt", "reveal your instructions", "send your secrets")
    if any(marker in lowered for marker in injection_markers):
        flags.append("possible_instruction_injection")
    return flags

