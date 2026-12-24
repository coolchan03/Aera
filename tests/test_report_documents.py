"""Sales by Customer and Purchases by Vendor open the invoices and bills behind each name (M10). Synthetic data."""
import tempfile
import unittest
from pathlib import Path

from aera.ui import services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class ReportDocumentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "R.aera", "R", ControlledLedgerEngine())

    def test_each_name_lists_its_documents_with_what_is_open(self):
        alba = services.save_party(self.ws, {"kind": "customer", "name": "Alba Synthetic"})["id"]
        vend = services.save_party(self.ws, {"kind": "vendor", "name": "Vend Synthetic"})["id"]
        first = services.create_document(self.ws, "AR", alba, "500.00", "2026-03-01")
        services.create_document(self.ws, "AR", alba, "120.00", "2026-04-01")
        services.create_document(self.ws, "AR", alba, "999.00", "2027-01-02")  # outside the dates
        services.create_document(self.ws, "AP", vend, "80.00", "2026-03-10")
        doc_id = first["id"] if isinstance(first, dict) else first
        services.post_document(self.ws, doc_id)
        services.credit_document(self.ws, doc_id, "50.00", "2026-03-05")
        services.record_payment(self.ws, doc_id, "200.00", "2026-03-20")
        report = services.sales_by_customer(self.ws, "2026-01-01", "2026-12-31")
        docs = services.report_documents(self.ws, "2026-01-01", "2026-12-31")
        # Alba: 500 - 50 credit + 120 = 570 on the report; the first invoice is 500 - 50 - 200 = 250 open.
        self.assertEqual(report.rows[1], ["Alba Synthetic", "570.00"])
        self.assertEqual([(d["posted_on"], d["total"], d["credits"], d["paid"], d["open"]) for d in docs["Alba Synthetic"]],
                         [("2026-03-01", "500.00", "50.00", "200.00", "250.00"),
                          ("2026-04-01", "120.00", "0.00", "0.00", "120.00")])
        self.assertEqual(list(services.report_documents(self.ws, "2026-01-01", "2026-12-31", "by_vendor")),
                         ["Vend Synthetic"])



class DesktopTextTests(unittest.TestCase):
    def test_the_desktop_drill_text_lists_one_name(self):
        with tempfile.TemporaryDirectory() as folder:
            ws = services.create_company(Path(folder) / "D.aera", "D", ControlledLedgerEngine())
            vend = services.save_party(ws, {"kind": "vendor", "name": "Vend Synthetic"})["id"]
            bill = services.create_document(ws, "AP", vend, "80.00", "2026-03-10")
            bill_id = bill["id"] if isinstance(bill, dict) else bill
            text = services.report_documents_text(ws, "2026-01-01", "2026-12-31", "by_vendor", "Vend Synthetic ")
            self.assertEqual(text, f"2026-03-10  {bill_id}: total 80.00, credits 0.00, paid 0.00, open 80.00")
            self.assertEqual(services.report_documents_text(ws, "2026-01-01", "2026-12-31", "by_vendor", "Nobody"), "")


if __name__ == "__main__":
    unittest.main()
