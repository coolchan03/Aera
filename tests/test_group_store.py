"""Persistence of M19 group records in the company file."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import group_store
from aera.funds import FundDefinition
from aera.group_store import GroupStoreError
from aera.hoa import HoaError
from aera.intercompany import Elimination, IcEntry
from aera.records_store import encode_records
from aera.storage import CompanyStore
from aera.company_records import load_state


class GroupStoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"native bytes")

    def test_funds_round_trip_duplicate_and_remove(self):
        grant = group_store.save_fund(self.store, FundDefinition("GRT", "Synthetic grant",
                                                                 "temporarily_restricted"))
        general = group_store.save_fund(self.store, {"fund_id": "GEN", "name": "General",
                                                     "restriction": "unrestricted"})
        self.assertEqual(group_store.list_funds(CompanyStore(self.path)), (grant, general))
        with self.assertRaises(GroupStoreError):
            group_store.save_fund(self.store, {"fund_id": "GRT", "name": "Duplicate",
                                               "restriction": "unrestricted"})
        with self.assertRaises(GroupStoreError):
            group_store.save_fund(self.store, {"fund_id": "BAD", "name": "Bad",
                                               "restriction": "unknown"})
        self.assertTrue(group_store.remove_fund(self.store, "GEN"))
        self.assertEqual([f.fund_id for f in group_store.list_funds(self.store)], ["GRT"])
        with self.assertRaises(GroupStoreError):
            group_store.remove_fund(self.store, "GEN")

    def test_hoa_assessments_payments_and_balances_persist(self):
        ledger = group_store.add_hoa_assessment(self.store, "Unit 1", "2026-01", "250.00", "monthly")
        ledger = group_store.add_hoa_payment(self.store, "Unit 1", "100.00", "2026-01-10", "check 55")
        self.assertEqual(ledger.balance("Unit 1"), D("150.00"))
        reopened = group_store.hoa_ledger(CompanyStore(self.path))
        self.assertEqual(reopened.balance("Unit 1"), D("150.00"))
        self.assertEqual([(e.kind, e.amount) for e in reopened.entries],
                         [("assessment", D("250.00")), ("payment", D("-100.00"))])
        with self.assertRaises(GroupStoreError):
            group_store.add_hoa_assessment(self.store, "Unit 1", "2026-01", "250.00", "again")
        with self.assertRaises(GroupStoreError):
            group_store.add_hoa_payment(self.store, "Unit 9", "10.00", "2026-01-11", "unknown")
        self.assertEqual(group_store.hoa_ledger(self.store).balance("Unit 1"), D("150.00"))

    def test_hoa_overpayment_is_saved_as_an_explicit_credit(self):
        group_store.add_hoa_assessment(self.store, "Unit 1", "2026-01", "100.00", "monthly")
        ledger = group_store.add_hoa_payment(self.store, "Unit 1", "125.00", "2026-01-05", "prepaid")
        self.assertEqual(ledger.balance("Unit 1"), D("-25.00"))
        self.assertEqual(ledger.credit_balance("Unit 1"), D("25.00"))
        self.assertEqual(group_store.hoa_ledger(self.store).credit_balance("Unit 1"), D("25.00"))

    def test_intercompany_entries_keep_currency_and_source_ids_and_refuse_bad_links(self):
        first = group_store.add_intercompany_entry(
            self.store, IcEntry("A", "B", "L1", D("100.00"), "2026-01-31", "USD", "TX-A"))
        group_store.add_intercompany_entry(
            self.store, {"entity": "B", "counterparty": "A", "link_id": "L1", "amount": "-100.00",
                         "date": "2026-01-31", "currency": "USD", "source_id": "TX-B"})
        reopened = group_store.list_intercompany_entries(CompanyStore(self.path))
        self.assertEqual(reopened[0], first)
        self.assertEqual([e.source_id for e in reopened], ["TX-A", "TX-B"])
        with self.assertRaises(GroupStoreError):
            group_store.add_intercompany_entry(
                self.store, IcEntry("A", "B", "L1", D("100.00"), "2026-01-31", "CAD", "TX-C"))
        group_store.add_intercompany_entry(
            self.store, IcEntry("C", "A", "L2", D("5.00"), "2026-01-31", "EUR", "TX-1"))
        with self.assertRaises(GroupStoreError):
            group_store.add_intercompany_entry(
                self.store, IcEntry("A", "C", "L2", D("-5.00"), "2026-01-31", "USD", "TX-4"))
        group_store.add_intercompany_entry(
            self.store, IcEntry("D", "E", "L3", D("5.00"), "2026-01-31", "EUR", "TX-2"))
        group_store.add_intercompany_entry(
            self.store, IcEntry("E", "D", "L3", D("-5.00"), "2026-01-31", "EUR", "TX-3"))
        with self.assertRaises(GroupStoreError):
            group_store.add_intercompany_entry(
                self.store, IcEntry("A", "B", "L3", D("1.00"), "2026-01-31", "EUR", "TX-5"))

    def test_eliminations_round_trip_with_reversal_metadata_and_refusals(self):
        original = Elimination("E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")},
                               "controller", "Eliminate loan", "USD", ("TX-A", "TX-B"),
                               "2026-01-31")
        replacement = Elimination("E2", {"Due from B": D("100.00"), "Due to A": D("-100.00")},
                                  "controller", "Replace loan elimination", "USD", ("TX-A", "TX-B"),
                                  "2026-02-01", reverses="E1")
        original = Elimination("E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")},
                               "controller", "Eliminate loan", "USD", ("TX-A", "TX-B"),
                               "2026-01-31", reversed_by="E2")
        saved = group_store.save_eliminations(self.store, (original, replacement))
        self.assertEqual(saved, (original, replacement))
        self.assertEqual(group_store.list_eliminations(CompanyStore(self.path)), (original, replacement))
        with self.assertRaises(GroupStoreError):
            group_store.add_elimination(self.store, Elimination("E3", {"A": D("1.00")}, "controller", "x"))
        with self.assertRaises(GroupStoreError):
            group_store.add_elimination(self.store, Elimination("E4", {"A": D("1.00"), "B": D("-1.00")},
                                                                "", "x"))
        with self.assertRaises(GroupStoreError):
            group_store.add_elimination(self.store, Elimination("E5", {"A": D("1.00"), "B": D("-1.00")},
                                                                "controller", "x", reverses="missing"))

    def test_saved_funds_drive_hoa_close_and_nonprofit_reports(self):
        from aera import fund_groups
        from aera.funds import FundLine
        group_store.save_fund(self.store, FundDefinition("RES", "Reserve", "unrestricted"))
        group_store.save_fund(self.store, FundDefinition("GRT", "Grant", "temporarily_restricted"))
        group_store.add_hoa_assessment(self.store, "Unit 1", "2026-01", "250.00", "monthly")
        closed = fund_groups.hoa_period_close_from_store(
            self.store, "2026-01", "RES", D("0.20"), D("10.00"))
        self.assertEqual(closed["owner_balances"], {"Unit 1": D("250.00")})
        self.assertEqual(closed["reserve_contributions"], D("50.00"))
        self.assertEqual(closed["reserve_balance"], D("40.00"))
        report = fund_groups.nonprofit_report_from_store(
            self.store, (FundLine("GRT", D("500.00")),), (("Donor A", "GRT", D("125.00")),))
        self.assertEqual(report["by_restriction"]["temporarily_restricted"], D("500.00"))
        self.assertEqual(report["by_donor"], {"Donor A": D("125.00")})

    def test_damaged_saved_group_records_are_refused(self):
        group_store.save_fund(self.store, FundDefinition("GEN", "General", "unrestricted"))
        state = load_state(self.store)
        state["group_records"]["funds"][0]["restriction"] = "bad"
        self.store.save_records(encode_records(state))
        with self.assertRaises(GroupStoreError):
            group_store.list_funds(self.store)
        state = load_state(self.store)
        state["group_records"] = {"unknown": []}
        self.store.save_records(encode_records(state))
        with self.assertRaises(GroupStoreError):
            group_store.list_funds(self.store)
        state = load_state(self.store)
        state["group_records"] = {"hoa_entries": [{"unit": "U1", "kind": "payment",
                                                   "date_or_period": "2026-01", "amount": "-5.00",
                                                   "reference": "x"}]}
        self.store.save_records(encode_records(state))
        with self.assertRaises(GroupStoreError):
            group_store.list_hoa_entries(self.store)


if __name__ == "__main__":
    unittest.main()
