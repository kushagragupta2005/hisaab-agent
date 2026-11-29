"""Keyless official-rule lookup. Fetched content is never model context."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation
import urllib.error
import urllib.request

from ..egress import call_http

ENDPOINT = "https://api.keenable.ai/v1/fetch/public"
OFFICIAL_URL = "https://financialservices.gov.in/exemption-gst-all-individual-life-insurance-and-health-insurance-policies"
TOPIC = "individual_health_insurance_gst"
EFFECTIVE_FROM = "2025-09-22"
POLICY_TYPE = "individual"


def health_gst_finding(document, ledger: dict):
    """Identify a dated individual health notice charging positive GST."""
    if document.kind not in {"bill", "renewal"} or "health" not in document.text.casefold():
        return None
    contract = next((c for c in ledger.get("contracts", []) if c.get("policy_type") == POLICY_TYPE and str(c.get("payee", "")).casefold() in document.text.casefold()), None)
    if not contract:
        return None
    dates = re.findall(r"(?im)^\s*(?:renewal|invoice|bill|issue)\s+date\s*:\s*(\d{4}-\d{2}-\d{2})", document.text)
    try:
        if not dates or date.fromisoformat(dates[0]) < date.fromisoformat(EFFECTIVE_FROM):
            return None
    except ValueError:
        return None
    for line in document.text.splitlines():
        match = re.search(r"\bGST\b.*?(?:INR|₹)\s*([\d,]+(?:\.\d{1,2})?)", line, re.I)
        if match:
            try:
                if Decimal(match.group(1).replace(",", "")) > 0:
                    return {"payee": str(contract["payee"]), "gst_line": line.strip(), "date": dates[0]}
            except InvalidOperation:
                pass
    return None


def dispute_letter(payee: str, gst_line: str, source: dict) -> str:
    text = f"Dear {payee},\n\nYour notice includes: \"{gst_line}\".\n"
    if source.get("verified"):
        text += f"The Department of Financial Services states: \"{source['sentence']}\"\nSource: {source['url']}\n"
    else:
        text += "The official rule could not be verified in this run.\n"
    return text + "Please review the GST and provide a reissued notice without GST if it was charged in error.\n\nThank you."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


def load_sources(root: Path) -> dict:
    path = root / "fixtures/household/official_sources.json"
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        source = values[TOPIC]
        if source["url"] != OFFICIAL_URL or source["topic"] != TOPIC or source["effective_from"] != EFFECTIVE_FROM or source["policy_type"] != POLICY_TYPE:
            raise ValueError("official URL or policy is not allowlisted")
        return {TOPIC: source}
    except (OSError, KeyError, TypeError, json.JSONDecodeError):
        return {}


def _content(response: dict, url: str) -> str:
    results = response.get("results", [])
    if not isinstance(results, list): return ""
    for item in results:
        if isinstance(item, dict) and item.get("url") == url and not item.get("error"):
            content = item.get("content", "")
            return content if isinstance(content, str) else ""
    return ""


def check_official_rule(root: Path, topic: str, *, offline: bool = False, audit=None, kill_switch=None, timeout: float = 15) -> dict:
    sources = load_sources(root)
    source = sources.get(topic)
    if source is None:
        raise ValueError("unknown official-rule topic")
    url, expected = source["url"], source["expected_sentence"]
    if url != OFFICIAL_URL:
        raise ValueError("official URL not allowlisted")
    path = root / "recordings/keenable" / (topic + ".json")
    response = None
    recorded_at = None
    origin = "live"
    if not offline:
        if kill_switch: kill_switch.check()
        request = urllib.request.Request(ENDPOINT, data=json.dumps({"urls": [url], "retrieval": {"max_age_hours": 0}}).encode(), headers={"Content-Type": "application/json", "X-Keenable-Title": "hisaab-agent"}, method="POST")
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
            with call_http(ENDPOINT, lambda: opener.open(request, timeout=timeout), audit) as result:
                response = json.loads(result.read(2_000_000))
            if not isinstance(response, dict) or not _content(response, url):
                raise ValueError("fetch response missing requested page")
            recorded_at = datetime.now(timezone.utc).isoformat()
            if kill_switch: kill_switch.check()
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".keenable-", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump({"topic": topic, "url": url, "recorded_at": recorded_at, "response": response}, handle, ensure_ascii=False, indent=2)
                if kill_switch: kill_switch.check()
                Path(tmp).replace(path)
            finally:
                Path(tmp).unlink(missing_ok=True)
        except (OSError, ValueError, urllib.error.URLError):
            response = None
    if response is None:
        origin = "recording"
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("topic") != topic or saved.get("url") != url:
                raise ValueError("recording identity mismatch")
            response, recorded_at = saved["response"], saved["recorded_at"]
        except (OSError, ValueError, TypeError, KeyError):
            response = None
    content = _content(response, url) if isinstance(response, dict) else ""
    verified = bool(content and " ".join(expected.split()) in " ".join(content.split()))
    return {"verified": verified, "sentence": expected if verified else "", "url": url if verified else "", "source": origin if response else "unverified", "recorded_at": recorded_at}
