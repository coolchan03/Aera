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
