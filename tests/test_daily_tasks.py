"""Copy, memorize, pay several bills and write off, checked against the ledger."""
import unittest
from datetime import date
from decimal import Decimal as D

import test_sales_and_statements as base
from aera import itemized_documents
from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, sales, services
from aera.ui.worksheet_logic import (CopyDocumentSheet, MemorizedSheet, PayBillsSheet, WriteOffSheet,
                                     BusinessInfoSheet, OpeningBalancesSheet, ReceivePaymentsSheet, SearchSheet,
                                     DiscountSheet, SalesReceiptSheet)


class Tests(unittest.TestCase):
    setUp, net = base.Tests.setUp, base.Tests.net

    def account(self, kind):
        return next(i for i, _n, t in self.accounts if t == kind)

    def document(self, kind, amount, day="2026-01-31"):
        if not services.list_parties(self.ws) or kind == "AP":
            if not any(p["kind"] == "vendor" for p in services.list_parties(self.ws)):
                services.save_party(self.ws, {"kind": "vendor", "name": "Supplier"})
        party = next(p["id"] for p in services.list_parties(self.ws) if p["kind"] == ("customer" if kind == "AR" else "vendor"))
        number = itemized_documents.approve_document(CompanyStore(self.ws.path), {
            "kind": kind, "party_id": party, "posted_on": day, "tax_rate": "0",
            "lines": [{"description": "Service", "quantity": "1", "unit_price": amount,
                       "account_id": self.account("INCOME" if kind == "AR" else "EXPENSE")}]})
        services.post_document(self.ws, number)
        return number

    def test_copy_and_sales_by_item(self):
        first = self.document("AR", "100.00")
        CopyDocumentSheet(self.ws).make({"copy": [[first, "2026-02-28"]]})
        self.assertEqual(self.net("RECEIVABLE"), D(200))
        rows = services.run_report(self.ws, "sales_by_item", "2026-01-01", "2026-12-31").rows
        self.assertEqual(rows[1:], (("Service", "2", "200.00"), ("Total", "", "200.00")))

    def test_memorized_month_end_runs_once_each(self):
        self.document("AR", "50.00")
        sheet = MemorizedSheet(self.ws)
        data = {"memorized": [["Retainer", "INV-0001", "month", "2026-02-28", "31"]]}
        self.assertIn("Entered 2", sheet.enter_due(data, today=date(2026, 3, 31)))
        self.assertEqual(data["memorized"][0][3], "2026-04-30")
        self.assertEqual(sheet.enter_due(data, today=date(2026, 3, 31)), "Nothing is due yet.")
        self.assertEqual(self.net("RECEIVABLE"), D(150))

    def test_memorized_journal_entry(self):
        lines = [(self.account("EXPENSE"), D("10"), ""), (self.account("BANK"), D("-10"), "")]
        entry_service.post_command(self.ws, entry_service.new_split_command(self.ws, "2026-01-05", "Rent", lines))
        MemorizedSheet(self.ws).enter_due({"memorized": [["Rent", "rent", "month", "2026-02-05", ""]]},
                                          today=date(2026, 2, 28))
        self.assertEqual(self.net("BANK"), D(-20))
        self.assertEqual(sales.next_date(date(2026, 1, 31), "quarter", 31), date(2026, 4, 30))

    def test_pay_bills_checks_everything_before_paying(self):
        one, two = self.document("AP", "40.00"), self.document("AP", "60.00")
        sheet = PayBillsSheet(self.ws)
        payment = [["2026-03-01", self.name("BANK")]]
        with self.assertRaises(ValueError):
            sheet.pay({"payment": payment, "bills": [[one, ""], [two, "999"]]})
        self.assertEqual(self.net("PAYABLE"), D(-100))
        self.assertEqual(len(sheet.from_books({})["bills"]), 2)
        self.assertIn("70.00", sheet.pay({"payment": payment, "bills": [[one, ""], [two, "30"]]}))
        self.assertEqual((self.net("PAYABLE"), self.net("BANK")), (D(-30), D(-70)))

    def test_write_off(self):
        number = self.document("AR", "80.00")
        WriteOffSheet(self.ws).write({"writeoff": [[number, "2026-04-01", self.name("EXPENSE")]]})
        self.assertEqual((self.net("RECEIVABLE"), self.net("EXPENSE"), self.net("INCOME")), (D(0), D(80), D(-80)))
        cash = services.run_report(self.ws, "cash_basis_profit_and_loss", "2026-01-01", "2026-12-31").rows
        self.assertEqual(tuple(cash[-1]), ("Net income", "", "0.00"))  # never received, so never income


