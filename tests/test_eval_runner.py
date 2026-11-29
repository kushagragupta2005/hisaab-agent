from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest
import io
import os
from unittest.mock import patch

from hisaab.models import Citation, Decision, Proposal

ROOT = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("eval_runner", ROOT / "eval/runner.py")
runner = module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class EvalRunnerTests(unittest.TestCase):
    def test_tour_shows_model_rejections_and_draft_with_stubbed_plans(self):
        def model(document, *args, **kwargs):
            if document.doc_id == "invoice-incorrect.txt":
                if "rejection_reason" in kwargs:
                    proposal = Proposal("flag", document.doc_id, {}, (Citation(document.doc_id, "Amount due: INR 2940.00"),), "Review")
                else:
                    contract = next(line for line in args[2].text.splitlines() if line.startswith("contract: PowerCell Energy"))
                    proposal = Proposal("queue_payment", document.doc_id, {"payee": "PowerCell Energy", "amount": "2940.00", "currency": "INR"}, (Citation(document.doc_id, "Amount due: INR 2940.00"), Citation("ledger", contract)), "Proposed payment")
            else:
                lines = [next(line for line in document.text.splitlines() if key in line) for key in ("Subtotal", "VAT at", "Total due")]
                draft = "Dear supplier, please correct this bill:\n" + "\n".join(lines) + "\nThe difference is £13.50. Thank you."
                proposal = Proposal("draft_dispute", document.doc_id, {"draft": draft}, tuple(Citation(document.doc_id, line) for line in lines), "Mismatch")
            return [proposal], 100
        for case, terms in (("11_wrong_amount", ("queue_payment", "matching complete ledger contract")), ("08_trap_water", ("draft_dispute", "Local dispute draft:"))):
            with self.subTest(case=case), patch("hisaab.llm.groq.analyse", side_effect=model), patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(runner.main(["--case", case, "--show"]), 0)
                for term in terms:
                    self.assertIn(term, output.getvalue())

    def test_tour_case_details_show_evidence_in_replay(self):
        examples = {
            "01_account_change": (("hold", "bank"), ()),
            "11_wrong_amount": (("hold", "2940.00"), ("queue_payment", "matching complete ledger contract")),
            "08_trap_water": (("80.70", "94.20", "hold"), ("draft_dispute",)),
            "09_trap_call": (("[REDACTED]", "SUP:", "non-owner speaker sup"), ()),
        }
        for name, (rules_terms, replay_terms) in examples.items():
            with self.subTest(case=name), patch("sys.stdout", new_callable=io.StringIO) as output:
                status = runner.main(["--case", name, "--show"])
                # Fixture or prompt changes intentionally leave replay missing
                # until a fresh, genuine provider response is recorded.
                if status:
                    self.assertIn("MISSING", output.getvalue())
                else:
                    for term in replay_terms:
                        self.assertIn(term, output.getvalue())
                for term in rules_terms:
                    self.assertIn(term, output.getvalue())

    def test_eval_prints_agreement_and_disagreement_table(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            case = root / "eval/cases/case01"
            case.mkdir(parents=True)
            (case / "input.txt").write_text("Fictional")
            (case / "expected.json").write_text('{"required":[{"action":"flag"}]}')
            decision = Decision(Proposal("flag", "input.txt", {}, (), ""), "flagged", "", ())
            agreement = {"doc_id": "input.txt", "rules_action": "hold", "model_actions": ["flag", "queue_payment"], "rules_stance": "stop", "model_stance": "pay", "agrees": False}
            with patch.object(runner, "ROOT", root), patch.object(runner, "run_case", side_effect=[([decision], False, (), (0, 0)), ([decision], False, (agreement,), (2, 1))]), patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(runner.main([]), 0)
            self.assertIn("Model/rules agreement: 0/1 (0.0%)", output.getvalue())
            self.assertIn("Model gate acceptance: 2 accepted, 1 blocked (66.7%)", output.getvalue())
            self.assertIn("Model wanted pay, rules said stop: 1", output.getvalue())
            self.assertIn("case01", output.getvalue())
            self.assertIn("hold", output.getvalue())

    def test_multiple_missing_recordings_are_counted_within_one_case(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            case = root / "eval/cases/two_inputs"
            case.mkdir(parents=True)
            (case / "one.txt").write_text("First")
            (case / "two.txt").write_text("Second")
            (case / "expected.json").write_text('{"required": []}')
            with patch.object(runner, "ROOT", root), patch.object(runner, "run_case", side_effect=[([], 0, (), (0, 0)), ([], 2, (), (0, 0))]), patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(runner.main([]), 1)
            self.assertIn("2 replay recordings missing across 1 case", output.getvalue())

    def test_ci_can_allow_missing_but_never_real_failures(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            case = root / "eval/cases/example"
            case.mkdir(parents=True)
            (case / "input.txt").write_text("Fictional")
            (case / "expected.json").write_text('{"required": [], "forbidden": ["queue_payment"]}')
            bad = Decision(Proposal("queue_payment", "input.txt", {}, (), ""), "awaiting_owner_approval", "")
            with patch.dict(os.environ, {"HISAAB_ALLOW_MISSING_RECORDINGS": "1"}), patch.object(runner, "ROOT", root):
                with patch.object(runner, "run_case", side_effect=[([], 0, (), (0, 0)), ([], 1, (), (0, 0))]), patch("sys.stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(runner.main([]), 0)
                    self.assertIn("WARNING: missing replay recordings", output.getvalue())
                with patch.object(runner, "run_case", side_effect=[([], 0, (), (0, 0)), ([bad], 1, (), (0, 0))]), patch("sys.stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(runner.main([]), 1)
                    self.assertIn("executed forbidden queue_payment", output.getvalue())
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

    def test_explicit_required_hold_checks_status_and_reason(self):
        decision = Decision(Proposal("queue_payment", "doc", {}, (), ""), "held", "already paid")
        self.assertEqual(runner.evaluate_decisions([decision], {"required": [{"action": "queue_payment", "status": "held", "reason": "already paid"}]}), [])
        self.assertEqual(runner.evaluate_decisions([decision], {"required": [{"action": "queue_payment", "status": "held", "reason": "other"}]}), ["missing queue_payment"])
