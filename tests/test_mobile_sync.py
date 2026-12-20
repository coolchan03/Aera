"""Mobile sync core: pack format, three-way merge and apply on a controlled test double.

The engine here keeps accounts and transactions as JSON. It is NOT GnuCash and not a ledger.
Synthetic data only. Native GnuCash is not run by these tests.
"""
import json
import tempfile
import unittest
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from aera import mobile_sync
from aera.arap_posting import Link, _save_link
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.engine import NativeResult
from aera.models import PostingCommand, SplitInput
from aera.mobile_sync import MobileSyncConflict, MobileSyncError
from aera.party_book import create_document, record_payment, save_party
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, run_payroll
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
ROOT = "c" * 32
NOW = "2026-12-19T12:00:00+00:00"
ACCOUNTS = (
    {"id": ROOT, "name": "Root", "code": "", "type": "ROOT", "parent_id": None, "placeholder": True},
    {"id": BANK, "name": "Checking", "code": "1000", "type": "BANK", "parent_id": ROOT, "placeholder": False},
    {"id": INCOME, "name": "Sales", "code": "4000", "type": "INCOME", "parent_id": ROOT, "placeholder": False},
)


class LedgerDouble(DemoEngine):
    """Controlled test double: JSON list of transactions. It is NOT GnuCash."""

    @staticmethod
    def _load(payload):
        return json.loads(payload.decode("utf-8"))["transactions"]

    @staticmethod
    def _bytes(transactions):
        return json.dumps({"transactions": transactions}, sort_keys=True).encode("utf-8")

    @staticmethod
    def _splits(posting):
        return [{"id": uuid4().hex, "account_id": s.account_id, "value": {"num": s.value_minor, "denom": 100},
                 "memo": s.memo, "reconcile": "n", "reconciled_at": ""} for s in posting.splits]

    def _result(self, transactions, metadata, transaction_id=None):
        details = {"accounts": [dict(a) for a in ACCOUNTS], "transactions": transactions}
        return NativeResult(self._bytes(transactions), self.view(metadata), transaction_id, details)

    def create(self, profile, template):
        return self._result([], asdict(profile))

    def inspect(self, payload, metadata):
        return self._result(self._load(payload), metadata)

    def post(self, payload, metadata, posting):
        rows = self._load(payload)
        txn_id = uuid4().hex
        rows.append({"id": txn_id, "posted_on": posting.posted_on.isoformat(), "number": "",
                     "description": posting.description, "splits": self._splits(posting)})
        return self._result(rows, metadata, txn_id)

    def edit_transaction(self, payload, metadata, transaction_id, posting, *, override_reconciled):
        rows = [{"id": transaction_id, "posted_on": posting.posted_on.isoformat(), "number": "",
                 "description": posting.description, "splits": self._splits(posting)}
                if t["id"] == transaction_id else t for t in self._load(payload)]
        return self._result(rows, metadata)

    def delete_transaction(self, payload, metadata, transaction_id, *, override_reconciled):
        rows = [t for t in self._load(payload) if t["id"] != transaction_id]
        return self._result(rows, metadata)


def txn(txn_id, description="Synthetic", day="2026-03-02", amount="10.00", memo=""):
    return {"id": txn_id, "date": day, "number": "", "description": description, "splits": [
        {"account_id": BANK, "amount": amount, "memo": memo},
        {"account_id": INCOME, "amount": f"{-Decimal(amount):.2f}", "memo": ""}]}


def pack_doc(transactions=(), deleted=(), revision="r1", base_revision=""):
    return {"format": mobile_sync.FORMAT, "company": {"name": "Synthetic", "currency": "USD"},
            "revision": revision, "base_revision": base_revision, "exported_at": NOW,
            "accounts": [{"id": BANK, "name": "Checking", "type": "BANK", "parent_id": "", "placeholder": False},
                         {"id": INCOME, "name": "Sales", "type": "INCOME", "parent_id": "", "placeholder": False}],
            "transactions": list(transactions), "deleted_transactions": list(deleted)}


