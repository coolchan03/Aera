"""Real native tests. These are not replaced by a fake accounting backend."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from uuid import UUID, uuid4
from aera.company import CompanyService, list_companies
from aera.engine import (GnuCashEngine, NativeRuntimeUnavailable,
                         _encrypted_attribute_is_set, _protect_stage_directory)
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore, RevisionConflict
from aera.templates import TEMPLATES
from aera.backup_security import BackupRotator
from aera.imports import ImportDecision, ImportInbox, SQLiteImportBatchStore

@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
    "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeIntegrationTests(unittest.TestCase):
    def test_each_starter_chart_creates_without_opening_entries_or_balances(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        expected_codes = {
            "business": ("1000", "1010", "1020", "1100", "1200", "1210", "1250", "1300",
                         "2000", "2010", "2100", "2200", "2300", "3000", "3100", "3200",
                         "4000", "4100", "4200", "4300", "5000", "5100", "5200", "5300",
                         "5400", "5500", "5600"),
            "hoa": ("1000", "1010", "1020", "1030", "1100", "1200", "2000", "2010",
                    "2100", "2200", "3000", "3100", "3200", "3300", "3400", "4000",
                    "4100", "4200", "5000", "5100", "5200"),
            "nonprofit": ("1000", "1010", "1020", "1100", "1200", "2000", "2010",
                          "2100", "2200", "3000", "3100", "3200", "4000", "4100",
                          "4200", "4300", "4400", "4410", "5000", "5100", "5200"),
            "government": ("1000", "1010", "1020", "1100", "1200", "2000", "2010",
                           "2100", "2200", "3000", "3100", "3200", "4000", "4100",
                           "4200", "5000", "5100", "5200"),
        }
        with tempfile.TemporaryDirectory(prefix="native-charts-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            for template, codes in expected_codes.items():
                with self.subTest(template=template):
                    self.assertIn(template, TEMPLATES)
                    path = Path(folder) / f"{template}.aera"
                    service.create(path, name=f"Synthetic {template}", template=template)
                    snapshot = CompanyStore(path).read()
                    result = engine.inspect(snapshot.native_payload, snapshot.metadata)
                    self.assertEqual(snapshot.generation, 0)
                    self.assertEqual(tuple(result.details["transactions"]), ())
                    account_codes = tuple(sorted(item["code"] for item in result.details["accounts"]
                                                 if item["code"]))
                    self.assertEqual(account_codes, tuple(sorted(codes)))
                    for account_id, balance in result.details["balances"].items():
                        self.assertEqual(balance["num"], 0, account_id)

    def test_two_companies_keep_ids_through_open_and_rename(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-company-pair-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            first_path, second_path = Path(folder) / "first.aera", Path(folder) / "second.aera"
            first_store = service.create(first_path, name="First synthetic company")
            second_store = service.create(second_path, name="Second synthetic company", template="hoa")
            first_id = first_store.read().metadata["company_id"]
            second_id = second_store.read().metadata["company_id"]
            self.assertNotEqual(first_id, second_id)

            # Opening/selecting is path-based; each native book must report its
            # own stable identity when reopened through a fresh worker.
            first_snapshot, first_native = service.inspect(first_path)
            second_snapshot, second_native = service.inspect(second_path)
            self.assertEqual(first_snapshot.metadata["company_id"], first_id)
            self.assertEqual(second_snapshot.metadata["company_id"], second_id)
            self.assertEqual(first_native.book.company_id, first_id)
            self.assertEqual(second_native.book.company_id, second_id)

            service.rename(first_path, "First renamed company", actor="synthetic-test",
                           expected_generation=0)
            renamed, reopened = service.inspect(first_path)
            still_second, second_reopened = service.inspect(second_path)
            self.assertEqual(renamed.metadata["company_id"], first_id)
            self.assertEqual(renamed.metadata["name"], "First renamed company")
            self.assertEqual(reopened.book.company_id, first_id)
            self.assertEqual(still_second.metadata["company_id"], second_id)
            self.assertEqual(second_reopened.book.company_id, second_id)
            listed = {Path(item["path"]).name: item for item in list_companies(folder)}
            self.assertEqual(listed["first.aera"]["metadata"]["company_id"], first_id)
            self.assertEqual(listed["first.aera"]["metadata"]["name"], "First renamed company")
            self.assertEqual(listed["second.aera"]["metadata"]["company_id"], second_id)

    def test_export_restore_reopens_same_accounting_state(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-company-export-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            source = Path(folder) / "source.aera"
            restored_path = Path(folder) / "restored.aera"
            store = service.create(source, name="Synthetic export round trip")
            initial = store.read()
            native = engine.inspect(initial.native_payload, initial.metadata)
            cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
            command = PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-11-30",
                "USD", "Synthetic export receipt", (SplitInput(cash.account_id, "73.19"),
                                                        SplitInput(income.account_id, "-73.19")))
            service.post(source, command, expected_generation=0, actor="synthetic-test", approved=True)
            source_store = CompanyStore(source)
            source_before_backup = source_store.read()
            source_native = engine.inspect(source_before_backup.native_payload,
                                           source_before_backup.metadata)
            envelope = source_store.create_backup("synthetic backup password", record_audit=False)
            restored_store = CompanyStore.restore_backup(
                restored_path, envelope, "synthetic backup password",
                context=source_before_backup.metadata["company_id"].encode("ascii"),
                company_id=source_before_backup.metadata["company_id"])
            restored, restored_native = service.inspect(restored_path)
            self.assertEqual(restored.metadata["company_id"], source_before_backup.metadata["company_id"])
            self.assertEqual(restored.metadata["name"], source_before_backup.metadata["name"])
            self.assertEqual(restored.generation, source_before_backup.generation)
            self.assertEqual(restored_native.book.company_id, source_native.book.company_id)
            self.assertEqual(restored.native_payload, source_before_backup.native_payload)
            self.assertEqual(restored_native.details["balances"], source_native.details["balances"])
            self.assertEqual(restored_native.details["transactions"], source_native.details["transactions"])
            source_audit = source_store.audit_events()
            restored_audit = restored_store.audit_events()
            self.assertEqual(restored_audit[:-1], source_audit)
            self.assertEqual(restored_audit[-1]["action"], "backup.restored")
            balance = restored_native.details["balances"][cash.account_id]
            self.assertEqual(balance["num"] * 100, 7319 * balance["denom"])

    def test_reviewed_import_posts_and_reverses_with_traceable_native_transactions(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-import-batch-", dir=runtime) as folder:
            root = Path(folder)
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")
            service = CompanyService(engine)
            company = root / "imported.aera"
            service.create(company, name="Synthetic reviewed import")
            snapshot, native = service.inspect(company)
            cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            expense = next(a for a in native.book.accounts if a.account_type == "EXPENSE" and not a.placeholder)
            inbox_path = root / "imports.sqlite"
            inbox = ImportInbox(batch_store=SQLiteImportBatchStore(inbox_path))
            batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n2026-12-09,-2.75\n")
            for row in batch.rows:
                inbox.review_row(batch.source.content_hash, row.row_hash,
                                 ImportDecision.ACCEPT, "synthetic-reviewer")

            def build(row, command_id):
                amount = row.values["amount"]
                return PostingCommand(command_id, snapshot.metadata["company_id"], row.values["date"],
                                      "USD", "Imported " + row.values["date"],
                                      (SplitInput(cash.account_id, amount),
                                       SplitInput(expense.account_id,
                                                  format(-Decimal(amount), "f"))))

            receipts = inbox.post_approved(batch.source.content_hash, service, company,
                                           command_builder=build, actor="synthetic-poster")
            self.assertEqual(len(receipts), 2)
            reopened_inbox = ImportInbox(batch_store=SQLiteImportBatchStore(inbox_path))
            self.assertEqual(len(reopened_inbox.posting_receipts), 2)
            before_reversal, posted = service.inspect(company)
            self.assertEqual(before_reversal.generation, 2)
            self.assertEqual(len(posted.details["transactions"]), 2)
            balance = posted.details["balances"][cash.account_id]
            self.assertEqual(balance["num"] * 100, -1000 * balance["denom"])
            reversed_receipts = reopened_inbox.reverse_posted_batch(
                batch.source.content_hash, "source-reversal", service, company,
                reversal_date=date(2026, 12, 31), actor="synthetic-reviewer")
            self.assertEqual(len(reversed_receipts), 2)
            after_reversal, reopened_native = service.inspect(company)
            self.assertEqual(after_reversal.generation, 4)
            self.assertEqual(len(reopened_native.details["transactions"]), 4)
            self.assertEqual(reopened_native.details["balances"][cash.account_id]["num"], 0)
            source_ids = {receipt.native_transaction_id.replace("-", "") for receipt in receipts}
            transaction_ids = {item["id"] for item in reopened_native.details["transactions"]}
            self.assertTrue(source_ids <= transaction_ids)
            self.assertEqual(len(reopened_inbox.reversal_receipts), 2)

    def test_customer_vendor_documents_and_settlements_match_native_ledger(self):
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.permissions import Role, UserPermissions
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-ar-ap-", dir=runtime) as folder:
            root = Path(folder)
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")
            service = CompanyService(engine)
            company = root / "ar-ap.aera"
            service.create(company, name="Synthetic AR AP lifecycle")
            initial, native = service.inspect(company)
            bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
            expense = next(a for a in native.book.accounts if a.account_type == "EXPENSE" and not a.placeholder)
            receivable = next(a for a in native.book.accounts if a.account_type == "RECEIVABLE" and not a.placeholder)
            payable = next(a for a in native.book.accounts if a.account_type == "PAYABLE" and not a.placeholder)
            ar_store = SQLiteArApStore(root / "subledger.sqlite")
            ar = ArApBook(store=ar_store, create=True)
            from aera.sales_tax import SalesTaxBook
            tax = SalesTaxBook()
            tax.add_rule("TX", "zero", "0", date(2026, 1, 1), "native-ar-tax-rule")
            tax.add_tax_code("zero-sales", "TX", "sales", taxable=True,
                             effective_on=date(2026, 1, 1), source_id="native-ar-tax-code")
            tax.assign_item_tax_code("item-1", "zero-sales", date(2026, 1, 1),
                                     source_id="native-ar-tax-assignment")
            ar.create_taxed_invoice("INV-NATIVE", "customer-1", date(2026, 12, 1),
                "2026-12", tax, ({"item_id": "item-1", "description": "Synthetic service",
                "quantity": "1", "unit_price": "100.00", "source_id": "invoice-line"},),
                source_id="invoice-source")
            ar.create_document("bill", "BILL-NATIVE", "vendor-1", "50.00", source_id="bill-source")
            company_id = initial.metadata["company_id"]
            bookkeeper = UserPermissions("bookkeeper", Role.BOOKKEEPER, (company_id,))
            accountant = UserPermissions("accountant", Role.ACCOUNTANT, (company_id,))
            service.request_ap_approval(company, ar, "BILL-NATIVE", permissions=bookkeeper,
                                        source_id="bill-submit", submitted_on=date(2026, 12, 1))
            service.approve_ap_document(company, ar, "BILL-NATIVE", permissions=accountant,
                                        source_id="bill-approve")
            invoice = service.post_invoice(company, ar, "INV-NATIVE", command_id=str(uuid4()),
                posted_on="2026-12-01", receivables_account_id=receivable.account_id,
                revenue_account_ids={"item-1": income.account_id}, expected_generation=0,
                actor="synthetic-poster", approved=True)
            bill = service.post_bill(company, ar, "BILL-NATIVE", command_id=str(uuid4()),
                posted_on="2026-12-01", payables_account_id=payable.account_id,
                expense_account_id=expense.account_id, expected_generation=1,
                actor="accountant", approved=True, permissions=accountant)
            ar.record_customer_payment("cust-payment", "customer-1", "40.00",
                ({"document_id": "INV-NATIVE", "amount": "40.00"},), fee="1.25")
            cash_receipt = service.post_customer_payment(company, ar, "cust-payment",
                command_id=str(uuid4()), posted_on="2026-12-02", bank_account_id=bank.account_id,
                receivables_account_id=receivable.account_id, fee_expense_account_id=expense.account_id,
                expected_generation=2, actor="synthetic-poster", approved=True)
            ar.receive_payment("BILL-NATIVE", "20.00", "vendor-payment", fee="1.00")
            vendor_payment = service.post_vendor_payment(company, ar, "BILL-NATIVE", "vendor-payment",
                command_id=str(uuid4()), posted_on="2026-12-03", bank_account_id=bank.account_id,
                payables_account_id=payable.account_id, fee_expense_account_id=expense.account_id,
                expected_generation=3, actor="synthetic-poster", approved=True)
            final, reopened = service.inspect(company)
            subledger = ArApBook.open(ar_store)
            self.assertEqual((invoice.generation, bill.generation, cash_receipt.generation,
                              vendor_payment.generation), (1, 2, 3, 4))
            self.assertEqual(final.generation, 4)
            self.assertEqual(subledger.document_snapshot("INV-NATIVE").balance, "60.00")
            self.assertEqual(subledger.document_snapshot("BILL-NATIVE").balance, "30.00")
            self.assertEqual(len(subledger.ledger_receipts), 4)
            expected = {bank.account_id: 1775, receivable.account_id: 6000,
                        payable.account_id: -3000, income.account_id: -10000,
                        expense.account_id: 5225}
            for account_id, cents in expected.items():
                balance = reopened.details["balances"][account_id]
                self.assertEqual(balance["num"] * 100, cents * balance["denom"], account_id)
            self.assertEqual(len(reopened.details["transactions"]), 4)

    def test_estimate_and_purchase_order_leave_native_journal_unchanged(self):
        from aera.ar_ap import ArApBook, SQLiteArApStore
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-nonposting-docs-", dir=runtime) as folder:
            root = Path(folder)
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")
            service = CompanyService(engine)
            company = root / "nonposting.aera"
            service.create(company, name="Synthetic nonposting documents")
            before, before_native = service.inspect(company)
            store = SQLiteArApStore(root / "subledger.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("estimate", "EST-NATIVE", "customer-1", "125.00",
                                 source_id="estimate-native-source")
            book.create_document("purchase_order", "PO-NATIVE", "vendor-1", "80.00",
                                 source_id="po-native-source")
            after, after_native = service.inspect(company)
            reopened = ArApBook.open(store)
            self.assertEqual(after.generation, before.generation)
            self.assertEqual(after.native_payload, before.native_payload)
            self.assertEqual(after_native.details["transactions"],
                             before_native.details["transactions"])
            self.assertEqual(after_native.details["balances"],
                             before_native.details["balances"])
            self.assertEqual(reopened.document_snapshot("EST-NATIVE").balance, "125.00")
            self.assertEqual(reopened.document_snapshot("PO-NATIVE").balance, "80.00")
            self.assertFalse(reopened.document_snapshot("EST-NATIVE").posting_required)
            self.assertFalse(reopened.document_snapshot("PO-NATIVE").posting_required)

    def test_verified_stripe_paypal_and_square_payments_post_once_to_native_ledger(self):
        from datetime import datetime, timedelta, timezone
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.payment_links import (PaymentLinkBook, SQLitePaymentLinkStore,
                                        VerifiedPaymentEvent)
        from aera.sales_tax import SalesTaxBook

        class ProviderAdapter:
            def __init__(self, provider):
                self.provider = provider

            def create_checkout(self, *, token, link_id, document_id, amount, currency, expires_at):
                return f"https://{self.provider}.example/checkout/{link_id}"

            def verify_webhook(self, payload, signature):
                if signature != "verified-synthetic-signature":
                    raise ValueError("invalid synthetic signature")
                return VerifiedPaymentEvent(**payload)

        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-payment-links-", dir=runtime) as folder:
            root = Path(folder)
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")
            service = CompanyService(engine)
            company = root / "payment-links.aera"
            created = service.create(company, name="Synthetic provider settlements")
            initial, native = service.inspect(company)
            accounts = {a.account_type: a.account_id for a in native.book.accounts
                        if not a.placeholder}
            ar_store = SQLiteArApStore(root / "ar-ap.sqlite")
            ar = ArApBook(store=ar_store, create=True)
            tax = SalesTaxBook()
            tax.add_rule("TX", "zero", "0", date(2026, 1, 1), "provider-tax-rule")
            tax.add_tax_code("provider-zero", "TX", "sales", taxable=True,
                             effective_on=date(2026, 1, 1), source_id="provider-tax-code")
            tax.assign_item_tax_code("provider-item", "provider-zero", date(2026, 1, 1),
                                     source_id="provider-tax-assignment")
            ar.create_taxed_invoice("INV-PROVIDERS", "customer-1", date(2026, 12, 9),
                "2026-12", tax, ({"item_id": "provider-item", "description": "Service",
                "quantity": "1", "unit_price": "100.00", "source_id": "provider-line"},),
                source_id="provider-invoice-source")
            service.post_invoice(company, ar, "INV-PROVIDERS", command_id=str(uuid4()),
                posted_on="2026-12-09", receivables_account_id=accounts["RECEIVABLE"],
                revenue_account_ids={"provider-item": accounts["INCOME"]}, expected_generation=0,
                actor="synthetic-poster", approved=True)
            providers = ("stripe", "paypal", "square")
            adapters = {provider: ProviderAdapter(provider) for provider in providers}
            link_store = SQLitePaymentLinkStore(root / "payment-links.sqlite")
            links = PaymentLinkBook(ar, adapters, link_store=link_store)
            now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
            posted = []
            for index, provider in enumerate(providers, start=1):
                link = links.create_link(f"link-{provider}", "INV-PROVIDERS", provider,
                                         now + timedelta(days=7), now=now)
                event = {"event_id": f"event-{provider}", "token": link["token"],
                         "document_id": "INV-PROVIDERS", "amount": "25.00",
                         "currency": "USD", "fee": "0.00", "status": "succeeded",
                         "provider_reference": f"reference-{provider}"}
                links.record_webhook(provider, event, "verified-synthetic-signature", now=now)
                self.assertEqual(ar.document_snapshot("INV-PROVIDERS").balance,
                                 format(100 - 25 * index, ".2f"))
                command = links.posting_command(
                    provider, event["event_id"], company_id=initial.metadata["company_id"],
                    currency="USD", posted_on=now.date(),
                    clearing_account_id=accounts["BANK"],
                    receivable_account_id=accounts["RECEIVABLE"], fee_account_id=None)
                receipt = service.post(company, command, expected_generation=index,
                                       actor="synthetic-poster", approved=True)
                posted.append(links.mark_posted(provider, event["event_id"], command=command,
                    native_receipt=receipt, company_id=initial.metadata["company_id"]))
                self.assertIs(links.mark_posted(provider, event["event_id"], command=command,
                    native_receipt=receipt, company_id=initial.metadata["company_id"]), posted[-1])

            final, reopened = service.inspect(company)
            self.assertEqual(final.generation, 4)
            self.assertEqual(ArApBook.open(ar_store).document_snapshot("INV-PROVIDERS").balance,
                             "25.00")
            self.assertEqual(len(ArApBook.open(ar_store).ledger_receipts), 1)
            self.assertEqual(len(reopened.details["transactions"]), 4)
            expected = {"BANK": 7500, "RECEIVABLE": 2500, "INCOME": -10000}
            for kind, cents in expected.items():
                balance = reopened.details["balances"][accounts[kind]]
                self.assertEqual(balance["num"] * 100, cents * balance["denom"], kind)
            self.assertEqual(tuple(receipt["provider"] for receipt in posted), providers)
            reopened_links = PaymentLinkBook(ArApBook.open(ar_store), adapters,
                                             link_store=SQLitePaymentLinkStore(root / "payment-links.sqlite"))
            self.assertEqual(len(reopened_links.receipts), 3)
            self.assertTrue(all(receipt["posting_status"] == "posted"
                                for receipt in reopened_links.receipts))

    def test_approved_reclassification_batch_posts_and_period_lock_blocks_later_batch(self):
        from aera.accounting_controls import BatchReviewBook, ControlError
        from aera.storage import CompanyStore
        from aera.validation import ValidationError
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-batch-controls-", dir=runtime) as folder:
            root = Path(folder)
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")
            service = CompanyService(engine)
            company = root / "batch-controls.aera"
            store = service.create(company, name="Synthetic approved reclassification")
            initial, native = service.inspect(company)
            bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            equity = next(a for a in native.book.accounts if a.account_type == "EQUITY" and not a.placeholder)
            batch = BatchReviewBook()
            batch.create("approved-batch", "reclassification", (
                {"account_id": bank.account_id, "amount": "125.25", "memo": "Approved transfer"},
                {"account_id": equity.account_id, "amount": "-125.25", "memo": "Approved transfer"}),
                source_id="batch-source")
            with self.assertRaises(ControlError):
                batch.as_posting_command("approved-batch", command_id=str(uuid4()),
                    company_id=initial.metadata["company_id"], posted_on="2026-12-01",
                    currency="USD", description="Unapproved batch")
            batch.approve("approved-batch", "reviewer-1")
            receipt = service.post_batch(company, batch, batch_id="approved-batch",
                command_id=str(uuid4()), posted_on="2026-12-01", description="Approved batch",
                expected_generation=0, actor="reviewer-1", approved=True)
            self.assertEqual(receipt.generation, 1)
            store.close_period(date(2026, 12, 1), actor="closer", expected_generation=1)
            closed = store.read()
            blocked = BatchReviewBook()
            blocked.create("locked-batch", "reclassification", (
                {"account_id": bank.account_id, "amount": "1.00", "memo": "Late adjustment"},
                {"account_id": equity.account_id, "amount": "-1.00", "memo": "Late adjustment"}))
            blocked.approve("locked-batch", "reviewer-2")
            with self.assertRaises(ValidationError):
                service.post_batch(company, blocked, batch_id="locked-batch",
                    command_id=str(uuid4()), posted_on="2026-12-01", description="Locked batch",
                    expected_generation=2, actor="reviewer-2", approved=True)
            self.assertEqual(store.read(), closed)
            final, reopened = service.inspect(company)
            for account, expected_cents in ((bank, 12525), (equity, -12525)):
                balance = reopened.details["balances"][account.account_id]
                self.assertEqual(balance["num"] * 100,
                                 expected_cents * balance["denom"], account.account_type)
            self.assertEqual(final.generation, 2)
            self.assertEqual(len(reopened.details["transactions"]), 1)

    def test_prepaid_and_accrual_schedules_reconcile_to_native_ledger_after_reopen(self):
        from datetime import date
        from fractions import Fraction
        from aera.schedules import AccrualSchedule, PrepaidSchedule, SQLitePrepaidScheduleStore

        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-schedule-ledger-", dir=runtime) as folder:
            root = Path(folder)
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")
            service = CompanyService(engine)
            path = root / "Schedules.aera"
            company_store = service.create(path, name="Synthetic schedule ledger company")
            initial = company_store.read()
            native = engine.inspect(initial.native_payload, initial.metadata)
            accounts = {row["code"]: row["id"] for row in native.details["accounts"]}
            schedule_store = SQLitePrepaidScheduleStore(root / "schedules.sqlite")
            company_id = initial.metadata["company_id"]
            prepaid = PrepaidSchedule("prepaid-2026", company_id=company_id,
                                      store=schedule_store, create=True)
            accrual = AccrualSchedule("accrual-2026", company_id=company_id,
                                      store=schedule_store, create=True)

            funding_receipt = service.post_schedule_entry(
                path, prepaid, entry_id="funding", entry_date=date(2026, 12, 31),
                kind="addition", amount="100.00", source_id="prepaid-funding",
                schedule_account_id=accounts["1200"], counter_account_id=accounts["1010"],
                expected_generation=0, actor="native-schedule-test", approved=True)
            posted = funding_receipt
            posted = service.post_schedule_entry(
                path, prepaid, entry_id="january-release", entry_date=date(2027, 1, 31),
                kind="release", amount="25.00", source_id="prepaid-january-release",
                schedule_account_id=accounts["1200"], counter_account_id=accounts["5100"],
                expected_generation=posted.generation, actor="native-schedule-test",
                approved=True, run_id="prepaid-2027-01")
            with self.assertRaises(ValueError):
                service.post_schedule_entry(
                    path, prepaid, entry_id="duplicate-run", entry_date=date(2027, 1, 31),
                    kind="release", amount="1.00", source_id="prepaid-duplicate-run",
                    schedule_account_id=accounts["1200"], counter_account_id=accounts["5100"],
                    expected_generation=posted.generation, actor="native-schedule-test",
                    approved=True, run_id="prepaid-2027-01")
            posted = service.post_schedule_entry(
                path, accrual, entry_id="accrue", entry_date=date(2026, 12, 31),
                kind="addition", amount="250.00", source_id="accrual-december",
                schedule_account_id=accounts["2200"], counter_account_id=accounts["5100"],
                expected_generation=posted.generation, actor="native-schedule-test", approved=True)
            service.post_schedule_entry(
                path, accrual, entry_id="january-settlement", entry_date=date(2027, 1, 15),
                kind="release", amount="100.00", source_id="accrual-january-settlement",
                schedule_account_id=accounts["2200"], counter_account_id=accounts["1010"],
                expected_generation=posted.generation, actor="native-schedule-test",
                approved=True, run_id="accrual-2027-01")

            reopened = CompanyStore(path).read()
            native = engine.inspect(reopened.native_payload, reopened.metadata)
            schedule_store = SQLitePrepaidScheduleStore(root / "schedules.sqlite")
            prepaid = PrepaidSchedule("prepaid-2026", company_id=company_id, store=schedule_store)
            accrual = AccrualSchedule("accrual-2026", company_id=company_id, store=schedule_store)
            retry = service.post_schedule_entry(
                path, prepaid, entry_id="funding", entry_date=date(2026, 12, 31),
                kind="addition", amount="100.00", source_id="prepaid-funding",
                schedule_account_id=accounts["1200"], counter_account_id=accounts["1010"],
                expected_generation=0, actor="native-schedule-test", approved=True)
            self.assertEqual(retry, funding_receipt)
            reopened = CompanyStore(path).read()
            native = engine.inspect(reopened.native_payload, reopened.metadata)
            prepaid_balance = native.details["balances"][accounts["1200"]]
            accrual_balance = native.details["balances"][accounts["2200"]]
            self.assertEqual(Fraction(prepaid_balance["num"], prepaid_balance["denom"]),
                             Fraction(75, 1))
            self.assertEqual(Fraction(accrual_balance["num"], accrual_balance["denom"]),
                             Fraction(-150, 1))
            self.assertEqual(prepaid.balance_as_of(date(2027, 1, 31)), "75.00")
            self.assertEqual(accrual.balance_as_of(date(2027, 1, 31)), "150.00")
            self.assertTrue(prepaid.reconcile_to_ledger(date(2027, 1, 31), "75.00")["tied"])
            self.assertTrue(accrual.reconcile_to_ledger(date(2027, 1, 31), "-150.00")["tied"])
            transactions = native.details["transactions"]
            self.assertEqual(len(transactions), 4)
            amounts = []
            for transaction in transactions:
                values = [Fraction(split["value"]["num"], split["value"]["denom"])
                          for split in transaction["splits"]]
                self.assertEqual(len(values), 2)
                self.assertEqual(sum(values), 0)
                self.assertEqual(abs(values[0]), abs(values[1]))
                amounts.append(abs(values[0]))
            self.assertEqual(sorted(amounts),
                             [Fraction(25), Fraction(100), Fraction(100), Fraction(250)])

    def test_incomplete_draft_survives_forced_exit_without_changing_native_balances(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-draft-recovery-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            path = Path(folder) / "draft-recovery.aera"
            store = service.create(path, name="Synthetic interrupted draft")
            before = store.read()
            before_native = engine.inspect(before.native_payload, before.metadata)
            draft_payload = {"description": "Incomplete synthetic receipt",
                             "posted_on": "2026-12-10", "splits": [{"amount": "12."}]}
            script = (
                "import os,sys; from aera.storage import CompanyStore; "
                "CompanyStore(sys.argv[1]).save_draft('interrupted-entry', "
                "{'description':'Incomplete synthetic receipt','posted_on':'2026-12-10',"
                "'splits':[{'amount':'12.'}]}, 0); os._exit(23)"
            )
            environment = dict(os.environ)
            result = subprocess.run([sys.executable, "-c", script, str(path)],
                                    env=environment, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 23, result.stderr.decode("utf-8", "replace"))
            reopened = CompanyStore(path)
            recovered = reopened.get_draft("interrupted-entry")
            after, after_native = service.inspect(path)
            self.assertEqual(recovered["revision"], 1)
            self.assertEqual(recovered["payload"], draft_payload)
            self.assertEqual(after.generation, before.generation)
            self.assertEqual(after.native_payload, before.native_payload)
            self.assertEqual(after_native.details["transactions"], before_native.details["transactions"])
            self.assertEqual(after_native.details["balances"], before_native.details["balances"])

    def test_stale_draft_edit_and_consumed_draft_resurrection_are_rejected(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-draft-revision-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            path = Path(folder) / "draft-revisions.aera"
            store = service.create(path, name="Synthetic draft revision")
            initial = store.read()
            native = engine.inspect(initial.native_payload, initial.metadata)
            cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
            stale_payload = {"description": "old incomplete version", "splits": []}
            current_payload = {"description": "current incomplete version", "splits": []}
            store.save_draft("reviewed-entry", stale_payload, 0)
            store.save_draft("reviewed-entry", current_payload, 1)
            with self.assertRaises(RevisionConflict):
                store.save_draft("reviewed-entry", stale_payload, 1)
            self.assertEqual(store.get_draft("reviewed-entry")["payload"], current_payload)
            command = PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-12-10",
                "USD", "Synthetic reviewed draft", (SplitInput(cash.account_id, "8.42"),
                                                       SplitInput(income.account_id, "-8.42")))
            payload = {"command_id": command.command_id, "company_id": command.company_id,
                       "posted_on": command.posted_on, "currency": command.currency,
                       "description": command.description,
                       "splits": [{"account_id": split.account_id, "value": split.value}
                                  for split in command.splits]}
            current = store.get_draft("reviewed-entry")
            store.save_draft("reviewed-entry", payload, current["revision"])
            draft = store.get_draft("reviewed-entry")
            service.post(path, command, expected_generation=0, actor="synthetic-test", approved=True,
                         draft_id="reviewed-entry", draft_revision=draft["revision"])
            self.assertIsNone(store.get_draft("reviewed-entry"))
            with self.assertRaises(RevisionConflict):
                store.save_draft("reviewed-entry", stale_payload, 0)
            reopened = CompanyStore(path)
            self.assertIsNone(reopened.get_draft("reviewed-entry"))
            self.assertEqual(reopened.read().generation, 1)
            checked = engine.inspect(reopened.read().native_payload, reopened.read().metadata)
            balance = checked.details["balances"][cash.account_id]
            self.assertEqual(balance["num"] * 100, 842 * balance["denom"])

    def test_rotating_backup_restores_live_native_company_in_isolation(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-rotating-backup-", dir=runtime) as folder:
            root = Path(folder)
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")
            service = CompanyService(engine)
            source = root / "live.aera"
            isolated = root / "isolated-restore.aera"
            store = service.create(source, name="Synthetic rotating backup")
            initial = store.read()
            native = engine.inspect(initial.native_payload, initial.metadata)
            cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
            command = PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-12-10",
                "USD", "Synthetic backup receipt", (SplitInput(cash.account_id, "19.37"),
                                                       SplitInput(income.account_id, "-19.37")))
            service.post(source, command, expected_generation=0, actor="synthetic-test", approved=True)
            source_snapshot = CompanyStore(source).read()
            rotator = BackupRotator(root / "external-backups", keep=2)
            older = rotator.save(b"synthetic prior backup", "synthetic backup password",
                                 source_snapshot.metadata["company_id"].encode("ascii"))
            latest = rotator.save(source.read_bytes(), "synthetic backup password",
                                  source_snapshot.metadata["company_id"].encode("ascii"))
            self.assertTrue(older.exists())
            self.assertEqual(rotator.verify("synthetic backup password",
                                            source_snapshot.metadata["company_id"].encode("ascii")),
                             tuple(rotator.list()))
            newest_bytes = rotator.restore_latest(
                "synthetic backup password", source_snapshot.metadata["company_id"].encode("ascii"))
            self.assertEqual(newest_bytes, source.read_bytes())
            restored_store = CompanyStore.restore_backup(
                isolated, latest.read_bytes(), "synthetic backup password",
                context=source_snapshot.metadata["company_id"].encode("ascii"),
                company_id=source_snapshot.metadata["company_id"])
            restored, restored_native = service.inspect(isolated)
            self.assertEqual(restored.metadata["company_id"], source_snapshot.metadata["company_id"])
            self.assertEqual(restored.generation, source_snapshot.generation)
            self.assertEqual(restored_native.details["balances"],
                             engine.inspect(source_snapshot.native_payload,
                                            source_snapshot.metadata).details["balances"])
            balance = restored_native.details["balances"][cash.account_id]
            self.assertEqual(balance["num"] * 100, 1937 * balance["denom"])
            self.assertEqual(restored_store.audit_events()[-1]["action"], "backup.restored")

    def test_create_post_save_reopen_and_invalid_post_preserve_native_book(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-company-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            path = Path(folder) / "Native company.aera"
            service.create(path, name="Native synthetic company")
            initial = CompanyStore(path).read()
            native = engine.inspect(initial.native_payload, initial.metadata)
            cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
            income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
            entry = PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-11-30",
                "USD", "Native integration receipt", (SplitInput(cash.account_id, "125.25"),
                                                     SplitInput(income.account_id, "-125.25")))
            result = service.post(path, entry, expected_generation=0, actor="synthetic-test", approved=True)
            reopened = CompanyStore(path).read()
            self.assertEqual(reopened.generation, 1)
            details = engine.inspect(reopened.native_payload, reopened.metadata)
            self.assertIn(UUID(result.native_transaction_id).hex,
                          {t["id"] for t in details.details["transactions"]})
            cash_balance = details.details["balances"][cash.account_id]
            self.assertEqual(cash_balance["num"] * 100, 12525 * cash_balance["denom"])
            self.assertEqual(len(native.book.accounts), len(details.book.accounts))
            self.assertEqual(len(details.details["transactions"]), 1)
            transaction = details.details["transactions"][0]
            self.assertEqual(transaction["posted_on"], "2026-11-30")
            self.assertEqual(transaction["currency"], "USD")
            self.assertEqual(len(transaction["splits"]), 2)
            expected = {cash.account_id: 12525, income.account_id: -12525}
            for split in transaction["splits"]:
                value, amount = split["value"], split["amount"]
                self.assertEqual(value["num"] * 100, expected[split["account_id"]] * value["denom"])
                self.assertEqual(amount["num"] * 100, expected[split["account_id"]] * amount["denom"])
            self.assertFalse(any(p.name.startswith("aera-native-") for p in (Path(folder) / "stage").iterdir()))
            retry = service.post(path, entry, expected_generation=0, actor="synthetic-test", approved=True)
            self.assertEqual(retry, result)
            bad = PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-11-30",
                "USD", "Invalid receipt", (SplitInput(cash.account_id, "1"), SplitInput(income.account_id, "-2")))
            with self.assertRaises(ValueError):
                service.post(path, bad, expected_generation=1, actor="synthetic-test", approved=True)
            self.assertEqual(CompanyStore(path).read().payload_hash, reopened.payload_hash)
            invalid = (
                PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-02-30",
                    "USD", "Invalid date", (SplitInput(cash.account_id, "1"),
                                              SplitInput(income.account_id, "-1"))),
                PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-12-01",
                    "USD", "Invalid precision", (SplitInput(cash.account_id, "1.001"),
                                                   SplitInput(income.account_id, "-1.001"))),
                PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-12-01",
                    "USD", "Invalid account reference", (SplitInput("f" * 32, "1"),
                                                           SplitInput(income.account_id, "-1"))),
                PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-12-01",
                    "USD", "Unbalanced receipt", (SplitInput(cash.account_id, "1"),
                                                   SplitInput(income.account_id, "-2"))),
            )
            for invalid_command in invalid:
                before = path.read_bytes()
                with self.assertRaises(ValueError):
                    service.post(path, invalid_command, expected_generation=1,
                                 actor="synthetic-test", approved=True)
                self.assertEqual(path.read_bytes(), before)
            store = CompanyStore(path)
            store.close_period(date(2026, 11, 30), actor="synthetic-test", expected_generation=1)
            locked = PostingCommand(str(uuid4()), initial.metadata["company_id"], "2026-11-30",
                "USD", "Locked-period receipt", (SplitInput(cash.account_id, "1"),
                                                  SplitInput(income.account_id, "-1")))
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                service.post(path, locked, expected_generation=2,
                             actor="synthetic-test", approved=True)
            self.assertEqual(path.read_bytes(), before)


# These protocol tests use controlled worker responses. They do not replace the
# real GnuCash integration test above or claim native ledger verification.
from copy import deepcopy
from dataclasses import asdict
from datetime import date
from unittest.mock import patch

from aera.company import CompanyProfile
from aera.engine import NativeEngineError, NativeResult
from aera.models import AccountView, BookView, ValidatedPosting, ValidatedSplit
from aera.templates import TemplateAccount

_PROTOCOL_COMPANY = "11111111-1111-4111-8111-111111111111"
_PROTOCOL_ROOT = "c" * 32
_PROTOCOL_CASH = "a" * 32
_PROTOCOL_INCOME = "b" * 32
_PROTOCOL_TX = "d" * 32

def _protocol_snapshot(posted):
    accounts = (
        AccountView(_PROTOCOL_ROOT, _PROTOCOL_COMPANY, "USD", 100, "ROOT", True),
        AccountView(_PROTOCOL_CASH, _PROTOCOL_COMPANY, "USD", 100, "BANK"),
        AccountView(_PROTOCOL_INCOME, _PROTOCOL_COMPANY, "USD", 100, "INCOME"),
    )
    book = BookView(_PROTOCOL_COMPANY, "USD", 100, accounts)
    details = {
        "accounts": [
            {"id": _PROTOCOL_ROOT, "name": "Synthetic protocol", "code": "",
             "description": "Aera company " + _PROTOCOL_COMPANY, "type": "ROOT",
             "parent_id": None, "currency": "USD", "fraction": 100,
             "placeholder": True, "hidden": False},
            {"id": _PROTOCOL_CASH, "name": "Cash", "code": "1010", "description": "",
             "type": "BANK", "parent_id": _PROTOCOL_ROOT, "currency": "USD",
             "fraction": 100, "placeholder": False, "hidden": False},
            {"id": _PROTOCOL_INCOME, "name": "Income", "code": "4100", "description": "",
             "type": "INCOME", "parent_id": _PROTOCOL_ROOT, "currency": "USD",
             "fraction": 100, "placeholder": False, "hidden": False}],
        "transactions": [],
        "balances": {_PROTOCOL_ROOT: {"num": 0, "denom": 1},
                     _PROTOCOL_CASH: {"num": 12525 if posted else 0, "denom": 100},
                     _PROTOCOL_INCOME: {"num": -12525 if posted else 0, "denom": 100}},
        "runtime": {"name": "GnuCash", "version": "5.17", "revision": "5.17", "build_id": "test-protocol"},
    }
    if posted:
        details["transactions"] = [{
            "id": _PROTOCOL_TX, "posted_on": "2026-11-30",
            "entered_at": "2026-11-30T10:00:00", "currency": "USD",
            "description": "Synthetic receipt", "number": "", "notes": None,
            "read_only": None, "closing": False, "type": "\x00",
            "splits": [
                {"id": "e" * 32, "account_id": _PROTOCOL_CASH,
                 "value": {"num": 12525, "denom": 100}, "amount": {"num": 12525, "denom": 100},
                 "memo": "", "action": "", "reconcile": "n", "reconciled_at": "1970-01-01T00:00:00"},
                {"id": "f" * 32, "account_id": _PROTOCOL_INCOME,
                 "value": {"num": -12525, "denom": 100}, "amount": {"num": -12525, "denom": 100},
                 "memo": "", "action": "", "reconcile": "n", "reconciled_at": "1970-01-01T00:00:00"}],
        }]
    return NativeResult(b"TEST-ONLY-CANDIDATE-NATIVE-BYTES", book,
                        _PROTOCOL_TX if posted else None, details)

class _ProtocolEngine(GnuCashEngine):
    def __init__(self, candidate, reopened):
        root = Path(__file__).parents[1] / ".runtime"
        super().__init__(root / "protocol-unused-python.exe", root / "protocol-unused-stage",
                         module_paths=(), dll_paths=())
        self.candidate, self.reopened = candidate, reopened
        self.operations = []

    def _run(self, operation, metadata, payload, **arguments):
        self.operations.append(operation)
        if operation == "inspect":
            if payload != self.candidate.native_payload:
                raise AssertionError("The exact saved candidate must be reopened.")
            return self.reopened
        if operation not in ("create", "post"):
            raise AssertionError("Unexpected worker operation.")
        return self.candidate

class NativeProtocolTests(unittest.TestCase):
    def setUp(self):
        self.profile = CompanyProfile(_PROTOCOL_COMPANY, "Synthetic protocol", "business", "USD", 1)
        self.posting = ValidatedPosting(
            "33333333-3333-4333-8333-333333333333", _PROTOCOL_COMPANY, date(2026, 11, 30),
            "USD", 100, "Synthetic receipt",
            (ValidatedSplit(_PROTOCOL_CASH, 12525, ""), ValidatedSplit(_PROTOCOL_INCOME, -12525, "")))

    def test_native_result_detaches_worker_details_and_payload(self):
        details = {"transactions": [{"description": "Original"}]}
        payload = bytearray(b"candidate")
        result = NativeResult(payload, BookView(_PROTOCOL_COMPANY, "USD", 100, ()), details=details)

        details["transactions"][0]["description"] = "Mutated input"
        payload[0] = ord("X")

        self.assertEqual(result.details["transactions"][0]["description"], "Original")
        with self.assertRaises(TypeError):
            result.details["transactions"][0]["description"] = "blocked"
        self.assertEqual(result.native_payload, b"candidate")

    def test_create_rejects_changed_saved_snapshot_before_returning(self):
        candidate = _protocol_snapshot(False)
        details = deepcopy(candidate.details)
        details["accounts"][0]["name"] = "Changed during save"
        reopened = NativeResult(candidate.native_payload, candidate.book, details=details)
        engine = _ProtocolEngine(candidate, reopened)
        template = (TemplateAccount("1010", "Cash", "BANK"), TemplateAccount("4100", "Income", "INCOME"))
        with self.assertRaises(NativeEngineError):
            engine.create(self.profile, template)

    def test_post_rejects_changed_root_transaction_or_balance(self):
        for change in ("root", "transaction", "balance", "reconcile_date"):
            candidate = _protocol_snapshot(True)
            details = deepcopy(candidate.details)
            if change == "root":
                details["accounts"][0]["name"] = "Changed root"
            elif change == "transaction":
                details["transactions"][0]["description"] = "Changed transaction"
            elif change == "reconcile_date":
                details["transactions"][0]["splits"][0]["reconciled_at"] = "2026-11-30T00:00:00"
            else:
                details["balances"][_PROTOCOL_CASH]["num"] = 12526
            reopened = NativeResult(candidate.native_payload, candidate.book, details=details)
            engine = _ProtocolEngine(candidate, reopened)
            with self.subTest(change=change), self.assertRaises(NativeEngineError):
                engine.post(b"TEST-ONLY-PRIOR-BYTES", asdict(self.profile), self.posting)

    def test_post_accepts_equivalent_rationals_and_returns_reopened_state(self):
        candidate = _protocol_snapshot(True)
        details = deepcopy(candidate.details)
        details["balances"][_PROTOCOL_CASH] = {"num": 501, "denom": 4}
        details["balances"][_PROTOCOL_INCOME] = {"num": -501, "denom": 4}
        reopened = NativeResult(candidate.native_payload, candidate.book, details=details)
        engine = _ProtocolEngine(candidate, reopened)
        result = engine.post(b"TEST-ONLY-PRIOR-BYTES", asdict(self.profile), self.posting)
        self.assertEqual(engine.operations, ["post", "inspect"])
        self.assertEqual(result.details["balances"][_PROTOCOL_CASH], {"num": 501, "denom": 4})
        self.assertEqual(result.transaction_id, _PROTOCOL_TX)
        self.assertEqual(result.native_payload, candidate.native_payload)

    def test_worker_environment_removes_host_lot_scrubbing_opt_in(self):
        result = _protocol_snapshot(False)
        engine = _ProtocolEngine(result, result)
        with patch.dict(os.environ, {"GNC_AUTO_SCRUB_LOTS": "0"}, clear=True), patch.object(Path, "mkdir"):
            child = engine._environment(engine.stage_root)
            self.assertFalse("GNC_AUTO_SCRUB_LOTS" in child,
                             "Host lot-scrubbing hook must not reach the worker.")
            self.assertEqual(os.environ["GNC_AUTO_SCRUB_LOTS"], "0")
            self.assertEqual(child["GSETTINGS_BACKEND"], "memory")


class NativeEnvironmentTests(unittest.TestCase):
    def environment(self, parent, *, module_paths=(), dll_paths=(), build_root=None):
        root = Path(__file__).parents[1] / ".runtime" / "synthetic-environment"
        with patch.dict(os.environ, parent, clear=True), patch.object(Path, "mkdir"):
            engine = GnuCashEngine(root / "python" / "python.exe", root / "stage",
                                  module_paths=module_paths, dll_paths=dll_paths,
                                  build_root=build_root)
            child = engine._environment(engine.stage_root)
        return engine, child

    def test_worker_environment_excludes_control_plane_api_key(self):
        _, child = self.environment({
            "CONTROL_PLANE_API_KEY": "AERA_SYNTHETIC_CONTROL_CREDENTIAL_FOR_TESTS_ONLY",
            "AERA_UNRELATED_SERVICE_SETTING": "synthetic",
        })
        self.assertFalse("CONTROL_PLANE_API_KEY" in child,
                         "The worker must exclude the synthetic service credential.")
        self.assertFalse("AERA_UNRELATED_SERVICE_SETTING" in child,
                         "Unrelated service configuration must not reach the native worker.")

    def test_worker_environment_preserves_only_explicit_runtime_paths_and_settings(self):
        root = Path(__file__).parents[1] / ".runtime" / "synthetic-environment"
        system = root / "windows"
        modules, libraries = root / "configured-modules", root / "configured-libraries"
        engine, child = self.environment({
            "SYSTEMROOT": str(system), "WINDIR": str(system),
            "PATH": str(root / "unrelated-service-programs"),
            "PYTHONHOME": str(root / "unrelated-python"),
            "PYTHONPATH": str(root / "unrelated-modules"),
            "GNC_HOME": str(root / "unrelated-gnucash"),
            "GUILE_LOAD_PATH": str(root / "unrelated-guile"),
            "GNC_AUTO_SCRUB_LOTS": "0",
            "APPDATA": str(root / "unrelated-profile"),
            "LOCALAPPDATA": str(root / "unrelated-local-profile"),
            "USERPROFILE": str(root / "unrelated-user-profile"),
        }, module_paths=(modules,), dll_paths=(libraries,))
        folders = {"TEMP", "TMP", "TMPDIR", "GNC_DATA_HOME", "GNC_CONFIG_HOME",
                   "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                   "APPDATA", "LOCALAPPDATA", "USERPROFILE"}
        allowed = folders | {"SYSTEMROOT", "WINDIR", "PATH", "PYTHONPATH",
                             "PYTHONDONTWRITEBYTECODE", "PYTHONNOUSERSITE",
                             "PYTHONUTF8", "GSETTINGS_BACKEND", "GUILE_AUTO_COMPILE"}
        self.assertTrue(set(child) == allowed,
                        "Only the documented runtime variable names may reach the worker.")
        expected_path = os.pathsep.join((str(engine.python_executable.parent),
                                        str(libraries.absolute()), str(system / "System32"), str(system)))
        self.assertEqual(child["PATH"], expected_path)
        self.assertEqual(child["PYTHONPATH"], str(modules.absolute()))
        self.assertEqual(child["SYSTEMROOT"], str(system))
        self.assertEqual(child["WINDIR"], str(system))
        for name in folders:
            self.assertEqual(child[name], str(engine.stage_root / name.lower()))
        self.assertEqual(child["GSETTINGS_BACKEND"], "memory")
        self.assertEqual(child["GUILE_AUTO_COMPILE"], "0")
        self.assertEqual(child["PYTHONNOUSERSITE"], "1")
        self.assertEqual(child["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(child["PYTHONUTF8"], "1")

    def test_worker_environment_uses_only_explicit_uninstalled_build_root(self):
        root = Path(__file__).parents[1] / ".runtime" / "synthetic-build"
        engine, child = self.environment({
            "SYSTEMROOT": "C:/Windows",
            "GNC_UNINSTALLED": "host-value",
            "GNC_BUILDDIR": "host-build",
            "GSETTINGS_SCHEMA_DIR": "host-schemas",
        }, build_root=root)
        with patch.object(Path, "mkdir"), patch.object(Path, "is_dir", return_value=True):
            child = engine._environment(engine.stage_root)
        self.assertEqual(child["GNC_UNINSTALLED"], "1")
        self.assertEqual(child["GNC_BUILDDIR"], str(root.absolute()))
        self.assertEqual(child["GNC_MODULE_PATH"], str((root / "bin").absolute()))
        self.assertEqual(child["GSETTINGS_SCHEMA_DIR"],
                         str((root / "share" / "glib-2.0" / "schemas").absolute()))
        self.assertNotEqual(child["GNC_BUILDDIR"], "host-build")


class EncryptedNativeStageTests(unittest.TestCase):
    def test_encrypted_attribute_check_rejects_windows_invalid_file_sentinel(self):
        self.assertFalse(_encrypted_attribute_is_set(0xFFFFFFFF))
        self.assertFalse(_encrypted_attribute_is_set(0))
        self.assertTrue(_encrypted_attribute_is_set(0x4000))

    @unittest.skipUnless(os.name == "nt", "Windows EFS staging is Windows-only.")
    def test_stage_directory_encrypts_new_files(self):
        with tempfile.TemporaryDirectory(prefix="aera-efs-test-") as folder:
            stage = Path(folder) / "stage"
            stage.mkdir()
            _protect_stage_directory(stage)
            probe = stage / "verified.bin"
            probe.write_bytes(b"synthetic staging probe")
            import ctypes
            attributes = ctypes.windll.kernel32.GetFileAttributesW(str(probe))
            self.assertNotEqual(attributes, 0xFFFFFFFF)
            self.assertTrue(attributes & 0x4000)
            self.assertEqual(probe.read_bytes(), b"synthetic staging probe")

    @unittest.skipUnless(os.name == "nt", "Windows EFS staging is Windows-only.")
    def test_stage_encryption_failure_stops_before_worker_or_payload_write(self):
        with tempfile.TemporaryDirectory(prefix="aera-efs-fail-") as folder:
            engine = GnuCashEngine(Path(sys.executable), Path(folder) / "stage")
            with patch("aera.engine._protect_stage_directory",
                       side_effect=NativeRuntimeUnavailable("synthetic unsupported filesystem")), \
                    patch("aera.engine.subprocess.run") as run:
                with self.assertRaisesRegex(NativeRuntimeUnavailable, "unsupported filesystem"):
                    engine._run("inspect", {"company_id": "synthetic", "currency": "USD"},
                                b"SYNTHETIC-SECRET-PAYLOAD")
            run.assert_not_called()
            self.assertEqual(list((Path(folder) / "stage").iterdir()), [])


class NativeInspectionBoundaryTests(unittest.TestCase):
    """Native-API-shaped fixtures only; these do not exercise real bindings."""

    @staticmethod
    def fixture(*, child_currency="USD", child_fraction=100, child_scu=100,
                child_namespace="CURRENCY", root_scu=100, transaction_namespace=None,
                transaction_currency="USD", transaction_fraction=100,
                orphan_split=False, transaction_values=(1, -1), lot_split=False):
        from types import SimpleNamespace
        from datetime import datetime, timezone
        kinds = ("ROOT", "BANK", "CASH", "ASSET", "LIABILITY", "CREDIT", "EQUITY",
                 "INCOME", "EXPENSE", "RECEIVABLE", "PAYABLE", "STOCK", "MUTUAL", "TRADING")
        transactions = []

        class FixtureQuery:
            def search_for(self, name):
                if name != "Trans":
                    raise AssertionError("Unexpected native query type.")
            def set_book(self, book):
                pass
            def run(self):
                return list(transactions)
            def destroy(self):
                pass

        gnc = SimpleNamespace(Query=FixtureQuery, Transaction=lambda instance: instance, **{
            "ACCT_TYPE_" + name: index for index, name in enumerate(kinds)})
        descendants = []

        def numeric(value):
            return SimpleNamespace(check=lambda: 0, num=lambda: value, denom=lambda: 1)

        def account(identity, kind, parent, currency, commodity_fraction, effective_scu,
                    namespace="CURRENCY"):
            commodity = SimpleNamespace(get_namespace=lambda: namespace,
                get_mnemonic=lambda: currency, get_fraction=lambda: commodity_fraction)
            return SimpleNamespace(
                GetGUID=lambda: SimpleNamespace(to_string=lambda: identity),
                GetDescription=lambda: ("Aera company " + _PROTOCOL_COMPANY) if kind == "ROOT" else "",
                GetCommodity=lambda: commodity,
                GetCommoditySCU=lambda: effective_scu,
                GetCommoditySCUi=lambda: 0 if kind == "ROOT" else effective_scu,
                GetType=lambda: getattr(gnc, "ACCT_TYPE_" + kind),
                get_parent=lambda: parent,
                GetPlaceholder=lambda: kind == "ROOT",
                GetName=lambda: "Synthetic root" if kind == "ROOT" else "Synthetic account",
                GetCode=lambda: "" if kind == "ROOT" else "1010",
                GetHidden=lambda: False,
                GetBalance=lambda: numeric(0),
                get_descendants=lambda: list(descendants) if kind == "ROOT" else [])

        root = account(_PROTOCOL_ROOT, "ROOT", None, "USD", 100, root_scu)
        child = account(_PROTOCOL_CASH, "BANK", root, child_currency, child_fraction,
                        child_scu, child_namespace)
        descendants.append(child)
        transaction = None
        if transaction_namespace is not None:
            stamp = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
            currency = SimpleNamespace(get_namespace=lambda: transaction_namespace,
                get_mnemonic=lambda: transaction_currency, get_fraction=lambda: transaction_fraction)

            orphan = SimpleNamespace(GetGUID=lambda: SimpleNamespace(to_string=lambda: "d" * 32))

            def split(identity, value, account=child):
                return SimpleNamespace(
                    GetGUID=lambda: SimpleNamespace(to_string=lambda: identity),
                    GetAccount=lambda: account, GetLot=lambda: object() if lot_split else None,
                    GetValue=lambda: numeric(value), GetAmount=lambda: numeric(value),
                    GetMemo=lambda: "", GetAction=lambda: "", GetReconcile=lambda: "n",
                    GetDateReconciled=lambda: datetime(1970, 1, 1, tzinfo=timezone.utc))

            splits = [split("e" * 32, transaction_values[0], orphan if orphan_split else child),
                      split("f" * 32, transaction_values[1])]
            transaction = SimpleNamespace(
                GetCurrency=lambda: currency, GetSplitList=lambda: list(splits),
                GetGUID=lambda: SimpleNamespace(to_string=lambda: _PROTOCOL_TX),
                GetDate=lambda: stamp, GetDateEntered=lambda: stamp.replace(minute=1),
                GetDescription=lambda: "Synthetic transaction unit fixture",
                GetNum=lambda: "", GetNotes=lambda: None, GetReadOnly=lambda: None,
                GetIsClosingTxn=lambda: False, GetTxnType=lambda: "\x00",
                GetImbalanceValue=lambda: numeric(0))
            transactions.append(transaction)
        book = SimpleNamespace(use_trading_accounts=lambda: False,
                               get_root_account=lambda: root, synthetic_transaction=transaction)
        metadata = {"company_id": _PROTOCOL_COMPANY, "currency": "USD", "fraction": 100}
        return gnc, book, metadata, root

    def test_inspection_rejects_foreign_currency_and_unsupported_namespace(self):
        from aera._gnucash_worker import NativeInvariantError, state
        for changes in ({"child_currency": "EUR"}, {"child_namespace": "UNSUPPORTED"}):
            with self.subTest(changes=changes), self.assertRaises(NativeInvariantError):
                gnc, book, metadata, _ = self.fixture(**changes)
                state(gnc, book, metadata)

    def test_inspection_rejects_commodity_fraction_or_effective_scu_mismatch(self):
        from aera._gnucash_worker import NativeInvariantError, state
        for changes in ({"child_fraction": 1000}, {"child_scu": 1000}, {"root_scu": 1000}):
            with self.subTest(changes=changes), self.assertRaises(NativeInvariantError):
                gnc, book, metadata, _ = self.fixture(**changes)
                state(gnc, book, metadata)

    def test_inspection_preserves_structural_root_and_uses_effective_scu(self):
        from aera._gnucash_worker import state
        gnc, book, metadata, root = self.fixture()
        self.assertEqual(root.GetCommoditySCUi(), 0)
        self.assertEqual(root.GetCommoditySCU(), 100)
        view, details, objects = state(gnc, book, metadata)
        structural = next(item for item in view["accounts"] if item["account_id"] == _PROTOCOL_ROOT)
        self.assertEqual(structural["account_type"], "ROOT")
        self.assertTrue(structural["placeholder"])
        self.assertEqual(structural["currency"], "USD")
        self.assertEqual(structural["fraction"], 100)
        self.assertEqual(set(objects), {_PROTOCOL_ROOT, _PROTOCOL_CASH})
        self.assertEqual(details["transactions"], [])


class NativeTransactionUnitBoundaryTests(unittest.TestCase):
    """Synthetic transaction commodity checks at both read-back call sites."""

    @staticmethod
    def expectation():
        posting = {"description": "Synthetic transaction unit fixture", "posted_on": "2026-11-30",
                   "currency": "USD", "fraction": 100}
        expected = {
            "e" * 32: {"account_id": _PROTOCOL_CASH, "value_minor": 100, "memo": ""},
            "f" * 32: {"account_id": _PROTOCOL_CASH, "value_minor": -100, "memo": ""},
        }
        return posting, expected

    def test_state_rejects_transaction_commodity_mismatches(self):
        from aera._gnucash_worker import NativeInvariantError, state
        for changes in ({"transaction_namespace": "UNSUPPORTED"},
                        {"transaction_currency": "EUR"}, {"transaction_fraction": 1000}):
            args = {"transaction_namespace": "CURRENCY", **changes}
            with self.subTest(changes=changes), self.assertRaises(NativeInvariantError):
                gnc, book, metadata, _ = NativeInspectionBoundaryTests.fixture(**args)
                state(gnc, book, metadata)

    def test_precommit_readback_rejects_transaction_commodity_mismatches(self):
        from aera._gnucash_worker import NativeInvariantError, check_new_transaction
        posting, expected = self.expectation()
        for changes in ({"transaction_namespace": "UNSUPPORTED"},
                        {"transaction_currency": "EUR"}, {"transaction_fraction": 1000}):
            args = {"transaction_namespace": "CURRENCY", **changes}
            with self.subTest(changes=changes), self.assertRaises(NativeInvariantError):
                _, book, _, _ = NativeInspectionBoundaryTests.fixture(**args)
                check_new_transaction(book.synthetic_transaction, posting, expected)

    def test_matching_transaction_units_are_accepted_at_both_call_sites(self):
        from aera._gnucash_worker import state, check_new_transaction
        gnc, book, metadata, _ = NativeInspectionBoundaryTests.fixture(transaction_namespace="CURRENCY")
        _, details, _ = state(gnc, book, metadata)
        self.assertEqual(len(details["transactions"]), 1)
        self.assertEqual(details["transactions"][0]["currency"], "USD")
        posting, expected = self.expectation()
        checked = check_new_transaction(book.synthetic_transaction, posting, expected)
        self.assertEqual(checked["id"], _PROTOCOL_TX)
        self.assertEqual(checked["currency"], "USD")

    def test_state_rejects_unbalanced_and_orphan_native_splits(self):
        from aera._gnucash_worker import NativeInvariantError, state
        for changes in ({"transaction_namespace": "CURRENCY", "transaction_values": (2, -1)},
                        {"transaction_namespace": "CURRENCY", "orphan_split": True}):
            with self.subTest(changes=changes), self.assertRaises(NativeInvariantError):
                gnc, book, metadata, _ = NativeInspectionBoundaryTests.fixture(**changes)
                state(gnc, book, metadata)

    def test_multicurrency_and_lot_fixtures_fail_closed_separately(self):
        from aera._gnucash_worker import NativeInvariantError, state
        fixtures = (
            {"transaction_namespace": "CURRENCY", "transaction_currency": "EUR"},
            {"transaction_namespace": "CURRENCY", "lot_split": True},
        )
        for changes in fixtures:
            with self.subTest(changes=changes), self.assertRaises(NativeInvariantError):
                gnc, book, metadata, _ = NativeInspectionBoundaryTests.fixture(**changes)
                state(gnc, book, metadata)

if __name__ == "__main__":
    unittest.main()
