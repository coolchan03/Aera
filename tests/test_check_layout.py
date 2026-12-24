"""The check designer: where each item prints, saved per company, with a sample page (M18). Synthetic data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from aera.ui import check_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


def text_positions(pdf):
    """(x, y) points of each text line in our one-page PDF, with its text."""
    import re
    return {m.group(3): (float(m.group(1)), float(m.group(2)))
            for m in re.finditer(r"([\d.]+) ([\d.]+) Td \(([^)]*)\)", pdf.decode("cp1252"))}


class CheckLayoutTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ws = services.create_company(self.folder / "C.aera", "C", ControlledLedgerEngine())

    def test_the_standard_layout_prints_where_it_always_did(self):
        at = text_positions(check_service.sample_pdf(check_service.check_layout(self.ws)))
        # Date at 160 mm across, 20 mm down: 160 * 72 / 25.4 = 453.54 pt; 792 - 20 * 72 / 25.4 = 735.31 pt.
        self.assertEqual(at["2026-01-31"], (453.54, 735.31))
        self.assertEqual(at["Expense account: sample   1,234.56"], (70.87, 457.51))  # 118 mm down

    def test_a_saved_layout_moves_each_item_and_is_used_for_real_checks(self):
        values = check_service.layout_values(check_service.check_layout(self.ws))
        values.update(payee_x="30", payee_y="40", font_size="10")
        check_service.save_layout(self.ws, check_service.clean_layout(values))
        _book, pdf = check_service.write(self.ws, payee="Example Payee", amount="12.50", day="2026-12-04", memo="m",
                                         account="Office", first_number="1001", offset_y="2")
        at = text_positions(pdf)
        # 30 mm = 85.04 pt; 40 + 2 mm offset = 42 mm down: 792 - 119.06 = 672.94 pt.
        self.assertEqual(at["Example Payee"], (85.04, 672.94))
        self.assertIn(b"/F1 10 Tf", pdf)

    def test_off_page_or_unreadable_values_are_refused(self):
        for values, words in (({"amount_x": "220"}, "off the page"), ({"memo_y": "ten"}, "as a number"),
                              ({"font_size": "7"}, "8 to 14")):
            with self.assertRaisesRegex(ValueError, words):
                check_service.clean_layout(values)

    def test_the_desktop_dialog_saves_and_prints_a_sample(self):
        from PySide6.QtWidgets import QApplication
        from aera.ui.checks_page import ChecksPage
        from aera.ui.shell import MainWindow
        QApplication.instance() or QApplication([])
        window = MainWindow(self.folder / "config")
        self.addCleanup(window.deleteLater)
        window.workspace = self.ws
        page = ChecksPage(window)
        page.layout_requested({"date_x": "150"}, sample_path=str(self.folder / "s.pdf"))
        self.assertTrue((self.folder / "s.pdf").read_bytes().startswith(b"%PDF"))
        self.assertEqual(check_service.check_layout(self.ws)["date"], (160, 20))  # a sample saves nothing
        page.layout_requested({"date_x": "150"})
        self.assertEqual(check_service.check_layout(self.ws)["date"], (150.0, 20.0))
        page.layout_requested({"date_x": "999"})
        self.assertIn("off the page", page.notice.text())


if __name__ == "__main__":
    unittest.main()
