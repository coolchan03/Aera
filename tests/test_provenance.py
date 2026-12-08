import unittest
from datetime import datetime, timezone

from aera.provenance import Availability, SourceRecord, canonical_json, content_hash


class ProvenanceTests(unittest.TestCase):
    def test_canonical_json_is_stable_for_mapping_order(self):
        self.assertEqual(canonical_json({"b": 2, "a": 1}), b'{"a":1,"b":2}')

    def test_content_hash_is_sha256_of_canonical_bytes(self):
        self.assertEqual(
            content_hash({"a": 1}),
            "015abd7f5cc57a2dd94b7590f04ad808"
            "4273905ee33ec5cebeae62276a97f862",
        )

    def test_source_record_requires_explicit_availability_and_is_immutable(self):
        record = SourceRecord(
            source_id="source-1",
            source_type="synthetic",
            content_hash="a" * 64,
            captured_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
            availability=Availability.AVAILABLE,
        )
        self.assertEqual(record.availability, Availability.AVAILABLE)
        with self.assertRaises(Exception):
            record.source_id = "changed"
        self.assertEqual(record.identity["content_hash"], "a" * 64)
        record.identity["source_id"] = "changed"
        self.assertEqual(record.source_id, "source-1")

    def test_unavailable_source_requires_reason(self):
        with self.assertRaises(ValueError):
            SourceRecord(
                source_id="source-2",
                source_type="tax-form",
                content_hash=None,
                captured_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
                availability=Availability.UNAVAILABLE,
            )

    def test_source_identity_and_reason_are_normalized(self):
        record = SourceRecord(
            source_id=" source-1 ", source_type=" synthetic ", content_hash=None,
            captured_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
            availability=Availability.UNAVAILABLE, reason=" missing from provider ")
        self.assertEqual(record.source_id, "source-1")
        self.assertEqual(record.source_type, "synthetic")
        self.assertEqual(record.reason, "missing from provider")
        with self.assertRaises(ValueError):
            SourceRecord("source-2", "tax-form", None,
                         datetime(2026, 12, 7, tzinfo=timezone.utc),
                         Availability.UNAVAILABLE, " ")

    def test_nonstring_content_hash_fails_with_value_error(self):
        with self.assertRaises(ValueError):
            SourceRecord("source-3", "synthetic", 123,
                         datetime(2026, 12, 7, tzinfo=timezone.utc),
                         Availability.AVAILABLE)


if __name__ == "__main__":
    unittest.main()