if __name__ == "__main__":
    unittest.main()


class MoreTests(unittest.TestCase):
    setUp, net, account, document = base.Tests.setUp, base.Tests.net, Tests.account, Tests.document

    def test_receive_across_invoices_search_and_letterhead(self):
        one, two = self.document("AR", "40.00"), self.document("AR", "60.00")
        sheet = ReceivePaymentsSheet(self.ws)
        self.assertIn("70.00", sheet.receive({"payment": [["2026-03-01", self.name("BANK")]],
                                              "invoices": [[one, ""], [two, "30"]]}))
        self.assertEqual((self.net("RECEIVABLE"), self.net("BANK")), (D(30), D(70)))
        found = SearchSheet(self.ws).compute({"find": [["60.00"]]})
        self.assertIn("Invoice", [row[0] for row in found])
        BusinessInfoSheet(self.ws).before_save({})
        update_group(CompanyStore(self.ws.path), "businessinfo", dict,
                     lambda _c: ({"business": [["Acme", "1 Main St", "555-0100", ""]]}, None))
        rows = services.run_report(self.ws, "printed_invoice", "2026-01-01", "2026-12-31", account=f"doc:{one}").rows
        self.assertEqual(rows[1][0], "From: Acme, 1 Main St, 555-0100")

    def test_opening_balances_once(self):
        data = {"start": [["2026-01-01", self.name("EQUITY")]],
                "balances": [[self.name("BANK"), "1,000.00"], [self.name("LIABILITY"), "250"]]}
        OpeningBalancesSheet(self.ws).enter(data)
        self.assertEqual((self.net("BANK"), self.net("LIABILITY"), self.net("EQUITY")), (D(1000), D(-250), D(-750)))
        with self.assertRaises(ValueError):
            OpeningBalancesSheet(self.ws).enter(data)


class TermsTests(unittest.TestCase):
    setUp, net, account = base.Tests.setUp, base.Tests.net, Tests.account

    def invoice(self, amount, **more):
        party = next(p for p in services.list_parties(self.ws) if p["kind"] == "customer")
        number = itemized_documents.approve_document(CompanyStore(self.ws.path), dict({
            "kind": "AR", "party_id": party["id"], "posted_on": "2026-03-01", "tax_rate": "0",
            "lines": [{"description": "Work", "quantity": "1", "unit_price": amount,
                       "account_id": self.account("INCOME")}]}, **more))
        services.post_document(self.ws, number)
        return number, party

    def save(self, group, table, rows):
        update_group(CompanyStore(self.ws.path), group, dict, lambda _c: ({table: rows}, None))

    def test_terms_give_due_date_and_discount(self):
        number, _party = self.invoice("200.00", terms="2% 10 Net 30")
        doc, _book = sales._document(self.ws, number)
        self.assertEqual(doc["details"]["due_date"], "2026-03-31")
        late = {"discount": [[number, "2026-03-12", self.name("EXPENSE")]]}
        with self.assertRaises(ValueError):
            DiscountSheet(self.ws).give(late)
        DiscountSheet(self.ws).give({"discount": [[number, "2026-03-11", self.name("EXPENSE")]]})
        self.assertEqual((self.net("RECEIVABLE"), self.net("EXPENSE")), (D(196), D(4)))

    def test_credit_limit_and_products(self):
        _number, party = self.invoice("80.00")
        self.save("creditlimits", "limits", [[party["name"], "100", "slow payer"]])
        with self.assertRaises(ValueError):
            self.invoice("30.00")
        self.save("creditlimits", "limits", [])
        self.save("products", "products", [["Widget", "25.00", self.name("INCOME")]])
        SalesReceiptSheet(self.ws).record({"sale": [["Cash sales", "2026-03-02", self.name("BANK"), "", ""]],
                                           "lines": [["widget", "", "2", "", ""]]})
        self.assertEqual(self.net("BANK"), D(50))


