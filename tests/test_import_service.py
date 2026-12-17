import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from aera.company import CompanyService
from aera.import_posting import build_commands, reverse_batch, ReviewedRow
from aera.imports import apply_mapping, classify_against_existing, parse_csv, ColumnMapping
from aera.storage import CompanyStore
from aera.validation import ValidationError
from tests.test_company import WorkflowOnlyEngine

BANK, INCOME = "a" * 32, "b" * 32
BATCH = "44444444-4444-4444-8444-444444444444"
CSV = b"Date,Payee,Amount\n2026-01-05,Synthetic deposit,125.25\n2026-01-06,Synthetic refund,-40.00\n"
MAPPING = ColumnMapping("bank", {"date": "Date", "payee": "Payee", "amount": "Amount"})


class ImportServiceTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="import-service-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Import.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.store = self.service.create(self.path, name="Synthetic import service")
        self.company = self.store.read().metadata["company_id"]

    def commands(self):
        rows = apply_mapping(parse_csv(CSV), MAPPING)
        status = classify_against_existing(parse_csv(CSV), set())
        reviewed = [ReviewedRow(r, s.status, INCOME) for r, s in zip(rows, status)]
        return build_commands(reviewed, self.company, "USD", BANK, BATCH)

    def post(self, command, generation):
        return self.service.post(self.path, command, expected_generation=generation,
                                 actor="synthetic-importer", approved=True)

    def post_all(self, commands):
        return [self.post(c, i) for i, c in enumerate(commands)]

    def test_batch_posts_one_transaction_per_row_and_advances_generation(self):
        self.post_all(self.commands())
        self.assertEqual(self.store.read().generation, 2)
        self.assertEqual([e["action"] for e in self.store.audit_events()],
                         ["company.created", "journal.posted", "journal.posted"])

    def test_reposting_the_same_batch_is_idempotent_and_changes_nothing(self):
        first = self.post_all(self.commands())
        again = [self.post(c, 0) for c in self.commands()]  # stale generation on purpose
        self.assertEqual(first, again)
        self.assertEqual(self.store.read().generation, 2)

    def test_reversal_posts_and_each_transaction_is_traceable(self):
        cmds = self.commands()
        self.post_all(cmds)
        reversals = reverse_batch(cmds, "2026-02-01", "wrong file")
        for i, r in enumerate(reversals):
            self.post(r, 2 + i)
        self.assertEqual(self.store.read().generation, 4)
        self.assertEqual(len([e for e in self.store.audit_events() if e["action"] == "journal.posted"]), 4)

    def test_reversal_dated_in_a_closed_period_is_refused_and_state_is_unchanged(self):
        cmds = self.commands()
        self.post_all(cmds)
        self.store.close_period(date(2026, 1, 31), actor="closer", expected_generation=2)
        before = self.store.read()
        reversal = reverse_batch(cmds, "2026-01-31", "wrong file")[0]
        with self.assertRaises(ValidationError):
            self.post(reversal, 3)
        self.assertEqual(self.store.read(), before)


if __name__ == "__main__":
    unittest.main()
