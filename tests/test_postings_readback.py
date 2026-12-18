import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.validation import ValidationError


def cmd(company_id, amount, day="2026-03-01"):
    return PostingCommand(str(uuid4()), company_id, day, "USD", "Synthetic",
                          (SplitInput(DemoEngine.BANK, amount), SplitInput(DemoEngine.INCOME, "-" + amount)))


class PostingReadbackTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Readback.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic readback")
        self.company_id = CompanyStore(self.path).read().metadata["company_id"]

    def test_postings_read_back_after_close_and_reopen(self):
        first = cmd(self.company_id, "10.00")
        second = cmd(self.company_id, "25.50", "2026-03-04")
        post_and_record(self.service, self.path, first, actor="synthetic")
        post_and_record(self.service, self.path, second, actor="synthetic")
        before = read_postings(CompanyStore(self.path))
        reopened = read_postings(CompanyStore(self.path))  # new store object
        self.assertEqual(before, reopened)
        self.assertEqual([p["command_id"] for p in reopened], [first.command_id, second.command_id])
        self.assertEqual(reopened[1]["splits"][0], [DemoEngine.BANK, "25.50"])
        self.assertEqual(reopened[1]["posted_on"], "2026-03-04")

    def test_replayed_command_is_not_recorded_twice(self):
        command = cmd(self.company_id, "10.00")
        post_and_record(self.service, self.path, command, actor="synthetic")
        post_and_record(self.service, self.path, command, actor="synthetic")
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1)

    def test_rejected_posting_records_nothing(self):
        bad = PostingCommand(str(uuid4()), self.company_id, "2026-03-01", "USD", "bad",
                             (SplitInput(DemoEngine.BANK, "10.00"), SplitInput("c" * 32, "-10.00")))
        with self.assertRaises(ValidationError):
            post_and_record(self.service, self.path, bad, actor="synthetic")
        self.assertEqual(read_postings(CompanyStore(self.path)), [])
