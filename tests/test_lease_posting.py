import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import lease_store
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.lease_store import LeaseStoreError
from aera.models import AccountView, BookView
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
EXPENSE = "d" * 32


class LeaseEngine(DemoEngine):
    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView(BANK, identity, "USD", 100, "BANK"),
            AccountView(EXPENSE, identity, "USD", 100, "EXPENSE"),
        ))


def rule_fields(**overrides):
    base = {"rule_reference": "Owner lease policy (synthetic)", "term_fraction_threshold": "0.75",
            "pv_fraction_threshold": "0.9", "note": ""}
    base.update(overrides)
    return base


def lease_fields(rule_id, **overrides):
    base = {"name": "Synthetic copier lease", "lessor": "Synthetic Leasing", "start_date": "2026-01-01",
            "term_months": "3", "economic_life_months": "60", "pv_of_payments": "100.00",
            "fair_value": "1000.00", "monthly_payment": "20.00", "transfers_ownership": False,
            "purchase_option_reasonably_certain": False, "note": "", "rule_id": rule_id}
    base.update(overrides)
    return base


class LeasePostingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(LeaseEngine())
        self.service.create(self.path, name="Synthetic Leases")
        self.store = CompanyStore(self.path)
        self.rule = lease_store.add_rule(self.store, rule_fields())
        self.accounts = {"expense_account_id": EXPENSE, "payment_account_id": BANK}

    def test_schedule_with_modification_and_termination_from_saved_lease(self):
        lease = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], term_months="5", posting_accounts=self.accounts,
            events=[{"kind": "modification", "effective_date": "2026-02-01", "monthly_payment": "25.00",
                     "source": "Amendment 1"},
                    {"kind": "termination", "effective_date": "2026-04-15", "final_payment": "5.00",
                     "source": "Termination letter"}]))
        schedule = lease_store.lease_schedule_for(self.store, lease["lease_id"])
        self.assertEqual([(r["date"], r["amount"]) for r in schedule["rows"]],
                         [("2026-01-01", D("20.00")), ("2026-02-01", D("25.00")),
                          ("2026-03-01", D("25.00")), ("2026-04-01", D("25.00")),
                          ("2026-04-15", D("5.00"))])
        self.assertEqual(schedule["total"], D("100.00"))

    def test_operating_lease_posting_is_balanced_dated_and_idempotent(self):
        lease = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], posting_accounts=self.accounts,
            events=[{"kind": "modification", "effective_date": "2026-03-01", "monthly_payment": "25.00",
                     "source": "Amendment 1"}]))
        result = lease_store.post_lease_payments(self.store, lease["lease_id"], "2026-03-31",
                                                 service=self.service)
        self.assertEqual((result["posted"], result["already_posted"], result["total"]), (3, 0, D("65.00")))
        postings = read_postings(self.store)
        self.assertEqual([p["posted_on"] for p in postings], ["2026-01-01", "2026-02-01", "2026-03-01"])
        self.assertEqual(postings[0]["splits"], [[EXPENSE, "20.00"], [BANK, "-20.00"]])
        self.assertEqual(postings[2]["splits"], [[EXPENSE, "25.00"], [BANK, "-25.00"]])
        for posting in postings:
            self.assertEqual(sum(D(v) for _, v in posting["splits"]), D("0.00"))
        again = lease_store.post_lease_payments(self.store, lease["lease_id"], "2026-03-31",
                                                service=self.service)
        self.assertEqual((again["posted"], again["already_posted"], again["total"]), (0, 3, D("0.00")))
        self.assertEqual(len(read_postings(self.store)), 3)

    def test_finance_lease_and_missing_accounts_refuse_without_posting(self):
        finance = lease_store.add_lease(self.store, lease_fields(
            self.rule["rule_id"], name="Finance synthetic", term_months="60", pv_of_payments="900.00",
            posting_accounts=self.accounts))
        before = self.store.load_records()
        with self.assertRaises(LeaseStoreError) as ctx:
            lease_store.post_lease_payments(self.store, finance["lease_id"], "2026-01-31",
                                            service=self.service)
        self.assertIn("Finance lease", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        plain = lease_store.add_lease(self.store, lease_fields(self.rule["rule_id"], name="No accounts"))
        with self.assertRaises(LeaseStoreError) as ctx:
            lease_store.post_lease_payments(self.store, plain["lease_id"], "2026-01-31",
                                            service=self.service)
        self.assertIn("lease expense account", str(ctx.exception))
        with self.assertRaises(LeaseStoreError):
            lease_store.post_lease_payments(self.store, plain["lease_id"], "2026-01-31", service=None)
        self.assertEqual(read_postings(self.store), [])

    def test_old_saved_lease_without_optional_fields_loads(self):
        old = {"lease_id": "old-1", "name": "Old lease", "lessor": "", "start_date": "2026-01-01",
               "term_months": 2, "economic_life_months": 60, "pv_of_payments": "100.00",
               "fair_value": "1000.00", "monthly_payment": "10.00", "transfers_ownership": False,
               "purchase_option_reasonably_certain": False, "rule_id": self.rule["rule_id"], "note": ""}
        update_group(self.store, "leases", dict, lambda _old: ({"rules": [lease_store._encode_rule(self.rule)],
                                                                 "leases": [old]}, None))
        loaded = lease_store.list_leases(self.store)[0]
        self.assertEqual(loaded["events"], [])
        self.assertEqual(loaded["posted_periods"], [])
        self.assertEqual(lease_store.lease_schedule_for(self.store, "old-1")["total"], D("20.00"))

    def test_removal_and_edit_refused_after_posting(self):
        lease = lease_store.add_lease(self.store, lease_fields(self.rule["rule_id"],
                                                               posting_accounts=self.accounts))
        lease_store.post_lease_payments(self.store, lease["lease_id"], "2026-01-31", service=self.service)
        before = self.store.load_records()
        with self.assertRaises(LeaseStoreError):
            lease_store.remove_lease(self.store, lease["lease_id"])
        with self.assertRaises(LeaseStoreError):
            lease_store.update_lease_events(self.store, lease["lease_id"], [])
        with self.assertRaises(LeaseStoreError):
            lease_store.set_lease_posting_accounts(self.store, lease["lease_id"], {})
        self.assertEqual(self.store.load_records(), before)


if __name__ == "__main__":
    unittest.main()
