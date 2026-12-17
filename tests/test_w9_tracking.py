import unittest

from aera.vendors import VendorError, w9_mark_missing, w9_receive, w9_request

HASH = "a" * 64


class W9TrackingTests(unittest.TestCase):
    def test_request_then_receive_with_date_and_hash(self):
        rec = w9_request("v-1", requested_on="2026-01-10")
        self.assertEqual(rec.status, "requested")
        got = w9_receive(rec, received_on="2026-01-20", document_sha256=HASH, last_four="6789")
        self.assertEqual(got.status, "received")
        self.assertEqual(got.document_sha256, HASH)
        self.assertEqual(got.last_four, "6789")

    def test_received_requires_date_and_sha256_hash(self):
        rec = w9_request("v-1", requested_on="2026-01-10")
        with self.assertRaises(VendorError):
            w9_receive(rec, received_on="", document_sha256=HASH)
        with self.assertRaises(VendorError):
            w9_receive(rec, received_on="2026-01-20", document_sha256="not-a-hash")

    def test_full_tax_id_is_never_accepted(self):
        rec = w9_request("v-1", requested_on="2026-01-10")
        with self.assertRaises(VendorError):
            w9_receive(rec, received_on="2026-01-20", document_sha256=HASH, last_four="123456789")
        with self.assertRaises(VendorError):
            w9_receive(rec, received_on="2026-01-20", document_sha256=HASH, last_four="12-3")

    def test_record_has_no_tax_id_field(self):
        rec = w9_request("v-1", requested_on="2026-01-10")
        self.assertNotIn("tax_id", rec.__dataclass_fields__)
        self.assertNotIn("ssn", rec.__dataclass_fields__)
        self.assertNotIn("ein", rec.__dataclass_fields__)

    def test_missing_then_rerequest_then_receive(self):
        rec = w9_request("v-1", requested_on="2026-01-10")
        missing = w9_mark_missing(rec, on="2026-02-10")
        self.assertEqual(missing.status, "missing")
        again = w9_request("v-1", requested_on="2026-02-11", previous=missing)
        self.assertEqual(again.status, "requested")

    def test_received_cannot_go_back_to_missing(self):
        rec = w9_receive(w9_request("v-1", requested_on="2026-01-10"),
                         received_on="2026-01-20", document_sha256=HASH)
        with self.assertRaises(VendorError):
            w9_mark_missing(rec, on="2026-02-10")
