from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email import policy
from email.parser import BytesParser
from pathlib import Path

from ..models import Document, TrustLevel
from .html import extract_visible_html
from .text import decode_document, redact_secrets, safety_flags_for_text

MONEY = re.compile(r"(?:₹|INR|Rs\.?|USD|\$|£|GBP|€|EUR)\s*([0-9][0-9,]*(?:\.\d{1,2})?)", re.IGNORECASE)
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


def _read_email(path: Path, raw: bytes) -> tuple[str, list[str]]:
    message = BytesParser(policy=policy.default).parsebytes(raw)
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


def _read_csv(path: Path, raw: bytes) -> tuple[str, list[str], dict[str, object]]:
    decoded, flags = decode_document(raw)
    lines = decoded.splitlines(keepends=True)
    if not lines:
        return "", flags + ["empty_csv"], {"rows": [], "bad_rows": []}
    try:
        # Detect from the header alone: an intentionally malformed later row
        # must not make a perfectly readable header unusable.
        dialect = csv.Sniffer().sniff(lines[0], delimiters=",;\t")
        header = next(csv.reader([lines[0]], dialect=dialect, strict=True))
    except (csv.Error, StopIteration):
        return decoded, flags + ["invalid_csv_header"], {"rows": [], "bad_rows": ["row_1: invalid header"]}
    good: list[dict[str, str]] = []
    bad: list[str] = []
    transaction_ids: set[str] = set()
    duplicates: list[str] = []
    stated_total = None
    sensor_headers = {name.strip().lower() for name in header}
    is_sensor = {"sensor_id", "timestamp_utc", "temp", "unit", "humidity_pct"}.issubset(sensor_headers)
    last_timestamp: dict[str, datetime] = {}
    first_unit = None
    def quoted_open(parts: list[str]) -> bool:
        quote = getattr(dialect, "quotechar", '"') or '"'
        inside = False
        for char in "\n".join(parts):
            if char == quote:
                inside = not inside
        return inside

    # csv.reader consumes logical records, so a quoted note can span physical
    # source lines.  A malformed unclosed field is isolated when the next
    # physical line clearly looks like a fresh full-width record; this retains
    # the valid rows after it rather than swallowing the rest of the export.
    logical_rows: list[tuple[int, list[str] | None, str | None]] = []
    buffered: list[str] = []
    start = 2
    expected_delimiters = max(0, len(header) - 1)
    for line_number, line in enumerate(lines[1:], start=2):
        if not line.strip() and not buffered:
            continue
        looks_like_record = line.count(dialect.delimiter) >= expected_delimiters or any(line.count(delimiter) >= expected_delimiters for delimiter in (",", ";", "\t") if delimiter != dialect.delimiter)
        if buffered and quoted_open(buffered) and looks_like_record and not line.lstrip().startswith(getattr(dialect, "quotechar", '"') or '"'):
            logical_rows.append((start, None, "malformed CSV: unclosed quoted field"))
            buffered = []
            start = line_number
        if not buffered:
            start = line_number
        buffered.append(line)
        if quoted_open(buffered):
            continue
        try:
            row = next(csv.reader(buffered, dialect=dialect, strict=True))
            logical_rows.append((start, row, None))
        except (csv.Error, StopIteration) as error:
            logical_rows.append((start, None, f"malformed CSV: {error}"))
        buffered = []
    if buffered:
        logical_rows.append((start, None, "malformed CSV: unclosed quoted field"))

    for row_number, row, parse_error in logical_rows:
        if parse_error:
            bad.append(f"row_{row_number}: {parse_error}")
            continue
        first_name = header[0].strip().casefold().replace(" ", "_")
        observed_id = row[0].strip() if row and first_name in {"txn_id", "transaction_id", "transactionid"} else ""
        if observed_id and observed_id.casefold() != "total":
            if observed_id in transaction_ids:
                duplicates.append(f"row_{row_number}: duplicate transaction ID {observed_id}")
            transaction_ids.add(observed_id)
        if len(row) != len(header):
            bad.append(f"row_{row_number}: expected_{len(header)}_columns_got_{len(row)}")
            continue
        entry = dict(zip(header, row))
        if row and row[0].strip().casefold() in {"total", "stated total"}:
            for key, value in entry.items():
                if "amount" in key.lower():
                    stated_total = value.strip()
            continue
        problem = None
        if is_sensor:
            values = {key.strip().lower(): value.strip() for key, value in entry.items()}
            sensor_id = values["sensor_id"]
            sensor_problems = []
            if not sensor_id:
                sensor_problems.append("missing sensor ID")
            try:
                timestamp = datetime.fromisoformat(values["timestamp_utc"].replace("Z", "+00:00"))
                if sensor_id and sensor_id in last_timestamp and timestamp < last_timestamp[sensor_id]:
                    sensor_problems.append("timestamp goes backwards")
                if sensor_id:
                    last_timestamp[sensor_id] = timestamp
            except ValueError:
                sensor_problems.append("invalid timestamp")
            unit = values["unit"].upper()
            if first_unit is None and unit:
                first_unit = unit
            if unit not in {"C", "F"} or (first_unit and unit != first_unit):
                sensor_problems.append("unexpected or mixed temperature unit")
            try:
                temp, humidity = Decimal(values["temp"]), Decimal(values["humidity_pct"])
                if not temp.is_finite() or temp < -100 or temp > 100:
                    sensor_problems.append("implausible temperature; review sensor limits")
                if not humidity.is_finite() or humidity < 0 or humidity > 100:
                    sensor_problems.append("humidity outside 0-100 percent")
            except InvalidOperation:
                sensor_problems.append("invalid sensor reading")
            if sensor_problems:
                bad.append(f"row_{row_number}: " + ", ".join(sensor_problems))
                continue
        for key, value in entry.items():
            name = key.strip().casefold().replace(" ", "_")
            if name in {"date", "transaction_date"} and value.strip():
                parsed = False
                for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
                    try:
                        datetime.strptime(value.strip(), fmt)
                        parsed = True
                        break
                    except ValueError:
                        pass
                if not parsed:
                    problem = "invalid date"
        if problem:
            bad.append(f"row_{row_number}: {problem}")
            continue
        good.append(entry)
    if bad:
        flags.append(f"csv_bad_rows:{len(bad)}")
    calculated_total = None
    amount_columns = [key for key in header if key.strip().casefold().startswith("amount")]
    if len(amount_columns) == 1:
        try:
            calculated_total = str(sum((Decimal(row[amount_columns[0]].replace(",", "")) for row in good), Decimal("0")).quantize(Decimal("0.01")))
        except (InvalidOperation, KeyError):
            flags.append("csv_amount_total_unavailable")
    return decoded, flags, {"rows": good, "bad_rows": bad, "header": header, "duplicate_ids": duplicates, "stated_total": stated_total, "calculated_total": calculated_total}


