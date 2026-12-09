import unittest
from datetime import date

from aera.nonprofit import FundAccountingBook, NonprofitError


class NonprofitTests(unittest.TestCase):
    def test_restricted_gifts_require_matching_purpose_and_cannot_be_overspent(self):
        book = FundAccountingBook()
        book.define_fund("scholarship", "Scholarship fund", "student scholarships", "fund-policy-1")
        book.record_gift("gift-1", "donor-1", "scholarship", "500.00", date(2026, 1, 2),
                         "gift-source-1")
        with self.assertRaises(NonprofitError):
            book.record_expense("expense-wrong", "scholarship", "100.00", date(2026, 1, 3),
                                "expense-source-wrong", function="program", purpose="building repairs")
        with self.assertRaises(NonprofitError):
            book.record_expense("expense-over", "scholarship", "501.00", date(2026, 1, 3),
                                "expense-source-over", function="program",
                                purpose="student scholarships")
        expense = book.record_expense("expense-1", "scholarship", "200.00", date(2026, 1, 3),
                                      "expense-source-1", function="program",
                                      purpose="student scholarships")
        self.assertEqual(expense["fund_balance"], "300.00")

    def test_donor_statement_separates_cash_and_in_kind_and_retains_acknowledgments(self):
        book = FundAccountingBook()
        book.define_fund("general", "General fund", None, "fund-policy-1")
        book.record_gift("gift-cash", "donor-1", "general", "250.00", date(2026, 3, 1),
                         "cash-source", kind="cash")
        book.record_gift("gift-kind", "donor-1", "general", "75.00", date(2026, 4, 1),
                         "inkind-source", kind="in_kind")
        book.acknowledge_gift("gift-cash", "ack-1", date(2026, 3, 2))

        statement = book.donor_statement("donor-1", date(2026, 1, 1), date(2026, 12, 31))

        self.assertEqual(statement["cash_total"], "250.00")
        self.assertEqual(statement["in_kind_total"], "75.00")
        self.assertEqual(statement["gift_total"], "325.00")
        self.assertEqual(statement["unacknowledged_gift_ids"], ("gift-kind",))
        self.assertEqual(statement["source_ids"], ("cash-source", "inkind-source"))

    def test_future_gifts_cannot_fund_an_earlier_expense(self):
        book = FundAccountingBook()
        book.define_fund("general", "General fund", None, "fund-policy-1")
        book.record_gift("gift-1", "donor-1", "general", "100.00", date(2026, 2, 2),
                         "gift-source-1")
        with self.assertRaises(NonprofitError):
            book.record_expense("expense-1", "general", "50.00", date(2026, 2, 1),
                                "expense-source-1", function="program", purpose="community meals")
    def test_functional_expense_summary_groups_by_function_and_fund(self):
        book = FundAccountingBook()
        book.define_fund("general", "General fund", None, "fund-policy-1")
        book.record_gift("gift-1", "donor-1", "general", "500.00", date(2026, 1, 1),
                         "gift-source-1")
        book.record_expense("expense-program", "general", "80.00", date(2026, 1, 5),
                            "expense-program-source", function="program", purpose="community meals")
        book.record_expense("expense-admin", "general", "20.00", date(2026, 1, 6),
                            "expense-admin-source", function="administration", purpose="accounting")

        report = book.functional_expense_summary(date(2026, 1, 1), date(2026, 1, 31))

        self.assertEqual(report["by_function"], {
            "administration": "20.00", "fundraising": "0", "program": "80.00"})
        self.assertEqual(report["by_fund"]["general"]["program"], "80.00")
        self.assertEqual(report["source_ids"], ("expense-admin-source", "expense-program-source"))
    def test_pledges_are_separate_from_gifts_until_sourced_receipts_arrive(self):
        book = FundAccountingBook()
        book.define_fund("scholarship", "Scholarship fund", "student scholarships", "fund-policy-1")
        book.record_pledge("pledge-1", "donor-1", "scholarship", "500.00",
                           date(2026, 1, 2), date(2026, 6, 30), "pledge-source-1")
        self.assertEqual(book.fund_balance("scholarship"), "0")
        self.assertEqual(book.apply_pledge_receipt("pledge-1", "gift-1", "200.00",
                                                   date(2026, 2, 1), "receipt-source-1"), "300.00")
        self.assertEqual(book.apply_pledge_receipt("pledge-1", "gift-1", "200.00",
                                                   date(2026, 2, 1), "receipt-source-1"), "300.00")
        self.assertEqual(book.fund_balance("scholarship"), "200.00")
        statement = book.donor_statement("donor-1", date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(statement["gift_total"], "200.00")
        self.assertEqual(statement["gifts"][0]["pledge_id"], "pledge-1")

    def test_pledge_receipts_cannot_exceed_balance_or_precede_the_promise(self):
        book = FundAccountingBook()
        book.define_fund("general", "General fund", None, "fund-policy-1")
        book.record_pledge("pledge-1", "donor-1", "general", "100.00",
                           date(2026, 2, 1), date(2026, 8, 1), "pledge-source-1")
        with self.assertRaises(NonprofitError):
            book.apply_pledge_receipt("pledge-1", "gift-early", "10.00", date(2026, 1, 31),
                                      "receipt-early")
        with self.assertRaises(NonprofitError):
            book.apply_pledge_receipt("pledge-1", "gift-over", "101.00", date(2026, 2, 2),
                                      "receipt-over")
    def test_grant_award_tracks_eligible_expenses_and_enforces_its_limit(self):
        book = FundAccountingBook()
        book.define_fund("program", "Program fund", "community meals", "fund-source")
        book.record_gift("gift-1", "donor-1", "program", "500.00", date(2026, 1, 1), "gift-source")
        book.record_grant("grant-1", "program", "County meals grant", "300.00",
                          date(2026, 1, 1), date(2026, 12, 31), "grant-source")
        book.record_expense("expense-1", "program", "200.00", date(2026, 2, 1), "expense-source",
                            function="program", purpose="community meals", grant_id="grant-1")
        summary = book.grant_summary("grant-1", as_of=date(2026, 2, 28))
        self.assertEqual(summary["spent"], "200.00")
        self.assertEqual(summary["remaining"], "100.00")
        self.assertEqual(summary["expense_source_ids"], ("expense-source",))
        with self.assertRaises(NonprofitError):
            book.record_expense("expense-over", "program", "101.00", date(2026, 2, 2), "expense-over-source",
                                function="program", purpose="community meals", grant_id="grant-1")

    def test_grant_expense_must_match_fund_and_award_period(self):
        book = FundAccountingBook()
        book.define_fund("program", "Program fund", None, "fund-source")
        book.record_gift("gift-1", "donor-1", "program", "500.00", date(2026, 1, 1), "gift-source")
        book.record_grant("grant-1", "program", "County grant", "300.00",
                          date(2026, 2, 1), date(2026, 12, 31), "grant-source")
        with self.assertRaises(NonprofitError):
            book.record_expense("expense-1", "program", "50.00", date(2026, 1, 31), "expense-source",
                                function="program", purpose="community meals", grant_id="grant-1")
    def test_in_kind_asset_use_tracks_functional_cost_without_increasing_cash(self):
        book = FundAccountingBook()
        book.define_fund("general", "General fund", None, "fund-source")
        book.record_gift("gift-kind", "donor-1", "general", "200.00", date(2026, 2, 1),
                         "inkind-source", kind="in_kind")
        self.assertEqual(book.fund_balance("general"), "0")
        self.assertEqual(book.record_in_kind_use("use-1", "gift-kind", "75.00", date(2026, 2, 5),
                                                 "use-source", function="program", purpose="community meals"),
                         "125.00")
        summary = book.functional_expense_summary(date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual(summary["by_function"]["program"], "75.00")
        self.assertEqual(summary["source_ids"], ("use-source",))
        with self.assertRaises(NonprofitError):
            book.record_in_kind_use("use-over", "gift-kind", "126.00", date(2026, 2, 6),
                                    "use-over-source", function="program", purpose="community meals")
