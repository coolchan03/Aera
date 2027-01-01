"""The desktop Taxora screen: pick lists, export and adjustments."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication, QComboBox, QStyleOptionViewItem

from aera.storage import CompanyStore
from aera.taxora_import import book_sha256
from aera.ui import entry_service, sample_company, services, worksheets
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window = MainWindow(self.folder / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.ws = self.window.workspace = sample_company.create(self.folder / "T.aera", ControlledLedgerEngine())
        self.page = worksheets.PAGES["taxora"](self.window)
        self.page.add("settings", ["1120-S", "2026", "accrual"])
        self.page.load_from_books()

    def editor(self, grid, row, column):
        table = self.page.grids[grid]
        return table.itemDelegate().createEditor(table, QStyleOptionViewItem(), table.model().index(row, column))

    def test_group_cells_offer_the_groups_of_the_return(self):
        box = self.editor("accounts", 0, 2)
        self.assertIsInstance(box, QComboBox)
        names = [box.itemText(i) for i in range(box.count())]
        self.assertIn("gross_receipts", names)
        self.assertNotIn("supplies", names)
        self.assertNotIsInstance(self.editor("accounts", 0, 0), QComboBox)
        table = self.page.grids["accounts"]
        box.setCurrentText("other_income")
        table.itemDelegate().setModelData(box, table.model(), table.model().index(0, 2))
        self.assertEqual(table.item(0, 2).text(), "other_income")

    def test_saves_and_comes_back(self):
        self.assertTrue(self.page.save(), self.page.notice.text())
        again = worksheets.PAGES["taxora"](self.window)
        self.assertEqual(again.rows("settings"), [["1120-S", "2026", "accrual"]])
        self.assertEqual(again.rows("accounts"), self.page.rows("accounts"))

    def test_adjustment_file_is_described_then_posted(self):
        types, names, _ = services.company_types(self.ws)
        postable = {i for i, _n, _k in entry_service.accounts(self.ws)}  # headings refuse entries
        expense, bank = (next(a for a, t in types.items() if t == kind and a in postable and "Payroll" not in names[a])
                         for kind in ("EXPENSE", "BANK"))
        snapshot = CompanyStore(self.ws.path).read()
        company = snapshot.metadata["company_id"]
        proposal = {"proposal_id": str(uuid4()), "company_id": company, "source_package_id": str(uuid4()),
                    "source_book_sha256": book_sha256(services.read_postings_for(self.ws), types),
                    "scope": "financial_book", "tax_year": 2026, "reason": "Synthetic reason",
                    "source_company_generation": snapshot.generation,
                    "journal": {"command_id": str(uuid4()), "company_id": company, "posted_on": "2026-12-31",
                                "currency": "USD", "description": "Year-end entry", "kind": "journal",
                                "splits": [{"account_id": expense, "value": "10.00", "memo": ""},
                                           {"account_id": bank, "value": "-10.00", "memo": ""}]}}
        logic = self.page.logic(self.ws)
        proposals, text = logic.read_adjustments(json.dumps({"proposals": [proposal]}))
        for part in ("2026-12-31", "Year-end entry", "debit 10.00", "Synthetic reason"):
            self.assertIn(part, text)
        before = len(services.read_postings_for(self.ws))
        self.page.post_adjustments(proposals)
        self.assertEqual(len(services.read_postings_for(self.ws)), before + 1, self.page.notice.text())


if __name__ == "__main__":
    unittest.main()
