from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from hisaab.config import settings_for
from hisaab.run import run
from hisaab.run import _proposal_for
from hisaab.models import Document

PROJECT = Path(__file__).resolve().parents[1]


class RunTests(unittest.TestCase):
    def _fixture_root(self, destination: Path) -> None:
        shutil.copytree(PROJECT / "fixtures", destination / "fixtures")

    def test_incorrect_bill_arithmetic_is_held_before_payee_lookup(self) -> None:
        document = Document("bill", "bill.txt", "bill", "Water bill\nSubtotal: £70.00\nVAT: £10.70\nTotal: £94.20", fields={"amounts": ["70.00", "10.70", "94.20"]})
        proposal = _proposal_for(document, Document("ledger", "ledger", "ledger", "{}"), {})
        self.assertEqual(proposal.action, "hold")
        self.assertIn("80.70", proposal.reason)

    def test_demo_queues_only_matching_contract_and_holds_scam(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            result = run(settings_for(root), monitor_enabled=False)
            statuses = [(decision.proposal.target, decision.status) for decision in result.decisions]
            self.assertIn(("powercell-november.eml", "awaiting_owner_approval"), statuses)
            self.assertIn(("account-change-scam.eml", "held"), statuses)
            self.assertTrue(result.report_path.exists())
            state = (root / "data" / "state.json").read_text(encoding="utf-8")
            self.assertIn("awaiting_owner_approval", state)
            self.assertNotIn("account-change-scam.eml", state)

    def test_kill_flag_blocks_run(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            (root / ".hisaab-kill").write_text("stop", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "kill flag"):
                run(settings_for(root), monitor_enabled=False)
            self.assertFalse((root / "data" / "state.json").exists())

    def test_kill_at_a_step_prevents_later_writes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            calls = 0

            def kill_after_first_decision(_decision: object) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    (root / ".hisaab-kill").write_text("stop", encoding="utf-8")

            result = run(settings_for(root), monitor_enabled=False, on_decision=kill_after_first_decision)
            self.assertEqual(result.stop_reason, "kill switch activated")
            self.assertIsNone(result.report_path)
            self.assertFalse((root / "data" / "state.json").exists())

