"""Entity fund books on the HOA, nonprofit and government starter charts (M19.02 to M19.04).

Each scenario runs against a ledger double in the native worker's shape and,
when AERA_RUN_NATIVE=1 with AERA_GNUCASH_PYTHON set, against real GnuCash 5.17.
Every expected figure is worked out by hand in the comments.
"""
from datetime import date
from fractions import Fraction
import os
from pathlib import Path
import tempfile
import unittest

from aera.company import CompanyService
from aera.entity_ledgers import (DurableFundBook, DurableGovernmentBook, DurableHoaBook,
                                 EntityLedgerService, SQLiteEntityBookStore)

from test_report_gates_native import WorkerShapedLedger, _Workspace


class EntityLedgerScenarios:
    def make_engine(self, root):
        raise NotImplementedError

    def workspace(self):
        return tempfile.TemporaryDirectory()

    def company(self, root, template):
        engine = self.make_engine(root)
        company = CompanyService(engine)
        path = root / f"{template}.aera"
        store = company.create(path, name=f"Synthetic {template}", template=template)
        snapshot = store.read()
        native = engine.inspect(snapshot.native_payload, snapshot.metadata)
        codes = {row["code"]: row["id"] for row in native.details["accounts"] if row.get("code")}
        books = SQLiteEntityBookStore(root / "entity-books.sqlite")
        return company, store, path, codes, books, EntityLedgerService(company)

    @staticmethod
    def balance(company, path, account_id):
        _snapshot, native = company.inspect(path)
        total = Fraction(0)
        for transaction in native.details["transactions"]:
            for split in transaction["splits"]:
                if split["account_id"] == account_id:
                    total += Fraction(split["value"]["num"], split["value"]["denom"])
        return total

    def test_hoa_book_ties_owner_reserve_and_fund_balances(self):
        with self.workspace() as folder:
            root = Path(folder)
            company, store, path, codes, books, service = self.company(root, "hoa")
            book = DurableHoaBook.open(books, "hoa", company_id=store.read().metadata["company_id"],
                                       create=True)
            book.configure_accounts({"operating_cash": codes["1010"], "reserve_cash": codes["1030"],
                                     "receivable": codes["1100"], "assessment_income": codes["4100"],
                                     "operating_fund_balance": codes["3300"],
                                     "reserve_fund_balance": codes["3400"]})
            book.add_owner("O1", "Unit 1")
            book.add_owner("O2", "Unit 2")
            book.assess("A1", "O1", "300.00", "assess-a1", on=date(2026, 1, 1))
            book.assess("A2", "O2", "300.00", "assess-a2", on=date(2026, 1, 1))
            book.record_payment("A1", "300.00", "pay-p1", on=date(2026, 1, 10))
            book.record_payment("A2", "120.00", "pay-p2", on=date(2026, 1, 12))
            book.reverse_payment("pay-p2", "nsf-p2", on=date(2026, 1, 20))
            book.transfer_to_reserve("R1", "75.00", "reserve-r1", on=date(2026, 1, 31))
            service.post_pending(path, book, expected_generation=store.read().generation,
                                 actor="poster", approved=True)
            report = service.reconcile(path, book)
            self.assertTrue(report["reconciled"], report["problems"])
            # O1: 300 - 300 = 0; O2: 300 - 120 + 120 = 300; receivable 300.00 in total.
            owners = {row["owner_id"]: row["ledger_balance"] for row in report["owners"]}
            self.assertEqual(owners, {"O1": "0.00", "O2": "300.00"})
            self.assertTrue(all(row["tied"] for row in report["control_accounts"]))
            # Operating bank 300 + 120 - 120 - 75 = 225.00; reserve bank 75.00.
            self.assertEqual(self.balance(company, path, codes["1010"]), Fraction("225"))
            self.assertEqual(self.balance(company, path, codes["1030"]), Fraction("75"))
            self.assertEqual(self.balance(company, path, codes["3400"]), Fraction("-75"))

    def test_nonprofit_book_ties_restricted_net_assets_and_donors(self):
        with self.workspace() as folder:
            root = Path(folder)
            company, store, path, codes, books, service = self.company(root, "nonprofit")
            book = DurableFundBook.open(books, "np", company_id=store.read().metadata["company_id"],
                                        create=True)
            book.configure_accounts({"cash": codes["1010"],
                                     "contributions_with_restrictions": codes["4300"],
                                     "contributions_without_restrictions": codes["4100"],
                                     "released_with_restrictions": codes["4400"],
                                     "released_without_restrictions": codes["4410"]})
            book.add_fund("GEN", "General", "unrestricted")
            book.add_fund("SCH", "Scholarships", "restricted")
            book.record_donation("D1", "GEN", "donor-a", "500.00", "gift-d1", on=date(2026, 3, 1))
            book.record_donation("D2", "SCH", "donor-a", "1000.00", "gift-d2", on=date(2026, 3, 2))
            book.release("D2", "350.00", "Spring tuition", "release-l1", on=date(2026, 3, 15))
            book.release("D2", "100.00", "Books", "release-l2", on=date(2026, 3, 16))
            book.reverse_release("release-l2", "reverse-l2", on=date(2026, 3, 20))
            service.post_pending(path, book, expected_generation=store.read().generation,
                                 actor="poster", approved=True)
            report = service.reconcile(path, book)
            self.assertTrue(report["reconciled"], report["problems"])
            # SCH: 1,000 given, 350 + 100 - 100 released, 650.00 still restricted.
            self.assertEqual(report["net_assets_with_restrictions"]["ledger"], "650.00")
            donors = {row["donor_id"]: row for row in report["donors"]}
            self.assertEqual((donors["donor-a"]["ledger_donated"], donors["donor-a"]["ledger_released"]),
                             ("1500.00", "350.00"))
            # Released from restrictions 350 + 100 - 100 = 350 debit; bank 1,500.
            self.assertEqual(self.balance(company, path, codes["4400"]), Fraction("350"))
            self.assertEqual(self.balance(company, path, codes["4410"]), Fraction("-350"))
            self.assertEqual(self.balance(company, path, codes["1010"]), Fraction("1500"))

    def test_government_book_ties_fund_activity_and_conversion(self):
        with self.workspace() as folder:
            root = Path(folder)
            company, store, path, codes, books, service = self.company(root, "government")
            book = DurableGovernmentBook.open(books, "gov", company_id=store.read().metadata["company_id"],
                                              create=True)
            book.configure_accounts({"funds": {"GF": codes["1010"], "WTR": codes["1020"]},
                                     "activities": {"property-tax-revenue": codes["4100"],
                                                    "public-safety-expenditure": codes["5100"],
                                                    "water-charges": codes["4200"],
                                                    "water-operations": codes["5200"]}})
            book.add_fund("GF", "General fund", "governmental")
            book.add_fund("WTR", "Water utility", "proprietary")
            book.record_activity("G1", "GF", "property-tax-revenue", "10000.00", "levy-g1",
                                 on=date(2026, 4, 1))
            book.record_activity("G2", "GF", "public-safety-expenditure", "3250.75", "payroll-g2",
                                 on=date(2026, 4, 15))
            book.record_activity("W1", "WTR", "water-charges", "1800.00", "billing-w1",
                                 on=date(2026, 4, 10))
            book.reconcile_government_wide("GF", {"property-tax-revenue": "10000.00",
                                                  "public-safety-expenditure": "3250.75"},
                                           "conversion-gf", on=date(2026, 4, 30))
            service.post_pending(path, book, expected_generation=store.read().generation,
                                 actor="poster", approved=True)
            report = service.reconcile(path, book)
            self.assertTrue(report["reconciled"], report["problems"])
            funds = {row["fund_id"]: row["ledger_cash_change"] for row in report["funds"]}
            # GF cash 10,000 - 3,250.75 = 6,749.25; WTR cash 1,800.00.
            self.assertEqual(funds, {"GF": "6749.25", "WTR": "1800.00"})
            self.assertTrue(report["government_wide"][0]["ledger_matches_conversion"])
            self.assertEqual(self.balance(company, path, codes["4100"]), Fraction("-10000"))
            self.assertEqual(self.balance(company, path, codes["5100"]), Fraction("3250.75"))


class EntityLedgerDoubleTests(EntityLedgerScenarios, unittest.TestCase):
    def make_engine(self, root):
        return WorkerShapedLedger()


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
    "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class EntityLedgerNativeTests(EntityLedgerScenarios, unittest.TestCase):
    def workspace(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        return _Workspace(runtime)

    def make_engine(self, root):
        from aera.engine import GnuCashEngine
        return GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), root / "stage")


if __name__ == "__main__":
    unittest.main()
