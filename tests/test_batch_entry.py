import unittest
from decimal import Decimal

from aera.batch import validate_batch


def entry(eid, splits, posted_on="2026-03-31"):
    return {"id": eid, "posted_on": posted_on, "splits": splits}


class BatchValidationTests(unittest.TestCase):
    def test_balanced_batch_is_accepted(self):
        batch = [entry("e1", [("cash", Decimal("10.00")), ("rev", Decimal("-10.00"))])]
        report = validate_batch(batch, known_accounts={"cash", "rev"})
        self.assertTrue(report.ok)
        self.assertEqual(report.issues, ())

    def test_unbalanced_entry_is_reported_with_its_id(self):
        batch = [entry("e1", [("cash", Decimal("10.00")), ("rev", Decimal("-9.99"))])]
        report = validate_batch(batch, known_accounts={"cash", "rev"})
        self.assertFalse(report.ok)
        self.assertEqual([(i.code, i.entry_id) for i in report.issues],
                         [("entry.unbalanced", "e1")])

    def test_duplicate_ids_and_unknown_accounts_are_reported(self):
        batch = [entry("e1", [("cash", Decimal("1.00")), ("rev", Decimal("-1.00"))]),
                 entry("e1", [("cash", Decimal("2.00")), ("ghost", Decimal("-2.00"))])]
        report = validate_batch(batch, known_accounts={"cash", "rev"})
        codes = {i.code for i in report.issues}
        self.assertIn("entry.duplicate_id", codes)
        self.assertIn("account.unknown", codes)

    def test_float_and_bad_date_are_rejected(self):
        batch = [entry("e1", [("cash", 1.0), ("rev", -1.0)], posted_on="2026-02-30")]
        report = validate_batch(batch, known_accounts={"cash", "rev"})
        codes = {i.code for i in report.issues}
        self.assertIn("amount.type", codes)
        self.assertIn("date.invalid", codes)

    def test_empty_batch_is_rejected(self):
        report = validate_batch([], known_accounts=set())
        self.assertEqual([i.code for i in report.issues], ["batch.empty"])
