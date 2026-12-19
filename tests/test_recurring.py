"""Recurring (memorized) transaction templates: validation, storage, dates and posting one occurrence.
Synthetic data only. Posting uses the demo test engine through the common posting boundary."""
import tempfile
import unittest
from pathlib import Path

from aera import recurring
from aera.company import CompanyService
from aera.company_records import load_state
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.recurring import RecurringError
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
UNKNOWN = "f" * 32
ACTOR = "aera-desktop-recurring"


class NoService:
    """A service that refuses every call, to prove a refusal leaves the template unchanged."""

    def post(self, *args, **kwargs):
        raise ValueError("synthetic refusal")


def fields(**changes):
    data = {"name": "Synthetic rent", "description": "Synthetic monthly rent",
            "lines": [[BANK, "-100.00"], [INCOME, "100.00"]], "frequency": "monthly",
            "next_date": "2026-01-31", "paused": False}
    data.update(changes)
    return data


class RecurringBase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Recurring")
        self.store = CompanyStore(self.path)


class ValidationTests(RecurringBase):
    def test_create_saves_normalized_template_in_order(self):
        one = recurring.create_template(self.store, fields())
        second = recurring.create_template(self.store, fields(name="Synthetic insurance", next_date="2026-02-01",
                                                              frequency="quarterly"))
        saved = recurring.list_templates(self.store)
        self.assertEqual([t["template_id"] for t in saved], [one["template_id"], second["template_id"]])
        self.assertEqual(saved[0]["lines"], [[BANK, "-100.00"], [INCOME, "100.00"]])
        self.assertEqual(saved[0]["last_entered"], "")
        self.assertFalse(saved[0]["paused"])
        self.assertTrue(one["template_id"].strip())

    def test_refusals_save_nothing(self):
        cases = [
            fields(name=""),
            fields(name="x" * 121),
            fields(description="   "),
            fields(frequency="daily"),
            fields(next_date="2026-02-30"),
            fields(next_date="31-01-2026"),
            fields(paused="yes"),
            fields(lines=[]),
            fields(lines="not a list"),
            fields(lines=[[BANK, "10.00"]]),                 # unbalanced
            fields(lines=[[BANK, "0.00"], [INCOME, "0.00"]]),
            fields(lines=[[BANK, "-10.001"], [INCOME, "10.001"]]),
            fields(lines=[[BANK, "abc"], [INCOME, "0"]]),
            fields(lines=[[BANK, True], [INCOME, "-1"]]),
            fields(lines=[[BANK, "-10.00", "extra"], [INCOME, "10.00"]]),
            fields(lines=[[BANK, "-10.00"], [INCOME, "10.00"]] * 26),   # 52 lines
            fields(lines=[[UNKNOWN, "-10.00"], [INCOME, "10.00"]]),     # valid, unknown account refused at post
        ]
        for index, bad in enumerate(cases):
            with self.subTest(case=index):
                if bad is cases[-1]:
                    continue  # unknown accounts are refused by the engine, not on save
                with self.assertRaises(RecurringError):
                    recurring.create_template(self.store, bad)
        self.assertEqual(recurring.list_templates(self.store), [])

    def test_update_keeps_last_entered_and_delete_refuses_missing(self):
        saved = recurring.create_template(self.store, fields())
        recurring.enter_now(self.store, self.service, saved["template_id"], actor=ACTOR)
        updated = recurring.update_template(self.store, saved["template_id"],
                                            fields(name="Synthetic rent v2", next_date="2026-03-01", paused=True))
        self.assertEqual(updated["name"], "Synthetic rent v2")
        self.assertEqual(updated["next_date"], "2026-03-01")
        self.assertEqual(updated["last_entered"], "2026-01-31")
        self.assertTrue(updated["paused"])
        with self.assertRaises(RecurringError):
            recurring.update_template(self.store, "missing", fields())
        kept = recurring.delete_template(self.store, saved["template_id"])
        self.assertEqual(kept, [])
        with self.assertRaises(RecurringError):
            recurring.delete_template(self.store, saved["template_id"])

    def test_due_templates_skip_paused_and_future_and_sort_by_date(self):
        recurring.create_template(self.store, fields(name="Later", next_date="2026-01-20"))
        recurring.create_template(self.store, fields(name="Earlier", next_date="2026-01-15"))
        recurring.create_template(self.store, fields(name="Paused", next_date="2026-01-01", paused=True))
        recurring.create_template(self.store, fields(name="Future", next_date="2026-03-01"))
        due = recurring.due_templates(self.store, "2026-01-31")
        self.assertEqual([t["name"] for t in due], ["Earlier", "Later"])

    def test_set_paused_toggles_and_validates(self):
        saved = recurring.create_template(self.store, fields())
        self.assertTrue(recurring.set_paused(self.store, saved["template_id"], True)["paused"])
        self.assertTrue(recurring.list_templates(self.store)[0]["paused"])
        self.assertFalse(recurring.set_paused(self.store, saved["template_id"], False)["paused"])
        with self.assertRaises(RecurringError):
            recurring.set_paused(self.store, saved["template_id"], "yes")
        with self.assertRaises(RecurringError):
            recurring.set_paused(self.store, "missing", True)


