"""Vendor W-9 and 1099 tracking (records group vendor_tax): transitions, paid totals, summary."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import vendor_tax_store
from aera.party_book import create_document, record_payment, save_party
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.vendor_tax_store import VendorTaxError

SHA = "a" * 64
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}
CUSTOMER = dict(VENDOR, kind="customer", name="Synthetic Customer")


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    return CompanyStore(path)


class VendorTaxStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        self.vend = save_party(self.store, VENDOR)["id"]
        self.vend2 = save_party(self.store, dict(VENDOR, name="Synthetic Two"))["id"]
        self.cust = save_party(self.store, CUSTOMER)["id"]

    def test_w9_transitions_and_refusals(self):
        self.assertEqual(vendor_tax_store.get_entry(self.store, self.vend), None)
        with self.assertRaisesRegex(VendorTaxError, "requested"):
            vendor_tax_store.receive_w9(self.store, self.vend, "2026-02-01", SHA)
        with self.assertRaisesRegex(VendorTaxError, "requested"):
            vendor_tax_store.mark_w9_missing(self.store, self.vend, "2026-02-02")
        entry = vendor_tax_store.request_w9(self.store, self.vend, "2026-01-10")
        self.assertEqual((entry["w9_status"], entry["requested_on"]), ("requested", "2026-01-10"))
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.request_w9(self.store, self.vend, "2026-01-11")
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.receive_w9(self.store, self.vend, "2026-02-01", "abc")
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.receive_w9(self.store, self.vend, "2026-02-01", SHA, "12345")
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.receive_w9(self.store, self.vend, "2026-02-01", SHA, "123456789")
        received = vendor_tax_store.receive_w9(self.store, self.vend, "2026-02-01", SHA, "1234")
        self.assertEqual(received["w9_status"], "received")
        self.assertEqual(received["last_four"], "1234")
        self.assertEqual(received["document_sha256"], SHA)
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.mark_w9_missing(self.store, self.vend, "2026-03-01")
        self.assertEqual(vendor_tax_store.get_entry(self.store, self.vend)["w9_status"], "received")

    def test_requested_can_be_marked_missing_and_requested_again(self):
        vendor_tax_store.request_w9(self.store, self.vend, "2026-01-10")
        missing = vendor_tax_store.mark_w9_missing(self.store, self.vend, "2026-02-01")
        self.assertEqual(missing["w9_status"], "missing")
        again = vendor_tax_store.request_w9(self.store, self.vend, "2026-03-01")
        self.assertEqual((again["w9_status"], again["requested_on"]), ("requested", "2026-03-01"))

    def test_eligibility_reason_required_and_vendor_only(self):
        with self.assertRaisesRegex(VendorTaxError, "reason"):
            vendor_tax_store.set_eligibility(self.store, self.vend, True, "")
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.set_eligibility(self.store, self.cust, True, "not a vendor")
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.set_eligibility(self.store, self.vend, "yes", "reason")
        entry = vendor_tax_store.set_eligibility(self.store, self.vend, True, "independent contractor")
        self.assertTrue(entry["eligible_1099"])
        self.assertEqual(entry["eligibility_reason"], "independent contractor")
        off = vendor_tax_store.set_eligibility(self.store, self.vend, False, "")
        self.assertFalse(off["eligible_1099"])
        self.assertEqual(off["eligibility_reason"], "")

    def test_paid_totals_per_year_from_vendor_payments(self):
        bill = create_document(self.store, "AP", self.vend, "500.00", "2026-01-05")
        record_payment(self.store, bill, "200.00", "2026-03-10")
        record_payment(self.store, bill, "100.00", "2026-04-11")
        bill2 = create_document(self.store, "AP", self.vend, "90.00", "2025-12-01")
        record_payment(self.store, bill2, "90.00", "2025-12-20")
        cbill = create_document(self.store, "AP", self.vend2, "60.00", "2026-02-01")
        record_payment(self.store, cbill, "60.00", "2026-02-15")
        # A customer invoice and its payment must not count as vendor payments.
        inv = create_document(self.store, "AR", self.cust, "400.00", "2026-02-01")
        record_payment(self.store, inv, "400.00", "2026-02-15")
        paid = vendor_tax_store.paid_by_vendor(self.store, 2026)
        self.assertEqual(paid, {self.vend2: D("60.00"), self.vend: D("300.00")} if self.vend2 < self.vend
                         else {self.vend: D("300.00"), self.vend2: D("60.00")})
        self.assertEqual(paid[self.vend], D("300.00"))
        self.assertEqual(vendor_tax_store.paid_by_vendor(self.store, 2025)[self.vend], D("90.00"))
        self.assertEqual(vendor_tax_store.total_paid(self.store, 2026), D("360.00"))
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.paid_by_vendor(self.store, "26")

    def test_summary_requires_threshold_and_source_and_flags_only_eligible_unfiled(self):
        vendor_tax_store.set_eligibility(self.store, self.vend, True, "contractor")
        bill = create_document(self.store, "AP", self.vend, "900.00", "2026-01-05")
        record_payment(self.store, bill, "700.00", "2026-03-10")
        with self.assertRaisesRegex(VendorTaxError, "source"):
            vendor_tax_store.w9_summary(self.store, 2026, "600.00", "")
        with self.assertRaisesRegex(VendorTaxError, "threshold"):
            vendor_tax_store.w9_summary(self.store, 2026, "", "user rule 2026")
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.w9_summary(self.store, 2026, "-1", "user rule 2026")
        summary = vendor_tax_store.w9_summary(self.store, 2026, "600.00", "user rule 2026")
        rows = {r["party_id"]: r for r in summary["rows"]}
        self.assertTrue(rows[self.vend]["needs_w9"])
        self.assertFalse(rows[self.vend2]["needs_w9"])
        self.assertEqual(rows[self.vend2]["w9_status"], "not tracked")
        self.assertEqual(summary["threshold"], D("600.00"))
        self.assertEqual(summary["threshold_source"], "user rule 2026")
        self.assertEqual(summary["total_paid"], D("700.00"))
        vendor_tax_store.request_w9(self.store, self.vend, "2026-02-01")
        vendor_tax_store.receive_w9(self.store, self.vend, "2026-02-10", SHA)
        rows = {r["party_id"]: r for r in
                vendor_tax_store.w9_summary(self.store, 2026, "600.00", "user rule 2026")["rows"]}
        self.assertFalse(rows[self.vend]["needs_w9"])

    def test_remove_entry_and_round_trip_and_damaged_data(self):
        vendor_tax_store.set_eligibility(self.store, self.vend, True, "contractor")
        self.assertEqual(len(vendor_tax_store.list_entries(self.store)), 1)
        with self.assertRaises(VendorTaxError):
            vendor_tax_store.remove_entry(self.store, self.vend2)
        self.assertTrue(vendor_tax_store.remove_entry(self.store, self.vend))
        self.assertEqual(vendor_tax_store.list_entries(self.store), [])
        vendor_tax_store.set_eligibility(self.store, self.vend, True, "contractor")
        vendor_tax_store.request_w9(self.store, self.vend, "2026-01-10")
        vendor_tax_store.receive_w9(self.store, self.vend, "2026-02-01", SHA, "1234")
        state = vendor_tax_store.load_state(self.store)
        text = encode_records(state)
        self.assertEqual(encode_records(decode_records(text)), text)
        self.assertEqual(decode_records(text)["vendor_tax"], state["vendor_tax"])
        for change in (lambda g: g["vendors"][0].update({"extra": 1}),
                       lambda g: g["vendors"][0].update({"w9_status": "lost"}),
                       lambda g: g["vendors"][0].update({"party_id": "missing"}),
                       lambda g: g["vendors"][0].update({"last_four": "12"}),
                       lambda g: g["vendors"][0].update({"document_sha256": "short"})):
            damaged = {**state, "vendor_tax": {"vendors": [dict(state["vendor_tax"]["vendors"][0])]}}
            change(damaged["vendor_tax"])
            self.store.save_records(encode_records(damaged))
            with self.assertRaises(VendorTaxError):
                vendor_tax_store.list_entries(self.store)


if __name__ == "__main__":
    unittest.main()
