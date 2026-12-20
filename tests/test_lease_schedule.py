import unittest
from decimal import Decimal as D

from aera.lease_schedule import LeaseScheduleError, add_months, lease_schedule


class LeaseScheduleTests(unittest.TestCase):
    def test_month_end_is_clamped(self):
        self.assertEqual(add_months("2026-01-31", 1), "2026-02-28")
        self.assertEqual(add_months("2026-01-31", 2), "2026-03-31")
        self.assertEqual(add_months("2028-02-29", 12), "2029-02-28")

    def test_plain_schedule_has_one_payment_per_month(self):
        result = lease_schedule("2026-01-31", 3, "20.00")
        self.assertEqual([(r["period"], r["date"], r["amount"]) for r in result["rows"]],
                         [(1, "2026-01-31", D("20.00")), (2, "2026-02-28", D("20.00")),
                          (3, "2026-03-31", D("20.00"))])
        self.assertEqual(result["total"], D("60.00"))
        self.assertEqual(result["end_date"], "2026-03-31")

    def test_modification_changes_payment_from_effective_date_and_can_extend_end(self):
        events = [{"kind": "modification", "effective_date": "2026-03-01",
                   "monthly_payment": "25.00", "new_end_date": "2026-05-01",
                   "source": "Signed amendment 1"}]
        result = lease_schedule("2026-01-01", 3, "20.00", events)
        self.assertEqual([(r["date"], r["amount"]) for r in result["rows"]],
                         [("2026-01-01", D("20.00")), ("2026-02-01", D("20.00")),
                          ("2026-03-01", D("25.00")), ("2026-04-01", D("25.00")),
                          ("2026-05-01", D("25.00"))])
        self.assertEqual(result["rows"][2]["source"], "Signed amendment 1")
        self.assertEqual(result["total"], D("115.00"))

    def test_termination_stops_scheduled_payments_and_includes_final_payment(self):
        events = [{"kind": "termination", "effective_date": "2026-03-15", "final_payment": "10.00",
                   "source": "Early termination letter"}]
        result = lease_schedule("2026-01-01", 5, "20.00", events)
        self.assertEqual([(r["date"], r["amount"], r["kind"]) for r in result["rows"]],
                         [("2026-01-01", D("20.00"), "scheduled"),
                          ("2026-02-01", D("20.00"), "scheduled"),
                          ("2026-03-01", D("20.00"), "scheduled"),
                          ("2026-03-15", D("10.00"), "termination")])
        self.assertEqual(result["total"], D("70.00"))

    def test_invalid_events_are_refused(self):
        bad = [
            [{"kind": "other", "effective_date": "2026-02-01", "source": "x"}],
            [{"kind": "modification", "effective_date": "2025-12-01", "monthly_payment": "10",
              "source": "x"}],
            [{"kind": "modification", "effective_date": "2026-02-01", "monthly_payment": "0",
              "source": "x"}],
            [{"kind": "modification", "effective_date": "2026-02-01", "monthly_payment": "10"}],
            [{"kind": "modification", "effective_date": "2026-02-01", "monthly_payment": "10",
              "source": "x", "extra": 1}],
            [{"kind": "termination", "effective_date": "2026-02-01", "source": "x"},
             {"kind": "modification", "effective_date": "2026-02-01", "monthly_payment": "10",
              "source": "y"}],
            [{"kind": "termination", "effective_date": "2026-07-01", "source": "x"}],
            [{"kind": "modification", "effective_date": "2026-02-01", "monthly_payment": "10",
              "new_end_date": "2026-01-15", "source": "x"}],
        ]
        for events in bad:
            with self.subTest(events=events), self.assertRaises(LeaseScheduleError):
                lease_schedule("2026-01-01", 3, "20.00", events)


if __name__ == "__main__":
    unittest.main()