class DateTests(unittest.TestCase):
    def test_advance_date(self):
        self.assertEqual(recurring.advance_date("2026-01-31", "weekly"), "2026-02-07")
        self.assertEqual(recurring.advance_date("2026-01-31", "monthly"), "2026-02-28")
        self.assertEqual(recurring.advance_date("2028-01-31", "monthly"), "2028-02-29")
        self.assertEqual(recurring.advance_date("2026-01-15", "monthly"), "2026-02-15")
        self.assertEqual(recurring.advance_date("2025-12-31", "monthly"), "2026-01-31")
        self.assertEqual(recurring.advance_date("2025-11-30", "quarterly"), "2026-02-28")
        self.assertEqual(recurring.advance_date("2028-02-29", "yearly"), "2029-02-28")

    def test_advance_date_refuses_bad_values(self):
        with self.assertRaises(RecurringError):
            recurring.advance_date("2026-01-31", "daily")
        with self.assertRaises(RecurringError):
            recurring.advance_date("2026-02-30", "monthly")


class StorageTests(RecurringBase):
    def test_records_round_trip_is_identical(self):
        recurring.create_template(self.store, fields())
        state = load_state(self.store)
        self.assertIn("recurring", state)
        text = encode_records(state)
        restored = decode_records(text)
        self.assertEqual(restored["recurring"], state["recurring"])
        self.assertEqual(encode_records(restored), text)
        self.assertEqual(recurring.list_templates(CompanyStore(self.path)), recurring.list_templates(self.store))

    def test_damaged_saved_list_is_refused(self):
        CompanyStore(self.path).save_records(encode_records({"recurring": [{"bogus": 1}]}))
        with self.assertRaises(RecurringError):
            recurring.list_templates(self.store)
        CompanyStore(self.path).save_records(encode_records({"recurring": "not a list"}))
        with self.assertRaises(RecurringError):
            recurring.list_templates(self.store)
        saved = fields()
        saved["template_id"] = "t1"
        saved["last_entered"] = ""
        CompanyStore(self.path).save_records(encode_records({"recurring": [saved, dict(saved)]}))
        with self.assertRaises(RecurringError):
            recurring.list_templates(self.store)


