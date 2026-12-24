"""More crash and size tests for the company file (M03, M23 hardening). Synthetic data only.

A process killed after SQLite has already written changed pages into the company file (because the change
was bigger than its page cache) is the closest a test can come to a power cut without real hardware: the
file is left torn, with a hot rollback journal beside it. The next open must roll it back.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore

ROOT = Path(__file__).resolve().parents[1]
META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Crash", "currency": "USD"}


def postings(count, start=0):
    return [{"command_id": f"{i:08d}", "posted_on": f"2026-{i % 12 + 1:02d}-15", "description": f"Synthetic {i}",
             "splits": [["bank", "1.00"], ["sales", "-1.00"]]} for i in range(start, start + count)]


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "c.aera"
        CompanyStore.create(self.path, dict(META), b"book")

    def run_and_die(self, body):
        script = ("import os, sys\nfrom aera import storage\nfrom aera.records_store import encode_records\n"
                  "store = storage.CompanyStore(sys.argv[1])\n" + textwrap.dedent(body))
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        return subprocess.run([sys.executable, "-c", script, str(self.path)], env=env).returncode


class TornWriteTests(Base):
    def test_a_records_save_killed_after_its_pages_reach_the_file_rolls_back(self):
        CompanyStore(self.path).save_records(encode_records({"postings": postings(10)}))
        code = self.run_and_die('''
            original = storage.CompanyStore._write_records
            def write_then_die(self, connection, text, previous):
                original(self, connection, text, previous)
                connection.execute("PRAGMA cache_spill=ON")
                connection.execute("CREATE TABLE spill_check(x)")  # more pages, so the cache spills to the file
                os._exit(9)
            storage.CompanyStore._write_records = write_then_die
            store.save_records(encode_records({"postings": [{"command_id": str(i), "posted_on": "2026-01-01",
                "description": "x" * 500, "splits": [["bank", "1.00"], ["sales", "-1.00"]]} for i in range(40000)]}))
        ''')
        self.assertEqual(code, 9)
        journal = Path(str(self.path) + "-journal")
        self.assertTrue(journal.exists() and journal.stat().st_size > 0,
                        "the killed write should leave a rollback journal behind")
        records = decode_records(CompanyStore(self.path).load_records())
        self.assertEqual(len(records["postings"]), 10)
        self.assertFalse(journal.exists() and journal.stat().st_size > 0, "the journal was not rolled back")
        # The file still takes new changes after the rollback.
        CompanyStore(self.path).save_records(encode_records({"postings": postings(11)}))
        self.assertEqual(len(decode_records(CompanyStore(self.path).load_records())["postings"]), 11)

    def test_a_kill_between_two_record_saves_keeps_the_first(self):
        code = self.run_and_die('''
            store.save_records(encode_records({"postings": []}))
            original = storage.CompanyStore._write_records
            storage.CompanyStore._write_records = lambda *args: (original(*args), os._exit(9))
            store.save_records(encode_records({"postings": [{"command_id": "1", "posted_on": "2026-01-01",
                "description": "x", "splits": [["bank", "1.00"], ["sales", "-1.00"]]}]}))
        ''')
        self.assertEqual(code, 9)
        self.assertEqual(decode_records(CompanyStore(self.path).load_records())["postings"], [])


class SizeTests(Base):
    def test_one_hundred_thousand_saved_entries_save_and_reopen(self):
        text = encode_records({"postings": postings(100000)})
        self.assertGreater(len(text), 10_000_000)
        start = time.monotonic()
        CompanyStore(self.path).save_records(text)
        loaded = decode_records(CompanyStore(self.path).load_records())
        self.assertEqual(len(loaded["postings"]), 100000)
        self.assertEqual(loaded["postings"][-1]["command_id"], "00099999")
        self.assertLess(time.monotonic() - start, 60)

    def test_reports_over_one_hundred_thousand_entries_finish(self):
        from aera.ui import report_view
        rows = postings(100000)
        start = time.monotonic()
        result = report_view.build_report("trial_balance", rows, start="2026-01-01", end="2026-12-31",
                                          types={"bank": "BANK", "sales": "INCOME"}, names={}, demo=False,
                                          cash_accounts=["bank"])
        self.assertEqual(result.state, "ok", result.rows)
        self.assertLess(time.monotonic() - start, 60)

    def test_a_large_bank_file_imports_once(self):
        from aera import bank_file_import, bank_review
        from aera.imports import ColumnMapping
        lines = ["Date,Payee,Amount"] + [f"2026-{i % 12 + 1:02d}-{i % 28 + 1:02d},Synthetic payee {i},{i % 500 + 1}.25"
                                         for i in range(5000)]
        data = ("\n".join(lines) + "\n").encode()
        mapping = ColumnMapping("big", {"date": "Date", "payee": "Payee", "amount": "Amount"})
        store = CompanyStore(self.path)
        start = time.monotonic()
        counts = bank_file_import.import_bank_file(store, data=data, fmt="csv", bank_account_id="bank",
                                                   granted_by="t", mapping=mapping)
        self.assertEqual(counts["added"], 5000)
        again = bank_file_import.import_bank_file(store, data=data, fmt="csv", bank_account_id="bank",
                                                  granted_by="t", mapping=mapping)
        self.assertEqual(again["added"], 0)
        self.assertEqual(len(bank_review.read_book(store).lines), 5000)
        self.assertLess(time.monotonic() - start, 120)


if __name__ == "__main__":
    unittest.main()
