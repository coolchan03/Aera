import unittest
from decimal import Decimal as D

from aera.reports import Split, cash_flow_statement, ReportError

CASH = {"Checking", "Savings"}
CATEGORY = {"Income": "operating", "Rent": "operating", "Equipment": "investing", "Loan": "financing", "Capital": "financing"}


def splits():
    return [
        Split("s1", "t0", "2025-12-31", "Checking", D("1000.00")), Split("s2", "t0", "2025-12-31", "Capital", D("-1000.00")),
        Split("s3", "t1", "2026-01-05", "Checking", D("500.00")), Split("s4", "t1", "2026-01-05", "Income", D("-500.00")),
        Split("s5", "t2", "2026-01-10", "Rent", D("100.00")), Split("s6", "t2", "2026-01-10", "Checking", D("-100.00")),
        Split("s7", "t3", "2026-01-15", "Equipment", D("300.00")), Split("s8", "t3", "2026-01-15", "Checking", D("-300.00")),
        Split("s9", "t4", "2026-01-20", "Checking", D("200.00")), Split("s10", "t4", "2026-01-20", "Loan", D("-200.00")),
        Split("s11", "t5", "2026-01-25", "Savings", D("50.00")), Split("s12", "t5", "2026-01-25", "Checking", D("-50.00")),
    ]


def run(**kw):
    args = dict(cash_accounts=CASH, categories=CATEGORY, start="2026-01-01", end="2026-01-31", source_revision=8)
    args.update(kw)
    return cash_flow_statement(splits(), **args)


class CashFlowTests(unittest.TestCase):
    def test_activities_are_classified_by_the_other_side_of_each_cash_transaction(self):
        cf = run()
        self.assertEqual(cf.operating.amount, D("400.00"))     # +500 income, -100 rent
        self.assertEqual(cf.investing.amount, D("-300.00"))
        self.assertEqual(cf.financing.amount, D("200.00"))

    def test_opening_plus_net_change_equals_closing_cash(self):
        cf = run()
        self.assertEqual(cf.opening_cash, D("1000.00"))
        self.assertEqual(cf.net_change, D("300.00"))
        self.assertEqual(cf.closing_cash, D("1300.00"))
        self.assertEqual(cf.operating.amount + cf.investing.amount + cf.financing.amount, cf.net_change)

    def test_transfers_between_cash_accounts_do_not_change_net_cash(self):
        cf = run()
        self.assertNotIn("t5", {t for f in (cf.operating, cf.investing, cf.financing) for t in f.transaction_ids})

    def test_figures_keep_the_contributing_transaction_ids(self):
        self.assertEqual(sorted(run().operating.transaction_ids), ["t1", "t2"])

    def test_an_uncategorized_counter_account_is_rejected_not_guessed(self):
        with self.assertRaises(ReportError):
            run(categories={"Income": "operating"})

    def test_unknown_category_name_is_rejected(self):
        with self.assertRaises(ReportError):
            run(categories={**CATEGORY, "Rent": "misc"})

    def test_transactions_outside_the_period_are_excluded_from_activity_but_not_opening_cash(self):
        cf = run(start="2026-01-06", end="2026-01-31")
        self.assertEqual(cf.opening_cash, D("1500.00"))
        self.assertEqual(cf.operating.amount, D("-100.00"))

    def test_closing_cash_ties_to_the_trial_balance_cash_accounts(self):
        from aera.reports import trial_balance
        tb = trial_balance(splits(), as_of="2026-01-31", source_revision=8)
        self.assertEqual(run().closing_cash, sum((tb.balances[a].amount for a in CASH), D("0")))

    def test_default_categories_cover_equity_asset_and_liability_types(self):
        from aera.reports import default_cash_flow_categories
        types = {"Income": "INCOME", "Rent": "EXPENSE", "Equipment": "ASSET", "Loan": "LIABILITY",
                 "Capital": "EQUITY", "Card": "CREDIT", "AP": "PAYABLE", "AR": "RECEIVABLE"}
        cats = default_cash_flow_categories(types)
        self.assertEqual(cats["Capital"], "financing")
        self.assertEqual(cats["Loan"], "financing")
        self.assertEqual(cats["Equipment"], "investing")
        self.assertEqual(cats["AP"], "operating")
        self.assertEqual(cats["AR"], "operating")
        cf = cash_flow_statement(splits(), CASH, {**cats, "Income": "operating", "Rent": "operating",
                                                  "Equipment": "investing", "Loan": "financing",
                                                  "Capital": "financing"},
                                 "2026-01-01", "2026-01-31", 8)
        self.assertEqual(cf.closing_cash, D("1300.00"))

    def test_default_categories_refuse_an_unknown_account_type(self):
        from aera.reports import default_cash_flow_categories
        with self.assertRaises(ReportError):
            default_cash_flow_categories({"Mystery": "ROOT"})

    def test_report_records_revision_and_period(self):
        cf = run()
        self.assertEqual((cf.source_revision, cf.start, cf.end), (8, "2026-01-01", "2026-01-31"))


if __name__ == "__main__":
    unittest.main()
