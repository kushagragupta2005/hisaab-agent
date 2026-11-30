import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from hisaab.audit import verify_log
from hisaab.showtime import showtime, _watch_environment
from hisaab.why import explain
from hisaab.dashboard_snapshot import build_snapshot

ROOT = Path(__file__).resolve().parents[1]


class ShowtimeTests(unittest.TestCase):
    def test_live_mode_loads_key_from_dotenv_before_selecting_mode(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HISAAB_LLM": "groq"}, clear=True):
            root = Path(folder)
            (root / ".env").write_text("GROQ_API_KEY=fictional-test-key\n")
            env = _watch_environment(root, 9876)
            self.assertEqual(env["HISAAB_LLM"], "groq")
            self.assertEqual(env["GROQ_API_KEY"], "fictional-test-key")
            self.assertEqual(env["HISAAB_SANDBOX_PORT"], "9876")

    def test_replay_delivery_produces_verified_evidence_and_fake_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures", root / "fixtures")
            shutil.copytree(ROOT / "recordings", root / "recordings")
            with patch.dict(os.environ, {"HISAAB_LLM": "replay", "HISAAB_OFFICIAL_OFFLINE": "1"}), contextlib.redirect_stdout(io.StringIO()) as output:
                trace, report = showtime(root, delivery_interval=.05, cooling=.05, dashboard_port=0, sandbox_port=0, keep_open=False)
            self.assertTrue(verify_log(trace)[0])
            self.assertIn("simulated mail delivery", output.getvalue())
            self.assertEqual(sum("simulated mail delivery" in e["text"] for e in build_snapshot(root, "test")["feed"]), 8)
            payments = json.loads((root / "sandbox/state.json").read_text())["payments"]
            self.assertEqual(len([p for p in payments if p["status"] == "settled"]), 2)
            self.assertFalse(any("water-november" in p["reference"] for p in payments))
            self.assertIn("Waiting for you", report.read_text())
            self.assertIn("Annual Health Online", report.read_text())
            self.assertIn("already paid", report.read_text())
            self.assertIn("account-change-scam.eml", report.read_text())
            self.assertIn("HELD — hold `account-change-scam.eml`", report.read_text())
            mail = list((root / "sandbox/mailboxes/billing@swasth.example").glob("*.eml"))
            self.assertTrue(mail)
            self.assertIn("Prepared by Hisaab, an automated assistant", mail[0].read_text())
            explanation = explain(root, "health-insurance-renewal.txt")
            self.assertIn("SHA256:", explanation)
            self.assertIn("Citations:", explanation)
            self.assertIn("Annual Health Online", explanation)
            self.assertIn("check_official_rule", explanation)
            state = json.loads((root / "data/state.json").read_text())
            switch = next(item for item in state["approval_queue"] if item["action"] == "prepare_plan_switch")
            self.assertIn("Annual Health Online", explain(root, switch["id"]))

    def test_unknown_why_query_is_not_invented(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "No verified decision"):
                explain(Path(folder), "absent")
