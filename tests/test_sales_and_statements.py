"""Sales receipts, finance charges and one customer's statement against the engine the browser edition uses."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.worksheet_logic import FinanceChargeSheet, SalesReceiptSheet
from aera.xml_engine import XmlEngine


class Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "synthetic.aera", "Synthetic Co", XmlEngine())
        self.accounts = entry_service.accounts(self.ws)
        self.name = lambda kind: next(n for _i, n, t in self.accounts if t == kind)
        services.save_party(self.ws, {"kind": "customer", "name": "Cash sales"})

    def net(self, kind):
        ids = {i for i, _n, t in self.accounts if t == kind}
        return sum((D(v) for p in read_postings(CompanyStore(self.ws.path)) for a, v in p["splits"] if a in ids), D(0))

    def test_receipt_charge_and_statement(self):
        sale = {"sale": [["Cash sales", "2026-03-02", self.name("BANK"), "0", ""]],
                "lines": [["Widgets", self.name("INCOME"), "2", "25.00", ""]]}
        sheet = SalesReceiptSheet(self.ws)
        self.assertEqual(sheet.compute(sale)[-1], ("Total", "50.00"))
        self.assertIn("50.00", sheet.record(sale))
        self.assertEqual((self.net("BANK"), self.net("INCOME"), self.net("RECEIVABLE")), (D(50), D(-50), D(0)))

        late = SalesReceiptSheet(self.ws)  # an unpaid invoice to charge
        from aera import itemized_documents
        fields = {"kind": "AR", "party_id": services.list_parties(self.ws)[0]["id"], "posted_on": "2026-01-01",
                  "due_date": "2026-01-01", "tax_rate": "0",
                  "lines": [{"description": "Work", "quantity": "1", "unit_price": "365.00",
                             "account_id": next(i for i, _n, t in self.accounts if t == "INCOME")}]}
        invoice = itemized_documents.approve_document(CompanyStore(self.ws.path), fields)
        services.post_document(self.ws, invoice)
        terms = {"terms": [["2026-01-31", "10", "10", "0", self.name("INCOME")]]}
        charges = FinanceChargeSheet(self.ws)
        self.assertEqual(charges.compute(terms)[0][-1], "3.00")  # 365 x 10% x 30/365
        self.assertIn("Charged", charges.charge(terms))
        self.assertEqual(self.net("RECEIVABLE"), D("368.00"))
        self.assertEqual(charges.compute(terms), [])  # not charged twice

        party = services.list_parties(self.ws)[0]["id"]
        report = services.run_report(self.ws, "customer_statement", "2026-01-01", "2026-12-31", account=f"cust:{party}")
        self.assertEqual(report.rows[-1], ("2026-12-31", "Balance due", "", "368.00"))
        self.assertIn("Synthetic Co", report.title)
        self.assertEqual(services.run_report(self.ws, "customer_statement", "2026-01-01", "2026-12-31").state,
                         "unavailable")
        pnl = services.run_report(self.ws, "profit_and_loss", "2026-01-01", "2026-12-31").rows
        self.assertIn(["Total income", "", "418.00"], pnl)
        sheet_rows = services.run_report(self.ws, "balance_sheet", "2026-01-01", "2026-12-31").rows
        self.assertIn(["Total liabilities", "", "0.00"], sheet_rows)

    def test_a_receipt_that_cannot_be_read_changes_nothing(self):
        bad = {"sale": [["Nobody", "2026-03-02", self.name("BANK"), "0", ""]],
               "lines": [["Widgets", self.name("INCOME"), "1", "5", ""]]}
        with self.assertRaises(ValueError):
            SalesReceiptSheet(self.ws).record(bad)
        self.assertEqual(read_postings(CompanyStore(self.ws.path)), [])


if __name__ == "__main__":
    unittest.main()


class PrintedInvoiceTests(unittest.TestCase):
    setUp, net = Tests.setUp, Tests.net

    def test_printed_invoice_adds_up(self):
        SalesReceiptSheet(self.ws).record({"sale": [["Cash sales", "2026-03-02", self.name("BANK"), "8", self.name("LIABILITY")]],
                                           "lines": [["Widgets", self.name("INCOME"), "2", "25.00", ""]]})
        choice = next(a for a, _n in services.report_accounts(self.ws) if a.startswith("doc:"))
        rows = services.run_report(self.ws, "printed_invoice", "2026-01-01", "2026-12-31", account=choice).rows
        found = {row[0]: row[3] for row in rows}
        self.assertEqual((found["Subtotal"], found["Tax (8%)"], found["Total"], found["Balance due"]),
                         ("50.00", "4.00", "54.00", "0.00"))
        self.assertEqual(self.net("BANK"), D("54"))  # the sales tax on a receipt is charged and banked