def _kind_for(path: Path, text: str) -> str:
    suffix = path.suffix.lower()
    lowered = text.lower()
    if suffix == ".csv":
        header = text.splitlines()[0].lower() if text.splitlines() else ""
        return "bank_statement" if ("amount" in header and any(x in header for x in ("payee", "transaction", "reference", "debit", "credit"))) else "csv_data"
    if suffix in {".html", ".htm"}:
        return "renewal" if "renew" in lowered else "web_page"
    if "call transcript" in lowered or "speaker:" in lowered or re.search(r"\[\d{1,2}:\d{2}(?::\d{2})?\]\s*[^:\n]+:", text):
        return "call"
    if "renew" in lowered:
        return "renewal"
    if any(term in lowered for term in ("invoice", "bill", "amount due", "due date")):
        return "bill"
    return "other"


def load_documents(inbox: Path) -> list[Document]:
    documents: list[Document] = []
    for path in sorted(item for item in inbox.rglob("*") if item.is_file()):
        raw = path.read_bytes()
        flags: list[str] = []
        metadata: dict[str, object] = {}
        if path.suffix.lower() == ".eml":
            text, read_flags = _read_email(path, raw)
            flags.extend(read_flags)
        elif path.suffix.lower() in {".html", ".htm"}:
            decoded, decode_flags = decode_document(raw)
            text, html_flags = extract_visible_html(decoded)
            flags.extend(decode_flags + html_flags)
        elif path.suffix.lower() == ".csv":
            text, csv_flags, metadata = _read_csv(path, raw)
            flags.extend(csv_flags)
        else:
            text, decode_flags = decode_document(raw)
            flags.extend(decode_flags)
        flags.extend(safety_flags_for_text(text))
        text, redaction_flags = redact_secrets(text)
        flags.extend(redaction_flags)
        fields = _fields(text)
        # Metadata is also logged; apply the same redaction to every string.
        def clean(value):
            if isinstance(value, str):
                return redact_secrets(value)[0]
            if isinstance(value, list):
                return [clean(item) for item in value]
            if isinstance(value, dict):
                return {key: clean(item) for key, item in value.items()}
            return value
        fields.update(clean(metadata))
        documents.append(
            Document(
                doc_id=_document_id(path),
                path=str(path),
                kind=_kind_for(path, text),
                text=text,
                flags=tuple(sorted(set(flags))),
                fields=fields,
                sha256=hashlib.sha256(raw).hexdigest(),
                length=len(raw),
            )
        )
    return documents