class RoleAndProductTests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_only_managers_change_limits_and_company_information(self):
        from aera import security, web_screens
        from aera.ui.worksheet_logic import BusinessInfoSheet, CreditLimitsSheet
        for sheet in (CreditLimitsSheet, BusinessInfoSheet):
            screen = web_screens.SheetScreen("x", sheet)
            self.assertEqual(screen.save_permission, "accounts")
            with self.assertRaises(PermissionError):
                security.require_permission("user", screen.save_permission)

    def test_invoice_screen_fills_in_a_product(self):
        from PySide6.QtWidgets import QApplication
        from aera.ui.document_editor import ACCOUNT, DESCRIPTION, UNIT_PRICE, ItemizedDocumentDialog
        QApplication.instance() or QApplication([])
        account = self.name("INCOME")
        update_group(CompanyStore(self.ws.path), "products", dict,
                     lambda _c: ({"products": [["Widget", "25.00", account]]}, None))
        dialog = ItemizedDocumentDialog(self.ws)
        if not dialog.lines.rowCount():
            dialog.add_line()
        dialog.lines.item(0, DESCRIPTION).setText("widget")
        self.assertEqual((dialog.lines.item(0, UNIT_PRICE).text(), dialog.lines.cellWidget(0, ACCOUNT).currentText()),
                         ("25.00", account))


class BillDiscountAndSlipTests(unittest.TestCase):
    setUp, net, account = base.Tests.setUp, base.Tests.net, Tests.account
    invoice = TermsTests.invoice

    def test_discount_on_a_bill_and_packing_slip(self):
        services.save_party(self.ws, {"kind": "vendor", "name": "Supplier"})
        vendor = next(p["id"] for p in services.list_parties(self.ws) if p["kind"] == "vendor")
        bill = itemized_documents.approve_document(CompanyStore(self.ws.path), {
            "kind": "AP", "party_id": vendor, "posted_on": "2026-03-01", "tax_rate": "0", "terms": "1% 10 Net 30",
            "lines": [{"description": "Parts", "quantity": "1", "unit_price": "300",
                       "account_id": self.account("EXPENSE")}]})
        services.post_document(self.ws, bill)
        DiscountSheet(self.ws).give({"discount": [[bill, "2026-03-05", self.name("INCOME")]]})
        self.assertEqual((self.net("PAYABLE"), self.net("INCOME")), (D(-297), D(-3)))
        invoice, _party = self.invoice("80.00")
        rows = services.run_report(self.ws, "packing_slip", "2026-01-01", "2026-12-31", account=f"doc:{invoice}").rows
        self.assertEqual(rows[-1], ("Work", "1"))
        self.assertNotIn("80.00", str(rows))


class ReconciliationReportTests(unittest.TestCase):
    setUp, account = base.Tests.setUp, Tests.account

    def test_report_lists_cleared_and_uncleared_lines(self):
        from aera import bank_review
        mapping = {"name": "m", "fields": {"date": "Date", "payee": "Description", "amount": "Amount"}}
        services.import_bank_file(self.ws, b"Date,Description,Amount\n2026-01-05,One,100.00\n2026-01-09,Two,50.00\n",
                                  "s.csv", bank_account_id=self.account("BANK"), granted_by="A", mapping=mapping)
        lines = bank_review.read_book(CompanyStore(self.ws.path)).lines
        first = next(l for l in lines if l.description == "One")
        services.bank_categorise(self.ws, first.provider_id, self.account("INCOME"))
        services.bank_post(self.ws, first.provider_id, actor="A")
        _payload, preview = services.bank_reconcile_preview(self.ws, "2026-01-31", "0", "100.00")
        services.bank_reconcile(self.ws, "2026-01-31", "0", "100.00", confirmed=preview, actor="A")
        rows = services.run_report(self.ws, "reconciliation_report", "2026-01-01", "2026-01-31").rows
        self.assertEqual(rows[1:], (("", "Beginning balance", "0.00"), ("", "Cleared on this statement", ""),
                                    ("2026-01-05", "One", "100.00"),
                                    ("2026-01-31", "Statement ending balance", "100.00"), ("", "Not cleared", ""),
                                    ("2026-01-09", "Two", "50.00")))

    def test_an_ordinary_user_cannot_close_the_books_or_enter_opening_balances(self):
        from aera import security
        from aera.ui.worksheet_logic import OpeningBalancesSheet, PeriodLockSheet
        security.sign_in(self.ws.path, {"username": "clerk", "role": "user"})
        self.addCleanup(security.sign_out_all)
        with self.assertRaises(PermissionError):
            PeriodLockSheet(self.ws).lock({"lock": [["2026-01-31"]]})
        with self.assertRaises(PermissionError):
            OpeningBalancesSheet(self.ws).enter({"start": [["2026-01-01", self.name("EQUITY")]],
                                                 "balances": [[self.name("BANK"), "1"]]})