class EnterNowTests(RecurringBase):
    def _template(self, **changes):
        return recurring.create_template(self.store, fields(**changes))

    def test_enter_posts_once_advances_date_and_records_posting(self):
        template = self._template()
        before = self.store.read().generation
        result = recurring.enter_now(self.store, self.service, template["template_id"], actor=ACTOR)
        self.assertFalse(result["replayed"])
        self.assertEqual(result["posted_on"], "2026-01-31")
        self.assertEqual(result["next_date"], "2026-02-28")
        self.assertEqual(result["receipt"].generation, before + 1)
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["command_id"], result["command_id"])
        self.assertEqual(postings[0]["posted_on"], "2026-01-31")
        self.assertEqual(postings[0]["description"], "Synthetic monthly rent")
        self.assertEqual(postings[0]["splits"], [[BANK, "-100.00"], [INCOME, "100.00"]])
        saved = recurring.list_templates(self.store)[0]
        self.assertEqual((saved["next_date"], saved["last_entered"]), ("2026-02-28", "2026-01-31"))

    def test_retry_same_date_adds_nothing_and_does_not_advance(self):
        template = self._template()
        first = recurring.enter_now(self.store, self.service, template["template_id"], actor=ACTOR)
        generation = self.store.read().generation
        retry = recurring.enter_now(self.store, self.service, template["template_id"],
                                    posted_on="2026-01-31", actor=ACTOR)
        self.assertTrue(retry["replayed"])
        self.assertIsNone(retry["receipt"])
        self.assertEqual(retry["command_id"], first["command_id"])
        self.assertEqual(retry["next_date"], "2026-02-28")
        self.assertEqual(len(read_postings(self.store)), 1)
        saved = recurring.list_templates(self.store)[0]
        self.assertEqual(saved["next_date"], "2026-02-28")
        self.assertEqual(self.store.read().generation, generation)

    def test_next_occurrence_posts_a_second_posting_with_a_new_command(self):
        template = self._template()
        first = recurring.enter_now(self.store, self.service, template["template_id"], actor=ACTOR)
        second = recurring.enter_now(self.store, self.service, template["template_id"], actor=ACTOR)
        self.assertEqual(second["posted_on"], "2026-02-28")
        self.assertEqual(second["next_date"], "2026-03-28")
        self.assertNotEqual(second["command_id"], first["command_id"])
        self.assertEqual([p["posted_on"] for p in read_postings(self.store)], ["2026-01-31", "2026-02-28"])
        self.assertEqual(recurring.list_templates(self.store)[0]["last_entered"], "2026-02-28")

    def test_early_occurrence_never_moves_next_date_backwards(self):
        template = self._template(next_date="2026-04-01")
        result = recurring.enter_now(self.store, self.service, template["template_id"], posted_on="2026-03-15",
                                     actor=ACTOR)
        self.assertEqual(result["posted_on"], "2026-03-15")
        self.assertEqual(result["next_date"], "2026-04-15")

    def test_paused_template_refuses_and_saves_nothing(self):
        template = self._template(paused=True)
        with self.assertRaises(RecurringError):
            recurring.enter_now(self.store, self.service, template["template_id"], actor=ACTOR)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(recurring.list_templates(self.store)[0]["next_date"], "2026-01-31")

    def test_missing_template_and_bad_date_are_refused(self):
        template = self._template()
        with self.assertRaises(RecurringError):
            recurring.enter_now(self.store, self.service, "missing", actor=ACTOR)
        with self.assertRaises(RecurringError):
            recurring.enter_now(self.store, self.service, template["template_id"], posted_on="2026-02-30",
                                actor=ACTOR)
        self.assertEqual(read_postings(self.store), [])

    def test_no_engine_refuses_with_message_and_saves_nothing(self):
        template = self._template()
        with self.assertRaises(RecurringError) as caught:
            recurring.enter_now(self.store, None, template["template_id"], actor=ACTOR)
        self.assertIn("native GnuCash engine", str(caught.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(recurring.list_templates(self.store)[0]["next_date"], "2026-01-31")

    def test_engine_refusal_saves_nothing(self):
        template = self._template()
        with self.assertRaises(RecurringError) as caught:
            recurring.enter_now(self.store, NoService(), template["template_id"], actor=ACTOR)
        self.assertIn("Posting refused", str(caught.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(recurring.list_templates(self.store)[0]["next_date"], "2026-01-31")
        self.assertEqual(recurring.list_templates(self.store)[0]["last_entered"], "")

    def test_unknown_account_is_refused_by_the_posting_boundary(self):
        template = self._template(lines=[[UNKNOWN, "-100.00"], [INCOME, "100.00"]])
        with self.assertRaises(RecurringError):
            recurring.enter_now(self.store, self.service, template["template_id"], actor=ACTOR)
        self.assertEqual(read_postings(self.store), [])
        saved = recurring.list_templates(self.store)[0]
        self.assertEqual((saved["next_date"], saved["last_entered"]), ("2026-01-31", ""))

    def test_actor_is_required(self):
        template = self._template()
        with self.assertRaises(RecurringError):
            recurring.enter_now(self.store, self.service, template["template_id"], actor="  ")
        self.assertEqual(read_postings(self.store), [])


if __name__ == "__main__":
    unittest.main()
