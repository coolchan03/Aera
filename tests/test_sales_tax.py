import unittest
from datetime import date

from aera.sales_tax import SalesTaxBook, TaxRuleError


class SalesTaxTests(unittest.TestCase):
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
