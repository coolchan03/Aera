"""Lease register and classification with user-supplied rules: records group leases."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import lease_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.lease_store import LeaseStoreError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def rule_fields(**overrides):
    base = {"rule_reference": "Owner policy ref 1 (synthetic)", "term_fraction_threshold": "0.75",
            "pv_fraction_threshold": "0.9", "note": "synthetic"}
    base.update(overrides)
    return base


def lease_fields(rule, **overrides):
    base = {"name": "Synthetic copier lease", "lessor": "Synthetic Leasing", "start_date": "2026-01-01",
            "term_months": "60", "economic_life_months": "60", "pv_of_payments": "900.00",
            "fair_value": "1000.00", "monthly_payment": "20.00", "transfers_ownership": False,
            "purchase_option_reasonably_certain": False, "note": ""}
    base["rule_id"] = rule
    base.update(overrides)
    return base


class LeaseStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Leases")
        self.store = CompanyStore(self.path)

    def test_rule_validation_refusals(self):
        for bad in ({"rule_reference": ""}, {"rule_reference": "x" * 201},
                    {"term_fraction_threshold": "0"}, {"term_fraction_threshold": "1"},
                    {"term_fraction_threshold": "1.5"}, {"pv_fraction_threshold": "-0.1"},
                    {"pv_fraction_threshold": "0.12345"}, {"term_fraction_threshold": "abc"},
                    {"term_fraction_threshold": True}, {"note": "x" * 301}):
            with self.assertRaises(LeaseStoreError, msg=bad):
                lease_store.make_rule(rule_fields(**bad))

    def test_lease_validation_refusals(self):
        rule = lease_store.add_rule(self.store, rule_fields())
        for bad in ({"name": ""}, {"start_date": "2026-13-01"}, {"term_months": "0"},
                    {"term_months": "601"}, {"term_months": "1.5"}, {"economic_life_months": "1201"},
                    {"pv_of_payments": "-1"}, {"pv_of_payments": "1.234"}, {"fair_value": "0"},
                    {"fair_value": ""}, {"monthly_payment": "-1"}, {"transfers_ownership": "yes"},
                    {"purchase_option_reasonably_certain": 1}, {"rule_id": ""}, {"rule_id": "missing"},
                    {"note": "x" * 301}):
            with self.assertRaises(LeaseStoreError, msg=bad):
                lease_store.add_lease(self.store, lease_fields(rule["rule_id"], **bad))

    def test_unknown_rule_refused_on_add_and_update(self):
        rule = lease_store.add_rule(self.store, rule_fields())
        with self.assertRaises(LeaseStoreError):
            lease_store.add_lease(self.store, lease_fields("no-such-rule"))
        self.assertEqual(lease_store.list_leases(self.store), ())
        saved = lease_store.add_lease(self.store, lease_fields(rule["rule_id"]))
        with self.assertRaises(LeaseStoreError):
            lease_store.update_lease(self.store, saved["lease_id"], lease_fields("no-such-rule"))

    def test_classification_uses_user_rule(self):
        rule = lease_store.add_rule(self.store, rule_fields())
        finance_term = lease_store.add_lease(self.store, lease_fields(
            rule["rule_id"], name="Term", term_months="45", economic_life_months="60",
            pv_of_payments="100.00"))
        result = lease_store.classification_for(self.store, finance_term["lease_id"])
        self.assertEqual(result["classification"], "finance")
        self.assertEqual(result["criteria_met"], ("term",))
        self.assertEqual(result["rule_reference"], "Owner policy ref 1 (synthetic)")
        finance_pv = lease_store.add_lease(self.store, lease_fields(
            rule["rule_id"], name="PV", term_months="12", pv_of_payments="900.00", fair_value="1000.00"))
        self.assertEqual(lease_store.classification_for(self.store, finance_pv["lease_id"])["criteria_met"],
                         ("present_value",))
        ownership = lease_store.add_lease(self.store, lease_fields(
            rule["rule_id"], name="Own", term_months="12", pv_of_payments="100.00",
            transfers_ownership=True))
        self.assertEqual(lease_store.classification_for(self.store, ownership["lease_id"])["criteria_met"],
                         ("ownership_transfer",))
        both = lease_store.add_lease(self.store, lease_fields(
            rule["rule_id"], name="Both", term_months="12", pv_of_payments="100.00",
            transfers_ownership=True, purchase_option_reasonably_certain=True))
        self.assertEqual(lease_store.classification_for(self.store, both["lease_id"])["criteria_met"],
                         ("ownership_transfer", "purchase_option"))
        operating = lease_store.add_lease(self.store, lease_fields(
            rule["rule_id"], name="Operating", term_months="12", economic_life_months="60",
            pv_of_payments="100.00", fair_value="1000.00"))
        self.assertEqual(lease_store.classification_for(self.store, operating["lease_id"])["classification"],
                         "operating")
        self.assertEqual(lease_store.classification_for(self.store, operating["lease_id"])["criteria_met"], ())
        all_results = lease_store.classify_all(self.store)
        self.assertEqual([item["name"] for item in all_results], ["Term", "PV", "Own", "Both", "Operating"])

    def test_changing_rule_changes_result(self):
        rule = lease_store.add_rule(self.store, rule_fields(term_fraction_threshold="0.75"))
        lease = lease_store.add_lease(self.store, lease_fields(rule["rule_id"], term_months="30",
                                                               pv_of_payments="100.00"))
        self.assertEqual(lease_store.classification_for(self.store, lease["lease_id"])["classification"],
                         "operating")
        second = lease_store.add_rule(self.store, rule_fields(rule_reference="Owner policy ref 2",
                                                              term_fraction_threshold="0.5"))
        lease_store.update_lease(self.store, lease["lease_id"],
                                 lease_fields(second["rule_id"], term_months="30", pv_of_payments="100.00"))
        result = lease_store.classification_for(self.store, lease["lease_id"])
        self.assertEqual(result["classification"], "finance")
        self.assertEqual(result["rule_reference"], "Owner policy ref 2")

    def test_rule_in_use_cannot_be_removed(self):
        rule = lease_store.add_rule(self.store, rule_fields())
        lease = lease_store.add_lease(self.store, lease_fields(rule["rule_id"]))
        with self.assertRaises(LeaseStoreError):
            lease_store.remove_rule(self.store, rule["rule_id"])
        self.assertEqual(len(lease_store.list_rules(self.store)), 1)
        lease_store.remove_lease(self.store, lease["lease_id"])
        self.assertTrue(lease_store.remove_rule(self.store, rule["rule_id"]))
        self.assertEqual(lease_store.list_rules(self.store), ())
        with self.assertRaises(LeaseStoreError):
            lease_store.remove_rule(self.store, rule["rule_id"])

    def test_round_trip_and_remove_lease(self):
        rule = lease_store.add_rule(self.store, rule_fields())
        lease = lease_store.add_lease(self.store, lease_fields(rule["rule_id"]))
        state = load_state(self.store)
        self.assertEqual(decode_records(encode_records(state))["leases"], state["leases"])
        restored = decode_records(encode_records(state))["leases"]
        decoded = lease_store._decode(restored)
        self.assertEqual(decoded["rules"][0]["term_fraction_threshold"], D("0.75"))
        self.assertEqual(decoded["leases"][0]["pv_of_payments"], D("900.00"))
        with self.assertRaises(LeaseStoreError):
            lease_store.update_lease(self.store, "missing", lease_fields(rule["rule_id"]))
        with self.assertRaises(LeaseStoreError):
            lease_store.remove_lease(self.store, "missing")
        with self.assertRaises(LeaseStoreError):
            lease_store.classification_for(self.store, "missing")
        lease_store.remove_lease(self.store, lease["lease_id"])
        self.assertEqual(lease_store.list_leases(self.store), ())

    def test_damaged_saved_data_is_refused(self):
        rule = lease_store.add_rule(self.store, rule_fields())
        lease = lease_store.add_lease(self.store, lease_fields(rule["rule_id"]))
        state = load_state(self.store)
        state["leases"]["leases"][0]["pv_of_payments"] = "bad"
        self.store.save_records(encode_records(state))
        with self.assertRaises(LeaseStoreError):
            lease_store.list_leases(self.store)
        state = load_state(self.store)
        state["leases"]["leases"][0]["extra"] = 1
        self.store.save_records(encode_records(state))
        with self.assertRaises(LeaseStoreError):
            lease_store.classify_all(self.store)
        state = load_state(self.store)
        state["leases"]["leases"][0]["rule_id"] = "gone"
        self.store.save_records(encode_records(state))
        with self.assertRaises(LeaseStoreError):
            lease_store.list_rules(self.store)
        self.assertEqual(lease["description"] if "description" in lease else lease["name"], "Synthetic copier lease")


if __name__ == "__main__":
    unittest.main()
