"""Prepaid expense schedules: records group prepaid, exact monthly amounts, month-end clamping."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import prepaid_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.prepaid_store import PrepaidStoreError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

INCOME = DemoEngine.INCOME


def fields(**overrides):
    base = {"description": "Synthetic insurance", "payee": "Synthetic Co", "cost": "120.00",
            "start_date": "2026-01-31", "months": "12", "expense_account_id": INCOME,
            "prepaid_account_id": "", "note": ""}
    base.update(overrides)
    return base


class PrepaidStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Prepaid")
        self.store = CompanyStore(self.path)

    def test_validation_refusals(self):
        for bad in ({"description": ""}, {"cost": "0"}, {"cost": "-5"}, {"cost": "1.234"}, {"cost": "abc"},
                    {"start_date": "2026-13-01"}, {"months": "0"}, {"months": "121"}, {"months": "1.5"},
                    {"expense_account_id": ""}):
            with self.assertRaises(PrepaidStoreError, msg=bad):
                prepaid_store.make_record(fields(**bad))

    def test_schedule_rounds_and_adds_to_exact_cost(self):
        record = prepaid_store.make_record(fields(cost="100.00", months="3", start_date="2026-01-15"))
        rows = prepaid_store.schedule(record)
        self.assertEqual([r["amount"] for r in rows], [D("33.33"), D("33.33"), D("33.34")])
        self.assertEqual(sum(r["amount"] for r in rows), D("100.00"))
        self.assertEqual(rows[-1]["remaining"], D("0.00"))
        small = prepaid_store.make_record(fields(cost="0.05", months="2", start_date="2026-01-15"))
        self.assertEqual([r["amount"] for r in prepaid_store.schedule(small)], [D("0.03"), D("0.02")])

    def test_month_end_clamping(self):
        record = prepaid_store.make_record(fields(cost="90.00", months="3", start_date="2026-01-31"))
        rows = prepaid_store.schedule(record)
        self.assertEqual([r["date"] for r in rows], ["2026-01-31", "2026-02-28", "2026-03-31"])
        leap = prepaid_store.make_record(fields(cost="60.00", months="2", start_date="2028-01-31"))
        self.assertEqual([r["date"] for r in prepaid_store.schedule(leap)], ["2028-01-31", "2028-02-29"])

    def test_as_of_schedule(self):
        record = prepaid_store.make_record(fields(cost="100.00", months="4", start_date="2026-01-31"))
        state = prepaid_store.as_of_schedule(record, "2026-02-28")
        self.assertEqual(state, {"amortized": D("50.00"), "remaining": D("50.00"), "next_date": "2026-03-31"})
        done = prepaid_store.as_of_schedule(record, "2026-12-31")
        self.assertEqual(done["remaining"], D("0.00"))
        self.assertEqual(done["next_date"], "")
        with self.assertRaises(PrepaidStoreError):
            prepaid_store.as_of_schedule(record, "bad-date")

    def test_add_update_remove_and_round_trip(self):
        saved = prepaid_store.add_prepaid(self.store, fields())
        self.assertEqual(prepaid_store.list_prepaids(self.store), (saved,))
        text = encode_records(load_state(self.store))
        self.assertEqual(decode_records(text)["prepaid"], load_state(self.store)["prepaid"])
        self.assertEqual(encode_records(decode_records(text)), text)
        updated = prepaid_store.update_prepaid(self.store, saved["prepaid_id"], fields(cost="240.00"))
        self.assertEqual(updated["cost"], D("240.00"))
        self.assertEqual(prepaid_store.list_prepaids(self.store), (updated,))
        prepaid_store.remove_prepaid(self.store, saved["prepaid_id"])
        self.assertEqual(prepaid_store.list_prepaids(self.store), ())
        with self.assertRaises(PrepaidStoreError):
            prepaid_store.remove_prepaid(self.store, "missing")
        with self.assertRaises(PrepaidStoreError):
            prepaid_store.update_prepaid(self.store, "missing", fields())

    def test_damaged_saved_data_is_refused(self):
        saved = prepaid_store.add_prepaid(self.store, fields())
        state = load_state(self.store)
        state["prepaid"][0]["cost"] = "not-money"
        self.store.save_records(encode_records(state))
        with self.assertRaises(PrepaidStoreError):
            prepaid_store.list_prepaids(self.store)
        state = load_state(self.store)
        state["prepaid"][0]["extra"] = 1
        self.store.save_records(encode_records(state))
        with self.assertRaises(PrepaidStoreError):
            prepaid_store.list_prepaids(self.store)
        self.assertEqual(saved["description"], "Synthetic insurance")


if __name__ == "__main__":
    unittest.main()
