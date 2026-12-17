"""Printed payroll checks with pay stubs, checked against hand-added totals."""
import unittest
from datetime import date

from aera.check_printing import CheckPrintError, export_payroll_check_pdf
from aera.checks import CheckBook
from aera.payroll import (EmployeeBook, PayrollError, PayrollRunBook,
                          issue_payroll_checks, prepare_payroll_check_vouchers)


def books():
    employees = EmployeeBook()
    employees.add("emp-ada", "Ada Example", "hire-ada")
    employees.add("emp-ben", "Ben Example", "hire-ben")
    runs = PayrollRunBook()
    runs.record("run-2025", "emp-ada", "900.00", "800.00", "rules", pay_date=date(2025, 12, 26),
                earnings={"regular": "900.00"}, deductions={"federal": "100.00"})
    runs.record("run-1", "emp-ada", "1000.00", "850.00", "rules", pay_date=date(2026, 1, 9),
                earnings={"regular": "1000.00"},
                deductions={"federal": "100.00", "health": "50.00"})
    runs.record("run-2", "emp-ada", "1200.00", "1020.00", "rules", pay_date=date(2026, 1, 23),
                earnings={"regular": "1000.00", "overtime": "200.00"},
                deductions={"federal": "130.00", "health": "50.00"})
    runs.record("run-ben", "emp-ben", "500.00", "450.00", "rules", pay_date=date(2026, 1, 23),
                earnings={"regular": "500.00"}, deductions={"federal": "50.00"})
    runs.record("run-draft", "emp-ada", "999.00", "999.00", "rules", pay_date=date(2026, 1, 16),
                earnings={"regular": "999.00"})
    for run_id in ("run-2025", "run-1", "run-2", "run-ben"):
        runs.approve(run_id, "approver")
    checks = CheckBook()
    issue_payroll_checks(runs, checks, tuple(
        {"run_id": run_id, "number": number, "source_id": f"check-{number}", "actor_id": "approver"}
        for run_id, number in (("run-2025", "0999"), ("run-1", "1001"), ("run-2", "1002"),
                               ("run-ben", "1003"))))
    return employees, runs, checks


class PayrollCheckVoucherTests(unittest.TestCase):
    def test_stub_current_and_year_to_date_lines(self):
        employees, runs, checks = books()
        first, second = prepare_payroll_check_vouchers(runs, checks, employees, ["1001", "1002"])
        # 2026 runs for Ada up to Jan 23: run-1 and run-2. The 2025 run, Ben's run
        # and the unapproved draft are left out.
        self.assertEqual(second["year_to_date_runs"], ("run-1", "run-2"))
        self.assertEqual(second["payee_name"], "Ada Example")
        self.assertEqual(second["amount"], "1020.00")
        self.assertEqual(second["amount_words"], "one thousand twenty and 00/100 dollars")
        self.assertEqual([dict(item) for item in second["earnings"]], [
            {"label": "overtime", "current": "200.00", "year_to_date": "200.00"},
            {"label": "regular", "current": "1000.00", "year_to_date": "2000.00"}])
        self.assertEqual([dict(item) for item in second["deductions"]], [
            {"label": "federal", "current": "130.00", "year_to_date": "230.00"},
            {"label": "health", "current": "50.00", "year_to_date": "100.00"}])
        # Gross 1,000 + 1,200 = 2,200; net 850 + 1,020 = 1,870.
        self.assertEqual(dict(second["gross"]), {"current": "1200.00", "year_to_date": "2200.00"})
        self.assertEqual(dict(second["net"]), {"current": "1020.00", "year_to_date": "1870.00"})
        # The first check only sees run-1, so it has no overtime line yet.
        self.assertEqual([item["label"] for item in first["earnings"]], ["regular"])
        self.assertEqual(dict(first["net"]), {"current": "850.00", "year_to_date": "850.00"})

        pdf = export_payroll_check_pdf((first, second))
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertEqual(pdf.count(b"/Type /Page "), 2)
        for text in (b"(one thousand twenty and 00/100 dollars) Tj", b"($1,020.00) Tj",
                     b"(Ada Example   Check 1002   Pay date 2026-01-23) Tj", b"(1870.00) Tj",
                     b"(2200.00) Tj", b"(overtime) Tj"):
            self.assertIn(text, pdf)
        # Two stubs per page repeat the net pay line.
        self.assertEqual(pdf.count(b"(Net pay) Tj"), 4)

    def test_checks_that_cannot_be_printed_are_refused(self):
        employees, runs, checks = books()
        checks.mark("1003", "void", "approver", "spoiled stock")
        for numbers, message in ((["1003"], "void"), (["9999"], "not found"),
                                 (["1001", "1001"], "once per batch"), ([], "At least one")):
            with self.subTest(message), self.assertRaisesRegex(PayrollError, message):
                prepare_payroll_check_vouchers(runs, checks, employees, numbers)
        # A check whose run was later corrected is not printed as if still good.
        runs.reverse_payment("run-1", "reverse-1", "reverse-source-1")
        with self.assertRaisesRegex(PayrollError, "corrected or reversed"):
            prepare_payroll_check_vouchers(runs, checks, employees, ["1001"])
        # A plain check with no payroll payment behind it is not a payroll check.
        checks.issue("2001", "emp-ada", "10.00", "vendor-source", "approver")
        with self.assertRaisesRegex(PayrollError, "exactly one payroll payment"):
            prepare_payroll_check_vouchers(runs, checks, employees, ["2001"])

    def test_tampered_voucher_is_refused_by_the_printer(self):
        employees, runs, checks = books()
        voucher = dict(prepare_payroll_check_vouchers(runs, checks, employees, ["1002"])[0])
        with self.assertRaisesRegex(CheckPrintError, "must agree"):
            export_payroll_check_pdf((dict(voucher, amount="1200.00"),))
        with self.assertRaisesRegex(CheckPrintError, "incomplete"):
            export_payroll_check_pdf(({"number": "1"},))
        # Deductions still add up (180.00 this check, 330.00 for the year), but 14 lines
        # do not fit on the stub.
        many = ({"label": "line 0", "current": "180.00", "year_to_date": "330.00"},) + tuple(
            {"label": f"line {index}", "current": "0.00", "year_to_date": "0.00"}
            for index in range(1, 14))
        with self.assertRaisesRegex(CheckPrintError, "Too many"):
            export_payroll_check_pdf((dict(voucher, deductions=many),))


