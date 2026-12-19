"""Functional expense allocation worksheet: records group functional_expenses, exact allocation math."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import functional_expenses
from aera.company import CompanyService
from aera.company_records import load_state
from aera.functional_expenses import FunctionalError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def pool_fields(**overrides):
    base = {"name": "Synthetic salaries", "amount": "100.00", "period": "2026",
            "note": "",
            "allocations": {"program": "60", "management": "25", "fundraising": "15"}}
    base.update(overrides)
    return base


class AllocationTests(unittest.TestCase):
    def test_exact_and_rounding_cases(self):
        self.assertEqual(functional_expenses.allocate("100.00", (50, 25, 25)),
                         {"program": D("50.00"), "management": D("25.00"), "fundraising": D("25.00")})
        thirds = functional_expenses.allocate("100.00", ("33.3333", "33.3333", "33.3334"))
        self.assertEqual(sum(thirds.values()), D("100.00"))
        self.assertEqual(thirds, {"program": D("33.33"), "management": D("33.33"), "fundraising": D("33.34")})
        small = functional_expenses.allocate("0.05", ("33.3333", "33.3333", "33.3334"))
        self.assertEqual(sum(small.values()), D("0.05"))
        self.assertEqual(small, {"program": D("0.02"), "management": D("0.01"), "fundraising": D("0.02")})
        zero = functional_expenses.allocate("0.00", (60, 25, 15))
        self.assertEqual(zero, {"program": D("0.00"), "management": D("0.00"), "fundraising": D("0.00")})

    def test_largest_remainder_and_tie_order(self):
        # 10.00 at roughly 1/3 each: the largest fractional remainder (fundraising) takes the leftover cent
        result = functional_expenses.allocate("10.00", ("33.3333", "33.3333", "33.3334"))
        self.assertEqual(result, {"program": D("3.33"), "management": D("3.33"), "fundraising": D("3.34")})
        # equal largest remainders: the tie goes to program, then management, then fundraising
        tied = functional_expenses.allocate("0.01", (50, 50, 0))
        self.assertEqual(tied, {"program": D("0.01"), "management": D("0.00"), "fundraising": D("0.00")})
        second = functional_expenses.allocate("0.01", (0, 50, 50))
        self.assertEqual(second, {"program": D("0.00"), "management": D("0.01"), "fundraising": D("0.00")})
        self.assertEqual(sum(functional_expenses.allocate("12.34", ("17.2", "41.9", "40.9")).values()), D("12.34"))
        self.assertEqual(sum(functional_expenses.allocate("999.99", ("1", "1", "98")).values()), D("999.99"))

    def test_allocate_refusals(self):
        with self.assertRaises(FunctionalError):
            functional_expenses.allocate("10.00", (50, 40, 5))
        with self.assertRaises(FunctionalError):
            functional_expenses.allocate("-1", (50, 25, 25))
        with self.assertRaises(FunctionalError):
            functional_expenses.allocate("10.001", (50, 25, 25))
        with self.assertRaises(FunctionalError):
            functional_expenses.allocate("10.00", (101, 0, 0))
        with self.assertRaises(FunctionalError):
            functional_expenses.allocate("10.00", ("33.33333", "33.33333", "33.33334"))


class FunctionalStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Functional")
        self.store = CompanyStore(self.path)

    def test_validation_refusals(self):
        for bad in ({"name": ""}, {"amount": "-1"}, {"amount": "1.234"}, {"amount": "abc"},
                    {"allocations": {"program": "50", "management": "25", "fundraising": "20"}},
                    {"allocations": {"program": "50", "management": "50"}},
                    {"allocations": {"program": "100.0001", "management": "0", "fundraising": "0"}},
                    {"allocations": {"program": "-1", "management": "101", "fundraising": "0"}},
                    {"allocations": "text"}):
            with self.assertRaises(FunctionalError, msg=bad):
                functional_expenses.make_pool(pool_fields(**bad))
        # a missing function is refused even if the rest add up
        with self.assertRaises(FunctionalError):
            functional_expenses.make_pool(pool_fields(allocations={"program": "100"}))

    def test_allocation_entry_forms(self):
        listed = functional_expenses.make_pool(pool_fields(allocations=[
            {"function": "program", "percent": "60"}, {"function": "management", "percent": "25"},
            {"function": "fundraising", "percent": "15"}]))
        self.assertEqual(listed["allocations"]["program"], D("60.0000"))
        sequence = functional_expenses.make_pool(pool_fields(allocations=("60", "25", "15")))
        self.assertEqual(sequence["allocations"], listed["allocations"])
        wrong_order = [{"function": "management", "percent": "25"},
                       {"function": "program", "percent": "60"},
                       {"function": "fundraising", "percent": "15"}]
        with self.assertRaises(FunctionalError):
            functional_expenses.make_pool(pool_fields(allocations=wrong_order))

    def test_crud_round_trip_and_damaged_data(self):
        saved = functional_expenses.add_pool(self.store, pool_fields())
        self.assertEqual(functional_expenses.list_pools(self.store), (saved,))
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["functional_expenses"], state["functional_expenses"])
        self.assertEqual(encode_records(decode_records(text)), text)
        updated = functional_expenses.update_pool(self.store, saved["pool_id"], pool_fields(amount="250.50"))
        self.assertEqual(updated["amount"], D("250.50"))
        with self.assertRaises(FunctionalError):
            functional_expenses.update_pool(self.store, "missing", pool_fields())
        functional_expenses.remove_pool(self.store, saved["pool_id"])
        self.assertEqual(functional_expenses.list_pools(self.store), ())
        with self.assertRaises(FunctionalError):
            functional_expenses.remove_pool(self.store, "missing")
        with self.assertRaises(FunctionalError):
            functional_expenses.remove_pool(self.store, "missing")
        # damaged saved data
        functional_expenses.add_pool(self.store, pool_fields())
        state = load_state(self.store)
        state["functional_expenses"]["pools"][0]["amount"] = "1.234"
        self.store.save_records(encode_records(state))
        with self.assertRaises(FunctionalError):
            functional_expenses.list_pools(self.store)
        state = load_state(self.store)
        state["functional_expenses"]["pools"][0] = "not-a-pool"
        self.store.save_records(encode_records(state))
        with self.assertRaises(FunctionalError):
            functional_expenses.list_pools(self.store)

    def test_summary_period_filter_totals_and_csv(self):
        functional_expenses.add_pool(self.store, pool_fields(amount="100.00", period="2026"))
        functional_expenses.add_pool(self.store, pool_fields(name="Synthetic rent", amount="50.00",
                                                             period="2026-Q1",
                                                             allocations={"program": "100", "management": "0",
                                                                          "fundraising": "0"}))
        whole = functional_expenses.summary(self.store)
        self.assertEqual(len(whole["rows"]), 2)
        self.assertEqual(whole["totals"]["amount"], D("150.00"))
        self.assertEqual(whole["totals"]["program"], D("110.00"))
        self.assertEqual(whole["totals"]["management"], D("25.00"))
        self.assertEqual(whole["totals"]["fundraising"], D("15.00"))
        self.assertEqual(whole["percent_of_total"]["program"], D("73.33"))
        year = functional_expenses.summary(self.store, "2026")
        self.assertEqual(len(year["rows"]), 1)
        self.assertEqual(year["totals"]["amount"], D("100.00"))
        self.assertEqual(year["percent_of_total"]["program"], D("60.00"))
        quarter = functional_expenses.summary(self.store, "2026-Q1")
        self.assertEqual(quarter["totals"]["program"], D("50.00"))
        self.assertEqual(functional_expenses.summary(self.store, "2025")["rows"], [])
        empty = functional_expenses.summary(self.store, "2025")
        self.assertEqual(empty["totals"]["amount"], D("0.00"))
        self.assertEqual(empty["percent_of_total"], {"program": D("0.00"), "management": D("0.00"),
                                                     "fundraising": D("0.00")})
        text = functional_expenses.summary_csv(whole)
        lines = text.splitlines()
        self.assertEqual(lines[0], "Pool,Period,Amount,Program %,Program,Management %,Management,"
                                   "Fundraising %,Fundraising")
        self.assertEqual(lines[1], "Synthetic salaries,2026,100.00,60.0000,60.00,25.0000,25.00,"
                                   "15.0000,15.00")
        self.assertEqual(lines[-1], "TOTAL,,150.00,,110.00,,25.00,,15.00")
        self.assertTrue(text.endswith("\n"))

    def test_zero_amount_pool_and_summary(self):
        functional_expenses.add_pool(self.store, pool_fields(amount="0"))
        data = functional_expenses.summary(self.store)
        self.assertEqual(data["totals"]["amount"], D("0.00"))
        self.assertEqual(data["percent_of_total"]["program"], D("0.00"))
        self.assertEqual(data["rows"][0]["amounts"], {"program": D("0.00"), "management": D("0.00"),
                                                      "fundraising": D("0.00")})


if __name__ == "__main__":
    unittest.main()
