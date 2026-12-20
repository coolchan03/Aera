"""Accrual schedules and posted-prepaid schedule changes/reversals (controlled test double)."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import accrual_store, prepaid_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.postings import read_postings
from aera.schedules import ScheduleError, accrual_schedule, accrual_tie_out, prepaid_schedule
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

ASSET = DemoEngine.BANK
EXPENSE = DemoEngine.INCOME


def prepaid_fields(**overrides):
    fields = {"description": "Synthetic insurance", "payee": "Synthetic Co", "cost": "100.00",
              "start_date": "2026-01-31", "months": "3", "expense_account_id": EXPENSE,
              "prepaid_account_id": ASSET, "note": ""}
    fields.update(overrides)
    return fields


def accrual_fields(**overrides):
    fields = {"description": "Synthetic accrued power", "amount": "90.00", "start_period": "2026-01",
              "months": "3", "expense_account_id": EXPENSE, "liability_account_id": ASSET}
    fields.update(overrides)
    return fields


class PrepaidChangeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Prepaid Change")
        self.store = CompanyStore(self.path)

    def test_revise_after_posting_reverses_then_updates_and_reposts(self):
        record = prepaid_store.add_prepaid(self.store, prepaid_fields())
        first = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-31",
                                                 service=self.service)
        self.assertEqual(first["posted"], 1)
        revised = prepaid_store.revise_prepaid(
            self.store, record["prepaid_id"], prepaid_fields(cost="120.00", months="3"),
            service=self.service, actor="accountant", reason="Correct premium")
        self.assertEqual(revised["cost"], D("120.00"))
        self.assertEqual(revised["posted"], [])
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 2)
        self.assertEqual(postings[0]["splits"], [[EXPENSE, "33.33"], [ASSET, "-33.33"]])
        self.assertEqual(postings[1]["splits"], [[ASSET, "33.33"], [EXPENSE, "-33.33"]])
        self.assertIn("Correct premium", postings[1]["description"])
        raw = load_state(self.store)["control_records"]
        self.assertEqual(raw["prepaid_reversals"][-1]["prepaid_id"], record["prepaid_id"])
        self.assertEqual(raw["prepaid_revisions"][-1]["reason"], "Correct premium")
        second = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-02-28",
                                                  service=self.service)
        self.assertEqual(second["posted"], 2)
        self.assertEqual(second["total"], D("80.00"))
        self.assertEqual([p["splits"] for p in read_postings(self.store)[2:]],
                         [[[EXPENSE, "40.00"], [ASSET, "-40.00"]]] * 2)

    def test_reversal_retry_and_revision_validation_save_nothing_on_refusal(self):
        record = prepaid_store.add_prepaid(self.store, prepaid_fields())
        prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-02-28",
                                         service=self.service)
        reversed_result = prepaid_store.reverse_posted_amortization(
            self.store, record["prepaid_id"], service=self.service, actor="accountant",
            reversal_date="2026-03-05", reason="Correct schedule")
        self.assertEqual((reversed_result["reversed"], reversed_result["total"]), (2, D("66.66")))
        again = prepaid_store.reverse_posted_amortization(
            self.store, record["prepaid_id"], service=self.service)
        self.assertEqual(again["reversed"], 0)
        with self.assertRaises(prepaid_store.PrepaidStoreError):
            prepaid_store.revise_prepaid(self.store, record["prepaid_id"],
                                         prepaid_fields(cost="0.00"), service=self.service,
                                         actor="accountant", reason="bad")
        with self.assertRaises(prepaid_store.PrepaidStoreError):
            prepaid_store.revise_prepaid(self.store, record["prepaid_id"],
                                         prepaid_fields(cost="50.00"), service=self.service,
                                         actor="accountant", reason="")

    def test_reverse_without_service_or_unknown_record_refused(self):
        record = prepaid_store.add_prepaid(self.store, prepaid_fields())
        prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-31",
                                         service=self.service)
        before = len(read_postings(self.store))
        with self.assertRaises(prepaid_store.PrepaidStoreError):
            prepaid_store.reverse_posted_amortization(self.store, record["prepaid_id"], service=None)
        with self.assertRaises(prepaid_store.PrepaidStoreError):
            prepaid_store.reverse_posted_amortization(self.store, "missing", service=self.service)
        self.assertEqual(len(read_postings(self.store)), before)


class AccrualScheduleTests(unittest.TestCase):
    def test_pure_schedule_rounding_and_tie_out(self):
        rows = accrual_schedule("100.00", "2026-01", 3)
        self.assertEqual([r.amount for r in rows], [D("33.33"), D("33.33"), D("33.34")])
        self.assertEqual(sum(r.amount for r in rows), D("100.00"))
        self.assertEqual(accrual_schedule("100.00", "2026-01", 3), prepaid_schedule("100.00", "2026-01", 3))
        tie = accrual_tie_out("100.00", rows, {"2026-01", "2026-02"})
        self.assertEqual(tie, {"opening": D("0.00"), "additions": D("100.00"),
                               "released": D("66.66"), "closing": D("33.34")})
        with self.assertRaises(ScheduleError):
            accrual_tie_out("100.00", rows, {"2026-05"})

    def test_add_post_addition_releases_reverse_and_tie_out(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Synthetic.aera"
            service = CompanyService(DemoEngine())
            service.create(path, name="Synthetic Accrual")
            store = CompanyStore(path)
            record = accrual_store.add_accrual(store, accrual_fields())
            with self.assertRaises(accrual_store.AccrualStoreError):
                accrual_store.post_accrual(store, record["accrual_id"], "2026-02",
                                           service=service)
            self.assertEqual(read_postings(store), [])
            addition = accrual_store.post_addition(store, record["accrual_id"], service=service)
            self.assertEqual(accrual_store.post_addition(store, record["accrual_id"],
                                                         service=service), addition)
            posted = accrual_store.post_accrual(store, record["accrual_id"], "2026-02",
                                                service=service)
            self.assertEqual((posted["posted"], posted["total"]), (2, D("60.00")))
            self.assertEqual(posted["periods"], ["2026-01", "2026-02"])
            repeated = accrual_store.post_accrual(store, record["accrual_id"], "2026-02",
                                                  service=service)
            self.assertEqual((repeated["posted"], repeated["already_posted"]), (0, 2))
            self.assertEqual(accrual_store.tie_out(store, record["accrual_id"]),
                             {"opening": D("0.00"), "additions": D("90.00"),
                              "released": D("60.00"), "closing": D("30.00")})
            postings = read_postings(store)
            self.assertEqual(len(postings), 3)
            self.assertEqual(postings[0]["splits"], [[EXPENSE, "90.00"], [ASSET, "-90.00"]])
            self.assertEqual(postings[1]["posted_on"], "2026-01-31")
            self.assertEqual(postings[1]["splits"], [[ASSET, "30.00"], [EXPENSE, "-30.00"]])
            reversed_result = accrual_store.reverse_posted_accrual(
                store, record["accrual_id"], service=service, actor="accountant",
                reversal_date="2026-03-05", reason="Correct accrual")
            self.assertEqual((reversed_result["reversed"], reversed_result["total"]),
                             (2, D("60.00")))
            self.assertEqual(accrual_store.tie_out(store, record["accrual_id"]),
                             {"opening": D("0.00"), "additions": D("90.00"),
                              "released": D("0.00"), "closing": D("90.00")})
            again = accrual_store.reverse_posted_accrual(store, record["accrual_id"], service=service)
            self.assertEqual(again["reversed"], 0)
            self.assertEqual(len(read_postings(store)), 5)


if __name__ == "__main__":
    unittest.main()
