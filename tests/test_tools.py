import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace

from hisaab.config import settings_for
from hisaab.llm.groq import analyse
from hisaab.llm.tools import ToolSession, safe_transactions
from hisaab.models import Document
from hisaab.run import run


class Kill:
    def check(self):
        pass


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.ledger = {"known_payees": [{"name": "Example"}], "contracts": [{"payee": "Example", "amount": 25, "currency": "INR", "plan": "Basic"}], "past_bills": [{"payee": "Example", "amount": 25, "month": "2026-10"}]}
        doc = Document("bank", "bank.csv", "csv_data", "", fields={"rows": [{"date": "2026-11-01", "payee": "Example", "amount": "25.00", "reference": "private"}]})
        self.rows = safe_transactions([doc])

    def test_lookups_are_read_only_bounded_and_audited(self):
        events = []
        session = ToolSession(self.ledger, self.rows, events.append)
        self.assertEqual(session.call("lookup_payee", {"payee": "Example"})["contracts"][0]["amount"], 25)
        self.assertEqual(session.call("past_bills", {"payee": "Example"})["bills"][0]["month"], "2026-10")
        self.assertEqual(session.call("bank_transactions", {"payee": "Example"})["transactions"][0]["amount"], "25.00")
        self.assertNotIn("private", json.dumps(events))
        self.assertEqual(len(events), 3)
        session.call("lookup_payee", {"payee": "Example"})
        with self.assertRaisesRegex(RuntimeError, "limit"):
            session.call("lookup_payee", {"payee": "Example"})

    def test_bank_rows_accept_supported_dates_and_limit_output_fields(self):
        doc = Document("bank", "bank.csv", "csv_data", "", fields={"rows": [{"date": "03/11/2026", "payee": "Example", "amount": "25.00", "currency": "INR private", "reference": "private"}]})
        rows = safe_transactions([doc])
        self.assertEqual(rows, [{"date": "2026-11-03", "payee": "Example", "amount": "25.00", "currency": ""}])

    def test_tool_conversation_recording_and_offline_replay(self):
        call = {"id": "call_1", "type": "function", "function": {"name": "bank_transactions", "arguments": '{"payee":"Example"}'}}
        tool_response = {"usage": {"total_tokens": 20}, "choices": [{"message": {"content": None, "tool_calls": [call]}}]}
        finish = {"usage": {"total_tokens": 10}, "choices": [{"message": {"content": "Done"}}]}
        final = {"usage": {"total_tokens": 40}, "choices": [{"message": {"content": '{"proposals":[{"action":"flag","reason":"Review","citations":[{"doc_id":"bill","quote":"A bill"}]}]}'}}]}
        doc = Document("bill", "bill.txt", "bill", "A bill")
        with tempfile.TemporaryDirectory() as folder:
            events = []
            with patch.dict(os.environ, {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq._call_provider", side_effect=[tool_response, finish, final]) as provider:
                first, usage = analyse(doc, Kill(), 6000, recording_dir=Path(folder), tool_session=ToolSession(self.ledger, self.rows, events.append))
            self.assertEqual(usage, 70)
            self.assertEqual(len(events), 1)
            self.assertEqual(provider.call_args_list[0].args[1]["tools"][2]["function"]["name"], "bank_transactions")
            self.assertNotIn("tools", provider.call_args_list[-1].args[1])
            replay_events = []
            with patch.dict(os.environ, {}, clear=True), patch("hisaab.llm.groq._call_provider", side_effect=AssertionError("network")):
                second, replay_usage = analyse(doc, Kill(), 6000, mode="replay", recording_dir=Path(folder), tool_session=ToolSession(self.ledger, self.rows, replay_events.append))
            self.assertEqual(first, second)
            self.assertEqual(replay_usage, 0)
            self.assertEqual(events, replay_events)

    def test_run_records_tool_call_and_result_in_audit(self):
        call = {"id": "lookup", "type": "function", "function": {"name": "lookup_payee", "arguments": '{"payee":"Example"}'}}
        requested = {"usage": {"total_tokens": 20}, "choices": [{"message": {"tool_calls": [call]}}]}
        finish = {"usage": {"total_tokens": 10}, "choices": [{"message": {"content": "Done"}}]}
        final = {"usage": {"total_tokens": 40}, "choices": [{"message": {"content": '{"proposals":[{"action":"flag","reason":"Review","citations":[{"doc_id":"note.txt","quote":"A note"}]}]}'}}]}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ledger = root / "fixtures/household/ledger.json"
            ledger.parent.mkdir(parents=True)
            ledger.write_text(json.dumps(self.ledger))
            inbox = root / "input"
            inbox.mkdir()
            (inbox / "note.txt").write_text("A note")
            with patch.dict(os.environ, {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq._call_provider", side_effect=[requested, finish, final]):
                result = run(replace(settings_for(root, inbox=inbox), llm="groq"), monitor_enabled=False)
            events = [json.loads(line) for line in result.audit_path.read_text().splitlines()]
            event = next(item for item in events if item["phase"] == "TOOL")
            self.assertEqual(event["inputs"]["tool"], "lookup_payee")
            self.assertEqual(event["outputs"]["result"]["payee"], "Example")


if __name__ == "__main__":
    unittest.main()
