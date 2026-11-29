import json
import shutil
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from hisaab.checks.reconcile import paid_in_period, report_totals
from hisaab.config import settings_for
from hisaab.models import Document, Proposal
from hisaab.report.morning import write_report
from hisaab.run import run

ROOT = Path(__file__).resolve().parents[1]


class ReconciliationTests(unittest.TestCase):
    def test_matching_payment_requires_payee_amount_and_explicit_period(self):
        bill = Document("bill", "bill.txt", "bill", "Billing period: 2026-11-01 to 2026-11-30")
        proposal = Proposal("queue_payment", "bill", {"payee": "PowerCell Energy", "amount": "72.50", "currency": "INR"}, (), "")
        row = {"payee": "PowerCell Energy", "amount": "72.5", "date": "2026-11-09", "currency": "INR"}
        self.assertTrue(paid_in_period(bill, proposal, [row]))
        for change in ({"date": "2026-10-31"}, {"amount": "72.51"}, {"payee": "Other"}, {"currency": "GBP"}, {"direction": "credit"}):
            self.assertFalse(paid_in_period(bill, proposal, [{**row, **change}]))
        self.assertFalse(paid_in_period(Document("bill", "bill.txt", "bill", "Invoice due"), proposal, [row]))

    def test_run_holds_queue_record_when_bank_payment_matches(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures", root / "fixtures")
            inbox = root / "input"
            inbox.mkdir()
            (inbox / "bill.txt").write_text("PowerCell Energy invoice\nBilling period: 2026-11-01 to 2026-11-30\nAmount due: INR 2340.00\nDue date: 2026-12-15\n")
            (inbox / "bank.csv").write_text("date,payee,amount\n2026-11-09,PowerCell Energy,2340.00\n")
            result = run(settings_for(root, inbox=inbox), monitor_enabled=False)
            payment = next(d for d in result.decisions if d.proposal.action == "queue_payment")
            self.assertEqual((payment.status, payment.reason), ("held", "already paid"))
            state = json.loads((root / "data/state.json").read_text())
            self.assertEqual(state["approval_queue"][0]["status"], "held")
            self.assertIn('"phase":"RECONCILE"', result.audit_path.read_text())
            self.assertIn("already paid", result.report_path.read_text())

    def test_report_sorts_due_dates_and_compares_currency_totals(self):
        docs = [Document("later", "later", "bill", "Period: 2026-11-01 to 2026-11-30\nAmount due: INR 25.00\nDue date: 2026-12-12"), Document("earlier", "earlier", "bill", "Period: 2026-11-01 to 2026-11-30\nAmount due: INR 72.50\nDue date: 2026-12-01")]
        ledger = {"past_bills": [{"payee": "Example", "amount": 60, "month": "2026-10"}], "contracts": [{"payee": "Example", "currency": "INR"}]}
        upcoming, current, previous = report_totals(docs, ledger, date(2026, 11, 28))
        self.assertEqual(upcoming, [("2026-12-01", "earlier"), ("2026-12-12", "later")])
        self.assertEqual(current, {"INR": Decimal("97.50")})
        self.assertEqual(previous, {"INR": Decimal("60")})
        with tempfile.TemporaryDirectory() as folder:
            report = write_report(Path(folder), "test", [], "completed", 0, 0, due_soon=upcoming, month_totals=current, previous_totals=previous).read_text()
            self.assertLess(report.index("earlier"), report.index("later"))
            self.assertIn("INR 97.50; previous month (ledger): INR 60.00", report)
