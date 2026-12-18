"""Native round trip: a multi-split journal posts through the worker and reads back exactly.

Runs only with AERA_RUN_NATIVE=1 against the real pinned GnuCash build (scripts/run-native-gate.sh).
"""
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeMultiSplitPostTests(unittest.TestCase):
    def test_three_split_journal_posts_and_reads_back_exactly(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-split-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            path = Path(folder) / "Split company.aera"
            service.create(path, name="Native split synthetic company")
            initial = CompanyStore(path).read()
            book = engine.inspect(initial.native_payload, initial.metadata).book
            bank_a = next(a for a in book.accounts if a.account_type == "BANK" and not a.placeholder)
            bank_b = next(a for a in book.accounts if a.account_type == "CASH" and not a.placeholder)
            income = next(a for a in book.accounts if a.account_type == "INCOME" and not a.placeholder)
            command = PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-12-01", "USD",
                                     "Synthetic three-split receipt",
                                     (SplitInput(bank_a.account_id, "60.10", "part one"),
                                      SplitInput(bank_b.account_id, "39.90", "part two"),
                                      SplitInput(income.account_id, "-100.00", "sale")))
            receipt = service.post(path, command, expected_generation=0, actor="synthetic-test", approved=True)
            reopened = CompanyStore(path).read()
            self.assertEqual(reopened.generation, 1)
            details = engine.inspect(reopened.native_payload, reopened.metadata).details
            transaction = next(t for t in details["transactions"] if t["id"] == receipt.native_transaction_id)
            self.assertEqual(transaction["posted_on"], "2026-12-01")
            self.assertEqual(len(transaction["splits"]), 3)
            expected = {bank_a.account_id: 6010, bank_b.account_id: 3990, income.account_id: -10000}
            for split in transaction["splits"]:
                for key in ("value", "amount"):
                    self.assertEqual(split[key]["num"] * 100, expected[split["account_id"]] * split[key]["denom"])
            # Retrying the identical command returns the same receipt and adds no transaction.
            retry = service.post(path, command, expected_generation=0, actor="synthetic-test", approved=True)
            self.assertEqual(retry, receipt)
            self.assertEqual(len(engine.inspect(CompanyStore(path).read().native_payload,
                                                reopened.metadata).details["transactions"]), 1)


if __name__ == "__main__":
    unittest.main()
