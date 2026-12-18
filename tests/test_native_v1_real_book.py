"""v1 features proven on a real saved GnuCash book (synthetic company data only).

One test per item of the v1 real-book checklist. Gated like the other native tests by AERA_RUN_NATIVE=1
(scripts/run-native-gate.sh). Nothing here uses a fake accounting backend, except where a test is labelled
as a controlled test: the controlled service double only asserts that no native call was attempted.
"""
from datetime import date
from decimal import Decimal as D
import os
from pathlib import Path
import tempfile
import unittest
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera import bank_review, chart_records
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import GnuCashEngine
from aera.feeds import Consent, Credential, FeedTransaction
from aera.models import PostingCommand, SplitInput
from aera.payroll_accounts import (PAYROLL_ROLES, PayrollAccountError, clear_role, create_missing_accounts,
                                   partial_accounts, posting_accounts, read_mapping)
from aera.payroll_posting import POSTED, post_pay_run, post_saved_pay_run
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import approve_run, run_payroll
from aera.postings import read_postings
from aera.storage import CompanyStore
from test_payroll_v1 import emp, no_tax_confirmed


class _Adapter:
    def __init__(self, transactions):
        self.transactions = transactions

    def fetch(self, credential, since):
        return list(self.transactions)


class _NoNativeCall:
    """Controlled service double for the demo refusal: any attempted native call fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"a native call was attempted: {name}")


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeV1RealBookTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-v1-book-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        self.service = CompanyService(self.engine)

    # -- helpers -----------------------------------------------------------------------------------------

    def _company(self, label):
        path = Path(self.folder.name) / f"{label}.aera"
        self.service.create(path, name=f"Native v1 {label} synthetic")
        return path

    def _store(self, path):
        return CompanyStore(path)

    def _native(self, path):
        snapshot = CompanyStore(path).read()
        return snapshot, self.engine.inspect(snapshot.native_payload, snapshot.metadata)

    def _accounts_by_id(self, path):
        _, native = self._native(path)
        return {a["id"]: a for a in native.details["accounts"]}

    def _generation(self, path):
        return CompanyStore(path).read().generation

    def _root(self, path):
        return chart_records.read_chart(CompanyStore(path))["root_id"]

    def _feed_company(self, label):
        """A company with a bank feed of two synthetic lines (nb-1 dated 2026-03-02, nb-2 dated 2026-03-20)."""
        path = self._company(label)
        store = CompanyStore(path)
        _, native = self._native(path)
        bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
        feed = [FeedTransaction("nb-1", "2026-03-02", D("-10.00"), "Synthetic payee"),
                FeedTransaction("nb-2", "2026-03-20", D("25.00"), "Synthetic receipt")]
        bank_review.sync_into_company(store, adapter=_Adapter(feed), credential=Credential("synthetic-provider", "x"),
                                      consent=Consent("synthetic-provider", "synthetic-owner", "read-transactions"),
                                      since="2026-01-01", bank_account_id=bank.account_id)
        return path, store, bank.account_id, income.account_id

    def _post_bank_line(self, path, store, provider_id, offset_account):
        bank_review.categorise(store, provider_id, offset_account, {offset_account})
        return bank_review.post_line(store, self.service, provider_id, actor="synthetic-test")

    def _txid_for_line(self, store, provider_id):
        line = bank_review.read_book(store).line(provider_id)
        entry = next(p for p in read_postings(store) if p["command_id"] == line.command_id)
        return entry["native_transaction_id"]

    def _native_transaction(self, path, transaction_id):
        _, native = self._native(path)
        return next(t for t in native.details["transactions"] if t["id"] == transaction_id)

    # -- item 1 ------------------------------------------------------------------------------------------

    def test_item1_payroll_account_auto_create_on_real_company(self):
        path = self._company("payroll-accounts")
        store = CompanyStore(path)
        root = self._root(path)
        existing = self.service.create_account(
            path, command_id=str(uuid5(NAMESPACE_URL, "item1-preexisting")), name="Payroll Gross Wages",
            account_type="EXPENSE", parent_id=root, expected_generation=0, actor="synthetic-test",
            approved=True).native_transaction_id

        created = create_missing_accounts(self.service, path, actor="synthetic-test")

        self.assertEqual({key for key, _ in created}, {role.key for role in PAYROLL_ROLES})
        mapping = read_mapping(store)["roles"]
        self.assertEqual(set(mapping), {role.key for role in PAYROLL_ROLES})
        native = self._accounts_by_id(path)
        for role in PAYROLL_ROLES:
            with self.subTest(role=role.key):
                account = native[mapping[role.key]["account_id"]]
                self.assertEqual(account["type"], role.create_type)
                self.assertEqual(account["parent_id"], root)
                self.assertIn(account["name"], {role.default_name, role.default_name + " (Aera)"})
        # The pre-existing account is never renamed or replaced; the new wages account gets the suffix.
        self.assertEqual(native[existing]["name"], "Payroll Gross Wages")
        self.assertNotEqual(mapping["wages"]["account_id"], existing)
        self.assertEqual(native[mapping["wages"]["account_id"]]["name"], "Payroll Gross Wages (Aera)")

        generation, count = self._generation(path), len(native)
        self.assertEqual(create_missing_accounts(self.service, path, actor="synthetic-test"), [])
        self.assertEqual(self._generation(path), generation)
        self.assertEqual(len(self._accounts_by_id(path)), count)

    # -- item 2 ------------------------------------------------------------------------------------------

    def test_item2_payroll_post_end_to_end_on_real_company(self):
        path = self._company("payroll-post")
        company = CompanyStore(path).read().metadata["company_id"]
        create_missing_accounts(self.service, path, actor="synthetic-test")
        accounts = posting_accounts(CompanyStore(path))
        run = approve_run(run_payroll("RUN-V1-REAL-1", date(2026, 6, 15), [emp()], "Preparer A", 2026,
                                      no_tax_confirmed()), "Approver B")
        net = run.results[0].net_pay

        posted = post_pay_run(self.service, path, run, accounts, company_id=company,
                              expected_generation=self._generation(path), actor="synthetic-payroll", approved=True)
        self.assertEqual(posted.journal_status, POSTED)
        generation = self._generation(path)
        transaction = self._native_transaction(path, posted.native_transaction_id)
        self.assertEqual(transaction["posted_on"], "2026-06-15")
        total = sum((D(s["value"]["num"]) / D(s["value"]["denom"]) for s in transaction["splits"]), D("0"))
        self.assertEqual(total, D("0"))
        net_account = accounts["net_pay"]
        _, native = self._native(path)
        balance = native.details["balances"][net_account]
        self.assertEqual(D(balance["num"]) / D(balance["denom"]), -net)

        retry = post_pay_run(self.service, path, run, accounts, company_id=company,
                             expected_generation=generation, actor="synthetic-payroll", approved=True)
        self.assertEqual(retry.native_transaction_id, posted.native_transaction_id)
        self.assertEqual(self._generation(path), generation)
        self.assertEqual(len([t for t in native.details["transactions"]
                              if t["id"] == posted.native_transaction_id]), 1)

        # An unmapped role is refused with the role named, and nothing is posted.
        clear_role(CompanyStore(path), "fica", actor="synthetic-test", reason="item 2 check")
        before = CompanyStore(path).read().payload_hash
        with self.assertRaisesRegex(PayrollAccountError, "Social Security and Medicare payable"):
            posting_accounts(CompanyStore(path))
        self.assertEqual(CompanyStore(path).read().payload_hash, before)

    # -- item 3 (controlled test: demo refusal makes no native call) ----------------------------------------

    def test_item3_controlled_demo_pay_run_posting_is_refused_without_a_native_call(self):
        path = self._company("payroll-demo")
        store = CompanyStore(path)
        create_missing_accounts(None, path, actor="synthetic-test", demo=True)
        self.assertTrue(all(v.get("demo") for v in read_mapping(store)["roles"].values()))
        run = approve_run(run_payroll("RUN-DEMO-1", date(2026, 6, 15), [emp()], "Preparer A", 2026,
                                      no_tax_confirmed()), "Approver B")
        save_pay_run(store, run)
        before = store.read().payload_hash
        with self.assertRaisesRegex(PayrollAccountError, "[Dd]emo"):
            post_saved_pay_run(_NoNativeCall(), path, "RUN-DEMO-1", partial_accounts(store),
                               expected_generation=0, actor="synthetic-payroll", approved=True)
        with self.assertRaisesRegex(PayrollAccountError, "[Dd]emo"):
            posting_accounts(store)
        self.assertEqual(CompanyStore(path).read().payload_hash, before)

    # -- item 4 ------------------------------------------------------------------------------------------

    def test_item4_register_edit_and_delete_of_posted_transactions_on_real_book(self):
        path, store, bank, income = self._feed_company("register")
        self._post_bank_line(path, store, "nb-1", income)
        txid = self._txid_for_line(store, "nb-1")

        # Warning list for a bank-linked posting; reading it writes nothing (this is the cancel path).
        before = store.read().payload_hash
        warnings = self.service.bank_lines_for_transaction(path, txid)
        self.assertEqual([w["provider_id"] for w in warnings], ["nb-1"])
        self.assertEqual(store.read().payload_hash, before)

        # Cancel: an edit that is not approved is refused and writes nothing.
        with self.assertRaises(PermissionError):
            self.service.edit_transaction(path, command_id=str(uuid4()), transaction_id=txid,
                                          description="Cancelled edit", posted_on="2026-03-03",
                                          splits=(SplitInput(bank, "-12.00"), SplitInput(income, "12.00")),
                                          reason="Cancelled", expected_generation=self._generation(path),
                                          actor="synthetic-test", approved=False)
        self.assertEqual(store.read().payload_hash, before)

        # Edit: saved values change in the native book and in the register's saved postings.
        self.service.edit_transaction(path, command_id=str(uuid4()), transaction_id=txid,
                                      description="Corrected synthetic payee", posted_on="2026-03-03",
                                      splits=(SplitInput(bank, "-12.00"), SplitInput(income, "12.00")),
                                      reason="Corrected amount", expected_generation=self._generation(path),
                                      actor="synthetic-test", approved=True)
        transaction = self._native_transaction(path, txid)
        self.assertEqual((transaction["description"], transaction["posted_on"]),
                         ("Corrected synthetic payee", "2026-03-03"))
        bank_split = next(s for s in transaction["splits"] if s["account_id"] == bank)
        self.assertEqual(D(bank_split["value"]["num"]) / D(bank_split["value"]["denom"]), D("-12.00"))
        saved = next(p for p in read_postings(store) if p["native_transaction_id"] == txid)
        self.assertEqual((saved["description"], saved["posted_on"]), ("Corrected synthetic payee", "2026-03-03"))
        event = store.audit_events()[-1]
        self.assertEqual(event["action"], "transaction.edited")
        audit = load_state(store)["audit"][-1]
        self.assertEqual(audit["transaction_id"], txid)
        self.assertEqual([l["provider_id"] for l in audit["linked_bank_lines"]], ["nb-1"])

        # Delete: a manual posting (not bank-linked) is removed natively and from the saved register.
        manual = str(uuid4())
        manual_id = self.service.post(path, PostingCommand(manual, CompanyStore(path).read().metadata["company_id"],
                                                           "2026-03-05", "USD", "Synthetic manual",
                                                           (SplitInput(bank, "40.00"), SplitInput(income, "-40.00"))),
                                      expected_generation=self._generation(path), actor="synthetic-test",
                                      approved=True).native_transaction_id
        self.assertEqual(self.service.bank_lines_for_transaction(path, manual_id), [])
        self.service.delete_transaction(path, command_id=str(uuid4()), transaction_id=manual_id,
                                        reason="Synthetic duplicate", expected_generation=self._generation(path),
                                        actor="synthetic-test", approved=True)
        _, native = self._native(path)
        self.assertNotIn(manual_id, {t["id"] for t in native.details["transactions"]})
        self.assertEqual(store.audit_events()[-1]["action"], "transaction.deleted")

    # -- item 5 ------------------------------------------------------------------------------------------

    def test_item5_change_after_reconciliation_is_listed_and_adjusts_beginning_by_exact_difference(self):
        path, store, bank, income = self._feed_company("recon-change")
        # Audit entries carry the real clock time, so statements are dated today (on or after every change).
        today = date.today().isoformat()
        self._post_bank_line(path, store, "nb-1", income)
        first = bank_review.reconciliation_preview(store, statement_date=today, beginning="0.00",
                                                   ending="-10.00", audit_entries=[])
        bank_review.reconcile_native(store, self.service, statement_date=today, beginning="0.00",
                                     ending="-10.00", actor="synthetic-test", audit_entries=[], confirmed=first)
        txid = self._txid_for_line(store, "nb-1")

        # The reconciled posting is changed later: bank split -10.00 becomes -12.00 (exact difference -2.00).
        self.service.edit_transaction(path, command_id=str(uuid4()), transaction_id=txid,
                                      description="Synthetic payee", posted_on="2026-03-02",
                                      splits=(SplitInput(bank, "-12.00"), SplitInput(income, "12.00")),
                                      reason="Corrected amount", expected_generation=self._generation(path),
                                      actor="synthetic-test", approved=True, override_reconciled=True)

        self._post_bank_line(path, store, "nb-2", income)
        preview = bank_review.reconciliation_preview(store, statement_date=today, beginning="-10.00",
                                                     ending="13.00")
        self.assertEqual(len(preview.balance.changes), 1)
        change = preview.balance.changes[0]
        self.assertEqual((change.transaction_id, change.reconciled_touched), (txid, True))
        self.assertEqual(preview.balance.adjustment, D("-2.00"))
        self.assertEqual(preview.balance.adjusted, D("-12.00"))
        self.assertTrue(preview.balanced, preview.difference)
        self.assertIn("Adjusted beginning balance: -12.00.", bank_review.review_text(preview))

        result = bank_review.reconcile_native(store, self.service, statement_date=today, beginning="-10.00",
                                              ending="13.00", actor="synthetic-test", confirmed=preview)
        self.assertEqual(result["cleared"], 1)
        latest = load_state(store)["reconciliation"].latest(bank)
        self.assertEqual(latest.adjusted_beginning, D("-12.00"))
        self.assertEqual(latest.changes[0]["transaction_id"], txid)

    # -- item 6 ------------------------------------------------------------------------------------------

    def test_item6_reconcile_retry_returns_earlier_receipt_and_adds_nothing(self):
        path, store, bank, income = self._feed_company("recon-retry")
        self._post_bank_line(path, store, "nb-1", income)
        first_preview = bank_review.reconciliation_preview(store, statement_date="2026-03-31", beginning="0.00",
                                                           ending="-10.00", audit_entries=[])
        first = bank_review.reconcile_native(store, self.service, statement_date="2026-03-31", beginning="0.00",
                                             ending="-10.00", actor="synthetic-test", audit_entries=[],
                                             confirmed=first_preview)
        generation = self._generation(path)
        records = len(bank_review.load_state(store)["reconciliation"].records(bank))

        retry = bank_review.reconcile_native(store, self.service, statement_date="2026-03-31", beginning="0.00",
                                             ending="-10.00", actor="synthetic-test", audit_entries=[])
        self.assertTrue(retry["replayed"])
        self.assertEqual(retry["cleared"], first["cleared"])
        self.assertEqual(retry["statement_date"], "2026-03-31")
        self.assertEqual(self._generation(path), generation)
        self.assertEqual(len(bank_review.load_state(store)["reconciliation"].records(bank)), records)


if __name__ == "__main__":
    unittest.main()
