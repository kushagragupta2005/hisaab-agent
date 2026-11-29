"""Validate all application HTTP destinations before a connection is made."""
from urllib.parse import urlsplit


def check_egress(url: str, audit=None) -> None:
    parsed = urlsplit(url)
    allowed = ((parsed.scheme == "https" and parsed.hostname in {"api.groq.com", "api.keenable.ai"})
               or (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"))
    if not allowed or parsed.username is not None or parsed.password is not None:
        if audit:
            audit({"operation": "egress_blocked", "host": parsed.hostname or "invalid"})
        raise ValueError("outbound HTTP destination is not allowed")
    if audit:
        audit({"operation": "egress_allowed", "host": parsed.hostname})


def call_http(url: str, send, audit=None):
    """The single entry point for application HTTP requests."""
    check_egress(url, audit)
    return send()
