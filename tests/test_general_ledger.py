import unittest
from decimal import Decimal as D

from aera.reports import Split, general_ledger, ReportError


def splits():
    return [
        Split("s1", "t1", "2026-01-05", "Checking", D("125.25")),
        Split("s2", "t1", "2026-01-05", "Income", D("-125.25")),
        Split("s3", "t2", "2026-01-06", "Fees", D("3.10")),
        Split("s4", "t2", "2026-01-06", "Checking", D("-3.10")),
        Split("s5", "t3", "2026-02-02", "Checking", D("10.00")),
        Split("s6", "t3", "2026-02-02", "Income", D("-10.00")),
    ]


class GeneralLedgerTests(unittest.TestCase):
    def test_running_balance_follows_date_order(self):
        gl = general_ledger(splits(), account="Checking", start="2026-01-01", end="2026-12-31", source_revision=5)
        self.assertEqual([l.running_balance for l in gl.lines], [D("125.25"), D("122.15"), D("132.15")])
        self.assertEqual(gl.closing_balance, D("132.15"))

    def test_opening_balance_comes_from_activity_before_the_period(self):
        gl = general_ledger(splits(), "Checking", "2026-02-01", "2026-02-28", 5)
        self.assertEqual(gl.opening_balance, D("122.15"))
        self.assertEqual(gl.closing_balance, D("132.15"))
        self.assertEqual([l.split_id for l in gl.lines], ["s5"])

    def test_every_line_keeps_split_and_transaction_ids(self):
        gl = general_ledger(splits(), "Checking", "2026-01-01", "2026-01-31", 5)
        self.assertEqual([(l.split_id, l.transaction_id) for l in gl.lines], [("s1", "t1"), ("s4", "t2")])

    def test_unknown_account_yields_empty_ledger_with_zero_balances(self):
        gl = general_ledger(splits(), "Nope", "2026-01-01", "2026-12-31", 5)
        self.assertEqual((gl.lines, gl.opening_balance, gl.closing_balance), ((), D("0"), D("0")))

    def test_inverted_period_is_rejected(self):
        with self.assertRaises(ReportError):
            general_ledger(splits(), "Checking", "2026-02-01", "2026-01-01", 5)


if __name__ == "__main__":
    unittest.main()
