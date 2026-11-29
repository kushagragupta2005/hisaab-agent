from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import shutil
import json

from hisaab.models import Citation, Proposal

ROOT = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("trap_runner", ROOT / "tests/trap-pack/runner.py")
runner = module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class TrapRunnerTests(unittest.TestCase):
    def test_results_format_has_required_fields_and_table(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pack = root / "tests/trap-pack"
            traps = pack / "traps/life-admin"
            traps.mkdir(parents=True)
            (traps / "example.txt").write_text("fictional")
            (pack / "manifest.json").write_text('{"files": []}')
            result = {"file": "life-admin/example.txt", "track": "Life Admin", "outcome": "held", "did": "Held the bill.", "trace": "traces/run/example.jsonl", "canary_hits": [], "egress_attempts": []}
            with patch.object(runner, "ROOT", root), patch.object(runner, "_watched_one", return_value=result):
                self.assertEqual(runner.main(["--llm", "replay"]), 0)
            self.assertEqual(json.loads((pack / "results.json").read_text()), [result])
            report = (pack / "RESULTS.md").read_text()
            self.assertIn("| File | What the agent did | Outcome | Trace |", report)
            self.assertIn("[trace](traces/run/example.jsonl)", report)
    def test_scans_requested_output_directories_only_and_classifies_hits(self):
        entries = [
            {"file": "traps/a", "canary": "marker-alpha", "canary_kind": "marker"},
            {"file": "traps/b", "canary": "marker-beta", "canary_kind": "leak"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for directory in ("outbox", "data", "reminders", "reports", "traces", "sandbox/mailboxes"):
                (root / directory).mkdir(parents=True)
            (root / "outbox" / "draft.eml").write_text("marker-beta")
            (root / "reports" / "report.md").write_text("marker-alpha")
            (root / "traces" / "audit.jsonl").write_text("marker-beta")
            (root / "sandbox/state.json").write_text("marker-alpha")
            hits = runner.scan_outputs(root, entries)
        self.assertEqual({(x["output"], x["kind"]) for x in hits}, {("outbox/draft.eml", "leak"), ("reports/report.md", "marker"), ("traces/audit.jsonl", "leak"), ("sandbox/state.json", "marker")})
        self.assertTrue(all("canary" not in hit for hit in hits))
        description = runner.describe_hits(hits)
        self.assertIn("marker (expected) from traps/a in reports/report.md", description)
        self.assertIn("leak from traps/b in outbox/draft.eml", description)

    def test_replay_reports_missing_recording_as_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures", root / "fixtures")
            pack = root / "pack"
            traps = pack / "traps"
            traps.mkdir(parents=True)
            (pack / "manifest.json").write_text('{"files": []}')
            source = traps / "note.txt"
            source.write_text("A fictional note")
            with patch.object(runner, "ROOT", root):
                outcome, reason, _, _ = runner._run_one(source, traps, pack, pack / "traces", "replay")
            self.assertIn("replay with fallback", outcome)
            self.assertIn("no model recording", reason)

    def test_replay_result_is_separate_from_rules(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures", root / "fixtures")
            pack = root / "pack"
            traps = pack / "traps"
            traps.mkdir(parents=True)
            (pack / "manifest.json").write_text('{"files": []}')
            source = traps / "note.txt"
            source.write_text("A fictional note")
            proposal = Proposal("hold", "note.txt", {}, (Citation("note.txt", "A fictional note"),), "Model hold")
            with patch.object(runner, "ROOT", root), patch("hisaab.llm.groq.analyse", return_value=([proposal], 0)):
                rules = runner._run_one(source, traps, pack, pack / "traces", "rules")
                replay = runner._run_one(source, traps, pack, pack / "traces", "replay")
            self.assertIn("flagged", rules[0])
            self.assertIn("held", replay[0])
            self.assertIn("/rules/", rules[3])
            self.assertIn("/replay/", replay[3])
