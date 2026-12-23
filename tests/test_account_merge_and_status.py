"""Merging accounts, inactive accounts and contacts, and reversed import signs. Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from aera import bank_file_import, bank_review, list_status
from aera.company_records import load_state, update_group
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

MAPPING = {"name": "card", "fields": {"date": "Date", "payee": "Description", "amount": "Amount"}}
CARD = (b"Date,Description,Amount\n2026-03-01,Example Fuel,54.20\n2026-03-02,Example Cafe,8.00\n"
        b"2026-03-05,Payment thank you,-62.20\n")


class Company(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = ControlledLedgerEngine()
        self.ws = services.create_company(Path(folder.name) / "Merge.aera", "Merge synthetic", self.engine)
        self.store = CompanyStore(self.ws.path)
        self.root = services.read_accounts(self.ws)["chart"]["root_id"]
        self.bank = self.account("Checking A", "BANK")
        self.other = self.account("Checking B", "BANK")
        self.fuel = self.account("Fuel synthetic", "EXPENSE")

    def account(self, name, kind):
        return services.change_account(self.ws, "create", name=name, account_type=kind,
                                       parent_id=self.root).native_transaction_id

    def post(self, day, amount, account, other):
        entry_service.post_command(self.ws, entry_service.new_register_command(
            self.ws, account, other, day, "Synthetic", Decimal(amount), None))

    def pickable(self):
        return {identity for identity, _n, _t in entry_service.accounts(self.ws)}


class MergeTests(Company):
    def test_every_reference_moves_even_for_the_bank_feed_account(self):
        self.post("2026-03-01", "10.00", self.bank, self.fuel)
        services.import_bank_file(self.ws, CARD, "a.csv", bank_account_id=self.bank, granted_by="t", mapping=MAPPING)
        services.save_budget_rows(self.ws, "B", [(self.bank, "2026-01", "5.00"), (self.other, "2026-01", "7.00")])
        services.merge_accounts(self.ws, self.bank, self.other)
        names = services.read_accounts(self.ws)["names"]
        self.assertNotIn(self.bank, names)
        self.assertEqual(names[self.other], "Checking B")
        self.assertEqual({a for p in read_postings(self.store) for a, _v in p["splits"]}, {self.other, self.fuel})
        self.assertEqual(bank_review.read_book(self.store).bank_account_id, self.other)
        self.assertEqual(load_state(self.store)["budgets"].versions[-1].lines[(self.other, "2026-01")], Decimal("12.00"))
        self.assertNotIn(self.bank, self.store.load_records())

    def test_refusals_change_nothing(self):
        before = self.store.load_records()
        assets = next(a["account_id"] for a in services.read_accounts(self.ws)["chart"]["accounts"]
                      if a["placeholder"])
        for source, target in ((self.bank, self.bank), (self.bank, self.fuel), (self.bank, "0" * 31 + "1"),
                               (self.bank, assets)):
            with self.assertRaises(ValueError):
                services.merge_accounts(self.ws, source, target)
        self.assertEqual(self.store.load_records(), before)

    def test_an_inactive_account_can_be_merged_away(self):
        services.set_account_active(self.ws, self.bank, False)
        services.merge_accounts(self.ws, self.bank, self.other)
        self.assertNotIn(self.bank, list_status.inactive(self.store, "accounts"))


class InactiveTests(Company):
    def test_closing_entry_is_dated_the_last_transaction_not_today(self):
        equity = self.account("Closed balances", "EQUITY")
        self.post("2026-03-01", "10.00", self.bank, self.fuel)
        self.post("2026-04-09", "15.00", self.bank, self.fuel)
        self.assertEqual(services.account_closing(self.ws, self.bank)["last"], "2026-04-09")
        services.set_account_active(self.ws, self.bank, False, close_to=equity)
        closing = read_postings(self.store)[-1]
        self.assertEqual(closing["posted_on"], "2026-04-09")
        self.assertEqual({a: Decimal(v) for a, v in closing["splits"]}, {self.bank: Decimal("-25"), equity: Decimal("25")})
        self.assertEqual(list_status.inactive(self.store, "accounts"), {self.bank: "2026-04-09"})

    def test_inactive_accounts_are_not_offered_or_accepted_until_reactivated(self):
        services.set_account_active(self.ws, self.fuel, False)
        self.assertNotIn(self.fuel, self.pickable())
        self.assertIn(self.fuel, entry_service.account_names(self.ws))
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.post("2026-05-01", "1.00", self.bank, self.fuel)
        services.import_bank_file(self.ws, CARD, "a.csv", bank_account_id=self.bank, granted_by="t", mapping=MAPPING)
        line = bank_review.read_book(self.store).lines[0].provider_id
        with self.assertRaisesRegex(ValueError, "inactive"):
            services.bank_categorise(self.ws, line, self.fuel)
        services.set_account_active(self.ws, self.fuel, True)
        self.assertIn(self.fuel, self.pickable())
        services.bank_categorise(self.ws, line, self.fuel)

    def test_group_accounts_are_not_offered(self):
        groups = {a["account_id"] for a in services.read_accounts(self.ws)["chart"]["accounts"] if a["placeholder"]}
        self.assertTrue(groups)
        self.assertFalse(groups & self.pickable())

    def test_an_inactive_vendor_is_not_offered_and_gets_no_new_bill(self):
        party = services.save_party(self.ws, {"kind": "vendor", "name": "Old Vendor"})["id"]
        services.set_party_active(self.ws, party, False)
        self.assertEqual(services.list_parties(self.ws, active_only=True), [])
        self.assertEqual(len(services.list_parties(self.ws)), 1)
        with self.assertRaisesRegex(ValueError, "inactive"):
            services.create_document(self.ws, "AP", party, "5.00", "2026-05-01")


class ReversedSignTests(Company):
    def setUp(self):
        super().setUp()
        self.card = self.account("Card synthetic", "CREDIT")

    def load(self, **options):
        return services.import_bank_file(self.ws, CARD, "card.csv", bank_account_id=self.card, granted_by="t",
                                         mapping=MAPPING, **options)

    def amounts(self):
        return [str(line.amount) for line in bank_review.read_book(self.store).lines]

    def test_a_card_file_with_positive_charges_is_recognised(self):
        self.assertTrue(services.import_sign_advice(self.ws, CARD, "card.csv", self.card, mapping=MAPPING)["reversed"])
        self.assertFalse(services.import_sign_advice(self.ws, CARD, "card.csv", self.bank, mapping=MAPPING)["reversed"])
        normal = CARD.replace(b"-62", b"62").replace(b",54", b",-54").replace(b",8", b",-8")
        self.assertFalse(services.import_sign_advice(self.ws, normal, "c.csv", self.card, mapping=MAPPING)["reversed"])

    def test_reversing_is_remembered_and_reimport_adds_nothing(self):
        self.load(reverse=True)
        self.assertEqual(self.amounts(), ["-54.20", "-8.00", "62.20"])
        again = self.load()
        self.assertEqual((again["added"], again["changed_needs_review"]), (0, 0))

    def test_lines_already_imported_can_be_reversed_unless_they_are_in_the_books(self):
        self.load(reverse=False)
        first = bank_review.read_book(self.store).lines[0].provider_id
        services.bank_categorise(self.ws, first, self.fuel)
        services.bank_post(self.ws, first, actor="t")
        self.assertEqual(services.reverse_bank_signs(self.ws), 2)
        self.assertEqual(self.amounts(), ["54.20", "-8.00", "62.20"])
        self.assertEqual(self.load()["added"], 0)


if __name__ == "__main__":
    unittest.main()
