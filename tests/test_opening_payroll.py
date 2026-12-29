import unittest
from datetime import date
from decimal import Decimal as D

from aera import tax_forms
from aera.opening_payroll import opening_runs


def row(day="2026-03-31", wages="30000", ss="1860.00", medicare="435.00", employee="E1"):
    return [day, employee, "Test", "TX", wages, "0", "0", "1000", "3000", "0", ss, medicare, "0"]


class OpeningPayrollTests(unittest.TestCase):
    def test_annual_forms_include_the_opening_totals(self):
        runs = opening_runs([row(), row("2026-06-30")])
        w2 = tax_forms.form_w2(runs, "E1")
        self.assertEqual((w2["1"], w2["2"], w2["3"], w2["12"]["D"]), (D("58000"), D("6000"), D("60000"), D("2000")))
        self.assertEqual(tax_forms.form_940(runs)["7"], D("7000"))

    def test_withholding_that_cannot_match_the_wages_is_refused(self):
        with self.assertRaisesRegex(ValueError, "social security"):
            opening_runs([row(ss="100.00")])

    def test_wage_base_carries_across_rows(self):
        runs = opening_runs([row(wages="150000", ss="9300.00", medicare="2175.00"),
                             row("2026-06-30", wages="50000", ss="2139.00", medicare="725.00")])
        self.assertEqual(runs[1].results[0].prior_ss, D("150000"))
        self.assertEqual(runs[1].pay_date, date(2026, 6, 30))


class SavedScreenTests(unittest.TestCase):
    """Each worksheet screen's record type must be registered, or saving it fails."""

    def test_every_sheet_group_can_be_stored(self):
        from aera import records_store
        from aera.ui import worksheet_logic
        groups = {cls.group for cls in vars(worksheet_logic).values()
                  if isinstance(cls, type) and issubclass(cls, worksheet_logic.Sheet) and getattr(cls, "group", None)}
        self.assertIn("employer_rates", groups)
        self.assertEqual(groups - set(records_store.GROUP_CODECS), set())


class DelawareScheduleTests(unittest.TestCase):
    def test_frequency_and_due_dates(self):
        from types import SimpleNamespace as N
        from aera.payroll_deposits import delaware_frequency, delaware_withholding
        self.assertEqual([delaware_frequency(v) for v in (None, D("6020"), D("33460"), D("33460.01"))],
                         ["monthly", "quarterly", "monthly", "eighth-monthly"])
        runs = [N(status="approved", pay_date=date(2026, 3, 6),
                  results=(N(state="DE", state_income_tax=D("100")),))]
        self.assertEqual(delaware_withholding(runs)[0][2], date(2026, 4, 15))
        self.assertEqual(delaware_withholding(runs, D("100"))[0][2], date(2026, 4, 30))
        end, _amount, due = delaware_withholding(runs, D("50000"))[0]
        self.assertEqual((end, due), (date(2026, 3, 7), date(2026, 3, 11)))


class TexasWageFileTests(unittest.TestCase):
    def test_records_follow_the_txus_layout(self):
        import csv
        from datetime import date
        from aera import txus
        from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, approve_run, run_payroll
        worker = EmployeeInput("E1", "Test Worker", "TX", "single", 26, None, D(0), None, D("2000"), D(80),
                               D("1.5"), W4Inputs(False, D(0), D(0), D(0), D(0)), suta_rate=D("2.7"),
                               period_start="2026-04-01", period_end="2026-04-14")
        run = approve_run(run_payroll("R1", date(2026, 4, 17), [worker], "P", 2026, StateRules()), "A")
        employer = {"name": "Synthetic Co", "ein": "12-3456789", "state_id": "99-999999-9", "contact": "A Person",
                    "email": "a@example.com", "phone": "512-555-0100", "address": "1 Main", "city": "Austin",
                    "zip": "78701"}
        people = {"E1": {"ssn": "000-00-0001", "first": "Test", "last": "Worker"}}
        rows = list(csv.reader(txus.wage_file([run], 2, employer, people).decode().splitlines()))
        self.assertEqual([r[0] for r in rows], ["0", "1", "2", "3"])
        self.assertEqual(rows[1][1:], ["999999999", "062026", "200000", "200000", "0", "1", "0", "0", "1"])
        self.assertEqual((len(rows[2]), rows[2][3], rows[2][7], rows[2][10:14]),
                         (25, "000000001", "200000", ["1", "0", "0", "0"]))
        self.assertEqual(rows[3], ["3", "1", "200000"])
        with self.assertRaisesRegex(txus.TxusError, "Social Security"):
            txus.wage_file([run], 2, employer, {})


