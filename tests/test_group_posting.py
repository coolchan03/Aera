"""Idempotent posting of fund releases and HOA assessments/payments through the common boundary."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import group_posting, group_store, job_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.funds import FundDefinition
from aera.group_posting import GroupPostingError
from aera.models import AccountView, BookView
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
RECEIVABLE = "1" * 32
REVENUE = "2" * 32
EQUITY_RESTRICTED = "3" * 32
EQUITY_GENERAL = "4" * 32
ASSET = "5" * 32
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
            AccountView(EQUITY_RESTRICTED, cid, "USD", 100, "EQUITY"),
            AccountView(EQUITY_GENERAL, cid, "USD", 100, "EQUITY"),
            AccountView(ASSET, cid, "USD", 100, "ASSET"),
            AccountView(EXPENSE, cid, "USD", 100, "EXPENSE"),
        ))


class FailingOnSecond:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0

    def post(self, path, command, **kwargs):
        self.calls += 1
        if self.calls == 2:
            raise ValueError("synthetic lock")
        return self.inner.post(path, command, **kwargs)


class GroupPostingCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(PostingEngine())
        self.service.create(self.path, name="Synthetic Groups")
        self.store = CompanyStore(self.path)
        group_store.save_fund(self.store, FundDefinition("GRT", "Synthetic grant",
                                                         "temporarily_restricted"))
        group_store.save_fund(self.store, FundDefinition("GEN", "General", "unrestricted"))

    def release(self, release_id="REL-1", **overrides):
        fields = dict(release_id=release_id, from_fund_id="GRT", to_fund_id="GEN", amount="25.00",
                      purpose="Scholarships paid", approved_by="board",
                      debit_account_id=EQUITY_RESTRICTED, credit_account_id=EQUITY_GENERAL,
                      posted_on="2026-03-01", service=self.service)
        fields.update(overrides)
        return group_posting.post_fund_release(self.store, **fields)


class FundReleasePostingTests(GroupPostingCase):
    def test_release_posts_balanced_journal_and_saves_record(self):
        result = self.release()
        self.assertEqual((result["posted"], result["already_posted"], result["amount"]),
                         (True, False, D("25.00")))
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(len(postings), 1)
        expected_command = group_posting._command_id(
            "fund-release", CompanyStore(self.path).read().metadata["company_id"], "REL-1")
        self.assertEqual(result["command_id"], expected_command)
        self.assertEqual(postings[0]["command_id"], expected_command)
        self.assertEqual(postings[0]["splits"],
                         [[EQUITY_RESTRICTED, "25.00"], [EQUITY_GENERAL, "-25.00"]])
        self.assertEqual(postings[0]["posted_on"], "2026-03-01")
        self.assertIn("Fund release GRT to GEN", postings[0]["description"])
        records = group_store.list_posting_records(self.store, "fund_releases")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["record_id"], "REL-1")
        self.assertTrue(records[0]["posted"])

    def test_repeat_is_idempotent_and_reused_id_with_other_content_refused(self):
        first = self.release()
        again = self.release()
        self.assertEqual((again["posted"], again["already_posted"], again["command_id"]),
                         (False, True, first["command_id"]))
        self.assertEqual(len(read_postings(self.store)), 1)
        with self.assertRaises(GroupPostingError):
            self.release(amount="26.00")
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_release_refusals_save_nothing_and_post_nothing(self):
        before = self.store.load_records()
        with self.assertRaises(GroupPostingError):
            self.release(from_fund_id="GEN", to_fund_id="GRT")  # source not restricted, target restricted
        with self.assertRaises(GroupPostingError):
            self.release(from_fund_id="GRT", to_fund_id="GRT")
        with self.assertRaises(GroupPostingError):
            self.release(to_fund_id="UNKNOWN")
        with self.assertRaises(GroupPostingError):
            self.release(amount="0")
        with self.assertRaises(GroupPostingError):
            self.release(debit_account_id="")
        with self.assertRaises(GroupPostingError):
            self.release(posted_on="not-a-date")
        with self.assertRaises(GroupPostingError):
            self.release(service=None)
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])

    def test_engine_refusal_saves_nothing(self):
        class Refuse:
            def post(self, path, command, **kwargs):
                raise ValueError("account is locked")

        before = self.store.load_records()
        with self.assertRaises(GroupPostingError) as ctx:
            self.release(service=Refuse())
        self.assertIn("account is locked", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])


class HoaPostingTests(GroupPostingCase):
    def assessment(self, assessment_id="AS-1", **overrides):
        fields = dict(assessment_id=assessment_id, unit="Unit 1", period="2026-03", amount="100.00",
                      reference="Monthly assessment", receivable_account_id=RECEIVABLE,
                      revenue_account_id=REVENUE, posted_on="2026-03-01", service=self.service)
        fields.update(overrides)
        return group_posting.post_hoa_assessment(self.store, **fields)

    def payment(self, payment_id="PAY-1", **overrides):
        fields = dict(payment_id=payment_id, unit="Unit 1", amount="40.00", paid_on="2026-03-05",
                      reference="check 5", bank_account_id=BANK, receivable_account_id=RECEIVABLE,
                      service=self.service)
        fields.update(overrides)
        return group_posting.post_hoa_payment(self.store, **fields)

    def test_assessment_posts_and_saves_owner_balance(self):
        result = self.assessment()
        self.assertTrue(result["posted"])
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(postings[0]["splits"], [[RECEIVABLE, "100.00"], [REVENUE, "-100.00"]])
        self.assertEqual(postings[0]["posted_on"], "2026-03-01")
        ledger = group_store.hoa_ledger(CompanyStore(self.path))
        self.assertEqual(ledger.balance("Unit 1"), D("100.00"))
        self.assertEqual(group_store.list_posting_records(self.store, "hoa_postings")[0]["kind"],
                         "hoa_assessment")
        again = self.assessment()
        self.assertEqual((again["posted"], again["already_posted"], again["command_id"]),
                         (False, True, result["command_id"]))
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1)
        self.assertEqual(len(group_store.hoa_ledger(self.store).entries), 1)

    def test_payment_posts_and_overpayment_stays_an_explicit_credit(self):
        self.assessment()
        result = self.payment(amount="125.00")
        self.assertTrue(result["posted"])
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(postings[1]["splits"], [[BANK, "125.00"], [RECEIVABLE, "-125.00"]])
        ledger = group_store.hoa_ledger(CompanyStore(self.path))
        self.assertEqual(ledger.balance("Unit 1"), D("-25.00"))
        self.assertEqual(ledger.credit_balance("Unit 1"), D("25.00"))
        again = self.payment(amount="125.00")
        self.assertEqual((again["posted"], again["already_posted"]), (False, True))
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 2)

    def test_duplicate_assessment_unknown_unit_and_bad_input_refused_before_posting(self):
        self.assessment()
        before = self.store.load_records()
        with self.assertRaises(GroupPostingError):
            self.assessment(assessment_id="AS-2")  # same unit and period, other id
        with self.assertRaises(GroupPostingError):
            self.payment(unit="Unit 9")
        with self.assertRaises(GroupPostingError):
            self.assessment(assessment_id="AS-3", receivable_account_id="")
        with self.assertRaises(GroupPostingError):
            self.payment(payment_id="PAY-3", amount="0")
        with self.assertRaises(GroupPostingError):
            self.payment(payment_id="PAY-4", service=None)
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_posting_failure_keeps_owner_entries_and_records_unchanged(self):
        before = self.store.load_records()
        with self.assertRaises(GroupPostingError):
            self.assessment(service=FailingOnSecondWaiting())
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(group_store.hoa_ledger(self.store).entries, ())
        self.assertEqual(read_postings(self.store), [])


class FailingOnSecondWaiting:
    def post(self, path, command, **kwargs):
        raise ValueError("synthetic posting failure")


class LinkedJobLedgerTests(GroupPostingCase):
    def test_saved_costs_and_material_issues_are_linked_to_one_job(self):
        job = job_store.add_job(self.store, {"name": "Synthetic job", "customer": "Customer",
                                             "start_date": "2026-03-01", "contract_amount": "1000.00"})
        other = job_store.add_job(self.store, {"name": "Other job", "customer": "Customer",
                                               "start_date": "2026-03-01", "contract_amount": "500.00"})
        cost = job_store.add_cost(self.store, {"job_id": job["job_id"], "date": "2026-03-02",
                                               "category": "Labor", "amount": "120.25"})
        job_store.add_cost(self.store, {"job_id": other["job_id"], "date": "2026-03-02",
                                        "category": "Labor", "amount": "999.99"})
        from aera.job_costing import MaterialIssue
        issue = MaterialIssue("FIFO (caller-declared)", D("37.50"), (), D("0.00"))
        ledger = group_posting.linked_job_ledger(
            self.store, job["job_id"],
            material_issues=((other["job_id"], "Materials", D("5.00")),
                             {"job_id": job["job_id"], "issue": issue}))
        self.assertEqual(ledger.job_total(job["job_id"]), D("157.75"))
        self.assertEqual(ledger.by_category(job["job_id"]),
                         {"Labor": D("120.25"), "Materials": D("37.50")})
        self.assertEqual(job_store.job_ledger(self.store, job["job_id"]).job_total(job["job_id"]),
                         D("120.25"))
        with self.assertRaises(GroupPostingError):
            group_posting.linked_job_ledger(self.store, "missing")
        with self.assertRaises(GroupPostingError):
            group_posting.linked_job_ledger(self.store, job["job_id"],
                                            material_issues=(("missing", "Materials", D("1.00")),))
        with self.assertRaises(GroupPostingError):
            group_posting.linked_job_ledger(self.store, job["job_id"],
                                            material_issues=((job["job_id"], "Materials", "-1.00"),))


if __name__ == "__main__":
    unittest.main()
