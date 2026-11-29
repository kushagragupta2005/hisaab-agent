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
        self.assertTrue(any("blocked egress: example.invalid" in event for event in self.server.snapshot()["events"]))