class PartialOrderTests(unittest.TestCase):
    def test_part_of_an_order_stays_open(self):
        from aera.ui.worksheet_logic import OrdersSheet
        sheet = OrdersSheet(None)
        row = ["PO-1", "purchase order", "Vendor", "100.00", "", "", "40"]
        self.assertEqual(sheet.next_part(row), (D("40"), D("40"), "part converted"))
        row[4:7] = ["part converted", "40.00", ""]
        self.assertEqual(sheet.next_part(row), (D("60.00"), D("100.00"), "converted"))
        self.assertEqual(sheet.compute({"orders": [row]})[0][2], "60.00")
        row[6] = "70"
        with self.assertRaisesRegex(ValueError, "still open"):
            sheet.next_part(row)


class PayoffTests(unittest.TestCase):
    def test_balance_plus_daily_interest(self):
        from aera import loans
        loan = loans.LoanRecord("L1", "Synthetic", D("1200"), D("0.12"), 12, 12, "2026-02-01", start_date="2026-01-01")
        principal, interest, total, per_diem, since = loans.payoff_quote(loan, 0, "2026-01-31", day_basis=360)
        self.assertEqual((principal, interest, total, per_diem, since),
                         (D("1200.00"), D("12.00"), D("1212.00"), D("0.40"), "2026-01-01"))
        later = loans.payoff_quote(loan, 1, "2026-02-01", day_basis=365)
        self.assertEqual(later[1], D("0.00"))
        self.assertLess(later[0], D("1200"))
        with self.assertRaisesRegex(loans.LoanError, "day basis"):
            loans.payoff_quote(loan, 0, "2026-01-31")


class PayoffScreenTests(unittest.TestCase):
    def test_the_screen_reads_a_saved_loan(self):
        from unittest import mock
        from aera import loans
        from aera.ui.worksheet_logic import PayoffSheet
        loan = loans.LoanRecord("L1", "Synthetic", D("1200"), D("0.12"), 12, 12, "2026-02-01", start_date="2026-01-01")

        class Workspace:
            path = "unused"

        with mock.patch("aera.loans.list_loans", lambda _s: [loan]), \
                mock.patch("aera.ui.worksheet_logic.CompanyStore", lambda p: p):
            rows = PayoffSheet(Workspace()).compute({"quotes": [["L1", "0", "2026-01-31", "360", ""]]})
        self.assertEqual(rows, [("L1", "1200.00", "12.00", "1212.00", "0.40", "2026-01-01")])


