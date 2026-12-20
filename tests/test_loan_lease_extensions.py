"""Saved variable/simple loans, statement history and finance lease splitting. Synthetic only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import asset_loan_store, lease_store
from aera.asset_loan_store import AssetStoreError
from aera.company import CompanyService
from aera.company_records import update_group
from aera.lease_store import LeaseStoreError
from aera.loans import (LoanError, finance_lease_schedule, simple_interest_schedule,
                        variable_rate_schedule)
from aera.models import AccountView, BookView
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = "a" * 32
LIABILITY = "c" * 32
INTEREST = "d" * 32
ASSET = "e" * 32


class LoanLeaseEngine(DemoEngine):
    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView(BANK, identity, "USD", 100, "BANK"),
            AccountView(LIABILITY, identity, "USD", 100, "LIABILITY"),
            AccountView(INTEREST, identity, "USD", 100, "EXPENSE"),
            AccountView(ASSET, identity, "USD", 100, "ASSET"),
        ))


def loan_fields(**overrides):
    fields = {"loan_id": "loan-1", "name": "Synthetic loan", "principal": "1000.00",
              "annual_rate": "12", "periods": 4, "start_date": "2026-01-01",
              "loan_account_id": LIABILITY, "interest_account_id": INTEREST,
              "payment_account_id": BANK}
    fields.update(overrides)
    return fields


def rule_fields():
    return {"rule_reference": "Owner lease policy (synthetic)", "term_fraction_threshold": "0.75",
            "pv_fraction_threshold": "0.9", "note": ""}


def lease_fields(rule_id, **overrides):
    fields = {"name": "Synthetic finance lease", "lessor": "Synthetic Lessor",
              "start_date": "2026-01-01", "term_months": "2", "economic_life_months": "60",
              "pv_of_payments": "1000.00", "fair_value": "1000.00",
              "monthly_payment": "507.51", "transfers_ownership": False,
              "purchase_option_reasonably_certain": False, "note": "", "rule_id": rule_id}
    fields.update(overrides)
    return fields


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(LoanLeaseEngine())
        self.service.create(self.path, name="Synthetic Loans Leases")
        self.store = CompanyStore(self.path)


class SavedVariableLoanTests(BaseCase):
    def test_variable_rate_change_updates_schedule_and_posting(self):
        asset_loan_store.add_loan(self.store, loan_fields())
        updated = asset_loan_store.record_loan_rate_change(
            self.store, "loan-1", "2026-03-01", "24", "Synthetic reset notice")
        self.assertEqual(updated["rate_changes"][0]["period"], 3)
        self.assertEqual([D(row["rate"]) for row in updated["schedule"]],
                         [D("12"), D("12"), D("24"), D("24")])
        self.assertEqual(updated["schedule"][-1]["closing_balance"], "0.00")
        self.assertEqual(sum(D(row["principal"]) for row in updated["schedule"]), D("1000.00"))
        self.assertGreater(D(updated["schedule"][2]["payment"]), D(updated["schedule"][1]["payment"]))

        result = asset_loan_store.post_loan_payments(self.store, "loan-1", 3, service=self.service)
        self.assertEqual(result["posted"], 3)
        postings = read_postings(self.store)
        self.assertEqual([p["posted_on"] for p in postings], ["2026-01-01", "2026-02-01", "2026-03-01"])
        self.assertEqual(postings[2]["splits"],
                         [[LIABILITY, updated["schedule"][2]["principal"]],
                          [INTEREST, updated["schedule"][2]["interest"]], [BANK, "-" + updated["schedule"][2]["payment"]]])
        for posting in postings:
            self.assertEqual(sum(D(v) for _, v in posting["splits"]), D("0.00"))

    def test_rate_change_date_refusals_and_posted_period_guard(self):
        asset_loan_store.add_loan(self.store, loan_fields())
        before = self.store.load_records()
        bad = (("2026-01-15", "24", "Not a payment date"),
               ("2026-01-01", "24", "Period 1 cannot reset"),
               ("2026-03-01", "24", ""),
               ("2026-03-01", "101", "Out of range"),
               ("2026-03-01", "-1", "Negative"))
        for effective, rate, source in bad:
            with self.subTest(effective=effective, rate=rate), self.assertRaises(AssetStoreError):
                asset_loan_store.record_loan_rate_change(self.store, "loan-1", effective, rate, source)
        self.assertEqual(self.store.load_records(), before)

        asset_loan_store.post_loan_payments(self.store, "loan-1", 3, service=self.service)
        after_post = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.record_loan_rate_change(self.store, "loan-1", "2026-03-01", "24", "Too late")
        self.assertIn("after all posted periods", str(ctx.exception))
        self.assertEqual(self.store.load_records(), after_post)
        later = asset_loan_store.record_loan_rate_change(
            self.store, "loan-1", "2026-04-01", "6", "Later reset")
        self.assertEqual(later["rate_changes"][-1]["period"], 4)
        self.assertEqual(later["schedule"][-1]["closing_balance"], "0.00")

    def test_saved_simple_interest_mode_schedule_and_posting(self):
        saved = asset_loan_store.add_loan(self.store, loan_fields(interest_mode="simple"))
        self.assertEqual(saved["interest_mode"], "simple")
        self.assertEqual([row["interest"] for row in saved["schedule"]],
                         ["10.00", "7.50", "5.00", "2.50"])
        self.assertEqual([row["principal"] for row in saved["schedule"]],
                         ["250.00", "250.00", "250.00", "250.00"])
        self.assertEqual(saved["total_interest"], "25.00")
        compound = asset_loan_store.add_loan(self.store, loan_fields(
            loan_id="loan-compound", interest_mode="compound"))
        self.assertGreater(D(compound["total_interest"]), D("25.00"))

        result = asset_loan_store.post_loan_payments(self.store, "loan-1", 2, service=self.service)
        self.assertEqual(result["total"], D("517.50"))
        postings = read_postings(self.store)
        self.assertEqual(postings[0]["splits"],
                         [[LIABILITY, "250.00"], [INTEREST, "10.00"], [BANK, "-260.00"]])
        self.assertEqual(postings[1]["splits"],
                         [[LIABILITY, "250.00"], [INTEREST, "7.50"], [BANK, "-257.50"]])

    def test_invalid_interest_mode_is_refused(self):
        with self.assertRaises(AssetStoreError):
            asset_loan_store.add_loan(self.store, loan_fields(interest_mode="other"))

    def test_old_saved_loan_loads_new_defaults(self):
        old = {"loan_id": "old-1", "name": "Old loan", "principal": "100.00", "annual_rate": "0",
               "periods": 2, "start_date": "2026-01-01"}
        update_group(self.store, "loans", list, lambda _old: ([old], None))
        loaded = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual((loaded["interest_mode"], loaded["rate_changes"], loaded["statement_history"]),
                         ("compound", [], []))


class SavedStatementHistoryTests(BaseCase):
    def test_matching_and_mismatching_statement_rows_are_saved_with_source(self):
        loan = asset_loan_store.add_loan(self.store, loan_fields())
        first = loan["schedule"][0]
        matched = asset_loan_store.record_loan_statement(
            self.store, "loan-1", 1, interest=first["interest"], principal=first["principal"],
            payment=first["payment"], closing_balance=first["closing_balance"],
            source="Synthetic lender statement 2026-01")
        self.assertTrue(matched["matched"])
        self.assertEqual(matched["differences"], {})
        self.assertEqual(matched["entry"]["source"], "Synthetic lender statement 2026-01")
        mismatched = asset_loan_store.record_loan_statement(
            self.store, "loan-1", 2, interest="99.99", principal="1.00",
            source="Synthetic statement with errors")
        self.assertFalse(mismatched["matched"])
        self.assertEqual(set(mismatched["differences"]), {"interest", "principal"})
        reopened = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual(len(reopened["statement_history"]), 2)
        self.assertEqual([check["matched"] for check in reopened["statement_checks"]], [True, False])
        self.assertEqual(reopened["statement_history"][1]["source"], "Synthetic statement with errors")

    def test_damaged_statement_rows_are_refused_and_save_nothing(self):
        asset_loan_store.add_loan(self.store, loan_fields())
        before = self.store.load_records()
        calls = (
            dict(period=1, interest="10.00", principal="250.00", source=""),
            dict(period=5, interest="10.00", principal="250.00", source="Out of range"),
            dict(period=1, interest="-1.00", principal="250.00", source="Negative"),
            dict(period=1, interest="10.001", principal="250.00", source="Too many decimals"),
        )
        for kwargs in calls:
            with self.subTest(kwargs=kwargs), self.assertRaises(AssetStoreError):
                asset_loan_store.record_loan_statement(self.store, "loan-1", **kwargs)
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])


class VariableSimplePureTests(unittest.TestCase):
    def test_variable_schedule_extra_principal_and_simple_schedule(self):
        rows = variable_rate_schedule("1000.00", "0.12", 12, {7: "0.24"}, extra={2: "100.00"})
        self.assertEqual(rows[1].extra_principal, D("100.00"))
        self.assertEqual(rows[-1].closing_balance, D("0.00"))
        simple = simple_interest_schedule("1000.00", "0.12", 4)
        self.assertEqual([r.interest for r in simple], [D("10.00"), D("7.50"), D("5.00"), D("2.50")])
        simple_var = simple_interest_schedule("1000.00", "0.12", 4, {3: "0.24"})
        self.assertEqual(simple_var[2].interest, D("10.00"))  # opening 500 * 24% / 12
        self.assertEqual(simple_var[-1].closing_balance, D("0.00"))

    def test_finance_lease_pure_split_carries_dates_and_refuses_unclear_balance(self):
        payments = ({"date": "2026-01-01", "amount": D("507.51"), "source": "scheduled", "kind": "scheduled"},
                    {"date": "2026-02-01", "amount": D("507.51"), "source": "scheduled", "kind": "scheduled"})
        rows = finance_lease_schedule(payments, "1000.00", "0.12")
        self.assertEqual([(r.interest, r.principal, r.closing_liability) for r in rows],
                         [(D("10.00"), D("497.51"), D("502.49")),
                          (D("5.02"), D("502.49"), D("0.00"))])
        with self.assertRaises(LoanError):
            finance_lease_schedule(payments, "1000.00", "0")
        with self.assertRaises(LoanError):
            finance_lease_schedule(({"date": "2026-01-01", "amount": D("5.00")},), "1000.00", "0.12")


class FinanceLeasePostingTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.rule = lease_store.add_rule(self.store, rule_fields())
        self.accounts = {"expense_account_id": INTEREST, "payment_account_id": BANK,
                         "liability_account_id": LIABILITY, "interest_account_id": INTEREST}

    def test_finance_lease_requires_rate_and_policy_before_posting(self):
        lease = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], posting_accounts=self.accounts))
        before = self.store.load_records()
        with self.assertRaises(LeaseStoreError) as ctx:
            lease_store.post_lease_payments(self.store, lease["lease_id"], "2026-02-28",
                                            service=self.service)
        self.assertIn("Finance lease", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        with self.assertRaises(LeaseStoreError):
            lease_store.finance_lease_schedule_for(self.store, lease["lease_id"])
        no_accounts = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], name="Finance missing accounts", posting_accounts={}))
        lease_store.set_lease_finance_terms(self.store, no_accounts["lease_id"], "12",
                                            "Owner finance lease policy (synthetic)")
        with self.assertRaises(LeaseStoreError) as ctx:
            lease_store.post_lease_payments(self.store, no_accounts["lease_id"], "2026-02-28",
                                            service=self.service)
        self.assertIn("lease liability account", str(ctx.exception))
        missing_policy = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], name="Finance missing policy", posting_accounts=self.accounts))
        lease_store.set_lease_finance_terms(self.store, missing_policy["lease_id"], "12", "")
        with self.assertRaises(LeaseStoreError) as ctx:
            lease_store.post_lease_payments(self.store, missing_policy["lease_id"], "2026-02-28",
                                            service=self.service)
        self.assertIn("policy reference", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])

    def test_finance_lease_split_posts_principal_and_interest_and_retry_is_idempotent(self):
        lease = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], posting_accounts=self.accounts))
        lease_store.set_lease_finance_terms(self.store, lease["lease_id"], "12",
                                            "Owner finance lease policy (synthetic)")
        split = lease_store.finance_lease_schedule_for(self.store, lease["lease_id"])
        self.assertEqual(split["total_interest"], D("15.02"))
        self.assertEqual(split["total_principal"], D("1000.00"))
        self.assertEqual([(row.interest, row.principal, row.closing_liability) for row in split["rows"]],
                         [(D("10.00"), D("497.51"), D("502.49")),
                          (D("5.02"), D("502.49"), D("0.00"))])
        self.assertEqual([row.date for row in split["rows"]], ["2026-01-01", "2026-02-01"])

        result = lease_store.post_lease_payments(self.store, lease["lease_id"], "2026-02-28",
                                                 service=self.service)
        self.assertEqual((result["posted"], result["already_posted"], result["total"],
                          result["closing_liability"]), (2, 0, D("1015.02"), D("0.00")))
        postings = read_postings(self.store)
        self.assertEqual([p["posted_on"] for p in postings], ["2026-01-01", "2026-02-01"])
        self.assertEqual(postings[0]["splits"],
                         [[INTEREST, "10.00"], [LIABILITY, "497.51"], [BANK, "-507.51"]])
        self.assertEqual(postings[1]["splits"],
                         [[INTEREST, "5.02"], [LIABILITY, "502.49"], [BANK, "-507.51"]])
        for posting in postings:
            self.assertEqual(sum(D(v) for _, v in posting["splits"]), D("0.00"))
        again = lease_store.post_lease_payments(self.store, lease["lease_id"], "2026-02-28",
                                                service=self.service)
        self.assertEqual((again["posted"], again["already_posted"], again["total"]), (0, 2, D("0.00")))
        self.assertEqual(len(read_postings(self.store)), 2)
        with self.assertRaises(LeaseStoreError):
            lease_store.set_lease_finance_terms(self.store, lease["lease_id"], "6", "Changed after posting")

    def test_finance_lease_modification_event_flows_into_split_and_posting(self):
        lease = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], term_months="3", monthly_payment="600.00",
            posting_accounts=self.accounts,
            events=[{"kind": "modification", "effective_date": "2026-02-01",
                     "monthly_payment": "414.10", "new_end_date": "2026-02-01",
                     "source": "Synthetic signed amendment 1"}]))
        lease_store.set_lease_finance_terms(self.store, lease["lease_id"], "12",
                                            "Owner finance lease policy (synthetic)")
        split = lease_store.finance_lease_schedule_for(self.store, lease["lease_id"])
        self.assertEqual([(row.date, row.payment, row.interest, row.principal, row.closing_liability)
                          for row in split["rows"]],
                         [("2026-01-01", D("600.00"), D("10.00"), D("590.00"), D("410.00")),
                          ("2026-02-01", D("414.10"), D("4.10"), D("410.00"), D("0.00"))])
        self.assertEqual([row.source for row in split["rows"]],
                         ["scheduled", "Synthetic signed amendment 1"])
        result = lease_store.post_lease_payments(self.store, lease["lease_id"], "2026-02-28",
                                                 service=self.service)
        self.assertEqual((result["posted"], result["total"]), (2, D("1014.10")))
        postings = read_postings(self.store)
        self.assertEqual([p["posted_on"] for p in postings], ["2026-01-01", "2026-02-01"])
        self.assertEqual(postings[0]["splits"],
                         [[INTEREST, "10.00"], [LIABILITY, "590.00"], [BANK, "-600.00"]])
        self.assertEqual(postings[1]["splits"],
                         [[INTEREST, "4.10"], [LIABILITY, "410.00"], [BANK, "-414.10"]])

    def test_old_saved_lease_loads_empty_finance_fields(self):
        old = {"lease_id": "old-1", "name": "Old lease", "lessor": "", "start_date": "2026-01-01",
               "term_months": 2, "economic_life_months": 60, "pv_of_payments": "100.00",
               "fair_value": "1000.00", "monthly_payment": "10.00", "transfers_ownership": False,
               "purchase_option_reasonably_certain": False, "rule_id": self.rule["rule_id"], "note": ""}
        update_group(self.store, "leases", dict, lambda _old: (
            {"rules": [lease_store._encode_rule(self.rule)], "leases": [old]}, None))
        loaded = lease_store.list_leases(self.store)[0]
        self.assertEqual((loaded["finance_rate_annual"], loaded["finance_policy_reference"]), ("", ""))


if __name__ == "__main__":
    unittest.main()