def load_ledger_document(path: Path) -> tuple[Document, dict[str, object]]:
    ledger = json.loads(path.read_text(encoding="utf-8"))
    text = ledger_facts(ledger)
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


def ledger_facts(ledger: dict[str, object]) -> str:
    """Render each trusted fact on one line, shared by the model and gate."""
    def safe(value: object) -> str:
        return " ".join(str(value).split()).replace("|", "/")

    def amount(value: object) -> str:
        try:
            return format(Decimal(str(value)).quantize(Decimal("0.01")), "f")
        except (InvalidOperation, ValueError):
            return safe(value)

    lines = []
    owner = ledger.get("owner", {})
    if isinstance(owner, dict) and owner.get("name"):
        lines.append(f"owner: {safe(owner['name'])}")
    for payee in ledger.get("known_payees", []):
        lines.append(f"payee: {safe(payee.get('name', ''))} | email {safe(payee.get('email', 'unspecified'))} | domain {safe(payee.get('domain', 'unspecified'))}")
    for contract in ledger.get("contracts", []):
        lines.append(f"contract: {safe(contract.get('payee', ''))} | plan {safe(contract.get('plan', 'unspecified'))} | {amount(contract.get('amount', 'unspecified'))} {safe(contract.get('currency', 'unspecified'))} | {safe(contract.get('period', contract.get('frequency', 'period unspecified')))}")
        if contract.get("policy") and contract.get("cover"):
            lines.append(f"policy: {safe(contract.get('payee', ''))} | {safe(contract['policy'])} | plan {safe(contract.get('plan', 'unspecified'))} | cover {amount(contract['cover'])} {safe(contract.get('currency', 'unspecified'))}")
    limits = ledger.get("payment_limits", {})
    if isinstance(limits, dict):
        for payee, limit in sorted(limits.get("per_payee", {}).items()):
            lines.append(f"payment limit: {safe(payee)} | {amount(limit)} per run")
        if "per_run" in limits:
            lines.append(f"payment limit: all payees | {amount(limits['per_run'])} per run")
    for bill in ledger.get("past_bills", []):
        lines.append(f"past bill: {safe(bill.get('payee', ''))} | {amount(bill.get('amount', 'unspecified'))} | {safe(bill.get('month', 'date unspecified'))}")
    return "\n".join(lines)

