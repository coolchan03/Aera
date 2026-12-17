"""Native GnuCash tests for chart create and edit. Enabled only by AERA_RUN_NATIVE=1 with a built
GnuCash runtime (scripts/run-native-gate.sh). Synthetic company and accounts only."""
import os
from pathlib import Path
import tempfile
import unittest
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera import chart_records
from aera.company import CompanyService
from aera.engine import GnuCashEngine, NativeEngineError
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore, IdempotencyConflict


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
    "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeAccountChangeTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(prefix="native-accounts-", dir=runtime)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), self.folder / "stage")
        self.service = CompanyService(self.engine)
        self.path = self.folder / "Native accounts.aera"
        self.service.create(self.path, name="Native account synthetic company")
        self.company_id = CompanyStore(self.path).read().metadata["company_id"]
        chart = chart_records.read_chart(CompanyStore(self.path))
        self.bank_parent = next(a["account_id"] for a in chart["accounts"] if a["name"] == "Assets")
        self.root = chart["root_id"]

    def _create(self, command, **overrides):
        kwargs = dict(name="Savings synthetic", account_type="BANK", parent_id=self.bank_parent,
                      code="1040", description="Synthetic", expected_generation=0,
                      actor="synthetic-test", approved=True)
        kwargs.update(overrides)
        return self.service.create_account(self.path, command_id=command, **kwargs)

    def _native_account(self, account_id):
        snapshot = CompanyStore(self.path).read()
        details = self.engine.inspect(snapshot.native_payload, snapshot.metadata).details
        return next(a for a in details["accounts"] if a["id"] == account_id), details

    def test_create_reads_back_name_code_type_and_parent(self):
        command = str(uuid5(NAMESPACE_URL, "native-create-1"))
        receipt = self._create(command)
        self.assertEqual(receipt.generation, 1)
        account, details = self._native_account(receipt.native_transaction_id)
        self.assertEqual((account["name"], account["code"], account["type"]),
                         ("Savings synthetic", "1040", "BANK"))
        self.assertEqual(account["parent_id"], self.bank_parent)
        self.assertEqual(account["description"], "Synthetic")
        chart = chart_records.read_chart(CompanyStore(self.path))
        self.assertIn(receipt.native_transaction_id, chart["cash_accounts"])
        self.assertEqual(details["transactions"], [])

    def test_retry_is_idempotent_and_creates_one_account(self):
        command = str(uuid5(NAMESPACE_URL, "native-create-retry"))
        first = self._create(command)
        count = len(self.engine.inspect(CompanyStore(self.path).read().native_payload,
                                        CompanyStore(self.path).read().metadata).details["accounts"])
        second = self._create(command)
        self.assertEqual(first, second)
        after = len(self.engine.inspect(CompanyStore(self.path).read().native_payload,
                                        CompanyStore(self.path).read().metadata).details["accounts"])
        self.assertEqual(count, after)

    def test_reused_command_with_other_content_conflicts(self):
        command = str(uuid5(NAMESPACE_URL, "native-create-conflict"))
        self._create(command)
        with self.assertRaises(IdempotencyConflict):
            self._create(command, name="Different synthetic name")

    def test_duplicate_code_is_refused_before_publication(self):
        with self.assertRaises(ValueError):
            self._create(str(uuid4()), code="1010")  # 1010 is the template operating bank

    def test_edit_name_and_code_reads_back(self):
        account_id = self._create(str(uuid5(NAMESPACE_URL, "native-edit-base"))).native_transaction_id
        self.service.update_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "native-edit-1")),
                                    account_id=account_id, changes={"name": "Renamed synthetic", "code": "1041"},
                                    expected_generation=1, actor="synthetic-test", approved=True)
        account, _ = self._native_account(account_id)
        self.assertEqual((account["name"], account["code"]), ("Renamed synthetic", "1041"))

    def test_type_change_without_splits_is_allowed_and_with_splits_is_refused(self):
        account_id = self._create(str(uuid5(NAMESPACE_URL, "native-type-base"))).native_transaction_id
        self.service.update_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "native-type-ok")),
                                    account_id=account_id, changes={"account_type": "ASSET"},
                                    expected_generation=1, actor="synthetic-test", approved=True)
        account, _ = self._native_account(account_id)
        self.assertEqual(account["type"], "ASSET")
        income = next(a["account_id"] for a in chart_records.read_chart(CompanyStore(self.path))["accounts"]
                      if a["name"] == "Sales")
        posting = PostingCommand(str(uuid4()), self.company_id, "2026-11-30", "USD", "Synthetic receipt",
                                 (SplitInput(account_id, "10.00"), SplitInput(income, "-10.00")))
        self.service.post(self.path, posting, expected_generation=2, actor="synthetic-test", approved=True)
        with self.assertRaises(NativeEngineError):
            self.service.update_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "native-type-bad")),
                                        account_id=account_id, changes={"account_type": "BANK"},
                                        expected_generation=3, actor="synthetic-test", approved=True)
        account, _ = self._native_account(account_id)
        self.assertEqual(account["type"], "ASSET")

    def test_root_edit_is_refused(self):
        with self.assertRaises(ValueError):
            self.service.update_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "native-root")),
                                        account_id=self.root, changes={"name": "Renamed"},
                                        expected_generation=1, actor="synthetic-test", approved=True)


if __name__ == "__main__":
    unittest.main()
