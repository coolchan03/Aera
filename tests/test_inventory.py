import unittest
import tempfile
from datetime import date
from types import MappingProxyType

from aera.inventory import InventoryBook, InventoryError, SQLiteInventoryStore


class InventoryTests(unittest.TestCase):
    def test_sqlite_inventory_receipts_issues_and_lot_lineage_survive_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteInventoryStore(f"{directory}/inventory.sqlite")
            book = InventoryBook(store=store, create=True)
            book.add_item("item-1", "Widget", lot_tracked=True)
            book.receive("receipt-1", "item-1", "5", "4.25", "purchase-1",
                         lot_id="LOT-1", occurred_on=date(2026, 12, 1))
            book.issue("issue-1", "item-1", "2", "job-use-1", lot_id="LOT-1",
                       occurred_on=date(2026, 12, 2), job_id="job-1")

            reopened = InventoryBook(store=store)

            self.assertEqual(reopened.items[0]["quantity_on_hand"], "3")
            self.assertEqual(reopened.valuation()["value"], "12.75")
            self.assertEqual(reopened.lot_trace("item-1", "LOT-1",
                                                 as_of=date(2026, 12, 2))["quantity_on_hand"], "3")
            self.assertEqual(reopened.job_summary("job-1")["issued_cost"], "8.50")

    def test_issue_costs_are_fifo_and_keyed_by_exact_source_id_after_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteInventoryStore(f"{directory}/inventory.sqlite")
            book = InventoryBook(store=store, create=True)
            book.add_item("item-1", "Widget")
            book.receive("receipt-1", "item-1", "2", "3.00", "purchase-1")
            book.receive("receipt-2", "item-1", "2", "5.00", "purchase-2")
            book.issue("issue-invoice-line-1", "item-1", "3", "invoice-line-1")

            reopened = InventoryBook(store=store)

            self.assertEqual(reopened.issue_costs_by_source(), {
                "invoice-line-1": {
                    "movement_id": "issue-invoice-line-1", "item_id": "item-1",
                    "quantity": "3", "cost": "11.00", "occurred_on": None}})

    def test_invoice_cogs_issue_claim_is_durable_idempotent_and_exclusive(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteInventoryStore(f"{directory}/inventory.sqlite")
            book = InventoryBook(store=store, book_id="company-1", create=True)
            book.add_item("item-1", "Widget")
            book.receive("receipt-1", "item-1", "1", "4.00", "purchase-1")
            book.issue("issue-1", "item-1", "1", "invoice-line-1",
                       occurred_on=date(2026, 6, 10))
            first = book.claim_invoice_cogs("INV-1", ("invoice-line-1",), "a" * 64)
            self.assertEqual(book.claim_invoice_cogs(
                "INV-1", ("invoice-line-1",), "a" * 64), first)

            reopened = InventoryBook(store=store, book_id="company-1")
            self.assertEqual(reopened.claim_invoice_cogs(
                "INV-1", ("invoice-line-1",), "a" * 64), first)
            with self.assertRaisesRegex(InventoryError, "already claimed"):
                reopened.claim_invoice_cogs("INV-2", ("invoice-line-1",), "b" * 64)
            with self.assertRaisesRegex(InventoryError, "different posting"):
                reopened.claim_invoice_cogs("INV-1", ("invoice-line-1",), "c" * 64)

    def test_sqlite_inventory_store_rejects_stale_writer_without_losing_newer_state(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteInventoryStore(f"{directory}/inventory.sqlite")
            first = InventoryBook(store=store, create=True)
            first.add_item("item-1", "Widget")
            stale = InventoryBook(store=store)
            first.receive("receipt-1", "item-1", "2", "3.00", "purchase-1")

            with self.assertRaises(InventoryError):
                stale.add_item("item-2", "Other")

            reopened = InventoryBook(store=store)
            self.assertEqual(tuple(item["item_id"] for item in reopened.items), ("item-1",))
            with self.assertRaises(InventoryError):
                stale.add_item("item-3", "Blocked")

    def test_sqlite_inventory_catalog_rules_and_quotes_survive_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteInventoryStore(f"{directory}/inventory.sqlite")
            book = InventoryBook(store=store, create=True)
            book.add_category("hardware", "Hardware")
            book.add_item("item-1", "Widget", sales_price="10.00")
            book.assign_category("item-1", "hardware")
            book.add_price_rule("sale", "Sale", category_ids=("hardware",),
                                effective_from=date(2026, 1, 1), value="-10")
            expected = book.quote_price("quote-1", "item-1", "2", date(2026, 12, 8))

            reopened = InventoryBook(store=store)

            self.assertEqual(reopened.quote_price("quote-1", "item-1", "2",
                                                   date(2026, 12, 8)), expected)
            self.assertEqual(reopened.quote_price("quote-2", "item-1", "2",
                                                   date(2026, 12, 8))["unit_price"], "9.0000")

    def test_item_tax_assignments_are_effective_dated_durable_and_sourced(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteInventoryStore(f"{directory}/inventory.sqlite")
            book = InventoryBook(store=store, create=True)
            book.add_item("item-1", "Widget")
            book.assign_tax_code("item-1", "goods-standard", date(2026, 1, 1),
                                 source_id="assignment-1")
            book.assign_tax_code("item-1", "goods-reduced", date(2026, 7, 1),
                                 source_id="assignment-2")
            reopened = InventoryBook(store=store)

            self.assertIsNone(reopened.tax_code_assignment("item-1", date(2025, 12, 31)))
            self.assertEqual(reopened.tax_code_assignment("item-1", date(2026, 6, 30))["code_id"],
                             "goods-standard")
            self.assertEqual(reopened.tax_code_assignment("item-1", date(2026, 7, 1))["source_id"],
                             "assignment-2")
            with self.assertRaises(InventoryError):
                reopened.assign_tax_code("item-1", "goods-standard", date(2026, 7, 1),
                                         source_id="assignment-3")

    def test_vendor_options_and_reorder_suggestion_include_source_terms(self):
        book = InventoryBook()
        book.add_item("item-1", "Bolt")
        book.receive("move-1", "item-1", "4", "1.00", "opening-stock")
        book.set_item_vendor("item-1", "vendor-1", vendor_sku="BOLT-1", unit_cost="1.20",
                             preferred=True, minimum_order_quantity="16", lead_time_days=4)
        book.set_item_vendor("item-1", "vendor-2", vendor_sku="ALT-BOLT", unit_cost="1.35")
        book.set_reorder_policy("item-1", reorder_point="8", target_quantity="20")

        suggestions = book.reorder_suggestions({"item-1": "2"})

        self.assertEqual(suggestions[0]["available_quantity"], "6")
        self.assertEqual(suggestions[0]["suggested_quantity"], "16")
        self.assertEqual(suggestions[0]["vendor_id"], "vendor-1")
        self.assertEqual(suggestions[0]["vendor_sku"], "BOLT-1")
        self.assertEqual(suggestions[0]["estimated_cost"], "19.20")
        vendor_rows = book.item_vendors("item-1")
        self.assertEqual(tuple(row["vendor_id"] for row in vendor_rows), ("vendor-1", "vendor-2"))
        self.assertEqual(tuple(row["preferred"] for row in vendor_rows), (True, False))
        with self.assertRaises(TypeError):
            suggestions[0]["suggested_quantity"] = "0"

    def test_nested_category_inherits_parent_price_rule(self):
        book = InventoryBook()
        book.add_category("hardware", "Hardware")
        book.add_category("fasteners", "Fasteners", parent_id="hardware")
        book.add_item("item-1", "Bolt", sales_price="2.00")
        book.assign_category("item-1", "fasteners")
        book.add_price_rule("hardware-sale", "Hardware sale", category_ids=("hardware",),
                            effective_from=date(2026, 1, 1), action="percent_adjustment", value="-5")
        quote = book.quote_price("quote-1", "item-1", "1", date(2026, 12, 8))
        self.assertEqual(quote["unit_price"], "1.9000")
        self.assertEqual(quote["applied_rule_ids"], ("hardware-sale",))

    def test_category_price_rule_quotes_quantity_discount_with_evidence(self):
        book = InventoryBook()
        book.add_category("hardware", "Hardware")
        book.add_item("item-1", "Widget", sales_price="10.00")
        book.assign_category("item-1", "hardware")
        book.add_price_rule(
            "bulk-sale", "Bulk sale", category_ids=("hardware",),
            effective_from=date(2026, 12, 1), effective_to=date(2026, 12, 31),
            action="percent_adjustment", value="-10.00", min_quantity="10")

        quote = book.quote_price("quote-1", "item-1", "12", date(2026, 12, 8))

        self.assertEqual(quote["unit_price"], "9.0000")
        self.assertEqual(quote["line_subtotal"], "108.00")
        self.assertEqual(quote["applied_rule_ids"], ("bulk-sale",))
        self.assertIsInstance(quote, MappingProxyType)
        with self.assertRaises(TypeError):
            quote["unit_price"] = "0"

    def test_price_quotes_are_idempotent_and_reject_changed_inputs(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget", sales_price="10.00")
        original = book.quote_price("quote-1", "item-1", "2", date(2026, 12, 8))
        self.assertIs(book.quote_price("quote-1", "item-1", "2", date(2026, 12, 8)), original)
        with self.assertRaises(InventoryError):
            book.quote_price("quote-1", "item-1", "3", date(2026, 12, 8))

    def test_exclusive_rule_and_manual_override_have_explicit_evidence(self):
        book = InventoryBook()
        book.add_category("hardware", "Hardware")
        book.add_item("item-1", "Widget", sales_price="10.00")
        book.assign_category("item-1", "hardware")
        book.add_price_rule("rule-1", "Discount", category_ids=("hardware",),
                            effective_from=date(2026, 1, 1), action="percent_adjustment", value="-10")
        book.add_price_rule("rule-2", "Special", item_ids=("item-1",),
                            effective_from=date(2026, 1, 1), action="fixed_price", value="8.25",
                            priority=2, exclusive=True)
        quote = book.quote_price("quote-1", "item-1", "2", date(2026, 12, 8))
        self.assertEqual(quote["unit_price"], "8.2500")
        self.assertEqual(quote["applied_rule_ids"], ("rule-2",))
        override = book.quote_price("quote-2", "item-1", "2", date(2026, 12, 8),
                                    manual_override="7.50", override_actor="user-1")
        self.assertEqual(override["unit_price"], "7.5000")
        self.assertEqual(override["applied_rule_ids"], ())
        self.assertEqual(override["override_actor"], "user-1")

    def test_price_rule_matches_customer_job_class_rep_and_vendor_conditions(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget", sales_price="50.00")
        book.add_price_rule(
            "customer-special", "Customer special", item_ids=("item-1",),
            effective_from=date(2026, 1, 1), action="percent_adjustment", value="-20",
            customer_ids=("customer-1",), job_ids=("job-1",), class_ids=("class-1",),
            sales_rep_ids=("rep-1",), vendor_ids=("vendor-1",))

        quote = book.quote_price(
            "quote-1", "item-1", "1", date(2026, 12, 8), customer_id="customer-1",
            job_id="job-1", class_id="class-1", sales_rep_id="rep-1", vendor_id="vendor-1")

        self.assertEqual(quote["unit_price"], "40.0000")
        self.assertEqual(quote["applied_rule_ids"], ("customer-special",))
        self.assertEqual(quote["conditions"]["vendor_id"], "vendor-1")
        unmatched = book.quote_price("quote-2", "item-1", "1", date(2026, 12, 8))
        self.assertEqual(unmatched["unit_price"], "50.0000")
        self.assertEqual(unmatched["applied_rule_ids"], ())

    def test_price_rules_reject_invalid_dates_scopes_and_price_below_zero(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget", sales_price="1.00")
        with self.assertRaises(InventoryError):
            book.add_price_rule("bad-date", "Bad", item_ids=("item-1",),
                                effective_from=date(2026, 12, 9), effective_to=date(2026, 12, 8),
                                value="0")
        book.add_price_rule("too-low", "Too low", item_ids=("item-1",),
                            effective_from=date(2026, 1, 1), action="amount_adjustment", value="-2")
        with self.assertRaises(InventoryError):
            book.quote_price("quote-1", "item-1", "1", date(2026, 12, 8))

    def test_receipt_and_issue_retain_item_job_and_source_lineage(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        receipt = book.receive("move-1", "item-1", "10", "5.00", "purchase-1", job_id="job-1")
        self.assertEqual(receipt["quantity_on_hand"], "10")
        issue = book.issue("move-2", "item-1", "3", "issue-1", job_id="job-1")
        self.assertEqual(issue["quantity_on_hand"], "7")
        self.assertEqual(issue["job_id"], "job-1")
        self.assertEqual(book.items[0]["quantity_on_hand"], "7")
        self.assertEqual(book.movements[1]["source_id"], "issue-1")

    def test_issue_cannot_create_negative_stock_or_reuse_source(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.receive("move-1", "item-1", "2", "5.00", "purchase-1")
        with self.assertRaises(InventoryError):
            book.issue("move-2", "item-1", "3", "issue-1")
        with self.assertRaises(InventoryError):
            book.receive("move-3", "item-1", "1", "5.00", "purchase-1")

    def test_job_summary_reports_issued_quantity_and_receipt_cost(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.receive("move-1", "item-1", "10", "5.00", "purchase-1", job_id="job-1")
        book.issue("move-2", "item-1", "3", "issue-1", job_id="job-1")
        summary = book.job_summary("job-1")
        self.assertEqual(summary["issued_quantity"], "3")
        self.assertEqual(summary["receipt_cost"], "50.00")
        self.assertEqual(summary["issued_cost"], "15.00")
        self.assertIsInstance(summary, MappingProxyType)
        with self.assertRaises(TypeError):
            summary["items"]["item-1"]["issued_cost"] = "tampered"
        self.assertEqual(summary["movement_count"], 2)
        self.assertEqual(summary["items"]["item-1"],
                         {"issued_quantity": "3", "receipt_cost": "50.00", "issued_cost": "15.00"})

    def test_job_summary_separates_multiple_items(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.add_item("item-2", "Bolt")
        book.receive("move-1", "item-1", "2", "5.00", "purchase-1", job_id="job-1")
        book.receive("move-2", "item-2", "4", "2.00", "purchase-2", job_id="job-1")
        book.issue("move-3", "item-2", "1", "issue-1", job_id="job-1")
        summary = book.job_summary("job-1")
        self.assertEqual(summary["items"]["item-1"]["issued_quantity"], "0")
        self.assertEqual(summary["items"]["item-2"]["issued_quantity"], "1")

    def test_fifo_valuation_reports_remaining_layers_and_sources(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.receive("move-1", "item-1", "2", "5.00", "purchase-1")
        book.receive("move-2", "item-1", "3", "7.00", "purchase-2")
        book.issue("move-3", "item-1", "1", "issue-1")

        valuation = book.valuation()
        self.assertEqual(valuation["quantity_on_hand"], "4")
        self.assertEqual(valuation["value"], "26.00")
        self.assertEqual(valuation["items"]["item-1"]["value"], "26.00")
        self.assertEqual(valuation["items"]["item-1"]["source_ids"],
                         ("purchase-1", "purchase-2", "issue-1"))
        with self.assertRaises(TypeError):
            valuation["items"]["item-1"]["value"] = "0"

    def test_job_id_must_be_valid_when_supplied(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        with self.assertRaises(InventoryError):
            book.receive("move-1", "item-1", "1", "5.00", "purchase-1", job_id=123)
        with self.assertRaises(InventoryError):
            book.receive("move-2", "item-1", "1", "5.00", "purchase-2", job_id=" ")

    def test_movement_batch_is_atomic(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        with self.assertRaises(InventoryError):
            book.record_batch((
                {"kind": "receipt", "movement_id": "move-1", "item_id": "item-1",
                 "quantity": "2", "unit_cost": "5.00", "source_id": "purchase-1"},
                {"kind": "issue", "movement_id": "move-2", "item_id": "item-1",
                 "quantity": "3", "source_id": "issue-1"},
            ))
        self.assertEqual(book.items[0]["quantity_on_hand"], "0")
        self.assertEqual(book.movements, ())

    def test_movement_batch_supports_receipts_and_issues(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        records = book.record_batch((
            {"kind": "receipt", "movement_id": "move-1", "item_id": "item-1",
             "quantity": "10", "unit_cost": "5.00", "source_id": "purchase-1"},
            {"kind": "issue", "movement_id": "move-2", "item_id": "item-1",
             "quantity": "3", "source_id": "issue-1", "job_id": "job-1"},
        ))
        self.assertEqual(tuple(record["movement_id"] for record in records), ("move-1", "move-2"))
        self.assertEqual(book.items[0]["quantity_on_hand"], "7")

    def test_lot_tracking_checks_expiration_and_returns_recall_lineage(self):
        book = InventoryBook()
        book.add_item("item-1", "Vaccine", lot_tracked=True)
        book.receive("receipt-1", "item-1", "3", "12.00", "purchase-lot-a",
                     lot_id="LOT-A", expires_on=date(2026, 12, 10),
                     occurred_on=date(2026, 12, 1))
        issue = book.issue("issue-1", "item-1", "1", "job-use-1", lot_id="LOT-A",
                           occurred_on=date(2026, 12, 10), job_id="job-1")
        self.assertEqual(issue["lot_id"], "LOT-A")
        with self.assertRaises(InventoryError):
            book.issue("issue-expired", "item-1", "1", "job-use-2", lot_id="LOT-A",
                       occurred_on=date(2026, 12, 11))
        prior_trace = book.lot_trace("item-1", "LOT-A", as_of=date(2026, 12, 5))
        self.assertEqual(prior_trace["quantity_on_hand"], "3")
        self.assertEqual(prior_trace["source_ids"], ("purchase-lot-a",))
        trace = book.lot_trace("item-1", "LOT-A", as_of=date(2026, 12, 11))
        self.assertEqual(trace["quantity_on_hand"], "2")
        self.assertEqual(trace["status"], "expired")
        self.assertEqual(trace["source_ids"], ("purchase-lot-a", "job-use-1"))
        self.assertEqual(trace["movement_ids"], ("receipt-1", "issue-1"))

    def test_lot_selected_issues_use_the_matching_fifo_cost_layers(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget", lot_tracked=True)
        book.receive("receipt-a", "item-1", "2", "5.00", "purchase-a", lot_id="A",
                     occurred_on=date(2026, 12, 1))
        book.receive("receipt-b", "item-1", "2", "7.00", "purchase-b", lot_id="B",
                     occurred_on=date(2026, 12, 2))
        book.issue("issue-b", "item-1", "1", "job-material-b", lot_id="B",
                   occurred_on=date(2026, 12, 3), job_id="job-1")

        valuation = book.valuation()
        self.assertEqual(valuation["value"], "17.00")
        self.assertEqual(book.job_summary("job-1")["issued_cost"], "7.00")

    def test_lot_tracked_movements_require_valid_lot_identity_and_dates(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget", lot_tracked=True)
        with self.assertRaises(InventoryError):
            book.receive("receipt-1", "item-1", "2", "5.00", "purchase-1")
        with self.assertRaises(InventoryError):
            book.receive("receipt-1", "item-1", "2", "5.00", "purchase-1", lot_id="A")
        book.receive("receipt-1", "item-1", "2", "5.00", "purchase-1", lot_id="A",
                     occurred_on=date(2026, 12, 2))
        with self.assertRaises(InventoryError):
            book.receive("receipt-2", "item-1", "1", "6.00", "purchase-2", lot_id="A",
                         expires_on=date(2026, 12, 1), occurred_on=date(2026, 12, 3))

    def test_lot_movement_batch_rolls_back_quantity_and_traceability_atomically(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget", lot_tracked=True)
        with self.assertRaises(InventoryError):
            book.record_batch((
                {"kind": "receipt", "movement_id": "receipt-1", "item_id": "item-1",
                 "quantity": "2", "unit_cost": "5.00", "source_id": "purchase-1",
                 "lot_id": "LOT-A", "occurred_on": date(2026, 12, 1)},
                {"kind": "issue", "movement_id": "issue-1", "item_id": "item-1",
                 "quantity": "1", "source_id": "issue-1", "lot_id": "MISSING",
                 "occurred_on": date(2026, 12, 2)},
            ))
        self.assertEqual(book.items[0]["quantity_on_hand"], "0")
        self.assertEqual(book.movements, ())
        with self.assertRaises(InventoryError):
            book.lot_trace("item-1", "LOT-A", as_of=date(2026, 12, 3))

    def test_serial_tracking_preserves_each_unit_status_and_source_lineage(self):
        book = InventoryBook()
        book.add_item("item-1", "Laptop", serial_tracked=True)
        book.receive("receipt-1", "item-1", "2", "500.00", "purchase-1",
                     serial_ids=("SER-1", "SER-2"), occurred_on=date(2026, 12, 1))
        book.issue("issue-1", "item-1", "1", "job-use-1", serial_ids=("SER-2",),
                   occurred_on=date(2026, 12, 2), job_id="job-1")

        self.assertEqual(book.serial_trace("item-1", "SER-1", as_of=date(2026, 12, 2))["status"],
                         "on_hand")
        trace = book.serial_trace("item-1", "SER-2", as_of=date(2026, 12, 2))
        self.assertEqual(trace["status"], "issued")
        self.assertEqual(trace["source_ids"], ("purchase-1", "job-use-1"))
        self.assertEqual(book.valuation()["value"], "500.00")
        self.assertEqual(book.job_summary("job-1")["issued_cost"], "500.00")
        with self.assertRaises(InventoryError):
            book.issue("issue-2", "item-1", "1", "job-use-2", serial_ids=("SER-2",),
                       occurred_on=date(2026, 12, 3))

    def test_serialized_receipts_and_issues_require_one_unique_serial_per_unit(self):
        book = InventoryBook()
        book.add_item("item-1", "Laptop", serial_tracked=True)
        with self.assertRaises(InventoryError):
            book.receive("receipt-1", "item-1", "2", "500.00", "purchase-1",
                         serial_ids=("SER-1",), occurred_on=date(2026, 12, 1))
        book.receive("receipt-1", "item-1", "1", "500.00", "purchase-1",
                     serial_ids=("SER-1",), occurred_on=date(2026, 12, 1))
        with self.assertRaises(InventoryError):
            book.receive("receipt-2", "item-1", "1", "500.00", "purchase-2",
                         serial_ids=("SER-1",), occurred_on=date(2026, 12, 2))
        with self.assertRaises(InventoryError):
            book.issue("issue-1", "item-1", "1", "issue-source", occurred_on=date(2026, 12, 2))

    def test_serial_movement_batch_rolls_back_serial_registry(self):
        book = InventoryBook()
        book.add_item("item-1", "Laptop", serial_tracked=True)
        with self.assertRaises(InventoryError):
            book.record_batch((
                {"kind": "receipt", "movement_id": "receipt-1", "item_id": "item-1",
                 "quantity": "1", "unit_cost": "500.00", "source_id": "purchase-1",
                 "serial_ids": ("SER-1",), "occurred_on": date(2026, 12, 1)},
                {"kind": "issue", "movement_id": "issue-1", "item_id": "item-1",
                 "quantity": "1", "source_id": "issue-source", "serial_ids": ("MISSING",),
                 "occurred_on": date(2026, 12, 2)},
            ))
        self.assertEqual(book.items[0]["quantity_on_hand"], "0")
        self.assertEqual(book.movements, ())
        with self.assertRaises(InventoryError):
            book.serial_trace("item-1", "SER-1", as_of=date(2026, 12, 3))

    def test_serial_and_lot_tracking_keep_lot_expiry_and_serial_cost_linked(self):
        book = InventoryBook()
        book.add_item("item-1", "Laptop", lot_tracked=True, serial_tracked=True)
        book.receive("receipt-1", "item-1", "1", "450.00", "purchase-1",
                     lot_id="LOT-A", expires_on=date(2026, 12, 10),
                     serial_ids=("SER-1",), occurred_on=date(2026, 12, 1))
        book.receive("receipt-2", "item-1", "1", "550.00", "purchase-2",
                     lot_id="LOT-B", serial_ids=("SER-2",),
                     occurred_on=date(2026, 12, 2))
        book.issue("issue-1", "item-1", "1", "job-use-1", lot_id="LOT-B",
                   serial_ids=("SER-2",), occurred_on=date(2026, 12, 3), job_id="job-1")

        self.assertEqual(book.valuation()["value"], "450.00")
        self.assertEqual(book.job_summary("job-1")["issued_cost"], "550.00")
        trace = book.serial_trace("item-1", "SER-1", as_of=date(2026, 12, 11))
        self.assertEqual(trace["lot_id"], "LOT-A")
        self.assertEqual(trace["expires_on"], "2026-12-10")
        with self.assertRaises(InventoryError):
            book.issue("issue-2", "item-1", "1", "expired-use", lot_id="LOT-A",
                       serial_ids=("SER-1",), occurred_on=date(2026, 12, 11))

    def test_physical_count_records_variance_and_posts_a_source_linked_adjustment(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.receive("receipt-1", "item-1", "5", "4.00", "purchase-1")
        book.start_count("count-1", "item-1", counted_on=date(2026, 12, 3))

        count = book.complete_count("count-1", "4", source_id="physical-count-1",
                                    counted_on=date(2026, 12, 3))

        self.assertEqual(count["expected_quantity"], "5")
        self.assertEqual(count["observed_quantity"], "4")
        self.assertEqual(count["variance"], "-1")
        self.assertEqual(count["status"], "completed")
        self.assertEqual(count["adjustment_movement_ids"], ("count-1-issue",))
        self.assertEqual(book.items[0]["quantity_on_hand"], "4")
        adjustment = next(row for row in book.movements if row["movement_id"] == "count-1-issue")
        self.assertEqual(adjustment["source_id"], "physical-count-1:issue")
        with self.assertRaises(TypeError):
            count["status"] = "open"

    def test_physical_count_surplus_requires_cost_and_rejects_stale_count(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.start_count("count-1", "item-1", counted_on=date(2026, 12, 2))
        with self.assertRaises(InventoryError):
            book.complete_count("count-1", "1", source_id="count-source",
                                counted_on=date(2026, 12, 2))

        book.receive("receipt-1", "item-1", "1", "2.00", "purchase-1")
        with self.assertRaises(InventoryError):
            book.complete_count("count-1", "1", source_id="count-source",
                                unit_cost="2.00", counted_on=date(2026, 12, 2))

    def test_serial_physical_count_uses_observed_serials_for_both_variance_directions(self):
        book = InventoryBook()
        book.add_item("item-1", "Laptop", serial_tracked=True)
        book.receive("receipt-1", "item-1", "1", "400.00", "purchase-1",
                     serial_ids=("SER-1",), occurred_on=date(2026, 12, 1))
        book.start_count("count-1", "item-1", counted_on=date(2026, 12, 2))

        count = book.complete_count("count-1", "1", source_id="physical-count-1",
                                    unit_cost="450.00", observed_serial_ids=("SER-2",),
                                    counted_on=date(2026, 12, 2))

        self.assertEqual(count["variance"], "0")
        self.assertEqual(count["adjustment_movement_ids"],
                         ("count-1-issue", "count-1-receipt"))
        self.assertEqual(book.serial_trace("item-1", "SER-1", as_of=date(2026, 12, 2))["status"],
                         "issued")
        self.assertEqual(book.serial_trace("item-1", "SER-2", as_of=date(2026, 12, 2))["status"],
                         "on_hand")
        self.assertEqual(book.valuation()["value"], "450.00")

    def test_lot_physical_count_adjustment_keeps_expiry_and_lot_trace(self):
        book = InventoryBook()
        book.add_item("item-1", "Medicine", lot_tracked=True)
        book.receive("receipt-1", "item-1", "3", "8.00", "purchase-1",
                     lot_id="LOT-A", expires_on=date(2026, 12, 20),
                     occurred_on=date(2026, 12, 1))
        book.start_count("count-1", "item-1", lot_id="LOT-A",
                         counted_on=date(2026, 12, 2))

        count = book.complete_count("count-1", "4", source_id="count-source",
                                    unit_cost="9.00", counted_on=date(2026, 12, 2))

        self.assertEqual(count["variance"], "1")
        trace = book.lot_trace("item-1", "LOT-A", as_of=date(2026, 12, 2))
        self.assertEqual(trace["quantity_on_hand"], "4")
        self.assertEqual(trace["expires_on"], "2026-12-20")
        self.assertEqual(book.valuation()["value"], "33.00")

    def test_inventory_count_prevents_overlapping_open_snapshots_for_same_scope(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.start_count("count-1", "item-1", counted_on=date(2026, 12, 2))

        with self.assertRaises(InventoryError):
            book.start_count("count-2", "item-1", counted_on=date(2026, 12, 2))



if __name__ == "__main__":
    unittest.main()
