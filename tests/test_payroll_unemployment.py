"""State unemployment in pay runs: the employer's own rate, the state wage base, its journal account."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import payroll_v1 as p

Z = D("0")


def person(rate=None, prior="0", base=None, state="TX"):
    return p.EmployeeInput("E", "Test", state, "single", 26, None, Z, None, D("2000"), D("40"), D("1.5"),
                           p.W4Inputs(False, Z, Z, Z, Z), suta_rate=rate, prior_suta=D(prior), suta_wage_base=base)


def run(*people):
    return p.run_payroll("R", date(2026, 3, 6), list(people), "preparer", 2026, p.StateRules())


class UnemploymentTests(unittest.TestCase):
    def test_the_employer_rate_applies_up_to_the_state_wage_base(self):
        self.assertEqual(run(person(D("2.7"))).results[0].suta_employer, D("54.00"))
        # Texas base 9,000: 8,500 already paid leaves 500 taxable
        self.assertEqual(run(person(D("2.7"), "8500")).results[0].suta_employer, D("13.50"))
        self.assertEqual(run(person(D("2.7"), base=D("500"))).results[0].suta_employer, D("13.50"))

    def test_without_a_rate_nothing_is_assumed(self):
        result = run(person()).results[0]
        self.assertEqual((result.suta_employer, result.suta_figured), (Z, False))

    def test_a_bad_rate_refuses_the_run(self):
        with self.assertRaises(p.PayrollV1Error):
            run(person(D("50")))

    def test_the_journal_needs_its_account_only_when_there_is_tax(self):
        accounts = {k: k for k in ("wages", "employer_tax", "withholding", "fica", "futa", "deductions", "net_pay")}
        p.journal_for_run(p.approve_run(run(person()), "other"), accounts)
        approved = p.approve_run(run(person(D("2.7"))), "other")
        with self.assertRaises(p.PayrollV1Error):
            p.journal_for_run(approved, accounts)
        lines = dict(p.journal_for_run(approved, dict(accounts, suta="suta")).lines)
        self.assertEqual(lines["suta"], D("-54.00"))
        self.assertEqual(sum(lines.values()), Z)

    def test_saved_runs_keep_it_and_older_records_still_load(self):
        saved = p.pay_run_to_dict(run(person(D("2.7"))))
        self.assertEqual(p.pay_run_from_dict(saved).results[0].suta_employer, D("54.00"))
        for row in saved["results"]:
            del row["suta_employer"], row["suta_figured"]
        self.assertEqual(p.pay_run_from_dict(saved).results[0].suta_employer, Z)
