"""Party history: the Correct to gross basis action for a needs-review deposit. Offscreen, synthetic data only."""
from decimal import Decimal as D
from pathlib import Path
import os
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

from aera import arap_posting as ap  # noqa: E402
from aera import deposit_correction as dc  # noqa: E402
from aera import party_book  # noqa: E402
from aera.ar_ap import ReceivablesBook  # noqa: E402
from aera.company_records import load_state, update_group  # noqa: E402
from aera.ui import receivables_pages as pages  # noqa: E402
from aera.ui import services  # noqa: E402
from tests.test_deposit_correction import accounts, legacy_book  # noqa: E402
from tests.test_deposit_posting import _FakeService, synthetic_company  # noqa: E402

APP = QApplication.instance() or QApplication([])


def _workspace(folder, demo=False):
    path, store, customer = synthetic_company(folder)
    book = legacy_book(customer)
    update_group(store, "receivables", ReceivablesBook, lambda b: (book, None))
    ap._save_link(store, ap.Link("INV-1", "AR", "INV-1", "", "c-inv", "txn-inv", "2026-03-01"))
    workspace = services.Workspace(path=Path(path), name="Synthetic", demo=demo, service=_FakeService(accounts()))
    return workspace, customer


class CorrectButtonTests(unittest.TestCase):
    def _page(self, folder, demo=False):
        workspace, customer = _workspace(folder, demo)
        page = pages.HistoryPage(workspace, customer)
        return page, workspace

    def _select(self, page, deposit_id):
        index = next(i for i, d in enumerate(page._deposit_rows) if d["deposit_id"] == deposit_id)
        page.deposits.setCurrentCell(index, 0)

    def test_needs_review_row_has_the_action_and_cancel_changes_nothing(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-ui-") as folder:
            page, workspace = self._page(folder)
            self._select(page, "DEP-OLD")
            before = load_state(services._records_store(workspace))
            with mock.patch.object(QInputDialog, "getText", return_value=("entered net", True)), \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask:
                page.correct_selected_deposit()
            text = ask.call_args.args[2]
            self.assertIn("Reverse deposit DEP-OLD", text)
            self.assertIn("as a new deposit", text)
            self.assertIn("INV-1", text)
            after = load_state(services._records_store(workspace))
            self.assertEqual(after["receivables"].to_dict(), before["receivables"].to_dict())
            self.assertFalse(after.get(dc.GROUP))
            self.assertIn("cancelled", page.post_notice.text())

    def test_reason_is_required(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-ui-") as folder:
            page, workspace = self._page(folder)
            self._select(page, "DEP-OLD")
            with mock.patch.object(QInputDialog, "getText", return_value=("   ", True)), \
                    mock.patch.object(QMessageBox, "question") as ask:
                page.correct_selected_deposit()
            ask.assert_not_called()
            self.assertIn("reason is required", page.post_notice.text())
            self.assertFalse(load_state(services._records_store(workspace)).get(dc.GROUP))

    def test_confirmed_correction_reverses_and_shows_new_deposit(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-ui-") as folder:
            page, workspace = self._page(folder)
            self._select(page, "DEP-OLD")
            with mock.patch.object(QInputDialog, "getText", return_value=("entered net", True)), \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                page.correct_selected_deposit()
            saved = load_state(services._records_store(workspace))[dc.GROUP]
            self.assertEqual(len(saved), 1)
            self.assertIn("reversed and replaced by", page.post_notice.text())
            rows = {d["deposit_id"]: d for d in page._deposit_rows}
            self.assertEqual(rows["DEP-OLD"]["ledger"], f"reversed and replaced by {saved[0]['replaced_by_deposit_id']}")

    def test_demo_company_is_refused_with_demo_label(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-ui-") as folder:
            page, workspace = self._page(folder, demo=True)
            self._select(page, "DEP-OLD")
            with mock.patch.object(QInputDialog, "getText", return_value=("entered net", True)), \
                    mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as ask:
                page.correct_selected_deposit()
            ask.assert_not_called()
            self.assertTrue(page.post_notice.text().startswith("Not corrected: [DEMO]"), page.post_notice.text())
            self.assertFalse(load_state(services._records_store(workspace)).get(dc.GROUP))


if __name__ == "__main__":
    unittest.main()
