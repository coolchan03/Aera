"""Time tracking: billable time entries saved in records group time_tracking, and invoicing unbilled
time into a real saved invoice. Synthetic data only. Invoicing never posts to a ledger."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from aera import party_book, time_tracking
from aera.company_records import load_state, update_group
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.time_tracking import TimeError

CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way", "email": "",
            "phone": "", "default_terms": "Net 30"}
CUSTOMER_TWO = {"kind": "customer", "name": "Synthetic Customer Two", "address": "", "email": "",
                "phone": "", "default_terms": ""}
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}


def entry_fields(customer_id, **overrides):
    fields = {"date": "2026-01-05", "person": "Alex Worker", "customer_id": customer_id,
              "description": "Synthetic design work", "hours": "1.25", "rate": "80.00", "billable": True}
    fields.update(overrides)
    return fields


class TimeStoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")
        self.customer = party_book.save_party(self.store, CUSTOMER)["id"]
        self.customer_two = party_book.save_party(self.store, CUSTOMER_TWO)["id"]
        self.vendor = party_book.save_party(self.store, VENDOR)["id"]

    def records(self):
        return self.store.load_records()


class EntryTests(TimeStoreCase):
    def test_no_saved_entries_is_an_empty_list(self):
        self.assertEqual(time_tracking.list_entries(self.store), [])
        self.assertEqual(time_tracking.unbilled_summary(self.store), {})
        self.assertEqual(load_state(self.store).get("time_tracking", []), [])

    def test_amount_is_hours_times_rate_rounded_half_up(self):
        first = time_tracking.create_entry(self.store, entry_fields(self.customer, hours="1.25", rate="80.00"))
        self.assertEqual(first["amount"], "100.00")
        self.assertEqual((first["hours"], first["rate"]), ("1.25", "80.00"))
        self.assertEqual(first["billed_invoice_id"], "")
        rounded = time_tracking.create_entry(self.store, entry_fields(self.customer, hours="0.33", rate="10.00"))
        self.assertEqual(rounded["amount"], "3.30")
        half = time_tracking.create_entry(self.store, entry_fields(self.customer, hours="0.50", rate="0.01"))
        self.assertEqual(half["amount"], "0.01")  # 0.005 rounds half up to a cent

    def test_non_billable_entry_has_zero_amount_and_no_customer(self):
        entry = time_tracking.create_entry(self.store, entry_fields(
            "", description="Internal meeting", hours="2", rate="50.00", billable=False))
        self.assertEqual(entry["amount"], "0.00")
        self.assertFalse(entry["billable"])
        self.assertEqual(entry["customer_id"], "")
        blank_rate = time_tracking.create_entry(self.store, entry_fields(
            "", hours="1", rate="", billable=False))
        self.assertEqual(blank_rate["rate"], "0.00")

    def test_refusals_save_nothing(self):
        cases = [
            entry_fields(self.customer, person=""),
            entry_fields(self.customer, person="x" * 121),
            entry_fields(self.customer, description=""),
            entry_fields(self.customer, description="x" * 301),
            entry_fields(self.customer, date="01/05/2026"),
            entry_fields(self.customer, date=""),
            entry_fields(self.customer, hours="0"),
            entry_fields(self.customer, hours="-1"),
            entry_fields(self.customer, hours="1.234"),
            entry_fields(self.customer, hours="24.01"),
            entry_fields(self.customer, hours="abc"),
            entry_fields(self.customer, rate="-1"),
            entry_fields(self.customer, rate="1.234"),
            entry_fields(self.customer, rate="abc"),
            entry_fields("", billable=True),
            entry_fields("no-such-customer"),
            entry_fields(self.vendor),          # a vendor is not a customer
            entry_fields(self.customer, billable="yes"),
            dict(entry_fields(self.customer), extra="x"),
        ]
        before = self.records()
        for index, fields in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(TimeError):
                    time_tracking.create_entry(self.store, fields)
        self.assertEqual(self.records(), before)

    def test_saved_list_filters_and_delete_rules(self):
        keep = time_tracking.create_entry(self.store, entry_fields(self.customer, date="2026-01-06"))
        other = time_tracking.create_entry(self.store, entry_fields(self.customer_two, date="2026-01-05"))
        internal = time_tracking.create_entry(self.store, entry_fields("", billable=False))
        self.assertEqual([e["entry_id"] for e in time_tracking.list_entries(self.store)],
                         [keep["entry_id"], other["entry_id"], internal["entry_id"]])
        self.assertEqual(len(time_tracking.list_entries(self.store, customer_id=self.customer)), 1)
        self.assertEqual(len(time_tracking.list_entries(self.store, unbilled_only=True)), 2)
        removed = time_tracking.delete_entry(self.store, keep["entry_id"])
        self.assertEqual(removed["entry_id"], keep["entry_id"])
        with self.assertRaises(TimeError):
            time_tracking.delete_entry(self.store, keep["entry_id"])
        with self.assertRaises(TimeError):
            time_tracking.delete_entry(self.store, "")

    def test_codec_round_trip_and_damaged_saved_entries_refused(self):
        time_tracking.create_entry(self.store, entry_fields(self.customer))
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["time_tracking"], state["time_tracking"])
        self.assertEqual(encode_records(decode_records(text)), text)
        good = list(state["time_tracking"])[0]

        def write(raw):
            update_group(self.store, "time_tracking", list, lambda _current: (raw, None))

        bad_cases = [
            "not a list",
            [dict(good, amount="999.00")],
            [dict(good, hours="0")],
            [{k: v for k, v in good.items() if k != "date"}],
            [dict(good, billable=True, customer_id="")],
            [good, dict(good)],
        ]
        for index, raw in enumerate(bad_cases):
            with self.subTest(case=index):
                write(raw)
                with self.assertRaises(TimeError):
                    time_tracking.list_entries(self.store)

    def test_unbilled_summary_counts_and_totals_per_customer(self):
        time_tracking.create_entry(self.store, entry_fields(self.customer, hours="1", rate="100.00"))
        time_tracking.create_entry(self.store, entry_fields(self.customer, hours="2", rate="25.50"))
        time_tracking.create_entry(self.store, entry_fields(self.customer_two, hours="1", rate="10.00"))
        time_tracking.create_entry(self.store, entry_fields("", billable=False, hours="1", rate="10.00"))
        summary = time_tracking.unbilled_summary(self.store)
        self.assertEqual(summary[self.customer], {"count": 2, "total": Decimal("151.00")})
        self.assertEqual(summary[self.customer_two], {"count": 1, "total": Decimal("10.00")})
        self.assertEqual(len(summary), 2)
        self.assertEqual(time_tracking.unbilled_summary(self.store, self.customer_two),
                         {self.customer_two: {"count": 1, "total": Decimal("10.00")}})


class InvoiceTimeTests(TimeStoreCase):
    def test_lines_for_uses_unbilled_billable_entries_oldest_first(self):
        later = time_tracking.create_entry(self.store, entry_fields(
            self.customer, date="2026-01-09", person="Bo", description="Review", hours="1", rate="60.00"))
        earlier = time_tracking.create_entry(self.store, entry_fields(self.customer))
        time_tracking.create_entry(self.store, entry_fields("", billable=False, hours="1", rate="10.00"))
        self.assertEqual(time_tracking.lines_for([later, earlier]), [
            ("2026-01-05 Alex Worker: Synthetic design work", "100.00"),
            ("2026-01-09 Bo: Review", "60.00"),
        ])

    def test_invoice_unbilled_time_creates_one_saved_invoice_and_marks_entries(self):
        first = time_tracking.create_entry(self.store, entry_fields(self.customer, date="2026-01-05"))
        second = time_tracking.create_entry(self.store, entry_fields(
            self.customer, date="2026-01-09", description="Follow-up", hours="2", rate="50.00"))
        other = time_tracking.create_entry(self.store, entry_fields(self.customer_two))
        internal = time_tracking.create_entry(self.store, entry_fields(
            "", billable=False, hours="1", rate="10.00"))
        invoice_id = time_tracking.invoice_unbilled_time(self.store, self.customer, "2026-02-01",
                                                         terms="Net 15")
        self.assertEqual(invoice_id, "INV-0001")
        documents = party_book.list_documents(self.store, "AR")
        self.assertEqual(len(documents), 1)
        row = documents[0]
        self.assertEqual((row["id"], row["number"], row["party_id"]), ("INV-0001", "INV-0001", self.customer))
        self.assertEqual(row["total"], "200.00")
        self.assertEqual(row["terms"], "Net 15")
        self.assertEqual(row["due_on"], "2026-02-16")
        self.assertEqual(row["lines"], [("2026-01-05 Alex Worker: Synthetic design work", "100.00"),
                                        ("2026-01-09 Alex Worker: Follow-up", "100.00")])
        entries = {entry["entry_id"]: entry for entry in time_tracking.list_entries(self.store)}
        self.assertEqual(entries[first["entry_id"]]["billed_invoice_id"], "INV-0001")
        self.assertEqual(entries[second["entry_id"]]["billed_invoice_id"], "INV-0001")
        self.assertEqual(entries[other["entry_id"]]["billed_invoice_id"], "")
        self.assertEqual(entries[internal["entry_id"]]["billed_invoice_id"], "")
        self.assertEqual(time_tracking.list_entries(self.store, customer_id=self.customer, unbilled_only=True), [])
        with self.assertRaises(TimeError):
            time_tracking.delete_entry(self.store, first["entry_id"])
        with self.assertRaisesRegex(TimeError, "No unbilled billable time"):
            time_tracking.invoice_unbilled_time(self.store, self.customer, "2026-02-02")
        self.assertEqual(len(party_book.list_documents(self.store, "AR")), 1)

    def test_invoice_unbilled_time_refusals_create_nothing(self):
        with self.assertRaisesRegex(TimeError, "No unbilled billable time"):
            time_tracking.invoice_unbilled_time(self.store, self.customer_two, "2026-02-01")
        time_tracking.create_entry(self.store, entry_fields(self.customer))
        with self.assertRaisesRegex(TimeError, "Choose a customer"):
            time_tracking.invoice_unbilled_time(self.store, self.vendor, "2026-02-01")
        with self.assertRaisesRegex(TimeError, "Choose a customer"):
            time_tracking.invoice_unbilled_time(self.store, "", "2026-02-01")
        with self.assertRaises(TimeError):
            time_tracking.invoice_unbilled_time(self.store, self.customer, "02/01/2026")
        self.assertEqual(party_book.list_documents(self.store, "AR"), [])
        self.assertEqual(len(time_tracking.list_entries(self.store, unbilled_only=True)), 1)

    def test_zero_value_billable_time_refuses_invoice(self):
        time_tracking.create_entry(self.store, entry_fields(self.customer, hours="1", rate="0.00"))
        with self.assertRaisesRegex(TimeError, "0.00"):
            time_tracking.invoice_unbilled_time(self.store, self.customer, "2026-02-01")
        self.assertEqual(party_book.list_documents(self.store, "AR"), [])


if __name__ == "__main__":
    unittest.main()
