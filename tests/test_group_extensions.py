"""Additional persistence/posting tests for group extensions added in the second pass."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import group_posting, group_store, job_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.funds import FundDefinition
from aera.group_posting import GroupPostingError
from aera.intercompany import Elimination, IcEntry, IntercompanyError
from aera.models import AccountView, BookView
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
RECEIVABLE = "1" * 32
REVENUE = "2" * 32
EXPENSE = "6" * 32


class PostingEngine(DemoEngine):
    @staticmethod
    def view(metadata):
        cid = metadata["company_id"]
        return BookView(cid, "USD", 100, (
            AccountView(BANK, cid, "USD", 100, "BANK"),
            AccountView(INCOME, cid, "USD", 100, "INCOME"),
            AccountView(RECEIVABLE, cid, "USD", 100, "ASSET"),
            AccountView(REVENUE, cid, "USD", 100, "INCOME"),
            AccountView(EXPENSE, cid, "USD", 100, "EXPENSE"),
        ))


class GroupExtensionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(PostingEngine())
        self.service.create(self.path, name="Synthetic Groups")
        self.store = CompanyStore(self.path)
        group_store.save_fund(self.store, FundDefinition("GOV", "General government", "unrestricted"))

    def test_governmental_activity_and_tie_out_are_saved_and_idempotent(self):
        fields = dict(activity_id="GOV-1", fund_id="GOV", kind="receipt", amount="100.00",
                      activity_date="2026-03-01", description="Tax receipt", reference="R-1",
                      debit_account_id=BANK, credit_account_id=REVENUE,
                      posted_on="2026-03-01", service=self.service)
        first = group_posting.post_governmental_activity(self.store, **fields)
        self.assertTrue(first["posted"])
        self.assertFalse(first["already_posted"])
        again = group_posting.post_governmental_activity(self.store, **fields)
        self.assertEqual((again["posted"], again["already_posted"], again["command_id"]),
                         (False, True, first["command_id"]))
        self.assertEqual(len(read_postings(self.store)), 1)
        with self.assertRaises(GroupPostingError):
            group_posting.post_governmental_activity(
                self.store, **{**fields, "amount": "101.00"})
        activity = group_store.list_governmental_activity(self.store)
        self.assertEqual(len(activity), 1)
        self.assertEqual(group_store.saved_fund_balances(self.store).by_fund["GOV"], D("100.00"))
        tie = group_store.save_governmental_tie_out(
            self.store, "TIE-1", "2026", ["GOV"], {"Capital assets": "25.00"}, "125.00",
            notes="Synthetic", prepared_by="preparer")
        self.assertTrue(tie["ties"])
        self.assertEqual(tie["difference"], D("0"))
        self.assertEqual(len(group_store.list_governmental_tie_outs(self.store)), 1)
        with self.assertRaises(GroupPostingError):
            group_posting.post_governmental_activity(
                self.store, **{**fields, "activity_id": "GOV-2", "fund_id": "MISSING"})

    def test_job_cost_posting_is_idempotent_and_blocks_second_posting(self):
        job = job_store.add_job(self.store, {"name": "Synthetic job", "customer": "Customer",
                                             "status": "open", "start_date": "2026-03-01"})
        cost = job_store.add_cost(self.store, {"job_id": job["job_id"], "date": "2026-03-02",
                                               "category": "Materials", "amount": "42.00",
                                               "description": "Lumber"})
        fields = dict(posting_id="JOB-P1", cost_id=cost["cost_id"],
                      debit_account_id=EXPENSE, credit_account_id=BANK,
                      posted_on="2026-03-02", description="Lumber", service=self.service)
        first = group_posting.post_saved_job_cost(self.store, **fields)
        self.assertTrue(first["posted"])
        again = group_posting.post_saved_job_cost(self.store, **fields)
        self.assertTrue(again["already_posted"])
        self.assertEqual(len(read_postings(self.store)), 1)
        with self.assertRaises(GroupPostingError):
            group_posting.post_saved_job_cost(
                self.store, **{**fields, "posting_id": "JOB-P2"})

    def test_saved_consolidation_and_elimination_reversal(self):
        group_store.add_intercompany_entry(self.store, IcEntry(
            "A", "B", "L1", D("100.00"), "2026-01-31", "USD", "TX-A"))
        group_store.add_intercompany_entry(self.store, IcEntry(
            "B", "A", "L1", D("-100.00"), "2026-01-31", "USD", "TX-B"))
        elimination = Elimination(
            "E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")}, "controller",
            "Eliminate reciprocal", "USD", ("TX-A", "TX-B"), "2026-01-31")
        group_store.add_elimination(self.store, elimination)
        balances = {"A": {"Due from B": D("100.00"), "Equity": D("-100.00")},
                    "B": {"Due to A": D("-100.00"), "Equity": D("100.00")}}
        result = group_posting.consolidate_saved(
            self.store, "C1", balances, entity_currencies={"A": "USD", "B": "USD"})
        self.assertEqual(result["result"].balances["Due from B"], D("0.00"))
        self.assertEqual(len(group_store.list_consolidations(self.store)), 1)
        with self.assertRaises(GroupPostingError):
            group_posting.consolidate_saved(self.store, "C1", balances)
        original, replacement = group_posting.reverse_saved_elimination(
            self.store, "E1", "E2", "controller", "2026-02-01", "Reverse")
        self.assertEqual(original.reversed_by, "E2")
        self.assertEqual(replacement.reverses, "E1")
        with self.assertRaises(GroupPostingError):
            group_posting.reverse_saved_elimination(
                self.store, "E1", "E3", "controller", "2026-02-02", "Again")

    def test_saved_hoa_ledger_makes_owner_statement_csv(self):
        from aera import hoa
        group_store.add_hoa_assessment(self.store, "A-1", "2026-03", "100.00", "Dues")
        group_store.add_hoa_payment(self.store, "A-1", "40.00", "2026-03-10", "Check 5")
        csv_text = hoa.statement_csv(group_store.hoa_ledger(self.store), "A-1", "Synthetic Owner")
        lines = csv_text.splitlines()
        self.assertEqual(lines[0], "unit,owner,date_or_period,kind,reference,charge,payment,balance")
        self.assertEqual(lines[-1], "A-1,Synthetic Owner,BALANCE,,,100.00,40.00,60.00")
        with self.assertRaises(Exception):
            hoa.statement_csv(group_store.hoa_ledger(self.store), "MISSING")

    def test_unmatched_intercompany_entries_refuse_saved_consolidation(self):
        group_store.add_intercompany_entry(self.store, IcEntry(
            "A", "B", "L1", D("100.00"), "2026-01-31"))
        with self.assertRaises(IntercompanyError):
            group_posting.consolidate_saved(self.store, "C1", {"A": {"Cash": D("1.00")}})
        self.assertEqual(load_state(self.store).get("group_records", {}).get("consolidations", []), [])
        with self.assertRaises(IntercompanyError):
            group_posting.consolidate_saved(
                self.store, "C2", {"A": {"Cash": D("1.00"), "Equity": D("-1.00")}},
                entity_currencies={"A": "CAD"})


if __name__ == "__main__":
    unittest.main()
