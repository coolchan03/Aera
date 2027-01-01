"""Customer returns of stock: one entry, original cost, partial then final, refusals. Controlled ledger double."""
from decimal import Decimal

from aera import inventory_posting
from aera import itemized_documents as docs
from aera.company_records import load_state
from aera.party_book import RecordError
from aera.ui import inventory_service, services
from tests import test_itemized_inventory as base

D = Decimal


class CustomerReturnTests(base.ItemizedInventoryBase):
    def invoice(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields(lines=[
            {"description": "Widget sale", "quantity": "3", "unit_price": "50.00", "account_id": self.sales,
             "item_id": "WIDGET"}]))
        services.post_document(self.ws, doc_id)
        return doc_id

    def totals(self):
        out = {}
        for entry in self.postings():
            for account, value in entry["splits"]:
                out[account] = out.get(account, D("0")) + D(value)
        return out

    def test_partial_then_final_return_restores_cost_and_clears_the_invoice(self):
        doc_id = self.invoice()
        services.return_items(self.ws, doc_id, "1=1", "2026-03-10")
        totals = self.totals()
        self.assertEqual((totals[self.sales], totals[self.cogs_account], totals[self.inventory_account]),
                         (D("-100"), D("24"), D("96")))
        report = inventory_service.reconcile(self.ws)
        self.assertTrue(report["reconciled"], report)
        services.return_items(self.ws, doc_id, "1=2", "2026-03-11")
        totals = self.totals()
        self.assertEqual((totals[self.sales], totals[self.cogs_account], totals[self.inventory_account],
                          totals[self.ids["Accounts receivable"]]), (D("0"), D("0"), D("120"), D("0")))
        self.assertEqual(load_state(self.store)["receivables"].balance(doc_id), D("0"))
        self.assertTrue(inventory_service.reconcile(self.ws)["reconciled"])
        self.assertEqual(inventory_service.item_ledger(self.ws)[-1]["on_hand"], "10")

    def test_refusals_leave_everything_as_it_was(self):
        doc_id = self.invoice()
        count = len(self.postings())
        for lines, day in (("1=4", "2026-03-10"), ("2=1", "2026-03-10"), ("1=1", "2026-02-01"),
                           ("1=1", "2026-03-01"), ("nonsense", "2026-03-10")):
            with self.subTest(lines=lines, day=day), self.assertRaises(RecordError):
                services.return_items(self.ws, doc_id, lines, day)
        self.assertEqual(len(self.postings()), count)

    def test_a_paid_invoice_is_refused_until_refunded(self):
        doc_id = self.invoice()
        services.record_payment(self.ws, doc_id, "150.00", "2026-03-05")
        count = len(self.postings())
        with self.assertRaisesRegex(RecordError, "Refund the payment first"):
            services.return_items(self.ws, doc_id, "1=1", "2026-03-10")
        self.assertEqual(len(self.postings()), count)


class SalesTaxReportTests(base.ItemizedInventoryBase):
    def test_figures_split_taxed_and_untaxed_sales(self):
        doc_id = docs.approve_document(self.store, dict(self.invoice_fields(lines=[
            {"description": "Goods", "quantity": "1", "unit_price": "200.00", "account_id": self.sales,
             "taxable": True},
            {"description": "Service", "quantity": "1", "unit_price": "50.00", "account_id": self.sales}]),
            tax_rate="8.25", tax_account=self.office))
        self.assertTrue(doc_id)
        rows = services.sales_tax_report(self.ws, "2026-01-01", "2026-12-31").rows
        self.assertEqual(rows[1][2:], ["8.25", "250.00", "200.00", "50.00", "16.50", "0.00"])


class VendorReturnTests(base.ItemizedInventoryBase):
    def test_returned_goods_leave_stock_and_reduce_what_is_owed(self):
        bill = docs.approve_document(self.store, {
            "kind": "AP", "party_id": self.vendor, "document_number": "B-77", "posted_on": "2026-03-01",
            "lines": [{"description": "Widgets", "quantity": "5", "unit_price": "20.00", "item_id": "WIDGET",
                       "account_id": self.materials}], "tax_rate": "0"})
        services.post_document(self.ws, bill, actor="Test")
        return_id = services.return_items(self.ws, bill, "1=2", "2026-03-05")
        book = load_state(self.store)["receivables"]
        self.assertEqual(book.balance(bill), D("60.00"))
        splits = dict((a, v) for a, v in self.postings()[-1]["splits"])
        self.assertEqual(splits[self.mapping["payable"]], "40.00")
        # Weighted or first-in cost differs from the billed price; the difference is cost of goods sold.
        self.assertEqual(sum(D(v) for v in splits.values()), 0)
        result = inventory_posting.reconcile(self.store)
        self.assertTrue(result["reconciled"], result)
        with self.assertRaisesRegex(Exception, "left to return"):
            services.return_items(self.ws, bill, "1=4", "2026-03-06")
        self.assertTrue(return_id)


class ReturnNumbersRepeatTests(base.ItemizedInventoryBase):
    def test_vendor_return_after_customer_returns_keeps_stock_and_ledger_together(self):
        def post(fields):
            doc_id = docs.approve_document(self.store, fields)
            services.post_document(self.ws, doc_id, actor="Test")
            return doc_id
        sale = post(self.invoice_fields(posted_on="2026-03-04", lines=[
            {"description": "W", "quantity": "3", "unit_price": "27.00", "account_id": self.sales, "item_id": "WIDGET"}]))
        services.return_items(self.ws, sale, "1=1", "2026-03-06")
        services.return_items(self.ws, sale, "1=1", "2026-03-08")
        bill = post({"kind": "AP", "party_id": self.vendor, "document_number": "B-9", "posted_on": "2026-03-12",
                     "tax_rate": "0", "lines": [{"description": "W", "quantity": "4", "unit_price": "50.64",
                                                 "item_id": "WIDGET", "account_id": self.materials}]})
        post(self.invoice_fields(number="INV-9002", posted_on="2026-03-13", lines=[
            {"description": "W", "quantity": "6", "unit_price": "29.00", "account_id": self.sales, "item_id": "WIDGET"}]))
        services.return_items(self.ws, bill, "1=3", "2026-03-16")
        result = inventory_posting.reconcile(self.store)
        self.assertTrue(result["reconciled"], result)