if __name__ == "__main__":
    unittest.main()


class PayrollCheckVoucherAuditTests(unittest.TestCase):
    def test_year_to_date_as_of_each_check(self):
        employees, runs, checks = books()
        # A whole-dollar net with no cents still prints as 1,500.00.
        runs.record("run-3", "emp-ada", "1600", "1500", "rules", pay_date=date(2026, 2, 6),
                    earnings={"regular": "1600"}, deductions={"federal": "100"})
        # A run with no earnings breakdown shows its gross pay as wages.
        runs.record("run-4", "emp-ada", "300.00", "300.00", "rules", pay_date=date(2026, 2, 6))
        for run_id in ("run-3", "run-4"):
            runs.approve(run_id, "approver")
        issue_payroll_checks(runs, checks, (
            {"run_id": "run-3", "number": "1004", "source_id": "check-1004", "actor_id": "approver"},
            {"run_id": "run-4", "number": "1005", "source_id": "check-1005", "actor_id": "approver"}))
        third, fourth = prepare_payroll_check_vouchers(runs, checks, employees, ["1004", "1005"])
        self.assertEqual((third["amount"], third["amount_words"]),
                         ("1500.00", "one thousand five hundred and 00/100 dollars"))
        # Same pay date: run-3 comes before run-4 by run ID, so check 1004 leaves run-4 out.
        self.assertEqual(third["year_to_date_runs"], ("run-1", "run-2", "run-3"))
        # 1,000 + 1,200 + 1,600 = 3,800 gross; 850 + 1,020 + 1,500 = 3,370 net.
        self.assertEqual(dict(third["gross"]), {"current": "1600.00", "year_to_date": "3800.00"})
        self.assertEqual(dict(fourth["net"]), {"current": "300.00", "year_to_date": "3670.00"})
        self.assertEqual([dict(item) for item in fourth["earnings"]][-1],
                         {"label": "wages", "current": "300.00", "year_to_date": "300.00"})
        export_payroll_check_pdf((third, fourth))

        # A reversed payment with no correction leaves that run out of later year-to-date totals.
        runs.reverse_payment("run-1", "reverse-1", "reverse-source-1")
        later = prepare_payroll_check_vouchers(runs, checks, employees, ["1002"])[0]
        self.assertEqual(later["year_to_date_runs"], ("run-2",))
        self.assertEqual(later["gross"]["year_to_date"], "1200.00")
        # A correction paid after check 1002 doesn't change what 1002 showed on its date,
        # but later checks count the correction instead of the original.
        runs.record("run-1c", "emp-ada", "1100.00", "940.00", "rules", corrects_run_id="run-1",
                    pay_date=date(2026, 2, 1), earnings={"regular": "1100.00"},
                    deductions={"federal": "110.00", "health": "50.00"})
        runs.approve("run-1c", "approver")
        later = prepare_payroll_check_vouchers(runs, checks, employees, ["1002", "1004"])
        self.assertEqual(later[0]["year_to_date_runs"], ("run-1", "run-2"))
        self.assertEqual(later[1]["year_to_date_runs"], ("run-1c", "run-2", "run-3"))
        # 1,100 + 1,200 + 1,600 = 3,900.
        self.assertEqual(later[1]["gross"]["year_to_date"], "3900.00")

    def test_runs_whose_lines_do_not_explain_net_pay_are_refused(self):
        employees, runs, checks = books()
        runs.record("run-odd", "emp-ben", "100.00", "80.00", "rules", pay_date=date(2026, 3, 6))
        runs.approve("run-odd", "approver")
        issue_payroll_checks(runs, checks, ({"run_id": "run-odd", "number": "1010",
                                             "source_id": "check-1010", "actor_id": "approver"},))
        with self.assertRaisesRegex(PayrollError, "don't explain"):
            prepare_payroll_check_vouchers(runs, checks, employees, ["1010"])

    def test_printer_checks_the_stub_adds_up(self):
        employees, runs, checks = books()
        voucher = dict(prepare_payroll_check_vouchers(runs, checks, employees, ["1002"])[0])
        made_up = ({"label": "regular", "current": "5000.00", "year_to_date": "9.00"},)
        for change, message in ((dict(earnings=made_up), "add up"),
                                (dict(gross={}), "incomplete"), (dict(net=None), "incomplete"),
                                (dict(deductions=({"label": "x"},)), "incomplete"),
                                (dict(deductions=({"label": "x", "current": "1",
                                                   "year_to_date": 1},)), "exact decimal")):
            with self.subTest(message), self.assertRaisesRegex(CheckPrintError, message):
                export_payroll_check_pdf((dict(voucher, **change),))
