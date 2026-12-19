"""HR employee directory and PTO ledger: records group hr, exact hours, balance rules."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import hr_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.hr_store import HrError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def employee_fields(**overrides):
    base = {"name": "Synthetic Employee", "role": "Clerk", "start_date": "2026-01-05", "end_date": "",
            "email": "synthetic@example.com", "phone": "(555) 010-2000", "status": "active",
            "note": ""}
    base.update(overrides)
    return base


def pto_fields(employee_id, **overrides):
    base = {"employee_id": employee_id, "date": "2026-02-01", "kind": "accrual", "hours": "8.00",
            "note": ""}
    base.update(overrides)
    return base


class HrStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic HR")
        self.store = CompanyStore(self.path)

    def _employee(self, **overrides):
        return hr_store.add_employee(self.store, employee_fields(**overrides))

    def test_employee_validation_refusals(self):
        for bad in ({"name": ""}, {"name": "x" * 201}, {"start_date": "2026-13-01"},
                    {"start_date": ""}, {"end_date": "2026-01-04"}, {"email": "bad-email"},
                    {"phone": "abc"}, {"status": "gone"}, {"role": "x" * 121}, {"note": "x" * 301}):
            with self.assertRaises(HrError, msg=bad):
                hr_store.add_employee(self.store, employee_fields(**bad))
        self.assertEqual(hr_store.list_employees(self.store), [])

    def test_pto_validation_refusals(self):
        employee = self._employee()
        for bad in ({"date": "bad"}, {"kind": "other"}, {"hours": "0"}, {"hours": "-1"},
                    {"hours": "1.234"}, {"hours": "abc"}, {"hours": True},
                    {"kind": "used", "hours": "0"}):
            with self.assertRaises(HrError, msg=bad):
                hr_store.add_pto(self.store, pto_fields(employee["employee_id"], **bad))
        for employee_id in ("", "missing"):
            with self.assertRaises(HrError, msg=employee_id):
                hr_store.add_pto(self.store, {"employee_id": employee_id, "date": "2026-02-01",
                                              "kind": "accrual", "hours": "1.00", "note": ""})
        self.assertEqual(hr_store.list_pto(self.store), [])

    def test_balance_math_with_accrual_used_and_adjustment(self):
        employee = self._employee()
        eid = employee["employee_id"]
        hr_store.add_pto(self.store, pto_fields(eid, date="2026-01-31", kind="accrual", hours="10.00"))
        hr_store.add_pto(self.store, pto_fields(eid, date="2026-02-02", kind="used", hours="3.50"))
        hr_store.add_pto(self.store, pto_fields(eid, date="2026-02-03", kind="adjustment", hours="1.25"))
        hr_store.add_pto(self.store, pto_fields(eid, date="2026-02-04", kind="adjustment", hours="-0.75"))
        self.assertEqual(hr_store.pto_balance(self.store, eid), D("7.00"))
        entries = hr_store.list_pto(self.store, eid)
        self.assertEqual(entries[1]["hours"], D("-3.50"))
        self.assertEqual(sum(e["hours"] for e in entries), D("7.00"))

    def test_used_entry_cannot_take_balance_below_zero(self):
        eid = self._employee()["employee_id"]
        hr_store.add_pto(self.store, pto_fields(eid, hours="8.00"))
        with self.assertRaises(HrError) as ctx:
            hr_store.add_pto(self.store, pto_fields(eid, kind="used", hours="8.01"))
        self.assertIn("below zero", str(ctx.exception))
        self.assertEqual(hr_store.pto_balance(self.store, eid), D("8.00"))
        hr_store.add_pto(self.store, pto_fields(eid, kind="used", hours="8.00"))
        self.assertEqual(hr_store.pto_balance(self.store, eid), D("0.00"))

    def test_balance_uses_date_order_then_saved_order(self):
        eid = self._employee()["employee_id"]
        # A later-dated accrual entered first does not let an earlier-dated used entry pass.
        hr_store.add_pto(self.store, pto_fields(eid, date="2026-03-01", kind="accrual", hours="8.00"))
        self.assertEqual(hr_store.pto_balance(self.store, eid), D("8.00"))
        # same-date entries keep saved order: accrual then used is fine
        hr_store.add_pto(self.store, pto_fields(eid, date="2026-03-01", kind="used", hours="4.00"))
        self.assertEqual(hr_store.pto_balance(self.store, eid), D("4.00"))
        # removing the accrual would make a used entry go below zero in date order
        accrual_id = hr_store.list_pto(self.store, eid)[0]["pto_id"]
        with self.assertRaises(HrError):
            hr_store.remove_pto(self.store, accrual_id)
        # an earlier-dated used entry must be covered by an earlier accrual
        eid2 = self._employee(name="Second Synthetic")["employee_id"]
        with self.assertRaises(HrError):
            hr_store.add_pto(self.store, pto_fields(eid2, date="2026-01-01", kind="used", hours="1.00"))
        hr_store.add_pto(self.store, pto_fields(eid2, date="2026-01-01", kind="accrual", hours="2.00"))
        hr_store.add_pto(self.store, pto_fields(eid2, date="2026-01-01", kind="used", hours="1.00"))
        self.assertEqual(hr_store.pto_balance(self.store, eid2), D("1.00"))

    def test_summary_sorted_by_name_and_optional_filter(self):
        zed = self._employee(name="zed synthetic")
        amy = self._employee(name="Amy Synthetic")
        bob = self._employee(name="bob synthetic", status="inactive")
        hr_store.add_pto(self.store, pto_fields(zed["employee_id"], hours="2.50"))
        hr_store.add_pto(self.store, pto_fields(amy["employee_id"], hours="10.00"))
        hr_store.add_pto(self.store, pto_fields(amy["employee_id"], kind="used", hours="4.00"))
        rows = hr_store.pto_summary(self.store)
        self.assertEqual([r["name"] for r in rows], ["Amy Synthetic", "bob synthetic", "zed synthetic"])
        self.assertEqual((rows[0]["accrued"], rows[0]["used"], rows[0]["adjusted"], rows[0]["balance"]),
                         (D("10.00"), D("4.00"), D("0.00"), D("6.00")))
        self.assertEqual(rows[1]["balance"], D("0.00"))
        self.assertEqual(rows[1]["status"], "inactive")
        one = hr_store.pto_summary(self.store, zed["employee_id"])
        self.assertEqual(len(one), 1)
        self.assertEqual(one[0]["balance"], D("2.50"))
        with self.assertRaises(HrError):
            hr_store.pto_summary(self.store, "missing")

    def test_update_status_and_removal_rules(self):
        employee = self._employee()
        eid = employee["employee_id"]
        updated = hr_store.update_employee(self.store, eid, employee_fields(name="Renamed Synthetic", role="Lead"))
        self.assertEqual((updated["employee_id"], updated["name"], updated["role"]),
                         (eid, "Renamed Synthetic", "Lead"))
        changed = hr_store.set_employee_status(self.store, eid, "inactive")
        self.assertEqual(changed["status"], "inactive")
        with self.assertRaises(HrError):
            hr_store.set_employee_status(self.store, eid, "gone")
        with self.assertRaises(HrError):
            hr_store.update_employee(self.store, "missing", employee_fields())
        entry = hr_store.add_pto(self.store, pto_fields(eid))
        with self.assertRaises(HrError) as ctx:
            hr_store.remove_employee(self.store, eid)
        self.assertIn("PTO entries", str(ctx.exception))
        hr_store.remove_pto(self.store, entry["pto_id"])
        self.assertEqual(hr_store.remove_employee(self.store, eid), [])
        self.assertEqual(hr_store.list_employees(self.store), [])
        with self.assertRaises(HrError):
            hr_store.remove_pto(self.store, "missing")

    def test_round_trip_and_damaged_saved_data(self):
        employee = self._employee()
        eid = employee["employee_id"]
        hr_store.add_pto(self.store, pto_fields(eid, hours="8.00"))
        hr_store.add_pto(self.store, pto_fields(eid, kind="used", hours="2.25"))
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["hr"], state["hr"])
        self.assertEqual(encode_records(decode_records(text)), text)

        for damage in ("bad_hours", "extra_key", "bad_employee", "bad_pto_employee", "dup", "shape"):
            bad = load_state(self.store)
            if damage == "bad_hours":
                bad["hr"]["pto"][0]["hours"] = "not-hours"
            elif damage == "extra_key":
                bad["hr"]["employees"][0]["extra"] = 1
            elif damage == "bad_employee":
                bad["hr"]["employees"][0]["status"] = "gone"
            elif damage == "bad_pto_employee":
                bad["hr"]["pto"][0]["employee_id"] = "missing"
            elif damage == "dup":
                bad["hr"]["employees"].append(dict(bad["hr"]["employees"][0]))
            elif damage == "shape":
                bad["hr"] = []
            self.store.save_records(encode_records(bad))
            with self.assertRaises(HrError, msg=damage):
                hr_store.list_employees(self.store)
            if damage != "shape":
                with self.assertRaises(HrError, msg=damage):
                    hr_store.list_pto(self.store)
        self.assertEqual(employee["employee_id"], eid)


if __name__ == "__main__":
    unittest.main()
