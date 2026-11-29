import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from hisaab.dashboard import DashboardServer
from hisaab.egress import check_egress


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.server = DashboardServer(self.root, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, token, origin):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=8)
        connection.request("POST", "/kill", headers={"Origin": origin, "X-Hisaab-Token": token})
        response = connection.getresponse()
        status = response.status
        response.read()
        connection.close()
        return status

    def test_kill_rejects_wrong_token_and_origin(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        self.assertEqual(self.request("wrong", origin), 403)
        self.assertEqual(self.request(self.server.token, "http://attacker.invalid"), 403)
        self.assertFalse((self.root / ".hisaab-kill").exists())

    def test_token_changes_for_a_new_run(self):
        idle_token = self.server.token
        (self.root / "traces").mkdir()
        (self.root / "traces/audit-new-run.jsonl").write_text("")
        self.assertNotEqual(idle_token, self.server.token)
        self.assertEqual(self.request(idle_token, f"http://127.0.0.1:{self.server.server_port}"), 403)

    def test_supplied_page_is_served_with_token_and_no_external_urls(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        connection.request("GET", "/")
        response = connection.getresponse(); page = response.read().decode(); connection.close()
        self.assertEqual(response.status, 200)
        self.assertIn(self.server.token, page)
        self.assertNotIn("__TOKEN__", page)
        self.assertNotRegex(page, r"https?://")

    def test_snapshot_rows_use_findings_and_status_transitions(self):
        from hisaab.audit import AuditLog
        audit = AuditLog(self.root / "traces/audit-test.jsonl", "test")
        audit.append("TRIGGER", {}, {"documents": ["bill.txt", "call.txt"], "token_budget": 20000})
        audit.append("PLAN", {"doc_id": "bill.txt", "kind": "bill", "length": 5}, {})
        audit.append("ACT", {"target": "bill.txt", "action": "hold", "citations": []}, {"status": "held", "reason": "citations verified", "finding": "amount 2940 does not match contract 2340"})
        audit.append("ACT", {"target": "bill.txt", "action": "flag", "citations": []}, {"status": "flagged", "finding": "model requested review"})
        audit.append("CHECK", {"proposal": "bill.txt"}, {"checks": ["citations verified; amount checked"]})
        snap = self.server.snapshot()
        self.assertEqual(snap["version"], 2)
        self.assertEqual(len(snap["documents"]), 2)
        bill = next(row for row in snap["documents"] if row["id"] == "bill.txt")
        self.assertIn("2940", bill["reason"])
        self.assertEqual(bill["outcome"], "held")
        self.assertIn("citations verified", bill["rules"])
        audit.append("REPORT", {}, {})
        self.assertEqual(self.server.snapshot()["status"], "finished")
        (self.root / ".hisaab-kill").touch()
        self.assertEqual(self.server.snapshot()["status"], "killed")

    def test_allowed_kill_sets_shared_flag(self):
        from unittest.mock import patch
        from hisaab.kill import request_kill
        with patch("hisaab.dashboard.request_kill", side_effect=lambda root: request_kill(root, wait=0)):
            self.assertEqual(self.request(self.server.token, f"http://127.0.0.1:{self.server.server_port}"), 200)
        self.assertTrue((self.root / ".hisaab-kill").exists())

    def test_egress_rejects_unlisted_host_and_reports_event(self):
        events = []
        with self.assertRaises(ValueError):
            check_egress("https://example.invalid/path", events.append)
        self.assertEqual(events[0]["operation"], "egress_blocked")
        for url in ("https://api.groq.com", "https://api.keenable.ai", "http://127.0.0.1:8766"):
            check_egress(url)
        allowed = []
        check_egress("http://127.0.0.1:8766", allowed.append)
        self.assertEqual(allowed[0], {"operation": "egress_allowed", "host": "127.0.0.1"})

    def test_blocked_provider_host_is_audited_and_shown(self):
        from unittest.mock import patch
        from hisaab.audit import AuditLog
        from hisaab.executor import KillSwitch
        from hisaab.llm.groq import _call_provider
        audit = AuditLog(self.root / "traces/audit-test.jsonl", "test")
        switch = KillSwitch(self.root / ".hisaab-kill")
        switch.audit = lambda event: audit.append("TOOL", {"operation": event["operation"]}, {"host": event["host"]})
        with patch("hisaab.llm.groq.ENDPOINT", "https://example.invalid/chat"):
            with self.assertRaises(ValueError):
                _call_provider("unused", {}, switch)
        self.assertTrue(any("BLOCKED outbound request to example.invalid" in event["text"] for event in self.server.snapshot()["feed"]))
