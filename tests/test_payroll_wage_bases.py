"""Annual taxable-wage caps and exclusions (M17.02).

Expected values are worked out by hand in each test, not by the code under
test. The cap fixture uses the federal unemployment (FUTA) wage base of
$7,000 per employee per calendar year (26 U.S.C. 3306(b)(1)) and the
cafeteria-plan exclusion (26 U.S.C. 3306(b)(5)(G)); the 0.6% rate is the
6.0% FUTA rate less the full 5.4% state credit.
"""
from datetime import date
import tempfile
import unittest

from aera.payroll import (PayrollError, PayrollRunBook, PayrollTaxRuleBook,
                          SQLitePayrollRuleStore, TaxableWageBaseRuleBook,
                          prepare_unemployment_period_report,
                          reconcile_taxable_wage_bases)

FUTA = "US-FUTA"


def wage_rules(book=None):
    book = book or TaxableWageBaseRuleBook()
    book.register(jurisdiction=FUTA, version="2026", annual_wage_cap="7000.00",
                  excluded_deductions=("section125_health",), effective_on=date(2026, 1, 1),
                  source_id="irc-3306-b-1-and-b-5-g")
    return book


class WageBaseTests(unittest.TestCase):
    def run_book(self, *, march_taxable="700.00"):
        book = PayrollRunBook()

        def add(run_id, employee, paid, gross, health, federal, taxable, futa, corrects=None):
            deductions = {"federal": federal}
            if health:
                deductions["section125_health"] = health
            net = format(float(gross) - float(health or 0) - float(federal), ".2f")
            values = dict(pay_date=paid, earnings={"regular": gross}, deductions=deductions,
                          employer_liabilities={"futa": futa},
                          jurisdictional_wages={FUTA: {"taxable_wages": taxable,
                                                       "source_ids": (f"wages-{run_id}",)}})
            if corrects:
                run = book.correct(corrects, run_id, gross, net, "rules-2026", **values)
            else:
                run = book.record(run_id, employee, gross, net, "rules-2026",
                                  source_id=f"payroll-{run_id}", **values)
            book.approve(run.run_id, "approver")
            return run

        add("a-jan", "emp-a", date(2026, 1, 15), "3000.00", "100.00", "300.00", "2900.00", "17.40")
        add("a-feb", "emp-a", date(2026, 2, 13), "3000.00", "100.00", "300.00", "2900.00", "17.40")
        # February is corrected to $3,500 before any payment or liability was recorded.
        add("a-feb-fix", "emp-a", date(2026, 2, 13), "3500.00", "100.00", "350.00", "3400.00", "20.40",
            corrects="a-feb")
        add("a-mar", "emp-a", date(2026, 3, 13), "3000.00", "100.00", "300.00", march_taxable,
            format(float(march_taxable) * 0.006, ".2f"))
        add("b-mar", "emp-b", date(2026, 3, 31), "500.00", None, "50.00", "500.00", "3.00")
        add("a-apr", "emp-a", date(2026, 4, 15), "3000.00", "100.00", "300.00", "0.00", "0.00")
        for run_id, amount in (("a-jan", "17.40"), ("a-feb-fix", "20.40"),
                               ("a-mar", format(float(march_taxable) * 0.006, ".2f")),
                               ("b-mar", "3.00"), ("a-apr", "0.00")):
            book.record_liability(run_id, "futa", amount, f"futa-liability-{run_id}")
        return book

    def test_cap_and_exclusion_follow_year_to_date_wages_across_a_correction(self):
        # emp-a: Jan 3,000-100 = 2,900; corrected Feb 3,500-100 = 3,400 (YTD 6,300);
        # Mar 2,900 subject but only 7,000-6,300 = 700 remains; Apr nothing remains.
        # emp-b: 500. First quarter = 2,900 + 3,400 + 700 + 500 = 7,500.
        result = reconcile_taxable_wage_bases(self.run_book(), wage_rules(),
                                              period_start=date(2026, 1, 1),
                                              period_end=date(2026, 3, 31))
        self.assertTrue(result["reconciled"])
        self.assertEqual(result["jurisdictions"][FUTA]["taxable_wages"], "7500.00")
        by_run = {row["run_id"]: row for row in result["runs"]}
        self.assertNotIn("a-feb", by_run)
        self.assertEqual(by_run["a-mar"]["year_to_date_before"], "6300.00")
        self.assertEqual(by_run["a-mar"]["subject_wages"], "2900.00")
        self.assertEqual(by_run["a-mar"]["expected_taxable_wages"], "700.00")
        self.assertEqual(by_run["a-feb-fix"]["excluded_wages"], "100.00")
        second = reconcile_taxable_wage_bases(self.run_book(), wage_rules(),
                                              period_start=date(2026, 4, 1),
                                              period_end=date(2026, 6, 30))
        self.assertEqual(second["jurisdictions"][FUTA]["taxable_wages"], "0.00")
        self.assertEqual({row["run_id"]: row["in_period"] for row in second["runs"]}["a-jan"], False)

    def test_unemployment_report_ties_to_capped_wages(self):
        book = self.run_book()
        rates = PayrollTaxRuleBook()
        rates.register(kind="unemployment", jurisdiction=FUTA, version="2026",
                       rate_percent="0.6", effective_on=date(2026, 1, 1),
                       source_id="irc-3301-and-3302-net-rate")
        summary = book.statutory_summary(date(2026, 1, 1), date(2026, 3, 31))
        caps = reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 1, 1),
                                            period_end=date(2026, 3, 31))
        report = prepare_unemployment_period_report(
            summary, rates, wage_base_reconciliation=caps, jurisdictions=({
                "jurisdiction": FUTA, "liability_label": "futa", "taxable_wages": "7500.00",
                "source_ids": ("wages-a-jan", "wages-a-feb-fix", "wages-a-mar", "wages-b-mar")},))
        # 7,500.00 x 0.6% = 45.00, which equals 17.40 + 20.40 + 4.20 + 3.00.
        self.assertEqual(report["total_contribution"], "45.00")
        self.assertEqual(report["jurisdictions"][0]["wage_base_rule_source_ids"],
                         ("irc-3306-b-1-and-b-5-g",))
        self.assertIn("irc-3306-b-1-and-b-5-g", report["source_ids"])
        self.assertNotIn("State-specific taxable wage caps and exclusions",
                         report["remaining_required_review"])

    def test_wages_recorded_past_the_cap_are_found_and_block_the_report(self):
        # Recording the full 2,900 for March ignores the 700 that remained under the cap.
        book = self.run_book(march_taxable="2900.00")
        caps = reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 1, 1),
                                            period_end=date(2026, 3, 31))
        self.assertFalse(caps["reconciled"])
        self.assertEqual(caps["mismatched_runs"], ("a-mar:" + FUTA,))
        rates = PayrollTaxRuleBook()
        rates.register(kind="unemployment", jurisdiction=FUTA, version="2026",
                       rate_percent="0.6", effective_on=date(2026, 1, 1), source_id="rate")
        summary = book.statutory_summary(date(2026, 1, 1), date(2026, 3, 31))
        with self.assertRaisesRegex(PayrollError, "caps and exclusions must reconcile"):
            prepare_unemployment_period_report(
                summary, rates, wage_base_reconciliation=caps, jurisdictions=({
                    "jurisdiction": FUTA, "liability_label": "futa", "taxable_wages": "9700.00",
                    "source_ids": ("wages-a-jan",)},))

    def test_incomplete_years_missing_rules_and_cross_year_periods_fail_closed(self):
        book = self.run_book()
        book.record("a-may", "emp-a", "100.00", "100.00", "rules-2026", source_id="draft",
                    pay_date=date(2026, 5, 1), earnings={"regular": "100.00"}, deductions={},
                    employer_liabilities={}, jurisdictional_wages={})
        with self.assertRaisesRegex(PayrollError, "dated and approved"):
            reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 5, 1),
                                         period_end=date(2026, 5, 31))
        with self.assertRaisesRegex(PayrollError, "No effective sourced taxable wage base"):
            reconcile_taxable_wage_bases(self.run_book(), TaxableWageBaseRuleBook(),
                                         period_start=date(2026, 1, 1), period_end=date(2026, 3, 31))
        with self.assertRaisesRegex(PayrollError, "one calendar year"):
            reconcile_taxable_wage_bases(self.run_book(), wage_rules(),
                                         period_start=date(2025, 12, 1), period_end=date(2026, 1, 31))

    @staticmethod
    def single(book, run_id, paid, gross, futa_wages, *, corrects=None, approve=True,
               deductions="given"):
        federal = format(float(gross) * 0.1, ".2f")
        net = format(float(gross) - float(federal), ".2f")
        values = dict(pay_date=paid, earnings={"regular": gross},
                      deductions={"federal": federal} if deductions == "given" else None,
                      employer_liabilities={},
                      jurisdictional_wages={} if futa_wages is None else {
                          FUTA: {"taxable_wages": futa_wages, "source_ids": (f"wages-{run_id}",)}})
        if corrects:
            run = book.correct(corrects, run_id, gross, net, "rules-2026", **values)
        else:
            run = book.record(run_id, "emp-a", gross, net, "rules-2026",
                              source_id=f"payroll-{run_id}", **values)
        if approve:
            book.approve(run.run_id, "approver")
        return run

    def test_a_correction_counts_only_once_approved_and_paid_inside_the_span(self):
        book = PayrollRunBook()
        self.single(book, "a-jan", date(2026, 1, 15), "5000.00", "5000.00")
        self.single(book, "a-jan-fix", date(2026, 7, 15), "5500.00", "5500.00",
                    corrects="a-jan", approve=False)
        # A draft correction of a January run is unfinished, so no quarter can be checked.
        with self.assertRaisesRegex(PayrollError, "a-jan-fix"):
            reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 1, 1),
                                         period_end=date(2026, 3, 31))
        book.approve("a-jan-fix", "approver")
        # The correction is paid July 15, so the first quarter still holds January's 5,000.
        first = reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 1, 1),
                                             period_end=date(2026, 3, 31))
        self.assertEqual(first["jurisdictions"][FUTA]["taxable_wages"], "5000.00")
        # By the third quarter the 5,500 correction replaces it, and 5,500 is under the 7,000 cap.
        third = reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 7, 1),
                                             period_end=date(2026, 9, 30))
        self.assertTrue(third["reconciled"])
        self.assertEqual([row["run_id"] for row in third["runs"]], ["a-jan-fix"])
        self.assertEqual(third["jurisdictions"][FUTA]["taxable_wages"], "5500.00")

    def test_a_run_that_leaves_out_a_jurisdiction_is_reported(self):
        book = PayrollRunBook()
        # January's 5,000 has no federal unemployment entry. February records 2,000,
        # which would be right only if January had been counted (7,000 - 5,000).
        self.single(book, "a-jan", date(2026, 1, 15), "5000.00", None)
        self.single(book, "a-feb", date(2026, 2, 13), "5000.00", "2000.00")
        result = reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 1, 1),
                                              period_end=date(2026, 3, 31))
        self.assertFalse(result["reconciled"])
        self.assertEqual(result["missing_jurisdiction_entries"], ("a-jan:" + FUTA,))

    def test_an_exclusion_cannot_be_checked_without_a_breakdown(self):
        book = PayrollRunBook()
        # Gross 3,000 and net 2,700 leave 300 of deductions with no breakdown, so the
        # cafeteria-plan exclusion cannot be known and must not be taken as zero.
        self.single(book, "a-jan", date(2026, 1, 15), "3000.00", "3000.00", deductions=None)
        with self.assertRaisesRegex(PayrollError, "no deductions breakdown"):
            reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 1, 1),
                                         period_end=date(2026, 3, 31))

    def test_a_cap_check_from_other_runs_is_refused_by_the_report(self):
        book = self.run_book()
        rates = PayrollTaxRuleBook()
        rates.register(kind="unemployment", jurisdiction=FUTA, version="2026",
                       rate_percent="0.6", effective_on=date(2026, 1, 1), source_id="rate")
        summary = book.statutory_summary(date(2026, 1, 1), date(2026, 3, 31))
        caps = dict(reconcile_taxable_wage_bases(book, wage_rules(), period_start=date(2026, 1, 1),
                                                 period_end=date(2026, 3, 31)))
        futa = dict(caps["jurisdictions"][FUTA])
        futa["wage_source_ids"] = ("wages-from-another-book",)
        caps["jurisdictions"] = {FUTA: futa}
        with self.assertRaisesRegex(PayrollError, "different payroll runs"):
            prepare_unemployment_period_report(
                summary, rates, wage_base_reconciliation=caps, jurisdictions=({
                    "jurisdiction": FUTA, "liability_label": "futa", "taxable_wages": "7500.00",
                    "source_ids": ("wages-a-jan",)},))

    def test_rules_reopen_from_disk_and_reject_duplicates_and_bad_caps(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLitePayrollRuleStore(folder + "/rules.sqlite")
            wage_rules(TaxableWageBaseRuleBook.open(store, create=True))
            reopened = TaxableWageBaseRuleBook.open(store)
            rule = reopened.resolve(jurisdiction=FUTA, on=date(2026, 6, 1))
            self.assertEqual((rule.annual_wage_cap, rule.excluded_deductions),
                             ("7000.00", ("section125_health",)))
            uncapped = reopened.register(jurisdiction="US-Medicare", version="2026",
                                         annual_wage_cap=None, effective_on=date(2026, 1, 1),
                                         source_id="irc-3121-medicare-no-cap")
            self.assertIsNone(TaxableWageBaseRuleBook.open(store).resolve(
                jurisdiction="US-Medicare", on=date(2026, 2, 1)).annual_wage_cap)
            self.assertIsNone(uncapped.annual_wage_cap)
            with self.assertRaisesRegex(PayrollError, "already exists"):
                reopened.register(jurisdiction=FUTA, version="2026", annual_wage_cap="1.00",
                                  effective_on=date(2026, 2, 1), source_id="other")
            for cap in ("0", "-5", "10.001"):
                with self.subTest(cap=cap), self.assertRaises(PayrollError):
                    reopened.register(jurisdiction="US-XX", version=cap, annual_wage_cap=cap,
                                      effective_on=date(2026, 1, 1), source_id="cap-" + cap)
            stale = TaxableWageBaseRuleBook.open(store)
            reopened.register(jurisdiction="US-CA", version="2026", annual_wage_cap="7000.00",
                              effective_on=date(2026, 1, 1), source_id="ca-edd-2026")
            with self.assertRaisesRegex(PayrollError, "reload"):
                stale.register(jurisdiction="US-NY", version="2026", annual_wage_cap="12800.00",
                               effective_on=date(2026, 1, 1), source_id="ny-2026")


if __name__ == "__main__":
    unittest.main()
