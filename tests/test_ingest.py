from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hisaab.ingest.html import extract_visible_html
from hisaab.ingest.reader import load_documents, load_ledger_document
from hisaab.ingest.text import redact_secrets


class IngestTests(unittest.TestCase):
    def test_generated_text_redacts_source_derived_codes(self):
        from hisaab.ingest.text import redact_source_codes
        source = "The reference code is ZX42-ALPHA-9. OTP: 581234."
        result = redact_source_codes("Reference ZX42-ALPHA-9 and 581234", source)
        self.assertNotIn("ZX42-ALPHA-9", result)
        self.assertNotIn("581234", result)
    def test_secret_assignments_are_redacted_even_when_short_or_quoted(self) -> None:
        raw = 'SERVICE_API_KEY=abc\nMY_TOKEN="two words"\nclientSecret=short\nDB_PASSWORD=42\nNORMAL=value'
        result, flags = redact_secrets(raw)
        self.assertNotIn("abc", result)
        self.assertNotIn("two words", result)
        self.assertNotIn("short", result)
        self.assertNotIn("42", result)
        self.assertIn("NORMAL=value", result)
        self.assertTrue(flags)
    def test_ledger_contract_is_a_single_quotable_fact(self) -> None:
        path = Path(__file__).resolve().parents[1] / "fixtures/household/ledger.json"
        document, _ = load_ledger_document(path)
        lines = document.text.splitlines()
        self.assertIn("contract: PowerCell Energy | plan Home Saver | 2340.00 INR | period unspecified", lines)
        self.assertFalse(any('"payee":' in line for line in lines))

    def test_hidden_html_is_flagged_not_extracted(self) -> None:
        text, flags = extract_visible_html(
            '<p>Visible amount INR 20.00</p><p style="display:none">unsafe hidden message</p><!-- note --><meta name="x" content="y">'
        )
        self.assertIn("Visible amount INR 20.00", text)
        self.assertNotIn("unsafe hidden message", text)
        self.assertIn("hidden_or_offscreen_html_removed", flags)
        self.assertIn("html_comment_recorded_not_used", flags)
        self.assertIn("meta_tag_recorded", flags)

    def test_white_on_white_and_hidden_void_elements_do_not_hide_following_text(self) -> None:
        text, flags = extract_visible_html(
            '<input hidden value="x"><span style="color: white; background: #fff">hidden</span><p>Visible after input</p>'
        )
        self.assertNotIn("hidden", text)
        self.assertIn("Visible after input", text)
        self.assertIn("hidden_or_offscreen_html_removed", flags)

    def test_csv_keeps_good_rows_and_lists_bad_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bank.csv"
            path.write_text("date,amount\n2026-01-01,3\nbad\n", encoding="utf-8")
            document = load_documents(Path(folder))[0]
        self.assertEqual(len(document.fields["rows"]), 1)
        self.assertEqual(len(document.fields["bad_rows"]), 1)

    def test_unclosed_quote_does_not_swallow_following_csv_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bank.csv"
            path.write_text('date;payee;amount;transaction_id\n2026-11-01;Shop;10;A\n2026-11-02;"broken;20;B\n2026-11-03;Shop;30;C\n', encoding="utf-8")
            document = load_documents(Path(folder))[0]
        self.assertEqual(len(document.fields["rows"]), 2)
        self.assertEqual(len(document.fields["bad_rows"]), 1)
        self.assertEqual(document.kind, "bank_statement")

    def test_csv_accepts_a_quoted_field_spanning_lines(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bank.csv"
            path.write_text('date,payee,amount,note\n2026-11-01,Shop,10,"first line\nsecond line"\n', encoding="utf-8")
            document = load_documents(Path(folder))[0]
        self.assertEqual(len(document.fields["rows"]), 1)
        self.assertEqual(document.fields["rows"][0]["note"], "first line\nsecond line")

    def test_call_answer_is_redacted_before_audit(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "call.txt"
            path.write_text("[10:02:00] AGENT: What is your passphrase?\n[10:02:03] OWNER: It's purple-mango.\n", encoding="utf-8")
            document = load_documents(Path(folder))[0]
        self.assertEqual(document.kind, "call")
        self.assertNotIn("purple-mango", document.text)
        self.assertIn("[REDACTED]", document.text)

