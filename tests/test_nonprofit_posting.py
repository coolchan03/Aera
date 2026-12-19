"""Opt-in ledger posting for donation gifts. Synthetic data only: the demo engine stands in for
the native engine. Each gift posts one balanced journal (debit deposit account, credit revenue
account) with a deterministic command id; a repeat adds nothing."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera import nonprofit_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.nonprofit_store import NonprofitError
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME


def donor(name="Synthetic Donor", **overrides):
    fields = {"name": name, "address": "1 Synthetic Way", "email": "donor@example.test", "phone": "555-0100"}
    fields.update(overrides)
    return fields


def gift(donor_id, **overrides):
    fields = {"donor_id": donor_id, "date": "2026-03-04", "amount": "125.00", "fund": "General",
              "restriction": "unrestricted", "method": "check", "note": "",
              "deposit_account_id": BANK, "revenue_account_id": INCOME}
    fields.update(overrides)
    return fields


class NonprofitPostingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Nonprofit Posting")
        self.store = CompanyStore(self.path)
        self.donor_id = nonprofit_store.save_donor(self.store, donor())["donor_id"]

    def _gift(self, **overrides):
        return nonprofit_store.create_gift(self.store, gift(self.donor_id, **overrides))

    def _saved(self, gift_id):
        return next(g for g in nonprofit_store.list_gifts(self.store) if g["gift_id"] == gift_id)

    def test_new_gift_starts_unposted_with_accounts_saved(self):
        saved = self._gift()
        self.assertFalse(saved["posted"])
        self.assertEqual(saved["command_id"], "")
        self.assertEqual(saved["posted_on"], "")
        self.assertEqual((saved["deposit_account_id"], saved["revenue_account_id"]), (BANK, INCOME))
        # posted flags passed at creation are ignored: a new gift always starts unposted
        injected = nonprofit_store.create_gift(
            self.store, gift(self.donor_id, posted=True, command_id="fake", posted_on="2026-03-04"))
        self.assertFalse(injected["posted"])
        self.assertEqual(injected["command_id"], "")

    def test_post_gift_posts_one_balanced_journal(self):
        saved = self._gift()
        result = nonprofit_store.post_gift(self.store, saved["gift_id"], service=self.service, actor="tester")
        metadata = CompanyStore(self.path).read().metadata
        expected_id = str(uuid5(NAMESPACE_URL, f"aera-nonprofit:{metadata['company_id']}:{saved['gift_id']}"))
        self.assertEqual(result, {"posted": True, "already_posted": False, "command_id": expected_id,
                                  "amount": D("125.00")})
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["command_id"], expected_id)
        self.assertEqual(postings[0]["posted_on"], "2026-03-04")
        self.assertEqual(postings[0]["splits"], [[BANK, "125.00"], [INCOME, "-125.00"]])
        self.assertEqual(postings[0]["description"], "Donation: Synthetic Donor - General")
        updated = self._saved(saved["gift_id"])
        self.assertTrue(updated["posted"])
        self.assertEqual(updated["command_id"], expected_id)
        self.assertEqual(updated["posted_on"], "2026-03-04")
        self.assertEqual(updated["amount"], "125.00")
        self.assertEqual(updated["receipt_number"], saved["receipt_number"])

    def test_repeat_call_posts_nothing_more(self):
        saved = self._gift()
        first = nonprofit_store.post_gift(self.store, saved["gift_id"], service=self.service)
        self.assertTrue(first["posted"])
        before = read_postings(self.store)
        again = nonprofit_store.post_gift(self.store, saved["gift_id"], service=self.service)
        self.assertEqual(again, {"posted": False, "already_posted": True,
                                 "command_id": first["command_id"], "amount": D("125.00")})
        self.assertEqual(read_postings(self.store), before)
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_missing_accounts_refused_and_nothing_posted(self):
        no_deposit = self._gift(deposit_account_id="")
        with self.assertRaises(NonprofitError) as ctx:
            nonprofit_store.post_gift(self.store, no_deposit["gift_id"], service=self.service)
        self.assertIn("deposit account", str(ctx.exception))
        no_revenue = self._gift(revenue_account_id="")
        with self.assertRaises(NonprofitError) as ctx:
            nonprofit_store.post_gift(self.store, no_revenue["gift_id"], service=self.service)
        self.assertIn("revenue account", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertFalse(self._saved(no_deposit["gift_id"])["posted"])
        self.assertFalse(self._saved(no_revenue["gift_id"])["posted"])

    def test_missing_service_and_unknown_gift_refused(self):
        saved = self._gift()
        with self.assertRaises(NonprofitError) as ctx:
            nonprofit_store.post_gift(self.store, saved["gift_id"], service=None)
        self.assertIn("No ledger engine", str(ctx.exception))
        with self.assertRaises(NonprofitError):
            nonprofit_store.post_gift(self.store, "missing", service=self.service)
        self.assertEqual(read_postings(self.store), [])
        self.assertFalse(self._saved(saved["gift_id"])["posted"])

    def test_engine_refusal_raises_and_saves_nothing(self):
        saved = self._gift()

        class Refuse:
            def post(self, path, command, **kwargs):
                raise ValueError("account is locked")

        with self.assertRaises(NonprofitError) as ctx:
            nonprofit_store.post_gift(self.store, saved["gift_id"], service=Refuse())
        self.assertIn("Posting refused: account is locked", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertFalse(self._saved(saved["gift_id"])["posted"])

    def test_set_gift_posting_accounts_and_refusal_after_posting(self):
        saved = self._gift(deposit_account_id="", revenue_account_id="")
        updated = nonprofit_store.set_gift_posting_accounts(self.store, saved["gift_id"], BANK, INCOME)
        self.assertEqual((updated["deposit_account_id"], updated["revenue_account_id"]), (BANK, INCOME))
        self.assertFalse(updated["posted"])
        changed = nonprofit_store.set_gift_posting_accounts(self.store, saved["gift_id"], INCOME, BANK)
        self.assertEqual((changed["deposit_account_id"], changed["revenue_account_id"]), (INCOME, BANK))
        with self.assertRaises(NonprofitError):
            nonprofit_store.set_gift_posting_accounts(self.store, "missing", BANK, INCOME)
        with self.assertRaises(NonprofitError):
            nonprofit_store.set_gift_posting_accounts(self.store, saved["gift_id"], "x" * 129, BANK)
        nonprofit_store.post_gift(self.store, saved["gift_id"], service=self.service)
        with self.assertRaises(NonprofitError) as ctx:
            nonprofit_store.set_gift_posting_accounts(self.store, saved["gift_id"], BANK, INCOME)
        self.assertIn("already posted", str(ctx.exception))
        self.assertEqual(self._saved(saved["gift_id"])["deposit_account_id"], INCOME)

    def test_old_saved_gift_without_posting_fields_loads_and_posts(self):
        saved = self._gift()
        state = load_state(self.store)
        old_gift = dict(state["nonprofit"]["gifts"][0])
        for key in nonprofit_store._GIFT_POSTING_FIELDS:
            old_gift.pop(key)
        self.store.save_records(encode_records({"nonprofit": {"donors": state["nonprofit"]["donors"],
                                                             "gifts": [old_gift]}}))
        loaded = nonprofit_store.list_gifts(self.store)
        self.assertEqual(len(loaded), 1)
        self.assertEqual((loaded[0]["deposit_account_id"], loaded[0]["revenue_account_id"],
                          loaded[0]["posted"], loaded[0]["command_id"], loaded[0]["posted_on"]),
                         ("", "", False, "", ""))
        self.assertEqual(loaded[0]["amount"], "125.00")
        with self.assertRaises(NonprofitError):
            nonprofit_store.post_gift(self.store, saved["gift_id"], service=self.service)
        nonprofit_store.set_gift_posting_accounts(self.store, saved["gift_id"], BANK, INCOME)
        result = nonprofit_store.post_gift(self.store, saved["gift_id"], service=self.service)
        self.assertTrue(result["posted"])
        text = encode_records(load_state(self.store))
        self.assertIn('"posted":true', text)
        self.assertEqual(encode_records(decode_records(text)), text)
        self.assertEqual(nonprofit_store.list_gifts(self.store)[0]["posted"], True)

    def test_round_trip_and_totals_still_work(self):
        first = self._gift()
        nonprofit_store.post_gift(self.store, first["gift_id"], service=self.service)
        nonprofit_store.create_gift(self.store, gift(self.donor_id, amount="25.50", fund="Building",
                                                      restriction="temporarily restricted"))
        state = {"nonprofit": {"donors": nonprofit_store.list_donors(self.store),
                               "gifts": nonprofit_store.list_gifts(self.store)}}
        text = encode_records(state)
        self.assertEqual(decode_records(text)["nonprofit"], state["nonprofit"])
        self.assertEqual(encode_records(decode_records(text)), text)
        reopened = CompanyStore(self.path)
        gifts = nonprofit_store.list_gifts(reopened)
        self.assertEqual([g["posted"] for g in gifts], [True, False])
        totals = nonprofit_store.totals_by_fund(gifts)
        self.assertEqual(totals["General"]["total"], D("125.00"))
        self.assertEqual(totals["Building"]["total"], D("25.50"))

    def test_damaged_posting_fields_are_refused(self):
        saved = self._gift()
        state = load_state(self.store)
        donors = state["nonprofit"]["donors"]
        bad = dict(saved, posted=True)  # posted without a command id
        self.store.save_records(encode_records({"nonprofit": {"donors": donors, "gifts": [bad]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)
        bad = dict(saved, posted="yes")
        self.store.save_records(encode_records({"nonprofit": {"donors": donors, "gifts": [bad]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)
        bad = dict(saved, command_id="cmd")  # not posted but carries posting details
        self.store.save_records(encode_records({"nonprofit": {"donors": donors, "gifts": [bad]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)
        bad = dict(saved, extra_field="x")
        self.store.save_records(encode_records({"nonprofit": {"donors": donors, "gifts": [bad]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)
        bad = dict(saved, posted=True, command_id="cmd", posted_on="not-a-date")
        self.store.save_records(encode_records({"nonprofit": {"donors": donors, "gifts": [bad]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)


if __name__ == "__main__":
    unittest.main()
