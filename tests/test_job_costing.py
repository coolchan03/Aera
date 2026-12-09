import unittest
from datetime import date

from aera.job_costing import JobCostBook, JobCostingError
from aera.reports import SourcePosting


class JobCostingTests(unittest.TestCase):
    def test_job_summary_compares_estimates_to_source_linked_actuals_by_cost_code(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1200.00", "700.00", "estimate-1")
        postings = (
            SourcePosting("revenue", "INCOME", "-1000.00", date(2026, 2, 3), "invoice-1", "accrual",
                          dimensions={"project": "job-1"}),
            SourcePosting("materials", "EXPENSE", "250.00", date(2026, 2, 4), "bill-1", "accrual",
                          dimensions={"project": "job-1", "cost_code": "materials"}),
            SourcePosting("labor", "EXPENSE", "150.00", date(2026, 2, 5), "payroll-1", "accrual",
                          dimensions={"project": "job-1", "cost_code": "labor"}),
            SourcePosting("revenue", "INCOME", "-500.00", date(2026, 2, 4), "other-invoice", "accrual",
                          dimensions={"project": "job-2"}),
        )

        result = book.summarize("job-1", postings, basis="accrual",
                                period_start=date(2026, 2, 1), period_end=date(2026, 2, 28))

        self.assertEqual(result["estimated_revenue"], "1200.00")
        self.assertEqual(result["actual_revenue"], "1000.00")
        self.assertEqual(result["revenue_variance"], "-200.00")
        self.assertEqual(result["estimated_cost"], "700.00")
        self.assertEqual(result["actual_cost"], "400.00")
        self.assertEqual(result["cost_variance"], "300.00")
        self.assertEqual(result["actual_profit"], "600.00")
        self.assertEqual(result["cost_by_code"], {"labor": "150.00", "materials": "250.00"})
        self.assertEqual(result["source_ids"], ("bill-1", "invoice-1", "payroll-1"))

    def test_job_summary_rejects_duplicate_sources_for_the_job(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "100", "50", "estimate-1")
        row = SourcePosting("expense", "EXPENSE", "5", date(2026, 2, 1), "same-source", "accrual",
                            dimensions={"project": "job-1"})
        with self.assertRaises(JobCostingError):
            book.summarize("job-1", (row, row), basis="accrual",
                           period_start=date(2026, 2, 1), period_end=date(2026, 2, 28))

    def test_job_summary_uses_period_and_basis_and_rejects_mixed_basis(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "500.00", "300.00", "estimate-1")
        outside = SourcePosting("expense", "EXPENSE", "90.00", date(2026, 1, 31), "old-bill", "accrual",
                                dimensions={"project": "job-1", "cost_code": "materials"})
        unrelated = SourcePosting("expense", "EXPENSE", "90.00", date(2026, 2, 2), "other-bill", "accrual",
                                  dimensions={"project": "job-2", "cost_code": "materials"})
        inside = SourcePosting("expense", "EXPENSE", "40.00", date(2026, 2, 2), "bill-1", "accrual",
                               dimensions={"project": "job-1"})
        result = book.summarize("job-1", (outside, unrelated, inside), basis="accrual",
                                period_start=date(2026, 2, 1), period_end=date(2026, 2, 28))
        self.assertEqual(result["actual_cost"], "40.00")
        self.assertEqual(result["cost_by_code"], {"uncoded": "40.00"})
        self.assertEqual(result["source_ids"], ("bill-1",))

        mixed_basis = SourcePosting("revenue", "INCOME", "-10.00", date(2026, 2, 3), "cash-sale", "cash",
                                    dimensions={"project": "job-1"})
        with self.assertRaises(JobCostingError):
            book.summarize("job-1", (inside, mixed_basis), basis="accrual",
                           period_start=date(2026, 2, 1), period_end=date(2026, 2, 28))
    def test_job_summary_rejects_unsupported_basis(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "100", "50", "estimate-1")
        with self.assertRaises(JobCostingError):
            book.summarize("job-1", (), basis=[], period_start=date(2026, 2, 1),
                           period_end=date(2026, 2, 28))
    def test_open_purchase_commitments_extend_projected_cost_without_double_counting_billed_amounts(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000.00", "600.00", "estimate-1")
        book.record_commitment("po-1", "job-1", "materials", "300.00", "po-source-1",
                               committed_on=date(2026, 2, 1))
        book.apply_commitment("po-1", "120.00", "bill-source-1", billed_on=date(2026, 2, 8))
        posting = SourcePosting("materials", "EXPENSE", "120.00", date(2026, 2, 8), "bill-posting-1", "accrual",
                                dimensions={"project": "job-1", "cost_code": "materials"})

        result = book.summarize("job-1", (posting,), basis="accrual",
                                period_start=date(2026, 2, 1), period_end=date(2026, 2, 28))

        self.assertEqual(result["actual_cost"], "120.00")
        self.assertEqual(result["open_commitment_total"], "180.00")
        self.assertEqual(result["projected_cost"], "300.00")
        self.assertEqual(result["projected_cost_variance"], "300.00")
        self.assertEqual(result["open_commitments_by_code"], {"materials": "180.00"})
        self.assertEqual(result["commitment_source_ids"], ("bill-source-1", "po-source-1"))

    def test_commitment_billing_is_idempotent_and_cannot_exceed_the_order(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000", "600", "estimate-1")
        book.record_commitment("po-1", "job-1", "labor", "100", "po-source-1",
                               committed_on=date(2026, 2, 1))
        self.assertEqual(book.apply_commitment("po-1", "40", "bill-1",
                                               billed_on=date(2026, 2, 2)), "60")
        self.assertEqual(book.apply_commitment("po-1", "40", "bill-1",
                                               billed_on=date(2026, 2, 2)), "60")
        with self.assertRaises(JobCostingError):
            book.apply_commitment("po-1", "61", "bill-2", billed_on=date(2026, 2, 3))

    def test_commitment_summary_is_as_of_the_report_period_end(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000", "600", "estimate-1")
        book.record_commitment("po-1", "job-1", "materials", "100", "po-source-1",
                               committed_on=date(2026, 2, 1))
        book.apply_commitment("po-1", "40", "bill-1", billed_on=date(2026, 3, 2))
        result = book.summarize("job-1", (), basis="accrual", period_start=date(2026, 2, 1),
                                period_end=date(2026, 2, 28))
        self.assertEqual(result["open_commitment_total"], "100")
        self.assertEqual(result["commitment_source_ids"], ("po-source-1",))
    def test_job_summary_compares_actual_cost_to_reviewed_cost_code_budgets(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1200.00", "700.00", "estimate-1")
        book.record_cost_budget("job-1", "materials", "400.00", "budget-materials")
        book.record_cost_budget("job-1", "labor", "250.00", "budget-labor")
        postings = (
            SourcePosting("materials", "EXPENSE", "450.00", date(2026, 2, 3), "materials-bill", "accrual",
                          dimensions={"project": "job-1", "cost_code": "materials"}),
            SourcePosting("labor", "EXPENSE", "150.00", date(2026, 2, 4), "labor-payroll", "accrual",
                          dimensions={"project": "job-1", "cost_code": "labor"}),
        )
        result = book.summarize("job-1", postings, basis="accrual",
                                period_start=date(2026, 2, 1), period_end=date(2026, 2, 28))
        self.assertEqual(result["estimated_cost_by_code"], {
            "labor": "250.00", "materials": "400.00", "uncoded": "50.00"})
        self.assertEqual(result["cost_variance_by_code"], {
            "labor": "100.00", "materials": "-50.00", "uncoded": "50.00"})
        self.assertEqual(result["budget_source_ids"], ("budget-labor", "budget-materials"))

    def test_cost_code_budgets_cannot_exceed_the_job_estimate_or_reuse_sources(self):
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000", "100", "estimate-1")
        book.record_cost_budget("job-1", "materials", "80", "budget-1")
        with self.assertRaises(JobCostingError):
            book.record_cost_budget("job-1", "labor", "21", "budget-2")
        with self.assertRaises(JobCostingError):
            book.record_cost_budget("job-1", "labor", "10", "budget-1")
    def test_purchase_order_record_can_create_a_job_commitment(self):
        from aera.ar_ap import ArApBook

        ap = ArApBook()
        order = ap.add_document("purchase_order", "PO-1", "vendor-1", "250.00",
                                source_id="po-source-1", project_id="job-1",
                                cost_code="materials")
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000", "600", "estimate-1")
        book.record_purchase_order(ap, order.document_id, committed_on=date(2026, 2, 1))

        summary = book.summarize("job-1", (), basis="accrual", period_start=date(2026, 2, 1),
                                 period_end=date(2026, 2, 28))
        self.assertEqual(summary["open_commitment_total"], "250.00")
        self.assertEqual(summary["open_commitments_by_code"], {"materials": "250.00"})
        self.assertEqual(summary["commitment_source_ids"], ("po-source-1",))

    def test_job_purchase_order_link_rejects_unassigned_or_nonpurchase_documents(self):
        from aera.ar_ap import ArApBook

        ap = ArApBook()
        ap.add_document("purchase_order", "PO-1", "vendor-1", "250.00", source_id="po-source-1")
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000", "600", "estimate-1")
        with self.assertRaises(JobCostingError):
            book.record_purchase_order(ap, "PO-1", committed_on=date(2026, 2, 1))
    def test_vendor_bill_document_partially_reduces_linked_purchase_order_commitment(self):
        from aera.ar_ap import ArApBook

        ap = ArApBook()
        ap.add_document("purchase_order", "PO-1", "vendor-1", "250.00",
                        source_id="po-source-1", project_id="job-1", cost_code="materials")
        ap.add_document("bill", "BILL-1", "vendor-1", "100.00",
                        source_id="bill-source-1", project_id="job-1", cost_code="materials")
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000", "600", "estimate-1")
        book.record_purchase_order(ap, "PO-1", committed_on=date(2026, 2, 1))
        self.assertEqual(book.record_bill_against_purchase_order(
            ap, "BILL-1", "PO-1", billed_on=date(2026, 2, 4)), "150.00")
        self.assertEqual(book.record_bill_against_purchase_order(
            ap, "BILL-1", "PO-1", billed_on=date(2026, 2, 4)), "150.00")

        summary = book.summarize("job-1", (), basis="accrual", period_start=date(2026, 2, 1),
                                 period_end=date(2026, 2, 28))
        self.assertEqual(summary["open_commitment_total"], "150.00")
        self.assertEqual(summary["commitment_source_ids"], ("bill-source-1", "po-source-1"))

    def test_bill_cannot_reduce_commitment_for_a_different_job_or_cost_code(self):
        from aera.ar_ap import ArApBook

        ap = ArApBook()
        ap.add_document("purchase_order", "PO-1", "vendor-1", "250.00",
                        source_id="po-source-1", project_id="job-1", cost_code="materials")
        ap.add_document("bill", "BILL-1", "vendor-1", "100.00",
                        source_id="bill-source-1", project_id="job-1", cost_code="labor")
        book = JobCostBook()
        book.define_job("job-1", "customer-1", "1000", "600", "estimate-1")
        book.record_purchase_order(ap, "PO-1", committed_on=date(2026, 2, 1))
        with self.assertRaises(JobCostingError):
            book.record_bill_against_purchase_order(ap, "BILL-1", "PO-1",
                                                    billed_on=date(2026, 2, 4))
