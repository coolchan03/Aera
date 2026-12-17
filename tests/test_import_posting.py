import unittest
from dataclasses import replace
from uuid import UUID

from aera.imports import parse_csv, classify_against_existing, apply_mapping, ColumnMapping
from aera.import_posting import build_commands, ImportPostingError, ReviewedRow
from aera.models import AccountView, BookView
from aera.validation import validate_posting

COMPANY = "11111111-1111-4111-8111-111111111111"
BATCH = "44444444-4444-4444-8444-444444444444"
BANK = "a" * 32
SALES = "b" * 32
FEES = "c" * 32
BOOK = BookView(COMPANY, "USD", 100, (
    AccountView(BANK, COMPANY, "USD", 100, "BANK"),
    AccountView(SALES, COMPANY, "USD", 100, "INCOME"),
    AccountView(FEES, COMPANY, "USD", 100, "EXPENSE"),
))
CSV = b"Posted On,Payee,Value\n2026-01-05,Synthetic deposit,125.25\n2026-01-06,Synthetic fee,-3.10\n"
MAPPING = ColumnMapping("bank", {"date": "Posted On", "payee": "Payee", "amount": "Value"})


def reviewed(categories):
    rows = apply_mapping(parse_csv(CSV), MAPPING)
    classified = classify_against_existing(parse_csv(CSV), set())
    return [ReviewedRow(r, c.status, categories.get(r.source_row)) for r, c in zip(rows, classified)]


class ImportPostingTests(unittest.TestCase):
    def build(self, categories, rows=None):
        return build_commands(rows or reviewed(categories), company_id=COMPANY, currency="USD",
                              bank_account_id=BANK, batch_id=BATCH)

    def test_deposit_debits_bank_and_withdrawal_credits_bank(self):
        cmds = self.build({2: SALES, 3: FEES})
        self.assertEqual([(s.account_id, s.value) for s in cmds[0].splits], [(BANK, "125.25"), (SALES, "-125.25")])
        self.assertEqual([(s.account_id, s.value) for s in cmds[1].splits], [(BANK, "-3.10"), (FEES, "3.10")])

    def test_every_command_passes_the_real_validator(self):
        for cmd in self.build({2: SALES, 3: FEES}):
            validate_posting(cmd, BOOK)

    def test_command_ids_are_valid_uuids_and_stable_across_rebuilds(self):
        first = [c.command_id for c in self.build({2: SALES, 3: FEES})]
        second = [c.command_id for c in self.build({2: SALES, 3: FEES})]
        self.assertEqual(first, second)
        for cid in first:
            UUID(cid)
        self.assertEqual(len(set(first)), 2)

    def test_duplicate_rows_are_skipped_not_posted(self):
        rows = reviewed({2: SALES, 3: FEES})
        rows[0] = replace(rows[0], status="duplicate")
        self.assertEqual(len(self.build({}, rows=rows)), 1)

    def test_row_without_a_reviewed_category_is_rejected_not_sent_to_a_suspense_account(self):
        with self.assertRaises(ImportPostingError):
            self.build({2: SALES})

    def test_conflict_rows_must_be_resolved_before_posting(self):
        rows = reviewed({2: SALES, 3: FEES})
        rows[1] = replace(rows[1], status="conflict")
        with self.assertRaises(ImportPostingError):
            self.build({}, rows=rows)

    def test_description_keeps_source_row_trace(self):
        cmd = self.build({2: SALES, 3: FEES})[0]
        self.assertIn("Synthetic deposit", cmd.description)
        self.assertIn("row 2", cmd.description)

    def test_leading_plus_sign_is_normalized_and_still_validates(self):
        rows = reviewed({2: SALES, 3: FEES})
        plus = replace(rows[0], row=replace(rows[0].row, fields={**rows[0].row.fields, "amount": "+125.25"}))
        cmd = self.build({}, rows=[plus, rows[1]])[0]
        self.assertEqual([(s.account_id, s.value) for s in cmd.splits], [(BANK, "125.25"), (SALES, "-125.25")])
        validate_posting(cmd, BOOK)

    def test_zero_amount_rows_are_rejected(self):
        rows = reviewed({2: SALES, 3: FEES})
        zero = replace(rows[0], row=replace(rows[0].row, fields={**rows[0].row.fields, "amount": "0.00"}))
        with self.assertRaises(ImportPostingError):
            self.build({}, rows=[zero, rows[1]])


if __name__ == "__main__":
    unittest.main()
