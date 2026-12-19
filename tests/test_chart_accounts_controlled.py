"""Controlled-engine tests for account create and edit. A labelled in-memory double stands in for the
native worker. These check the service rules, idempotency, read-back handling and the saved chart. They
are not native GnuCash verification; see tests/test_native_accounts.py for that."""
import json
import tempfile
import unittest
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera import chart_records
from aera.account_view import AccountChangeRefused
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import NativeEngineError, NativeResult
from aera.models import AccountView, BookView
from aera.records_store import encode_records
from aera.storage import CompanyStore, IdempotencyConflict, RevisionConflict
from aera.ui import services


def _id(*parts):
    return uuid5(NAMESPACE_URL, "|".join(parts)).hex


def _cmd(label):
    """Command IDs are UUIDs in this codebase; derive a stable one per test label."""
    return str(uuid5(NAMESPACE_URL, "command|" + label))


class ControlledLedgerEngine:
    """Labelled test double: keeps the chart and postings as JSON bytes. NOT GnuCash, and not a ledger."""

    def __init__(self):
        self.operations = []

    @staticmethod
    def _load(payload):
        return json.loads(payload.decode("utf-8"))

    @staticmethod
    def _dump(state):
        return json.dumps(state, sort_keys=True).encode("utf-8")

    @staticmethod
    def _view(state):
        company = state["company_id"]
        views = tuple(AccountView(a["id"], company, "USD", 100, a["type"], a["placeholder"])
                      for a in state["accounts"])
        return BookView(company, "USD", 100, views)

    @staticmethod
    def _details(state):
        accounts = [dict(a, currency="USD", fraction=100, hidden=False) for a in state["accounts"]]
        transactions = [{"id": "tx-" + p.get("command_id", str(i)),
                         "splits": [{"account_id": s["account_id"], "memo": s.get("memo", "")}
                                    for s in p.get("splits", [])]}
                        for i, p in enumerate(state.get("postings", []))]
        return {"accounts": sorted(accounts, key=lambda a: a["id"]), "transactions": transactions,
                "balances": {a["id"]: {"num": 0, "denom": 1} for a in state["accounts"]}}

    def create(self, profile, template):
        company = profile.company_id
        root = {"id": _id(company, "root"), "name": profile.name, "code": "",
                "description": "Aera company " + company, "type": "ROOT", "parent_id": None,
                "placeholder": True}
        accounts = [root]
        ids = {None: root["id"]}
        for item in template:
            ids[item.code] = _id(company, item.code)
            accounts.append({"id": ids[item.code], "name": item.name, "code": item.code, "description": "",
                             "type": item.account_type, "parent_id": ids[item.parent_code],
                             "placeholder": item.placeholder})
        state = {"company_id": company, "accounts": accounts}
        return NativeResult(self._dump(state), self._view(state), None, self._details(state))

    def inspect(self, payload, metadata):
        state = self._load(payload)
        return NativeResult(payload, self._view(state), None, self._details(state))

    def create_account(self, payload, metadata, spec):
        self.operations.append("create_account")
        state = self._load(payload)
        new_id = _id(state["company_id"], "new", spec["name"], spec["code"], str(len(state["accounts"])))
        state["accounts"].append({"id": new_id, "name": spec["name"], "code": spec["code"],
                                  "description": spec["description"], "type": spec["account_type"],
                                  "parent_id": spec["parent_id"], "placeholder": spec["placeholder"]})
        return NativeResult(self._dump(state), self._view(state), None, self._details(state), new_id)

    def post(self, payload, metadata, posting):
        state = self._load(payload)
        state.setdefault("postings", []).append(posting.as_dict())
        identity = str(uuid5(NAMESPACE_URL, "tx|" + posting.command_id))
        return NativeResult(self._dump(state), self._view(state), identity, self._details(state))

    def update_account(self, payload, metadata, account_id, changes):
        self.operations.append("update_account")
        state = self._load(payload)
        for account in state["accounts"]:
            if account["id"] == account_id:
                for key, value in changes.items():
                    account["type" if key == "account_type" else key] = value
        return NativeResult(self._dump(state), self._view(state), None, self._details(state), account_id)

    def delete_account(self, payload, metadata, account_id):
        self.operations.append("delete_account")
        state = self._load(payload)
        state["accounts"] = [a for a in state["accounts"] if a["id"] != account_id]
        return NativeResult(self._dump(state), self._view(state), None, self._details(state), account_id)


class ControlledAccountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = ControlledLedgerEngine()
        self.path = self.folder / "Controlled.aera"
        CompanyService(self.engine).create(self.path, name="Controlled synthetic")
        self.store = CompanyStore(self.path)
        self.company_id = self.store.read().metadata["company_id"]
        self.service = CompanyService(self.engine)

    def _template_id(self, code):
        return _id(self.company_id, code)

    def test_create_saves_chart_types_and_cash_accounts(self):
        chart = chart_records.read_chart(self.store)
        types = {a["account_id"]: a["account_type"] for a in chart["accounts"]}
        self.assertEqual(types[self._template_id("1010")], "BANK")
        self.assertEqual(types[self._template_id("1000")], "ASSET")
        self.assertNotIn(chart["root_id"], types)
        self.assertEqual(len(chart["root_id"]), 32)
        self.assertEqual(sorted(chart["cash_accounts"]),
                         sorted([self._template_id("1010"), self._template_id("1020")]))

    def test_create_account_publishes_and_saves_chart(self):
        receipt = self.service.create_account(
            self.path, command_id=_cmd("c-1"), name="Savings bank", account_type="BANK",
            parent_id=self._template_id("1000"), code="1040", expected_generation=0,
            actor="synthetic-test", approved=True)
        self.assertEqual(receipt.generation, 1)
        chart = chart_records.read_chart(self.store)
        self.assertIn(receipt.native_transaction_id, {a["account_id"] for a in chart["accounts"]})
        self.assertIn(receipt.native_transaction_id, chart["cash_accounts"])

    def test_retry_with_same_command_returns_same_receipt_without_second_account(self):
        kwargs = dict(command_id=_cmd("c-retry"), name="Petty cash", account_type="CASH",
                      parent_id=self._template_id("1000"), code="1050", actor="synthetic-test", approved=True)
        first = self.service.create_account(self.path, expected_generation=0, **kwargs)
        second = self.service.create_account(self.path, expected_generation=0, **kwargs)
        self.assertEqual(first, second)
        self.assertEqual(self.engine.operations.count("create_account"), 1)
        self.assertEqual(CompanyStore(self.path).read().generation, 1)

    def test_reused_command_id_with_other_content_conflicts(self):
        self.service.create_account(self.path, command_id=_cmd("c-same"), name="A", account_type="BANK",
                                    parent_id=self._template_id("1000"), expected_generation=0,
                                    actor="synthetic-test", approved=True)
        with self.assertRaises(IdempotencyConflict):
            self.service.create_account(self.path, command_id=_cmd("c-same"), name="B", account_type="BANK",
                                        parent_id=self._template_id("1000"), expected_generation=0,
                                        actor="synthetic-test", approved=True)

    def test_stale_generation_is_refused_and_nothing_changes(self):
        before = self.path.read_bytes()
        with self.assertRaises(RevisionConflict):
            self.service.create_account(self.path, command_id=_cmd("c-stale"), name="Late", account_type="BANK",
                                        parent_id=self._template_id("1000"), expected_generation=5,
                                        actor="synthetic-test", approved=True)
        self.assertEqual(self.engine.operations, [])
        self.assertEqual(self.path.read_bytes(), before)

    def test_refuses_without_approval_or_actor(self):
        for kwargs in ({"approved": False, "actor": "synthetic-test"}, {"approved": True, "actor": " "}):
            with self.assertRaises((PermissionError, ValueError)):
                self.service.create_account(self.path, command_id=_cmd("c-noauth"), name="X", account_type="BANK",
                                            parent_id=self._template_id("1000"), expected_generation=0,
                                            **kwargs)
        self.assertEqual(self.engine.operations, [])

    def test_validation_refuses_bad_requests_before_the_engine(self):
        bad = [
            dict(name="", account_type="BANK", parent_id=self._template_id("1000")),
            dict(name="X", account_type="ROOT", parent_id=self._template_id("1000")),
            dict(name="X", account_type="BANK", parent_id="not-an-id"),
            dict(name="X" * 201, account_type="BANK", parent_id=self._template_id("1000")),
            dict(name="X", account_type="BANK", parent_id=self._template_id("1000"), placeholder="yes"),
        ]
        for index, kwargs in enumerate(bad):
            with self.assertRaises(ValueError):
                self.service.create_account(self.path, command_id=_cmd(f"c-bad-{index}"), expected_generation=0,
                                            actor="synthetic-test", approved=True, **kwargs)
        self.assertEqual(self.engine.operations, [])

    def test_duplicate_code_and_unknown_parent_are_refused(self):
        with self.assertRaises(ValueError):
            self.service.create_account(self.path, command_id=_cmd("c-dup"), name="Dup", account_type="BANK",
                                        parent_id=self._template_id("1000"), code="1010",
                                        expected_generation=0, actor="synthetic-test", approved=True)
        with self.assertRaises(ValueError):
            self.service.create_account(self.path, command_id=_cmd("c-noparent"), name="Orphan", account_type="BANK",
                                        parent_id="f" * 32, expected_generation=0,
                                        actor="synthetic-test", approved=True)
        self.assertEqual(self.engine.operations, [])

    def test_update_renames_and_saves_chart(self):
        target = self._template_id("1020")
        receipt = self.service.update_account(self.path, command_id=_cmd("u-1"), account_id=target,
                                              changes={"name": "Till cash"}, expected_generation=0,
                                              actor="synthetic-test", approved=True)
        self.assertEqual(receipt.native_transaction_id, target)
        chart = chart_records.read_chart(self.store)
        self.assertEqual({a["account_id"]: a["name"] for a in chart["accounts"]}[target], "Till cash")

    def test_update_refuses_root_unknown_account_and_bad_fields(self):
        root = chart_records.read_chart(self.store)["root_id"]
        with self.assertRaises(ValueError):
            self.service.update_account(self.path, command_id=_cmd("u-root"), account_id=root,
                                        changes={"name": "Renamed"}, expected_generation=0,
                                        actor="synthetic-test", approved=True)
        with self.assertRaises(ValueError):
            self.service.update_account(self.path, command_id=_cmd("u-none"), account_id="e" * 32,
                                        changes={"name": "Ghost"}, expected_generation=0,
                                        actor="synthetic-test", approved=True)
        with self.assertRaises(ValueError):
            self.service.update_account(self.path, command_id=_cmd("u-field"), account_id=self._template_id("1020"),
                                        changes={"unknown_field": True}, expected_generation=0,
                                        actor="synthetic-test", approved=True)
        with self.assertRaises(ValueError):
            self.service.update_account(self.path, command_id=_cmd("u-badph"), account_id=self._template_id("1020"),
                                        changes={"placeholder": "yes"}, expected_generation=0,
                                        actor="synthetic-test", approved=True)
        self.assertEqual(self.engine.operations, [])

    def test_move_account_to_another_parent_updates_the_saved_chart(self):
        account = self.service.create_account(self.path, command_id=_cmd("m-base"), name="Petty cash",
                                              account_type="CASH", parent_id=self._template_id("1000"),
                                              code="1050", expected_generation=0, actor="synthetic-test",
                                              approved=True).native_transaction_id
        other_parent = self._template_id("2000")  # a placeholder group in another section
        receipt = self.service.update_account(self.path, command_id=_cmd("m-1"), account_id=account,
                                              changes={"parent_id": other_parent}, expected_generation=1,
                                              actor="synthetic-test", approved=True)
        self.assertEqual(receipt.native_transaction_id, account)
        chart = chart_records.read_chart(self.store)
        moved = next(a for a in chart["accounts"] if a["account_id"] == account)
        self.assertEqual(moved["parent_id"], other_parent)

    def test_move_refuses_self_descendant_and_unknown_parent(self):
        parent = self._template_id("1000")
        child = self._template_id("1010")
        for index, target in enumerate((parent, child, "f" * 32)):
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    self.service.update_account(self.path, command_id=_cmd(f"m-bad-{index}"),
                                                account_id=parent, changes={"parent_id": target},
                                                expected_generation=0, actor="synthetic-test", approved=True)
        self.assertEqual(self.engine.operations, [])

    def test_placeholder_can_be_set_on_an_empty_account_and_is_refused_after_posting(self):
        from aera.models import PostingCommand, SplitInput
        new_id = self.service.create_account(self.path, command_id=_cmd("p-base"), name="Rent",
                                             account_type="EXPENSE", parent_id=self._template_id("5000"),
                                             code="5999", expected_generation=0, actor="synthetic-test",
                                             approved=True).native_transaction_id
        self.service.update_account(self.path, command_id=_cmd("p-on"), account_id=new_id,
                                    changes={"placeholder": True}, expected_generation=1,
                                    actor="synthetic-test", approved=True)
        chart = chart_records.read_chart(self.store)
        self.assertTrue(next(a for a in chart["accounts"] if a["account_id"] == new_id)["placeholder"])
        other = self.service.create_account(self.path, command_id=_cmd("p-other"), name="Office rent",
                                            account_type="EXPENSE", parent_id=self._template_id("5000"),
                                            code="5998", expected_generation=2, actor="synthetic-test",
                                            approved=True).native_transaction_id
        company = self.store.read().metadata["company_id"]
        command = PostingCommand(_cmd("p-post"), company, "2026-03-01", "USD", "Synthetic rent",
                                 (SplitInput(other, "10.00"), SplitInput(self._template_id("1010"), "-10.00")))
        self.service.post(self.path, command, expected_generation=3, actor="synthetic-test", approved=True)
        with self.assertRaises(ValueError) as raised:
            self.service.update_account(self.path, command_id=_cmd("p-bad"), account_id=other,
                                        changes={"placeholder": True}, expected_generation=4,
                                        actor="synthetic-test", approved=True)
        self.assertIn("postings", str(raised.exception))

    def test_delete_empty_account_and_refuse_parent_root_or_account_with_postings(self):
        from aera.models import PostingCommand, SplitInput
        new_id = self.service.create_account(self.path, command_id=_cmd("d-base"), name="Old savings",
                                             account_type="BANK", parent_id=self._template_id("1000"),
                                             code="1060", expected_generation=0, actor="synthetic-test",
                                             approved=True).native_transaction_id
        receipt = self.service.delete_account(self.path, command_id=_cmd("d-go"), account_id=new_id,
                                              expected_generation=1, actor="synthetic-test", approved=True)
        self.assertEqual(receipt.native_transaction_id, new_id)
        chart = chart_records.read_chart(self.store)
        self.assertNotIn(new_id, {a["account_id"] for a in chart["accounts"]})
        self.assertEqual(self.engine.operations[-1], "delete_account")
        root = chart["root_id"]
        for index, (account_id, gen) in enumerate(((self._template_id("1000"), 2), (root, 2))):
            with self.subTest(kind="refuse", account=account_id):
                with self.assertRaises(ValueError):
                    self.service.delete_account(self.path, command_id=_cmd(f"d-bad-{index}"),
                                                account_id=account_id, expected_generation=gen,
                                                actor="synthetic-test", approved=True)
        used = self.service.create_account(self.path, command_id=_cmd("d-used"), name="Used bank",
                                           account_type="BANK", parent_id=self._template_id("1000"),
                                           code="1070", expected_generation=2, actor="synthetic-test",
                                           approved=True).native_transaction_id
        company = self.store.read().metadata["company_id"]
        command = PostingCommand(_cmd("d-post"), company, "2026-03-02", "USD", "Synthetic receipt",
                                 (SplitInput(used, "5.00"), SplitInput(self._template_id("4100"), "-5.00")))
        self.service.post(self.path, command, expected_generation=3, actor="synthetic-test", approved=True)
        deletes_before = self.engine.operations.count("delete_account")
        with self.assertRaises(ValueError) as raised:
            self.service.delete_account(self.path, command_id=_cmd("d-used-go"), account_id=used,
                                        expected_generation=4, actor="synthetic-test", approved=True)
        self.assertIn("postings", str(raised.exception))
        self.assertEqual(self.engine.operations.count("delete_account"), deletes_before)
        chart = chart_records.read_chart(CompanyStore(self.path))
        self.assertIn(used, {a["account_id"] for a in chart["accounts"]})


