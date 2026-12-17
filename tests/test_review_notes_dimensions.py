import unittest
from decimal import Decimal

from aera.workpapers import WorkpaperLog
from aera.dimensions import DimensionVersions


class WorkpaperNoteTests(unittest.TestCase):
    def test_notes_are_sequenced_and_resolved_without_deletion(self):
        log = WorkpaperLog()
        first = log.add_note("wp-1", author_role="preparer", text="Confirm accrual basis")
        second = log.add_note("wp-1", author_role="reviewer", text="Support attached")
        log.resolve(first.note_id, resolved_by_role="reviewer")
        notes = log.notes("wp-1")
        self.assertEqual([n.sequence for n in notes], [1, 2])
        self.assertTrue(notes[0].resolved)
        self.assertFalse(notes[1].resolved)
        self.assertEqual(len(notes), 2)

    def test_resolving_twice_is_rejected(self):
        log = WorkpaperLog()
        note = log.add_note("wp-1", author_role="preparer", text="x")
        log.resolve(note.note_id, resolved_by_role="reviewer")
        with self.assertRaises(ValueError):
            log.resolve(note.note_id, resolved_by_role="reviewer")

    def test_empty_note_is_rejected(self):
        with self.assertRaises(ValueError):
            WorkpaperLog().add_note("wp-1", author_role="preparer", text="   ")


class DimensionVersionTests(unittest.TestCase):
    def test_value_on_date_uses_latest_effective_version(self):
        dims = DimensionVersions()
        dims.set("acct-1", "department", "Ops", effective_on="2025-01-01")
        dims.set("acct-1", "department", "Finance", effective_on="2026-07-01")
        self.assertEqual(dims.value_on("acct-1", "department", "2026-06-30"), "Ops")
        self.assertEqual(dims.value_on("acct-1", "department", "2026-07-01"), "Finance")

    def test_history_is_retained_and_not_overwritten(self):
        dims = DimensionVersions()
        dims.set("acct-1", "department", "Ops", effective_on="2025-01-01")
        dims.set("acct-1", "department", "Finance", effective_on="2026-07-01")
        self.assertEqual(len(dims.history("acct-1", "department")), 2)

    def test_duplicate_effective_date_is_rejected(self):
        dims = DimensionVersions()
        dims.set("acct-1", "department", "Ops", effective_on="2025-01-01")
        with self.assertRaises(ValueError):
            dims.set("acct-1", "department", "Other", effective_on="2025-01-01")

    def test_no_version_before_first_effective_date(self):
        dims = DimensionVersions()
        dims.set("acct-1", "department", "Ops", effective_on="2025-01-01")
        self.assertIsNone(dims.value_on("acct-1", "department", "2024-12-31"))
