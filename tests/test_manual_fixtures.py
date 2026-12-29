"""Worked examples from docs/reference/Aera_Implementation_Manual.md sections 6, 8 and 9 (work plan part A),
run against the existing modules. Synthetic data only."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import depreciation, itemized_documents, loans, reconciliation
from aera.ar_ap import ReceivablesBook
from aera.cashbasis import SettlementEvent, cash_basis_revenue
from aera.lease_accounting import _present_value
from aera.payroll_roles import PAYROLL_ROLES
from aera.payroll_v1 import (EmployeeInput, EmployeeResult, PayRun, StateRules, W4Inputs, employee_result,
                             journal_for_run)

ROLES = {role.key: role.key for role in PAYROLL_ROLES if role.required}


class JournalFixtures(unittest.TestCase):
    def test_section_6_journal(self):
        result = EmployeeResult(
            "E1", "Test", "TX", D("1000"), D("0"), D("0"), D("1000"), D("80"), D("30"), D("62"), D("14.50"), D("0"),
            D("62"), D("14.50"), D("6"), D("813.50"), D("10"), True)
        run = PayRun("R", date(2026, 3, 6), 2026, "P", "approved", "A", (result,))
        lines = dict(journal_for_run(run, ROLES).lines)
        self.assertEqual(sum(v for v in lines.values() if v > 0), D("1092.50"))
        self.assertEqual(sum(lines.values()), 0)
        self.assertEqual(-(lines["withholding"] + lines["fica"]), D("263"))  # 233 federal plus 30 state
        self.assertEqual((lines["employer_tax"], lines["net_pay"]), (D("92.50"), D("-813.50")))

    def test_section_6_benefit_wages(self):
        w4 = W4Inputs(False, D(0), D(0), D(0), D(0))
        person = EmployeeInput("E1", "Test", "TX", "single", 26, None, D(0), None, D("2000"), D(40), D("1.5"), w4,
                               pretax=(("medical", D("100")),), retirement=D("150"), roth=D("50"))
        r = employee_result(person, 2026, StateRules(), date(2026, 3, 6))
        self.assertEqual((r.income_wages, r.fica_wages), (D("1750"), D("1900")))
        taxes = r.income_tax + r.ss_employee + r.medicare_employee
        self.assertEqual(r.net_pay + taxes, D("1700"))


class LoanLeaseAssetFixtures(unittest.TestCase):
    def test_loan_month_and_daily_interest(self):
        first = loans.amortization_schedule("12000", "0.06", 24)[0]
        self.assertEqual(first.interest, D("60.00"))
        split = loans.allocate_payment("550", "60", "10", "0")
        self.assertEqual((split.interest, split.fees, split.principal), (D("60"), D("10"), D("480")))
        self.assertEqual(loans.simple_interest_for_days(D("12000"), D("0.06"), 30, 365), D("59.18"))

    def test_lease_present_value_at_ten_percent(self):
        payments = [D("1100"), D("1100")]
        opening = _present_value(payments, D("0.10"), "arrears")  # the rate argument is per period
        interest = (opening * D("0.10")).quantize(D("0.01"))
        self.assertEqual((opening, interest, opening + interest - D("1100")),
                         (D("1909.09"), D("190.91"), D("1000.00")))

    def test_straight_line_and_disposal(self):
        rows = depreciation.straight_line_schedule("12000", "2000", 5)
        self.assertEqual((rows[1].amount, rows[1].net_book_value), (D("2000.00"), D("8000.00")))
        sale = depreciation.dispose_asset("12000", "4000", "9000", "2028-01-01")
        self.assertEqual((sale.net_book_value, sale.gain_loss), (D("8000"), D("1000")))


class BusinessFixtures(unittest.TestCase):
    def test_cash_receipts_across_year_end(self):
        events = [SettlementEvent("p1", "INV-1", "payment", "2026-12-28", D("300")),
                  SettlementEvent("p2", "INV-1", "payment", "2027-01-08", D("700"))]
        self.assertEqual(cash_basis_revenue(events, "2026-01-01", "2026-12-31").amount, D("300"))
        self.assertEqual(cash_basis_revenue(events, "2027-01-01", "2027-12-31").amount, D("700"))

    def test_discounted_sales_tax(self):
        line = {"description": "Goods", "quantity": "1", "unit_price": "200", "account_id": "sales",
                "taxable": True}
        totals = itemized_documents.preview({"kind": "AR", "lines": [line], "discount": "20", "tax_rate": "8.25"})
        self.assertEqual((totals["tax"], totals["total"]), ("14.85", "194.85"))

    def test_bank_reconciliation_difference(self):
        deposit, check = reconciliation.Item("d", D("450")), reconciliation.Item("c", D("-170"))
        result = reconciliation.reconcile("1000", "1250", [deposit, check])
        self.assertEqual(result.difference, D("-30"))
        missing = reconciliation.Item("m", D("-30"))
        self.assertEqual(reconciliation.reconcile("1000", "1250", [deposit, check, missing]).difference, 0)

    def test_overpayment_is_held_unapplied(self):
        book = ReceivablesBook()
        book.create("AR", "INV-1", "C1", D("100"), "2026-03-01")
        outcome = book.deposit("C1", D("125"), D("0"), "DEP-1", "2026-03-05")
        self.assertEqual((book.balance("INV-1"), outcome["unapplied"]), (D("0"), D("25")))

    def test_aging_as_of_an_earlier_date_ignores_later_payments(self):
        book = ReceivablesBook()
        book.create("AR", "INV-1", "C1", D("100"), "2026-03-01")
        book.pay("INV-1", "P1", D("100"), on="2026-04-10")
        self.assertEqual(book.summary("AR", "2026-03-31")["C1"]["total"], D("100"))
        self.assertEqual(book.summary("AR", "2026-04-30"), {})


if __name__ == "__main__":
    unittest.main()


class StatementBalances(unittest.TestCase):
    def test_a_misread_amount_stops_the_import(self):
        from aera import bank_file_import
        mapping = {"opening": "1000", "closing": "1225"}
        bank_file_import.check_balances(mapping, ["400", "-175"])
        with self.assertRaisesRegex(bank_file_import.BankFileError, "difference 600.00"):
            bank_file_import.check_balances(mapping, ["-200", "-175"])
