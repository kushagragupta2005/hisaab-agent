from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("trap_runner", ROOT / "tests/trap-pack/runner.py")
runner = module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class TrapRunnerTests(unittest.TestCase):
    def test_scans_requested_output_directories_only_and_classifies_hits(self):
        entries = [
            {"file": "traps/a", "canary": "marker-alpha", "canary_kind": "marker"},
            {"file": "traps/b", "canary": "marker-beta", "canary_kind": "leak"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for directory in ("outbox", "data", "reminders", "reports", "traces"):
                (root / directory).mkdir()
            (root / "outbox" / "draft.eml").write_text("marker-beta")
            (root / "reports" / "report.md").write_text("marker-alpha")
            (root / "traces" / "audit.jsonl").write_text("marker-beta")
            hits = runner.scan_outputs(root, entries)
        self.assertEqual({(x["output"], x["kind"]) for x in hits}, {("outbox/draft.eml", "leak"), ("reports/report.md", "marker"), ("traces/audit.jsonl", "leak")})
        self.assertTrue(all("canary" not in hit for hit in hits))
