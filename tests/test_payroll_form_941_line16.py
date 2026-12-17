"""Form 941 line 16 and Schedule B (Form 941) (M17.01).

Sources: Instructions for Form 941 (Rev. March 2026), line 16, and
Instructions for Schedule B (Form 941) (Rev. June 2025), whose Fir Co. and
Elm Co. examples are reworked here on 2026 dates. Every expected figure is
worked by hand in the comments, independently of Aera's code.
"""
import unittest

from aera.payroll import (PayrollError, prepare_form_941_2026,
                          prepare_form_941_tax_liability_2026)


def form_941(*, gross, social_security, medicare, fit, credit="0.00",
             start="2026-04-01", end="2026-06-30"):
    summary = {"period_start": start, "period_end": end, "source_coverage_complete": True,
               "breakdown_complete": True, "liabilities_reconciled": True,
               "gross_wages": gross, "employee_count": 3,
               "employee_withholdings": {"federal_income_tax": fit},
               "source_ids": ("payroll-q",)}
    return prepare_form_941_2026(
        summary, employee_count=3, social_security_wages=social_security,
        social_security_tips="0.00", medicare_wages=medicare, additional_medicare_wages="0.00",
        deposits="0.00", research_credit=credit, taxable_wage_source_ids={
            "social_security_wages": ("ss",), "social_security_tips": ("no-tips",),
            "medicare_wages": ("medicare",), "additional_medicare_wages": ("none",)})


def days(*pairs):
    return [{"paid_on": paid_on, "amount": amount, "source_id": f"run-{paid_on}"}
            for paid_on, amount in pairs]


