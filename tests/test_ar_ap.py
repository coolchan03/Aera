import unittest
from types import MappingProxyType
from datetime import date
from decimal import Decimal
import sqlite3
import tempfile
from uuid import uuid4

from aera.ar_ap import ArApBook, DocumentError, SQLiteArApStore
from aera.models import AccountView, BookView
from aera.sales_tax import SalesTaxBook, TaxRuleError
from aera.inventory import InventoryBook, SQLiteInventoryStore
from aera.validation import validate_posting


class ArApTests(unittest.TestCase):
    def test_credit_application_and_reversal_restore_both_sides_after_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SQLiteArApStore(folder + "/book.sqlite")
            book = ArApBook(store=store, create=True)
            book.add_document("invoice", "inv", "buyer", "100.00")
            book.add_document("credit", "cm", "buyer", "40.00")
            book.add_document("credit", "other", "buyer", "40.00")
            book.record_credit_application("cm", "inv", "25.00", "first")
            book = ArApBook(store=store)
            book.record_credit_application("cm", "inv", "15.00", "second")
            book = ArApBook(store=store)
            self.assertEqual(book.document_snapshot("inv").balance, "60.00")
            self.assertEqual(book.document_snapshot("cm").status, "paid")
            self.assertEqual(book.settlements[0]["credit_id"], "cm")
            book.record_settlement_reversal("first", "undo")
            book = ArApBook(store=store)
            self.assertEqual(book.document_snapshot("inv").balance, "85.00")
            self.assertEqual(book.document_snapshot("cm").balance, "25.00")
            self.assertEqual(book.document_snapshot("cm").status, "partially_paid")
            self.assertEqual(book.document_snapshot("other").balance, "40.00")
            self.assertEqual([row["credit_id"] for row in book.settlement_history], ["cm"] * 3)
            with self.assertRaises(DocumentError):
                book.record_settlement_reversal("first", "duplicate")
            for links in ({}, {"first": "cm", "second": "other"},
                          {"first": "other", "second": "cm"}):
                with self.subTest(links=links):
                    revision, payload = store.load()
                    payload["credit_sources"] = links
                    store.save("default", revision, payload)
                    with self.assertRaisesRegex(DocumentError, "semantic validation"):
                        ArApBook(store=store)

    def test_deposit_and_batch_persist_once_with_exact_balances(self):
        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/book.sqlite"
            book = ArApBook(store=SQLiteArApStore(path), create=True)
            book.add_document("invoice", "inv", "buyer", "100.00")
            book.add_document("credit", "cm", "buyer", "30.00")
            book.save()
            book.apply_deposit("inv", "25.00", "dep", fee="0.75")
            book = ArApBook(store=SQLiteArApStore(path))
            self.assertEqual(book.document_snapshot("inv").balance, "75.00")
            batch = (dict(document_id="inv", amount="40.00", source_id="pay", fee="1.20"),
                     dict(document_id="cm", amount="12.00", source_id="return", type="refund"))
            with self.assertRaises(DocumentError):
                book.apply_settlements((batch[0], dict(batch[1], amount="31.00")))
            self.assertEqual(book.document_snapshot("inv").balance, "75.00")
            book = ArApBook(store=SQLiteArApStore(path))
            book.apply_settlements(batch)
            reopened = ArApBook(store=SQLiteArApStore(path))
            self.assertEqual(reopened.document_snapshot("inv").balance, "35.00")
            self.assertEqual(reopened.document_snapshot("cm").balance, "18.00")
            self.assertEqual([(s["source_id"], s["type"], s["fee"]) for s in reopened.settlements],
                             [("dep", "deposit", "0.75"), ("pay", "payment", "1.20"),
                              ("return", "refund", "0.00")])
            with self.assertRaises(DocumentError):
                reopened.apply_deposit("inv", "25.00", "dep")

    def test_taxed_credit_memo_reverses_original_line_tax_and_rounds_partial_returns(self):
        from datetime import date
        tax = SalesTaxBook()
        tax.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax.add_tax_code("taxable", "TX", "sales", taxable=True,
                         effective_on=date(2026, 1, 1), source_id="code-source")
        tax.assign_item_tax_code("item-1", "taxable", date(2026, 1, 1),
                                 source_id="assignment-source")
        book = ArApBook(store=SQLiteArApStore(tempfile.mktemp(suffix=".sqlite")), create=True)
        invoice = book.add_taxed_invoice(
            "INV-TAX-CREDIT", "customer-1", date(2026, 1, 1), "2026-01", tax,
            ({"item_id": "item-1", "description": "Unit", "quantity": "3",
              "unit_price": "0.05", "source_id": "invoice-line",
              "location_id": "north"},),
            source_id="invoice-source")
        self.assertEqual((invoice.subtotal, invoice.tax_amount, invoice.original_amount),
                         ("0.15", "0.01", "0.16"))
        first = book.add_taxed_credit_memo(
            "CM-TAX-1", "INV-TAX-CREDIT", date(2026, 2, 1), "2026-02", tax,
            ({"item_id": "item-1", "quantity": "1", "source_id": "return-line-1",
              "original_line_source_id": "invoice-line"},), source_id="credit-source-1")
        second = book.add_taxed_credit_memo(
            "CM-TAX-2", "INV-TAX-CREDIT", date(2026, 2, 2), "2026-02", tax,
            ({"item_id": "item-1", "quantity": "2", "source_id": "return-line-2",
              "original_line_source_id": "invoice-line"},), source_id="credit-source-2")
        self.assertEqual((first.subtotal, first.tax_amount, first.original_amount),
                         ("0.05", "0.00", "0.05"))
        self.assertEqual((second.subtotal, second.tax_amount, second.original_amount),
                         ("0.10", "0.01", "0.11"))
        self.assertEqual(first.lines[0]["original_line_source_id"], "invoice-line")
        reopened_ar = ArApBook.open(book._store)
        self.assertEqual(reopened_ar.document_snapshot("CM-TAX-2").original_amount, "0.11")
        self.assertEqual(reopened_ar.document_snapshot("CM-TAX-2").tax_amount, "0.01")
        command = book.credit_posting_command(
            "CM-TAX-2", command_id="tax-credit-command", company_id="company-1",
            posted_on="2026-02-02", currency="USD", receivables_account_id="ar",
            returns_account_id="returns", tax_payable_account_id="tax")
        self.assertEqual([(split.account_id, split.value) for split in command.splits],
                         [("ar", "-0.11"), ("returns", "0.10"), ("tax", "0.01")])
        february = tax.filing_summary("TX", "2026-02")
        self.assertEqual((february["taxable_sales"], february["sales_tax_due"],
                          february["total_tax_due"]), ("-0.15", "-0.01", "-0.01"))
        location = tax.location_sales_report("TX", "2026-02")
        self.assertTrue(location["assignment_complete"])
        self.assertEqual(location["locations"]["north"]["total_sales"], "-0.15")
        self.assertEqual(location["locations"]["north"]["estimated_sales_tax"], "-0.01")
        with self.assertRaises(DocumentError):
            book.add_taxed_credit_memo(
                "CM-TAX-OVER", "INV-TAX-CREDIT", date(2026, 2, 3), "2026-02", tax,
                ({"item_id": "item-1", "quantity": "0.01", "source_id": "return-line-3",
                  "original_line_source_id": "invoice-line"},), source_id="credit-source-3")

    def test_estimate_conversion_creates_linked_invoice_once_and_preserves_nonposting_source(self):
        book = ArApBook()
        estimate = book.add_document("estimate", "EST-CONVERT", "customer-1", "125.00",
                                     due_date=date(2027, 1, 15), source_id="estimate-source")
        invoice = book.convert_to_posting_document(
            "EST-CONVERT", "INV-FROM-EST", source_id="converted-invoice-source")
        self.assertEqual((invoice.kind, invoice.original_amount, invoice.due_date),
                         ("invoice", "125.00", date(2027, 1, 15)))
        self.assertFalse(estimate.posting_required)
        self.assertEqual(book.conversion_snapshot("EST-CONVERT")["target_document_id"],
                         "INV-FROM-EST")
        with self.assertRaises(DocumentError):
            book.convert_to_posting_document(
                "EST-CONVERT", "INV-FROM-EST-2", source_id="converted-invoice-source-2")

    def test_purchase_order_conversion_to_bill_preserves_job_dimensions_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("purchase_order", "PO-CONVERT", "vendor-1", "80.00",
                                 source_id="po-source", project_id="job-1", cost_code="materials")
            book.request_document_approval("PO-CONVERT", "buyer-1")
            book.approve_document("PO-CONVERT", "manager-1")
            bill = book.convert_to_posting_document(
                "PO-CONVERT", "BILL-FROM-PO", source_id="bill-source")
            reopened = ArApBook.open(store)
            self.assertEqual((bill.kind, bill.project_id, bill.cost_code),
                             ("bill", "job-1", "materials"))
            self.assertEqual(reopened.conversion_snapshot("PO-CONVERT")["target_document_id"],
                             "BILL-FROM-PO")

    def test_itemized_purchase_order_lines_survive_restart_and_convert_to_itemized_bill(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            po = book.create_itemized_purchase_order(
                "PO-ITEMS", "vendor-1", [
                    {"item_id": "widget", "description": "Widget", "quantity": "4",
                     "unit_price": "2.50", "source_id": "po-line-1"},
                    {"item_id": "bolt", "description": "Bolt", "quantity": "10",
                     "unit_price": "0.25", "source_id": "po-line-2"},
                ], source_id="po-items-source", project_id="job-1", cost_code="materials")
            book.request_document_approval(po.document_id, "buyer-1")
            book.approve_document(po.document_id, "manager-1")

            reopened = ArApBook.open(store)
            bill = reopened.convert_to_posting_document(
                "PO-ITEMS", "BILL-ITEMS", source_id="bill-items-source")

            self.assertEqual(bill.original_amount, "12.50")
            self.assertEqual(tuple((line["item_id"], line["quantity"],
                                    line["purchase_order_line_source_id"])
                                   for line in bill.lines),
                             (("widget", "4", "po-line-1"), ("bolt", "10", "po-line-2")))
            self.assertEqual(ArApBook.open(store).document_snapshot("BILL-ITEMS").lines,
                             bill.lines)

    def test_itemized_purchase_order_rejects_bad_line_without_leaving_partial_document(self):
        book = ArApBook()
        with self.assertRaises(DocumentError):
            book.create_itemized_purchase_order(
                "PO-BAD", "vendor-1", [
                    {"item_id": "widget", "description": "Widget", "quantity": "2",
                     "unit_price": "3.00", "source_id": "po-good-line"},
                    {"item_id": "bolt", "description": "Bolt", "quantity": "0",
                     "unit_price": "1.00", "source_id": "po-bad-line"},
                ], source_id="po-bad-source")
        self.assertEqual(book.documents(kind="purchase_order"), ())

    def test_sqlite_ar_ap_store_round_trips_invoice_settlement_and_review_lineage(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.add_document("invoice", "INV-PERSIST", "customer-1", "100.00",
                              due_date=date(2026, 12, 20), source_id="invoice-source")
            book.apply_payment("INV-PERSIST", "35.00", "receipt-source", fee="1.25")
            book.add_review_note("INV-PERSIST", "check remittance", "reviewer-1", "note-source")
            book.save()

            reopened = ArApBook.open(store)
            invoice = reopened.document_snapshot("INV-PERSIST")
            self.assertEqual((invoice.original_amount, invoice.balance, invoice.status),
                             ("100.00", "65.00", "partially_paid"))
            self.assertEqual(reopened.settlements[0]["fee"], "1.25")
            self.assertEqual(reopened.review_notes("INV-PERSIST")[0]["source_id"], "note-source")

    def test_ledger_posting_intent_is_durable_and_rejects_command_replacement(self):
        from aera.models import PostingCommand, SplitInput
        book_id = str(uuid4())
        command = PostingCommand(str(uuid4()), str(uuid4()), "2026-12-01", "USD", "Invoice",
                                 (SplitInput("a" * 32, "10.00"),
                                  SplitInput("b" * 32, "-10.00")))
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, book_id=book_id, create=True)
            book.create_document("invoice", "INV-INTENT", "customer-1", "10.00")
            book.begin_ledger_posting("invoice:INV-INTENT", command, "a" * 64,
                                      event_type="invoice", document_id="INV-INTENT")
            reopened = ArApBook.open(store, book_id)
            self.assertEqual(reopened.ledger_posting_intents[0]["command_id"], command.command_id)
            replacement = PostingCommand(str(uuid4()), command.company_id, command.posted_on,
                                         command.currency, command.description, command.splits)
            with self.assertRaises(DocumentError):
                reopened.begin_ledger_posting("invoice:INV-INTENT", replacement, "b" * 64,
                                              event_type="invoice", document_id="INV-INTENT")

    def test_sqlite_ar_ap_store_detects_corrupted_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/ar-ap.sqlite"
            store = SQLiteArApStore(path)
            ArApBook(store=store, create=True).save()
            connection = sqlite3.connect(path)
            try:
                connection.execute("UPDATE ar_ap_state SET payload = '{}' ")
                connection.commit()
            finally:
                connection.close()
            with self.assertRaises(DocumentError):
                ArApBook.open(SQLiteArApStore(path))

    def test_sqlite_ar_ap_store_rejects_stale_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            first = ArApBook(store=store, create=True)
            first.save()
            stale = ArApBook.open(store)
            first.add_document("invoice", "INV-ONE", "customer-1", "10.00")
            first.save()
            stale.add_document("invoice", "INV-TWO", "customer-1", "20.00")
            with self.assertRaises(DocumentError):
                stale.save()
            with self.assertRaises(DocumentError):
                stale.create_document("invoice", "INV-THREE", "customer-1", "30.00")

    def test_store_backed_payment_saves_atomically_and_rolls_back_stale_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("invoice", "INV-ATOMIC", "customer-1", "50.00")
            book.save()
            stale = ArApBook.open(store)
            book.receive_payment("INV-ATOMIC", "20.00", "receipt-atomic")
            with self.assertRaises(DocumentError):
                stale.receive_payment("INV-ATOMIC", "10.00", "receipt-stale")
            self.assertEqual(stale.document_snapshot("INV-ATOMIC").balance, "50.00")
            reopened = ArApBook.open(store)
            self.assertEqual(reopened.document_snapshot("INV-ATOMIC").balance, "30.00")

    def test_store_backed_customer_payment_replay_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("invoice", "INV-REPLAY", "customer-1", "100.00")
            book.save()
            allocation = ({"document_id": "INV-REPLAY", "amount": "30.00"},)
            first = book.record_customer_payment(
                "payment-replay", "customer-1", "30.00", allocation, fee="1.00")
            reopened = ArApBook.open(store)
            replay = reopened.record_customer_payment(
                "payment-replay", "customer-1", "30.00", allocation, fee="1.00")
            self.assertEqual(replay, first)
            self.assertEqual(reopened.document_snapshot("INV-REPLAY").balance, "70.00")

    def test_store_backed_reversal_survives_restart_and_restores_document_balance(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("invoice", "INV-REVERSAL", "customer-1", "100.00")
            book.receive_payment("INV-REVERSAL", "40.00", "receipt-reversal")
            book.record_settlement_reversal("receipt-reversal", "reversal-source")
            reopened = ArApBook.open(store)
            self.assertEqual(reopened.document_snapshot("INV-REVERSAL").balance, "100.00")
            self.assertEqual(reopened.document_snapshot("INV-REVERSAL").status, "open")

    def test_invoice_lines_calculate_item_tax_and_record_source_linked_tax_activity(self):
        tax_book = SalesTaxBook()
        tax_book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax_book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                              effective_on=date(2026, 1, 1), source_id="code-source")
        tax_book.assign_item_tax_code("item-1", "standard-goods", date(2026, 1, 1),
                                      source_id="item-tax-source")
        tax_book.add_exemption_certificate(
            "resale", "customer-1", "TX", date(2026, 1, 1), date(2026, 12, 31),
            tax_code_ids=("standard-goods",), reason="resale certificate",
            source_id="certificate-source")
        ar = ArApBook()

        invoice = ar.add_taxed_invoice(
            "INV-TAXED", "customer-1", date(2026, 6, 10), "2026-06", tax_book,
            (dict(item_id="item-1", description="Taxable item", quantity="2",
                  unit_price="10.00", source_id="line-source-1"),
             dict(item_id="item-1", description="Resale item", quantity="1",
                  unit_price="10.00", source_id="line-source-2",
                  exemption_certificate_id="resale")),
            source_id="invoice-source", due_date=date(2026, 7, 10))

        self.assertEqual(invoice.subtotal, "30.00")
        self.assertEqual(invoice.tax_amount, "1.65")
        self.assertEqual(invoice.original_amount, "31.65")
        self.assertEqual(invoice.lines[0]["tax"], "1.65")
        self.assertEqual(invoice.lines[1]["tax"], "0.00")
        self.assertEqual(ar.document_snapshot("INV-TAXED").tax_source_ids,
                         ("certificate-source", "code-source", "item-tax-source",
                          "line-source-1", "line-source-2", "rate-source"))
        self.assertEqual(tax_book.filing_summary("TX", "2026-06")["total_tax_due"], "1.65")

    def test_taxed_invoice_can_require_inventory_catalog_tax_assignment_match(self):
        tax_book = SalesTaxBook()
        tax_book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax_book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                              effective_on=date(2026, 1, 1), source_id="code-source")
        tax_book.assign_item_tax_code("item-1", "standard-goods", date(2026, 1, 1),
                                      source_id="item-tax-source")
        inventory = InventoryBook()
        inventory.add_item("item-1", "Widget")
        inventory.assign_tax_code("item-1", "wrong-code", date(2026, 1, 1),
                                  source_id="catalog-assignment")
        ar = ArApBook()
        lines = (dict(item_id="item-1", description="Widget", quantity="1",
                      unit_price="10.00", source_id="line-source"),)

        with self.assertRaisesRegex(DocumentError, "catalog tax assignment"):
            ar.add_taxed_invoice("INV-CATALOG-TAX", "customer-1", date(2026, 6, 10),
                                 "2026-06", tax_book, lines, source_id="invoice-source",
                                 inventory_book=inventory)
        with self.assertRaises(DocumentError):
            ar.document_snapshot("INV-CATALOG-TAX")
        self.assertEqual(tax_book.activities, ())

        matching_inventory = InventoryBook()
        matching_inventory.add_item("item-1", "Widget")
        matching_tax_book = SalesTaxBook()
        matching_tax_book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source-2")
        matching_tax_book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                                       effective_on=date(2026, 1, 1), source_id="code-source-2")
        matching_tax_book.assign_item_tax_code(
            "item-1", "standard-goods", date(2026, 1, 1),
            source_id="item-tax-source-2", inventory_book=matching_inventory)
        matched_invoice = ar.add_taxed_invoice(
            "INV-CATALOG-TAX-MATCH", "customer-1", date(2026, 6, 10), "2026-06",
            matching_tax_book, lines, source_id="invoice-source-match",
            inventory_book=matching_inventory)
        self.assertEqual(matched_invoice.lines[0]["tax_code_id"], "standard-goods")
        self.assertEqual(len(matching_tax_book.activities), 1)

    def test_taxed_invoice_rolls_back_document_and_tax_rows_if_batch_recording_fails(self):
        tax_book = SalesTaxBook()
        tax_book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax_book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                              effective_on=date(2026, 1, 1), source_id="code-source")
        tax_book.assign_item_tax_code("item-1", "standard-goods", date(2026, 1, 1),
                                      source_id="item-tax-source")
        existing = tax_book.calculate_item_tax("item-1", "1.00", date(2026, 6, 1))
        tax_book.record_activity("existing", "2026-06", existing, "line-source-1")
        ar = ArApBook()
        with self.assertRaises((DocumentError, TaxRuleError)):
            ar.add_taxed_invoice(
                "INV-ROLLBACK", "customer-1", date(2026, 6, 10), "2026-06", tax_book,
                (dict(item_id="item-1", description="First", quantity="1",
                      unit_price="10.00", source_id="line-source-2"),
                 dict(item_id="item-1", description="Conflict", quantity="1",
                      unit_price="10.00", source_id="line-source-1")),
                source_id="invoice-source")
        with self.assertRaises(DocumentError):
            ar.document_snapshot("INV-ROLLBACK")
        self.assertEqual(len(tax_book.activities), 1)

    def test_taxed_invoice_builds_balanced_native_receivable_revenue_and_tax_journal(self):
        tax_book = SalesTaxBook()
        tax_book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax_book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                              effective_on=date(2026, 1, 1), source_id="code-source")
        tax_book.assign_item_tax_code("item-1", "standard-goods", date(2026, 1, 1),
                                      source_id="item-tax-source")
        ar = ArApBook()
        ar.add_taxed_invoice(
            "INV-JOURNAL", "customer-1", date(2026, 6, 10), "2026-06", tax_book,
            (dict(item_id="item-1", description="Taxable item", quantity="2",
                  unit_price="10.00", source_id="line-source"),),
            source_id="invoice-source")
        company_id, ar_id, revenue_id, tax_id = (str(uuid4()) for _ in range(4))
        command = ar.posting_command(
            "INV-JOURNAL", command_id=str(uuid4()), company_id=company_id,
            posted_on="2026-06-10", currency="USD", receivables_account_id=ar_id,
            revenue_account_ids={"item-1": revenue_id}, tax_payable_account_id=tax_id)
        book = BookView(company_id, "USD", 100, (
            AccountView(ar_id, company_id, "USD", 100, "ASSET"),
            AccountView(revenue_id, company_id, "USD", 100, "INCOME"),
            AccountView(tax_id, company_id, "USD", 100, "LIABILITY"),
        ))
        validated = validate_posting(command, book)
        self.assertEqual(sum(split.value_minor for split in validated.splits), 0)
        self.assertEqual([(split.account_id, split.value_minor) for split in validated.splits], [
            (ar_id, 2165), (revenue_id, -2000), (tax_id, -165)])

    def test_invoice_journal_posts_fifo_cogs_from_exact_durable_inventory_issue(self):
        inventory_folder = tempfile.TemporaryDirectory()
        self.addCleanup(inventory_folder.cleanup)
        inventory = InventoryBook(
            store=SQLiteInventoryStore(f"{inventory_folder.name}/inventory.sqlite"),
            book_id="company-inventory", create=True)
        inventory.add_item("item-1", "Widget")
        inventory.receive("receipt-1", "item-1", "2", "3.00", "purchase-1")
        inventory.receive("receipt-2", "item-1", "2", "5.00", "purchase-2")
        inventory.issue("issue-1", "item-1", "3", "line-source",
                        occurred_on=date(2026, 6, 10))
        inventory = InventoryBook(store=inventory._store, book_id="company-inventory")
        tax = SalesTaxBook()
        tax.add_rule("TX", "rate", "0", date(2026, 1, 1), "cogs-rate-source")
        tax.add_tax_code("cogs-code", "TX", "sales", taxable=True,
                         effective_on=date(2026, 1, 1), source_id="cogs-code-source")
        tax.assign_item_tax_code("item-1", "cogs-code", date(2026, 1, 1),
                                 source_id="cogs-assignment-source")
        ar = ArApBook()
        ar.add_taxed_invoice(
            "INV-COGS", "customer-1", date(2026, 6, 10), "2026-06", tax,
            ({"item_id": "item-1", "description": "Widget", "quantity": "3",
              "unit_price": "20.00", "source_id": "line-source"},),
            source_id="invoice-source")
        company_id = "company-inventory"
        command = ar.posting_command(
            "INV-COGS", command_id=str(uuid4()), company_id=company_id,
            posted_on="2026-06-10", currency="USD", receivables_account_id="ar",
            revenue_account_ids={"item-1": "sales"}, inventory_book=inventory,
            cogs_account_ids={"item-1": "cogs"}, inventory_asset_account_id="inventory")
        self.assertEqual([(split.account_id, split.value) for split in command.splits], [
            ("ar", "60.00"), ("sales", "-60.00"), ("cogs", "11.00"),
            ("inventory", "-11.00")])
        self.assertEqual(sum((Decimal(split.value) for split in command.splits), Decimal("0")), 0)
        with self.assertRaisesRegex(DocumentError, "company-matched inventory"):
            ar.posting_command(
                "INV-COGS", command_id=str(uuid4()), company_id="other-company",
                posted_on="2026-06-10", currency="USD", receivables_account_id="ar",
                revenue_account_ids={"item-1": "sales"}, inventory_book=inventory,
                cogs_account_ids={"item-1": "cogs"}, inventory_asset_account_id="inventory")
        with self.assertRaisesRegex(DocumentError, "dated inventory issue"):
            ar.posting_command(
                "INV-COGS", command_id=str(uuid4()), company_id=company_id,
                posted_on="2026-06-09", currency="USD", receivables_account_id="ar",
                revenue_account_ids={"item-1": "sales"}, inventory_book=inventory,
                cogs_account_ids={"item-1": "cogs"}, inventory_asset_account_id="inventory")

    def test_taxed_invoice_journal_rejects_missing_item_revenue_account_mapping(self):
        ar = ArApBook()
        ar.add_document("invoice", "INV-UNTAXED", "customer-1", "10.00")
        with self.assertRaises(DocumentError):
            ar.posting_command(
                "INV-UNTAXED", command_id=str(uuid4()), company_id=str(uuid4()),
                posted_on="2026-06-10", currency="USD", receivables_account_id=str(uuid4()),
                revenue_account_ids={})

    def test_one_customer_payment_allocates_across_invoices_with_exact_fee_and_retry_lineage(self):
        book = ArApBook()
        first = book.add_document("invoice", "INV-A", "customer-1", "50.00")
        second = book.add_document("invoice", "INV-B", "customer-1", "60.00")
        result = book.apply_customer_payment(
            "payment-1", "customer-1", "100.00",
            ({"document_id": "INV-A", "amount": "40.00"},
             {"document_id": "INV-B", "amount": "60.00"}), fee="1.00")
        self.assertEqual((first.balance, second.balance), ("10.00", "0.00"))
        self.assertEqual(tuple(item["fee"] for item in book.settlements), ("0.40", "0.60"))
        self.assertEqual(result["payment_id"], "payment-1")
        self.assertEqual(result["amount"], "100.00")
        self.assertEqual(result["unapplied"], "0.00")
        self.assertIs(book.apply_customer_payment(
            "payment-1", "customer-1", "100.00",
            ({"document_id": "INV-A", "amount": "40.00"},
             {"document_id": "INV-B", "amount": "60.00"}), fee="1.00"), result)
        self.assertEqual(len(book.settlements), 2)

    def test_customer_payment_allocation_rejects_mixed_customers_and_rolls_back_invalid_rows(self):
        book = ArApBook()
        book.add_document("invoice", "INV-A", "customer-1", "50.00")
        book.add_document("invoice", "INV-B", "customer-2", "50.00")
        with self.assertRaises(DocumentError):
            book.apply_customer_payment("payment-1", "customer-1", "10.00",
                                        ({"document_id": "INV-A", "amount": "5.00"},
                                         {"document_id": "INV-B", "amount": "5.00"}))
        with self.assertRaises(DocumentError):
            book.apply_customer_payment("payment-1", "customer-1", "10.00",
                                        ({"document_id": "INV-A", "amount": "5.00"},
                                         {"document_id": "MISSING", "amount": "5.00"}))
        self.assertEqual(book.document_snapshot("INV-A").balance, "50.00")
        self.assertEqual(book.settlements, ())

    def test_customer_payment_posting_command_reconciles_net_cash_receivable_and_fee(self):
        book = ArApBook()
        book.add_document("invoice", "INV-PAYMENT-JOURNAL", "customer-1", "100.00")
        book.apply_customer_payment(
            "payment-journal", "customer-1", "40.00",
            ({"document_id": "INV-PAYMENT-JOURNAL", "amount": "40.00"},), fee="1.25")
        bank, receivables, fees = (str(uuid4()) for _ in range(3))
        command = book.payment_posting_command(
            "payment-journal", command_id=str(uuid4()), company_id=str(uuid4()),
            posted_on="2026-12-01", currency="USD", bank_account_id=bank,
            receivables_account_id=receivables, fee_expense_account_id=fees)
        self.assertEqual([(item.account_id, item.value) for item in command.splits], [
            (bank, "38.75"), (receivables, "-40.00"), (fees, "1.25")])

    def test_vendor_bill_posting_command_debits_expense_and_credits_payables(self):
        book = ArApBook()
        book.add_document("bill", "BILL-JOURNAL", "vendor-1", "125.50")
        expense, payable = str(uuid4()), str(uuid4())
        command = book.bill_posting_command(
            "BILL-JOURNAL", command_id=str(uuid4()), company_id=str(uuid4()),
            posted_on="2026-12-01", currency="USD", payables_account_id=payable,
            expense_account_id=expense)
        self.assertEqual([(item.account_id, item.value) for item in command.splits], [
            (expense, "125.50"), (payable, "-125.50")])

    def test_itemized_vendor_bill_preserves_sources_and_groups_expense_accounts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            bill = book.create_itemized_bill(
                "BILL-LINES", "vendor-1",
                ({"item_id": "materials", "description": "Lumber", "quantity": "2",
                  "unit_price": "25.00", "source_id": "bill-line-1"},
                 {"item_id": "shipping", "description": "Delivery", "quantity": "1",
                  "unit_price": "10.00", "source_id": "bill-line-2"}),
                source_id="bill-source")
            reopened = ArApBook.open(store)
            expense_a, expense_b, payable = (str(uuid4()) for _ in range(3))
            command = reopened.bill_posting_command(
                "BILL-LINES", command_id=str(uuid4()), company_id=str(uuid4()),
                posted_on="2026-12-01", currency="USD", payables_account_id=payable,
                expense_account_ids={"materials": expense_a, "shipping": expense_b})
            self.assertEqual(bill.original_amount, "60.00")
            self.assertEqual([(item.account_id, item.value) for item in command.splits],
                             sorted(((expense_a, "50.00"), (expense_b, "10.00"))) +
                             [(payable, "-60.00")])
            self.assertEqual(reopened.document_snapshot("BILL-LINES").lines[0]["source_id"],
                             "bill-line-1")

    def test_bill_approval_requires_separate_configured_approver_and_persists_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("bill", "BILL-APPROVAL", "vendor-1", "75.00")
            book.configure_document_approval(
                "bill", approver_ids=("reviewer-1", "reviewer-2"), source_id="policy-source",
                required_approvals=2)
            book.request_document_approval("BILL-APPROVAL", "submitter-1")
            with self.assertRaises(DocumentError):
                book.approve_document("BILL-APPROVAL", "submitter-1")
            with self.assertRaises(DocumentError):
                book.approve_document("BILL-APPROVAL", "unlisted-reviewer")
            pending = book.approve_document("BILL-APPROVAL", "reviewer-1")
            self.assertEqual(pending["status"], "pending_approval")
            approved = book.approve_document("BILL-APPROVAL", "reviewer-2")
            self.assertEqual(approved["status"], "approved")
            reopened = ArApBook.open(store)
            self.assertEqual(reopened.document_approval("BILL-APPROVAL"), approved)

    def test_approval_reminder_queue_is_durable_and_repeats_on_configured_cadence(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("bill", "BILL-REMINDER", "vendor-1", "50.00")
            book.request_document_approval(
                "BILL-REMINDER", "buyer", submitted_on=date(2026, 1, 1))

            self.assertEqual(book.approval_reminders(date(2026, 1, 7)), ())
            first = book.approval_reminders(date(2026, 1, 8))[0]
            self.assertEqual(first["due_on"], "2026-01-08")
            reminder = book.record_approval_reminder(
                "BILL-REMINDER", first["reminder_id"], "bookkeeper",
                recorded_on=date(2026, 1, 8), source_id="reminder-source-1")
            self.assertEqual(book.record_approval_reminder(
                "BILL-REMINDER", first["reminder_id"], "bookkeeper",
                recorded_on=date(2026, 1, 8), source_id="reminder-source-1"), reminder)
            reopened = ArApBook.open(store)
            self.assertEqual(reopened.approval_reminders(date(2026, 1, 14)), ())
            second = reopened.approval_reminders(date(2026, 1, 15))[0]
            self.assertNotEqual(second["reminder_id"], first["reminder_id"])
            with self.assertRaises(DocumentError):
                reopened.record_approval_reminder(
                    "BILL-REMINDER", first["reminder_id"], "bookkeeper",
                    recorded_on=date(2026, 1, 15), source_id="reminder-source-2")

    def test_rejected_bill_can_be_resubmitted_without_erasing_prior_review_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("bill", "BILL-RETRY-APPROVAL", "vendor-1", "75.00")
            book.request_document_approval("BILL-RETRY-APPROVAL", "submitter-1")
            rejected = book.reject_document("BILL-RETRY-APPROVAL", "reviewer-1")
            self.assertEqual(rejected["status"], "rejected")
            reopened = ArApBook.open(store)
            resubmitted = reopened.request_document_approval(
                "BILL-RETRY-APPROVAL", "submitter-2")
            self.assertEqual(resubmitted["status"], "submitted")
            self.assertEqual([item["action"] for item in resubmitted["history"]],
                             ["submitted", "rejected", "submitted"])

    def test_stale_approval_policy_write_rolls_back_nested_policy_version(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            current = ArApBook(store=store, create=True)
            current.save()
            stale = ArApBook.open(store)
            current.configure_document_approval(
                "bill", approver_ids=("reviewer-1",), source_id="current-policy")
            with self.assertRaises(DocumentError):
                stale.configure_document_approval(
                    "bill", approver_ids=("reviewer-2",), source_id="stale-policy")
            self.assertEqual(len(stale._approval_policies), 0)

    def test_vendor_payment_posting_command_reduces_payables_and_reconciles_bank_fee(self):
        book = ArApBook()
        book.add_document("bill", "BILL-PAYMENT", "vendor-1", "125.50")
        book.apply_payment("BILL-PAYMENT", "25.50", "vendor-receipt", fee="1.00")
        bank, payable, fees = (str(uuid4()) for _ in range(3))
        command = book.vendor_payment_posting_command(
            "BILL-PAYMENT", "vendor-receipt", command_id=str(uuid4()),
            company_id=str(uuid4()), posted_on="2026-12-01", currency="USD",
            bank_account_id=bank, payables_account_id=payable,
            fee_expense_account_id=fees)
        self.assertEqual([(item.account_id, item.value) for item in command.splits], [
            (bank, "-26.50"), (payable, "25.50"), (fees, "1.00")])

    def test_customer_payment_posting_requires_fee_account_when_fee_is_nonzero(self):
        book = ArApBook()
        book.add_document("invoice", "INV-PAYMENT-FEE", "customer-1", "100.00")
        book.apply_customer_payment(
            "payment-fee", "customer-1", "40.00",
            ({"document_id": "INV-PAYMENT-FEE", "amount": "40.00"},), fee="1.00")
        with self.assertRaises(DocumentError):
            book.payment_posting_command(
                "payment-fee", command_id=str(uuid4()), company_id=str(uuid4()),
                posted_on="2026-12-01", currency="USD", bank_account_id=str(uuid4()),
                receivables_account_id=str(uuid4()))

    def test_aging_groups_open_documents_by_due_date_and_preserves_lineage(self):
        book = ArApBook()
        book.add_document("invoice", "INV-CURRENT", "customer-1", "100.00", due_date=date(2026, 12, 7))
        book.add_document("invoice", "INV-30", "customer-1", "40.00", due_date=date(2026, 11, 20))
        book.add_document("bill", "BILL-60", "vendor-1", "75.00", due_date=date(2026, 10, 1))
        book.add_document("invoice", "INV-PAID", "customer-2", "25.00", due_date=date(2026, 11, 1))
        book.apply_payment("INV-PAID", "25.00", "receipt-paid")

        aging = book.aging(date(2026, 12, 7))

        self.assertEqual(aging["current"]["total"], "100.00")
        self.assertEqual(aging["1_30"]["total"], "40.00")
        self.assertEqual(aging["61_90"]["total"], "75.00")
        self.assertEqual(aging["current"]["documents"][0]["document_id"], "INV-CURRENT")
        self.assertEqual(aging["61_90"]["documents"][0]["counterparty_id"], "vendor-1")

    def test_customer_collection_contact_is_durable_and_keeps_overdue_balance_open(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar-ap.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("invoice", "INV-COLLECT", "customer-1", "240.00",
                                 due_date=date(2026, 11, 1), source_id="invoice-collect-source")
            book.apply_payment("INV-COLLECT", "40.00", "collect-partial-payment")
            event = book.record_collection_contact(
                "INV-COLLECT", contacted_on=date(2026, 12, 7), actor_id="collector-1",
                method="email", outcome="promise_to_pay", source_id="collection-contact-1",
                next_follow_up_on=date(2026, 12, 14))

            reopened = ArApBook.open(store)
            self.assertEqual(reopened.collection_history("INV-COLLECT"), (event,))
            queue = reopened.collection_queue(date(2026, 12, 10))
            self.assertEqual(len(queue), 1)
            self.assertEqual((queue[0]["balance"], queue[0]["days_overdue"],
                              queue[0]["next_follow_up_on"]), ("200.00", 39, "2026-12-14"))
            self.assertEqual(reopened.document_snapshot("INV-COLLECT").balance, "200.00")
            self.assertEqual(len(reopened.ledger_receipts), 0)

    def test_invoice_supports_partial_and_multiple_payments(self):
        book = ArApBook()
        document = book.add_document("invoice", "INV-1", "customer-1", "100.00")
        book.apply_payment("INV-1", "40.00", "receipt-1")
        self.assertEqual(document.balance, "60.00")
        book.apply_payment("INV-1", "60.00", "receipt-2")
        self.assertEqual(document.status, "paid")
        self.assertEqual(document.balance, "0.00")

    def test_payment_retains_exact_fee_without_reducing_document_balance_twice(self):
        book = ArApBook()
        document = book.add_document("invoice", "INV-FEE", "customer-1", "100.00")
        book.apply_payment("INV-FEE", "40.00", "receipt-fee", fee="1.25")
        self.assertEqual(document.balance, "60.00")
        self.assertEqual(book.settlements[0]["fee"], "1.25")
        self.assertEqual(book.settlements[0]["source_id"], "receipt-fee")

    def test_payment_cannot_exceed_open_balance(self):
        book = ArApBook()
        book.add_document("bill", "BILL-1", "vendor-1", "10.00")
        with self.assertRaises(DocumentError):
            book.apply_payment("BILL-1", "10.01", "receipt-1")

    def test_estimate_is_nonposting_document(self):
        document = ArApBook().add_document("estimate", "EST-1", "customer-1", "50.00")
        self.assertFalse(document.posting_required)

    def test_payment_source_cannot_be_applied_twice(self):
        book = ArApBook()
        book.add_document("invoice", "INV-2", "customer-1", "100.00")
        book.apply_payment("INV-2", "10.00", "receipt-1")
        with self.assertRaises(DocumentError):
            book.apply_payment("INV-2", "10.00", "receipt-1")

    def test_credit_can_be_applied_once_to_matching_counterparty_invoice(self):
        book = ArApBook()
        credit = book.add_document("credit", "CREDIT-1", "customer-1", "25.00")
        invoice = book.add_document("invoice", "INV-3", "customer-1", "100.00")
        book.apply_credit("CREDIT-1", "INV-3", "25.00", "credit-source-1")
        self.assertEqual(credit.status, "paid")
        self.assertEqual(invoice.balance, "75.00")
        self.assertEqual(book.settlements[0]["type"], "credit")

    def test_credit_application_normalizes_document_ids(self):
        book = ArApBook()
        book.add_document("credit", "CREDIT-TRIM", "customer-1", "25.00")
        book.add_document("invoice", "INV-TRIM-CREDIT", "customer-1", "100.00")
        book.apply_credit(" CREDIT-TRIM ", " INV-TRIM-CREDIT ", "25.00", "credit-source")
        self.assertEqual(book.settlements[0]["document_id"], "INV-TRIM-CREDIT")

    def test_review_notes_are_actor_attributed_and_do_not_change_balance(self):
        book = ArApBook()
        document = book.add_document("invoice", "INV-NOTE", "customer-1", "100.00")
        note = book.add_review_note("INV-NOTE", "Needs receipt", "reviewer-1")
        self.assertEqual(note["actor"], "reviewer-1")
        self.assertEqual(document.balance, "100.00")
        self.assertEqual(book.review_notes("INV-NOTE")[0]["text"], "Needs receipt")

    def test_review_notes_can_retain_unique_source_evidence(self):
        book = ArApBook()
        book.add_document("invoice", "INV-NOTE-SOURCE", "customer-1", "10.00")
        note = book.add_review_note("INV-NOTE-SOURCE", "Needs receipt", "reviewer-1",
                                    source_id="note-source")
        self.assertEqual(note["source_id"], "note-source")
        with self.assertRaises(DocumentError):
            book.add_review_note("INV-NOTE-SOURCE", "Second note", "reviewer-2",
                                 source_id=" note-source ")

    def test_review_note_history_is_immutable(self):
        book = ArApBook()
        book.add_document("invoice", "INV-NOTE-HISTORY", "customer-1", "10.00")
        book.add_review_note("INV-NOTE-HISTORY", "Needs receipt", "reviewer-1")
        with self.assertRaises(TypeError):
            book.review_notes("INV-NOTE-HISTORY")[0]["text"] = "tampered"
        self.assertEqual(book.review_notes("INV-NOTE-HISTORY")[0]["text"], "Needs receipt")

    def test_review_note_document_ids_are_normalized(self):
        book = ArApBook()
        book.add_document("invoice", "INV-NOTE-TRIM", "customer-1", "10.00")
        book.add_review_note(" INV-NOTE-TRIM ", "Needs receipt", "reviewer-1")
        self.assertEqual(book.review_notes(" INV-NOTE-TRIM ")[0]["document_id"], "INV-NOTE-TRIM")

    def test_batch_document_creation_is_atomic(self):
        book = ArApBook()
        with self.assertRaises(DocumentError):
            book.add_documents((
                {"kind": "invoice", "document_id": "INV-B1", "counterparty_id": "customer-1", "amount": "10.00"},
                {"kind": "unsupported", "document_id": "INV-B2", "counterparty_id": "customer-1", "amount": "20.00"},
            ))
        with self.assertRaises(DocumentError):
            book.apply_payment("INV-B1", "1.00", "source")

    def test_failed_batch_rolls_back_source_reservations(self):
        book = ArApBook()
        with self.assertRaises(DocumentError):
            book.add_documents((
                {"kind": "invoice", "document_id": "INV-B1", "counterparty_id": "customer-1",
                 "amount": "10.00", "source_id": "source-1"},
                {"kind": "unsupported", "document_id": "INV-B2", "counterparty_id": "customer-1",
                 "amount": "20.00"},
            ))
        document = book.add_document("invoice", "INV-RETRY", "customer-1", "10.00",
                                     source_id="source-1")
        self.assertEqual(document.source_id, "source-1")

    def test_refund_retains_typed_settlement_lineage(self):
        book = ArApBook()
        document = book.add_document("credit", "CM-REFUND", "customer-1", "100.00")
        book.apply_refund("CM-REFUND", "15.00", "refund-source")
        self.assertEqual(document.balance, "85.00")
        self.assertEqual(book.settlements[0]["type"], "refund")

    def test_credit_memo_posting_debits_returns_and_credits_receivables(self):
        book = ArApBook()
        book.add_document("credit", "CM-POST", "customer-1", "18.25")
        command = book.credit_posting_command(
            "CM-POST", command_id="credit-command", company_id="company-1",
            posted_on="2026-12-10", currency="USD", receivables_account_id="ar",
            returns_account_id="returns")
        self.assertEqual([(split.account_id, split.value) for split in command.splits],
                         [("ar", "-18.25"), ("returns", "18.25")])

    def test_refund_must_settle_a_credit_memo(self):
        book = ArApBook()
        book.add_document("invoice", "INV-REFUND-INVALID", "customer-1", "100.00")
        with self.assertRaises(DocumentError):
            book.apply_refund("INV-REFUND-INVALID", "15.00", "refund-source")

    def test_deposit_retains_typed_settlement_lineage(self):
        book = ArApBook()
        document = book.add_document("invoice", "INV-DEPOSIT", "customer-1", "100.00")
        book.apply_deposit("INV-DEPOSIT", "20.00", "deposit-source")
        self.assertEqual(document.balance, "80.00")
        self.assertEqual(book.settlements[0]["type"], "deposit")

    def test_due_date_forecast_groups_open_balances_by_counterparty(self):
        book = ArApBook()
        book.add_document("invoice", "INV-F1", "customer-1", "100.00", due_date=date(2026, 12, 15))
        book.add_document("bill", "BILL-F1", "vendor-1", "50.00", due_date=date(2027, 1, 15))
        forecast = book.forecast(date(2026, 12, 1), 31)
        self.assertEqual(forecast["customer-1"], "100.00")
        self.assertNotIn("vendor-1", forecast)
        with self.assertRaises(TypeError):
            forecast["customer-1"] = "0.00"

    def test_document_identifiers_are_normalized_for_lookup_and_duplicates(self):
        book = ArApBook()
        document = book.add_document("invoice", " INV-TRIM ", " customer-1 ", "10.00")
        self.assertEqual(document.document_id, "INV-TRIM")
        self.assertEqual(document.counterparty_id, "customer-1")
        book.apply_payment("INV-TRIM", "10.00", "receipt-1")
        with self.assertRaises(DocumentError):
            book.add_document("invoice", "INV-TRIM", "customer-1", "5.00")

    def test_documents_retain_unique_source_evidence(self):
        book = ArApBook()
        document = book.add_document("invoice", "INV-SOURCE-DOC", "customer-1", "10.00",
                                     source_id="invoice-source")
        self.assertEqual(document.source_id, "invoice-source")
        self.assertEqual(book.document_snapshot("INV-SOURCE-DOC").source_id, "invoice-source")
        with self.assertRaises(DocumentError):
            book.add_document("bill", "BILL-SOURCE-DOC", "vendor-1", "5.00",
                              source_id=" invoice-source ")

    def test_counterparty_summary_reports_original_open_and_settled_balances(self):
        book = ArApBook()
        book.add_document("invoice", "INV-SUM", " customer-1 ", "100.00")
        book.add_document("bill", "BILL-SUM", "vendor-1", "40.00")
        book.apply_payment("INV-SUM", "25.00", "receipt-sum")
        summary = book.counterparty_summary()
        self.assertEqual(summary["customer-1"]["original"], "100.00")
        self.assertEqual(summary["customer-1"]["open"], "75.00")
        self.assertEqual(summary["customer-1"]["settled"], "25.00")
        self.assertEqual(summary["customer-1"]["source_ids"], ("receipt-sum",))
        self.assertEqual(summary["vendor-1"]["open"], "40.00")

    def test_aging_workpaper_retains_document_source_id(self):
        book = ArApBook()
        book.add_document("invoice", "INV-AGING", "customer-1", "100.00",
                          due_date=date(2026, 1, 1), source_id="invoice-source")
        aging = book.aging(date(2026, 1, 15))
        self.assertEqual(aging["1_30"]["documents"][0]["source_id"], "invoice-source")

    def test_counterparty_summary_offsets_credits_and_refunds(self):
        book = ArApBook()
        book.add_document("invoice", "INV-NET", "customer-1", "100.00")
        book.add_document("credit", "CREDIT-NET", "customer-1", "20.00")
        summary = book.counterparty_summary()["customer-1"]
        self.assertEqual(summary["original"], "80.00")
        self.assertEqual(summary["open"], "80.00")


    def test_document_center_lists_defensive_filtered_records(self):
        book = ArApBook()
        invoice = book.add_document(" invoice ", "INV-1", "customer-1", "100.00")
        book.add_document("estimate", "EST-1", "customer-1", "50.00")
        listed = book.documents(counterparty_id=" customer-1 ", kind=" invoice ")
        self.assertEqual(listed[0].document_id, "INV-1")
        self.assertIsNot(listed[0], invoice)
        with self.assertRaises(DocumentError):
            book.documents(kind="unsupported")

    def test_document_snapshot_isolated_from_live_document(self):
        book = ArApBook()
        book.add_document("invoice", "INV-SNAPSHOT", "customer-1", "100.00")
        snapshot = book.document_snapshot(" INV-SNAPSHOT ")
        book.apply_payment("INV-SNAPSHOT", "25.00", "receipt-snapshot")
        self.assertEqual(snapshot.balance, "100.00")
        self.assertEqual(book.document_snapshot("INV-SNAPSHOT").balance, "75.00")

    def test_settlement_reversal_restores_balance_and_preserves_original(self):
        book = ArApBook()
        document = book.add_document("invoice", "INV-REV", "customer-1", "100.00")
        book.apply_payment("INV-REV", "40.00", "payment-source", fee="1.25")
        reversal = book.reverse_settlement(" payment-source ", "reversal-source")
        self.assertEqual(reversal["fee"], "1.25")
        self.assertEqual(document.balance, "100.00")
        self.assertEqual(len(book.settlements), 1)
        self.assertIsInstance(book.settlements[0], MappingProxyType)
        self.assertEqual(book.reversals[0]["reversal_source_id"], "reversal-source")
        with self.assertRaises(DocumentError):
            book.reverse_settlement("payment-source", "second-reversal")

    def test_customer_payment_reversal_restores_every_invoice_allocation_durably(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteArApStore(f"{directory}/ar.sqlite")
            book = ArApBook(store=store, create=True)
            book.create_document("invoice", "INV-REV-A", "customer-1", "50.00")
            book.create_document("invoice", "INV-REV-B", "customer-1", "60.00")
            book.record_customer_payment(
                "payment-reverse", "customer-1", "100.00",
                ({"document_id": "INV-REV-A", "amount": "40.00"},
                 {"document_id": "INV-REV-B", "amount": "60.00"}), fee="1.00")

            reversals = book.reverse_customer_payment("payment-reverse", "reversal-parent")
            reopened = ArApBook.open(store)

            self.assertEqual(len(reversals), 2)
            self.assertEqual(reopened.document_snapshot("INV-REV-A").balance, "50.00")
            self.assertEqual(reopened.document_snapshot("INV-REV-B").balance, "60.00")
            tagged = [item for item in reopened.settlement_history if item["action"] == "reversed"]
            self.assertEqual({item["payment_reversal_source_id"] for item in tagged},
                             {"reversal-parent"})
            self.assertEqual(reopened.reverse_customer_payment(
                "payment-reverse", "reversal-parent"), reversals)

    def test_settlement_history_unifies_settlement_and_reversal_lineage(self):
        book = ArApBook()
        book.add_document("invoice", "INV-HISTORY", "customer-1", "100.00")
        book.create_document("credit", "CM-HISTORY", "customer-1", "10.00")
        book.apply_refund("CM-HISTORY", "10.00", "refund-source", fee="1.00")
        book.reverse_settlement("refund-source", "refund-reversal")
        self.assertEqual([event["action"] for event in book.settlement_history],
                         ["settled", "reversed"])
        self.assertEqual(book.settlement_history[0]["type"], "refund")
        self.assertEqual(book.settlement_history[1]["reversal_source_id"], "refund-reversal")
        with self.assertRaises(TypeError):
            book.settlement_history[0]["type"] = "payment"

    def test_reversal_sources_cannot_be_reused_by_later_settlements(self):
        book = ArApBook()
        book.add_document("invoice", "INV-SOURCE", "customer-1", "100.00")
        book.apply_payment("INV-SOURCE", "40.00", "payment-source")
        book.reverse_settlement("payment-source", "reversal-source")
        with self.assertRaises(DocumentError):
            book.apply_payment("INV-SOURCE", "10.00", "reversal-source")
        book.add_document("credit", "CREDIT-SOURCE", "customer-1", "5.00")
        with self.assertRaises(DocumentError):
            book.apply_credit("CREDIT-SOURCE", "INV-SOURCE", "1.00", "reversal-source")

    def test_settlement_batch_is_atomic(self):
        book = ArApBook()
        book.add_document("invoice", "INV-BATCH-SETTLE", "customer-1", "100.00")
        with self.assertRaises(DocumentError):
            book.apply_settlements((
                {"document_id": "INV-BATCH-SETTLE", "amount": "25.00", "source_id": "batch-1"},
                {"document_id": "INV-BATCH-SETTLE", "amount": "80.00", "source_id": "batch-2"},
            ))
        self.assertEqual(book.document_snapshot("INV-BATCH-SETTLE").balance, "100.00")
        self.assertEqual(book.settlements, ())

    def test_settlement_batch_supports_typed_fees(self):
        book = ArApBook()
        book.add_document("invoice", "INV-BATCH-TYPES", "customer-1", "100.00")
        book.add_document("credit", "CM-BATCH-TYPES", "customer-1", "30.00")
        book.apply_settlements((
            {"document_id": "INV-BATCH-TYPES", "amount": "20.00", "source_id": "deposit-1",
             "type": "deposit"},
            {"document_id": "CM-BATCH-TYPES", "amount": "30.00", "source_id": "refund-1",
             "type": "refund", "fee": "1.25"},
        ))
        self.assertEqual(book.document_snapshot("INV-BATCH-TYPES").balance, "80.00")
        self.assertEqual(book.document_snapshot("CM-BATCH-TYPES").balance, "0.00")
        self.assertEqual(tuple(item["type"] for item in book.settlements), ("deposit", "refund"))
        self.assertEqual(book.settlements[1]["fee"], "1.25")

    def test_purchase_order_job_dimensions_survive_batch_and_snapshot_reads(self):
        book = ArApBook()
        book.add_documents(({
            "kind": "purchase_order", "document_id": "PO-JOB", "counterparty_id": "vendor-1",
            "amount": "250.00", "source_id": "po-source", "project_id": "job-1",
            "cost_code": "materials",
        },))

        self.assertEqual(book.document_snapshot("PO-JOB").project_id, "job-1")
        self.assertEqual(book.document_snapshot("PO-JOB").cost_code, "materials")
        self.assertEqual(book.documents(kind="purchase_order")[0].project_id, "job-1")

    def test_job_dimensions_require_a_supported_document_and_both_values(self):
        book = ArApBook()
        with self.assertRaises(DocumentError):
            book.add_document("invoice", "INV-JOB", "customer-1", "10.00",
                              project_id="job-1", cost_code="labor")
        with self.assertRaises(DocumentError):
            book.add_document("purchase_order", "PO-INCOMPLETE", "vendor-1", "10.00",
                              project_id="job-1")


if __name__ == "__main__":
    unittest.main()
