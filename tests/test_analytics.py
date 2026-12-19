"""Analytics over saved postings and open receivables/payables: pure functions."""
import unittest
from decimal import Decimal as D

from aera.analytics import (AnalyticsError, analytics_snapshot, period_bounds, period_summary)
from aera.ar_ap import ReceivablesBook
from aera.dashboard import postings_to_splits

BANK, INCOME, RENT, RENT2, ZERO = "bank", "income", "rent", "rent2", "zero"
TYPES = {BANK: "ASSET", INCOME: "INCOME", RENT: "EXPENSE", RENT2: "EXPENSE", ZERO: "EXPENSE"}


def posting(cid, day, splits):
    return {"command_id": cid, "posted_on": day, "description": cid,
            "splits": [[account, str(value)] for account, value in splits]}


def splits_of(*postings):
    return postings_to_splits(list(postings))


class SnapshotTests(unittest.TestCase):
    def test_empty_ledger_has_no_data_and_no_invented_figures(self):
        snap = analytics_snapshot([], {}, "2026-03-15")
        self.assertFalse(snap["has_data"])
        self.assertEqual(len(snap["revenue_trend"]), 12)
        self.assertEqual(snap["revenue_trend"][0]["month"], "2025-04")
        self.assertEqual(snap["revenue_trend"][-1]["month"], "2026-03")
        self.assertTrue(all(row["income"] == D("0") and row["expenses"] == D("0") and row["net"] == D("0")
                            for row in snap["revenue_trend"]))
        self.assertEqual(snap["expenses_by_category"], [])
        self.assertEqual(snap["ar_aging"], [])
        self.assertEqual(snap["ap_aging"], [])
        self.assertIsNone(snap["cash_forecast"])

    def test_bad_inputs_are_refused(self):
        for months in (0, 61, "12", True):
            with self.assertRaises(AnalyticsError):
                analytics_snapshot([], {}, "2026-03-15", months=months)
        with self.assertRaises(AnalyticsError):
            analytics_snapshot([], {}, "03/15/2026")
        with self.assertRaises(AnalyticsError):
            period_bounds("last_week", "2026-03-15")
        with self.assertRaises(AnalyticsError):
            period_summary([], {}, "last_week", "2026-03-15")

    def test_unclassified_account_is_refused_not_guessed(self):
        splits = splits_of(posting("c1", "2026-03-01", [("bank", "1.00"), ("mystery", "-1.00")]))
        with self.assertRaises(AnalyticsError) as caught:
            analytics_snapshot(splits, {BANK: "ASSET"}, "2026-03-31")
        self.assertIn("mystery", str(caught.exception))

    def test_revenue_trend_months_order_signs_and_as_of_cutoff(self):
        splits = splits_of(
            posting("c1", "2026-01-10", [(BANK, "100.00"), (INCOME, "-100.00")]),
            posting("c2", "2026-01-15", [(RENT, "20.00"), (BANK, "-20.00")]),
            posting("c3", "2026-03-02", [(BANK, "50.00"), (INCOME, "-50.00")]),
            posting("c4", "2026-03-20", [(BANK, "7.00"), (INCOME, "-7.00")]),  # after as_of
        )
        snap = analytics_snapshot(splits, TYPES, "2026-03-15", months=3)
        self.assertTrue(snap["has_data"])
        self.assertEqual([row["month"] for row in snap["revenue_trend"]], ["2026-01", "2026-02", "2026-03"])
        jan, feb, mar = snap["revenue_trend"]
        self.assertEqual((jan["income"], jan["expenses"], jan["net"]), (D("100.00"), D("20.00"), D("80.00")))
        self.assertEqual((feb["income"], feb["expenses"], feb["net"]), (D("0"), D("0"), D("0")))
        self.assertEqual((mar["income"], mar["expenses"], mar["net"]), (D("50.00"), D("0"), D("50.00")))

    def test_expenses_by_category_sorted_nonzero_and_current_year_only(self):
        splits = splits_of(
            posting("c1", "2026-01-05", [(RENT, "30.00"), (BANK, "-30.00")]),
            posting("c2", "2026-02-05", [(RENT2, "50.00"), (BANK, "-50.00")]),
            posting("c3", "2026-02-06", [(ZERO, "10.00"), (ZERO, "-10.00")]),
            posting("c4", "2025-12-31", [(RENT, "99.00"), (BANK, "-99.00")]),
        )
        snap = analytics_snapshot(splits, TYPES, "2026-03-15")
        self.assertEqual(snap["expenses_by_category"],
                         [{"account": RENT2, "amount": D("50.00")}, {"account": RENT, "amount": D("30.00")}])

    def test_aging_buckets_and_open_totals_from_saved_book(self):
        book = ReceivablesBook()
        book.create("AR", "INV-1", "custA", D("100.00"), "2026-03-01")
        book.pay("INV-1", "P1", D("30.00"), "2026-03-02")  # open 70, age 45 at as_of
        book.create("AR", "INV-2", "custA", D("40.00"), "2026-04-15")  # age 0 = current
        book.create("AR", "INV-3", "custB", D("25.00"), "2025-12-01")  # age 135 = over 90
        book.create("AR", "INV-4", "custC", D("10.00"), "2026-04-10")
        book.pay("INV-4", "P2", D("10.00"), "2026-04-11")  # fully paid: not listed
        book.create("AP", "BILL-1", "vendA", D("60.00"), "2026-02-20")  # age 54 = 31-60
        snap = analytics_snapshot([], {}, "2026-04-15", receivables_book=book)
        self.assertTrue(snap["has_data"])
        self.assertEqual([row["party"] for row in snap["ar_aging"]], ["custA", "custB"])
        cust_a, cust_b = snap["ar_aging"]
        self.assertEqual(cust_a, {"party": "custA", "total": D("110.00"), "current": D("40.00"),
                                  "days_1_30": D("0"), "days_31_60": D("70.00"),
                                  "days_61_90": D("0"), "over_90": D("0")})
        self.assertEqual((cust_b["current"], cust_b["over_90"], cust_b["total"]),
                         (D("0"), D("25.00"), D("25.00")))
        self.assertEqual(snap["ap_aging"], [{"party": "vendA", "total": D("60.00"), "current": D("0"),
                                             "days_1_30": D("0"), "days_31_60": D("60.00"),
                                             "days_61_90": D("0"), "over_90": D("0")}])
        self.assertEqual(snap["cash_forecast"], {"ar_open": D("135.00"), "ap_open": D("60.00")})

    def test_book_with_nothing_open_is_not_data(self):
        book = ReceivablesBook()
        book.create("AR", "INV-1", "custA", D("10.00"), "2026-03-01")
        book.pay("INV-1", "P1", D("10.00"), "2026-03-02")
        snap = analytics_snapshot([], {}, "2026-04-15", receivables_book=book)
        self.assertFalse(snap["has_data"])
        self.assertEqual(snap["ar_aging"], [])
        self.assertEqual(snap["cash_forecast"], {"ar_open": D("0"), "ap_open": D("0")})


