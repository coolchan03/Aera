"""Jobs and cost entries: records group jobs, exact decimals, summaries and removal rules."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import job_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.job_store import JobStoreError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def job_fields(**overrides):
    base = {"name": "Synthetic remodel", "customer": "Synthetic Customer", "status": "open",
            "start_date": "2026-02-01", "end_date": "", "contract_amount": "1000.00", "note": ""}
    base.update(overrides)
    return base


def cost_fields(job_id="synthetic-job", **overrides):
    base = {"job_id": job_id, "date": "2026-02-10", "category": "Materials", "amount": "125.50",
            "description": "Synthetic lumber", "billable": True, "invoiced": False}
    base.update(overrides)
    return base


class JobStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Jobs")
        self.store = CompanyStore(self.path)

    def test_job_validation_refusals(self):
        for bad in ({"name": ""}, {"name": "x" * 201}, {"status": "paused"}, {"start_date": "2026-13-01"},
                    {"end_date": "2026-01-31"}, {"contract_amount": "-1"}, {"contract_amount": "1.234"},
                    {"contract_amount": "abc"}, {"contract_amount": True}, {"note": "x" * 501}):
            with self.assertRaises(JobStoreError, msg=bad):
                job_store.make_job(job_fields(**bad))

    def test_cost_validation_refusals(self):
        for bad in ({"job_id": ""}, {"date": "bad"}, {"category": ""},
                    {"amount": "0"}, {"amount": "-5"}, {"amount": "1.234"}, {"amount": "abc"},
                    {"billable": "yes"}, {"invoiced": 1}):
            with self.assertRaises(JobStoreError, msg=bad):
                job_store.make_cost(cost_fields(**bad))
        fields = cost_fields("missing-job")
        job = job_store.add_job(self.store, job_fields())
        fields["job_id"] = "missing-job"
        with self.assertRaises(JobStoreError):
            job_store.add_cost(self.store, fields)
        self.assertEqual(job_store.list_costs(self.store, job["job_id"]), ())

    def test_job_crud_status_and_round_trip(self):
        job = job_store.add_job(self.store, job_fields(contract_amount="0"))
        self.assertEqual(job["contract_amount"], D("0.00"))
        self.assertEqual(job_store.list_jobs(self.store), (job,))
        text = encode_records(load_state(self.store))
        state = decode_records(text)["jobs"]
        self.assertEqual(state, load_state(self.store)["jobs"])
        self.assertEqual(encode_records(decode_records(text)), text)
        updated = job_store.update_job(self.store, job["job_id"], job_fields(name="Synthetic addition"))
        self.assertEqual(updated["name"], "Synthetic addition")
        closed = job_store.set_job_status(self.store, job["job_id"], "closed")
        self.assertEqual(closed["status"], "closed")
        with self.assertRaises(JobStoreError):
            job_store.set_job_status(self.store, job["job_id"], "paused")
        with self.assertRaises(JobStoreError):
            job_store.set_job_status(self.store, "missing", "closed")
        with self.assertRaises(JobStoreError):
            job_store.update_job(self.store, "missing", job_fields())
        self.assertTrue(job_store.remove_job(self.store, job["job_id"]))
        self.assertEqual(job_store.list_jobs(self.store), ())
        with self.assertRaises(JobStoreError):
            job_store.remove_job(self.store, job["job_id"])

    def test_summary_exact_decimal_math(self):
        job = job_store.add_job(self.store, job_fields(contract_amount="1000.00"))
        job_store.update_job(self.store, job["job_id"], job_fields(contract_amount="1000.00", status="open"))
        other = job_store.add_job(self.store, job_fields(name="Synthetic other"))
        jid = job["job_id"]
        first = job_store.add_cost(self.store, cost_fields(jid, amount="0.10", category="Labor"))
        second = job_store.add_cost(self.store, cost_fields(jid, amount="0.20", category="Labor"))
        third = job_store.add_cost(self.store, cost_fields(jid, amount="100.05", category="Materials",
                                                           billable=True))
        fourth = job_store.add_cost(self.store, cost_fields(jid, amount="50.00", category="Materials",
                                                            billable=False))
        job_store.add_cost(self.store, cost_fields(other["job_id"], amount="999.99"))
        summary = job_store.job_summary(self.store, jid)
        self.assertEqual(summary["total_cost"], D("150.35"))
        self.assertEqual(summary["by_category"], {"Labor": D("0.30"), "Materials": D("150.05")})
        self.assertEqual(list(summary["by_category"]), ["Labor", "Materials"])
        self.assertEqual(summary["billable_total"], D("100.35"))
        self.assertEqual(summary["uninvoiced_billable_total"], D("100.35"))
        self.assertEqual(summary["margin"], D("849.65"))
        marked = job_store.mark_cost_invoiced(self.store, third["cost_id"], True)
        self.assertTrue(marked["invoiced"])
        self.assertEqual(job_store.job_summary(self.store, jid)["uninvoiced_billable_total"], D("0.30"))
        with self.assertRaises(JobStoreError):
            job_store.mark_cost_invoiced(self.store, fourth["cost_id"], True)
        self.assertFalse(job_store.mark_cost_invoiced(self.store, third["cost_id"], False)["invoiced"])
        with self.assertRaises(JobStoreError):
            job_store.mark_cost_invoiced(self.store, "missing", True)
        with self.assertRaises(JobStoreError):
            job_store.job_summary(self.store, "missing")
        self.assertEqual(len(job_store.list_costs(self.store)), 5)
        self.assertEqual(len(job_store.list_costs(self.store, jid)), 4)

    def test_remove_rules(self):
        job = job_store.add_job(self.store, job_fields())
        cost = job_store.add_cost(self.store, cost_fields(job["job_id"]))
        with self.assertRaises(JobStoreError):
            job_store.remove_job(self.store, job["job_id"])
        self.assertEqual(len(job_store.list_jobs(self.store)), 1)
        self.assertTrue(job_store.remove_cost(self.store, cost["cost_id"]))
        self.assertEqual(job_store.list_costs(self.store), ())
        with self.assertRaises(JobStoreError):
            job_store.remove_cost(self.store, cost["cost_id"])
        self.assertTrue(job_store.remove_job(self.store, job["job_id"]))

    def test_damaged_saved_data_is_refused(self):
        job = job_store.add_job(self.store, job_fields())
        job_store.add_cost(self.store, cost_fields(job["job_id"]))
        state = load_state(self.store)
        state["jobs"]["jobs"][0]["contract_amount"] = "not-money"
        self.store.save_records(encode_records(state))
        with self.assertRaises(JobStoreError):
            job_store.list_jobs(self.store)
        state = load_state(self.store)
        state["jobs"]["jobs"][0]["extra"] = 1
        self.store.save_records(encode_records(state))
        with self.assertRaises(JobStoreError):
            job_store.list_jobs(self.store)
        state = load_state(self.store)
        state["jobs"]["costs"][0]["job_id"] = "missing"
        self.store.save_records(encode_records(state))
        with self.assertRaises(JobStoreError):
            job_store.list_costs(self.store)
        state = load_state(self.store)
        state["jobs"] = []
        self.store.save_records(encode_records(state))
        with self.assertRaises(JobStoreError):
            job_store.list_jobs(self.store)
        state = load_state(self.store)
        state["jobs"] = {"jobs": [], "costs": [{"cost_id": "a"}]}
        self.store.save_records(encode_records(state))
        with self.assertRaises(JobStoreError):
            job_store.list_jobs(self.store)


if __name__ == "__main__":
    unittest.main()