class ReadBackAdapterTests(unittest.TestCase):
    """Runs the real GnuCashEngine read-back checks against a worker response that does not match."""

    def test_adapter_rejects_account_whose_reopened_fields_differ(self):
        from aera.engine import GnuCashEngine
        from aera.engine import NativeResult as Result

        class Adapter(GnuCashEngine):
            def __init__(self, candidate):
                super().__init__(Path(__file__).parent / "unused-python", Path(__file__).parent / "unused-stage",
                                 module_paths=(), dll_paths=())
                self.candidate = candidate

            def _run(self, operation, metadata, payload, **arguments):
                return self.candidate

        company = "11111111-1111-4111-8111-111111111111"
        root, new = "c" * 32, "d" * 32
        accounts = [
            {"id": root, "name": "Synthetic", "code": "", "description": "Aera company " + company,
             "type": "ROOT", "parent_id": None, "currency": "USD", "fraction": 100,
             "placeholder": True, "hidden": False},
            {"id": new, "name": "Wrong name", "code": "1040", "description": "", "type": "BANK",
             "parent_id": root, "currency": "USD", "fraction": 100, "placeholder": False, "hidden": False}]
        book = BookView(company, "USD", 100, (AccountView(root, company, "USD", 100, "ROOT", True),
                                              AccountView(new, company, "USD", 100, "BANK")))
        details = {"accounts": accounts, "transactions": [], "balances": {},
                   "runtime": {"name": "GnuCash"}}
        spec = {"name": "Savings", "code": "1040", "description": "", "account_type": "BANK",
                "parent_id": root, "placeholder": False}
        adapter = Adapter(Result(b"CANDIDATE", book, None, details, new))
        with self.assertRaises(NativeEngineError):
            adapter.create_account(b"PAYLOAD", {"company_id": company, "currency": "USD", "fraction": 100,
                                                "name": "Synthetic"}, spec)


