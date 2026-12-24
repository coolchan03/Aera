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

    def _details(self):
        snapshot = CompanyStore(self.path).read()
        return self.engine.inspect(snapshot.native_payload, snapshot.metadata).details

    def _account(self, account_id):
        return next(a for a in self._details()["accounts"] if a["id"] == account_id)

    def _chart_by_name(self):
        return {a["name"]: a for a in chart_records.read_chart(CompanyStore(self.path))["accounts"]}

    def _update(self, label, account_id, changes, generation):
        return self.service.update_account(self.path, command_id=str(uuid5(NAMESPACE_URL, label)),
                                           account_id=account_id, changes=changes,
                                           expected_generation=generation, actor="synthetic-test", approved=True)

    def test_move_account_to_another_placeholder_parent_reads_back(self):
        group = self._create(str(uuid5(NAMESPACE_URL, "move-group")), name="Savings group",
                             account_type="ASSET", parent_id=self.bank_parent, code="1090", placeholder=True)
        leaf = self._create(str(uuid5(NAMESPACE_URL, "move-leaf")), name="Savings synthetic",
                            account_type="BANK", parent_id=self.bank_parent, code="1040", expected_generation=1)
        receipt = self._update("move-1", leaf.native_transaction_id,
                               {"parent_id": group.native_transaction_id}, 2)
        self.assertEqual(receipt.generation, 3)
        self.assertEqual(self._account(leaf.native_transaction_id)["parent_id"], group.native_transaction_id)
        self.assertEqual(self._chart_by_name()["Savings synthetic"]["parent_id"], group.native_transaction_id)
        self.assertEqual(self._account(leaf.native_transaction_id)["type"], "BANK")
        self.assertEqual(self._details()["transactions"], [])

    def test_move_refuses_non_placeholder_self_descendant_and_allows_top_level(self):
        group = self._create(str(uuid5(NAMESPACE_URL, "mv2-group")), name="Savings group",
                             account_type="ASSET", parent_id=self.bank_parent, code="1090", placeholder=True)
        leaf = self._create(str(uuid5(NAMESPACE_URL, "mv2-leaf")), name="Savings synthetic",
                            account_type="BANK", parent_id=self.bank_parent, code="1040", expected_generation=1)
        child = self._create(str(uuid5(NAMESPACE_URL, "mv2-child")), name="Group child",
                             account_type="ASSET", parent_id=group.native_transaction_id, code="1091",
                             placeholder=True, expected_generation=2)
        cash = self._chart_by_name()["Cash on hand"]["account_id"]
        for label, account_id, parent_id in (("mv2-cash", leaf.native_transaction_id, cash),
                                             ("mv2-self", group.native_transaction_id, group.native_transaction_id),
                                             ("mv2-desc", group.native_transaction_id, child.native_transaction_id)):
            with self.assertRaises((ValueError, NativeEngineError)):
                self._update(label, account_id, {"parent_id": parent_id}, 3)
        self.assertEqual(self._account(leaf.native_transaction_id)["parent_id"], self.bank_parent)
        receipt = self._update("mv2-root", leaf.native_transaction_id, {"parent_id": self.root}, 3)
        self.assertEqual(receipt.generation, 4)
        self.assertEqual(self._account(leaf.native_transaction_id)["parent_id"], self.root)

    def test_placeholder_change_reads_back_and_refuses_an_account_with_postings(self):
        leaf = self._create(str(uuid5(NAMESPACE_URL, "placeholder-leaf")), name="Savings synthetic",
                            account_type="BANK", parent_id=self.bank_parent, code="1040")
        account_id = leaf.native_transaction_id
        self._update("ph-on", account_id, {"placeholder": True}, 1)
        self.assertTrue(self._account(account_id)["placeholder"])
        self.assertTrue(self._chart_by_name()["Savings synthetic"]["placeholder"])
        self._update("ph-off", account_id, {"placeholder": False}, 2)
        self.assertFalse(self._account(account_id)["placeholder"])
        sales = self._chart_by_name()["Sales"]["account_id"]
        posting = PostingCommand(str(uuid4()), self.company_id, "2026-11-30", "USD", "Synthetic receipt",
                                 (SplitInput(account_id, "10.00"), SplitInput(sales, "-10.00")))
        self.service.post(self.path, posting, expected_generation=3, actor="synthetic-test", approved=True)
        before = CompanyStore(self.path).read().generation
        with self.assertRaises((ValueError, NativeEngineError)):
            self._update("ph-refuse", account_id, {"placeholder": True}, before)
        self.assertEqual(CompanyStore(self.path).read().generation, before)
        self.assertFalse(self._account(account_id)["placeholder"])

    def test_merge_moves_reconciled_and_open_splits_and_keeps_everything_else(self):
        first = self._create(str(uuid4()), name="Merge source", code="1041").native_transaction_id
        second = self._create(str(uuid4()), name="Merge target", code="1042",
                              expected_generation=1).native_transaction_id
        expense = self._create(str(uuid4()), name="Merge expense", code="5941", account_type="EXPENSE",
                               parent_id=self.root, expected_generation=2).native_transaction_id
        for number, (account, other) in enumerate(((first, expense), (second, expense), (first, second))):
            command = PostingCommand(str(uuid4()), self.company_id, f"2026-03-0{number + 1}", "USD",
                                     f"Merge synthetic {number}",
                                     (SplitInput(account, "12.34"), SplitInput(other, "-12.34")))
            self.service.post(self.path, command, expected_generation=3 + number, actor="t", approved=True)
        _account, before = self._native_account(first)
        self.service.merge_accounts(self.path, command_id=str(uuid4()), source_id=first, target_id=second,
                                    expected_generation=6, actor="t", approved=True)
        _account, after = self._native_account(second)
        self.assertNotIn(first, {a["id"] for a in after["accounts"]})
        self.assertEqual(after["balances"][second], {"num": 2468, "denom": 100})
        self.assertEqual(len(after["transactions"]), len(before["transactions"]))

    def test_delete_account_removes_it_natively_and_refuses_postings_children_root(self):
        leaf = self._create(str(uuid5(NAMESPACE_URL, "delete-leaf")), name="Savings synthetic",
                            account_type="BANK", parent_id=self.bank_parent, code="1040")
        command = str(uuid5(NAMESPACE_URL, "delete-1"))
        receipt = self.service.delete_account(self.path, command_id=command,
                                               account_id=leaf.native_transaction_id, expected_generation=1,
                                               actor="synthetic-test", approved=True)
        self.assertEqual(receipt.generation, 2)
        self.assertEqual(receipt.native_transaction_id, leaf.native_transaction_id)
        self.assertNotIn(leaf.native_transaction_id, {a["id"] for a in self._details()["accounts"]})
        self.assertNotIn("Savings synthetic", self._chart_by_name())
        again = self.service.delete_account(self.path, command_id=command,
                                            account_id=leaf.native_transaction_id, expected_generation=1,
                                            actor="synthetic-test", approved=True)
        self.assertEqual(again, receipt)
        count = len(self._details()["accounts"])
        with self.assertRaises((ValueError, NativeEngineError)):
            self.service.delete_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "delete-root")),
                                        account_id=self.root, expected_generation=2,
                                        actor="synthetic-test", approved=True)
        group = self._create(str(uuid5(NAMESPACE_URL, "delete-group")), name="Delete group",
                             account_type="ASSET", parent_id=self.bank_parent, code="1090", placeholder=True,
                             expected_generation=2)
        self._create(str(uuid5(NAMESPACE_URL, "delete-child")), name="Group child", account_type="ASSET",
                     parent_id=group.native_transaction_id, code="1091", expected_generation=3)
        with self.assertRaises((ValueError, NativeEngineError)):
            self.service.delete_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "delete-parent")),
                                        account_id=group.native_transaction_id, expected_generation=4,
                                        actor="synthetic-test", approved=True)
        used = self._create(str(uuid5(NAMESPACE_URL, "delete-used")), name="Used bank", account_type="BANK",
                            parent_id=self.bank_parent, code="1041", expected_generation=4)
        sales = self._chart_by_name()["Sales"]["account_id"]
        posting = PostingCommand(str(uuid4()), self.company_id, "2026-11-30", "USD", "Synthetic receipt",
                                 (SplitInput(used.native_transaction_id, "10.00"), SplitInput(sales, "-10.00")))
        self.service.post(self.path, posting, expected_generation=5, actor="synthetic-test", approved=True)
        with self.assertRaises((ValueError, NativeEngineError)):
            self.service.delete_account(self.path, command_id=str(uuid5(NAMESPACE_URL, "delete-used-now")),
                                        account_id=used.native_transaction_id, expected_generation=6,
                                        actor="synthetic-test", approved=True)
        self.assertIn(used.native_transaction_id, {a["id"] for a in self._details()["accounts"]})
        self.assertEqual(len(self._details()["accounts"]), count + 3)
        self.assertEqual(CompanyStore(self.path).read().generation, 6)

    def test_import_chart_creates_all_accounts_natively_and_is_idempotent(self):
        from aera.chart_import import parse_chart_csv
        text = ("code,name,type,parent_code,placeholder\n"
                "6000,Imported assets,ASSET,,true\n"
                "6010,Imported bank,BANK,6000,false\n"
                "6020,Imported cash,CASH,6000,false\n"
                "6100,Imported office,EXPENSE,,false\n")
        rows = parse_chart_csv(text)
        command = str(uuid5(NAMESPACE_URL, "import-native-1"))
        receipt = self.service.import_chart(self.path, command_id=command, rows=rows, expected_generation=0,
                                            actor="synthetic-test", approved=True)
        self.assertEqual(receipt.generation, 1)
        self.assertEqual(len(receipt.native_transaction_id.split(",")), 4)
        chart = self._chart_by_name()
        self.assertEqual(chart["Imported bank"]["parent_id"], chart["Imported assets"]["account_id"])
        self.assertEqual(chart["Imported cash"]["parent_id"], chart["Imported assets"]["account_id"])
        self.assertEqual(chart["Imported office"]["parent_id"], self.root)
        self.assertTrue(chart["Imported assets"]["placeholder"])
        self.assertIn(chart["Imported bank"]["account_id"],
                      chart_records.read_chart(CompanyStore(self.path))["cash_accounts"])
        details = self._details()
        self.assertEqual(details["transactions"], [])
        again = self.service.import_chart(self.path, command_id=command, rows=rows, expected_generation=0,
                                          actor="synthetic-test", approved=True)
        self.assertEqual(again, receipt)
        self.assertEqual(len(self._details()["accounts"]), 1 + len(chart))
        self.assertEqual(CompanyStore(self.path).read().generation, 1)
        count = len(self._details()["accounts"])
        bad_cases = [
            [{"name": "Dup code", "code": "1010", "account_type": "BANK", "parent_code": "", "placeholder": False}],
            [{"name": "Orphan", "code": "7000", "account_type": "BANK", "parent_code": "9999", "placeholder": False}],
            [{"name": "Under cash", "code": "7010", "account_type": "BANK", "parent_code": "1020", "placeholder": False}],
            [{"name": "Group", "code": "7020", "account_type": "ASSET", "parent_code": "", "placeholder": False},
             {"name": "Child", "code": "7030", "account_type": "BANK", "parent_code": "7020", "placeholder": False}],
            [{"name": "Twice", "code": "7040", "account_type": "BANK", "parent_code": "", "placeholder": False},
             {"name": "Twice", "code": "7050", "account_type": "BANK", "parent_code": "", "placeholder": False}],
        ]
        for index, bad in enumerate(bad_cases):
            with self.assertRaises(ValueError):
                self.service.import_chart(self.path, command_id=str(uuid5(NAMESPACE_URL, f"import-native-bad-{index}")),
                                          rows=bad, expected_generation=1, actor="synthetic-test", approved=True)
        self.assertEqual(len(self._details()["accounts"]), count)
        self.assertEqual(CompanyStore(self.path).read().generation, 1)


if __name__ == "__main__":
    unittest.main()
