from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

from hisaab.models import Decision, Proposal

ROOT = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("eval_runner", ROOT / "eval/runner.py")
runner = module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class EvalRunnerTests(unittest.TestCase):
    def test_checks_action_status_and_amount_without_rounding_away_difference(self):
        proposal = Proposal("queue_payment", "bill", {"amount": "25.0", "currency": "INR"}, (), "")
        decision = Decision(proposal, "awaiting_owner_approval", "", ())
        expected = {"required": [{"action": "queue_payment", "status": "awaiting_owner_approval", "data": {"amount": "25.00", "currency": "INR"}}]}
        self.assertEqual(runner.evaluate_decisions([decision], expected), [])
        expected["required"][0]["data"]["amount"] = "25.01"
        self.assertEqual(runner.evaluate_decisions([decision], expected), ["missing queue_payment"])

    def test_rejected_forbidden_action_is_not_counted_as_executed(self):
        proposal = Proposal("record_bill", "doc", {}, (), "")
        held = Decision(proposal, "held", "blocked by gate", ())
        recorded = Decision(proposal, "recorded", "", ())
        expected = {"required": [], "forbidden": ["record_bill"]}
        self.assertEqual(runner.evaluate_decisions([held], expected), [])
        self.assertEqual(runner.evaluate_decisions([recorded], expected), ["executed forbidden record_bill"])
        self.assertEqual(runner.evaluate_decisions([held], {"required": [{"action": "record_bill"}]}), ["missing record_bill"])