class ReportsFromSavedChartTests(unittest.TestCase):
    def test_real_company_profit_and_loss_uses_the_saved_chart(self):
        from aera.models import PostingCommand, SplitInput
        from aera.postings import post_and_record
        from aera.ui import report_view
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "Reports.aera"
        engine = ControlledLedgerEngine()
        CompanyService(engine).create(path, name="Reports")
        ws = services.open_company(path, engine)
        company = CompanyStore(path).read().metadata["company_id"]
        bank, sales = _id(company, "1010"), _id(company, "4100")
        command = PostingCommand(_cmd("synthetic-receipt"), company, "2026-03-01", "USD", "Synthetic receipt",
                                 (SplitInput(bank, "125.25"), SplitInput(sales, "-125.25")))
        post_and_record(ws.service, path, command, actor="synthetic-test")
        result = services.run_report(ws, "profit_and_loss", "2026-01-01", "2026-12-31")
        self.assertEqual(result.state, "ok", result.reason)
        self.assertNotIn("account types", result.reason)
        self.assertFalse(ws.demo)


class ServiceChartTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_engineless_company_refuses_account_change(self):
        path = self.folder / "Plain.aera"
        CompanyService(ControlledLedgerEngine()).create(path, name="Plain")
        ws = services.open_company(path, None)
        with self.assertRaises(AccountChangeRefused) as raised:
            services.change_account(ws, "create", name="X", account_type="BANK", parent_id="a" * 32)
        self.assertIn("no native engine", str(raised.exception))
        self.assertEqual(path.read_bytes(), (self.folder / "Plain.aera").read_bytes())

    def test_real_company_reads_saved_types_and_cash_accounts(self):
        path = self.folder / "Chart.aera"
        engine = ControlledLedgerEngine()
        CompanyService(engine).create(path, name="Chart")
        ws = services.open_company(path, engine)
        data = services.read_accounts(ws)
        self.assertIn("BANK", data["types"].values())
        self.assertTrue(data["names"])
        _types, _names, cash = services.company_types(ws)
        self.assertTrue(cash)

    def test_company_without_saved_chart_has_no_types(self):
        path = self.folder / "Old.aera"
        engine = ControlledLedgerEngine()
        CompanyService(engine).create(path, name="Old")
        store = CompanyStore(path)
        state = load_state(store)
        state.pop("chart", None)
        store.save_records(encode_records(state))
        ws = services.open_company(path, engine)
        self.assertEqual(services.read_accounts(ws)["types"], {})


if __name__ == "__main__":
    unittest.main()
