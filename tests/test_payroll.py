import unittest
from datetime import date
import tempfile
import sqlite3
from aera.payroll import (SQLitePayrollRunStore, SQLiteEmployeeStore,
                          SQLitePayrollRuleStore, SQLitePayrollFilingStore,
                          SQLiteDirectDepositStore, Employee)

from aera.payroll import (PayrollCalculator, PayrollError, PayrollFilingBook,
                          PayrollRunBook, EmployeeBook, DirectDepositBook,
                          StatutoryCoverageBook, PayrollTaxRuleBook, OvertimeRuleBook,
                          issue_payroll_checks, prepare_form_941_2026,
                          prepare_form_940_2026, prepare_form_944_2026,
                          prepare_unemployment_period_report,
                          prepare_withholding_period_report)
from aera.checks import CheckBook


class PayrollTests(unittest.TestCase):
    def test_hourly_calculation_applies_effective_compensation_and_overtime_rule(self):
        with tempfile.TemporaryDirectory() as folder:
            employee_book = EmployeeBook.open(
                SQLiteEmployeeStore(folder + "/employees.sqlite"), create=True)
            employee_book.add("employee-1", "Ada Example", "employee-source")
            employee_book.set_compensation("employee-1", "hourly", "20.00",
                                           date(2026, 1, 1), "rate-source")
            employee_book.elect_benefit("employee-1", "health", "60.00", "80.00",
                                        date(2026, 7, 1), "benefit-source")
            rules = OvertimeRuleBook()
            rules.register(jurisdiction="US-Federal", version="2026",
                           period_hours="40", multiplier="1.5",
                           effective_on=date(2026, 1, 1), source_id="overtime-source")
            result = PayrollCalculator().calculate_hourly(
                employee_book=employee_book, employee_id="employee-1",
                pay_date=date(2026, 12, 1), hours_worked="45",
                deductions={"withholding": "100.00"},
                employer_liabilities={}, rule_id="2026-payroll", overtime_rules=rules,
                jurisdiction="US-Federal")
            self.assertEqual(dict(result.earnings),
                             {"regular": "800.00", "overtime": "150.00"})
            self.assertEqual(result.gross, "950.00")
            self.assertEqual(result.net, "790.00")
            self.assertEqual(result.employer_liabilities["health"], "80.00")
            self.assertEqual(dict(result.tax_source_ids),
                             {"compensation": "rate-source", "overtime": "overtime-source",
                              "benefit:health": "benefit-source"})

    def test_hourly_calculation_rejects_unsupported_and_invalid_overtime(self):
        rules = OvertimeRuleBook()
        with self.assertRaises(PayrollError):
            rules.register(jurisdiction="US", version="v1", period_hours="40",
                           multiplier="0.5", effective_on=date(2026, 1, 1), source_id="bad")
        book = EmployeeBook()
        book.add("employee", "Ada", "employee-source")
        book.set_compensation("employee", "hourly", "20.00", date(2026, 1, 1),
                              "rate-source")
        with self.assertRaisesRegex(PayrollError, "No evidenced overtime"):
            PayrollCalculator().calculate_hourly(
                employee_book=book, employee_id="employee", pay_date=date(2026, 1, 1),
                hours_worked="40", deductions={}, employer_liabilities={},
                rule_id="rules", overtime_rules=rules, jurisdiction="US")

    def test_salary_calculation_uses_explicit_frequency_effective_rate_and_benefits(self):
        with tempfile.TemporaryDirectory() as folder:
            book = EmployeeBook.open(SQLiteEmployeeStore(folder + "/employees.sqlite"),
                                     create=True)
            book.add("salary-employee", "Grace Example", "employee-source")
            book.set_compensation("salary-employee", "salary", "120000.00",
                                  date(2026, 1, 1), "annual-salary-2026")
            book.set_compensation("salary-employee", "salary", "130000.00",
                                  date(2026, 7, 1), "annual-salary-midyear")
            book.elect_benefit("salary-employee", "health", "200.00", "150.00",
                               date(2026, 1, 1), "health-election")
            result = PayrollCalculator().calculate_salary(
                employee_book=book, employee_id="salary-employee",
                pay_date=date(2026, 8, 1), periods_per_year=26,
                deductions={"withholding": "100.00"}, employer_liabilities={},
                rule_id="payroll-2026")
            self.assertEqual(result.gross, "5000.00")
            self.assertEqual(dict(result.earnings), {"salary": "5000.00"})
            self.assertEqual(result.net, "4700.00")
            self.assertEqual(result.employer_liabilities["health"], "150.00")
            self.assertEqual(dict(result.tax_source_ids), {
                "compensation": "annual-salary-midyear",
                "benefit:health": "health-election"})
            self.assertIn("salary-periods:26", result.rule_id)

    def test_salary_calculation_requires_salary_type_and_valid_frequency(self):
        book = EmployeeBook()
        book.add("employee", "Grace", "employee-source")
        book.set_compensation("employee", "hourly", "40.00", date(2026, 1, 1),
                              "hourly-source")
        calculator = PayrollCalculator()
        with self.assertRaisesRegex(PayrollError, "salary compensation"):
            calculator.calculate_salary(employee_book=book, employee_id="employee",
                pay_date=date(2026, 1, 2), periods_per_year=26, deductions={},
                employer_liabilities={}, rule_id="payroll")
        book.set_compensation("employee", "salary", "52000.00", date(2026, 2, 1),
                              "salary-source")
        for invalid in (None, 0, -1, 26.0, True, 367):
            with self.subTest(periods_per_year=invalid):
                with self.assertRaisesRegex(PayrollError, "periods-per-year"):
                    calculator.calculate_salary(employee_book=book, employee_id="employee",
                        pay_date=date(2026, 3, 1), periods_per_year=invalid, deductions={},
                        employer_liabilities={}, rule_id="payroll")

    def test_sourced_payroll_rules_persist_and_reject_stale_writers(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePayrollRuleStore(folder + "/rules.sqlite")
            overtime = OvertimeRuleBook(store=store, book_id="overtime", create=True)
            stale_overtime = OvertimeRuleBook(store=store, book_id="overtime")
            overtime.register(jurisdiction="US-CA", version="2026", period_hours="40",
                              multiplier="1.5", effective_on=date(2026, 1, 1),
                              source_id="overtime-source")
            restored_overtime = OvertimeRuleBook(store=store, book_id="overtime")
            self.assertEqual(restored_overtime.resolve(
                jurisdiction="US-CA", on=date(2026, 5, 1)).source_id, "overtime-source")
            with self.assertRaisesRegex(PayrollError, "changed"):
                stale_overtime.register(jurisdiction="US-CA", version="2027",
                    period_hours="40", multiplier="1.5", effective_on=date(2027, 1, 1),
                    source_id="stale-overtime")

            tax = PayrollTaxRuleBook(store=store, book_id="tax", create=True)
            tax.register(kind="withholding", jurisdiction="US-CA", version="2026",
                         rate_percent="5.00", effective_on=date(2026, 1, 1),
                         source_id="withholding-source")
            restored_tax = PayrollTaxRuleBook(store=store, book_id="tax")
            result = restored_tax.calculate(kind="withholding", jurisdiction="US-CA",
                base="1000.00", on=date(2026, 6, 1))
            self.assertEqual((result.amount, result.source_id),
                             ("50.00", "withholding-source"))

    def test_employee_compensation_is_effective_dated_durable_and_source_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteEmployeeStore(folder + "/employee.sqlite")
            book = EmployeeBook.open(store, create=True)
            book.add("employee-1", "Ada Example", "employee-source")
            book.set_compensation("employee-1", "hourly", "25.00",
                                  date(2026, 1, 1), "rate-2026")
            book.set_compensation("employee-1", "hourly", "30.00",
                                  date(2026, 7, 1), "rate-midyear")
            reopened = EmployeeBook.open(store)
            self.assertEqual(reopened.compensation_on("employee-1", date(2026, 3, 1)).amount,
                             "25.00")
            self.assertEqual(reopened.compensation_on("employee-1", date(2026, 8, 1)).amount,
                             "30.00")
            self.assertEqual(len(reopened.history("employee-1")), 1)
            reopened.deactivate("employee-1")
            inactive = EmployeeBook.open(store)
            with self.assertRaisesRegex(PayrollError, "Inactive"):
                inactive.set_compensation("employee-1", "salary", "5000.00",
                                          date(2027, 1, 1), "inactive-rate")
            active = EmployeeBook.open(store, create=False)
            active._employees["employee-1"] = Employee("employee-1", "Ada Example", "active",
                                                       "employee-source")
            with self.assertRaisesRegex(PayrollError, "effective dates"):
                # The inactive check is independent from duplicate date rejection.
                active.set_compensation("employee-1", "hourly", "32.00",
                                        date(2026, 7, 1), "duplicate-date-rate")

    def test_benefit_elections_apply_by_pay_date_and_survive_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteEmployeeStore(folder + "/employee.sqlite")
            book = EmployeeBook.open(store, create=True)
            book.add("employee-1", "Ada Example", "employee-source")
            book.elect_benefit("employee-1", "health", "50.00", "75.00",
                               date(2026, 1, 1), "health-election-1")
            book.elect_benefit("employee-1", "health", "60.00", "80.00",
                               date(2026, 7, 1), "health-election-2")
            reopened = EmployeeBook.open(store)
            early = reopened.benefits_on("employee-1", date(2026, 3, 1))
            late = reopened.benefits_on("employee-1", date(2026, 8, 1))
            self.assertEqual((early[0].deduction, early[0].employer_contribution),
                             ("50.00", "75.00"))
            self.assertEqual((late[0].deduction, late[0].employer_contribution),
                             ("60.00", "80.00"))
            calculator = PayrollCalculator()
            run = calculator.calculate(
                employee_id="employee-1", pay_date=date(2026, 8, 1),
                gross="1000.00", deductions={"health": late[0].deduction},
                employer_liabilities={"health": late[0].employer_contribution},
                rule_id="payroll-rules")
            self.assertEqual(run.net, "940.00")
            self.assertEqual(run.employer_liabilities["health"], "80.00")

    def test_payroll_run_book_persists_approval_payments_liabilities_and_reversals(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePayrollRunStore(folder + "/payroll.sqlite")
            book = PayrollRunBook.open(store, create=True)
            book.record("run-1", "employee-1", "100.00", "70.00", "rule-1",
                        source_id="run-source", pay_date=date(2026, 12, 1),
                        earnings={"regular": "100.00"}, deductions={"withholding": "30.00"},
                        employer_liabilities={"fica": "7.65"},
                        jurisdictional_wages={"US-CA": {"taxable_wages": "80.00",
                                                          "source_ids": ("state-wage-source",)}})
            book.approve("run-1", "controller")
            book.record_payment("run-1", "70.00", "payment-source")
            book.record_liability("run-1", "fica", "7.65", "liability-source")
            book.reverse_payment("run-1", "payment-reversal", "payment-reversal-source")
            book.reverse_liability("run-1", "fica", "liability-reversal",
                                   "liability-reversal-source")
            reopened = PayrollRunBook.open(store)
            self.assertEqual(reopened.runs[0].status, "approved")
            self.assertEqual(reopened.runs[0].jurisdictional_wages["US-CA"], {
                "taxable_wages": "80.00", "source_ids": ("state-wage-source",)})
            self.assertEqual([r.status for r in reopened.history("run-1")], ["draft", "approved"])
            self.assertEqual(reopened.payments[0].amount, "70.00")
            self.assertEqual(reopened.liabilities[0].amount, "7.65")
            self.assertEqual(reopened.payment_reversals[0]["source_id"], "payment-reversal-source")
            self.assertEqual(reopened.liability_reversals[0]["source_id"],
                             "liability-reversal-source")

    def test_payroll_run_store_rejects_stale_writer_and_corrupt_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePayrollRunStore(folder + "/payroll.sqlite")
            first = PayrollRunBook.open(store, create=True)
            stale = PayrollRunBook.open(store)
            first.record("run-1", "employee-1", "100.00", "70.00", "rule-1")
            with self.assertRaisesRegex(PayrollError, "changed"):
                stale.record("run-2", "employee-2", "100.00", "70.00", "rule-1")
            with self.assertRaisesRegex(PayrollError, "not found"):
                PayrollRunBook.open(store, "missing")

    def test_withholding_report_reconciles_jurisdiction_amounts_and_sources(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="withholding", jurisdiction="US-CA", version="2026",
                       rate_percent="0", effective_on=date(2026, 1, 1),
                       source_id="ca-procedure")
        summary = {
            "period_start": "2026-10-01", "period_end": "2026-12-31",
            "source_coverage_complete": True, "breakdown_complete": True,
            "liabilities_reconciled": True, "gross_wages": "12000.00",
            "employee_withholdings": {"state_ca": "510.00"},
            "jurisdictional_wages": {"US-CA": {"taxable_wages": "10000.00",
                                                  "source_ids": ("payroll-run-1", "ca-withholding-ledger")}},
            "source_ids": ("payroll-run-1", "ca-procedure", "ca-withholding-ledger"),
        }
        report = prepare_withholding_period_report(
            summary, rules, jurisdictions=({
                "jurisdiction": "US-CA", "withholding_label": "state_ca",
                "taxable_wages": "10000.00", "withheld_amount": "510.00",
                "source_ids": ("payroll-run-1", "ca-withholding-ledger"),
            },))
        self.assertEqual(report["jurisdictions"][0]["taxable_wages"], "10000.00")
        self.assertEqual(report["jurisdictions"][0]["withheld_amount"], "510.00")
        self.assertEqual(report["total_withheld"], "510.00")
        self.assertEqual(report["status"], "reconciled_draft")
        self.assertEqual(report["source_ids"], (
            "ca-procedure", "ca-withholding-ledger", "payroll-run-1"))
        self.assertEqual(len(report["sha256"]), 64)

    def test_withholding_report_rejects_missing_rules_unreconciled_inputs_and_unlinked_sources(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="withholding", jurisdiction="US-CA", version="2026",
                       rate_percent="0", effective_on=date(2026, 1, 1),
                       source_id="ca-procedure")
        summary = {
            "period_start": "2026-10-01", "period_end": "2026-12-31",
            "source_coverage_complete": True, "breakdown_complete": True,
            "liabilities_reconciled": True, "gross_wages": "12000.00",
            "employee_withholdings": {"state_ca": "510.00"},
            "jurisdictional_wages": {"US-CA": {"taxable_wages": "10000.00",
                                                  "source_ids": ("payroll-run-1", "ca-withholding-ledger")}},
            "source_ids": ("payroll-run-1", "ca-procedure", "ca-withholding-ledger"),
        }
        ca = {"jurisdiction": "US-CA", "withholding_label": "state_ca",
              "taxable_wages": "10000.00", "withheld_amount": "510.00",
              "source_ids": ("payroll-run-1", "ca-withholding-ledger")}
        with self.assertRaises(PayrollError):
            prepare_withholding_period_report(summary, PayrollTaxRuleBook(), jurisdictions=(ca,))
        with self.assertRaises(PayrollError):
            prepare_withholding_period_report(
                {**summary, "employee_withholdings": {"state_ca": "500.00"}},
                rules, jurisdictions=(ca,))
        with self.assertRaises(PayrollError):
            prepare_withholding_period_report(
                {**summary, "source_coverage_complete": False}, rules, jurisdictions=(ca,))
        with self.assertRaises(PayrollError):
            prepare_withholding_period_report(
                summary, rules, jurisdictions=({**ca, "source_ids": ("unrelated",)},))

    def test_withholding_report_rejects_rule_revision_inside_period(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="withholding", jurisdiction="US-CA", version="2026-v1",
                       rate_percent="0", effective_on=date(2026, 1, 1), source_id="ca-v1")
        rules.register(kind="withholding", jurisdiction="US-CA", version="2026-v2",
                       rate_percent="0", effective_on=date(2026, 12, 1), source_id="ca-v2")
        summary = {
            "period_start": "2026-10-01", "period_end": "2026-12-31",
            "source_coverage_complete": True, "breakdown_complete": True,
            "liabilities_reconciled": True, "gross_wages": "1000.00",
            "employee_withholdings": {"state_ca": "10.00"},
            "jurisdictional_wages": {"US-CA": {"taxable_wages": "1000.00",
                                                  "source_ids": ("payroll-run",)}},
            "source_ids": ("payroll-run", "ca-v1", "ca-v2"),
        }
        row = {"jurisdiction": "US-CA", "withholding_label": "state_ca",
               "taxable_wages": "1000.00", "withheld_amount": "10.00",
               "source_ids": ("payroll-run",)}
        with self.assertRaises(PayrollError):
            prepare_withholding_period_report(summary, rules, jurisdictions=(row,))

    def test_unemployment_report_reconciles_sourced_jurisdiction_rates_to_payroll_liabilities(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="unemployment", jurisdiction="US-CA", version="2026",
                       rate_percent="3.4", effective_on=date(2026, 1, 1),
                       source_id="CA-rate-source")
        summary = {
            "period_start": "2026-10-01", "period_end": "2026-12-31",
            "source_coverage_complete": True, "breakdown_complete": True,
            "liabilities_reconciled": True,
            "calculated_employer_liabilities": {"ca_sui": "340.00"},
            "recorded_liabilities": {"ca_sui": "340.00"},
            "jurisdictional_wages": {"US-CA": {"taxable_wages": "10000.00",
                                                  "source_ids": ("state-wage-export",)}},
            "source_ids": ("payroll-run", "ca-sui-payment"),
        }
        report = prepare_unemployment_period_report(
            summary, rules, jurisdictions=({"jurisdiction": "US-CA", "liability_label": "ca_sui",
                                             "taxable_wages": "10000.00",
                                             "source_ids": ("state-wage-export",)},))
        self.assertEqual(report["jurisdictions"][0]["rate_percent"], "3.4")
        self.assertEqual(report["jurisdictions"][0]["contribution"], "340.00")
        self.assertEqual(report["total_contribution"], "340.00")
        self.assertEqual(report["status"], "reconciled_draft")
        self.assertEqual(len(report["sha256"]), 64)

    def test_unemployment_report_rejects_missing_rules_mismatches_and_incomplete_payroll(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="unemployment", jurisdiction="US-CA", version="2026",
                       rate_percent="3.4", effective_on=date(2026, 1, 1),
                       source_id="CA-rate-source")
        summary = {"period_start": "2026-10-01", "period_end": "2026-12-31",
                   "source_coverage_complete": True, "breakdown_complete": True,
                   "liabilities_reconciled": True,
                   "calculated_employer_liabilities": {"ca_sui": "340.00"},
                   "recorded_liabilities": {"ca_sui": "340.00"},
                   "jurisdictional_wages": {"US-CA": {"taxable_wages": "10000.00",
                                                         "source_ids": ("wage-source",)}},
                   "source_ids": ("payroll-run",)}
        jurisdiction = {"jurisdiction": "US-CA", "liability_label": "ca_sui",
                        "taxable_wages": "10000.00", "source_ids": ("wage-source",)}
        with self.assertRaises(PayrollError):
            prepare_unemployment_period_report(summary, rules, jurisdictions=(
                {**jurisdiction, "jurisdiction": "US-NY"},))
        with self.assertRaises(PayrollError):
            prepare_unemployment_period_report({**summary, "recorded_liabilities": {"ca_sui": "300.00"}},
                                               rules, jurisdictions=(jurisdiction,))
        with self.assertRaises(PayrollError):
            prepare_unemployment_period_report({**summary, "liabilities_reconciled": False},
                                               rules, jurisdictions=(jurisdiction,))

    def test_unemployment_report_rejects_a_rate_change_inside_the_period(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="unemployment", jurisdiction="US-CA", version="2026-v1",
                       rate_percent="3.4", effective_on=date(2026, 1, 1),
                       source_id="ca-rate-v1")
        rules.register(kind="unemployment", jurisdiction="US-CA", version="2026-v2",
                       rate_percent="3.6", effective_on=date(2026, 11, 1),
                       source_id="ca-rate-v2")
        summary = {"period_start": "2026-10-01", "period_end": "2026-12-31",
                   "source_coverage_complete": True, "breakdown_complete": True,
                   "liabilities_reconciled": True,
                   "calculated_employer_liabilities": {"ca_sui": "360.00"},
                   "recorded_liabilities": {"ca_sui": "360.00"},
                   "jurisdictional_wages": {"US-CA": {"taxable_wages": "10000.00",
                                                         "source_ids": ("state-wage-source",)}},
                   "source_ids": ("payroll-run", "ca-rate-v1", "ca-rate-v2")}
        with self.assertRaisesRegex(PayrollError, "changed during"):
            prepare_unemployment_period_report(summary, rules, jurisdictions=({
                "jurisdiction": "US-CA", "liability_label": "ca_sui",
                "taxable_wages": "10000.00", "source_ids": ("state-wage-source",)},))

    def test_2026_form_940_draft_applies_employee_wage_bases_and_reconciles_quarter_liability(self):
        summary = {"period_start": "2026-01-01", "period_end": "2026-12-31",
                   "source_coverage_complete": True, "breakdown_complete": True,
                   "liabilities_reconciled": True, "gross_wages": "100000.00",
                   "source_ids": ("annual-payroll",)}
        draft = prepare_form_940_2026(
            summary, employee_wages={
                "employee-1": {"payments": "80000.00", "exempt_payments": "0.00",
                               "source_ids": ("wages-1",)},
                "employee-2": {"payments": "20000.00", "exempt_payments": "0.00",
                               "source_ids": ("wages-2",)},
            }, line9_adjustment="0.00", line10_adjustment="700.00",
            line11_credit_reduction="10.00", deposits="300.00",
            adjustment_source_ids={"line9": ("suta-state-tax-source",),
                                   "line10": ("suta-worksheet-source",),
                                   "line11": ("schedule-a-source",)},
            quarterly_liabilities=("200.00", "250.00", "250.00", "94.00"))
        self.assertEqual(draft["lines"]["3"], "100000.00")
        self.assertEqual(draft["lines"]["5"], "86000.00")
        self.assertEqual(draft["lines"]["7"], "14000.00")
        self.assertEqual(draft["lines"]["8"], "84.00")
        self.assertEqual(draft["lines"]["12"], "794.00")
        self.assertEqual(draft["lines"]["14"], "494.00")
        self.assertTrue(draft["quarterly_liability_reconciled"])
        self.assertFalse(draft["complete_form"])
        self.assertEqual(len(draft["sha256"]), 64)

    def test_form_940_rejects_mismatched_annual_payroll_and_unreconciled_schedule(self):
        summary = {"period_start": "2026-01-01", "period_end": "2026-12-31",
                   "source_coverage_complete": True, "breakdown_complete": True,
                   "liabilities_reconciled": True, "gross_wages": "100000.00",
                   "source_ids": ("annual-payroll",)}
        wage_records = {"employee-1": {"payments": "100000.00", "exempt_payments": "0.00",
                                       "source_ids": ("wage-source",)}}
        args = dict(employee_wages=wage_records, line9_adjustment="0.00",
                    line10_adjustment="600.00", line11_credit_reduction="0.00",
                    deposits="0.00", adjustment_source_ids={
                        key: (key + "-source",) for key in ("line9", "line10", "line11")})
        with self.assertRaises(PayrollError):
            prepare_form_940_2026({**summary, "gross_wages": "101.00"}, **args)
        with self.assertRaises(PayrollError):
            prepare_form_940_2026(summary, **{**args, "quarterly_liabilities": (
                "1.00", "1.00", "1.00", "1.00")})

    def test_2026_form_941_draft_calculates_supported_tax_lines_and_marks_missing_parts(self):
        summary = {
            "period_start": "2026-10-01", "period_end": "2026-12-31",
            "run_count": 3, "employee_count": 2,
            "source_coverage_complete": True, "breakdown_complete": True,
            "gross_wages": "20000.00", "employee_withholdings": {"federal_income_tax": "2500.00"},
            "liabilities_reconciled": True, "source_ids": ("payroll-source", "liability-source"),
        }
        draft = prepare_form_941_2026(
            summary, employee_count=2, social_security_wages="10000.00",
            social_security_tips="1000.00", medicare_wages="12000.00",
            additional_medicare_wages="500.00", section_3121q_tax="0.00",
            cents_adjustment="0.01", sick_pay_adjustment="0.00",
            tips_life_adjustment="0.00", research_credit="100.00",
            deposits="3000.00", taxable_wage_source_ids={
                "social_security_wages": ("ss-wages-source",),
                "social_security_tips": ("ss-tips-source",),
                "medicare_wages": ("medicare-source",),
                "additional_medicare_wages": ("additional-medicare-source",),
            })
        self.assertEqual(draft["lines"]["5a_tax"], "1240.00")
        self.assertEqual(draft["lines"]["5b_tax"], "124.00")
        self.assertEqual(draft["lines"]["5c_tax"], "348.00")
        self.assertEqual(draft["lines"]["5d_tax"], "4.50")
        self.assertEqual(draft["lines"]["6"], "4216.50")
        self.assertEqual(draft["lines"]["10"], "4216.51")
        self.assertEqual(draft["lines"]["12"], "4116.51")
        self.assertEqual(draft["lines"]["14"], "1116.51")
        self.assertFalse(draft["complete_form"])
        self.assertIn("Part 2 deposit schedule", draft["remaining_required_review"])
        self.assertEqual(len(draft["sha256"]), 64)

    def test_form_941_builder_rejects_wrong_quarter_missing_sources_and_bad_reconciliation(self):
        summary = {
            "period_start": "2026-07-02", "period_end": "2026-09-30",
            "source_coverage_complete": True, "breakdown_complete": True,
            "gross_wages": "100.00", "employee_withholdings": {"federal_income_tax": "0.00"},
            "liabilities_reconciled": True, "source_ids": ("payroll-source",),
        }
        args = dict(employee_count=1, social_security_wages="100.00",
                    social_security_tips="0.00", medicare_wages="100.00",
                    additional_medicare_wages="0.00", deposits="20.00",
                    taxable_wage_source_ids={key: (key + "-src",) for key in (
                        "social_security_wages", "social_security_tips", "medicare_wages",
                        "additional_medicare_wages")})
        with self.assertRaises(PayrollError):
            prepare_form_941_2026(summary, **args)
        with self.assertRaises(PayrollError):
            prepare_form_941_2026({**summary, "period_start": "2026-10-01", "period_end": "2026-12-31",
                                   "liabilities_reconciled": False}, **args)
        with self.assertRaises(PayrollError):
            prepare_form_941_2026(summary, **{**args, "taxable_wage_source_ids": {}})

    def test_2026_form_944_draft_calculates_annual_tax_and_monthly_liability(self):
        summary = {
            "period_start": "2026-01-01", "period_end": "2026-12-31",
            "source_coverage_complete": True, "breakdown_complete": True,
            "liabilities_reconciled": True, "gross_wages": "50000.00",
            "employee_withholdings": {"federal_income_tax": "1000.00"},
            "source_ids": ("annual-payroll", "liability-ledger"),
        }
        monthly = ("600.00",) * 11 + ("611.01",)
        draft = prepare_form_944_2026(
            summary, filing_requirement_confirmed=True,
            social_security_wages="40000.00", social_security_tips="1000.00",
            medicare_wages="42000.00", additional_medicare_wages="1000.00",
            taxable_wage_source_ids={key: (key + "-source",) for key in (
                "social_security_wages", "social_security_tips", "medicare_wages",
                "additional_medicare_wages")},
            adjustments="0.01", adjustment_source_ids=("adjustment-source",),
            research_credit="100.00", research_credit_source_ids=("credit-source",),
            deposits="7000.00", deposit_source_ids=("deposit-source",),
            monthly_liabilities=monthly)
        self.assertEqual(draft["lines"]["4a_tax"], "4960.00")
        self.assertEqual(draft["lines"]["4b_tax"], "124.00")
        self.assertEqual(draft["lines"]["4c_tax"], "1218.00")
        self.assertEqual(draft["lines"]["4d_tax"], "9.00")
        self.assertEqual(draft["lines"]["4e"], "6311.00")
        self.assertEqual(draft["lines"]["7"], "7311.01")
        self.assertEqual(draft["lines"]["9"], "7211.01")
        self.assertEqual(draft["lines"]["11"], "211.01")
        self.assertEqual(draft["lines"]["13m"], "7211.01")
        self.assertFalse(draft["complete_form"])
        self.assertEqual(len(draft["sha256"]), 64)

    def test_form_944_rejects_unconfirmed_filing_and_bad_monthly_liabilities(self):
        summary = {
            "period_start": "2026-01-01", "period_end": "2026-12-31",
            "source_coverage_complete": True, "breakdown_complete": True,
            "liabilities_reconciled": True, "gross_wages": "100.00",
            "employee_withholdings": {"federal_income_tax": "0.00"},
            "source_ids": ("annual-payroll",),
        }
        args = dict(
            social_security_wages="100.00", social_security_tips="0.00",
            medicare_wages="100.00", additional_medicare_wages="0.00",
            taxable_wage_source_ids={key: (key + "-source",) for key in (
                "social_security_wages", "social_security_tips", "medicare_wages",
                "additional_medicare_wages")},
            adjustments="0.00", adjustment_source_ids=("adjustment-source",),
            research_credit="0.00", research_credit_source_ids=("credit-source",),
            deposits="0.00", deposit_source_ids=("deposit-source",),
        )
        with self.assertRaises(PayrollError):
            prepare_form_944_2026(summary, filing_requirement_confirmed=False, **args)
        with self.assertRaises(PayrollError):
            prepare_form_944_2026(
                summary, filing_requirement_confirmed=True,
                monthly_liabilities=("1.00",) * 12, **args)

    def test_payroll_period_summary_retains_period_wages_withholding_and_liability_sources(self):
        calculator = PayrollCalculator()
        run_book = calculator.runs()
        result = calculator.calculate(
            employee_id="employee-1", pay_date=date(2026, 12, 15), gross="1000.00",
            earnings={"regular": "900.00", "overtime": "100.00"},
            deductions={"federal": "75.00"},
            employer_liabilities={"futa": "6.00"}, rule_id="rules-2026")
        run = calculator.record_calculation(run_book, "run-1", result, source_id="payroll-source")
        run_book.approve(run.run_id, "approver")
        run_book.record_payment("run-1", "925.00", "payment-source")
        run_book.record_liability("run-1", "futa", "6", "futa-liability-source")
        summary = run_book.statutory_summary(date(2026, 10, 1), date(2026, 12, 31))
        self.assertEqual(summary["gross_wages"], "1000.00")
        self.assertEqual(summary["net_pay"], "925.00")
        self.assertEqual(summary["earnings"], {"regular": "900.00", "overtime": "100.00"})
        self.assertEqual(summary["employee_withholdings"], {"federal": "75.00"})
        self.assertEqual(summary["calculated_employer_liabilities"], {"futa": "6.00"})
        self.assertEqual(summary["recorded_liabilities"], {"futa": "6.00"})
        self.assertTrue(summary["liabilities_reconciled"])
        self.assertTrue(summary["breakdown_complete"])
        self.assertTrue(summary["source_coverage_complete"])
        self.assertEqual(summary["source_ids"], ("futa-liability-source", "payment-source",
                                                   "payroll-source"))
        self.assertEqual(run.pay_date, date(2026, 12, 15))

    def test_period_summary_aggregates_source_backed_jurisdiction_wages_from_run_records(self):
        book = PayrollCalculator().runs()
        first = book.record(
            "run-ca-1", "employee-1", "1000.00", "900.00", "rules-2026",
            source_id="payroll-1", pay_date=date(2026, 10, 15),
            earnings={"regular": "1000.00"}, deductions={"state_ca": "100.00"},
            employer_liabilities={}, jurisdictional_wages={"US-CA": {
                "taxable_wages": "800.00", "source_ids": ("wage-ca-1",)}})
        book.approve(first.run_id, "approver")
        second = book.record(
            "run-ca-2", "employee-2", "500.00", "450.00", "rules-2026",
            source_id="payroll-2", pay_date=date(2026, 11, 15),
            earnings={"regular": "500.00"}, deductions={"state_ca": "50.00"},
            employer_liabilities={}, jurisdictional_wages={"US-CA": {
                "taxable_wages": "400.00", "source_ids": ("wage-ca-2",)}})
        book.approve(second.run_id, "approver")
        report = book.statutory_summary(date(2026, 10, 1), date(2026, 12, 31))
        self.assertEqual(report["jurisdictional_wages"]["US-CA"], {
            "taxable_wages": "1200.00", "source_ids": ("wage-ca-1", "wage-ca-2")})
        with self.assertRaisesRegex(PayrollError, "already recorded"):
            book.record("run-ca-3", "employee-3", "100.00", "90.00", "rules-2026",
                        source_id="payroll-3", pay_date=date(2026, 11, 20),
                        earnings={"regular": "100.00"}, deductions={"state_ca": "10.00"},
                        employer_liabilities={}, jurisdictional_wages={"US-CA": {
                            "taxable_wages": "80.00", "source_ids": ("wage-ca-1",)}})

    def test_withholding_report_rejects_taxable_wage_amount_not_matching_run_bases(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="withholding", jurisdiction="US-CA", version="2026",
                       rate_percent="0", effective_on=date(2026, 1, 1),
                       source_id="ca-procedure")
        summary = {
            "period_start": "2026-10-01", "period_end": "2026-12-31",
            "source_coverage_complete": True, "breakdown_complete": True,
            "liabilities_reconciled": True, "gross_wages": "1000.00",
            "employee_withholdings": {"state_ca": "10.00"},
            "jurisdictional_wages": {"US-CA": {"taxable_wages": "800.00",
                                                  "source_ids": ("run-1", "wage-register")}},
            "source_ids": ("run-1", "wage-register", "ca-procedure"),
        }
        with self.assertRaisesRegex(PayrollError, "do not match payroll run records"):
            prepare_withholding_period_report(summary, rules, jurisdictions=({
                "jurisdiction": "US-CA", "withholding_label": "state_ca",
                "taxable_wages": "900.00", "withheld_amount": "10.00",
                "source_ids": ("run-1", "wage-register")},))

    def test_payroll_correction_summary_uses_corrected_wage_basis(self):
        book = PayrollRunBook()
        original = book.record(
            "run-old", "employee-1", "100.00", "80.00", "rule-1",
            source_id="payroll-old", pay_date=date(2026, 4, 15),
            earnings={"regular": "100.00"}, deductions={"federal": "20.00"},
            employer_liabilities={}, jurisdictional_wages={"US-CA": {
                "taxable_wages": "100.00", "source_ids": ("wage-old",)}})
        book.approve(original.run_id, "approver")
        book.record_payment(original.run_id, "80.00", "payment-old")
        book.reverse_payment(original.run_id, "payment-old-reversal", "reversal-source")
        corrected = book.correct(
            original.run_id, "run-new", "110.00", "90.00", "rule-1",
            earnings={"regular": "110.00"}, deductions={"federal": "20.00"},
            employer_liabilities={}, jurisdictional_wages={"US-CA": {
                "taxable_wages": "90.00", "source_ids": ("wage-new",)}})
        book.approve(corrected.run_id, "approver")
        report = book.statutory_summary(date(2026, 4, 1), date(2026, 4, 30))
        self.assertEqual(report["jurisdictional_wages"]["US-CA"], {
            "taxable_wages": "90.00", "source_ids": ("wage-new",)})

    def test_payroll_period_summary_flags_undated_and_unrecorded_liabilities(self):
        book = PayrollRunBook()
        book.record("undated", "employee-1", "100.00", "80.00", "legacy-rule")
        summary = book.statutory_summary(date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(summary["undated_run_ids"], ("undated",))
        self.assertFalse(summary["source_coverage_complete"])
        self.assertFalse(summary["breakdown_complete"])

    def test_payroll_correction_preserves_date_and_breakdowns_when_unchanged(self):
        calculator = PayrollCalculator()
        book = calculator.runs()
        result = calculator.calculate(employee_id="employee-1", pay_date=date(2026, 2, 15),
                                      gross="100.00", earnings={"regular": "100.00"},
                                      deductions={"federal": "20.00"},
                                      employer_liabilities={}, rule_id="rule-1")
        original = calculator.record_calculation(book, "run-1", result, source_id="payroll-source")
        correction = book.correct(original.run_id, "run-2", original.gross, original.net, original.rule_id)
        self.assertEqual(correction.pay_date, date(2026, 2, 15))
        self.assertEqual(correction.earnings, original.earnings)
        with self.assertRaises(PayrollError):
            book.correct(original.run_id, "run-3", "110.00", "90.00", "rule-1")

    def test_statutory_summary_uses_approved_correction_without_double_counting_original(self):
        calculator = PayrollCalculator()
        book = calculator.runs()
        original_result = calculator.calculate(
            employee_id="employee-1", pay_date=date(2026, 5, 15), gross="100.00",
            earnings={"regular": "100.00"}, deductions={"federal": "20.00"},
            employer_liabilities={"futa": "6.00"}, rule_id="rule-1")
        original = calculator.record_calculation(book, "run-1", original_result,
                                                  source_id="payroll-source-1")
        book.approve(original.run_id, "approver")
        book.record_payment("run-1", "80.00", "payment-1")
        book.record_liability("run-1", "futa", "6.00", "liability-1")
        book.reverse_payment("run-1", "payment-reversal", "payment-reversal-source")
        book.reverse_liability("run-1", "futa", "liability-reversal", "liability-reversal-source")
        with self.assertRaises(PayrollError):
            book.correct("run-1", "run-2", "110.00", "90.00", "rule-1")
        corrected = book.correct(
            "run-1", "run-2", "110.00", "90.00", "rule-1",
            earnings={"regular": "110.00"}, deductions={"federal": "20.00"},
            employer_liabilities={"futa": "7.00"})
        pending = book.statutory_summary(date(2026, 4, 1), date(2026, 6, 30))
        self.assertFalse(pending["source_coverage_complete"])
        self.assertEqual(pending["pending_correction_ids"], ("run-2",))
        book.approve(corrected.run_id, "approver")
        book.record_payment("run-2", "90.00", "payment-2")
        book.record_liability("run-2", "futa", "7.00", "liability-2")
        report = book.statutory_summary(date(2026, 4, 1), date(2026, 6, 30))
        self.assertEqual(report["gross_wages"], "110.00")
        self.assertEqual(report["net_pay"], "90.00")
        self.assertEqual(report["run_count"], 1)
        self.assertTrue(report["liabilities_reconciled"])
        self.assertTrue(report["source_coverage_complete"])
        self.assertIn("payment-reversal-source", report["source_ids"])
        self.assertIn("liability-reversal-source", report["source_ids"])

    def test_changed_correction_requires_fresh_jurisdictional_wage_evidence(self):
        book = PayrollRunBook()
        original = book.record(
            "run-1", "employee-1", "100.00", "80.00", "rule-1",
            source_id="payroll-1", pay_date=date(2026, 1, 15),
            earnings={"regular": "100.00"}, deductions={"federal": "20.00"},
            employer_liabilities={}, jurisdictional_wages={"US-CA": {
                "taxable_wages": "80.00", "source_ids": ("wage-source-1",)}})
        book.approve(original.run_id, "approver")
        book.record_payment("run-1", "80.00", "payment-1")
        book.reverse_payment("run-1", "payment-reversal", "payment-reversal-source")
        with self.assertRaisesRegex(PayrollError, "fresh jurisdictional wage bases"):
            book.correct("run-1", "run-2", "110.00", "90.00", "rule-1",
                         earnings={"regular": "110.00"}, deductions={"federal": "20.00"},
                         employer_liabilities={})
        corrected = book.correct(
            "run-1", "run-2", "110.00", "90.00", "rule-1",
            earnings={"regular": "110.00"}, deductions={"federal": "20.00"},
            employer_liabilities={}, jurisdictional_wages={"US-CA": {
                "taxable_wages": "90.00", "source_ids": ("wage-source-2",)}})
        self.assertEqual(corrected.jurisdictional_wages["US-CA"], {
            "taxable_wages": "90.00", "source_ids": ("wage-source-2",)})

    def test_payroll_check_issue_and_payment_are_one_reviewed_operation(self):
        runs, checks = PayrollRunBook(), CheckBook()
        runs.record("run-1", "employee-1", "100.00", "80.00", "rule-1")
        runs.approve("run-1", "payroll-approver")
        issued, payments = issue_payroll_checks(runs, checks, ({
            "run_id": "run-1", "number": "1001", "source_id": "check-source-1",
            "actor_id": "payroll-approver"},))
        self.assertEqual(issued[0]["payee_id"], "employee-1")
        self.assertEqual(issued[0]["amount"], "80.00")
        self.assertEqual(payments[0].amount, "80.00")
        self.assertEqual(runs.payments, payments)
        self.assertEqual(checks.checks()[0]["number"], "1001")
        with self.assertRaises(PayrollError):
            issue_payroll_checks(runs, checks, ({
                "run_id": "run-1", "number": "1002", "source_id": "check-source-2",
                "actor_id": "payroll-approver"},))

    def test_payroll_check_batch_failure_leaves_checks_and_payments_unchanged(self):
        runs, checks = PayrollRunBook(), CheckBook()
        runs.record("run-1", "employee-1", "100.00", "80.00", "rule-1")
        runs.approve("run-1", "approver")
        runs.record("run-2", "employee-2", "90.00", "70.00", "rule-1",
                    source_id="check-source-2")
        runs.approve("run-2", "approver")
        with self.assertRaises(PayrollError):
            issue_payroll_checks(runs, checks, (
                {"run_id": "run-1", "number": "1001", "source_id": "check-source-1",
                 "actor_id": "approver"},
                {"run_id": "run-2", "number": "1002", "source_id": "check-source-2",
                 "actor_id": "approver"},))
        self.assertEqual(checks.checks(), ())
        self.assertEqual(runs.payments, ())

    def test_correction_requires_reversing_original_payments_and_liabilities(self):
        book = PayrollRunBook()
        book.record("run-old", "employee-1", "100.00", "80.00", "rule-old")
        book.approve("run-old", "approver")
        book.record_payment("run-old", "80.00", "payment-source")
        book.record_liability("run-old", "federal", "20.00", "liability-source")
        with self.assertRaises(PayrollError):
            book.correct("run-old", "run-new", "110.00", "85.00", "rule-old")
        book.reverse_payment("run-old", "payment-reversal", "payment-reversal-source")
        with self.assertRaises(PayrollError):
            book.correct("run-old", "run-new", "110.00", "85.00", "rule-old")
        book.reverse_liability("run-old", "federal", "liability-reversal",
                               "liability-reversal-source")
        corrected = book.correct("run-old", "run-new", "110.00", "85.00", "rule-old")
        self.assertEqual(corrected.corrects_run_id, "run-old")

    def test_correction_requires_fresh_tax_sources_when_rule_changes(self):
        book = PayrollRunBook()
        book.record("run-old", "employee-1", "100.00", "80.00", "rule-old",
                    tax_source_ids=("source-old",))
        with self.assertRaises(PayrollError):
            book.correct("run-old", "run-new", "110.00", "85.00", "rule-new")
        corrected = book.correct("run-old", "run-new", "110.00", "85.00", "rule-new",
                                 tax_source_ids=("source-new",))
        self.assertEqual(corrected.tax_source_ids, ("source-new",))

    def test_payroll_tax_calculation_requires_sourced_effective_rule(self):
        book = PayrollTaxRuleBook()
        book.register(kind="federal-withholding", jurisdiction="US-Federal",
                      version="synthetic-2026", rate_percent="7.50",
                      effective_on=date(2026, 1, 1), source_id="tax-source-1")
        result = book.calculate(kind="federal-withholding", jurisdiction="US-Federal",
                                base="1000.00", on=date(2026, 12, 1))
        self.assertEqual(result.amount, "75.00")
        self.assertEqual(result.source_id, "tax-source-1")
        with self.assertRaises(PayrollError):
            PayrollTaxRuleBook().calculate(kind="federal-withholding", jurisdiction="US-Federal",
                                           base="1000.00", on=date(2026, 12, 1))

    def test_calculation_retains_earnings_breakdown_that_ties_to_gross(self):
        result = PayrollCalculator().calculate(
            employee_id="employee-1", pay_date=date(2026, 12, 1),
            gross="1250.00",
            earnings={"regular": "1000.00", "overtime": "250.00"},
            deductions={"federal": "100.00"},
            employer_liabilities={}, rule_id="synthetic-2026-v1")
        self.assertEqual(dict(result.earnings), {"regular": "1000.00", "overtime": "250.00"})
        self.assertEqual(result.gross, "1250.00")

    def test_calculation_rejects_earnings_breakdown_that_does_not_tie_to_gross(self):
        with self.assertRaises(PayrollError):
            PayrollCalculator().calculate(
                employee_id="employee-1", pay_date=date(2026, 12, 1),
                gross="1250.00", earnings={"regular": "1000.00"},
                deductions={}, employer_liabilities={}, rule_id="rule")

    def test_calculates_exact_net_and_retains_effective_rule(self):
        result = PayrollCalculator().calculate(
            employee_id="employee-1", pay_date=date(2026, 12, 1),
            gross="1000.00", deductions={"federal": "100.00", "benefits": "25.50"},
            employer_liabilities={"employer_tax": "76.00"}, rule_id="synthetic-2026-v1",
        )
        self.assertEqual(result.net, "874.50")
        self.assertEqual(result.rule_id, "synthetic-2026-v1")
        self.assertEqual(result.employer_liabilities["employer_tax"], "76.00")

    def test_payroll_calculator_can_apply_sourced_tax_rules(self):
        rules = PayrollTaxRuleBook()
        rules.register(kind="withholding", jurisdiction="US-Federal", version="v1",
                       rate_percent="7.50", effective_on=date(2026, 1, 1), source_id="fed-1")
        rules.register(kind="unemployment", jurisdiction="US-State", version="v1",
                       rate_percent="2.00", effective_on=date(2026, 1, 1), source_id="state-1")
        result = PayrollCalculator().calculate_with_tax_rules(
            employee_id="employee-1", pay_date=date(2026, 12, 1), gross="1000.00",
            rule_id="payroll-v1", tax_rules=rules,
            withholding=(("federal", "withholding", "US-Federal"),),
            employer=(("state_unemployment", "unemployment", "US-State"),))
        self.assertEqual(result.deductions["federal"], "75.00")
        self.assertEqual(result.employer_liabilities["state_unemployment"], "20.00")
        self.assertEqual(result.net, "925.00")
        self.assertEqual(dict(result.tax_source_ids), {
            "federal": "fed-1", "state_unemployment": "state-1"})
        run = PayrollCalculator().record_calculation(
            PayrollCalculator().runs(), "run-tax", result, source_id="payroll-source")
        self.assertEqual(run.tax_source_ids, ("fed-1", "state-1"))

    def test_rejects_deductions_above_gross(self):
        with self.assertRaises(PayrollError):
            PayrollCalculator().calculate(
                employee_id="employee-1", pay_date=date(2026, 12, 1), gross="10",
                deductions={"federal": "11"}, employer_liabilities={}, rule_id="rule",
            )

    def test_payroll_line_item_names_are_normalized_and_unique(self):
        result = PayrollCalculator().calculate(
            employee_id="employee-1", pay_date=date(2026, 12, 1), gross="10.00",
            deductions={" federal ": "1.00"}, employer_liabilities={}, rule_id="rule")
        self.assertEqual(result.deductions["federal"], "1.00")
        with self.assertRaises(PayrollError):
            PayrollCalculator().calculate(
                employee_id="employee-1", pay_date=date(2026, 12, 1), gross="10.00",
                deductions={"federal": "1.00", " federal ": "2.00"},
                employer_liabilities={}, rule_id="rule")

    def test_rejects_missing_rule_instead_of_inventing_tax_treatment(self):
        with self.assertRaises(PayrollError):
            PayrollCalculator().calculate(
                employee_id="employee-1", pay_date=date(2026, 12, 1), gross="10",
                deductions={}, employer_liabilities={}, rule_id="",
            )

    def test_correction_references_original_run_without_overwriting_it(self):
        book = PayrollCalculator().runs()
        original = book.record("run-1", "employee-1", "100.00", "80.00", "rule-1",
                               tax_source_ids=("tax-source-1",))
        correction = book.correct("run-1", "run-2", "90.00", "72.00", "rule-1")
        self.assertEqual(correction.corrects_run_id, "run-1")
        self.assertEqual(book.get("run-1").net, "80.00")
        self.assertEqual(tuple(run.run_id for run in book.runs), ("run-1", "run-2"))
        self.assertEqual(book.corrections("run-1"), (correction,))
        self.assertEqual(correction.tax_source_ids, ("tax-source-1",))

    def test_unsupported_statutory_filing_is_explicitly_unavailable(self):
        filing = PayrollFilingBook().prepare(
            filing_id="filing-1", form="941", jurisdiction="US-Federal",
            period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
            rule_id="", supported=False, reason="No authoritative fixture loaded")
        self.assertEqual(filing.status, "unavailable")
        self.assertEqual(filing.reason, "No authoritative fixture loaded")
        book = PayrollFilingBook()
        second = book.prepare(filing_id="filing-2", form="941", jurisdiction="US-Federal",
                     period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                     rule_id="", supported=False, reason="unavailable")
        self.assertEqual(book.filings, (second,))
        with self.assertRaises(PayrollError):
            book.prepare(filing_id=" filing-2 ", form="941", jurisdiction="US-Federal",
                         period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                         rule_id="", supported=False, reason="unavailable")

    def test_filing_support_status_requires_an_explicit_boolean(self):
        for supported in (1, 0, "yes", None):
            with self.subTest(supported=supported), self.assertRaises(PayrollError):
                PayrollFilingBook().prepare(
                    filing_id="filing-1", form="941", jurisdiction="US-Federal",
                    period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                    rule_id="", supported=supported, reason="synthetic")

    def test_statutory_coverage_requires_versioned_source_evidence(self):
        book = StatutoryCoverageBook()
        coverage = book.register(form="941", jurisdiction="US-Federal",
                                 version="2026-Q4", effective_on=date(2026, 10, 1),
                                 source_id="irs-941-2026-q4")
        self.assertEqual(book.resolve(form="941", jurisdiction="US-Federal",
                                      on=date(2026, 12, 31)), coverage)
        with self.assertRaises(PayrollError):
            book.resolve(form="941", jurisdiction="US-Federal", on=date(2026, 1, 1))
        with self.assertRaises(PayrollError):
            book.register(form="941", jurisdiction="US-Federal", version="2026-Q4",
                          effective_on=date(2026, 10, 1), source_id="other-source")
        with self.assertRaises(PayrollError):
            book.register(form="941", jurisdiction="US-Federal", version="2027-Q1",
                          effective_on=date(2027, 1, 1), source_id="irs-941-2026-q4")
        with self.assertRaises(PayrollError):
            book.register(form="941", jurisdiction="US-Federal", version="alternate",
                          effective_on=date(2026, 10, 1), source_id="alternate-source")

    def test_supported_filing_can_require_evidenced_coverage(self):
        coverage = StatutoryCoverageBook()
        coverage.register(form="941", jurisdiction="US-Federal", version="2026-Q4",
                          effective_on=date(2026, 10, 1), source_id="irs-941-2026-q4")
        filing = PayrollFilingBook().prepare(
            filing_id="filing-coverage", form="941", jurisdiction="US-Federal",
            period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
            rule_id="2026-Q4", supported=True, coverage_book=coverage)
        self.assertEqual(filing.rule_id, "2026-Q4")
        self.assertEqual(filing.coverage_source_id, "irs-941-2026-q4")
        with self.assertRaises(PayrollError):
            PayrollFilingBook().prepare(
                filing_id="filing-no-coverage", form="941", jurisdiction="US-Federal",
                period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                rule_id="2026-Q4", supported=True, coverage_book=StatutoryCoverageBook())

    def test_supported_filing_cannot_skip_the_evidenced_coverage_book(self):
        with self.assertRaises(PayrollError):
            PayrollFilingBook().prepare(
                filing_id="filing-unsupported-claim", form="941", jurisdiction="US-Federal",
                period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                rule_id="2026-Q4", supported=True)

    def test_supported_filing_rejects_coverage_that_changes_inside_the_period(self):
        coverage = StatutoryCoverageBook()
        coverage.register(form="941", jurisdiction="US-Federal", version="2026-Q4-v1",
                          effective_on=date(2026, 10, 1), source_id="coverage-v1")
        coverage.register(form="941", jurisdiction="US-Federal", version="2026-Q4-v2",
                          effective_on=date(2026, 12, 1), source_id="coverage-v2")
        with self.assertRaises(PayrollError):
            PayrollFilingBook().prepare(
                filing_id="filing-midperiod-change", form="941", jurisdiction="US-Federal",
                period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                rule_id="2026-Q4-v1", supported=True, coverage_book=coverage)

    def test_payroll_filings_can_retain_unique_source_evidence(self):
        book = PayrollFilingBook()
        coverage = StatutoryCoverageBook()
        coverage.register(form="941", jurisdiction="US-Federal", version="2026-Q4",
                          effective_on=date(2026, 10, 1), source_id="coverage-941")
        coverage.register(form="944", jurisdiction="US-Federal", version="2026",
                          effective_on=date(2026, 1, 1), source_id="coverage-944")
        filing = book.prepare(
            filing_id="filing-1", form="941", jurisdiction="US-Federal",
            period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
            rule_id="2026-Q4", supported=True, source_id="filing-source-1",
            coverage_book=coverage)
        self.assertEqual(filing.source_id, "filing-source-1")
        with self.assertRaises(PayrollError):
            book.prepare(
                filing_id="filing-2", form="944", jurisdiction="US-Federal",
                period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                rule_id="2026", supported=True, source_id="filing-source-1",
                coverage_book=coverage)

    def test_payroll_filing_correction_preserves_original_record(self):
        book = PayrollFilingBook()
        coverage = StatutoryCoverageBook()
        coverage.register(form="941", jurisdiction="US-Federal", version="2026-Q4",
                          effective_on=date(2026, 10, 1), source_id="coverage-941")
        original = book.prepare(
            filing_id="filing-1", form="941", jurisdiction="US-Federal",
            period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
            rule_id="2026-Q4", supported=True, coverage_book=coverage)
        correction = book.prepare(
            filing_id="filing-2", form="941", jurisdiction="US-Federal",
            period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
            rule_id="2026-Q4", supported=True, corrects_filing_id="filing-1",
            coverage_book=coverage)
        self.assertEqual(correction.corrects_filing_id, original.filing_id)
        self.assertEqual(tuple(item.filing_id for item in book.filings),
                         ("filing-1", "filing-2"))
        self.assertEqual(tuple(item.filing_id for item in book.history("filing-2")),
                         ("filing-1", "filing-2"))

    def test_payroll_filing_history_persists_and_rejects_stale_correction_writer(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePayrollFilingStore(folder + "/filings.sqlite")
            book = PayrollFilingBook.open(store, book_id="company-1", create=True)
            coverage = StatutoryCoverageBook()
            coverage.register(form="941", jurisdiction="US-Federal", version="2026-Q4",
                effective_on=date(2026, 10, 1), source_id="coverage-source")
            book.prepare(filing_id="filing-1", form="941", jurisdiction="US-Federal",
                period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                rule_id="2026-Q4", supported=True, source_id="original-source",
                coverage_book=coverage)
            stale = PayrollFilingBook.open(store, book_id="company-1")
            book.prepare(filing_id="filing-2", form="941", jurisdiction="US-Federal",
                period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                rule_id="2026-Q4", supported=True, source_id="correction-source",
                corrects_filing_id="filing-1", coverage_book=coverage)
            with self.assertRaisesRegex(PayrollError, "changed"):
                stale.prepare(filing_id="filing-alt", form="941", jurisdiction="US-Federal",
                    period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                    rule_id="2026-Q4", supported=True, source_id="stale-source",
                    corrects_filing_id="filing-1", coverage_book=coverage)
            reopened = PayrollFilingBook.open(store, book_id="company-1")
            self.assertEqual(tuple(item.filing_id for item in reopened.history("filing-2")),
                             ("filing-1", "filing-2"))
            self.assertEqual(reopened.filings[-1].coverage_source_id, "coverage-source")

    def test_payroll_run_corrections_require_existing_same_employee_and_unique_lineage(self):
        book = PayrollRunBook()
        book.record("run-1", "employee-1", "100.00", "70.00", "rule-1")
        with self.assertRaises(PayrollError):
            book.record("run-2", "employee-1", "100.00", "70.00", "rule-1",
                        corrects_run_id="missing")
        with self.assertRaises(PayrollError):
            book.record("run-2", "employee-2", "100.00", "70.00", "rule-1",
                        corrects_run_id="run-1")
        book.record("run-2", "employee-1", "110.00", "75.00", "rule-2",
                    corrects_run_id="run-1")
        with self.assertRaises(PayrollError):
            book.record("run-3", "employee-1", "120.00", "80.00", "rule-3",
                        corrects_run_id="run-1")

    def test_payroll_payment_and_liability_sources_share_run_namespace(self):
        book = PayrollRunBook()
        book.record("run-1", "employee-1", "100.00", "70.00", "rule-1",
                    source_id="run-source")
        book.approve("run-1", "approver")
        with self.assertRaises(PayrollError):
            book.record_payment("run-1", "70.00", "run-source")
        book.record_payment("run-1", "70.00", "payment-source")
        with self.assertRaises(PayrollError):
            book.record_liability("run-1", "federal", "30.00", "payment-source")

    def test_payroll_payment_and_liability_reversals_preserve_originals(self):
        book = PayrollRunBook()
        book.record("run-1", "employee-1", "100.00", "70.00", "rule-1")
        book.approve("run-1", "approver")
        payment = book.record_payment("run-1", "70.00", "payment-source")
        liability = book.record_liability("run-1", "federal", "30.00", "liability-source")
        payment_reversal = book.reverse_payment(" run-1 ", "payment-reversal", "payment-reversal-source")
        liability_reversal = book.reverse_liability("run-1", " federal ", "liability-reversal",
                                                    "liability-reversal-source")
        self.assertEqual(payment_reversal["amount"], payment.amount)
        self.assertEqual(liability_reversal["amount"], liability.amount)
        self.assertEqual(book.payments, (payment,))
        self.assertEqual(book.liabilities, (liability,))
        with self.assertRaises(PayrollError):
            book.reverse_payment("run-1", "second", "second-source")

    def test_payroll_reversal_histories_are_immutable(self):
        book = PayrollRunBook()
        book.record("run-1", "employee-1", "100.00", "70.00", "rule-1")
        book.approve("run-1", "approver")
        book.record_payment("run-1", "70.00", "payment-source")
        book.record_liability("run-1", "federal", "30.00", "liability-source")
        book.reverse_payment("run-1", "payment-reversal", "payment-reversal-source")
        book.reverse_liability("run-1", "federal", "liability-reversal", "liability-reversal-source")
        with self.assertRaises(TypeError):
            book.payment_reversals[0]["amount"] = "tampered"
        with self.assertRaises(TypeError):
            book.liability_reversals[0]["amount"] = "tampered"

    def test_payroll_payment_batch_is_atomic(self):
        book = PayrollRunBook()
        for run_id in ("run-1", "run-2"):
            book.record(run_id, "employee-1", "100.00", "70.00", "rule-1")
            book.approve(run_id, "approver")
        with self.assertRaises(PayrollError):
            book.record_payment_batch((
                {"run_id": "run-1", "amount": "70.00", "source_id": "payment-1"},
                {"run_id": "run-2", "amount": "69.99", "source_id": "payment-2"},
            ))
        self.assertEqual(book.payments, ())

    def test_payroll_payment_batch_returns_recorded_payments(self):
        book = PayrollRunBook()
        book.record("run-1", "employee-1", "100.00", "70.00", "rule-1")
        book.approve("run-1", "approver")
        payments = book.record_payment_batch((
            {"run_id": "run-1", "amount": "70.00", "source_id": "payment-1"},))
        self.assertEqual(payments[0].source_id, "payment-1")

    def test_payroll_liability_batch_is_atomic(self):
        book = PayrollRunBook()
        for run_id in ("run-1", "run-2"):
            book.record(run_id, "employee-1", "100.00", "70.00", "rule-1")
            book.approve(run_id, "approver")
        with self.assertRaises(PayrollError):
            book.record_liability_batch((
                {"run_id": "run-1", "kind": "federal", "amount": "30.00", "source_id": "liability-1"},
                {"run_id": "run-2", "kind": "federal", "amount": "30.00", "source_id": "liability-1"},
            ))
        self.assertEqual(book.liabilities, ())

    def test_payroll_liability_batch_returns_recorded_liabilities(self):
        book = PayrollRunBook()
        book.record("run-1", "employee-1", "100.00", "70.00", "rule-1")
        book.approve("run-1", "approver")
        liabilities = book.record_liability_batch((
            {"run_id": "run-1", "kind": "federal", "amount": "30.00", "source_id": "liability-1"},))
        self.assertEqual(liabilities[0].kind, "federal")

    def test_filing_identity_cannot_be_prepared_twice_under_new_id(self):
        book = PayrollFilingBook()
        coverage = StatutoryCoverageBook()
        coverage.register(form="941", jurisdiction="US-Federal", version="2026-Q4",
                          effective_on=date(2026, 10, 1), source_id="coverage-941")
        book.prepare(filing_id="filing-1", form="941", jurisdiction="US-Federal",
                     period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                     rule_id="2026-Q4", supported=True, coverage_book=coverage)
        with self.assertRaises(PayrollError):
            book.prepare(filing_id="filing-2", form="941", jurisdiction="US-Federal",
                         period_start=date(2026, 10, 1), period_end=date(2026, 12, 31),
                         rule_id="2026-Q4", supported=True, coverage_book=coverage)

    def test_employee_directory_retains_status_and_source_evidence(self):
        book = EmployeeBook()
        employee = book.add("employee-1", "Ada Example", "employee-source-1")
        self.assertEqual(employee.status, "active")
        self.assertEqual(employee.source_id, "employee-source-1")
        self.assertEqual(book.employees, (employee,))
        self.assertEqual(book.deactivate("employee-1").status, "inactive")
        self.assertEqual(book.get(" employee-1 ").status, "inactive")
        self.assertEqual([item.status for item in book.history("employee-1")],
                         ["active", "inactive"])

    def test_employee_ids_normalize_and_sources_cannot_be_reused(self):
        book = EmployeeBook()
        book.add(" employee-1 ", "Ada Example", "employee-source-1")
        self.assertEqual(book.deactivate(" employee-1 ").status, "inactive")
        with self.assertRaises(PayrollError):
            book.add("employee-2", "Bob Example", "employee-source-1")

    def test_direct_deposit_retains_token_only_and_requires_consent(self):
        book = DirectDepositBook()
        deposit = book.add(
            "employee-1", "bank-token-1", "deposit-source-1", consented=True)
        self.assertEqual(deposit.destination_token, "bank-token-1")
        self.assertNotIn("account", deposit.__dict__)
        deactivated = book.deactivate("employee-1", "deactivation-source-1")
        self.assertEqual(deactivated.status, "deactivated")
        self.assertEqual(deactivated.status_source_id, "deactivation-source-1")
        self.assertEqual([item.status for item in book.history("employee-1")],
                         ["consented", "deactivated"])
        with self.assertRaises(PayrollError):
            DirectDepositBook().add("employee-1", "bank-token-1", "source", consented=False)

    def test_direct_deposit_get_normalizes_id_and_rejects_repeat_deactivation(self):
        book = DirectDepositBook()
        book.add("employee-1", "bank-token-1", "deposit-source-1", consented=True)
        self.assertEqual(book.get(" employee-1 ").status, "consented")
        self.assertEqual(tuple(deposit.employee_id for deposit in book.deposits), ("employee-1",))
        book.deactivate(" employee-1 ")
        with self.assertRaises(PayrollError):
            book.deactivate("employee-1")

    def test_direct_deposit_source_ids_cannot_be_reused(self):
        book = DirectDepositBook()
        book.add("employee-1", "bank-token-1", "deposit-source-1", consented=True)
        with self.assertRaises(PayrollError):
            book.add("employee-2", "bank-token-2", "deposit-source-1", consented=True)

    def test_direct_deposit_deactivation_source_cannot_be_reused(self):
        book = DirectDepositBook()
        book.add("employee-1", "bank-token-1", "deposit-source-1", consented=True)
        book.add("employee-2", "bank-token-2", "deposit-source-2", consented=True)
        book.deactivate("employee-1", "deactivation-source-1")
        with self.assertRaises(PayrollError):
            book.deactivate("employee-2", "deactivation-source-1")

    def test_direct_deposit_store_encrypts_and_recovers_consent_history(self):
        with tempfile.TemporaryDirectory() as folder:
            path = f"{folder}/deposits.sqlite"
            store = SQLiteDirectDepositStore(path, company_id="company-1",
                                             encryption_password="a-long-test-password")
            book = DirectDepositBook(store=store, book_id="payroll", create=True)
            book.add("employee-1", "sensitive-bank-destination-token", "consent-1",
                     consented=True)
            book.deactivate("employee-1", "revoke-1")
            with sqlite3.connect(path) as connection:
                raw = connection.execute(
                    "SELECT envelope FROM payroll_direct_deposit_state WHERE book_id='payroll'").fetchone()[0]
            connection.close()
            self.assertNotIn(b"sensitive-bank-destination-token", raw)
            recovered = DirectDepositBook(store=store, book_id="payroll")
            self.assertEqual(recovered.get("employee-1").status, "deactivated")
            self.assertEqual([item.status for item in recovered.history("employee-1")],
                             ["consented", "deactivated"])
            store.rotate_password("another-long-test-password")
            rotated = SQLiteDirectDepositStore(path, company_id="company-1",
                                               encryption_password="another-long-test-password")
            self.assertEqual(DirectDepositBook(store=rotated, book_id="payroll")
                             .history("employee-1"), recovered.history("employee-1"))
            with self.assertRaises(PayrollError):
                DirectDepositBook(store=SQLiteDirectDepositStore(
                    path, company_id="company-1", encryption_password="a-long-test-password"),
                    book_id="payroll")
            with self.assertRaises(PayrollError):
                DirectDepositBook(store=SQLiteDirectDepositStore(
                    path, company_id="other-company", encryption_password="another-long-test-password"),
                    book_id="payroll")

    def test_direct_deposit_store_rejects_stale_writer_and_tampering(self):
        with tempfile.TemporaryDirectory() as folder:
            path = f"{folder}/deposits.sqlite"
            store = SQLiteDirectDepositStore(path, company_id="company-1",
                                             encryption_password="a-long-test-password")
            DirectDepositBook(store=store, book_id="payroll", create=True)
            first = DirectDepositBook(store=store, book_id="payroll")
            stale = DirectDepositBook(store=store, book_id="payroll")
            first.add("employee-1", "token-1", "consent-1", consented=True)
            with self.assertRaisesRegex(PayrollError, "changed; reload"):
                stale.add("employee-2", "token-2", "consent-2", consented=True)
            self.assertEqual(stale.deposits, ())
            with sqlite3.connect(path) as connection:
                envelope = bytearray(connection.execute(
                    "SELECT envelope FROM payroll_direct_deposit_state WHERE book_id='payroll'").fetchone()[0])
                envelope[-1] ^= 1
                connection.execute(
                    "UPDATE payroll_direct_deposit_state SET envelope=? WHERE book_id='payroll'",
                    (bytes(envelope),))
            connection.close()
            with self.assertRaisesRegex(PayrollError, "authentication or validation"):
                DirectDepositBook(store=store, book_id="payroll")

    def test_payroll_run_rejects_net_above_gross(self):
        with self.assertRaises(PayrollError):
            PayrollCalculator().runs().record("run-1", "employee-1", "80.00", "80.01", "rule-1")

    def test_payroll_run_amounts_are_canonicalized(self):
        run = PayrollCalculator().runs().record(
            "run-1", "employee-1", " 80.500 ", "70.5000", "rule-1")
        self.assertEqual(run.gross, "80.500")
        self.assertEqual(run.net, "70.5000")

    def test_payroll_run_ids_are_normalized_before_duplicate_check(self):
        book = PayrollCalculator().runs()
        book.record(" run-1 ", " employee-1 ", "80.00", "70.00", " rule-1 ")
        self.assertEqual(book.get(" run-1 ").run_id, "run-1")
        with self.assertRaises(PayrollError):
            book.record("run-1", "employee-1", "80.00", "70.00", "rule-1")

    def test_payroll_runs_can_retain_unique_source_evidence(self):
        book = PayrollCalculator().runs()
        run = book.record("run-1", "employee-1", "80.00", "70.00", "rule-1",
                          source_id="payroll-source-1")
        self.assertEqual(run.source_id, "payroll-source-1")
        with self.assertRaises(PayrollError):
            book.record("run-2", "employee-1", "80.00", "70.00", "rule-1",
                        source_id="payroll-source-1")

    def test_payroll_runs_require_explicit_approval_and_retain_history(self):
        book = PayrollCalculator().runs()
        run = book.record("run-1", "employee-1", "80.00", "70.00", "rule-1")
        self.assertEqual(run.status, "draft")
        approved = book.approve("run-1", "reviewer-1")
        self.assertEqual(approved.status, "approved")
        self.assertEqual(approved.approved_by, "reviewer-1")
        self.assertEqual([item.status for item in book.history("run-1")],
                         ["draft", "approved"])
        with self.assertRaises(PayrollError):
            book.approve("run-1", "reviewer-2")

    def test_payroll_history_and_corrections_normalize_run_ids(self):
        book = PayrollCalculator().runs()
        book.record("run-1", "employee-1", "80.00", "70.00", "rule-1")
        book.record("run-2", "employee-1", "85.00", "72.00", "rule-2",
                    corrects_run_id="run-1")
        self.assertEqual(tuple(item.run_id for item in book.history(" run-1 ")), ("run-1",))
        self.assertEqual(tuple(item.run_id for item in book.corrections(" run-1 ")), ("run-2",))

    def test_approved_payroll_runs_can_record_one_exact_payment(self):
        book = PayrollCalculator().runs()
        book.record("run-1", "employee-1", "80.00", "70.00", "rule-1")
        book.approve("run-1", "reviewer-1")
        payment = book.record_payment("run-1", "70.00", "payment-source-1")
        self.assertEqual(payment.amount, "70.00")
        self.assertEqual(payment.source_id, "payment-source-1")
        self.assertEqual(book.payments, (payment,))
        with self.assertRaises(PayrollError):
            book.record_payment("run-1", "70.00", "payment-source-2")
        with self.assertRaises(PayrollError):
            PayrollCalculator().runs().record_payment("missing", "70.00", "payment-source-3")

    def test_payments_and_liabilities_canonicalize_run_ids(self):
        book = PayrollCalculator().runs()
        book.record("run-1", "employee-1", "100.00", "70.00", "rule-1")
        book.approve("run-1", "approver")
        payment = book.record_payment(" run-1 ", "70.00", "payment-source")
        liability = book.record_liability(" run-1 ", "federal", "30.00", "liability-source")
        self.assertEqual(payment.run_id, "run-1")
        self.assertEqual(liability.run_id, "run-1")
        self.assertEqual(book.payments, (payment,))
        self.assertEqual(book.liabilities, (liability,))

    def test_approved_payroll_runs_can_record_unique_liabilities(self):
        book = PayrollCalculator().runs()
        book.record("run-1", "employee-1", "80.00", "70.00", "rule-1")
        book.approve("run-1", "reviewer-1")
        liability = book.record_liability("run-1", "federal", "8.00", "liability-source-1")
        self.assertEqual(liability.amount, "8.00")
        self.assertEqual(book.liabilities, (liability,))
        with self.assertRaises(PayrollError):
            book.record_liability("run-1", "federal", "8.00", "liability-source-2")


if __name__ == "__main__":
    unittest.main()
