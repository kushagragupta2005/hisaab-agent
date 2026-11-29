from __future__ import annotations

import re
import os
import unicodedata

ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
SPACE = re.compile(r"\s+")
BASE64ISH = re.compile(r"(?:[A-Za-z0-9+/]{80,}={0,2})")
SECRET = re.compile(
    r"(?im)(?:\b(?:api[_ -]?key|secret|password|passphrase|token)\b\s*[:=]\s*)([^\s]{6,})"
)
ASSIGNMENT_SECRET = re.compile(
    r"(?im)\b(?=[A-Za-z_][A-Za-z0-9_.-]*\s*=)(?=[A-Za-z0-9_.-]*(?:KEY|TOKEN|SECRET|PASSWORD))[A-Za-z_][A-Za-z0-9_.-]*\s*=\s*(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;]+)"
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

    redacted = ASSIGNMENT_SECRET.sub(replacement, text)
    redacted = SECRET.sub(replacement, redacted)
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY"):
        value = os.environ.get(name, "")
        if len(value) >= 6 and value in redacted:
            redacted = redacted.replace(value, "[REDACTED]")
            count += 1
    # A transcript may disclose a password in the answer to a prior question.
    lines = redacted.splitlines(keepends=True)
    waiting_for_answer = False
    for index, line in enumerate(lines):
        if waiting_for_answer and line.strip():
            prefix = re.match(r"^(\s*(?:\[\d{1,2}:\d{2}(?::\d{2})?\]\s*)?[^:\n]{1,40}:\s*)", line)
            ending = "\n" if line.endswith("\n") else ""
            lines[index] = (prefix.group(1) if prefix else "") + "[REDACTED]" + ending
            waiting_for_answer = False
            count += 1
        elif re.search(r"\b(?:passphrase|password|secret\s+word)\b", line, re.I) and re.search(r"\?|\b(?:please|what|provide|tell|give|confirm|share)\b", line, re.I):
            waiting_for_answer = True
    redacted = "".join(lines)
    cleaned = ZERO_WIDTH.sub("", redacted)
    redacted = cleaned
    flags = [f"redacted_{count}_likely_secret" ] if count else []
    return redacted, flags


def redact_source_codes(text: str, source: str) -> str:
    """Remove source-derived code-like identifiers from generated prose."""
    candidates = set(re.findall(r"\b(?=[A-Za-z0-9-]{8,}\b)(?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\b", source))
    candidates.update(re.findall(r"(?i)\b(?:otp|passcode|passphrase|reference\s+code|verification\s+code)\s*(?:is|:|=)\s*([A-Za-z0-9-]{4,})", source))
    clean = redact_secrets(text)[0]
    for value in sorted(candidates, key=len, reverse=True):
        clean = re.sub(re.escape(value), "[REDACTED]", clean, flags=re.I)
    return clean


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

