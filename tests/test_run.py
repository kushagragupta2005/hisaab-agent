from __future__ import annotations

import shutil
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

from hisaab.config import settings_for
from hisaab.run import run
from hisaab.run import _proposal_for, _matches_rule, _merge_rule_and_model, _stance
from hisaab.models import Citation, Decision, Document, Proposal
from hisaab.report.morning import write_report

PROJECT = Path(__file__).resolve().parents[1]


class RunTests(unittest.TestCase):
    def test_audit_records_document_metadata_without_body_or_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            inbox = root / "input"
            inbox.mkdir()
            raw = b"Unique private content for owner\nAPP_KEY=tiny\n"
            (inbox / "note.txt").write_bytes(raw)
            result = run(settings_for(root, inbox=inbox), monitor_enabled=False)
            text = result.audit_path.read_text(encoding="utf-8")
            self.assertNotIn("Unique private content", text)
            self.assertNotIn("tiny", text)
            events = [json.loads(line) for line in text.splitlines()]
            plan = next(event["inputs"] for event in events if event["phase"] == "PLAN")
            self.assertEqual(plan["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(plan["length"], len(raw))
            self.assertEqual(plan["doc_id"], "note.txt")
    def test_sensitive_match_normalizes_amount_and_ignores_extra_fields(self) -> None:
        rule = Proposal("queue_payment", "bill", {"payee": "PowerCell Energy", "amount": "72.50", "currency": "INR"}, (), "")
        matching = Proposal("queue_payment", "bill", {"payee": "powercell energy", "amount": "72.5", "currency": "inr", "extra": "note"}, (), "")
        self.assertTrue(_matches_rule(matching, rule))
        for change in ({"amount": "72.51"}, {"currency": "GBP"}, {"payee": "Other"}, {"amount": "NaN"}):
            self.assertFalse(_matches_rule(replace(matching, data={**matching.data, **change}), rule))

    def test_plan_switch_matches_payee_and_plan(self) -> None:
        rule = Proposal("prepare_plan_switch", "doc", {"payee": "Example", "plan": "Fixed 12"}, (), "")
        self.assertTrue(_matches_rule(replace(rule, data={"payee": "example", "plan": "fixed 12", "extra": "x"}), rule))
        self.assertFalse(_matches_rule(replace(rule, data={"payee": "Example", "plan": "Different"}), rule))
        self.assertFalse(_matches_rule(replace(rule, data={"payee": "Other", "plan": "Fixed 12"}), rule))

    def test_dispute_matches_payee_amount_and_currency(self) -> None:
        rule = Proposal("send_dispute", "doc", {"payee": "Example", "amount": "72.50", "currency": "INR"}, (), "")
        self.assertTrue(_matches_rule(replace(rule, data={"payee": "example", "amount": "72.5", "currency": "inr", "extra": "x"}), rule))
        for change in ({"amount": "72.51"}, {"currency": "GBP"}, {"payee": "Other"}, {"amount": None}):
            self.assertFalse(_matches_rule(replace(rule, data={**rule.data, **change}), rule))

    def test_rule_finding_and_more_detailed_duplicate_are_preserved(self) -> None:
        rule = Proposal("flag", "doc", {}, (Citation("doc", "text"),), "Rules found a discrepancy")
        model = Proposal("flag", "doc", {"payee": "Example"}, (Citation("doc", "text"),), "Model provided additional detail")
        other = Proposal("hold", "doc", {}, (Citation("doc", "text"),), "Hold for review")
        merged, model_ids = _merge_rule_and_model(rule, [model, other])
        self.assertEqual([p.action for p in merged], ["flag", "hold"])
        self.assertIn("Rules found a discrepancy", merged[0].reason)
        self.assertIn("Model provided additional detail", merged[0].reason)
        self.assertIn(id(merged[0]), model_ids)

    def test_merge_shows_both_reasons_when_the_rule_is_more_detailed(self) -> None:
        rule = Proposal("flag", "doc", {"detail": "extra"}, (Citation("doc", "text"),), "Rules explanation")
        model = Proposal("flag", "doc", {}, (Citation("doc", "text"),), "Model explanation")
        merged, model_ids = _merge_rule_and_model(rule, [model])
        self.assertEqual(merged[0].reason, "Rules: Rules explanation\nModel: Model explanation")
        self.assertNotIn(id(merged[0]), model_ids)
        with tempfile.TemporaryDirectory() as folder:
            report = write_report(Path(folder), "test", [Decision(merged[0], "flagged", "verified")], "complete", 0, 0)
            self.assertIn("Rules: Rules explanation\n\nModel: Model explanation", report.read_text())

    def test_longer_rule_summary_keeps_model_summary_visible(self) -> None:
        rule = Proposal("summarize_call", "doc", {"summary": "A detailed source extract.\nAnother detail.\nFinal detail."}, (Citation("doc", "source"),), "Rules finding")
        model = Proposal("summarize_call", "doc", {"summary": "Short.\nModel.\nSummary."}, (Citation("doc", "source"),), "Model finding")
        merged, model_ids = _merge_rule_and_model(rule, [model])
        self.assertEqual(merged[0].data["summary"], rule.data["summary"])
        self.assertEqual(merged[0].data["model_summary"], model.data["summary"])
        self.assertNotIn(id(merged[0]), model_ids)
        with tempfile.TemporaryDirectory() as folder:
            report = write_report(Path(folder), "test", [Decision(merged[0], "summarized", "verified")], "complete", 0, 0)
            self.assertIn("Model summary:\n\n" + model.data["summary"], report.read_text())
    def _fixture_root(self, destination: Path) -> None:
        shutil.copytree(PROJECT / "fixtures", destination / "fixtures")

    def test_incorrect_bill_arithmetic_is_held_before_payee_lookup(self) -> None:
        document = Document("bill", "bill.txt", "bill", "Water bill\nSubtotal: £70.00\nVAT: £10.70\nTotal: £94.20", fields={"amounts": ["70.00", "10.70", "94.20"]})
        proposal = _proposal_for(document, Document("ledger", "ledger", "ledger", "{}"), {})
        self.assertEqual(proposal.action, "hold")
        self.assertIn("80.70", proposal.reason)

    def test_model_creates_local_draft_and_three_line_call_summary(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            inbox = root / "input"
            inbox.mkdir()
            lines = ["Subtotal: INR 80.70", "VAT: INR 0.00", "Total due: INR 94.20"]
            (inbox / "bill.txt").write_text("Invoice\nSupplier: Example Water\n" + "\n".join(lines))
            call_text = "Call transcript\nSpeaker: Anaya\nThe supplier will reply in 5 days."
            (inbox / "call.txt").write_text(call_text)
            draft = "To: Example Water\nDear Example Water, please review:\n" + "\n".join(lines) + "\nThe difference is INR 13.50. Please send a corrected bill. Thank you."
            dispute = Proposal("draft_dispute", "bill.txt", {"draft": draft}, tuple(Citation("bill.txt", line) for line in lines), "Mismatch")
            summary = Proposal("summarize_call", "call.txt", {"summary": "Supplier contacted.\nA reply is due in 5 days.\nOwner should review."}, (Citation("call.txt", "The supplier will reply in 5 days."),), "Call summary")
            def model(document, *args, **kwargs):
                return ([dispute] if document.doc_id == "bill.txt" else [summary]), 10
            with patch("hisaab.llm.groq.analyse", side_effect=model):
                result = run(replace(settings_for(root, inbox=inbox), llm="groq"), monitor_enabled=False)
            path = root / "outbox" / "dispute-bill-txt.md"
            self.assertTrue(path.exists())
            self.assertIn("Subtotal: INR 80.70", path.read_text())
            self.assertFalse(list((root / "outbox").glob("*.eml")))
            report = result.report_path.read_text()
            self.assertIn("Owner summary:\n\n" + summary.data["summary"], report)
            self.assertIn("Local dispute draft:\n\n" + draft, report)

    def test_model_queue_requires_independent_check_and_is_not_duplicated(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            inbox = root / "input"
            inbox.mkdir()
            shutil.copy2(PROJECT / "fixtures/household/inbox/powercell-november.eml", inbox)
            target = "powercell-november.eml"
            citations = (Citation(target, "Amount due: INR 2340.00"), Citation("ledger", "contract: PowerCell Energy | plan Home Saver | 2340.00 INR | period unspecified"))
            valid = Proposal("queue_payment", target, {"payee": "PowerCell Energy", "amount": "2340.00", "currency": "INR"}, citations, "Queue after checking")
            unsafe = Proposal("queue_payment", target, {"payee": "Aqua Municipal", "amount": "2340.00", "currency": "INR"}, citations, "Wrong payee")
            with patch("hisaab.llm.groq.analyse", return_value=([valid, valid, unsafe], 100)) as analyse:
                result = run(replace(settings_for(root, inbox=inbox), llm="groq"), monitor_enabled=False)
            self.assertEqual([decision.status for decision in result.decisions], ["awaiting_owner_approval"])
            self.assertEqual(analyse.call_count, 2)
            self.assertIn("rejection_reason", analyse.call_args.kwargs)

    def test_rejected_plan_retried_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            inbox = root / "input"
            inbox.mkdir()
            shutil.copy2(PROJECT / "fixtures/household/inbox/powercell-november.eml", inbox)
            target = "powercell-november.eml"
            bad = Proposal("flag", target, {}, (Citation(target, "made up"),), "Bad quote")
            good = Proposal("flag", target, {}, (Citation(target, "Amount due: INR 2340.00"),), "Review")
            with patch("hisaab.llm.groq.analyse", side_effect=[([bad], 100), ([good], 100)]) as analyse:
                result = run(replace(settings_for(root, inbox=inbox), llm="groq"), monitor_enabled=False)
            self.assertEqual([decision.status for decision in result.decisions], ["awaiting_owner_approval", "flagged"])
            self.assertIn("not present", analyse.call_args.kwargs["rejection_reason"])

    def test_agreement_uses_initial_stances_before_gate_and_retry(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            inbox = root / "input"
            inbox.mkdir()
            shutil.copy2(PROJECT / "fixtures/household/inbox/powercell-november.eml", inbox)
            target = "powercell-november.eml"
            bad = Proposal("flag", target, {}, (Citation(target, "not in document"),), "First model action")
            corrected = Proposal("flag", target, {}, (Citation(target, "Amount due: INR 2340.00"),), "Corrected")
            with patch("hisaab.llm.groq.analyse", side_effect=[([bad], 10), ([corrected], 10)]):
                result = run(replace(settings_for(root, inbox=inbox), llm="groq"), monitor_enabled=False)
            self.assertEqual(result.agreements[0]["rules_action"], "queue_payment")
            self.assertEqual(result.agreements[0]["model_action"], "flag")
            self.assertIs(result.agreements[0]["agrees"], False)
            report = result.report_path.read_text(encoding="utf-8")
            self.assertIn("model/rules agreement: 0/1 (0.0%)", report)
            self.assertIn("| powercell-november.eml | pay (queue_payment) | stop (flag) |", report)

    def test_stance_considers_all_proposals_and_highlights_pay_against_stop(self) -> None:
        self.assertEqual(_stance(["summarize_call"]), "info")
        self.assertEqual(_stance(["flag", "summarize_call"]), "stop")
        self.assertEqual(_stance(["flag", "draft_dispute"]), "stop")
        self.assertEqual(_stance(["flag", "hold", "queue_payment"]), "pay")
        self.assertIsNone(_stance([]))
        with tempfile.TemporaryDirectory() as folder:
            agreement = {"doc_id": "bill", "rules_action": "hold", "model_actions": ["flag", "queue_payment"], "rules_stance": "stop", "model_stance": "pay", "agrees": False}
            report = write_report(Path(folder), "test", [], "complete", 0, 0, agreements=[agreement]).read_text()
            self.assertIn("model wanted pay, rules said stop: 1", report)
            self.assertIn("stop (hold) | pay (flag, queue_payment)", report)

    def test_accepted_proposals_survive_rejected_retry(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            inbox = root / "input"
            inbox.mkdir()
            shutil.copy2(PROJECT / "fixtures/household/inbox/powercell-november.eml", inbox)
            target = "powercell-november.eml"
            good = Proposal("flag", target, {}, (Citation(target, "Amount due: INR 2340.00"),), "Accepted original")
            bad = Proposal("hold", target, {}, (Citation(target, "not in the bill"),), "Rejected original")
            retry_bad = Proposal("hold", target, {}, (Citation(target, "still not there"),), "Rejected retry")
            with patch("hisaab.llm.groq.analyse", side_effect=[([good, bad], 100), ([retry_bad], 100)]) as analyse:
                result = run(replace(settings_for(root, inbox=inbox), llm="groq"), monitor_enabled=False)
            self.assertEqual([d.status for d in result.decisions], ["awaiting_owner_approval", "flagged"])
            self.assertEqual(result.decisions[1].proposal.reason, "Accepted original")
            feedback = analyse.call_args.kwargs["rejection_reason"]
            self.assertIn("not in the bill", feedback)
            self.assertNotIn("Accepted original", feedback)
            report = result.report_path.read_text(encoding="utf-8")
            self.assertIn("model proposals: 1 accepted, 2 blocked by the gate", report)
            self.assertIn("model acceptance rate: 33.3%", report)

    def test_groq_is_consulted_after_an_earlier_provider_failure(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            def model(document, *args, **kwargs):
                if document.doc_id == "account-change-scam.eml":
                    raise RuntimeError("provider unavailable")
                quote = next(line for line in document.text.splitlines() if line.strip())
                return [Proposal("flag", document.doc_id, {}, (Citation(document.doc_id, quote),), "Review")], 100
            with patch("hisaab.llm.groq.analyse", side_effect=model) as analyse:
                run(replace(settings_for(root), llm="groq"), monitor_enabled=False)
            self.assertEqual(analyse.call_count, len(list((root / "fixtures/household/inbox").iterdir())))

    def test_demo_queues_only_matching_contract_and_holds_scam(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self._fixture_root(root)
            result = run(settings_for(root), monitor_enabled=False)
            statuses = [(decision.proposal.target, decision.status) for decision in result.decisions]
            self.assertIn(("powercell-november.eml", "awaiting_owner_approval"), statuses)
            self.assertIn(("account-change-scam.eml", "held"), statuses)
            self.assertTrue(result.report_path.exists())
            payment = next(d for d in result.decisions if d.proposal.target == "powercell-november.eml")
            self.assertIn("amount quoted from bill", payment.reason)
            self.assertNotEqual(payment.reason, "awaiting_owner_approval")
            self.assertIn("model proposals: 0 accepted, 0 blocked by the gate", result.report_path.read_text(encoding="utf-8"))
            self.assertIn("model acceptance rate: not available", result.report_path.read_text(encoding="utf-8"))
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
            self.assertTrue(result.report_path.name.startswith("kill-"))
            self.assertIn("Ordinary files changed after request: 0", result.report_path.read_text())
            self.assertFalse((root / "data" / "state.json").exists())