def snapshot(*transactions):
    return {"accounts": pack_doc()["accounts"], "transactions": list(transactions)}


def doc_item(**overrides):
    row = {"id": "INV-0001", "number": "INV-0001", "party_id": "p1", "party_name": "Synthetic Customer",
           "date": "2026-01-05", "due_date": "2026-02-04", "status": "open",
           "total": "500.00", "balance": "500.00"}
    row.update(overrides)
    return row


def pay_item(**overrides):
    row = {"id": "RUN-1", "period_end": "2026-02-15", "year": 2026, "employee_count": 2,
           "gross": "3000.00", "net": "2500.00", "employee_taxes": "500.00", "employer_taxes": "100.00"}
    row.update(overrides)
    return row


def old_snapshot(*transactions):
    return {"accounts": pack_doc()["accounts"], "transactions": list(transactions),
            "invoices": [], "bills": [], "payroll": []}


class PureValidationTests(unittest.TestCase):
    def test_valid_pack_round_trips_through_json(self):
        pack = pack_doc([txn("t1")])
        text = mobile_sync.pack_to_json(pack)
        self.assertEqual(mobile_sync.parse_pack(text), mobile_sync.validate_pack(pack))
        self.assertEqual(json.loads(text)["format"], "aera.mobile-sync/v1")

    def test_bad_packs_are_refused(self):
        good = pack_doc([txn("t1")])
        cases = []
        cases.append(("not json", "{nope"))
        for change in (
            lambda p: p.update(format="other/v1"),
            lambda p: p.update(accounts="x"),
            lambda p: p.update(transactions=[dict(txn("t1"), date="2026-13-40")]),
            lambda p: p.update(transactions=[dict(txn("t1"), date="2026-3-2")]),
            lambda p: p.update(transactions=[txn("t1"), txn("t1")]),
            lambda p: p.update(transactions=[dict(txn("t1"), splits=[{"account_id": BANK, "amount": "10.00", "memo": ""}])]),
            lambda p: p.update(transactions=[dict(txn("t1"), splits=[
                {"account_id": BANK, "amount": "10.00", "memo": ""},
                {"account_id": INCOME, "amount": "-9.00", "memo": ""}])]),
            lambda p: p.update(transactions=[dict(txn("t1"), splits=[
                {"account_id": BANK, "amount": "10.5", "memo": ""},
                {"account_id": INCOME, "amount": "-10.50", "memo": ""}])]),
            lambda p: p.update(transactions=[dict(txn("t1"), splits=[
                {"account_id": BANK, "amount": "-0.00", "memo": ""},
                {"account_id": INCOME, "amount": "0.00", "memo": ""}])]),
            lambda p: p.update(transactions=[dict(txn("t1"), splits=[
                {"account_id": "f" * 32, "amount": "10.00", "memo": ""},
                {"account_id": INCOME, "amount": "-10.00", "memo": ""}])]),
            lambda p: p.update(transactions=[dict(txn("t1"), extra=1)]),
            lambda p: p.update(deleted_transactions=["t1"]),
            lambda p: p.update(deleted_transactions=["t1", "t1"]),
            lambda p: p.update(revision=""),
            lambda p: p.pop("company"),
            lambda p: p.update(unknown=True),
            lambda p: p.update(invoices="x"),
            lambda p: p.update(invoices=[{"id": "INV-1"}]),
            lambda p: p.update(invoices=[doc_item(total="12.5")]),
            lambda p: p.update(invoices=[doc_item(total="12.50", extra=1)]),
            lambda p: p.update(invoices=[doc_item(date="2026-13-01")]),
            lambda p: p.update(invoices=[doc_item(due_date="03/04/2026")]),
            lambda p: p.update(invoices=[doc_item(), doc_item()]),
            lambda p: p.update(bills=[doc_item(id="BILL-1", balance="abc")]),
            lambda p: p.update(payroll=[{"id": "RUN-1"}]),
            lambda p: p.update(payroll=[pay_item(year=2025)]),
            lambda p: p.update(payroll=[pay_item(employee_count=-1)]),
            lambda p: p.update(payroll=[pay_item(employee_count=True)]),
            lambda p: p.update(payroll=[pay_item(gross="1.005")]),
            lambda p: p.update(payroll=[pay_item(extra="x")]),
            lambda p: p.update(payroll=[pay_item(), pay_item()]),
        ):
            bad = json.loads(json.dumps(good))
            change(bad)
            with self.assertRaises(MobileSyncError):
                mobile_sync.validate_pack(bad)
        with self.assertRaises(MobileSyncError):
            mobile_sync.parse_pack(cases[0][1])

    def test_money_is_exact_to_the_cent(self):
        self.assertEqual(mobile_sync.money("12.30"), Decimal("12.30"))
        self.assertEqual(mobile_sync.money("-5"), Decimal("-5.00"))
        for bad in ("1.005", "abc", True, "NaN"):
            with self.assertRaises(MobileSyncError):
                mobile_sync.money(bad)


