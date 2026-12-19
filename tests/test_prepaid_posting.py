"""Opt-in ledger posting for prepaid amortization. Synthetic data only: the demo engine stands in
for the native engine. Each due row posts one balanced journal (debit expense, credit prepaid),
rows after the through date stay untouched, and a repeated call posts nothing more."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import prepaid_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.postings import read_postings
from aera.prepaid_store import PrepaidStoreError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

STOCK = DemoEngine.BANK      # prepaid asset account in the synthetic chart
EXPENSE = DemoEngine.INCOME  # expense account in the synthetic chart


def fields(**overrides):
    base = {"description": "Synthetic insurance", "payee": "Synthetic Co", "cost": "100.00",
            "start_date": "2026-01-31", "months": "3", "expense_account_id": EXPENSE,
            "prepaid_account_id": STOCK, "note": ""}
    base.update(overrides)
    return base


class PrepaidPostingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Prepaid Posting")
        self.store = CompanyStore(self.path)

    def _record(self, **overrides):
        return prepaid_store.add_prepaid(self.store, fields(**overrides))

    def _saved(self, prepaid_id):
        return next(r for r in prepaid_store.list_prepaids(self.store) if r["prepaid_id"] == prepaid_id)

    def test_posts_due_rows_balanced_and_leaves_later_rows_untouched(self):
        record = self._record()
        result = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-02-28",
                                                 service=self.service, actor="tester")
        self.assertEqual(result["posted"], 2)
        self.assertEqual(result["already_posted"], 0)
        self.assertEqual(result["total"], D("66.66"))
        self.assertEqual(len(result["command_ids"]), 2)
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 2)
        self.assertEqual([p["posted_on"] for p in postings], ["2026-01-31", "2026-02-28"])
        self.assertEqual(postings[0]["splits"], [[EXPENSE, "33.33"], [STOCK, "-33.33"]])
        self.assertEqual(postings[1]["splits"], [[EXPENSE, "33.33"], [STOCK, "-33.33"]])
        self.assertEqual(postings[0]["description"], "Prepaid: Synthetic insurance month 1 of 3")
        saved = self._saved(record["prepaid_id"])
        self.assertEqual(saved["posted"], ["2026-01-31", "2026-02-28"])
        self.assertEqual(prepaid_store.posted_amount(saved), D("66.66"))
        self.assertEqual(prepaid_store.unposted_amount(saved), D("33.34"))
        rows = prepaid_store.schedule(saved)
        self.assertEqual([row["posted"] for row in rows], [True, True, False])
        # the third row was not posted and keeps the exact remainder amount
        self.assertEqual(rows[2]["amount"], D("33.34"))

    def test_repeat_call_posts_nothing_more(self):
        record = self._record()
        first = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-31",
                                                service=self.service)
        self.assertEqual(first["posted"], 1)
        before = read_postings(self.store)
        again = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-31",
                                                service=self.service)
        self.assertEqual(again["posted"], 0)
        self.assertEqual(again["already_posted"], 1)
        self.assertEqual(again["total"], D("0.00"))
        self.assertEqual(read_postings(self.store), before)
        self.assertEqual(self._saved(record["prepaid_id"])["posted"], ["2026-01-31"])

    def test_later_date_posts_only_new_rows(self):
        record = self._record()
        prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-31", service=self.service)
        second = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-03-31",
                                                 service=self.service)
        self.assertEqual(second["posted"], 2)
        self.assertEqual(second["already_posted"], 1)
        self.assertEqual(second["total"], D("66.67"))
        postings = read_postings(self.store)
        self.assertEqual([p["posted_on"] for p in postings], ["2026-01-31", "2026-02-28", "2026-03-31"])
        self.assertEqual(postings[-1]["splits"], [[EXPENSE, "33.34"], [STOCK, "-33.34"]])
        self.assertEqual(self._saved(record["prepaid_id"])["posted"],
                         ["2026-01-31", "2026-02-28", "2026-03-31"])

    def test_nothing_due_posts_nothing(self):
        record = self._record()
        result = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-30",
                                                 service=self.service)
        self.assertEqual(result, {"posted": 0, "already_posted": 0, "total": D("0.00"), "command_ids": []})
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self._saved(record["prepaid_id"])["posted"], [])

    def test_missing_prepaid_account_refused_and_nothing_saved(self):
        record = self._record(prepaid_account_id="")
        with self.assertRaises(PrepaidStoreError) as ctx:
            prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-12-31",
                                            service=self.service)
        self.assertIn("prepaid asset account", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self._saved(record["prepaid_id"])["posted"], [])

    def test_missing_service_refused_and_nothing_saved(self):
        record = self._record()
        with self.assertRaises(PrepaidStoreError) as ctx:
            prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-12-31", service=None)
        self.assertIn("No ledger engine", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self._saved(record["prepaid_id"])["posted"], [])

    def test_unknown_record_and_bad_date_refused(self):
        record = self._record()
        with self.assertRaises(PrepaidStoreError):
            prepaid_store.post_amortization(self.store, "missing", "2026-12-31", service=self.service)
        with self.assertRaises(PrepaidStoreError):
            prepaid_store.post_amortization(self.store, record["prepaid_id"], "not-a-date",
                                            service=self.service)
        self.assertEqual(read_postings(self.store), [])

    def test_refusal_part_way_saves_rows_already_posted(self):
        record = self._record()

        class StopOnSecond:
            def __init__(self, inner):
                self.inner = inner
                self.calls = 0

            def post(self, path, command, **kwargs):
                self.calls += 1
                if self.calls == 2:
                    raise ValueError("engine refused the second entry")
                return self.inner.post(path, command, **kwargs)

        service = StopOnSecond(self.service)
        with self.assertRaises(PrepaidStoreError) as ctx:
            prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-03-31", service=service)
        self.assertIn("engine refused the second entry", str(ctx.exception))
        saved = self._saved(record["prepaid_id"])
        self.assertEqual(saved["posted"], ["2026-01-31"])
        self.assertEqual([p["posted_on"] for p in read_postings(self.store)], ["2026-01-31"])
        # a retry with a working service posts the rest and does not duplicate the first
        retry = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-03-31",
                                                service=self.service)
        self.assertEqual(retry["posted"], 2)
        self.assertEqual(retry["already_posted"], 1)
        self.assertEqual([p["posted_on"] for p in read_postings(self.store)],
                         ["2026-01-31", "2026-02-28", "2026-03-31"])

    def test_posted_record_cannot_be_edited_or_removed(self):
        record = self._record()
        prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-31", service=self.service)
        with self.assertRaises(PrepaidStoreError) as ctx:
            prepaid_store.update_prepaid(self.store, record["prepaid_id"], fields(cost="200.00"))
        self.assertIn("posted entries", str(ctx.exception))
        with self.assertRaises(PrepaidStoreError) as ctx:
            prepaid_store.remove_prepaid(self.store, record["prepaid_id"])
        self.assertIn("posted entries", str(ctx.exception))
        self.assertEqual(self._saved(record["prepaid_id"])["cost"], D("100.00"))

    def test_old_saved_record_without_posted_field_loads_and_round_trips(self):
        record = self._record()
        state = load_state(self.store)
        old_item = dict(state["prepaid"][0])
        old_item.pop("posted")  # shape saved before posting existed
        self.store.save_records(encode_records({"prepaid": [old_item]}))
        loaded = prepaid_store.list_prepaids(self.store)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["prepaid_id"], record["prepaid_id"])
        self.assertEqual(loaded[0]["posted"], [])
        self.assertEqual(loaded[0]["cost"], D("100.00"))
        result = prepaid_store.post_amortization(self.store, record["prepaid_id"], "2026-01-31",
                                                 service=self.service)
        self.assertEqual(result["posted"], 1)
        text = encode_records(load_state(self.store))
        self.assertIn('"posted":["2026-01-31"]', text)
        self.assertEqual(encode_records(decode_records(text)), text)
        self.assertEqual(prepaid_store.list_prepaids(self.store)[0]["posted"], ["2026-01-31"])

    def test_damaged_posted_field_is_refused(self):
        self._record()
        state = load_state(self.store)
        state["prepaid"][0]["posted"] = ["not-a-date"]
        with self.assertRaises(PrepaidStoreError):
            prepaid_store._decode(state["prepaid"])
        state["prepaid"][0]["posted"] = "2026-01-31"
        with self.assertRaises(PrepaidStoreError):
            prepaid_store._decode(state["prepaid"])


if __name__ == "__main__":
    unittest.main()
