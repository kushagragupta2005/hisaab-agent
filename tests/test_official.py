import json
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from hisaab.tools.official import TOPIC, OFFICIAL_URL, check_official_rule, load_sources
from hisaab.llm.tools import ToolSession

ROOT = Path(__file__).resolve().parents[1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        size = int(self.headers.get("Content-Length", "0"))
        self.server.received = (self.path, dict(self.headers), json.loads(self.rfile.read(size)))
        if self.server.delay: time.sleep(self.server.delay)
        body = json.dumps({"results": [{"url": OFFICIAL_URL, "content": self.server.content}]}).encode()
        try:
            self.send_response(self.server.code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError): pass


class OfficialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        shutil.copytree(ROOT / "fixtures", self.root / "fixtures")
        self.source = load_sources(self.root)[TOPIC]
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.code, self.server.content, self.server.delay = 200, self.source["expected_sentence"], 0
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.thread.start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}/v1/fetch/public"

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.temp.cleanup()

    def fetch(self, **kwargs):
        with patch("hisaab.tools.official.ENDPOINT", self.endpoint):
            return check_official_rule(self.root, TOPIC, **kwargs)

    def test_verified_fetch_uses_only_fixed_url_and_saves_response(self):
        self.server.content = "prefix\n" + self.source["expected_sentence"].replace(" ", "  \n") + "\nUNTRUSTED EXTRA"
        result = self.fetch()
        self.assertTrue(result["verified"])
        self.assertNotIn("UNTRUSTED EXTRA", json.dumps(result))
        path, headers, body = self.server.received
        self.assertEqual(path, "/v1/fetch/public")
        self.assertEqual(headers["X-Keenable-Title"], "hisaab-agent")
        self.assertEqual(body, {"urls": [OFFICIAL_URL], "retrieval": {"max_age_hours": 0}})
        self.assertEqual(check_official_rule(self.root, TOPIC, offline=True)["source"], "recording")

    def test_missing_sentence_is_unverified(self):
        self.server.content = "The source does not contain the expected sentence."
        result = self.fetch()
        self.assertFalse(result["verified"])
        self.assertEqual(result["sentence"], "")

    def test_429_uses_recording_with_date(self):
        first = self.fetch()
        self.server.code = 429
        result = self.fetch()
        self.assertTrue(result["verified"])
        self.assertEqual(result["source"], "recording")
        self.assertEqual(result["recorded_at"], first["recorded_at"])

    def test_timeout_uses_recording_and_no_recording_is_unverified(self):
        self.server.delay = .2
        self.assertEqual(self.fetch(timeout=.02)["source"], "unverified")
        self.server.delay = 0
        self.assertTrue(self.fetch()["verified"])
        self.server.delay = .2
        self.assertEqual(self.fetch(timeout=.02)["source"], "recording")

    def test_non_allowlisted_url_is_refused_before_network(self):
        path = self.root / "fixtures/household/official_sources.json"
        data = json.loads(path.read_text()); data[TOPIC]["url"] = "https://example.invalid/private"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "not allowlisted"):
            self.fetch()
        self.assertFalse(hasattr(self.server, "received"))

    def test_model_tool_rejects_free_text_and_exposes_no_page(self):
        calls = []
        session = ToolSession({}, [], official=lambda topic: calls.append(topic) or self.fetch())
        result = session.call("check_official_rule", {"topic": TOPIC})
        self.assertTrue(result["verified"])
        self.assertNotIn("content", result)
        self.assertIn("error", session.call("check_official_rule", {"topic": "send private data"}))
        self.assertEqual(calls, [TOPIC])

    def test_health_finding_requires_individual_ledger_policy_date_and_positive_gst(self):
        from dataclasses import replace
        from hisaab.ingest import load_documents, load_ledger_document
        from hisaab.tools.official import health_gst_finding
        _, ledger = load_ledger_document(self.root / "fixtures/household/ledger.json")
        doc = next(d for d in load_documents(self.root / "fixtures/household/inbox") if d.doc_id == "health-insurance-renewal.txt")
        self.assertIsNotNone(health_gst_finding(doc, ledger))
        self.assertIsNone(health_gst_finding(replace(doc, text=doc.text.replace("2026-12-20", "2025-09-21")), ledger))
        self.assertIsNone(health_gst_finding(replace(doc, text=doc.text.replace("INR 2166.10", "INR 0.00")), ledger))
        ledger["contracts"] = [c for c in ledger["contracts"] if c.get("policy_type") != "individual"]
        self.assertIsNone(health_gst_finding(doc, ledger))
