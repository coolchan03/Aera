"""One quarter on both bases, reconciled (M10.03).

December 2025 to February 2026 with a cross-year invoice paid in two parts with
a processor fee, FIFO cost of goods sold, a prepaid insurance policy and an
accrued supplies bill paid in part. Every expected figure is worked out by hand
in the comments from the source documents, not from the code under test.
"""
from datetime import date
from decimal import Decimal
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from aera.ar_ap import ArApBook, SQLiteArApStore
from aera.models import PostingCommand, SplitInput
from aera.native_reports import build_native_report
from aera.reports import ReportEngine, ReportError
from aera.schedules import AccrualSchedule, PrepaidSchedule, SQLitePrepaidScheduleStore
from aera.storage import Receipt


def split(split_id, account_id, memo, cents):
    return {"id": split_id, "account_id": account_id, "memo": memo,
            "value": {"num": cents, "denom": 100}}


def receipt(command_id, generation, txn_id, posted_on, splits):
    return {"command_id": command_id, "generation": generation, "payload_hash": "f" * 64,
            "native_transaction_id": txn_id, "posted_on": posted_on, "currency": "USD",
            "splits": splits}


class QuarterOnBothBasesTests(unittest.TestCase):
    def build(self, folder):
        ar = ArApBook(store=SQLiteArApStore(f"{folder}/ar.sqlite"), create=True)
        ar.create_document("invoice", "INV-1", "customer-1", "100.00")
        ar.record_customer_payment("payment-1", "customer-1", "40.00",
                                   ({"document_id": "INV-1", "amount": "40.00"},), fee="1.00")
        ar.record_customer_payment("payment-2", "customer-1", "60.00",
                                   ({"document_id": "INV-1", "amount": "60.00"},))
        invoice = PostingCommand(
            "invoice-command", "company-1", "2025-12-31", "USD", "invoice",
            (SplitInput("ar", "100.00", "invoice AR"), SplitInput("sales", "-90.00", "invoice sales"),
             SplitInput("tax", "-10.00", "invoice tax"), SplitInput("cogs", "25.00", "FIFO COGS"),
             SplitInput("inventory", "-25.00", "inventory relieved")))
        first = PostingCommand(
            "payment-1-command", "company-1", "2026-01-31", "USD", "receipt",
            (SplitInput("cash", "39.00", "cash"), SplitInput("ar", "-40.00", "AR"),
             SplitInput("fee", "1.00", "fee")))
        second = PostingCommand(
            "payment-2-command", "company-1", "2026-02-15", "USD", "receipt",
            (SplitInput("cash", "60.00", "cash"), SplitInput("ar", "-60.00", "AR")))
        for generation, (event_id, command, kind, document_id, payment_id, txn_id) in enumerate((
                ("invoice:INV-1", invoice, "invoice", "INV-1", None, "invoice-tx"),
                ("customer-payment:payment-1", first, "customer_payment", None, "payment-1", "payment-1-tx"),
                ("customer-payment:payment-2", second, "customer_payment", None, "payment-2", "payment-2-tx")),
                start=1):
            request_hash = format(generation, "x") * 64
            ar.begin_ledger_posting(event_id, command, request_hash, event_type=kind,
                                    document_id=document_id, payment_id=payment_id)
            ar.record_ledger_receipt(event_id, command, Receipt(command.command_id, generation, "c" * 64, txn_id),
                                     request_hash=request_hash, event_type=kind,
                                     document_id=document_id, payment_id=payment_id)
        prepaid = PrepaidSchedule("insurance", company_id="company-1",
                                  store=SQLitePrepaidScheduleStore(f"{folder}/prepaid.sqlite"), create=True)
        prepaid.record(entry_id="fund", entry_date=date(2025, 12, 20), kind="addition", amount="120.00",
                       source_id="policy-invoice", ledger_receipt=receipt(
                           "fund-command", 4, "fund-tx", "2025-12-20",
                           ({"account_id": "prepaid", "value": "120.00", "memo": "asset"},
                            {"account_id": "cash", "value": "-120.00", "memo": "cash"})))
        prepaid.record(entry_id="january", entry_date=date(2026, 1, 10), kind="release", amount="30.00",
                       source_id="policy-january", ledger_receipt=receipt(
                           "release-command", 5, "release-tx", "2026-01-10",
                           ({"account_id": "insurance", "value": "30.00", "memo": "expense"},
                            {"account_id": "prepaid", "value": "-30.00", "memo": "asset"})))
        accrual = AccrualSchedule("supplies-bill", company_id="company-1",
                                  store=SQLitePrepaidScheduleStore(f"{folder}/accrual.sqlite"), create=True)
        accrual.record(entry_id="accrue", entry_date=date(2025, 12, 31), kind="addition", amount="250.00",
                       source_id="supplies-delivery", ledger_receipt=receipt(
                           "accrue-command", 6, "accrue-tx", "2025-12-31",
                           ({"account_id": "supplies", "value": "250.00", "memo": "expense"},
                            {"account_id": "accrued", "value": "-250.00", "memo": "liability"})))
        accrual.record(entry_id="pay", entry_date=date(2026, 1, 15), kind="release", amount="100.00",
                       source_id="supplies-payment", ledger_receipt=receipt(
                           "pay-command", 7, "pay-tx", "2026-01-15",
                           ({"account_id": "accrued", "value": "100.00", "memo": "liability"},
                            {"account_id": "cash", "value": "-100.00", "memo": "cash"})))
        accounts = [{"id": "root", "type": "ROOT"}] + [
            {"id": account_id, "type": kind} for account_id, kind in (
                ("sales", "INCOME"), ("tax", "LIABILITY"), ("cash", "BANK"), ("ar", "RECEIVABLE"),
                ("fee", "EXPENSE"), ("cogs", "EXPENSE"), ("inventory", "ASSET"), ("prepaid", "ASSET"),
                ("insurance", "EXPENSE"), ("supplies", "EXPENSE"), ("accrued", "LIABILITY"))]
        transactions = [
            {"id": "fund-tx", "posted_on": "2025-12-20", "currency": "USD",
             "description": "Prepaid schedule addition: insurance / fund",
             "splits": [split("f1", "prepaid", "asset", 12000), split("f2", "cash", "cash", -12000)]},
            {"id": "invoice-tx", "posted_on": "2025-12-31", "currency": "USD", "splits": [
                split("i1", "ar", "invoice AR", 10000), split("i2", "sales", "invoice sales", -9000),
                split("i3", "tax", "invoice tax", -1000), split("i4", "cogs", "FIFO COGS", 2500),
                split("i5", "inventory", "inventory relieved", -2500)]},
            {"id": "accrue-tx", "posted_on": "2025-12-31", "currency": "USD",
             "description": "Accrual schedule addition: supplies-bill / accrue",
             "splits": [split("a1", "supplies", "expense", 25000),
                        split("a2", "accrued", "liability", -25000)]},
            {"id": "release-tx", "posted_on": "2026-01-10", "currency": "USD",
             "description": "Prepaid schedule release: insurance / january",
             "splits": [split("r1", "insurance", "expense", 3000), split("r2", "prepaid", "asset", -3000)]},
            {"id": "pay-tx", "posted_on": "2026-01-15", "currency": "USD",
             "description": "Accrual schedule release: supplies-bill / pay",
             "splits": [split("s1", "accrued", "liability", 10000), split("s2", "cash", "cash", -10000)]},
            {"id": "payment-1-tx", "posted_on": "2026-01-31", "currency": "USD", "splits": [
                split("p1", "cash", "cash", 3900), split("p2", "ar", "AR", -4000), split("p3", "fee", "fee", 100)]},
            {"id": "payment-2-tx", "posted_on": "2026-02-15", "currency": "USD", "splits": [
                split("q1", "cash", "cash", 6000), split("q2", "ar", "AR", -6000)]},
        ]
        snapshot = SimpleNamespace(generation=9, payload_hash="a" * 64,
                                   metadata={"company_id": "company-1", "currency": "USD"})
        native = SimpleNamespace(book=SimpleNamespace(fraction=100),
                                 details={"accounts": accounts, "transactions": transactions})

        def report(start, end, basis):
            options = {} if basis == "accrual" else {"ar_ap_book": ar, "schedule_books": (prepaid, accrual)}
            return build_native_report(snapshot, native, "income_summary", start, end, basis, **options)
        return report

    def test_each_month_and_the_quarter_reconcile_accrual_to_cash(self):
        with TemporaryDirectory() as folder:
            report = self.build(folder)
            months = ((date(2025, 12, 1), date(2025, 12, 31)), (date(2026, 1, 1), date(2026, 1, 31)),
                      (date(2026, 2, 1), date(2026, 2, 28)))
            results = [ReportEngine.reconcile_bases(report(*span, "accrual"), report(*span, "cash"))
                       for span in months]
            quarter = ReportEngine.reconcile_bases(report(date(2025, 12, 1), date(2026, 2, 28), "accrual"),
                                                   report(date(2025, 12, 1), date(2026, 2, 28), "cash"))

        # December. Accrual: sales 90.00 less COGS 25.00 and accrued supplies 250.00 = -185.00.
        # Cash: nothing collected or expensed; the 120.00 policy payment sits in the prepaid
        # asset on both bases. The gap is the uncollected invoice (AR 100.00, with its tax
        # 10.00 and inventory 25.00 still unrecognized) and the unpaid supplies bill 250.00:
        # 100 - 10 - 25 - 250 = -185.
        december = results[0]
        self.assertEqual((december["accrual_profit"], december["cash_profit"], december["difference"]),
                         ("-185.00", "0.00", "-185.00"))
        self.assertEqual({key: row["difference"] for key, row in december["balance_accounts"].items()},
                         {"accrued": "-250.00", "ar": "100.00", "inventory": "-25.00", "tax": "-10.00"})

        # January. Accrual: insurance 30.00 and fee 1.00 = -31.00. Cash: 40% of the invoice
        # is collected, so sales 36.00 less COGS 10.00, fee 1.00, insurance 30.00 and the
        # 100.00 paid on the supplies bill = -105.00. Gap 74.00 = accrued paid down 100.00,
        # less AR collected 40.00, plus tax 4.00 and inventory 10.00 recognized on cash.
        january = results[1]
        self.assertEqual((january["accrual_profit"], january["cash_profit"], january["difference"]),
                         ("-31.00", "-105.00", "74.00"))
        self.assertEqual({key: row["difference"] for key, row in january["balance_accounts"].items()},
                         {"accrued": "100.00", "ar": "-40.00", "inventory": "10.00", "tax": "4.00"})
        self.assertEqual(january["income_accounts"]["supplies"],
                         {"accrual": "0.00", "cash": "100.00", "difference": "-100.00"})

        # February. Accrual: nothing. Cash: the other 60% of the invoice, sales 54.00 less
        # COGS 15.00 = 39.00. Gap -39.00 = AR -60.00 + tax 6.00 + inventory 15.00.
        february = results[2]
        self.assertEqual((february["accrual_profit"], february["cash_profit"], february["difference"]),
                         ("0.00", "39.00", "-39.00"))

        # The quarter. Accrual -185.00 - 31.00 + 0 = -216.00; cash 0 - 105.00 + 39.00 = -66.00.
        # The invoice is fully collected, so the only gap left is the 150.00 still owed on
        # the supplies bill (250.00 accrued less 100.00 paid).
        self.assertEqual((quarter["accrual_profit"], quarter["cash_profit"], quarter["difference"]),
                         ("-216.00", "-66.00", "-150.00"))
        self.assertEqual({key: row["difference"] for key, row in quarter["balance_accounts"].items()},
                         {"accrued": "-150.00"})
        self.assertEqual(sum(Decimal(item["cash_profit"]) for item in results), Decimal(quarter["cash_profit"]))

    def test_reports_from_different_books_or_periods_are_refused(self):
        with TemporaryDirectory() as folder:
            report = self.build(folder)
            december = (date(2025, 12, 1), date(2025, 12, 31))
            accrual, cash = report(*december, "accrual"), report(*december, "cash")
            january_cash = report(date(2026, 1, 1), date(2026, 1, 31), "cash")
        with self.assertRaisesRegex(ReportError, "accrual report first"):
            ReportEngine.reconcile_bases(cash, accrual)
        with self.assertRaisesRegex(ReportError, "same dated period"):
            ReportEngine.reconcile_bases(accrual, january_cash)


    def test_an_unbalanced_report_is_refused(self):
        from aera.reports import SourcePosting
        engine = ReportEngine()
        day = date(2026, 1, 5)

        def snapshot(basis, rows):
            return engine.build([SourcePosting(account, kind, amount, day, f"{basis}-{index}", basis)
                                 for index, (account, kind, amount) in enumerate(rows)],
                                basis=basis, generation=1, book_hash="b" * 64,
                                period_start=day, period_end=day)
        accrual = snapshot("accrual", [("sales", "INCOME", "-10.00"), ("ar", "ASSET", "10.00")])
        lopsided = snapshot("cash", [("sales", "INCOME", "-10.00")])
        with self.assertRaisesRegex(ReportError, "cash trial balance does not balance"):
            ReportEngine.reconcile_bases(accrual, lopsided)
        cash = snapshot("cash", [])
        result = ReportEngine.reconcile_bases(accrual, cash)
        # 10.00 of sales on account: accrual profit 10.00, cash 0.00, all of it in receivables.
        self.assertEqual((result["accrual_profit"], result["cash_profit"]), ("10.00", "0.00"))
        self.assertEqual(result["balance_accounts"]["ar"]["difference"], "10.00")

    def test_reports_with_different_filters_are_refused(self):
        from aera.reports import SourcePosting
        engine = ReportEngine()
        day = date(2026, 1, 5)
        rows = [SourcePosting("sales", "INCOME", "-10.00", day, "s1", "accrual",
                              dimensions={"class": "retail"}),
                SourcePosting("ar", "ASSET", "10.00", day, "s2", "accrual",
                              dimensions={"class": "retail"})]
        accrual = engine.build(rows, basis="accrual", generation=1, book_hash="b" * 64,
                               period_start=day, period_end=day, filters={"class": "retail"})
        cash = engine.build([], basis="cash", generation=1, book_hash="b" * 64,
                            period_start=day, period_end=day)
        with self.assertRaisesRegex(ReportError, "same filters and grouping"):
            ReportEngine.reconcile_bases(accrual, cash)
        filtered_cash = engine.build([], basis="cash", generation=1, book_hash="b" * 64,
                                     period_start=day, period_end=day, filters={"class": "retail"})
        self.assertEqual(ReportEngine.reconcile_bases(accrual, filtered_cash)["difference"], "10.00")

    def test_sub_cent_amounts_are_compared_exactly(self):
        from aera.reports import SourcePosting
        engine = ReportEngine()
        day = date(2026, 1, 5)
        # 10.005 of sales on account: the gap is 10.005 exactly, shown unrounded.
        accrual = engine.build([SourcePosting("sales", "INCOME", "-10.005", day, "a1", "accrual"),
                                SourcePosting("ar", "ASSET", "10.005", day, "a2", "accrual")],
                               basis="accrual", generation=1, book_hash="b" * 64,
                               period_start=day, period_end=day)
        cash = engine.build([], basis="cash", generation=1, book_hash="b" * 64,
                            period_start=day, period_end=day)
        result = ReportEngine.reconcile_bases(accrual, cash)
        self.assertEqual((result["accrual_profit"], result["difference"]), ("10.005", "10.005"))
        self.assertEqual(result["balance_accounts"]["ar"]["difference"], "10.005")

    def test_a_reversal_split_across_layers_adds_up_to_its_amount(self):
        from aera.native_reports import _split_reversal
        layers = [{"amount": Decimal("10.00")}] * 3
        # 10.00 of a 30.00 release spread evenly: 3.33 + 3.33 + 3.34 = 10.00.
        self.assertEqual(_split_reversal(layers, Decimal("10.00"), Decimal("30.00")),
                         [Decimal("3.33"), Decimal("3.33"), Decimal("3.34")])
        self.assertEqual(sum(_split_reversal(layers, Decimal("20.00"), Decimal("30.00"))),
                         Decimal("20.00"))


if __name__ == "__main__":
    unittest.main()
