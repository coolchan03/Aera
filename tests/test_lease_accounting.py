"""Lessee lease schedules tied to ledger entries (M14).

Every expected figure is worked out by hand in the comments from the lease terms.
"""
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from aera.lease_accounting import LeaseAccounting
from aera.leases import LeaseError
from aera.ui import entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


def office(**changes):
    terms = {"lease_id": "office", "policy": "asc842_operating", "commencement": date(2026, 1, 1),
             "payments": ("1000.00",) * 12, "timing": "arrears", "annual_rate_percent": "6",
             "source_id": "lease-agreement", "approved_by": "Alex"}
    terms.update(changes)
    return LeaseAccounting(**terms)


class ScheduleTests(unittest.TestCase):
    def test_operating_lease_schedule(self):
        # PV of 12 x 1,000 at 0.5% a month in arrears: 1,000 x (1 - 1.005^-12) / 0.005 = 11,618.93.
        # Month 1: interest 11,618.93 x 0.5% = 58.09; cost 1,000; ROU amortization 941.91;
        # liability 11,618.93 + 58.09 - 1,000 = 10,677.02.
        schedule = office().schedule()
        self.assertEqual(schedule["measurements"][0]["liability"], "11618.93")
        first, second, last = schedule["periods"][0], schedule["periods"][1], schedule["periods"][-1]
        self.assertEqual((first["interest"], first["lease_cost"], first["right_of_use_amortization"],
                          first["liability"]), ("58.09", "1000.00", "941.91", "10677.02"))
        # Month 2: 10,677.02 x 0.5% = 53.385 -> 53.39; liability 9,730.41.
        self.assertEqual((second["interest"], second["liability"]), ("53.39", "9730.41"))
        self.assertEqual((last["liability"], last["right_of_use"]), ("0.00", "0.00"))
        self.assertEqual((schedule["total_payments"], schedule["total_cost"]), ("12000.00", "12000.00"))

    def test_journals_balance_and_only_cost_is_expense(self):
        lease = office()
        self.assertEqual(lease.journal("commencement"),
                         (date(2026, 1, 1), [("right_of_use", D("11618.93")), ("liability", D("-11618.93"))]))
        self.assertEqual(dict(lease.journal("cost:1")[1]),
                         {"expense": D("1000.00"), "right_of_use": D("-941.91"), "liability": D("-58.09")})
        with self.assertRaisesRegex(LeaseError, "payment first"):
            lease.journal("payment:1")
        with self.assertRaisesRegex(LeaseError, "terms say 1000.00"):
            lease.record_payment(1, paid_on=date(2026, 1, 31), amount="999.00", source_id="bank-1")
        lease.record_payment(1, paid_on=date(2026, 1, 31), amount="1000.00", source_id="bank-1")
        self.assertEqual(lease.journal("payment:1"),
                         (date(2026, 1, 31), [("liability", D("1000.00")), ("cash", D("-1000.00"))]))
        for journal_id in ("commencement", "payment:1", "cost:1"):
            self.assertEqual(sum(value for _role, value in lease.journal(journal_id)[1]), 0)
        report = lease.reconcile_payments(date(2026, 2, 28))
        self.assertEqual(report["missing"], (2,))

    def test_modification_remeasures_at_the_revised_rate(self):
        # From month 7, 1,200 a month at 12% (1% a month): 1,200 x (1 - 1.01^-6) / 0.01 = 6,954.57.
        # The ROU asset moves by the same amount, so the remaining cost is 7,200 / 6 = 1,200 a month.
        lease = office()
        liability, _asset = lease.balances_after(6)
        lease.modify(effective_period=6, payments=("1200.00",) * 6, annual_rate_percent="12",
                     source_id="amendment-1", reason="Bigger floor", approved_by="Alex")
        schedule = lease.schedule()
        remeasure = schedule["measurements"][1]
        self.assertEqual(remeasure["liability"], "6954.57")
        self.assertEqual(D(remeasure["adjustment"]), D("6954.57") - liability)
        self.assertEqual({row["lease_cost"] for row in schedule["periods"][6:]}, {"1200.00"})
        self.assertEqual(schedule["total_cost"], "13200.00")
        with self.assertRaisesRegex(LeaseError, "already have payments or journals"):
            office().modify(effective_period=3, payments=("1.00",) * 9, annual_rate_percent="6",
                            source_id="a", reason="r", approved_by="Alex", posted=("cost:5",))
        with self.assertRaisesRegex(LeaseError, "run past the end of the lease term"):
            office().modify(effective_period=6, payments=("1200.00",) * 7, annual_rate_percent="12",
                            source_id="amendment-2", reason="Longer", approved_by="Alex")

    def test_termination_and_replay(self):
        lease = office()
        lease.record_payment(1, paid_on=date(2026, 1, 31), amount="1000.00", source_id="bank-1")
        result = lease.terminate(after_period=6, penalty="500.00", source_id="letter", reason="Moved")
        # Liability and ROU are equal for level payments in arrears, so the loss is the 500 penalty.
        self.assertEqual(result["gain_or_loss"], "-500.00")
        lines = dict(lease.journal("termination")[1])
        self.assertEqual((lines["loss"], lines["cash"]), (D("500.00"), D("-500.00")))
        again = LeaseAccounting.from_payload(lease.to_payload())
        self.assertEqual(again.to_payload(), lease.to_payload())

    def test_short_term_lease_is_straight_line_rent(self):
        # 6 x 500 paid in advance: 500 of rent each month, accrued rent nets to nothing.
        lease = office(policy="short_term_straight_line", payments=("500.00",) * 6, timing="advance",
                       annual_rate_percent=None)
        self.assertEqual({row["lease_cost"] for row in lease.schedule()["periods"]}, {"500.00"})
        self.assertEqual(dict(lease.journal("cost:1")[1]), {"expense": D("500.00"), "liability": D("-500.00")})
        with self.assertRaises(LeaseError):
            lease.journal("commencement")
        with self.assertRaises(LeaseError):
            office(policy="finance")
        with self.assertRaises(LeaseError):
            office(policy="short_term_straight_line", payments=("1.00",) * 13, annual_rate_percent=None)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "Lease.aera", "Lease", ControlledLedgerEngine())
        rows = entry_service.accounts(self.ws)
        ids = {name: identity for identity, name, _kind in rows}
        expense = next(i for i, _n, k in rows if k == "EXPENSE")
        self.accounts = {"right_of_use": ids["Equipment"], "liability": ids["Loans payable"],
                         "cash": ids["Operating bank"], "expense": expense, "loss": expense}
        services.save_new_lease(self.ws, office())

    def test_journals_post_once_and_tie_out(self):
        services.post_lease_entry(self.ws, "office", "commencement", self.accounts)
        services.record_lease_payment(self.ws, "office", 1, paid_on="2026-01-31", amount="1000.00",
                                      source_id="bank-1")
        services.post_lease_entry(self.ws, "office", "cost:1", self.accounts)
        services.post_lease_entry(self.ws, "office", "payment:1", self.accounts)
        with self.assertRaisesRegex(ValueError, "already posted"):
            services.post_lease_entry(self.ws, "office", "cost:1", self.accounts)
        row = services.lease_schedule(self.ws, "office")[0]
        self.assertEqual((row["paid_on"], row["payment_posted"], row["cost_posted"]), ("2026-01-31", True, True))
        # Liability 11,618.93 + 58.09 - 1,000 = 10,677.02; ROU 11,618.93 - 941.91 = 10,677.02.
        tie = services.lease_tie_out(self.ws, "office", 1, liability_account=self.accounts["liability"],
                                     right_of_use_account=self.accounts["right_of_use"])
        self.assertTrue(tie["reconciled"], dict(tie))
        self.assertEqual((tie["ledger_liability"], tie["ledger_right_of_use"]), ("10677.02", "10677.02"))
        posting = next(p for p in entry_service.saved_postings(self.ws) if p["description"] == "Lease office: cost:1")
        self.assertEqual({a: D(v) for a, v in posting["splits"]}[self.accounts["liability"]], D("-58.09"))
        # Months already in the books can't be changed by a modification starting before them.
        services.post_lease_entry(self.ws, "office", "cost:2", self.accounts)
        with self.assertRaisesRegex(LeaseError, "already have payments or journals"):
            services.modify_lease(self.ws, "office", effective_period=1, payments=("900.00",) * 11,
                                  annual_rate_percent="6", source_id="amend", reason="r", approved_by="Alex")

    def test_wrong_accounts_and_duplicates_are_refused(self):
        with self.assertRaisesRegex(ValueError, "right-of-use account"):
            services.post_lease_entry(self.ws, "office", "commencement",
                                      {**self.accounts, "right_of_use": self.accounts["expense"]})
        self.assertFalse(services.lease_schedule(self.ws, "office")[0]["cost_posted"])
        with self.assertRaisesRegex(ValueError, "already saved"):
            services.save_new_lease(self.ws, office())


if __name__ == "__main__":
    unittest.main()
