import unittest
from decimal import Decimal as D

from aera.export import profit_and_loss_rows
from aera.reports import Split, profit_and_loss
from aera.snapshots import ReportSnapshot, make_snapshot, is_stale, SnapshotError

TYPES = {"Checking": "ASSET", "Income": "INCOME", "Fees": "EXPENSE"}


def splits(extra=()):
    base = [Split("s1", "t1", "2026-01-05", "Checking", D("500.00")), Split("s2", "t1", "2026-01-05", "Income", D("-500.00")),
            Split("s3", "t2", "2026-01-06", "Fees", D("3.10")), Split("s4", "t2", "2026-01-06", "Checking", D("-3.10"))]
    return base + list(extra)


def snap(revision=5, data=None, **kw):
    report = profit_and_loss(data or splits(), TYPES, "2026-01-01", "2026-01-31", revision)
    args = dict(definition_id="def-1", definition_version=2, definition_hash="h" * 64,
                source_revision=revision, rows=profit_and_loss_rows(report))
    args.update(kw)
    return make_snapshot(**args)


class SnapshotTests(unittest.TestCase):
    def test_snapshot_records_definition_version_source_revision_and_rows(self):
        s = snap()
        self.assertEqual((s.definition_id, s.definition_version, s.source_revision), ("def-1", 2, 5))
        self.assertEqual(s.rows[-1], ("Net income", "", "496.90"))

    def test_same_inputs_reproduce_the_same_hash(self):
        self.assertEqual(snap().snapshot_hash, snap().snapshot_hash)

    def test_any_changed_figure_changes_the_hash(self):
        changed = splits([Split("s5", "t3", "2026-01-07", "Fees", D("1.00")), Split("s6", "t3", "2026-01-07", "Checking", D("-1.00"))])
        self.assertNotEqual(snap().snapshot_hash, snap(data=changed).snapshot_hash)

    def test_changed_definition_hash_or_version_changes_the_snapshot_hash(self):
        self.assertNotEqual(snap().snapshot_hash, snap(definition_hash="x" * 64).snapshot_hash)
        self.assertNotEqual(snap().snapshot_hash, snap(definition_version=3).snapshot_hash)

    def test_verify_detects_tampering_with_stored_rows(self):
        s = snap()
        self.assertTrue(s.verify())
        tampered = ReportSnapshot(s.definition_id, s.definition_version, s.definition_hash, s.source_revision,
                                  (("Net income", "", "999.99"),), s.snapshot_hash)
        self.assertFalse(tampered.verify())

    def test_snapshot_is_stale_when_the_ledger_moved_past_its_revision(self):
        self.assertFalse(is_stale(snap(revision=5), current_revision=5))
        self.assertTrue(is_stale(snap(revision=5), current_revision=6))

    def test_bad_inputs_are_rejected(self):
        with self.assertRaises(SnapshotError):
            snap(rows=[])
        with self.assertRaises(SnapshotError):
            snap(source_revision=-1)
        with self.assertRaises(SnapshotError):
            snap(definition_id="")

    def test_rows_are_immutable_tuples_so_the_stored_snapshot_cannot_be_edited_in_place(self):
        s = snap()
        self.assertIsInstance(s.rows, tuple)
        self.assertTrue(all(isinstance(r, tuple) for r in s.rows))


if __name__ == "__main__":
    unittest.main()
