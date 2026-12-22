"""Credit notes, refunds, sales by customer and non-monthly loan payments."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import loans
from aera.party_book import RecordError
from aera.ui import book_links, sample_company, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class CreditRefundTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())
        docs = services.list_documents(self.ws)
        self.invoice = next(d for d in docs if d["kind"] == "AR" and d["status"] == "partial")

    def doc(self):
        return next(d for d in services.list_documents(self.ws) if d["id"] == self.invoice["id"])

    def receivable(self):
        return book_links.balance(self.ws, "Accounts receivable")

    def test_a_credit_note_lowers_the_invoice_and_the_books(self):
        before = self.receivable()
        services.credit_document(self.ws, self.invoice["id"], "100.00", "2026-12-01")
        self.assertEqual(D(self.doc()["balance"]), D(self.invoice["balance"]) - 100)
        self.assertEqual(self.receivable(), before - 100)

    def test_a_refund_reopens_the_invoice_and_cannot_exceed_the_payment(self):
        before = self.receivable()
        payment = services.document_payments(self.ws, self.invoice["id"])[0]
        with self.assertRaises(RecordError):
            services.refund_document(self.ws, self.invoice["id"], payment[0], "99999", "2026-12-01")
        self.assertEqual(self.receivable(), before)
        services.refund_document(self.ws, self.invoice["id"], payment[0], "50.00", "2026-12-01")
        self.assertEqual(D(self.doc()["balance"]), D(self.invoice["balance"]) + 50)
        self.assertEqual(self.receivable(), before + 50)

    def test_sales_by_customer(self):
        result = services.run_report(self.ws, "by_customer", "2026-01-01", "2026-12-31")
        self.assertEqual(result.state, "ok", result.rows)
        self.assertEqual(result.rows[-1][0], "Total")
        self.assertEqual(D(result.rows[-1][1]),
                         sum(D(row[1]) for row in result.rows[1:-1]))


class FrequencyTests(unittest.TestCase):
    def test_quarterly_payments_retire_the_loan(self):
        rows = loans.amortization_schedule("1000.00", "0.08", 4, payments_per_year=4)
        self.assertEqual(rows[0].interest, D("20.00"))
        self.assertEqual(rows[-1].closing_balance, 0)
        changed = loans.variable_rate_schedule("1000.00", "0.08", 4, {3: "0.12"}, payments_per_year=4)
        self.assertGreater(changed[2].interest, rows[2].interest)