class PeriodTests(unittest.TestCase):
    def test_period_bounds(self):
        self.assertEqual(period_bounds("last_12_months", "2026-03-15"), ("2025-04-01", "2026-03-15"))
        self.assertEqual(period_bounds("this_year", "2026-03-15"), ("2026-01-01", "2026-03-15"))
        self.assertEqual(period_bounds("this_quarter", "2026-03-15"), ("2026-01-01", "2026-03-15"))
        self.assertEqual(period_bounds("this_quarter", "2026-05-20"), ("2026-04-01", "2026-05-20"))
        self.assertEqual(period_bounds("this_quarter", "2026-12-31"), ("2026-10-01", "2026-12-31"))

    def test_period_summary_totals(self):
        splits = splits_of(
            posting("c1", "2026-01-10", [(BANK, "100.00"), (INCOME, "-100.00")]),
            posting("c2", "2026-01-15", [(RENT, "20.00"), (BANK, "-20.00")]),
            posting("c3", "2026-03-02", [(BANK, "50.00"), (INCOME, "-50.00")]),
            posting("c4", "2025-12-20", [(BANK, "9.00"), (INCOME, "-9.00")]),
        )
        summary = period_summary(splits, TYPES, "this_year", "2026-03-15")
        self.assertEqual(summary, {"period": "this_year", "start": "2026-01-01", "end": "2026-03-15",
                                   "income": D("150.00"), "expenses": D("20.00"), "net": D("130.00")})
        twelve = period_summary(splits, TYPES, "last_12_months", "2026-03-15")
        self.assertEqual((twelve["income"], twelve["expenses"], twelve["net"]),
                         (D("159.00"), D("20.00"), D("139.00")))


if __name__ == "__main__":
    unittest.main()
