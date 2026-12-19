"""Recurring invoice templates: records group recurring_docs, numbering, scheduling and create-now."""
import tempfile
import unittest
from pathlib import Path

from aera import party_book, recurring_docs
from aera.company import CompanyService
from aera.company_records import load_state
from aera.records_store import decode_records, encode_records
from aera.recurring_docs import RecurringDocError
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def fields(customer_id, **overrides):
    base = {"name": "Monthly retainer", "customer_id": customer_id, "frequency": "monthly",
            "next_date": "2026-01-31", "terms": "Net 30",
            "lines": [{"description": "Synthetic service", "amount": "60.00"},
                      {"description": "Synthetic support", "amount": "40.00"}]}
    base.update(overrides)
    return base


class RecurringDocsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Recurring Docs")
        self.store = CompanyStore(self.path)
        self.customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Customer"})
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor"})

    def _create(self, **overrides):
        return recurring_docs.create_template(self.store, fields(self.customer["id"], **overrides))

    def test_validation_refusals(self):
        bad_cases = [
            {"name": ""}, {"customer_id": ""}, {"customer_id": "missing"},
            {"customer_id": self.vendor["id"]}, {"frequency": "daily"}, {"frequency": ""},
            {"next_date": "bad"}, {"next_date": "2026-02-30"}, {"lines": []},
            {"lines": [{"description": "", "amount": "5.00"}]},
            {"lines": [{"description": "x", "amount": "-1"}]},
            {"lines": [{"description": "x", "amount": "1.234"}]},
            {"lines": [{"description": "x", "amount": "0.00"}]},
            {"lines": [{"description": "x", "amount": "5.00"}], "total": "6.00"},
            {"paused": "yes"}, {"terms": "x" * 101}, {"name": "x" * 201},
        ]
        for overrides in bad_cases:
            values = fields(self.customer["id"])
            values.update(overrides)
            with self.assertRaises(RecurringDocError, msg=overrides):
                recurring_docs.create_template(self.store, values)
        self.assertEqual(recurring_docs.list_templates(self.store), [])

    def test_numbering_never_reused(self):
        first = self._create()
        second = self._create(name="Second", lines=[{"description": "Other", "amount": "0.01"}])
        self.assertEqual(first["number"], "RINV-0001")
        self.assertEqual(second["number"], "RINV-0002")
        self.assertEqual(first["total"], "100.00")
        self.assertEqual(second["total"], "0.01")
        self.assertFalse(first["paused"])
        self.assertEqual((first["last_created_on"], first["last_invoice_id"]), ("", ""))
        recurring_docs.delete_template(self.store, first["template_id"])
        third = self._create(name="Third")
        self.assertEqual(third["number"], "RINV-0003")
        self.assertEqual([r["number"] for r in recurring_docs.list_templates(self.store)],
                         ["RINV-0002", "RINV-0003"])

    def test_update_pause_and_delete(self):
        record = self._create()
        updated = recurring_docs.update_template(
            self.store, record["template_id"],
            fields(self.customer["id"], name="Renamed", frequency="quarterly", next_date="2026-02-10",
                   lines=[{"description": "Changed", "amount": "12.50"}]))
        self.assertEqual((updated["number"], updated["name"], updated["total"], updated["frequency"]),
                         ("RINV-0001", "Renamed", "12.50", "quarterly"))
        paused = recurring_docs.set_paused(self.store, record["template_id"], True)
        self.assertTrue(paused["paused"])
        # an update without paused keeps the saved paused flag
        kept = recurring_docs.update_template(self.store, record["template_id"],
                                              fields(self.customer["id"], name="Still paused"))
        self.assertTrue(kept["paused"])
        resumed = recurring_docs.set_paused(self.store, record["template_id"], False)
        self.assertFalse(resumed["paused"])
        with self.assertRaises(RecurringDocError):
            recurring_docs.set_paused(self.store, record["template_id"], "no")
        with self.assertRaises(RecurringDocError):
            recurring_docs.update_template(self.store, "missing", fields(self.customer["id"]))
        with self.assertRaises(RecurringDocError):
            recurring_docs.set_paused(self.store, "missing", True)
        with self.assertRaises(RecurringDocError):
            recurring_docs.delete_template(self.store, "missing")
        with self.assertRaises(RecurringDocError):
            recurring_docs.get_template(self.store, "missing")
        self.assertEqual(recurring_docs.delete_template(self.store, record["template_id"]), [])

    def test_due_templates_skips_paused_and_sorts(self):
        late = self._create(name="Late", next_date="2026-03-10")
        early = self._create(name="Early", next_date="2026-02-01")
        paused = self._create(name="Paused", next_date="2026-01-05")
        recurring_docs.set_paused(self.store, paused["template_id"], True)
        due = recurring_docs.due_templates(self.store, "2026-02-15")
        self.assertEqual([t["template_id"] for t in due], [early["template_id"]])
        due_all = recurring_docs.due_templates(self.store, "2026-12-31")
        self.assertEqual([t["template_id"] for t in due_all], [early["template_id"], late["template_id"]])
        with self.assertRaises(RecurringDocError):
            recurring_docs.due_templates(self.store, "bad")

    def test_create_now_makes_invoice_and_advances(self):
        record = self._create()
        invoice_id = recurring_docs.create_now(self.store, record["template_id"])
        docs = party_book.list_documents(self.store, "AR")
        self.assertEqual(len(docs), 1)
        doc = docs[0]
        self.assertEqual((doc["id"], doc["party_id"], doc["posted_on"], doc["total"], doc["terms"]),
                         (invoice_id, self.customer["id"], "2026-01-31", "100.00", "Net 30"))
        self.assertEqual(doc["lines"], [("Synthetic service", "60.00"), ("Synthetic support", "40.00")])
        saved = recurring_docs.get_template(self.store, record["template_id"])
        self.assertEqual((saved["next_date"], saved["last_created_on"], saved["last_invoice_id"]),
                         ("2026-02-28", "2026-01-31", invoice_id))
        # a second run creates a second invoice and advances again
        second_id = recurring_docs.create_now(self.store, record["template_id"])
        self.assertNotEqual(second_id, invoice_id)
        saved = recurring_docs.get_template(self.store, record["template_id"])
        self.assertEqual(saved["next_date"], "2026-03-28")
        self.assertEqual(len(party_book.list_documents(self.store, "AR")), 2)
        with self.assertRaises(RecurringDocError):
            recurring_docs.create_now(self.store, "missing")
        with self.assertRaises(RecurringDocError):
            recurring_docs.create_now(self.store, record["template_id"], "bad-date")

    def test_frequencies_and_month_end_clamping(self):
        cases = [("weekly", "2026-01-31", "2026-02-07"),
                 ("monthly", "2026-01-31", "2026-02-28"),
                 ("monthly", "2028-01-31", "2028-02-29"),
                 ("quarterly", "2026-11-30", "2027-02-28"),
                 ("yearly", "2028-02-29", "2029-02-28")]
        for frequency, start, expected in cases:
            record = self._create(name=f"{frequency} {start}", frequency=frequency, next_date=start)
            recurring_docs.create_now(self.store, record["template_id"])
            saved = recurring_docs.get_template(self.store, record["template_id"])
            self.assertEqual(saved["next_date"], expected, (frequency, start))
        # empty terms pass no terms (party default is blank)
        blank = self._create(name="No terms", terms="", next_date="2026-05-01")
        invoice_id = recurring_docs.create_now(self.store, blank["template_id"])
        doc = next(d for d in party_book.list_documents(self.store, "AR") if d["id"] == invoice_id)
        self.assertEqual(doc["terms"], "")

    def test_manual_create_while_paused_and_never_moves_next_date_back(self):
        record = self._create()
        recurring_docs.set_paused(self.store, record["template_id"], True)
        invoice_id = recurring_docs.create_now(self.store, record["template_id"], "2026-01-15")
        self.assertTrue(invoice_id.startswith("INV-"))
        saved = recurring_docs.get_template(self.store, record["template_id"])
        # same rule as recurring transactions: the next date is the later of the saved date and the
        # chosen date advanced by the frequency, so it never moves backward
        self.assertEqual((saved["next_date"], saved["last_created_on"]), ("2026-02-15", "2026-01-15"))
        self.assertTrue(saved["paused"])
        # a later manual date advances further
        recurring_docs.create_now(self.store, record["template_id"], "2026-02-20")
        saved = recurring_docs.get_template(self.store, record["template_id"])
        self.assertEqual((saved["next_date"], saved["last_created_on"]), ("2026-03-20", "2026-02-20"))

    def test_round_trip_old_shapes_and_damaged_data(self):
        record = self._create()
        recurring_docs.create_now(self.store, record["template_id"])
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["recurring_docs"], state["recurring_docs"])
        self.assertEqual(encode_records(decode_records(text)), text)
        # old shape: a plain list without a counter loads and derives the next number
        saved = load_state(self.store)["recurring_docs"]
        legacy = [dict(saved["templates"][0])]
        legacy[0]["number"] = "RINV-0005"
        state = load_state(self.store)
        state["recurring_docs"] = legacy
        self.store.save_records(encode_records(state))
        self.assertEqual(recurring_docs.list_templates(self.store)[0]["number"], "RINV-0005")
        self.assertEqual(self._create()["number"], "RINV-0006")
        # dict without counter also derives
        current = load_state(self.store)["recurring_docs"]
        state = load_state(self.store)
        state["recurring_docs"] = {"templates": current["templates"]}
        self.store.save_records(encode_records(state))
        self.assertEqual(self._create()["number"], "RINV-0007")
        # damaged data is refused
        for corrupt in (lambda d: d["templates"][0].__setitem__("total", "999.00"),
                        lambda d: d["templates"][0].__setitem__("number", "BAD"),
                        lambda d: d["templates"][0].__setitem__("extra", 1),
                        lambda d: d.__setitem__("next_number", 1),
                        lambda d: d["templates"][0].__setitem__("paused", "yes")):
            state = load_state(self.store)
            bad = state["recurring_docs"]
            corrupt(bad)
            state["recurring_docs"] = bad
            self.store.save_records(encode_records(state))
            with self.assertRaises(RecurringDocError):
                recurring_docs.list_templates(self.store)


if __name__ == "__main__":
    unittest.main()
