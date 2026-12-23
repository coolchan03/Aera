"""Everything posted to the ledger shows in the app's own books and reports."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import entry_service, sample_company
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class PostedInBooksTests(unittest.TestCase):
    def test_invoices_bills_and_payments_appear(self):
        with tempfile.TemporaryDirectory() as folder:
            ws = sample_company.create(Path(folder) / "T.aera", ControlledLedgerEngine())
            found = " | ".join(p["description"] for p in entry_service.saved_postings(ws))
            for wanted in ("Invoice INV-", "Bill BILL-", "on invoice", "on bill"):
                self.assertIn(wanted, found)
