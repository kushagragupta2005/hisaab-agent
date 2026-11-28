from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hisaab.audit import AuditLog, verify_log


class AuditTests(unittest.TestCase):
    def test_hash_chain_detects_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "audit.jsonl"
            audit = AuditLog(path, "run-test")
            audit.append("TRIGGER", {"input": "a"}, {"output": "b"})
            audit.append("REPORT", {}, {})
            self.assertTrue(verify_log(path)[0])
            path.write_text(path.read_text(encoding="utf-8").replace('"input":"a"', '"input":"x"'), encoding="utf-8")
            self.assertFalse(verify_log(path)[0])

