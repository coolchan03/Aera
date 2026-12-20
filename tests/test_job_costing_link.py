"""Job costing links to stored costs and inventory issue results."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import job_store
from aera.company import CompanyService
from aera.job_costing import JobCostError, add_material_issue, issue_material, ledger_from_costs
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


class JobCostLinkTests(unittest.TestCase):
    def test_ledger_from_cost_records_and_tuples_skips_other_jobs(self):
        costs = [
            {"job_id": "J1", "category": "Labor", "amount": D("120.25")},
            ("J1", "Materials", D("37.50")),
            ("J2", "Labor", D("999.00")),
        ]
        ledger = ledger_from_costs(costs, job_id="J1")
        self.assertEqual(ledger.job_total("J1"), D("157.75"))
        self.assertEqual(ledger.by_category("J1"), {"Labor": D("120.25"), "Materials": D("37.50")})
        with self.assertRaises(JobCostError):
            ledger_from_costs([("J1", "Labor", "not-money")])
        with self.assertRaises(JobCostError):
            ledger_from_costs([("J1", "Labor")])

    def test_material_issue_cost_links_to_a_job_with_its_method_label(self):
        issue = issue_material(((D("10"), D("2.00")), (D("10"), D("3.00"))), D("15"), "fifo")
        self.assertEqual(issue.cost, D("35.00"))
        ledger = add_material_issue(ledger_from_costs([]), "J1", issue)
        self.assertEqual(ledger.job_total("J1"), D("35.00"))
        self.assertEqual(ledger.by_category("J1"), {"Materials": D("35.00")})
        with self.assertRaises(JobCostError):
            add_material_issue(ledger, "J1", D("35.00"))

    def test_saved_job_costs_feed_job_store_ledger(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic Jobs")
        store = CompanyStore(path)
        job = job_store.add_job(store, {"name": "Synthetic job", "customer": "Synthetic Customer",
                                        "start_date": "2026-03-01", "contract_amount": "1000.00"})
        other = job_store.add_job(store, {"name": "Other job", "customer": "Synthetic Customer",
                                           "start_date": "2026-03-01", "contract_amount": "500.00"})
        job_store.add_cost(store, {"job_id": job["job_id"], "date": "2026-03-02",
                                   "category": "Materials", "amount": "125.50"})
        job_store.add_cost(store, {"job_id": other["job_id"], "date": "2026-03-02",
                                   "category": "Materials", "amount": "999.00"})
        ledger = job_store.job_ledger(store, job["job_id"])
        self.assertEqual(ledger.job_total(job["job_id"]), D("125.50"))
        with self.assertRaises(job_store.JobStoreError):
            job_store.job_ledger(store, "missing")


if __name__ == "__main__":
    unittest.main()
