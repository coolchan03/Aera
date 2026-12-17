import unittest
from uuid import UUID

from aera.import_posting import reverse_batch, ImportPostingError
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.validation import validate_posting

COMPANY = "11111111-1111-4111-8111-111111111111"
BATCH = "44444444-4444-4444-8444-444444444444"
BANK, SALES = "a" * 32, "b" * 32
BOOK = BookView(COMPANY, "USD", 100, (AccountView(BANK, COMPANY, "USD", 100, "BANK"),
                                      AccountView(SALES, COMPANY, "USD", 100, "INCOME")))


def originals():
    return [PostingCommand("55555555-5555-4555-8555-555555555555", COMPANY, "2026-01-05", "USD",
                           "Synthetic deposit (import row 2)", (SplitInput(BANK, "125.25"), SplitInput(SALES, "-125.25"))),
            PostingCommand("66666666-6666-4666-8666-666666666666", COMPANY, "2026-01-06", "USD",
                           "Synthetic fee (import row 3)", (SplitInput(BANK, "-3.10"), SplitInput(SALES, "3.10")))]


class BatchReversalTests(unittest.TestCase):
    def test_each_reversal_negates_every_split(self):
        rev = reverse_batch(originals(), reversal_date="2026-02-01", reason="wrong file")
        self.assertEqual([(s.account_id, s.value) for s in rev[0].splits], [(BANK, "-125.25"), (SALES, "125.25")])
        self.assertEqual([(s.account_id, s.value) for s in rev[1].splits], [(BANK, "3.10"), (SALES, "-3.10")])

    def test_reversals_validate_and_use_the_given_date(self):
        for cmd in reverse_batch(originals(), "2026-02-01", "wrong file"):
            validate_posting(cmd, BOOK)
            self.assertEqual(cmd.posted_on, "2026-02-01")

    def test_reversal_ids_are_stable_valid_distinct_and_differ_from_originals(self):
        a = [c.command_id for c in reverse_batch(originals(), "2026-02-01", "wrong file")]
        b = [c.command_id for c in reverse_batch(originals(), "2026-02-01", "wrong file")]
        self.assertEqual(a, b)
        for cid in a:
            UUID(cid)
        self.assertEqual(len(set(a + [o.command_id for o in originals()])), 4)

    def test_description_links_back_to_the_original_and_states_the_reason(self):
        rev = reverse_batch(originals(), "2026-02-01", "wrong file")[0]
        self.assertIn("55555555-5555-4555-8555-555555555555", rev.description)
        self.assertIn("wrong file", rev.description)

    def test_reason_is_required_and_empty_batch_is_rejected(self):
        with self.assertRaises(ImportPostingError):
            reverse_batch(originals(), "2026-02-01", "")
        with self.assertRaises(ImportPostingError):
            reverse_batch([], "2026-02-01", "x")

    def test_originals_are_not_modified(self):
        o = originals()
        reverse_batch(o, "2026-02-01", "x")
        self.assertEqual(o, originals())


if __name__ == "__main__":
    unittest.main()
