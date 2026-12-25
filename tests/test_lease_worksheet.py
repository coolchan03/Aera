"""Lease screen support: recorded payment source links and the book-versus-cash-rent worksheet."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera.lease_accounting import LeaseAccounting, book_tax_worksheet


def office(**changes):
    terms = {"lease_id": "office", "policy": "asc842_operating", "commencement": date(2026, 1, 1),
             "payments": ("1000.00",) * 12, "timing": "arrears", "annual_rate_percent": "6",
             "source_id": "lease-agreement", "approved_by": "Alex"}
    terms.update(changes)
    return LeaseAccounting(**terms)


class PaymentsMadeTests(unittest.TestCase):
    def test_payments_made_lists_the_bank_source_and_dates(self):
        lease = office()
        lease.record_payment(1, paid_on=date(2026, 1, 31), amount="1000.00", source_id="bank-42")
        (paid,) = lease.payments_made()
        self.assertEqual((paid["period"], paid["paid_on"], paid["due_date"], paid["amount"], paid["source_id"]),
                         (1, "2026-01-31", "2026-01-31", "1000.00", "bank-42"))

    def test_payments_made_survive_a_save_and_reopen(self):
        lease = office()
        lease.record_payment(2, paid_on=date(2026, 3, 2), amount="1000.00", source_id="bank-9")
        again = LeaseAccounting.from_payload(lease.to_payload())
        self.assertEqual(again.payments_made(), lease.payments_made())


class BookTaxWorksheetTests(unittest.TestCase):
    def test_level_monthly_rent_equals_book_cost(self):
        lease = office()
        rows = book_tax_worksheet(lease)
        self.assertEqual(len(rows), 12)
        self.assertEqual({(r["book_cost"], r["cash_rent"], r["difference"]) for r in rows},
                         {("1000.00", "1000.00", "0.00")})
        self.assertEqual(rows[-1]["cumulative_difference"], "0.00")

    def test_varying_rent_shows_a_timing_difference_that_reverses(self):
        # 500 then 1,500 each month: straight-line book cost is 12,000 / 12 = 1,000 a month.
        lease = office(payments=("500.00", "1500.00") * 6)
        rows = book_tax_worksheet(lease)
        self.assertEqual(rows[0]["book_cost"], "1000.00")
        # Difference is book cost minus cash rent.
        self.assertEqual((rows[0]["difference"], rows[0]["cumulative_difference"]), ("500.00", "500.00"))
        self.assertEqual((rows[1]["difference"], rows[1]["cumulative_difference"]), ("-500.00", "0.00"))
        self.assertEqual(sum(D(r["book_cost"]) for r in rows), D(lease.schedule()["total_cost"]))
        self.assertEqual(sum(D(r["cash_rent"]) for r in rows), D(lease.schedule()["total_payments"]))

    def test_short_term_rent_and_book_cost_are_the_same(self):
        lease = office(policy="short_term_straight_line", payments=("500.00",) * 6, annual_rate_percent=None)
        rows = book_tax_worksheet(lease)
        self.assertEqual({r["difference"] for r in rows}, {"0.00"})

    def test_modification_remeasures_the_worksheet(self):
        lease = office()
        lease.modify(effective_period=6, payments=("1200.00",) * 6, annual_rate_percent="12",
                     source_id="amend-1", reason="Bigger floor", approved_by="Alex")
        rows = book_tax_worksheet(lease)
        self.assertEqual(len(rows), 12)
        self.assertEqual([r["cash_rent"] for r in rows[6:]], ["1200.00"] * 6)
        self.assertEqual(sum(D(r["book_cost"]) for r in rows), D(lease.schedule()["total_cost"]))

    def test_termination_stops_the_worksheet_and_replay_matches(self):
        lease = office()
        lease.terminate(after_period=6, penalty="500.00", source_id="letter", reason="Moved")
        rows = book_tax_worksheet(lease)
        self.assertEqual(len(rows), 6)
        again = LeaseAccounting.from_payload(lease.to_payload())
        self.assertEqual(book_tax_worksheet(again), rows)


if __name__ == "__main__":
    unittest.main()
