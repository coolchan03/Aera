import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from datetime import date
from types import MappingProxyType

from aera.sales_tax import SalesTaxBook, TaxRuleError


class SalesTaxTests(unittest.TestCase):
    def test_effective_tax_codes_and_customer_exemption_certificates_keep_source_lineage(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                          effective_on=date(2026, 1, 1), source_id="tax-code-source")
        book.add_exemption_certificate(
            "resale-cert-1", "customer-1", "TX", date(2026, 1, 1), date(2026, 12, 31),
            tax_code_ids=("standard-goods",), reason="resale certificate",
            source_id="certificate-source")

        taxable = book.calculate_with_code("standard-goods", "100.00", date(2026, 6, 1))
        exempt = book.calculate_with_code(
            "standard-goods", "200.00", date(2026, 6, 1), customer_id="customer-1",
            exemption_certificate_id="resale-cert-1")
        self.assertEqual(taxable.tax, "8.25")
        self.assertEqual(taxable.tax_code_source_id, "tax-code-source")
        self.assertEqual(exempt.tax, "0.00")
        self.assertEqual(exempt.exemption_source_id, "certificate-source")
        book.record_activity("sale-taxable", "2026-06", taxable, "invoice-taxable")
        with self.assertRaises(TaxRuleError):
            book.record_activity("sale-wrong-customer", "2026-06", exempt,
                                 "invoice-wrong-customer", customer_id="customer-2")
        book.record_activity("sale-exempt", "2026-06", exempt, "invoice-exempt",
                             customer_id="customer-1")
        summary = book.filing_summary("TX", "2026-06")
        self.assertEqual(summary["sales_tax_due"], "8.25")
        self.assertIn("tax-code-source", summary["source_ids"])
        self.assertIn("certificate-source", summary["source_ids"])
        package = json.loads(book.filing_package("TX", "2026-06")["content"])
        exempt_row = next(row for row in package["activities"]
                          if row["activity_id"] == "sale-exempt")
        self.assertEqual(exempt_row["exemption_source_id"], "certificate-source")
        self.assertEqual(exempt_row["customer_id"], "customer-1")

    def test_tax_code_and_customer_certificate_reject_scope_and_effectivity_mismatches(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                          effective_on=date(2026, 3, 1), source_id="tax-code-source")
        book.add_exemption_certificate(
            "resale-cert-1", "customer-1", "TX", date(2026, 3, 1), date(2026, 9, 30),
            tax_code_ids=("standard-goods",), reason="resale certificate",
            source_id="certificate-source")
        with self.assertRaises(TaxRuleError):
            book.calculate_with_code("standard-goods", "20.00", date(2026, 2, 1))
        for customer, day, code in (
                ("customer-2", date(2026, 6, 1), "standard-goods"),
                ("customer-1", date(2026, 10, 1), "standard-goods"),
                ("customer-1", date(2026, 6, 1), "missing-code")):
            with self.subTest(customer=customer, day=day, code=code), self.assertRaises(TaxRuleError):
                book.calculate_with_code(code, "20.00", day, customer_id=customer,
                                         exemption_certificate_id="resale-cert-1")

    def test_non_taxable_code_requires_and_retains_its_sourced_reason(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        book.add_tax_code("non-taxable-service", "TX", "sales", taxable=False,
                          effective_on=date(2026, 1, 1), source_id="code-source",
                          exemption_reason="service excluded by sourced jurisdiction rule")
        result = book.calculate_with_code("non-taxable-service", "100.00", date(2026, 6, 1))
        self.assertEqual(result.tax, "0.00")
        self.assertEqual(result.exemption_reason,
                         "service excluded by sourced jurisdiction rule")
        book.record_activity("service-sale", "2026-06", result, "invoice-source")
        report = book.filing_summary("TX", "2026-06")
        self.assertEqual(report["exempt_sales"], "100.00")
        self.assertIn("code-source", report["source_ids"])

    def test_tax_code_calculation_requires_sourced_effective_rate_rule(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1))
        book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                          effective_on=date(2026, 1, 1), source_id="code-source")
        with self.assertRaises(TaxRuleError):
            book.calculate_with_code("standard-goods", "100.00", date(2026, 6, 1))

    def test_item_tax_code_assignment_is_effective_dated_and_retained_in_activity(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                          effective_on=date(2026, 1, 1), source_id="code-source")
        book.add_exemption_certificate(
            "resale-cert", "customer-1", "TX", date(2026, 1, 1), date(2026, 12, 31),
            tax_code_ids=("standard-goods",), reason="resale", source_id="certificate-source")
        book.assign_item_tax_code("item-1", "standard-goods", date(2026, 3, 1),
                                  source_id="item-tax-assignment")
        with self.assertRaises(TaxRuleError):
            book.calculate_item_tax("item-1", "100.00", date(2026, 2, 28))
        result = book.calculate_item_tax("item-1", "100.00", date(2026, 3, 1))
        self.assertEqual(result.tax, "8.25")
        self.assertEqual(result.item_id, "item-1")
        self.assertEqual(result.assignment_source_id, "item-tax-assignment")
        book.record_activity("sale-1", "2026-03", result, "invoice-line-1")
        exempt = book.calculate_item_tax(
            "item-1", "20.00", date(2026, 3, 2), customer_id="customer-1",
            exemption_certificate_id="resale-cert")
        book.record_activity("sale-2", "2026-03", exempt, "invoice-line-2",
                             customer_id="customer-1")
        summary = book.filing_summary("TX", "2026-03")
        self.assertIn("item-tax-assignment", summary["source_ids"])
        self.assertIn("certificate-source", summary["source_ids"])
        activity = next(row for row in json.loads(
            book.filing_package("TX", "2026-03")["content"])["activities"]
                        if row["activity_id"] == "sale-1")
        self.assertEqual(activity["item_id"], "item-1")

    def test_item_tax_code_assignment_rejects_duplicates_and_unknown_codes(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                          effective_on=date(2026, 1, 1), source_id="code-source")
        with self.assertRaises(TaxRuleError):
            book.assign_item_tax_code("item-1", "missing-code", date(2026, 3, 1),
                                      source_id="unknown-assignment")
        book.assign_item_tax_code("item-1", "standard-goods", date(2026, 3, 1),
                                  source_id="item-tax-assignment")
        with self.assertRaises(TaxRuleError):
            book.assign_item_tax_code("item-1", "standard-goods", date(2026, 3, 1),
                                      source_id="duplicate-assignment")

    def test_item_tax_assignment_updates_durable_inventory_catalog_only_after_tax_validation(self):
        import tempfile
        from aera.inventory import InventoryBook, SQLiteInventoryStore

        with tempfile.TemporaryDirectory() as directory:
            inventory = InventoryBook(
                store=SQLiteInventoryStore(f"{directory}/inventory.sqlite"), create=True)
            inventory.add_item("item-1", "Widget")
            book = SalesTaxBook()
            book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
            book.add_tax_code("standard-goods", "TX", "sales", taxable=True,
                              effective_on=date(2026, 1, 1), source_id="code-source")

            with self.assertRaises(TaxRuleError):
                book.assign_item_tax_code("item-1", "missing-code", date(2026, 2, 1),
                                          source_id="assignment-source",
                                          inventory_book=inventory)
            self.assertIsNone(inventory.tax_code_assignment("item-1", date(2026, 2, 1)))

            book.assign_item_tax_code("item-1", "standard-goods", date(2026, 2, 1),
                                      source_id="assignment-source", inventory_book=inventory)
            reopened = InventoryBook(store=SQLiteInventoryStore(f"{directory}/inventory.sqlite"))
            self.assertEqual(reopened.tax_code_assignment("item-1", date(2026, 2, 1))["code_id"],
                             "standard-goods")
            self.assertEqual(book.calculate_item_tax(
                "item-1", "100.00", date(2026, 2, 1)).tax_code_id, "standard-goods")

    def test_sourced_filing_calendar_calculates_monthly_due_dates_and_package_provenance(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        book.add_filing_rule("TX", "monthly", date(2026, 1, 1), due_month_offset=1,
                             due_day=20, roll_weekends=True, source_id="calendar-source")
        book.record_activity("sale-1", "2026-08", book.calculate(
            "TX", "100.00", date(2026, 8, 5)), "invoice-1")

        package = book.filing_package("TX", "2026-08")
        content = json.loads(package["content"])
        self.assertEqual(book.filing_due_date("TX", "2026-08"), date(2026, 9, 21))
        self.assertEqual(content["due_on"], "2026-09-21")
        self.assertEqual(content["filing_rule_source_id"], "calendar-source")

    def test_sourced_quarterly_filing_calendar_respects_effective_rule_and_end_of_month(self):
        book = SalesTaxBook()
        book.add_filing_rule("CA", "quarterly", date(2026, 1, 1), due_month_offset=1,
                             due_day=None, roll_weekends=False, source_id="calendar-v1")
        book.add_filing_rule("CA", "quarterly", date(2026, 4, 1), due_month_offset=2,
                             due_day=15, roll_weekends=False, source_id="calendar-v2")

        self.assertEqual(book.filing_due_date("CA", "2026-Q1"), date(2026, 4, 30))
        self.assertEqual(book.filing_due_date("CA", "2026-Q2"), date(2026, 8, 15))

    def test_filing_rejects_inconsistent_configured_due_date(self):
        book = SalesTaxBook()
        book.add_filing_rule("TX", "monthly", date(2026, 1, 1), due_month_offset=1,
                             due_day=20, roll_weekends=False, source_id="calendar-source")
        with self.assertRaises(TaxRuleError):
            book.record_filing("TX", "2026-01", "10.00", "0.00", date(2026, 2, 20),
                               "return-1", due_on=date(2026, 2, 19))
        filing = book.record_filing("TX", "2026-01", "10.00", "0.00", date(2026, 2, 20),
                                    "return-1")
        self.assertEqual(filing.due_on, date(2026, 2, 20))
        self.assertEqual(filing.due_source_id, "calendar-source")

    def test_filing_rule_rejects_unsupported_periods_invalid_rollover_and_duplicate_sources(self):
        book = SalesTaxBook()
        book.add_filing_rule("TX", "monthly", date(2026, 1, 1), due_month_offset=1,
                             due_day=20, roll_weekends=False, source_id="calendar-source")
        with self.assertRaises(TaxRuleError):
            book.filing_due_date("TX", "2026-Q1")
        with self.assertRaises(TaxRuleError):
            book.add_filing_rule("CA", "monthly", date(2026, 1, 1), due_month_offset=1,
                                 due_day=20, roll_weekends=False, source_id="calendar-source")
        with self.assertRaises(TaxRuleError):
            book.add_filing_rule("TX", "monthly", date(2026, 1, 1), due_month_offset=1,
                                 due_day=20, roll_weekends=False, source_id="duplicate-date")
        with self.assertRaises(TaxRuleError):
            book.filing_due_date("TX", "2026-13")

    def test_sourced_calendar_closures_roll_due_dates_and_enter_filing_provenance(self):
        book = SalesTaxBook()
        book.add_filing_rule("TX", "monthly", date(2026, 1, 1), due_month_offset=1,
                             due_day=25, roll_weekends=True, source_id="calendar-source")
        book.add_calendar_closure("TX", date(2026, 5, 25), "holiday-source")
        book.add_filing_rule("CA", "monthly", date(2026, 1, 1), due_month_offset=1,
                             due_day=20, roll_weekends=True, source_id="ca-calendar-source")
        book.add_calendar_closure("CA", date(2026, 9, 21), "second-holiday-source")

        self.assertEqual(book.filing_due_date("TX", "2026-04"), date(2026, 5, 26))
        self.assertEqual(book.filing_due_date("CA", "2026-08"), date(2026, 9, 22))
        package = json.loads(book.filing_package("TX", "2026-04")["content"])
        self.assertEqual(package["filing_calendar_closure_source_ids"], ["holiday-source"])
        filing = book.record_filing("TX", "2026-04", "10.00", "10.00",
                                    date(2026, 5, 26), "filing-source")
        self.assertEqual(filing.due_adjustment_source_ids, ("holiday-source",))
        with self.assertRaises(TaxRuleError):
            book.add_calendar_closure("TX", date(2026, 5, 25), "different-source")
        with self.assertRaises(TaxRuleError):
            book.add_calendar_closure("CA", date(2026, 5, 26), "holiday-source")

    def test_calendar_closure_cannot_rewrite_an_already_recorded_filing_deadline(self):
        book = SalesTaxBook()
        book.add_filing_rule("TX", "monthly", date(2026, 1, 1), due_month_offset=1,
                             due_day=25, roll_weekends=True, source_id="calendar-source")
        book.record_filing("TX", "2026-04", "10.00", "10.00",
                           date(2026, 5, 25), "filing-source")

        with self.assertRaises(TaxRuleError):
            book.add_calendar_closure("TX", date(2026, 5, 25), "holiday-source")

        self.assertEqual(book.filing_due_date("TX", "2026-04"), date(2026, 5, 25))

    def test_filing_package_is_source_hashed_reviewable_and_records_approved_receipts(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rule-source")
        result = book.calculate("TX", "100.00", date(2026, 12, 2))
        book.record_activity("sale-1", "2026-12", result, "invoice-1")
        package = book.filing_package("TX", "2026-12")
        decoded = json.loads(package["content"])
        self.assertEqual(decoded["summary"]["total_tax_due"], "8.25")
        self.assertEqual(decoded["activities"][0]["source_id"], "invoice-1")
        self.assertEqual(len(package["sha256"]), 64)
        self.assertEqual(book.filing_package("TX", "2026-12"), package)
        with self.assertRaises(TaxRuleError):
            book.record_filing_receipt(package, action="submitted", receipt_id="receipt-1",
                                       actor="user", occurred_on=date(2027, 1, 1), approved=False)
        with self.assertRaisesRegex(TaxRuleError, "reviewer must approve"):
            book.record_filing_receipt(package, action="submitted", receipt_id="receipt-1",
                                       actor="user", occurred_on=date(2027, 1, 1), approved=True)
        book.prepare_filing_for_review(package, review_id="prep-" + package["sha256"][:8], preparer="preparer", occurred_on=date(2026, 12, 31))
        book.review_filing_package(package, review_id="review-" + package["sha256"][:8], reviewer="reviewer", decision="approved", occurred_on=date(2026, 12, 31))
        submitted = book.record_filing_receipt(
            package, action="submitted", receipt_id="receipt-1", actor="user",
            occurred_on=date(2027, 1, 1), approved=True, external_reference="state-ack-1")
        paid = book.record_filing_receipt(
            package, action="payment", receipt_id="payment-1", actor="user",
            occurred_on=date(2027, 1, 2), approved=True, amount="8.25",
            external_reference="bank-confirmation-1")
        self.assertEqual(submitted["status"], "submitted")
        self.assertEqual(paid["status"], "paid")
        self.assertIs(book.record_filing_receipt(
            package, action="payment", receipt_id="payment-1", actor="user",
            occurred_on=date(2027, 1, 2), approved=True, amount="8.25",
            external_reference="bank-confirmation-1"), paid)
        self.assertIs(book.record_filing_receipt(
            package, action="submitted", receipt_id="receipt-1", actor="user",
            occurred_on=date(2027, 1, 1), approved=True,
            external_reference="state-ack-1"), submitted)
        self.assertEqual(len(book.filing_receipts), 2)

    def test_filing_receipts_reject_stale_package_duplicate_identity_and_unsubmitted_payment(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rule-source")
        book.record_activity("sale-1", "2026-12", book.calculate("TX", "100.00", date(2026, 12, 2)), "invoice-1")
        package = book.filing_package("TX", "2026-12")
        with self.assertRaises(TaxRuleError):
            book.record_filing_receipt(package, action="payment", receipt_id="p1", actor="user",
                                       occurred_on=date(2027, 1, 1), approved=True, amount="1.00")
        book.prepare_filing_for_review(package, review_id="prep-" + package["sha256"][:8], preparer="preparer", occurred_on=date(2026, 12, 31))
        book.review_filing_package(package, review_id="review-" + package["sha256"][:8], reviewer="reviewer", decision="approved", occurred_on=date(2026, 12, 31))
        book.record_filing_receipt(package, action="submitted", receipt_id="s1", actor="user",
                                   occurred_on=date(2027, 1, 1), approved=True)
        with self.assertRaises(TaxRuleError):
            book.record_filing_receipt(package, action="payment", receipt_id="p2", actor="user",
                                       occurred_on=date(2027, 1, 2), approved=True, amount="8.26")
        with self.assertRaises(TaxRuleError):
            book.record_filing_receipt(package, action="payment", receipt_id="s1", actor="user",
                                       occurred_on=date(2027, 1, 2), approved=True, amount="1.00")
        book.record_activity("sale-2", "2026-12", book.calculate("TX", "1.00", date(2026, 12, 3)), "invoice-2")
        with self.assertRaises(TaxRuleError):
            book.record_filing_receipt(package, action="submitted", receipt_id="s2", actor="user",
                                       occurred_on=date(2027, 1, 3), approved=True)

    def test_source_linked_period_summary_separates_marketplace_sales_and_use_tax(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1), "rule-source")
        taxable = book.calculate("TX", "100.00", date(2026, 12, 1))
        exempt = book.calculate("TX", "30.00", date(2026, 12, 2), exemption_reason="resale")
        marketplace = book.calculate("TX", "200.00", date(2026, 12, 3))
        use = book.calculate("TX", "40.00", date(2026, 12, 4), tax_type="use")
        book.record_activity("sale-1", "2026-12", taxable, "invoice-1")
        book.record_activity("sale-2", "2026-12", exempt, "invoice-2")
        book.record_activity("sale-3", "2026-12", marketplace, "marketplace-order", marketplace=True)
        book.record_activity("use-1", "2026-12", use, "use-purchase")
        report = book.filing_summary("TX", "2026-12")
        self.assertEqual(report["taxable_sales"], "300.00")
        self.assertEqual(report["exempt_sales"], "30.00")
        self.assertEqual(report["marketplace_taxable_sales"], "200.00")
        self.assertEqual(report["sales_tax_due"], "8.25")
        self.assertEqual(report["marketplace_tax_assessed"], "16.50")
        self.assertEqual(report["use_tax_base"], "40.00")
        self.assertEqual(report["use_tax_due"], "3.30")
        self.assertEqual(report["total_tax_due"], "11.55")
        self.assertEqual(report["source_ids"], ("invoice-1", "invoice-2", "marketplace-order",
                                                  "rule-source", "use-purchase"))
        self.assertIsInstance(report, MappingProxyType)
        with self.assertRaises(TypeError):
            report["total_tax_due"] = "0"

    def test_sales_tax_activity_is_immutable_and_requires_unique_source_identity(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rule", "8.25", date(2026, 1, 1))
        result = book.calculate("TX", "10.00", date(2026, 1, 2))
        activity = book.record_activity("activity-1", "2026-01", result, "invoice-1")
        self.assertEqual(activity.source_id, "invoice-1")
        with self.assertRaises(TaxRuleError):
            book.record_activity("activity-2", "2026-01", result, "invoice-1")
        with self.assertRaises(TaxRuleError):
            book.record_activity("activity-1", "2026-01", result, "invoice-2")
        with self.assertRaises(TaxRuleError):
            book.record_activity("activity-3", "2026-01", result, "invoice-3", marketplace=1)
        with self.assertRaises(TaxRuleError):
            book.record_activity("activity-3", "2026-02", result, "invoice-3")

    def test_period_activity_rejects_result_using_a_superseded_effective_rule(self):
        book = SalesTaxBook()
        old = book.add_rule("TX", "old", "8.00", date(2026, 1, 1), "rule-old")
        book.add_rule("TX", "new", "9.00", date(2026, 12, 1), "rule-new")
        old_result = book.calculate("TX", "100.00", date(2026, 11, 30))
        forged = replace(old_result, calculated_on=date(2026, 12, 1))
        self.assertEqual(old.rule_id, "TX:old")
        with self.assertRaises(TaxRuleError):
            book.record_activity("sale-1", "2026-12", forged, "invoice-1")

    def test_calculates_tax_from_effective_rule_and_rounds_to_cents(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "08.250", date(2026, 1, 1))
        result = book.calculate("TX", "100.00", date(2026, 12, 1))
        self.assertEqual(result.tax, "8.25")
        self.assertEqual(result.rule_id, "TX:2026-01")
        self.assertEqual(book.rules[0].rate_percent, "8.250")
        self.assertEqual(book.rules[0].rule_id, "TX:2026-01")

    def test_sales_and_use_tax_type_is_retained(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1))
        result = book.calculate("TX", "100.00", date(2026, 12, 1), tax_type="use")
        self.assertEqual(result.tax_type, "use")

    def test_exemption_requires_reason_and_produces_zero_tax(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1))
        result = book.calculate("TX", "100.00", date(2026, 12, 1), exemption_reason="resale certificate")
        self.assertEqual(result.tax, "0.00")

    def test_missing_or_future_rule_fails_closed(self):
        book = SalesTaxBook()
        with self.assertRaises(TaxRuleError):
            book.calculate("TX", "100.00", date(2026, 1, 1))

    def test_required_nexus_fails_closed_until_explicitly_evidenced(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1))
        with self.assertRaises(TaxRuleError):
            book.calculate("TX", "100.00", date(2026, 12, 1), require_nexus=True)
        book.add_nexus("TX", date(2026, 1, 1), "nexus-evidence-1")
        result = book.calculate("TX", "100.00", date(2026, 12, 1), require_nexus=True)
        self.assertEqual(result.tax, "8.25")
        self.assertEqual(book.nexus[0].source_id, "nexus-evidence-1")

    def test_nexus_requirement_requires_an_explicit_boolean(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1))
        for require_nexus in (1, 0, "yes", None):
            with self.subTest(require_nexus=require_nexus), self.assertRaises(TaxRuleError):
                book.calculate("TX", "100.00", date(2026, 12, 1),
                               require_nexus=require_nexus)

    def test_filing_history_retains_period_liability_payment_and_source(self):
        book = SalesTaxBook()
        filing = book.record_filing("TX", "2026-Q4", "100.00", "100.00",
                                    date(2027, 1, 31), "return-1")
        self.assertEqual(filing.status, "paid")
        self.assertEqual(book.filings, (filing,))
        with self.assertRaises(TaxRuleError):
            book.record_filing("TX", "2026-Q4", "100.00", "100.00",
                               date(2027, 1, 31), "return-1")

    def test_location_sales_report_reconciles_sales_tax_and_drills_to_sources(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        north = book.calculate("TX", "100.00", date(2026, 6, 1))
        exempt = book.calculate("TX", "20.00", date(2026, 6, 2),
                                exemption_reason="documented exemption")
        marketplace = book.calculate("TX", "50.00", date(2026, 6, 3))
        book.record_activity("north-sale", "2026-06", north, "invoice-north",
                             location_id="north")
        book.record_activity("south-exempt", "2026-06", exempt, "invoice-south-exempt",
                             location_id="south")
        book.record_activity("south-marketplace", "2026-06", marketplace,
                             "marketplace-south", marketplace=True, location_id="south")
        report = book.location_sales_report("TX", "2026-06")
        self.assertTrue(report["assignment_complete"])
        self.assertEqual(report["total_sales"], "170.00")
        self.assertEqual(report["taxable_sales"], "150.00")
        self.assertEqual(report["estimated_sales_tax"], "8.25")
        self.assertEqual(report["marketplace_tax_assessed"], "4.13")
        self.assertEqual(report["locations"]["north"]["taxable_sales"], "100.00")
        self.assertEqual(report["locations"]["south"]["exempt_sales"], "20.00")
        self.assertEqual(report["locations"]["south"]["marketplace_tax_assessed"], "4.13")
        self.assertEqual(report["locations"]["north"]["source_ids"],
                         ("invoice-north", "rate-source"))
        package = json.loads(book.filing_package("TX", "2026-06")["content"])
        self.assertTrue(package["location_sales"]["assignment_complete"])
        self.assertEqual(package["location_sales"]["locations"]["south"]["taxable_sales"],
                         "50.00")

    def test_sales_tax_package_export_is_deterministic_hashed_and_marks_missing_locations(self):
        import hashlib
        import zipfile
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        located = book.calculate("TX", "100.00", date(2026, 6, 1))
        missing = book.calculate("TX", "25.00", date(2026, 6, 2))
        book.record_activity("located", "2026-06", located, "invoice-located",
                             location_id="north")
        book.record_activity("unassigned", "2026-06", missing, "invoice-unassigned")
        package = book.filing_package("TX", "2026-06")
        with TemporaryDirectory() as folder:
            first_path = Path(folder) / "tax-first.zip"
            second_path = Path(folder) / "tax-second.zip"
            first = book.export_filing_package(package, first_path)
            second = book.export_filing_package(package, second_path)
            self.assertEqual(first["sha256"], second["sha256"])
            self.assertEqual(first["package_sha256"], package["sha256"])
            with zipfile.ZipFile(first_path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                coverage = json.loads(archive.read("location-coverage.json"))
                location_csv = archive.read("location-sales.csv").decode("utf-8")
                activities = archive.read("activities.csv")
            self.assertEqual(manifest["package_sha256"], package["sha256"])
            self.assertEqual(hashlib.sha256(activities).hexdigest(),
                             manifest["files"]["activities.csv"])
            self.assertFalse(coverage["assignment_complete"])
            self.assertEqual(coverage["missing_location_activities"],
                             [["unassigned", "invoice-unassigned"]])
            self.assertIn("north,100.00", location_csv)
            with self.assertRaisesRegex(TaxRuleError, "already exists"):
                book.export_filing_package(package, first_path)
            changed = book.calculate("TX", "5.00", date(2026, 6, 3))
            book.record_activity("new-sale", "2026-06", changed, "invoice-new",
                                 location_id="north")
            with self.assertRaisesRegex(TaxRuleError, "stale"):
                book.export_filing_package(package, Path(folder) / "stale.zip")

    def test_signed_tax_activity_reopens_with_location_and_source_lineage(self):
        from aera.sales_tax import SQLiteSalesTaxActivityStore
        with TemporaryDirectory() as folder:
            store = SQLiteSalesTaxActivityStore(Path(folder) / "tax.sqlite")
            book = SalesTaxBook(activity_store=store, book_id="company-1", create=True)
            book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
            sale = book.calculate("TX", "100.00", date(2026, 6, 1))
            book.record_activity("sale", "2026-06", sale, "sale-source", location_id="north")
            stale = SalesTaxBook.open(store, "company-1")
            return_event = {
                "activity_id": "return", "period": "2026-07",
                "occurred_on": date(2026, 7, 1), "original_source_id": "sale-source",
                "source_id": "return-source", "taxable_amount": "25.00", "tax": "2.06",
            }
            book.record_return_activities_batch((return_event,))
            with self.assertRaises(TaxRuleError):
                stale.record_return_activities_batch(({**return_event,
                    "activity_id": "stale-return", "source_id": "stale-source"},))
            self.assertEqual(tuple(row.activity_id for row in stale.activities), ("sale",))
            reopened = SalesTaxBook.open(store, "company-1")
            self.assertTrue(reopened.has_durable_activity_history)
            self.assertEqual(reopened.filing_summary("TX", "2026-06")["taxable_sales"], "100.00")
            self.assertEqual(reopened.location_sales_report("TX", "2026-06")[
                "locations"]["north"]["source_ids"], ("rate-source", "sale-source"))
            self.assertEqual(reopened.activities[0].location_id, "north")
            self.assertEqual(reopened.filing_summary("TX", "2026-07")["total_tax_due"], "-2.06")
            self.assertEqual(reopened.location_sales_report("TX", "2026-07")[
                "locations"]["north"]["total_sales"], "-25.00")

    def test_durable_sales_tax_configuration_filings_amendments_and_receipts_reopen(self):
        from aera.sales_tax import SQLiteSalesTaxActivityStore
        with TemporaryDirectory() as folder:
            store = SQLiteSalesTaxActivityStore(Path(folder) / "tax.sqlite")
            book = SalesTaxBook.open(store, "company-tax", create=True)
            book.add_rule("TX", "2026-rate", "8.25", date(2026, 1, 1), "rate-source")
            book.add_nexus("TX", date(2026, 1, 1), "nexus-source")
            book.add_filing_rule(
                "TX", "monthly", date(2026, 1, 1), due_month_offset=1,
                due_day=20, roll_weekends=True, source_id="filing-calendar-source")
            book.add_calendar_closure("TX", date(2026, 2, 20), "closure-source")
            book.add_tax_code("goods", "TX", "sales", taxable=True,
                              effective_on=date(2026, 1, 1), source_id="code-source")
            book.add_exemption_certificate(
                "resale-1", "customer-1", "TX", date(2026, 1, 1), date(2026, 12, 31),
                tax_code_ids=("goods",), reason="resale", source_id="certificate-source")
            book.assign_item_tax_code("item-1", "goods", date(2026, 1, 1),
                                      source_id="assignment-source")
            result = book.calculate_item_tax("item-1", "100.00", date(2026, 1, 15))
            book.record_activity("sale-1", "2026-01", result, "sale-source",
                                 location_id="shop-1")
            due_on = book.filing_due_date("TX", "2026-01")
            self.assertEqual(due_on, date(2026, 2, 23))
            book.record_filing("TX", "2026-01", "8.25", "8.25", due_on,
                               "filing-original-source", due_on=due_on)
            book.amend_filing("TX", "2026-01", "8.25", "8.25", due_on,
                              "filing-amendment-source",
                              corrects_source_id="filing-original-source", due_on=due_on)
            package = book.filing_package("TX", "2026-01")
            book.prepare_filing_for_review(package, review_id="prep-" + package["sha256"][:8], preparer="preparer", occurred_on=date(2026, 12, 31))
            book.review_filing_package(package, review_id="review-" + package["sha256"][:8], reviewer="reviewer", decision="approved", occurred_on=date(2026, 12, 31))
            book.record_filing_receipt(
                package, action="submitted", receipt_id="submission-receipt",
                actor="tax-reviewer", occurred_on=date(2026, 2, 23), approved=True)
            book.record_filing_receipt(
                package, action="payment", receipt_id="payment-receipt",
                actor="tax-reviewer", occurred_on=date(2026, 2, 23),
                approved=True, amount="8.25", external_reference="ACH-123")

            reopened = SalesTaxBook.open(store, "company-tax")
            self.assertEqual(reopened.rules, book.rules)
            self.assertEqual(reopened.nexus, book.nexus)
            self.assertEqual(reopened.filing_rules, book.filing_rules)
            self.assertEqual(reopened.calendar_closures, book.calendar_closures)
            self.assertEqual(reopened.tax_codes, book.tax_codes)
            self.assertEqual(reopened.exemption_certificates, book.exemption_certificates)
            self.assertEqual(reopened.item_tax_code_assignments,
                             book.item_tax_code_assignments)
            self.assertEqual(reopened.filing_history("TX", "2026-01"),
                             book.filing_history("TX", "2026-01"))
            self.assertEqual(tuple(item["receipt_id"] for item in reopened.filing_receipts),
                             ("payment-receipt", "submission-receipt"))
            self.assertEqual(reopened.calculate_item_tax(
                "item-1", "100.00", date(2026, 1, 15)).tax, "8.25")
            self.assertEqual(reopened.filing_due_date("TX", "2026-01"), due_on)

    def test_stale_durable_tax_rule_writer_rolls_back_its_local_mutation(self):
        from aera.sales_tax import SQLiteSalesTaxActivityStore
        with TemporaryDirectory() as folder:
            store = SQLiteSalesTaxActivityStore(Path(folder) / "tax.sqlite")
            current = SalesTaxBook.open(store, "company-tax", create=True)
            current.add_rule("TX", "initial", "8.25", date(2026, 1, 1), "initial-source")
            stale = SalesTaxBook.open(store, "company-tax")
            current.add_nexus("TX", date(2026, 1, 1), "nexus-source")
            with self.assertRaisesRegex(TaxRuleError, "changed; reload"):
                stale.add_rule("TX", "stale", "7.00", date(2026, 2, 1), "stale-source")
            self.assertEqual(tuple(rule.rule_id for rule in stale.rules), ("TX:initial",))
            self.assertEqual(stale.nexus, ())
            reopened = SalesTaxBook.open(store, "company-tax")
            self.assertEqual(tuple(rule.rule_id for rule in reopened.rules), ("TX:initial",))
            self.assertEqual(tuple(item.source_id for item in reopened.nexus), ("nexus-source",))

    def test_legacy_activity_snapshot_upgrades_without_inventing_missing_rules(self):
        from aera.sales_tax import SQLiteSalesTaxActivityStore
        with TemporaryDirectory() as folder:
            store = SQLiteSalesTaxActivityStore(Path(folder) / "tax.sqlite")
            source = SalesTaxBook()
            source.add_rule("TX", "old-rate", "8.25", date(2026, 1, 1), "old-rate-source")
            result = source.calculate("TX", "100.00", date(2026, 1, 15))
            source.record_activity("legacy-sale", "2026-01", result, "legacy-sale-source")
            legacy_activity = source.activities[0]
            store.save("legacy-book", 0, {"activities": [{
                name: getattr(legacy_activity, name)
                for name in legacy_activity.__dataclass_fields__}]})

            reopened = SalesTaxBook.open(store, "legacy-book")
            self.assertEqual(reopened.activities, (legacy_activity,))
            self.assertEqual(reopened.rules, ())
            reopened.add_nexus("TX", date(2026, 1, 1), "new-nexus-source")
            upgraded = SalesTaxBook.open(store, "legacy-book")
            self.assertEqual(upgraded.activities, (legacy_activity,))
            self.assertEqual(upgraded.rules, ())
            self.assertEqual(upgraded.filing_summary("TX", "2026-01")["taxable_sales"],
                             "100.00")

    def test_location_sales_report_flags_unassigned_sales_and_partial_totals(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        located = book.calculate("TX", "100.00", date(2026, 6, 1))
        unassigned = book.calculate("TX", "25.00", date(2026, 6, 2))
        book.record_activity("located", "2026-06", located, "invoice-located",
                             location_id="shop-1")
        book.record_activity("unassigned", "2026-06", unassigned, "invoice-unassigned")
        report = book.location_sales_report("TX", "2026-06")
        self.assertFalse(report["assignment_complete"])
        self.assertEqual(report["missing_location_activities"],
                         (("unassigned", "invoice-unassigned"),))
        self.assertEqual(report["locations"]["shop-1"]["total_sales"], "100.00")
        package = json.loads(book.filing_package("TX", "2026-06")["content"])
        self.assertFalse(package["location_sales"]["assignment_complete"])

    def test_jurisdiction_is_normalized_across_calculation_and_filing(self):
        book = SalesTaxBook()
        book.add_rule(" TX ", "2026-01", "8.25", date(2026, 1, 1))
        result = book.calculate(" TX ", "100.00", date(2026, 12, 1))
        self.assertEqual(result.jurisdiction, "TX")
        filing = book.record_filing(" TX ", " 2026-Q4 ", "1.00", "0.00", date(2027, 1, 31), "return-1")
        self.assertEqual(filing.jurisdiction, "TX")
        with self.assertRaises(TaxRuleError):
            book.record_filing("TX", "2026-Q4", "1.00", "0.00", date(2027, 1, 31), "return-2")

    def test_duplicate_rule_identity_is_rejected(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1))
        with self.assertRaises(TaxRuleError):
            book.add_rule(" TX ", " 2026-01 ", "8.50", date(2026, 2, 1))

    def test_effective_date_and_source_identity_are_unique(self):
        book = SalesTaxBook()
        book.add_rule("TX", "rule-1", "8.25", date(2026, 1, 1))
        with self.assertRaises(TaxRuleError):
            book.add_rule("TX", "rule-2", "8.50", date(2026, 1, 1))
        book.add_nexus("TX", date(2026, 1, 1), "source-1")
        with self.assertRaises(TaxRuleError):
            book.record_filing("TX", "2026-Q4", "1.00", "0.00", date(2027, 1, 31), "source-1")

    def test_nexus_effective_date_is_unique_per_jurisdiction(self):
        book = SalesTaxBook()
        book.add_nexus("TX", date(2026, 1, 1), "nexus-1")
        with self.assertRaises(TaxRuleError):
            book.add_nexus(" TX ", date(2026, 1, 1), "nexus-2")

    def test_tax_rule_can_retain_unique_source_evidence(self):
        book = SalesTaxBook()
        rule = book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1), "rule-source-1")
        self.assertEqual(rule.source_id, "rule-source-1")
        with self.assertRaises(TaxRuleError):
            book.add_rule("CA", "2026-01", "8.25", date(2026, 1, 1), "rule-source-1")

    def test_calculation_retains_the_effective_rule_source_evidence(self):
        book = SalesTaxBook()
        book.add_rule("TX", "2026-01", "8.25", date(2026, 1, 1), "rule-source-1")
        result = book.calculate("TX", "100.00", date(2026, 12, 1))
        self.assertEqual(result.source_id, "rule-source-1")

    def test_filing_amendment_preserves_original_and_links_correction(self):
        book = SalesTaxBook()
        original = book.record_filing("TX", "2026-Q4", "100.00", "0.00",
                                      date(2027, 1, 31), "return-1")
        amended = book.amend_filing("TX", "2026-Q4", "110.00", "110.00",
                                    date(2027, 2, 15), "return-2",
                                    corrects_source_id=" return-1 ")
        self.assertEqual(amended.status, "paid")
        self.assertEqual(amended.corrects_source_id, "return-1")
        self.assertEqual(book.filings, (amended,))
        self.assertEqual(book.filing_history("TX", "2026-Q4"), (original, amended))

    def test_filing_batch_is_atomic(self):
        book = SalesTaxBook()
        with self.assertRaises(TaxRuleError):
            book.record_filing_batch((
                {"jurisdiction": "TX", "period": "2026-Q4", "liability": "100.00",
                 "payment": "100.00", "filed_on": date(2027, 1, 31), "source_id": "return-1"},
                {"jurisdiction": "CA", "period": "2026-Q4", "liability": "bad",
                 "payment": "0.00", "filed_on": date(2027, 1, 31), "source_id": "return-2"},
            ))
        self.assertEqual(book.filings, ())

    def test_filing_batch_returns_recorded_filings(self):
        book = SalesTaxBook()
        filings = book.record_filing_batch((
            {"jurisdiction": "TX", "period": "2026-Q4", "liability": "100.00",
             "payment": "100.00", "filed_on": date(2027, 1, 31), "source_id": "return-1"},))
        self.assertEqual(filings[0].status, "paid")


if __name__ == "__main__":
    unittest.main()