class PeriodLockTests(unittest.TestCase):
    def test_preview_then_lock_once(self):
        import tempfile
        from pathlib import Path
        from aera.company import CompanyService
        from aera.storage import CompanyStore
        from aera.ui.demo import DemoEngine
        from aera.ui.worksheet_logic import PeriodLockSheet

        class Workspace:
            demo = True

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        Workspace.path = Path(folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(Workspace.path, name="Synthetic Lock")
        sheet = PeriodLockSheet(Workspace())
        data = {"lock": [["2026-03-31"]]}
        rows = dict(sheet.compute(data))
        self.assertEqual(rows["Locked now through"], "not locked")
        sheet.lock(data)
        self.assertEqual(CompanyStore(Workspace.path).read().closed_through, date(2026, 3, 31))
        with self.assertRaisesRegex(ValueError, "Already locked"):
            sheet.lock(data)
        with self.assertRaisesRegex(ValueError, "why"):
            sheet.reopen({"lock": []}, " ")
        sheet.reopen({"lock": [["2026-01-31"]]}, "correction")
        self.assertEqual(CompanyStore(Workspace.path).read().closed_through, date(2026, 1, 31))
        sheet.reopen({"lock": []}, "correction")
        self.assertIsNone(CompanyStore(Workspace.path).read().closed_through)


class ExchangeSheetTests(unittest.TestCase):
    def test_gain_on_a_receivable_is_a_loss_on_a_payable(self):
        from aera.ui.worksheet_logic import ExchangeSheet
        rows = ExchangeSheet(None).compute({"items": [
            ["I1", "receivable", "EUR", "100", "1.10", "1.15", "bank"],
            ["B1", "payable", "EUR", "100", "1.10", "1.15", "bank"]]})
        self.assertEqual([r[3] for r in rows], ["5.00", "-5.00", "0.00"])


class Form945Tests(unittest.TestCase):
    def test_the_screen_service_builds_it(self):
        from unittest import mock
        from aera.ui import tax_forms_service as svc

        class Workspace:
            path = "unused"

        employer = {"ein": "12-3456789", "name": "Synthetic", "address": "1 Test St", "city": "Austin",
                    "state": "TX", "zip": "78701"}
        with mock.patch.object(svc, "profile", lambda _w: {"employer": employer}), \
                mock.patch("aera.backup_withholding.totals", lambda _s, _y: {"V1": D("24.00")}), \
                mock.patch.object(svc, "CompanyStore", lambda p: p):
            _lines, make = svc.build(Workspace(), "945")
        self.assertTrue(make().startswith(b"%PDF"))

    def test_backup_withholding_fills_the_form(self):
        from aera import tax_forms
        values = tax_forms.form_945({"V1": D("240.00")}, D("100"))
        self.assertEqual((values["3"], values["5"]), (D("240.00"), D("140.00")))
        employer = {"ein": "12-3456789", "name": "Synthetic", "address": "1 Test St", "city": "Austin",
                    "state": "TX", "zip": "78701"}
        self.assertTrue(tax_forms.pdf_945(values, employer).startswith(b"%PDF"))
        with self.assertRaisesRegex(tax_forms.TaxFormError, "No backup withholding"):
            tax_forms.form_945({})


class SecondPersonTests(unittest.TestCase):
    def test_the_recorder_cannot_be_the_only_approver(self):
        from unittest import mock
        from aera.ui import services

        class Workspace:
            path = "unused"

        saved = {"loan_approvals": {"setting": [["yes"]], "approvals": [["L1", "1", "ann"]]}}
        with mock.patch.object(services, "load_state_of", lambda _w: saved):
            with mock.patch("aera.security.permit", lambda _p, _a: "ann"):
                with self.assertRaisesRegex(ValueError, "second person"):
                    services._second_person(Workspace(), "L1", 1)
            with mock.patch("aera.security.permit", lambda _p, _a: "bob"):
                services._second_person(Workspace(), "L1", 1)
                with self.assertRaisesRegex(ValueError, "second person"):
                    services._second_person(Workspace(), "L1", 2)


class OrderLineTests(unittest.TestCase):
    def test_quantities_left_on_an_order(self):
        from aera.ui.worksheet_logic import OrdersSheet
        sheet = OrdersSheet(None)
        data = {"orders": [["PO-1", "purchase order", "Vendor", "100", "", "", ""]],
                "lines": [["PO-1", "W", "Widgets", "Stock", "10", "10", "4", ""]]}
        self.assertEqual(sheet.compute(data)[0][2], "60.00")
        ((row, quantity, price),) = sheet.take_lines(data, "PO-1")
        self.assertEqual((quantity, price), (D("6"), D("10")))
        data["lines"][0][7] = "7"
        with self.assertRaisesRegex(ValueError, "6 left"):
            sheet.take_lines(data, "PO-1")
        self.assertEqual(sheet.take_lines(data, "PO-2"), [])


class DelawareWageFileTests(unittest.TestCase):
    def test_layout_and_missing_details(self):
        from types import SimpleNamespace as N
        from aera import dewages
        result = N(state="DE", employee_id="E1", employee_name="Ann Test", fica_wages=D("1000.00"),
                   programs=(("DE-PL", D("4.00"), D("4.00")),))
        runs = [N(status="approved", pay_date=date(2026, 2, 6), results=[result])]
        employer = {"state_id": "1009876"}
        person = {"ssn": "900-12-3456", "first": "Ann", "last": "Test", "de_hours": "80", "de_weeks": "2"}
        lines = dewages.wage_file(runs, 1, employer, {"E1": person}).decode().splitlines()
        self.assertEqual(lines[0], ",".join(dewages.HEADER))
        self.assertEqual(lines[1], "1,,,1009876,2026,1,900123456,Ann,,Test,50,1000.00,0.00,80,2,")
        with self.assertRaisesRegex(dewages.DeWagesError, "hours worked"):
            dewages.wage_file(runs, 1, employer, {"E1": dict(person, de_hours="")})
