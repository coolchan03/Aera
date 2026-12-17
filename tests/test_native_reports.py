import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from aera.native_reports import build_native_report


class NativeReportTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = SimpleNamespace(generation=4, payload_hash="a" * 64)
        self.native = SimpleNamespace(book=SimpleNamespace(fraction=100), details={
            "accounts": [
                {"id": "root", "type": "ROOT"},
                {"id": "sales", "type": "INCOME"},
                {"id": "tax", "type": "LIABILITY"},
                {"id": "supplies", "type": "EXPENSE"},
                {"id": "cash", "type": "BANK"},
            ],
            "transactions": [
                {"id": "txn-1", "posted_on": "2026-01-02", "splits": [
                    {"id": "split-1", "account_id": "sales", "value": {"num": -10000, "denom": 100}},
                    {"id": "split-2", "account_id": "cash", "value": {"num": 10000, "denom": 100}},
                ]},
                {"id": "txn-2", "posted_on": "2026-01-03", "splits": [
                    {"id": "split-3", "account_id": "supplies", "value": {"num": 2500, "denom": 100}},
                    {"id": "split-4", "account_id": "cash", "value": {"num": -2500, "denom": 100}},
                ]},
            ]})

    def test_builds_fresh_accrual_report_from_native_transactions(self):
        report = build_native_report(
            self.snapshot, self.native, "income_summary", date(2026, 1, 1),
            date(2026, 1, 31), "accrual")
        self.assertEqual(report.income_summary, {"sales": "-100.00", "supplies": "25.00"})
        self.assertEqual(report.trial_balance, {
            "cash": "75.00", "sales": "-100.00", "supplies": "25.00"})
        self.assertEqual(report.generation, 4)
        self.assertEqual(report.book_hash, "a" * 64)
        self.assertEqual({row["source_id"] for row in report.general_ledger},
                         {"txn-1:split-1", "txn-1:split-2", "txn-2:split-3", "txn-2:split-4"})

    def test_rejects_cash_basis_without_cash_settlement_lineage(self):
        with self.assertRaises(ValueError):
            build_native_report(self.snapshot, self.native, "income_summary",
                                date(2026, 1, 1), date(2026, 1, 31), "cash")
        from aera.ar_ap import ArApBook
        with self.assertRaisesRegex(ValueError, "durable AR/AP book"):
            build_native_report(self.snapshot, self.native, "income_summary",
                                date(2026, 1, 1), date(2026, 1, 31), "cash",
                                ar_ap_book=ArApBook())

    def test_cash_basis_moves_accrual_schedule_cost_to_payment_date(self):
        from tempfile import TemporaryDirectory
        from aera.schedules import AccrualSchedule, SQLitePrepaidScheduleStore

        with TemporaryDirectory() as folder:
            schedule = AccrualSchedule(
                "accrual-1", company_id="company-1",
                store=SQLitePrepaidScheduleStore(f"{folder}/schedules.sqlite"), create=True)
            schedule.record(
                entry_id="accrue-december", entry_date=date(2025, 12, 31), kind="addition",
                amount="250.00", source_id="accrual-add",
                ledger_receipt={
                    "command_id": "accrual-add-command", "generation": 1,
                    "payload_hash": "a" * 64, "native_transaction_id": "accrual-add-tx",
                    "posted_on": "2025-12-31", "currency": "USD",
                    "splits": ({"account_id": "supplies", "value": "250.00", "memo": "expense"},
                               {"account_id": "liability", "value": "-250.00", "memo": "liability"}),
                })
            schedule.record(
                entry_id="pay-january", entry_date=date(2026, 1, 15), kind="release",
                amount="100.00", source_id="accrual-payment",
                ledger_receipt={
                    "command_id": "accrual-payment-command", "generation": 2,
                    "payload_hash": "b" * 64, "native_transaction_id": "accrual-payment-tx",
                    "posted_on": "2026-01-15", "currency": "USD",
                    "splits": ({"account_id": "liability", "value": "100.00", "memo": "liability"},
                               {"account_id": "cash", "value": "-100.00", "memo": "cash"}),
                })
            schedule.record(
                entry_id="reverse-january-payment", entry_date=date(2026, 1, 20), kind="reversal",
                amount="25.00", source_id="accrual-reversal",
                reverses_entry_id="pay-january",
                ledger_receipt={
                    "command_id": "accrual-reversal-command", "generation": 3,
                    "payload_hash": "d" * 64, "native_transaction_id": "accrual-reversal-tx",
                    "posted_on": "2026-01-20", "currency": "USD",
                    "splits": ({"account_id": "cash", "value": "25.00", "memo": "cash"},
                               {"account_id": "liability", "value": "-25.00", "memo": "liability"}),
                })
            self.snapshot.metadata = {"company_id": "company-1", "currency": "USD"}
            self.native.details["accounts"].append({"id": "liability", "type": "LIABILITY"})
            self.native.details["transactions"] = [
                {"id": "accrual-add-tx", "posted_on": "2025-12-31", "currency": "USD",
                 "description": "Accrual schedule addition: accrual-1 / accrue-december",
                 "splits": [
                     {"id": "add-expense", "account_id": "supplies", "memo": "expense",
                      "value": {"num": 25000, "denom": 100}},
                     {"id": "add-liability", "account_id": "liability", "memo": "liability",
                      "value": {"num": -25000, "denom": 100}},
                 ]},
                {"id": "accrual-payment-tx", "posted_on": "2026-01-15", "currency": "USD",
                 "description": "Accrual schedule release: accrual-1 / pay-january",
                 "splits": [
                     {"id": "pay-liability", "account_id": "liability", "memo": "liability",
                      "value": {"num": 10000, "denom": 100}},
                     {"id": "pay-cash", "account_id": "cash", "memo": "cash",
                      "value": {"num": -10000, "denom": 100}},
                 ]},
                {"id": "accrual-reversal-tx", "posted_on": "2026-01-20", "currency": "USD",
                 "description": "Accrual schedule reversal: accrual-1 / reverse-january-payment",
                 "splits": [
                     {"id": "reverse-cash", "account_id": "cash", "memo": "cash",
                      "value": {"num": 2500, "denom": 100}},
                     {"id": "reverse-liability", "account_id": "liability", "memo": "liability",
                      "value": {"num": -2500, "denom": 100}},
                 ]},
            ]
            ar_book = self._empty_durable_ar_ap(folder)
            with self.assertRaisesRegex(ValueError, "schedule"):
                build_native_report(
                    self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                    date(2026, 1, 31), "cash", ar_ap_book=ar_book)
            january = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 1, 31), "cash", ar_ap_book=ar_book,
                schedule_books=(schedule,))
            december = build_native_report(
                self.snapshot, self.native, "income_summary", date(2025, 12, 1),
                date(2025, 12, 31), "cash", ar_ap_book=ar_book,
                schedule_books=(schedule,))
            self.assertEqual(january.income_summary, {"supplies": "75.00"})
            self.assertEqual(january.trial_balance, {"cash": "-75.00", "supplies": "75.00"})
            self.assertEqual(december.income_summary, {})

    def test_cash_basis_maps_prepaid_release_to_original_expense_account(self):
        from tempfile import TemporaryDirectory
        from aera.schedules import PrepaidSchedule, SQLitePrepaidScheduleStore

        with TemporaryDirectory() as folder:
            schedule = PrepaidSchedule(
                "prepaid-1", company_id="company-1",
                store=SQLitePrepaidScheduleStore(f"{folder}/prepaid.sqlite"), create=True)
            schedule.record(
                entry_id="fund-december", entry_date=date(2025, 12, 20), kind="addition",
                amount="120.00", source_id="prepaid-add",
                ledger_receipt={
                    "command_id": "prepaid-add-command", "generation": 1,
                    "payload_hash": "a" * 64, "native_transaction_id": "prepaid-add-tx",
                    "posted_on": "2025-12-20", "currency": "USD",
                    "splits": ({"account_id": "prepaid_asset", "value": "120.00", "memo": "asset"},
                               {"account_id": "cash", "value": "-120.00", "memo": "cash"}),
                })
            schedule.record(
                entry_id="release-january", entry_date=date(2026, 1, 10), kind="release",
                amount="30.00", source_id="prepaid-release",
                ledger_receipt={
                    "command_id": "prepaid-release-command", "generation": 2,
                    "payload_hash": "b" * 64, "native_transaction_id": "prepaid-release-tx",
                    "posted_on": "2026-01-10", "currency": "USD",
                "splits": ({"account_id": "supplies", "value": "10.00", "memo": "expense"},
                           {"account_id": "insurance", "value": "20.00", "memo": "expense"},
                               {"account_id": "prepaid_asset", "value": "-30.00", "memo": "asset"}),
                })
            schedule.record(
                entry_id="reverse-january", entry_date=date(2026, 1, 15), kind="reversal",
                amount="10.00", source_id="prepaid-reversal",
                reverses_entry_id="release-january",
                ledger_receipt={
                    "command_id": "prepaid-reversal-command", "generation": 3,
                    "payload_hash": "c" * 64, "native_transaction_id": "prepaid-reversal-tx",
                    "posted_on": "2026-01-15", "currency": "USD",
                "splits": ({"account_id": "supplies", "value": "-3.33", "memo": "expense"},
                           {"account_id": "insurance", "value": "-6.67", "memo": "expense"},
                               {"account_id": "prepaid_asset", "value": "10.00", "memo": "asset"}),
                })
            self.snapshot.metadata = {"company_id": "company-1", "currency": "USD"}
            self.native.details["accounts"].append({"id": "insurance", "type": "EXPENSE"})
            self.native.details["accounts"].extend([
                {"id": "prepaid_asset", "type": "ASSET"},
            ])
            self.native.details["transactions"] = [
                {"id": "prepaid-add-tx", "posted_on": "2025-12-20", "currency": "USD",
                 "description": "Prepaid schedule addition: prepaid-1 / fund-december",
                 "splits": [
                     {"id": "fund-asset", "account_id": "prepaid_asset", "memo": "asset",
                      "value": {"num": 12000, "denom": 100}},
                     {"id": "fund-cash", "account_id": "cash", "memo": "cash",
                      "value": {"num": -12000, "denom": 100}},
                 ]},
                {"id": "prepaid-release-tx", "posted_on": "2026-01-10", "currency": "USD",
                 "description": "Prepaid schedule release: prepaid-1 / release-january",
                 "splits": [
                     {"id": "release-supplies", "account_id": "supplies", "memo": "expense",
                      "value": {"num": 1000, "denom": 100}},
                     {"id": "release-insurance", "account_id": "insurance", "memo": "expense",
                      "value": {"num": 2000, "denom": 100}},
                     {"id": "release-asset", "account_id": "prepaid_asset", "memo": "asset",
                      "value": {"num": -3000, "denom": 100}},
                 ]},
                {"id": "prepaid-reversal-tx", "posted_on": "2026-01-15", "currency": "USD",
                 "description": "Prepaid schedule reversal: prepaid-1 / reverse-january",
                 "splits": [
                     {"id": "reverse-supplies", "account_id": "supplies", "memo": "expense",
                      "value": {"num": -333, "denom": 100}},
                     {"id": "reverse-insurance", "account_id": "insurance", "memo": "expense",
                      "value": {"num": -667, "denom": 100}},
                     {"id": "reverse-asset", "account_id": "prepaid_asset", "memo": "asset",
                      "value": {"num": 1000, "denom": 100}},
                 ]},
            ]
            ar_book = self._empty_durable_ar_ap(folder)
            january = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 1, 31), "cash", ar_ap_book=ar_book,
                schedule_books=(schedule,))
            december = build_native_report(
                self.snapshot, self.native, "income_summary", date(2025, 12, 1),
                date(2025, 12, 31), "cash", ar_ap_book=ar_book,
                schedule_books=(schedule,))
            self.assertEqual(january.income_summary,
                             {"insurance": "13.33", "supplies": "6.67"})
            # The prepaid asset legs stay on the cash basis so each period balances:
            # January releases 30.00 and the reversal restores 10.00, leaving -20.00.
            self.assertEqual(january.trial_balance,
                             {"insurance": "13.33", "prepaid_asset": "-20.00", "supplies": "6.67"})
            self.assertEqual(december.income_summary, {})
            self.assertEqual(december.trial_balance, {"cash": "-120.00", "prepaid_asset": "120.00"})

    def test_cash_basis_recognizes_refund_on_refund_date_from_posted_credit_memo(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.models import PostingCommand, SplitInput
        from aera.storage import Receipt

        with TemporaryDirectory() as folder:
            ar = ArApBook(store=SQLiteArApStore(f"{folder}/refund-ar.sqlite"), create=True)
            ar.create_document("credit", "CM-1", "customer-1", "30.00")
            ar.apply_refund("CM-1", "10.00", "refund-1", fee="1.00")
            self.snapshot.metadata = {"company_id": "company-1", "currency": "USD"}
            with self.assertRaisesRegex(ValueError, "refunds lack ledger recognition"):
                build_native_report(
                    self.snapshot, self.native, "income_summary", date(2026, 12, 1),
                    date(2026, 12, 31), "cash", ar_ap_book=ar)
            credit = PostingCommand(
                "credit-command", "company-1", "2026-12-01", "USD", "credit memo",
                (SplitInput("ar", "-30.00", "credit AR"),
                 SplitInput("returns", "30.00", "sales returns")))
            refund = PostingCommand(
                "refund-command", "company-1", "2026-12-10", "USD", "refund",
                (SplitInput("ar", "10.00", "credit balance"),
                 SplitInput("cash", "-11.00", "refund cash"),
                 SplitInput("fee", "1.00", "refund fee")))
            for event_id, command, kind, txn_id, generation, document_id, payment_id in (
                    ("credit:CM-1", credit, "credit", "credit-tx", 1, "CM-1", None),
                    ("customer-refund:refund-1", refund, "customer_refund", "refund-tx", 2,
                     "CM-1", "refund-1")):
                request_hash = str(generation) * 64
                ar.begin_ledger_posting(event_id, command, request_hash, event_type=kind,
                                        document_id=document_id, payment_id=payment_id)
                receipt = Receipt(command.command_id, generation, "c" * 64, txn_id)
                ar.record_ledger_receipt(
                    event_id, command, receipt, request_hash=request_hash, event_type=kind,
                    document_id=document_id, payment_id=payment_id)

            self.native.details["accounts"].extend([
                {"id": "ar", "type": "RECEIVABLE"},
                {"id": "returns", "type": "INCOME"},
                {"id": "fee", "type": "EXPENSE"},
            ])
            self.native.details["transactions"] = [
                {"id": "credit-tx", "posted_on": "2026-12-01", "currency": "USD",
                 "splits": [
                     {"id": "credit-ar", "account_id": "ar", "memo": "credit AR",
                      "value": {"num": -3000, "denom": 100}},
                     {"id": "credit-returns", "account_id": "returns", "memo": "sales returns",
                      "value": {"num": 3000, "denom": 100}},
                 ]},
                {"id": "refund-tx", "posted_on": "2026-12-10", "currency": "USD",
                 "splits": [
                     {"id": "refund-ar", "account_id": "ar", "memo": "credit balance",
                      "value": {"num": 1000, "denom": 100}},
                     {"id": "refund-cash", "account_id": "cash", "memo": "refund cash",
                      "value": {"num": -1100, "denom": 100}},
                     {"id": "refund-fee", "account_id": "fee", "memo": "refund fee",
                      "value": {"num": 100, "denom": 100}},
                 ]},
            ]
            report = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 12, 1),
                date(2026, 12, 31), "cash", ar_ap_book=ar)
            self.assertEqual(report.income_summary, {"fee": "1.00", "returns": "10.00"})
            self.assertEqual(report.trial_balance,
                             {"ar": "0.00", "cash": "-11.00", "fee": "1.00",
                              "returns": "10.00"})

    def test_cross_year_taxed_credit_refund_recognizes_return_and_tax_on_payout_date(self):
        from tempfile import TemporaryDirectory
        from uuid import uuid4
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.models import AccountView, BookView
        from aera.sales_tax import SalesTaxBook
        from aera.storage import Receipt

        with TemporaryDirectory() as folder:
            ar = ArApBook(store=SQLiteArApStore(f"{folder}/ar.sqlite"), create=True)
            tax = SalesTaxBook()
            tax.add_rule("TX", "rate", "10.00", date(2025, 1, 1), "rate-source")
            tax.add_tax_code("standard", "TX", "sales", taxable=True,
                             effective_on=date(2025, 1, 1), source_id="tax-code-source")
            tax.assign_item_tax_code("widget", "standard", date(2025, 1, 1),
                                     source_id="tax-assignment-source")
            ar.add_taxed_invoice(
                "INV-RETURN-YEAR", "customer-1", date(2025, 12, 30), "2025-12", tax,
                ({"item_id": "widget", "description": "Widget", "quantity": "10",
                  "unit_price": "10.00", "source_id": "invoice-line",
                  "location_id": "north"},), source_id="invoice-source")
            ar.add_taxed_credit_memo(
                "CM-RETURN-YEAR", "INV-RETURN-YEAR", date(2025, 12, 31), "2025-12", tax,
                ({"item_id": "widget", "quantity": "3", "source_id": "credit-line",
                  "original_line_source_id": "invoice-line"},), source_id="credit-source")
            ar.apply_refund("CM-RETURN-YEAR", "11.00", "refund-source", fee="1.00")
            snapshot = SimpleNamespace(generation=0, payload_hash="a" * 64,
                                       metadata={"company_id": "company-1", "currency": "USD"})
            accounts = (
                AccountView("ar", "company-1", "USD", 100, "RECEIVABLE"),
                AccountView("sales", "company-1", "USD", 100, "INCOME"),
                AccountView("tax", "company-1", "USD", 100, "LIABILITY"),
                AccountView("returns", "company-1", "USD", 100, "INCOME"),
                AccountView("cash", "company-1", "USD", 100, "BANK"),
                AccountView("fee", "company-1", "USD", 100, "EXPENSE"),
            )
            self.native.book = BookView("company-1", "USD", 100, accounts)
            self.native.details["accounts"].extend([
                {"id": "ar", "type": "RECEIVABLE"},
                {"id": "returns", "type": "INCOME"},
                {"id": "fee", "type": "EXPENSE"},
            ])
            invoice = ar.posting_command(
                "INV-RETURN-YEAR", command_id=str(uuid4()), company_id="company-1",
                posted_on="2025-12-30", currency="USD", receivables_account_id="ar",
                revenue_account_ids={"widget": "sales"}, tax_payable_account_id="tax")
            credit = ar.credit_posting_command(
                "CM-RETURN-YEAR", command_id=str(uuid4()), company_id="company-1",
                posted_on="2025-12-31", currency="USD", receivables_account_id="ar",
                returns_account_id="returns", tax_payable_account_id="tax")
            refund = ar.refund_posting_command(
                "refund-source", command_id=str(uuid4()), company_id="company-1",
                posted_on="2026-01-10", currency="USD", bank_account_id="cash",
                receivables_account_id="ar", fee_expense_account_id="fee")
            receipt_rows = (
                ("invoice:INV-RETURN-YEAR", invoice, "invoice", "INV-RETURN-YEAR", None),
                ("credit:CM-RETURN-YEAR", credit, "credit", "CM-RETURN-YEAR", None),
                ("customer-refund:refund-source", refund, "customer_refund",
                 "CM-RETURN-YEAR", "refund-source"),
            )
            transactions = []
            for generation, (event_id, command, kind, document_id, payment_id) in enumerate(
                    receipt_rows, start=1):
                request_hash = str(generation) * 64
                ar.begin_ledger_posting(event_id, command, request_hash, event_type=kind,
                                        document_id=document_id, payment_id=payment_id)
                txn_id = f"transaction-{generation}"
                receipt = Receipt(command.command_id, generation, "c" * 64, txn_id)
                ar.record_ledger_receipt(event_id, command, receipt, request_hash=request_hash,
                                         event_type=kind, document_id=document_id,
                                         payment_id=payment_id)
                posted = date.fromisoformat(command.posted_on)
                transactions.append({
                    "id": txn_id, "posted_on": posted.isoformat(), "currency": "USD",
                    "splits": [{"id": f"split-{generation}-{index}",
                                "account_id": split.account_id, "memo": split.memo,
                                "value": {"num": int(Decimal(split.value) * 100), "denom": 100}}
                               for index, split in enumerate(command.splits)]})
            self.native.details["transactions"] = transactions
            report = build_native_report(
                snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 1, 31), "cash", ar_ap_book=ar)
            self.assertEqual(report.income_summary, {"fee": "1.00", "returns": "10.00"})
            self.assertEqual(report.trial_balance, {
                "ar": "0.00", "cash": "-12.00", "fee": "1.00",
                "returns": "10.00", "tax": "1.00"})

    @staticmethod
    def _empty_durable_ar_ap(folder):
        from aera.ar_ap import ArApBook, SQLiteArApStore
        return ArApBook(store=SQLiteArApStore(f"{folder}/empty-ar-ap.sqlite"), create=True)

    def test_cash_basis_moves_cross_year_partial_receipt_to_cash_date(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.models import PostingCommand, SplitInput
        from aera.storage import Receipt

        with TemporaryDirectory() as folder:
            ar = ArApBook(store=SQLiteArApStore(f"{folder}/ar.sqlite"), create=True)
            ar.create_document("invoice", "INV-1", "customer-1", "100.00")
            ar.record_customer_payment(
                "payment-1", "customer-1", "40.00",
                ({"document_id": "INV-1", "amount": "40.00"},), fee="1.00")
            invoice = PostingCommand(
                "invoice-command", "company-1", "2025-12-31", "USD", "invoice",
                (SplitInput("ar", "100.00", "invoice AR"),
                 SplitInput("sales", "-90.00", "invoice sales"),
                 SplitInput("tax", "-10.00", "invoice tax"),
                 SplitInput("cogs", "25.00", "FIFO COGS"),
                 SplitInput("inventory", "-25.00", "inventory relieved")))
            payment = PostingCommand(
                "payment-command", "company-1", "2026-01-31", "USD", "receipt",
                (SplitInput("cash", "39.00", "cash"),
                 SplitInput("ar", "-40.00", "AR"),
                 SplitInput("fee", "1.00", "fee")))
            for event_id, command, kind, document_id, payment_id, txn_id, generation in (
                    ("invoice:INV-1", invoice, "invoice", "INV-1", None, "invoice-tx", 1),
                    ("customer-payment:payment-1", payment, "customer_payment", None,
                     "payment-1", "payment-tx", 2)):
                request_hash = "a" * 64 if generation == 1 else "b" * 64
                ar.begin_ledger_posting(event_id, command, request_hash, event_type=kind,
                                        document_id=document_id, payment_id=payment_id)
                receipt = Receipt(command.command_id, generation, "c" * 64, txn_id)
                ar.record_ledger_receipt(event_id, command, receipt, request_hash=request_hash,
                                         event_type=kind, document_id=document_id,
                                         payment_id=payment_id)

            self.snapshot.metadata = {"company_id": "company-1", "currency": "USD"}
            self.native.details["accounts"].append({"id": "ar", "type": "RECEIVABLE"})
            self.native.details["accounts"].append({"id": "fee", "type": "EXPENSE"})
            self.native.details["accounts"].append({"id": "cogs", "type": "EXPENSE"})
            self.native.details["accounts"].append({"id": "inventory", "type": "ASSET"})
            self.native.details["transactions"] = [
                {"id": "invoice-tx", "posted_on": "2025-12-31", "currency": "USD", "splits": [
                    {"id": "i-ar", "account_id": "ar", "memo": "invoice AR",
                     "value": {"num": 10000, "denom": 100}},
                    {"id": "i-sales", "account_id": "sales", "memo": "invoice sales",
                     "value": {"num": -9000, "denom": 100}},
                    {"id": "i-tax", "account_id": "tax", "memo": "invoice tax",
                     "value": {"num": -1000, "denom": 100}},
                    {"id": "i-cogs", "account_id": "cogs", "memo": "FIFO COGS",
                     "value": {"num": 2500, "denom": 100}},
                    {"id": "i-inventory", "account_id": "inventory", "memo": "inventory relieved",
                     "value": {"num": -2500, "denom": 100}},
                ]},
                {"id": "payment-tx", "posted_on": "2026-01-31", "currency": "USD", "splits": [
                    {"id": "p-cash", "account_id": "cash", "memo": "cash",
                     "value": {"num": 3900, "denom": 100}},
                    {"id": "p-ar", "account_id": "ar", "memo": "AR",
                     "value": {"num": -4000, "denom": 100}},
                    {"id": "p-fee", "account_id": "fee", "memo": "fee",
                     "value": {"num": 100, "denom": 100}},
                ]},
            ]
            december_accrual = build_native_report(
                self.snapshot, self.native, "income_summary", date(2025, 12, 1),
                date(2025, 12, 31), "accrual")
            january_accrual = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 1, 31), "accrual")
            self.assertEqual(december_accrual.income_summary,
                             {"cogs": "25.00", "sales": "-90.00"})
            self.assertEqual(december_accrual.trial_balance, {
                "ar": "100.00", "cogs": "25.00", "inventory": "-25.00",
                "sales": "-90.00", "tax": "-10.00"})
            self.assertEqual(january_accrual.income_summary, {"fee": "1.00"})
            self.assertEqual(january_accrual.trial_balance, {
                "ar": "-40.00", "cash": "39.00", "fee": "1.00"})
            report = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 1, 31), "cash", ar_ap_book=ar)
            self.assertEqual(report.income_summary, {
                "cogs": "10.00", "fee": "1.00", "sales": "-36.00"})
            self.assertEqual(report.trial_balance, {
                "ar": "0.00", "cash": "39.00", "cogs": "10.00", "fee": "1.00",
                "inventory": "-10.00", "sales": "-36.00", "tax": "-4.00"})
            self.assertIn("cash-recognition:payment-1:INV-1:invoice-tx:split:1",
                          {row["source_id"] for row in report.general_ledger})
            unlinked_transaction = {
                "id": "unlinked-ar-tx", "posted_on": "2026-01-15", "currency": "USD",
                "splits": [
                    {"id": "u-ar", "account_id": "ar", "memo": "unlinked AR",
                     "value": {"num": 500, "denom": 100}},
                    {"id": "u-cash", "account_id": "cash", "memo": "unlinked cash",
                     "value": {"num": -500, "denom": 100}},
                ],
            }
            self.native.details["transactions"].append(unlinked_transaction)
            with self.assertRaisesRegex(ValueError, "without AR/AP lineage"):
                build_native_report(
                    self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                    date(2026, 1, 31), "cash", ar_ap_book=ar)
            self.native.details["transactions"].pop()
            self.native.details["transactions"][0]["splits"][1]["value"] = {
                "num": -9999, "denom": 100}
            with self.assertRaisesRegex(ValueError, "differ from the durable receipt"):
                build_native_report(
                    self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                    date(2026, 1, 31), "cash", ar_ap_book=ar)
            self.native.details["transactions"][0]["splits"][1]["value"] = {
                "num": -9000, "denom": 100}
            ar.create_document("credit", "CR-1", "customer-1", "5.00")
            ar.record_credit_application("CR-1", "INV-1", "5.00", "credit-apply-1")
            after_non_cash_credit = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 1, 31), "cash", ar_ap_book=ar)
            self.assertEqual(after_non_cash_credit.income_summary, {
                "cogs": "10.00", "fee": "1.00", "sales": "-36.00"})
            self.assertEqual(after_non_cash_credit.trial_balance, {
                "ar": "0.00", "cash": "39.00", "cogs": "10.00", "fee": "1.00",
                "inventory": "-10.00", "sales": "-36.00", "tax": "-4.00"})
            ar.record_customer_payment_reversal("payment-1", "reversal-1")
            with self.assertRaisesRegex(ValueError, "reversals lack ledger recognition"):
                build_native_report(
                    self.snapshot, self.native, "trial_balance", date(2026, 1, 1),
                    date(2026, 2, 28), "cash", ar_ap_book=ar)
            reversal = PostingCommand(
                "payment-reversal-command", "company-1", "2026-02-28", "USD",
                "Reversal of customer payment",
                (SplitInput("cash", "-39.00", "cash reversal"),
                 SplitInput("ar", "40.00", "AR reversal"),
                 SplitInput("fee", "-1.00", "fee reversal")))
            reversal_event_id = "customer-payment-reversal:reversal-1"
            reversal_hash = "d" * 64
            ar.begin_ledger_posting(
                reversal_event_id, reversal, reversal_hash,
                event_type="customer_payment_reversal", payment_id="payment-1",
                reversal_source_id="reversal-1")
            reversal_receipt = Receipt(
                reversal.command_id, 3, "e" * 64, "payment-reversal-tx")
            ar.record_ledger_receipt(
                reversal_event_id, reversal, reversal_receipt,
                request_hash=reversal_hash, event_type="customer_payment_reversal",
                payment_id="payment-1", reversal_source_id="reversal-1")
            self.native.details["transactions"].append({
                "id": "payment-reversal-tx", "posted_on": "2026-02-28", "currency": "USD",
                "splits": [
                    {"id": "r-cash", "account_id": "cash", "memo": "cash reversal",
                     "value": {"num": -3900, "denom": 100}},
                    {"id": "r-ar", "account_id": "ar", "memo": "AR reversal",
                     "value": {"num": 4000, "denom": 100}},
                    {"id": "r-fee", "account_id": "fee", "memo": "fee reversal",
                     "value": {"num": -100, "denom": 100}},
                ]})
            february_cash = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 2, 1),
                date(2026, 2, 28), "cash", ar_ap_book=ar)
            self.assertEqual(february_cash.income_summary,
                             {"cogs": "-10.00", "fee": "-1.00", "sales": "36.00"})
            self.assertEqual(february_cash.trial_balance, {
                "ar": "0.00", "cash": "-39.00", "cogs": "-10.00", "fee": "-1.00",
                "inventory": "10.00", "sales": "36.00", "tax": "4.00"})
            settled_and_reversed = build_native_report(
                self.snapshot, self.native, "trial_balance", date(2026, 1, 1),
                date(2026, 2, 28), "cash", ar_ap_book=ar)
            self.assertEqual(settled_and_reversed.trial_balance, {
                "ar": "0.00", "cash": "0.00", "cogs": "0.00", "fee": "0.00",
                "inventory": "0.00", "sales": "0.00", "tax": "0.00"})

    def test_rejects_native_amount_that_exceeds_currency_precision(self):
        self.native.details["transactions"][0]["splits"][0]["value"] = {"num": 1, "denom": 3}
        with self.assertRaises(ValueError):
            build_native_report(self.snapshot, self.native, "trial_balance",
                                date(2026, 1, 1), date(2026, 1, 31), "accrual")

    def test_rejects_postings_to_structural_root_account(self):
        self.native.details["transactions"][0]["splits"][0]["account_id"] = "root"
        with self.assertRaises(ValueError):
            build_native_report(self.snapshot, self.native, "trial_balance",
                                date(2026, 1, 1), date(2026, 1, 31), "accrual")


if __name__ == "__main__":
    unittest.main()
