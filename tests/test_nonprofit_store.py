"""Donor and gift records in records group nonprofit: validation, receipt numbering per year,
totals by fund and donor history. Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import nonprofit_store
from aera.company import CompanyService
from aera.nonprofit_store import NonprofitError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def donor(name="Synthetic Donor", **overrides):
    fields = {"name": name, "address": "1 Synthetic Way", "email": "donor@example.test", "phone": "555-0100"}
    fields.update(overrides)
    return fields


def gift(donor_id, **overrides):
    fields = {"donor_id": donor_id, "date": "2026-03-04", "amount": "125.00", "fund": "General",
              "restriction": "unrestricted", "method": "check", "note": ""}
    fields.update(overrides)
    return fields


class NonprofitStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Nonprofit")
        self.store = CompanyStore(self.path)

    def test_no_saved_group_is_empty(self):
        self.assertEqual(nonprofit_store.list_donors(self.store), [])
        self.assertEqual(nonprofit_store.list_gifts(self.store), [])

    def test_donor_validation_and_edit(self):
        with self.assertRaises(NonprofitError):
            nonprofit_store.save_donor(self.store, donor(name="  "))
        with self.assertRaises(NonprofitError):
            nonprofit_store.save_donor(self.store, donor(email="not-an-email"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.save_donor(self.store, donor(name="x" * 201))
        saved = nonprofit_store.save_donor(self.store, donor())
        self.assertTrue(saved["donor_id"])
        self.assertEqual(saved["email"], "donor@example.test")
        edited = nonprofit_store.save_donor(self.store, donor(name="Renamed Donor", email=""), donor_id=saved["donor_id"])
        self.assertEqual(edited["donor_id"], saved["donor_id"])
        self.assertEqual(edited["name"], "Renamed Donor")
        self.assertEqual([d["name"] for d in nonprofit_store.list_donors(self.store)], ["Renamed Donor"])
        with self.assertRaises(NonprofitError):
            nonprofit_store.save_donor(self.store, donor(), donor_id="missing")

    def test_gift_validation(self):
        saved = nonprofit_store.save_donor(self.store, donor())
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift("missing"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], amount="0"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], amount="-5.00"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], amount="1.005"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], amount="abc"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], restriction="unknown"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], method="crypto"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], date="2026-13-40"))
        with self.assertRaises(NonprofitError):
            nonprofit_store.create_gift(self.store, gift(saved["donor_id"], fund=""))
        self.assertEqual(nonprofit_store.list_gifts(self.store), [])

    def test_receipt_numbers_are_sequential_per_gift_year(self):
        donor_id = nonprofit_store.save_donor(self.store, donor())["donor_id"]
        first = nonprofit_store.create_gift(self.store, gift(donor_id, date="2026-01-10"))
        second = nonprofit_store.create_gift(self.store, gift(donor_id, date="2026-12-31"))
        other_year = nonprofit_store.create_gift(self.store, gift(donor_id, date="2025-06-01"))
        next_year = nonprofit_store.create_gift(self.store, gift(donor_id, date="2027-01-01"))
        self.assertEqual(first["receipt_number"], "R-2026-0001")
        self.assertEqual(second["receipt_number"], "R-2026-0002")
        self.assertEqual(other_year["receipt_number"], "R-2025-0001")
        self.assertEqual(next_year["receipt_number"], "R-2027-0001")
        self.assertEqual([g["receipt_number"] for g in nonprofit_store.list_gifts(self.store)],
                         ["R-2026-0001", "R-2026-0002", "R-2025-0001", "R-2027-0001"])
        self.assertEqual(len(nonprofit_store.list_gifts(self.store, donor_id)), 4)

    def test_totals_by_fund_and_donor_history(self):
        one = nonprofit_store.save_donor(self.store, donor("Donor One"))["donor_id"]
        two = nonprofit_store.save_donor(self.store, donor("Donor Two"))["donor_id"]
        nonprofit_store.create_gift(self.store, gift(one, amount="100.00", fund="General", date="2026-02-01"))
        nonprofit_store.create_gift(self.store, gift(one, amount="50.50", fund="Building",
                                                     restriction="temporarily restricted", date="2026-05-01"))
        nonprofit_store.create_gift(self.store, gift(two, amount="25.25", fund="General", date="2026-06-01"))
        nonprofit_store.create_gift(self.store, gift(one, amount="10.00", fund="General", date="2025-11-01"))
        gifts = nonprofit_store.list_gifts(self.store)
        totals = nonprofit_store.totals_by_fund(gifts)
        self.assertEqual(totals["General"], {"unrestricted": D("135.25"), "temporarily restricted": D("0"),
                                             "permanently restricted": D("0"), "total": D("135.25")})
        self.assertEqual(totals["Building"]["temporarily restricted"], D("50.50"))
        self.assertEqual(totals["Building"]["total"], D("50.50"))
        self.assertEqual([g["date"] for g in nonprofit_store.donor_gifts(gifts, one, 2026)],
                         ["2026-02-01", "2026-05-01"])
        self.assertEqual(nonprofit_store.year_totals(gifts, one, 2026), D("150.50"))
        self.assertEqual(nonprofit_store.year_totals(gifts, one, "2025"), D("10.00"))
        self.assertEqual(len(nonprofit_store.donor_gifts(gifts, two)), 1)

    def test_records_round_trip_and_persistence(self):
        donor_id = nonprofit_store.save_donor(self.store, donor())["donor_id"]
        nonprofit_store.create_gift(self.store, gift(donor_id))
        state = {"nonprofit": {"donors": nonprofit_store.list_donors(self.store),
                               "gifts": nonprofit_store.list_gifts(self.store)}}
        text = encode_records(state)
        self.assertEqual(decode_records(text)["nonprofit"], state["nonprofit"])
        self.assertEqual(encode_records(decode_records(text)), text)
        reopened = CompanyStore(self.path)
        self.assertEqual(nonprofit_store.list_donors(reopened)[0]["name"], "Synthetic Donor")
        self.assertEqual(nonprofit_store.list_gifts(reopened)[0]["receipt_number"], "R-2026-0001")

    def test_damaged_saved_records_are_refused(self):
        self.store.save_records(encode_records({"nonprofit": {"donors": "not a list", "gifts": []}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_donors(self.store)
        self.store.save_records(encode_records({"nonprofit": {"donors": [], "gifts": []}}))
        donor_id = nonprofit_store.save_donor(self.store, donor())["donor_id"]
        donors = nonprofit_store.list_donors(self.store)
        saved = nonprofit_store.create_gift(self.store, gift(donor_id))
        bad_gift = dict(saved, donor_id="missing")
        self.store.save_records(encode_records({"nonprofit": {"donors": donors, "gifts": [bad_gift]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)
        bad = dict(saved, restriction="unknown")
        self.store.save_records(encode_records({"nonprofit": {"donors": donors, "gifts": [bad]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)
        self.store.save_records(encode_records({"nonprofit": {"donors": donors,
                                                              "gifts": [saved, dict(saved, gift_id="g2")]}}))
        with self.assertRaises(NonprofitError):
            nonprofit_store.list_gifts(self.store)


if __name__ == "__main__":
    unittest.main()
