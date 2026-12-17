import unittest

from aera.imports import classify_against_existing, parse_csv


CSV = b"Date,Description,Amount\n2026-01-05,Synthetic deposit,125.25\n2026-01-06,Synthetic fee,-3.10\n"


class DuplicateTests(unittest.TestCase):
    def test_rows_already_seen_are_marked_duplicate_not_new(self):
        rows = parse_csv(CSV)
        known = {rows[0].content_hash}
        result = classify_against_existing(rows, known)
        self.assertEqual([r.status for r in result], ["duplicate", "new"])

    def test_reimport_of_same_file_is_all_duplicates(self):
        rows = parse_csv(CSV)
        known = {r.content_hash for r in parse_csv(CSV)}
        self.assertEqual({r.status for r in classify_against_existing(rows, known)}, {"duplicate"})

    def test_repeated_rows_within_one_file_are_flagged_as_conflict(self):
        data = b"Date,Description,Amount\n2026-01-05,Synthetic fee,-3.10\n2026-01-05,Synthetic fee,-3.10\n"
        rows = parse_csv(data)
        result = classify_against_existing(rows, set())
        self.assertEqual([r.status for r in result], ["new", "conflict"])


if __name__ == "__main__":
    unittest.main()
