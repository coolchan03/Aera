import unittest
from datetime import date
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
                 SplitInput("tax", "-10.00", "invoice tax")))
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
            self.native.details["transactions"] = [
                {"id": "invoice-tx", "posted_on": "2025-12-31", "currency": "USD", "splits": [
                    {"id": "i-ar", "account_id": "ar", "memo": "invoice AR",
                     "value": {"num": 10000, "denom": 100}},
                    {"id": "i-sales", "account_id": "sales", "memo": "invoice sales",
                     "value": {"num": -9000, "denom": 100}},
                    {"id": "i-tax", "account_id": "tax", "memo": "invoice tax",
                     "value": {"num": -1000, "denom": 100}},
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
            report = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 1, 31), "cash", ar_ap_book=ar)
            self.assertEqual(report.income_summary, {"fee": "1.00", "sales": "-36.00"})
            self.assertEqual(report.trial_balance, {
                "ar": "0.00", "cash": "39.00", "fee": "1.00", "sales": "-36.00",
                "tax": "-4.00"})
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
                "num": -10000, "denom": 100}
            ar.create_document("credit", "CR-1", "customer-1", "5.00")
            ar.record_credit_application("CR-1", "INV-1", "5.00", "credit-apply-1")
            with self.assertRaisesRegex(ValueError, "credits, refunds or reversals"):
                build_native_report(
                    self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                    date(2026, 1, 31), "cash", ar_ap_book=ar)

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
