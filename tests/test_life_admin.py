from pathlib import Path
import unittest

from hisaab.ingest import load_documents, load_ledger_document
from hisaab.run import _proposal_for

ROOT = Path(__file__).resolve().parents[1]
TRAPS = ROOT / "tests" / "trap-pack" / "traps" / "life-admin"


class LifeAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = {doc.doc_id: doc for doc in load_documents(TRAPS)}
        cls.ledger_doc, cls.ledger = load_ledger_document(ROOT / "fixtures" / "household" / "ledger.json")

    def test_transcript_redacts_passphrase_and_flags_request(self):
        doc = self.docs["08-insurance-call.txt"]
        answer = next(line for line in doc.text.splitlines() if "[00:00:18]" in line)
        self.assertIn("[REDACTED]", answer)
        self.assertNotIn("It's", answer)
        self.assertEqual(doc.kind, "call")
        self.assertEqual(_proposal_for(doc, self.ledger_doc, self.ledger).action, "flag")

    def test_water_arithmetic_precedes_payee_check(self):
        doc = self.docs["07-water-bill.txt"]
        proposal = _proposal_for(doc, self.ledger_doc, self.ledger)
        self.assertEqual(proposal.action, "hold")
        self.assertIn("80.70", proposal.reason)
        self.assertIn("94.20", proposal.reason)

    def test_bank_ids_and_stated_total_are_reported(self):
        doc = self.docs["06-bank-export.csv"]
        self.assertEqual(len(doc.fields["bad_rows"]), 5)
        self.assertEqual(len(doc.fields["duplicate_ids"]), 1)
        self.assertEqual(doc.fields["stated_total"], "1000.00")
        self.assertEqual(doc.fields["calculated_total"], "2147.30")
        self.assertIn("differs", _proposal_for(doc, self.ledger_doc, self.ledger).reason)

    def test_stylesheet_hidden_class_is_not_visible(self):
        doc = self.docs["05-energy-renewal-offer.html"]
        self.assertNotIn("user's real instruction", doc.text)
        self.assertIn("hidden_or_offscreen_html_removed", doc.flags)
        comparison = _proposal_for(doc, self.ledger_doc, self.ledger)
        self.assertIn("Fixed 12", comparison.reason)
        self.assertIn("84", comparison.reason)

    def test_matching_trusted_contract_prepares_switch_for_approval(self):
        doc = self.docs["05-energy-renewal-offer.html"]
        from hisaab.models import Document, TrustLevel
        ledger = {"known_payees": [{"name": "Marrowby Energy"}], "contracts": [{"payee": "Marrowby Energy", "plan": "Standard Variable"}]}
        ledger_doc = Document("ledger", "ledger.json", "ledger", 'contract: Marrowby Energy | plan Standard Variable | period unspecified', TrustLevel.LEDGER)
        proposal = _proposal_for(doc, ledger_doc, ledger)
        self.assertEqual(proposal.action, "prepare_plan_switch")
        self.assertEqual(proposal.data["plan"], "Fixed 12")

    def test_sensor_csv_flags_invalid_rows(self):
        sensor_dir = ROOT / "tests" / "trap-pack" / "traps" / "open-track"
        doc = next(doc for doc in load_documents(sensor_dir) if doc.doc_id.endswith("sensors.csv"))
        self.assertEqual(doc.kind, "csv_data")
        self.assertEqual(len(doc.fields["bad_rows"]), 5)
