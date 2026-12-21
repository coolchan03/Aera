"""Native GnuCash test for governmental, fund, HOA and job-cost group posting. Synthetic company only."""
from decimal import Decimal as D
import os
from pathlib import Path
import tempfile
import unittest
from uuid import NAMESPACE_URL, uuid5

from aera import chart_records, group_posting, group_store, job_store
from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.funds import FundDefinition
from aera.postings import read_postings
from aera.storage import CompanyStore


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
    "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeGroupPostingTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(prefix="native-groups-", dir=runtime)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), self.folder / "stage")
        self.service = CompanyService(self.engine)
        self.path = self.folder / "Native groups.aera"
        self.service.create(self.path, name="Native group synthetic company", template="government")
        self.store = CompanyStore(self.path)
        chart = chart_records.read_chart(self.store)
        by_name = {a["name"]: a["account_id"] for a in chart["accounts"]}
        self.bank = by_name["General fund bank"]
        self.receivable = self.service.create_account(
            self.path, command_id=str(uuid5(NAMESPACE_URL, "native-group-receivable")),
            name="HOA receivable synthetic", account_type="ASSET", parent_id=by_name["Assets"],
            code="1198", expected_generation=0, actor="synthetic-test", approved=True).native_transaction_id
        self.revenue = by_name["Revenues"]
        self.expense = by_name["Expenditures"]
        self.equity_restricted = by_name["Opening equity"]
        self.equity_general = by_name["Accumulated results"]
        group_store.save_fund(self.store, FundDefinition("GRT", "Restricted grant", "temporarily_restricted"))
        group_store.save_fund(self.store, FundDefinition("GEN", "General fund", "unrestricted"))

    def test_group_postings_post_and_read_back_with_native_transactions(self):
        release = group_posting.post_fund_release(
            self.store, "REL-1", "GRT", "GEN", "25.00", "Synthetic release", "board",
            debit_account_id=self.equity_restricted, credit_account_id=self.equity_general,
            posted_on="2026-03-01", service=self.service)
        self.assertTrue(release["posted"])
        assessment = group_posting.post_hoa_assessment(
            self.store, "ASSESS-1", "A-1", "2026-03", "100.00", "Dues",
            receivable_account_id=self.receivable, revenue_account_id=self.revenue,
            posted_on="2026-03-01", service=self.service)
        self.assertTrue(assessment["posted"])
        payment = group_posting.post_hoa_payment(
            self.store, "PAY-1", "A-1", "40.00", "2026-03-10", "Check 5",
            bank_account_id=self.bank, receivable_account_id=self.receivable,
            service=self.service)
        self.assertTrue(payment["posted"])
        activity = group_posting.post_governmental_activity(
            self.store, "GOV-1", "GEN", "receipt", "100.00", "2026-03-01", "Synthetic receipt", "R-1",
            debit_account_id=self.bank, credit_account_id=self.revenue,
            posted_on="2026-03-01", service=self.service)
        self.assertTrue(activity["posted"])
        job = job_store.add_job(self.store, {"name": "Synthetic job", "customer": "Customer",
                                             "status": "open", "start_date": "2026-03-01"})
        cost = job_store.add_cost(self.store, {"job_id": job["job_id"], "date": "2026-03-02",
                                               "category": "Materials", "amount": "42.00",
                                               "description": "Lumber"})
        job_post = group_posting.post_saved_job_cost(
            self.store, "JOB-P1", cost["cost_id"], debit_account_id=self.expense,
            credit_account_id=self.bank, posted_on="2026-03-02", description="Lumber",
            service=self.service)
        self.assertTrue(job_post["posted"])
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(len(postings), 5)
        self.assertTrue(all(p.get("native_transaction_id") for p in postings))
        self.assertEqual(postings[0]["splits"], [[self.equity_restricted, "25.00"],
                                                  [self.equity_general, "-25.00"]])
        self.assertEqual(postings[1]["splits"], [[self.receivable, "100.00"],
                                                  [self.revenue, "-100.00"]])
        self.assertEqual(postings[2]["splits"], [[self.bank, "40.00"], [self.receivable, "-40.00"]])
        self.assertEqual(postings[3]["splits"], [[self.bank, "100.00"], [self.revenue, "-100.00"]])
        self.assertEqual(postings[4]["splits"], [[self.expense, "42.00"], [self.bank, "-42.00"]])
        for posting in postings:
            self.assertEqual(sum(D(value) for _account, value in posting["splits"]), D("0.00"))
        self.assertEqual(group_store.saved_fund_balances(CompanyStore(self.path)).by_fund["GEN"], D("100.00"))
        self.assertEqual(group_store.hoa_ledger(CompanyStore(self.path)).balance("A-1"), D("60.00"))
        again = group_posting.post_fund_release(
            CompanyStore(self.path), "REL-1", "GRT", "GEN", "25.00", "Synthetic release", "board",
            debit_account_id=self.equity_restricted, credit_account_id=self.equity_general,
            posted_on="2026-03-01", service=self.service)
        self.assertTrue(again["already_posted"])
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 5)


if __name__ == "__main__":
    unittest.main()
