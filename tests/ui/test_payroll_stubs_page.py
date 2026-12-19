import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import date
from pathlib import Path
import tempfile
import unittest

from PySide6.QtWidgets import QApplication

from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import approve_run, run_payroll
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.shell import MainWindow
from test_payroll_posting_service import META
from test_payroll_v1 import emp, no_tax_confirmed

APP = QApplication.instance() or QApplication([])


def extracted_text(pdf_bytes):
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover
        raise unittest.SkipTest("pypdf is not installed")
    import io
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(page.extract_text() for page in reader.pages)


class PayrollStubExportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.out = Path(self.folder.name) / "stubs"
        self.out.mkdir()
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.path = Path(self.folder.name) / "payroll-stubs.aera"
        CompanyStore.create(self.path, META, b"controlled fixture")
        approved = approve_run(run_payroll("RUN-S1", date(2026, 6, 15), [emp()], "Preparer A", 2026,
                                           no_tax_confirmed()), "Approver B")
        save_pay_run(CompanyStore(self.path), approved)
        draft = run_payroll("RUN-S2", date(2026, 6, 30), [emp(employee_id="E-2", name="Synthetic Draft")],
                            "Preparer A", 2026, no_tax_confirmed())
        save_pay_run(CompanyStore(self.path), draft)

    def _page(self):
        workspace = services.open_company(self.path, None)
        self.win._open(workspace)
        self.win.open_page("payroll")
        return self.win.tabs.currentWidget()

    def test_saves_one_pdf_per_employee_with_name_and_pay_date(self):
        page = self._page()
        paths = page.do_save_stubs("RUN-S1", str(self.out))
        self.assertEqual(len(paths), 1)
        target = Path(paths[0])
        self.assertEqual(target.parent, self.out.resolve() if target.is_absolute() and not str(target).startswith(str(self.out)) else self.out)
        self.assertEqual(target.name, "RUN-S1-E-1-stub.pdf")
        text = extracted_text(target.read_bytes())
        self.assertIn("Synthetic Employee", text)
        self.assertIn("Pay date: 2026-06-15", text)
        self.assertIn("not issued", text)
        self.assertIn("Saved 1 pay stub PDF(s)", page.notice.text())
        self.assertIn("shown as the pay date", page.notice.text())

    def test_custom_period_and_check_numbers_appear(self):
        page = self._page()
        paths = page.do_save_stubs("RUN-S1", str(self.out), period_start="2026-06-01",
                                   period_end="2026-06-15", check_numbers={"E-1": 1001})
        text = extracted_text(Path(paths[0]).read_bytes())
        self.assertIn("Check No. 1001", text)
        self.assertIn("Pay period: 2026-06-01 to 2026-06-15", text)
        self.assertNotIn("shown as the pay date", page.notice.text())

    def test_bad_requests_are_refused_and_write_nothing(self):
        page = self._page()
        self.assertIsNone(page.do_save_stubs("RUN-NONE", str(self.out)))
        self.assertIn("No saved pay run", page.notice.text())
        # draft runs are refused by the stub renderer
        self.assertIsNone(page.do_save_stubs("RUN-S2", str(self.out)))
        self.assertIn("approved", page.notice.text())
        self.assertEqual(list(self.out.iterdir()), [])
        missing = Path(self.folder.name) / "does-not-exist"
        self.assertIsNone(page.do_save_stubs("RUN-S1", str(missing)))
        self.assertIn("existing folder", page.notice.text())
        self.assertIsNone(page.do_save_stubs("RUN-S1", "  "))
        self.assertIsNone(page.do_save_stubs("RUN-S1", str(self.out), period_start="2026-06-15",
                                             period_end="2026-06-01"))
        self.assertIn("ends before it starts", page.notice.text())
        self.assertIsNone(page.do_save_stubs("RUN-S1", str(self.out), period_start="bad-date"))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_run_without_results_is_refused(self):
        page = self._page()
        approved = approve_run(run_payroll("RUN-BASE", date(2026, 7, 1), [emp()], "Preparer A", 2026,
                                           no_tax_confirmed()), "Approver B")
        empty = replace(approved, run_id="RUN-EMPTY", results=())
        save_pay_run(CompanyStore(self.path), empty)
        page.refresh()
        self.assertIsNone(page.do_save_stubs("RUN-EMPTY", str(self.out)))
        self.assertIn("no employee results", page.notice.text())
        self.assertEqual(list(self.out.iterdir()), [])

    def test_unsafe_employee_id_stays_inside_folder_and_duplicates_do_not_overwrite(self):
        page = self._page()
        odd = approve_run(run_payroll("RUN/ODD", date(2026, 8, 1),
                                      [emp(employee_id="../E 1", name="Synthetic One"),
                                       emp(employee_id="E", name="Synthetic Two")],
                                      "Preparer A", 2026, no_tax_confirmed()), "Approver B")
        save_pay_run(CompanyStore(self.path), odd)
        page.refresh()
        paths = page.do_save_stubs("RUN/ODD", str(self.out))
        self.assertEqual(len(paths), 2)
        self.assertEqual(len(set(paths)), 2)
        for path in paths:
            target = Path(path).resolve()
            self.assertEqual(target.parent, self.out.resolve())
            self.assertTrue(target.name.endswith(".pdf"))
            self.assertNotIn("/", target.name)
        self.assertEqual(len(list(self.out.iterdir())), 2)

    def test_button_is_enabled_only_for_an_approved_run(self):
        page = self._page()
        page.table.clearSelection()
        self.assertFalse(page.stubs_button.isEnabled())
        self.assertEqual(page.table.rowCount(), 2)
        for row in range(page.table.rowCount()):
            run_id = page.table.item(row, 0).text()
            page.table.selectRow(row)
            if run_id == "RUN-S1":
                self.assertTrue(page.stubs_button.isEnabled())
            else:
                self.assertFalse(page.stubs_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
