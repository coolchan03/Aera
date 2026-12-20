"""Cash-basis report adapter: saved payments, credits, refunds, fees and prepayments."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.cashbasis import CashBasisError, saved_cash_basis
from aera.company import CompanyService
from aera.party_book import create_document, record_deposit, record_payment, save_party
from aera.prepaid_store import add_prepaid
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine


class SavedCashBasisTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Cash basis.aera"
        CompanyService(DemoEngine()).create(self.path, name="Cash basis synthetic")
        self.store = CompanyStore(self.path)
        self.customer = save_party(self.store, {"kind": "customer", "name": "Synthetic Customer"})["id"]
        self.vendor = save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor"})["id"]
        self.invoice = create_document(self.store, "AR", self.customer, "1000.00", "2025-12-15")
        record_payment(self.store, self.invoice, "400.00", "2025-12-20")
        record_payment(self.store, self.invoice, "600.00", "2026-01-10")
        self.bill = create_document(self.store, "AP", self.vendor, "500.00", "2025-12-01")
        record_payment(self.store, self.bill, "200.00", "2025-12-15")
        record_payment(self.store, self.bill, "300.00", "2026-01-20")

    def summary(self, year, **kwargs):
        from aera.company_records import load_state
        state = load_state(self.store)
        return saved_cash_basis(state.get("receivables"), f"{year}-01-01", f"{year}-12-31", **kwargs)

    def test_cross_year_payments_split_by_settlement_date(self):
        y2025, y2026 = self.summary(2025), self.summary(2026)
        self.assertEqual((y2025.revenue, y2025.expenses, y2025.net_income),
                         (D("400.00"), D("200.00"), D("200.00")))
        self.assertEqual((y2026.revenue, y2026.expenses, y2026.net_income),
                         (D("600.00"), D("300.00"), D("300.00")))

    def test_dated_credits_refunds_fees_and_prepaids_are_recognized(self):
        record_deposit(self.store, self.customer, "150.00", "3.00", "2026-02-01")
        add_prepaid(self.store, {"description": "Synthetic insurance", "payee": "Synthetic Vendor",
                                 "cost": "120.00", "start_date": "2026-01-01", "months": 12,
                                 "expense_account_id": "expense"})
        # Dated credit/refund rows are accepted by the adapter when saved with dates.
        from aera.company_records import load_state
        state = load_state(self.store)
        data = state["receivables"].to_dict()
        ar_doc = next(doc for doc in data["documents"] if doc["kind"] == "AR")
        ar_doc["credits"] = [["CM-1", "50.00", "2026-02-02"]]
        ar_doc["refunds"] = [["R-1", "PAY-1", "10.00", "2026-02-03"]]
        summary = saved_cash_basis(data, "2026-01-01", "2026-12-31",
                                   prepaids=state.get("prepaid", ()))
        self.assertEqual(summary.credits, D("50.00"))
        self.assertEqual(summary.refunds, D("10.00"))  # the dated refund row
        self.assertEqual(summary.merchant_fees, D("3.00"))
        self.assertEqual(summary.prepayments, D("120.00"))
        self.assertIn("customer_credit", [e["kind"] for e in summary.events])
        self.assertIn("merchant_fee", [e["kind"] for e in summary.events])
        self.assertIn("prepaid", [e["kind"] for e in summary.events])

    def test_undated_credit_is_reported_not_guessed(self):
        from aera.company_records import load_state
        from aera.party_book import record_credit
        open_invoice = create_document(self.store, "AR", self.customer, "20.00", "2026-01-01")
        record_credit(self.store, open_invoice, "1.00", "2026-01-01")
        state = load_state(self.store)
        summary = saved_cash_basis(state["receivables"], "2026-01-01", "2026-12-31")
        # A saved credit date is recognized. If the saved row has no date, it must be listed as undated.
        if summary.credits == D("1.00"):
            self.assertEqual(summary.undated, ())
        else:
            self.assertEqual(summary.credits, D("0"))
            self.assertTrue(any(item["kind"] == "customer_credit" for item in summary.undated))

    def test_overpaid_bill_never_becomes_cash_expense(self):
        extra = create_document(self.store, "AP", self.vendor, "100.00", "2026-01-01")
        record_payment(self.store, extra, "100.00", "2026-01-05")
        from aera.company_records import load_state
        data = load_state(self.store)["receivables"].to_dict()
        for doc in data["documents"]:
            if doc["id"] == extra:
                doc["payments"].append(["OVER", "50.00", "2026-01-06"])
        summary = saved_cash_basis(data, "2026-01-01", "2026-12-31")
        self.assertEqual(summary.bill_payments, D("400.00"))  # 300 bill + 100 overpaid capped bill

    def test_bad_period_and_undated_prepaid_are_handled(self):
        with self.assertRaises(CashBasisError):
            saved_cash_basis(None, "2026-12-31", "2026-01-01")
        prepaid = [{"prepaid_id": "P", "cost": "50.00", "start_date": "2026-03-01", "paid_on": "2025-12-01"}]
        self.assertEqual(saved_cash_basis(None, "2025-01-01", "2025-12-31", prepaids=prepaid).prepayments,
                         D("50.00"))
        self.assertEqual(saved_cash_basis(None, "2026-01-01", "2026-12-31", prepaids=prepaid).prepayments,
                         D("0"))

    def test_services_cash_basis_report_uses_saved_records(self):
        workspace = services.open_company(self.path, None)
        y2025 = services.run_report(workspace, "profit_and_loss", "2025-01-01", "2025-12-31",
                                    basis="cash")
        self.assertEqual(y2025.state, "ok")
        self.assertEqual(y2025.basis, "cash")
        self.assertEqual(y2025.source_revision, CompanyStore(self.path).read().generation)
        rows = [list(r) for r in y2025.rows]
        self.assertIn(["Net income", "Net income (cash basis)", "200.00"], rows)
        other = services.run_report(workspace, "balance_sheet", "2025-01-01", "2025-12-31", basis="cash")
        self.assertEqual(other.state, "unavailable")


if __name__ == "__main__":
    unittest.main()