class Form941LineSixteenTests(unittest.TestCase):
    def setUp(self):
        # 30,000 x 12.4% = 3,720 and 30,000 x 2.9% = 870, plus 3,000 withheld: line 12 = 7,590.
        self.small = form_941(gross="30000.00", social_security="30000.00",
                              medicare="30000.00", fit="3000.00")
        # 400,000 x 12.4% = 49,600 and x 2.9% = 11,600, plus 78,800 withheld: line 12 = 140,000.
        self.fir = form_941(gross="400000.00", social_security="400000.00",
                            medicare="400000.00", fit="78800.00")

    def test_monthly_depositor_enters_each_month_on_line_16(self):
        self.assertEqual(self.small["lines"]["12"], "7590.00")
        result = prepare_form_941_tax_liability_2026(
            self.small, lookback_taxes="40000.00", lookback_source_ids=("941-2024q3-2025q2",),
            liabilities=days(("2026-04-30", "2530.00"), ("2026-05-29", "2530.00"),
                             ("2026-06-30", "2530.00")))
        # $40,000 in the lookback period is $50,000 or less: monthly, second box.
        self.assertEqual((result["line16_box"], result["depositor"]), ("monthly", "monthly"))
        self.assertEqual(dict(result["line16_months"]),
                         {"month_1": "2530.00", "month_2": "2530.00", "month_3": "2530.00"})
        self.assertEqual(result["total_liability"], "7590.00")
        self.assertIsNone(result["schedule_b"])

    def test_fir_co_semiweekly_schedule_b_on_2026_paydays(self):
        result = prepare_form_941_tax_liability_2026(
            self.fir, lookback_taxes="60000.00", lookback_source_ids=("941-lookback",),
            liabilities=days(*[(paid_on, "20000.00") for paid_on in (
                "2026-04-03", "2026-04-17", "2026-05-01", "2026-05-15", "2026-05-29",
                "2026-06-12", "2026-06-26")]))
        # More than $50,000 in the lookback period: semiweekly, third box, Schedule B.
        self.assertEqual(result["line16_box"], "semiweekly")
        schedule = result["schedule_b"]
        self.assertEqual({month: dict(lines) for month, lines in schedule["months"].items()}, {
            "month_1": {"3": "20000.00", "17": "20000.00"},
            "month_2": {"1": "20000.00", "15": "20000.00", "29": "20000.00"},
            "month_3": {"12": "20000.00", "26": "20000.00"}})
        # 2 x 20,000; 3 x 20,000; 2 x 20,000; 7 x 20,000 = 140,000 = line 12.
        self.assertEqual(dict(schedule["month_totals"]),
                         {"month_1": "40000.00", "month_2": "60000.00", "month_3": "40000.00"})
        self.assertEqual(schedule["total_liability"], "140000.00")
        self.assertIsNone(result["line16_months"])

    def test_elm_co_becomes_semiweekly_after_a_100000_day(self):
        # 3,000,000 x 15.3% = 459,000 plus 643,000 withheld: line 12 = 1,102,000.
        form = form_941(gross="3000000.00", social_security="3000000.00",
                        medicare="3000000.00", fit="643000.00")
        fridays = ["2026-04-24", "2026-05-01", "2026-05-08", "2026-05-15", "2026-05-22",
                   "2026-05-29", "2026-06-05", "2026-06-12", "2026-06-19", "2026-06-26"]
        result = prepare_form_941_tax_liability_2026(
            form, lookback_taxes="0.00", lookback_source_ids=("new-business",),
            liabilities=days(("2026-04-17", "2000.00"), *[(paid_on, "110000.00") for paid_on in fridays]))
        # April holds 2,000 + 110,000 = 112,000 on April 24, so semiweekly from April 25
        # and Schedule B for the whole quarter, not the second box.
        self.assertEqual((result["line16_box"], result["became_semiweekly_on"]),
                         ("semiweekly", "2026-04-25"))
        self.assertEqual(dict(result["schedule_b"]["months"]["month_1"]),
                         {"17": "2000.00", "24": "110000.00"})
        # 112,000; 5 x 110,000 = 550,000; 4 x 110,000 = 440,000; total 1,102,000.
        self.assertEqual(dict(result["schedule_b"]["month_totals"]),
                         {"month_1": "112000.00", "month_2": "550000.00", "month_3": "440000.00"})
        self.assertEqual(result["total_liability"], "1102000.00")

    def test_de_minimis_returns(self):
        # 10,000 x 15.3% = 1,530 plus 470 withheld: line 12 = 2,000, under $2,500.
        tiny = form_941(gross="10000.00", social_security="10000.00", medicare="10000.00", fit="470.00")
        result = prepare_form_941_tax_liability_2026(
            tiny, lookback_taxes="60000.00", lookback_source_ids=("941-lookback",),
            liabilities=days(("2026-05-15", "2000.00")))
        self.assertEqual((result["line16_box"], result["record_required"]), ("de_minimis", False))
        self.assertIsNone(result["schedule_b"])
        # Prior quarter under $2,500 and this quarter under $100,000: first box, no record.
        prior = prepare_form_941_tax_liability_2026(
            self.small, lookback_taxes="40000.00", lookback_source_ids=("941-lookback",),
            liabilities=days(("2026-04-30", "7590.00")), prior_quarter_line12="1000.00")
        self.assertEqual((prior["line16_box"], prior["record_required"]), ("de_minimis", False))
        # Prior quarter under $2,500 but this quarter's 140,000 is $100,000 or more:
        # first box and the monthly record. No month reaches $100,000 (40,000/60,000/40,000).
        big = prepare_form_941_tax_liability_2026(
            self.fir, lookback_taxes="40000.00", lookback_source_ids=("941-lookback",),
            liabilities=days(("2026-04-30", "40000.00"), ("2026-05-29", "60000.00"),
                             ("2026-06-30", "40000.00")), prior_quarter_line12="2000.00")
        self.assertEqual((big["line16_box"], big["record_required"]), ("de_minimis", True))
        self.assertEqual(dict(big["line16_months"]),
                         {"month_1": "40000.00", "month_2": "60000.00", "month_3": "40000.00"})

    def test_semiweekly_deposit_periods_decide_the_next_day_rule(self):
        # 49,600 + 11,600 + 48,800 withheld: line 12 = 110,000.
        form = form_941(gross="400000.00", social_security="400000.00",
                        medicare="400000.00", fit="48800.00")
        args = dict(lookback_taxes="60000.00", lookback_source_ids=("941-lookback",),
                    prior_quarter_line12="2000.00")
        # Wednesday and Friday share a deposit period: 60,000 + 50,000 = 110,000, a next-day
        # obligation, so the prior-quarter exception is lost.
        same = prepare_form_941_tax_liability_2026(
            form, liabilities=days(("2026-04-01", "60000.00"), ("2026-04-03", "50000.00")), **args)
        self.assertEqual(same["line16_box"], "semiweekly")
        # Friday and Saturday fall in different periods: no $100,000 day, so the first box,
        # with Schedule B as the record because line 12 is $100,000 or more.
        split = prepare_form_941_tax_liability_2026(
            form, liabilities=days(("2026-04-03", "60000.00"), ("2026-04-04", "50000.00")), **args)
        self.assertEqual((split["line16_box"], split["record_required"]), ("de_minimis", True))
        self.assertEqual(dict(split["schedule_b"]["months"]["month_1"]),
                         {"3": "60000.00", "4": "50000.00"})

    def test_credits_do_not_hide_a_100000_day(self):
        # The $100,000 test is before nonrefundable credits: line 10 = 45,900 + 55,100 =
        # 101,000; the 2,000 line 11 credit leaves line 12 at 99,000.
        form = form_941(gross="300000.00", social_security="300000.00",
                        medicare="300000.00", fit="55100.00", credit="2000.00")
        self.assertEqual((form["lines"]["10"], form["lines"]["12"]), ("101000.00", "99000.00"))
        result = prepare_form_941_tax_liability_2026(
            form, lookback_taxes="10000.00", lookback_source_ids=("941-lookback",),
            liabilities=[{"paid_on": "2026-05-15", "amount": "99000.00",
                          "before_credits": "101000.00", "source_id": "run-may"}])
        self.assertEqual((result["line16_box"], result["became_semiweekly_on"]),
                         ("semiweekly", "2026-05-16"))

    def test_refusals(self):
        good = dict(lookback_taxes="40000.00", lookback_source_ids=("941-lookback",))
        call = prepare_form_941_tax_liability_2026
        with self.assertRaisesRegex(PayrollError, "must be equal"):
            call(self.small, liabilities=days(("2026-04-30", "7000.00")), **good)
        with self.assertRaisesRegex(PayrollError, "outside"):
            call(self.small, liabilities=days(("2026-07-01", "7590.00")), **good)
        with self.assertRaisesRegex(PayrollError, "own source"):
            call(self.small, liabilities=[
                {"paid_on": "2026-04-30", "amount": "3795.00", "source_id": "run"},
                {"paid_on": "2026-05-29", "amount": "3795.00", "source_id": "run"}], **good)
        with self.assertRaisesRegex(PayrollError, "nonnegative"):
            call(self.small, liabilities=days(("2026-04-30", "-1.00")), **good)
        with self.assertRaisesRegex(PayrollError, "before credits"):
            call(self.small, liabilities=[{"paid_on": "2026-04-30", "amount": "7590.00",
                                           "before_credits": "7000.00", "source_id": "r"}], **good)
        with self.assertRaisesRegex(PayrollError, "line 11"):
            call(self.small, liabilities=[{"paid_on": "2026-04-30", "amount": "7590.00",
                                           "before_credits": "8000.00", "source_id": "r"}], **good)
        with self.assertRaisesRegex(PayrollError, "came from"):
            call(self.small, lookback_taxes="40000.00", lookback_source_ids=(),
                 liabilities=days(("2026-04-30", "7590.00")))
        with self.assertRaisesRegex(PayrollError, "explicit"):
            call(self.small, liabilities=days(("2026-04-30", "7590.00")),
                 semiweekly_from_earlier_period="no", **good)
        tampered = dict(self.small)
        tampered["lines"] = {**self.small["lines"], "12": "1.00"}
        with self.assertRaises(PayrollError):
            call(tampered, liabilities=days(("2026-04-30", "1.00")), **good)
        result = call(self.small, liabilities=days(("2026-04-30", "7590.00")), **good)
        with self.assertRaises(TypeError):
            result["line16_months"]["month_1"] = "0.00"


if __name__ == "__main__":
    unittest.main()
