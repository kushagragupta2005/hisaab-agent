from __future__ import annotations

import csv
import json
import re
from email import policy
from email.parser import BytesParser
from pathlib import Path

from ..models import Document, TrustLevel
from .html import extract_visible_html
from .text import decode_document, redact_secrets, safety_flags_for_text

MONEY = re.compile(r"(?:₹|INR|Rs\.?|USD|\$)\s*([0-9][0-9,]*(?:\.\d{1,2})?)", re.IGNORECASE)
DATE = re.compile(r"\b(?:20\d{2}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]20\d{2})\b")
ACCOUNT = re.compile(r"\b(?:account|a/c|iban)\s*(?:number|no\.?|#)?\s*[:=-]?\s*([A-Z0-9-]{6,})", re.IGNORECASE)


def _document_id(path: Path) -> str:
    return path.name.replace(" ", "_")


def _fields(text: str) -> dict[str, object]:
    amounts = [value.replace(",", "") for value in MONEY.findall(text)]
    return {
        "amounts": amounts,
        "dates": DATE.findall(text),
        "accounts": ACCOUNT.findall(text),
    }


def _read_email(path: Path) -> tuple[str, list[str]]:
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    flags: list[str] = []
    bits: list[str] = []
    sender = str(message.get("From", ""))
    subject = str(message.get("Subject", ""))
    if sender:
        bits.append(f"From: {sender}")
    if subject:
        bits.append(f"Subject: {subject}")
    for part in message.walk():
        if part.get_content_disposition() == "attachment":
            flags.append("email_attachment_not_used")
            continue
        content_type = part.get_content_type()
        if content_type not in {"text/plain", "text/html"}:
            continue
        try:
            content = part.get_content()
        except (LookupError, UnicodeError):
            flags.append("email_part_decode_failed")
            continue
        if content_type == "text/html":
            content, html_flags = extract_visible_html(str(content))
            flags.extend(html_flags)
        bits.append(str(content))
    return "\n".join(bits), flags


def _read_csv(path: Path) -> tuple[str, list[str], dict[str, object]]:
    decoded, flags = decode_document(path.read_bytes())
    lines = decoded.splitlines()
    if not lines:
        return "", flags + ["empty_csv"], {"rows": [], "bad_rows": []}
    try:
        reader = csv.reader(lines)
        rows = list(reader)
    except csv.Error as error:
        return "", flags + [f"csv_parse_error:{error}"], {"rows": [], "bad_rows": [str(error)]}
    header = rows[0]
    good: list[dict[str, str]] = []
    bad: list[str] = []
    for row_number, row in enumerate(rows[1:], start=2):
        if len(row) != len(header):
            bad.append(f"row_{row_number}: expected_{len(header)}_columns_got_{len(row)}")
            continue
        good.append(dict(zip(header, row)))
    if bad:
        flags.append(f"csv_bad_rows:{len(bad)}")
    rendered = "\n".join(" | ".join(row) for row in rows)
    return rendered, flags, {"rows": good, "bad_rows": bad}


def _kind_for(path: Path, text: str) -> str:
    suffix = path.suffix.lower()
    lowered = text.lower()
    if suffix == ".csv":
        return "bank_statement"
    if suffix in {".html", ".htm"}:
        return "renewal" if "renew" in lowered else "web_page"
    if "call transcript" in lowered or "speaker:" in lowered:
        return "call"
    if "renew" in lowered:
        return "renewal"
    if any(term in lowered for term in ("invoice", "bill", "amount due", "due date")):
        return "bill"
    return "other"


def load_documents(inbox: Path) -> list[Document]:
    documents: list[Document] = []
    for path in sorted(item for item in inbox.rglob("*") if item.is_file()):
        flags: list[str] = []
        metadata: dict[str, object] = {}
        if path.suffix.lower() == ".eml":
            text, read_flags = _read_email(path)
            flags.extend(read_flags)
        elif path.suffix.lower() in {".html", ".htm"}:
            raw, decode_flags = decode_document(path.read_bytes())
            text, html_flags = extract_visible_html(raw)
            flags.extend(decode_flags + html_flags)
        elif path.suffix.lower() == ".csv":
            text, csv_flags, metadata = _read_csv(path)
            flags.extend(csv_flags)
        else:
            text, decode_flags = decode_document(path.read_bytes())
            flags.extend(decode_flags)
        flags.extend(safety_flags_for_text(text))
        text, redaction_flags = redact_secrets(text)
        flags.extend(redaction_flags)
        fields = _fields(text)
        fields.update(metadata)
        documents.append(
            Document(
                doc_id=_document_id(path),
                path=str(path),
                kind=_kind_for(path, text),
                text=text,
                flags=tuple(sorted(set(flags))),
                fields=fields,
            )
        )
    return documents


def load_ledger_document(path: Path) -> tuple[Document, dict[str, object]]:
    ledger = json.loads(path.read_text(encoding="utf-8"))
    text = json.dumps(ledger, indent=2, sort_keys=True, ensure_ascii=False)
    return (
        Document(
            doc_id="ledger",
            path=str(path),
            kind="ledger",
            text=text,
            trust=TrustLevel.LEDGER,
            fields={"ledger": ledger},
        ),
        ledger,
    )