class MergeTests(unittest.TestCase):
    def test_only_mobile_changes_become_operations(self):
        base = snapshot(txn("t1", "Old"), txn("t2"), txn("t3"))
        desktop = json.loads(json.dumps(base))
        incoming = pack_doc([txn("t1", "Phone edit"), txn("t2"),
                             txn("m-1", "Phone new", "2026-03-09", "5.00")], deleted=["t3"],
                            base_revision="r1")
        result = mobile_sync.merge(base, desktop, incoming)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual([(op["action"], op["id"]) for op in result["operations"]],
                         [("add", "m-1"), ("update", "t1"), ("delete", "t3")])
        self.assertEqual(result["operations"][1]["transaction"]["description"], "Phone edit")

    def test_desktop_change_is_kept_when_phone_did_not_touch_it(self):
        base = snapshot(txn("t1", "Old"), txn("t2"))
        desktop = snapshot(txn("t1", "Desktop edit"), txn("t2"), txn("t9", "Desktop new"))
        incoming = pack_doc([txn("t1", "Old"), txn("t2", "Phone edit of t2")], base_revision="r1")
        result = mobile_sync.merge(base, desktop, incoming)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual([(op["action"], op["id"]) for op in result["operations"]], [("update", "t2")])
        self.assertEqual(result["kept_desktop"], ["t1"])

    def test_both_changed_the_same_way_is_not_a_conflict(self):
        base = snapshot(txn("t1", "Old"))
        desktop = snapshot(txn("t1", "Same edit"))
        incoming = pack_doc([txn("t1", "Same edit")], base_revision="r1")
        result = mobile_sync.merge(base, desktop, incoming)
        self.assertEqual(result["operations"], [])
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["skipped"], ["t1"])

    def test_both_changed_differently_is_a_conflict(self):
        base = snapshot(txn("t1", "Old"))
        desktop = snapshot(txn("t1", "Desktop edit"))
        incoming = pack_doc([txn("t1", "Phone edit")], base_revision="r1")
        result = mobile_sync.merge(base, desktop, incoming)
        self.assertEqual(result["operations"], [])
        self.assertEqual([c["id"] for c in result["conflicts"]], ["t1"])

    def test_phone_delete_against_desktop_edit_and_phone_edit_against_desktop_delete_conflict(self):
        base = snapshot(txn("t1", "Old"), txn("t2", "Old two"))
        desktop = snapshot(txn("t1", "Desktop edit"))
        incoming = pack_doc([txn("t2", "Phone edit")], deleted=["t1"], base_revision="r1")
        result = mobile_sync.merge(base, desktop, incoming)
        self.assertEqual(result["operations"], [])
        self.assertEqual(sorted(c["id"] for c in result["conflicts"]), ["t1", "t2"])

    def test_deleting_a_transaction_the_phone_never_saw_conflicts(self):
        base = snapshot(txn("t1"))
        desktop = snapshot(txn("t1"), txn("desk-1"))
        incoming = pack_doc([txn("t1")], deleted=["desk-1"], base_revision="r1")
        result = mobile_sync.merge(base, desktop, incoming)
        self.assertEqual([c["id"] for c in result["conflicts"]], ["desk-1"])

    def test_number_is_not_part_of_the_comparison(self):
        base = snapshot(txn("t1"))
        desktop = snapshot(txn("t1"))
        changed = txn("t1")
        changed["number"] = "1001"
        result = mobile_sync.merge(base, desktop, pack_doc([changed], base_revision="r1"))
        self.assertEqual(result["operations"], [])
        self.assertEqual(result["conflicts"], [])


class SyncStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "mobile-sync.aera"
        self.engine = LedgerDouble()
        self.service = CompanyService(self.engine)
        self.service.create(self.path, name="Synthetic Mobile Sync")
        self.store = CompanyStore(self.path)
        self.company_id = self.store.read().metadata["company_id"]
        self.receipt_1 = self._post("10.00", "Synthetic sale one", "2026-03-02")
        self.receipt_2 = self._post("20.00", "Synthetic sale two", "2026-03-05")
        self.id_1 = self.receipt_1.native_transaction_id
        self.id_2 = self.receipt_2.native_transaction_id

    def _post(self, amount, description, day):
        return post_and_record(self.service, self.path, PostingCommand(
            str(uuid4()), self.company_id, day, "USD", description,
            (SplitInput(BANK, amount), SplitInput(INCOME, f"-{amount}"))), actor="synthetic-test")

    def _native(self):
        snapshot = self.store.read()
        return self.engine.inspect(snapshot.native_payload, snapshot.metadata).details["transactions"]

    def _export(self):
        return mobile_sync.export_pack(self.store, service=self.service, now=NOW)

    def _phone_return(self, pack):
        """What the phone app sends back after opening the desktop export."""
        returned = {"format": pack["format"], "company": pack["company"], "revision": pack["revision"],
                    "base_revision": pack["revision"], "exported_at": NOW, "accounts": pack["accounts"],
                    "transactions": json.loads(json.dumps(pack["transactions"])),
                    "deleted_transactions": []}
        for key in ("invoices", "bills", "payroll"):
            if key in pack:
                returned[key] = json.loads(json.dumps(pack[key]))
        return returned

    def _add_read_only_data(self):
        customer = save_party(self.store, {"kind": "customer", "name": "Synthetic Customer",
                                           "address": "1 Main St", "email": "", "phone": "",
                                           "default_terms": ""})["id"]
        vendor = save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor",
                                         "address": "9 Vendor Way", "email": "", "phone": "",
                                         "default_terms": ""})["id"]
        invoice = create_document(self.store, "AR", customer, "500.00", "2026-01-05")
        record_payment(self.store, invoice, "300.00", "2026-03-10")
        create_document(self.store, "AP", vendor, "400.00", "2026-01-06")
        w4 = W4Inputs(step2_box=False, step3=Decimal("0"), step4a=Decimal("0"), step4b=Decimal("0"),
                      step4c=Decimal("0"))
        employees = [EmployeeInput(employee_id=f"E-{n}", name=f"Synthetic {n}", state="TX",
                                   filing_status="single", pay_periods=26, regular_hours=None,
                                   overtime_hours=Decimal("0"), hourly_rate=None,
                                   salary=Decimal("2000.00"), overtime_threshold=Decimal("40"),
                                   overtime_multiplier=Decimal("1.5"), w4=w4, pretax=(), posttax=(),
                                   prior_ss=Decimal("0"), prior_medicare=Decimal("0"),
                                   prior_futa=Decimal("0")) for n in (1, 2)]
        save_pay_run(self.store, run_payroll("RUN-1", date(2026, 2, 15), employees, "Preparer",
                                            2026, StateRules()))

    def test_export_pack_has_the_agreed_format(self):
        pack = self._export()
        self.assertEqual(pack["format"], "aera.mobile-sync/v1")
        self.assertEqual(pack["invoices"], [])
        self.assertEqual(pack["bills"], [])
        self.assertEqual(pack["payroll"], [])
        for section in ("invoices", "bills", "payroll"):
            self.assertIn(section, self._phone_return(pack))
        self.assertEqual(pack["base_revision"], "")
        self.assertEqual(pack["company"], {"name": "Synthetic Mobile Sync", "currency": "USD"})
        self.assertEqual([a["name"] for a in pack["accounts"]], ["Checking", "Sales"])
        self.assertEqual([t["id"] for t in pack["transactions"]], [self.id_1, self.id_2])
        self.assertEqual(pack["transactions"][0]["splits"],
                         [{"account_id": BANK, "amount": "10.00", "memo": ""},
                          {"account_id": INCOME, "amount": "-10.00", "memo": ""}])
        status = mobile_sync.sync_status(self.store)
        self.assertEqual(status["revisions"], [pack["revision"]])
        self.assertIsNone(status["last_import"])

    def test_round_trip_applies_add_update_and_delete(self):
        pack = self._phone_return(self._export())
        edited = next(t for t in pack["transactions"] if t["id"] == self.id_1)
        edited["description"] = "Edited on phone"
        edited["date"] = "2026-03-03"
        edited["splits"] = [{"account_id": BANK, "amount": "12.00", "memo": "phone"},
                            {"account_id": INCOME, "amount": "-12.00", "memo": ""}]
        pack["transactions"] = [t for t in pack["transactions"] if t["id"] != self.id_2]
        pack["transactions"].append({"id": "m-1", "date": "2026-03-06", "number": "77",
                                     "description": "Phone expense", "splits": [
                                         {"account_id": BANK, "amount": "-5.00", "memo": ""},
                                         {"account_id": INCOME, "amount": "5.00", "memo": ""}]})
        pack["deleted_transactions"] = [self.id_2]
        result = mobile_sync.import_pack(self.store, json.dumps(pack), service=self.service, now=NOW)
        self.assertEqual(result["posted"], ["m-1"])
        self.assertEqual(result["updated"], [self.id_1])
        self.assertEqual(result["deleted"], [self.id_2])
        self.assertEqual(result["kept_desktop"], [])
        rows = {t["id"]: t for t in self._native()}
        self.assertEqual(sorted(rows), sorted([self.id_1, self.engine.inspect(
            self.store.read().native_payload, self.store.read().metadata).details["transactions"][1]["id"]]))
        self.assertEqual(rows[self.id_1]["description"], "Edited on phone")
        self.assertEqual(rows[self.id_1]["posted_on"], "2026-03-03")
        self.assertEqual(rows[self.id_1]["splits"][0]["value"], {"num": 1200, "denom": 100})
        self.assertEqual(rows[self.id_1]["splits"][0]["memo"], "phone")
        added = next(t for t in rows.values() if t["id"] != self.id_1)
        self.assertEqual(added["description"], "Phone expense")
        self.assertEqual(added["posted_on"], "2026-03-06")
        audit = load_state(self.store)["audit"]
        self.assertEqual(sorted((a["action"], a["reason"]) for a in audit),
                         [("delete", "Changed on the mobile app"), ("edit", "Changed on the mobile app")])
        last = mobile_sync.sync_status(self.store)["last_import"]
        self.assertTrue(last["ok"])
        self.assertEqual((last["posted"], last["updated"], last["deleted"]), (1, 1, 1))

        # Importing the same file again changes nothing and posts no duplicate.
        again = mobile_sync.import_pack(self.store, json.dumps(pack), service=self.service, now=NOW)
        self.assertEqual((again["posted"], again["updated"], again["deleted"]), ([], [], []))
        self.assertEqual(sorted(again["skipped"]), sorted(["m-1", self.id_1, self.id_2]))
        self.assertEqual(len(self._native()), 2)

    def test_desktop_change_made_after_export_is_kept(self):
        pack = self._phone_return(self._export())
        desktop_new = self._post("7.50", "Desktop new", "2026-03-07")
        edited = next(t for t in pack["transactions"] if t["id"] == self.id_1)
        edited["description"] = "Phone edit"
        result = mobile_sync.import_pack(self.store, pack, service=self.service, now=NOW)
        self.assertEqual(result["updated"], [self.id_1])
        self.assertEqual(result["posted"], [])
        rows = {t["id"]: t for t in self._native()}
        self.assertIn(desktop_new.native_transaction_id, rows)
        self.assertEqual(rows[desktop_new.native_transaction_id]["description"], "Desktop new")
        self.assertEqual(rows[self.id_1]["description"], "Phone edit")
        self.assertEqual(len(rows), 3)

    def test_conflict_is_refused_and_writes_nothing(self):
        pack = self._phone_return(self._export())
        first = next(t for t in pack["transactions"] if t["id"] == self.id_1)
        first["description"] = "Phone edit"
        generation = self.store.read().generation
        self.service.edit_transaction(
            self.path, command_id=str(uuid4()), transaction_id=self.id_1, description="Desktop edit",
            posted_on="2026-03-02", splits=(SplitInput(BANK, "10.00"), SplitInput(INCOME, "-10.00")),
            reason="Desktop change", expected_generation=generation, actor="synthetic-owner", approved=True)
        payload, generation, audit = self.store.read().native_payload, self.store.read().generation, \
            list(load_state(self.store)["audit"])
        with self.assertRaises(MobileSyncConflict) as ctx:
            mobile_sync.import_pack(self.store, pack, service=self.service, now=NOW)
        self.assertEqual([c["id"] for c in ctx.exception.conflicts], [self.id_1])
        self.assertIn("Nothing was changed", str(ctx.exception))
        self.assertEqual((self.store.read().native_payload, self.store.read().generation), (payload, generation))
        self.assertEqual(load_state(self.store)["audit"], audit)
        self.assertIsNone(mobile_sync.sync_status(self.store)["last_import"])

    def test_phone_delete_against_desktop_edit_conflicts(self):
        pack = self._phone_return(self._export())
        pack["transactions"] = [t for t in pack["transactions"] if t["id"] != self.id_1]
        pack["deleted_transactions"] = [self.id_1]
        generation = self.store.read().generation
        self.service.edit_transaction(
            self.path, command_id=str(uuid4()), transaction_id=self.id_1, description="Desktop edit",
            posted_on="2026-03-02", splits=(SplitInput(BANK, "10.00"), SplitInput(INCOME, "-10.00")),
            reason="Desktop change", expected_generation=generation, actor="synthetic-owner", approved=True)
        before = len(self._native())
        with self.assertRaises(MobileSyncConflict):
            mobile_sync.import_pack(self.store, pack, service=self.service, now=NOW)
        self.assertEqual(len(self._native()), before)

    def test_unknown_or_missing_base_revision_is_refused(self):
        pack = self._phone_return(self._export())
        for base in ("", "not-a-known-revision"):
            bad = dict(pack, base_revision=base)
            with self.assertRaises(MobileSyncError) as ctx:
                mobile_sync.import_pack(self.store, bad, service=self.service, now=NOW)
            self.assertRegex(str(ctx.exception), "Export a new sync file from Aera|not made from an Aera export")
        # A desktop export itself has no base revision and is not a phone result.
        with self.assertRaises(MobileSyncError):
            mobile_sync.import_pack(self.store, self._export(), service=self.service)

    def test_account_change_from_phone_is_refused(self):
        pack = self._phone_return(self._export())
        pack["accounts"][0]["name"] = "Renamed on phone"
        with self.assertRaises(MobileSyncConflict) as ctx:
            mobile_sync.import_pack(self.store, pack, service=self.service, now=NOW)
        self.assertEqual(ctx.exception.conflicts[0]["id"], "(accounts)")

    def test_bad_or_unreadable_input_is_refused_and_nothing_changes(self):
        before = self.store.read().generation
        for value in ("{not json", "[]", "{}"):
            with self.assertRaises(MobileSyncError):
                mobile_sync.import_pack(self.store, value, service=self.service, now=NOW)
        self.assertEqual(self.store.read().generation, before)

    def test_linked_document_edit_is_refused_by_the_service_and_nothing_is_written(self):
        _save_link(self.store, Link("INV-1", "AR", "INV-1", "", str(uuid4()), self.id_1, "2026-03-02"))
        pack = self._phone_return(self._export())
        first = next(t for t in pack["transactions"] if t["id"] == self.id_1)
        first["description"] = "Phone edit of linked invoice"
        payload, generation = self.store.read().native_payload, self.store.read().generation
        with self.assertRaises(MobileSyncError) as ctx:
            mobile_sync.import_pack(self.store, pack, service=self.service, now=NOW)
        self.assertIn("invoice INV-1", str(ctx.exception))
        self.assertIn("after 0 change(s)", str(ctx.exception))
        self.assertEqual((self.store.read().native_payload, self.store.read().generation), (payload, generation))
        last = mobile_sync.sync_status(self.store)["last_import"]
        self.assertFalse(last["ok"])

    def test_refusal_part_way_through_reports_what_was_applied(self):
        _save_link(self.store, Link("INV-1", "AR", "INV-1", "", str(uuid4()), self.id_1, "2026-03-02"))
        pack = self._phone_return(self._export())
        first = next(t for t in pack["transactions"] if t["id"] == self.id_1)
        first["description"] = "Phone edit of linked invoice"
        pack["transactions"].append({"id": "m-1", "date": "2026-03-06", "number": "",
                                     "description": "Phone new", "splits": [
                                         {"account_id": BANK, "amount": "3.00", "memo": ""},
                                         {"account_id": INCOME, "amount": "-3.00", "memo": ""}]})
        with self.assertRaises(MobileSyncError) as ctx:
            mobile_sync.import_pack(self.store, pack, service=self.service, now=NOW)
        self.assertIn("after 1 change(s) were applied", str(ctx.exception))
        self.assertIn("Export a new sync file from Aera", str(ctx.exception))
        rows = self._native()
        self.assertEqual(len(rows), 3)  # the add was applied before the refused edit
        self.assertEqual(rows[0]["description"], "Synthetic sale one")

    def test_no_service_is_refused(self):
        pack = self._phone_return(self._export())
        with self.assertRaises(MobileSyncError) as ctx:
            mobile_sync.import_pack(self.store, pack, service=None, now=NOW)
        self.assertIn("native GnuCash engine", str(ctx.exception))

    def test_demo_style_engine_without_transaction_readback_uses_saved_postings(self):
        # DemoEngine returns no transaction details; the snapshot falls back to saved postings.
        demo_path = Path(self.folder.name) / "demo.aera"
        demo = CompanyService(DemoEngine())
        demo.create(demo_path, name="DEMO Synthetic")
        store = CompanyStore(demo_path)
        company_id = store.read().metadata["company_id"]
        post_and_record(demo, demo_path, PostingCommand(
            str(uuid4()), company_id, "2026-03-01", "USD", "DEMO receipt",
            (SplitInput(BANK, "5.00"), SplitInput(INCOME, "-5.00"))), actor="synthetic-test")
        snapshot = mobile_sync.build_snapshot(store, demo)
        self.assertEqual(len(snapshot["transactions"]), 1)
        self.assertEqual(snapshot["transactions"][0]["description"], "DEMO receipt")
        self.assertEqual(snapshot["transactions"][0]["splits"][0]["amount"], "5.00")
        self.assertEqual(read_postings(store)[0]["description"], "DEMO receipt")

    def test_export_pack_includes_read_only_aera_data(self):
        self._add_read_only_data()
        pack = self._export()
        self.assertEqual(len(pack["invoices"]), 1)
        invoice = pack["invoices"][0]
        self.assertEqual(invoice["party_name"], "Synthetic Customer")
        self.assertEqual(invoice["number"], invoice["id"])
        self.assertEqual(invoice["date"], "2026-01-05")
        self.assertEqual(invoice["total"], "500.00")
        self.assertEqual(invoice["balance"], "200.00")
        self.assertTrue(invoice["status"])
        self.assertEqual(len(pack["bills"]), 1)
        bill = pack["bills"][0]
        self.assertEqual(bill["party_name"], "Synthetic Vendor")
        self.assertEqual(bill["total"], "400.00")
        self.assertEqual(bill["balance"], "400.00")
        self.assertEqual(len(pack["payroll"]), 1)
        run = pack["payroll"][0]
        self.assertEqual((run["id"], run["period_end"], run["year"], run["employee_count"]),
                         ("RUN-1", "2026-02-15", 2026, 2))
        self.assertEqual(Decimal(run["gross"]), Decimal("4000.00"))
        self.assertLess(Decimal(run["net"]), Decimal(run["gross"]))
        self.assertEqual(Decimal(run["gross"]) - Decimal(run["net"]), Decimal(run["employee_taxes"]))
        self.assertGreater(Decimal(run["employee_taxes"]), 0)
        self.assertGreater(Decimal(run["employer_taxes"]), 0)
        # Round trip accepts the unchanged read-only sections.
        pack["transactions"][0]["description"] = "Phone edit"
        result = mobile_sync.import_pack(self.store, self._phone_return(pack),
                                         service=self.service, now=NOW)
        self.assertEqual(result["updated"], [self.id_1])

    def test_changed_or_missing_read_only_section_refuses_the_whole_import(self):
        self._add_read_only_data()
        pack = self._export()
        native_before = self._native()
        for section, mutate in (
                ("invoices", lambda p: p["invoices"][0].update(total="999.00")),
                ("bills", lambda p: p["bills"][0].update(balance="0.00")),
                ("payroll", lambda p: p["payroll"][0].update(net="1.00")),
                ("invoices", lambda p: p.pop("invoices"))):
            returned = self._phone_return(pack)
            returned["transactions"][0]["description"] = "Phone edit that must not apply"
            mutate(returned)
            with self.assertRaises(MobileSyncError) as ctx:
                mobile_sync.import_pack(self.store, returned, service=self.service, now=NOW)
            self.assertIsInstance(ctx.exception, MobileSyncError)
            self.assertNotIsInstance(ctx.exception, MobileSyncConflict)
            self.assertIn(f"Read-only Aera data changed on the phone: {section}.", str(ctx.exception))
            self.assertIn("Nothing was changed", str(ctx.exception))
            self.assertEqual(self._native(), native_before)

    def test_old_saved_snapshot_without_read_only_lists_still_imports(self):
        pack = self._export()
        revision = pack["revision"]

        def strip(current):
            snapshots = dict(current["snapshots"])
            old = dict(snapshots[revision])
            for key in ("invoices", "bills", "payroll"):
                old.pop(key, None)
            snapshots[revision] = old
            return dict(current, snapshots=snapshots), None

        update_group(self.store, "mobile_sync", lambda: {}, strip)
        returned = self._phone_return(pack)
        for key in ("invoices", "bills", "payroll"):
            returned.pop(key, None)
        returned["transactions"][0]["description"] = "Phone edit on old snapshot"
        result = mobile_sync.import_pack(self.store, returned, service=self.service, now=NOW)
        self.assertEqual(result["updated"], [self.id_1])
        rows = {t["id"]: t for t in self._native()}
        self.assertEqual(rows[self.id_1]["description"], "Phone edit on old snapshot")

    def test_saved_sync_state_keeps_only_recent_revisions(self):
        revisions = [self._export()["revision"] for _ in range(mobile_sync.MAX_REVISIONS + 2)]
        status = mobile_sync.sync_status(self.store)
        self.assertEqual(status["revisions"], revisions[-mobile_sync.MAX_REVISIONS:])
        state = load_state(self.store)["mobile_sync"]
        self.assertEqual(sorted(state["snapshots"]), sorted(status["revisions"]))


if __name__ == "__main__":
    unittest.main()
