"""Estimates: records group estimates, validation, numbering, status rules and convert-to-invoice."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import estimate_store, party_book
from aera.company import CompanyService
from aera.company_records import load_state
from aera.estimate_store import EstimateStoreError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def fields(**overrides):
    base = {"customer_id": "", "date": "2026-03-01", "expiry_date": "2026-03-31", "terms": "Net 30",
            "lines": [{"description": "Synthetic work", "amount": "60.00"},
                      {"description": "Synthetic parts", "amount": "40.00"}],
            "note": "Synthetic quote"}
    base.update(overrides)
    return base


class EstimateStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Estimates")
        self.store = CompanyStore(self.path)
        self.customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Customer"})
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor"})

    def _create(self, **overrides):
        values = fields(customer_id=self.customer["id"])
        values.update(overrides)
        return estimate_store.create_estimate(self.store, values)

    def test_validation_refusals(self):
        bad_cases = [
            {"customer_id": ""}, {"customer_id": "missing"}, {"customer_id": self.vendor["id"]},
            {"date": "bad"}, {"expiry_date": "2026-02-01"}, {"lines": []},
            {"lines": [{"description": "", "amount": "5.00"}]},
            {"lines": [{"description": "x", "amount": "-1"}]},
            {"lines": [{"description": "x", "amount": "1.234"}]},
            {"lines": [{"description": "x", "amount": "5.00"}], "total": "6.00"},
            {"status": "sent"},
        ]
        for overrides in bad_cases:
            values = fields(customer_id=self.customer["id"])
            values.update(overrides)
            with self.assertRaises(EstimateStoreError, msg=overrides):
                estimate_store.create_estimate(self.store, values)
        self.assertEqual(estimate_store.list_estimates(self.store), [])

    def test_numbering_total_and_list(self):
        first = self._create()
        second = self._create(lines=[{"description": "Other", "amount": "0.00"}])
        self.assertEqual(first["number"], "EST-0001")
        self.assertEqual(second["number"], "EST-0002")
        self.assertEqual(first["total"], "100.00")
        self.assertEqual(first["status"], "open")
        self.assertEqual(second["total"], "0.00")
        self.assertEqual([r["number"] for r in estimate_store.list_estimates(self.store)],
                         ["EST-0001", "EST-0002"])
        # removing EST-0001 does not reuse its number
        estimate_store.remove_estimate(self.store, first["estimate_id"])
        third = self._create()
        self.assertEqual(third["number"], "EST-0003")

    def test_update_and_status_rules(self):
        record = self._create()
        updated = estimate_store.update_estimate(self.store, record["estimate_id"],
                                                 fields(customer_id=self.customer["id"],
                                                        lines=[{"description": "Changed", "amount": "12.50"}]))
        self.assertEqual(updated["total"], "12.50")
        self.assertEqual(updated["number"], "EST-0001")
        refused = estimate_store.set_status(self.store, record["estimate_id"], "refused")
        self.assertEqual(refused["status"], "refused")
        with self.assertRaises(EstimateStoreError):
            estimate_store.convert_to_invoice(self.store, record["estimate_id"])
        with self.assertRaises(EstimateStoreError):
            estimate_store.set_status(self.store, record["estimate_id"], "converted")
        with self.assertRaises(EstimateStoreError):
            estimate_store.set_status(self.store, "missing", "open")
        with self.assertRaises(EstimateStoreError):
            estimate_store.update_estimate(self.store, "missing", fields(customer_id=self.customer["id"]))

    def test_convert_to_invoice_once(self):
        record = self._create()
        invoice_id = estimate_store.convert_to_invoice(self.store, record["estimate_id"])
        docs = party_book.list_documents(self.store, "AR")
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["id"], invoice_id)
        self.assertEqual(docs[0]["total"], "100.00")
        self.assertEqual(docs[0]["party_id"], self.customer["id"])
        self.assertEqual(docs[0]["lines"], [("Synthetic work", "60.00"), ("Synthetic parts", "40.00")])
        saved = estimate_store.get_estimate(self.store, record["estimate_id"])
        self.assertEqual((saved["status"], saved["invoice_id"]), ("converted", invoice_id))
        with self.assertRaises(EstimateStoreError) as ctx:
            estimate_store.convert_to_invoice(self.store, record["estimate_id"])
        self.assertIn("already converted", str(ctx.exception))
        with self.assertRaises(EstimateStoreError):
            estimate_store.update_estimate(self.store, record["estimate_id"], fields(customer_id=self.customer["id"]))
        with self.assertRaises(EstimateStoreError):
            estimate_store.remove_estimate(self.store, record["estimate_id"])
        with self.assertRaises(EstimateStoreError):
            estimate_store.set_status(self.store, record["estimate_id"], "open")

    def test_zero_total_estimate_is_not_converted(self):
        record = self._create(lines=[{"description": "Free", "amount": "0.00"}])
        with self.assertRaises(EstimateStoreError):
            estimate_store.convert_to_invoice(self.store, record["estimate_id"])
        self.assertEqual(estimate_store.get_estimate(self.store, record["estimate_id"])["status"], "open")

    def test_round_trip_and_damaged_data(self):
        record = self._create()
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["estimates"], state["estimates"])
        self.assertEqual(encode_records(decode_records(text)), text)
        bad = load_state(self.store)
        bad["estimates"]["estimates"][0]["total"] = "999.00"
        self.store.save_records(encode_records(bad))
        with self.assertRaises(EstimateStoreError):
            estimate_store.list_estimates(self.store)
        bad = load_state(self.store)
        bad["estimates"]["estimates"][0]["extra"] = 1
        self.store.save_records(encode_records(bad))
        with self.assertRaises(EstimateStoreError):
            estimate_store.list_estimates(self.store)
        self.assertEqual(record["number"], "EST-0001")


if __name__ == "__main__":
    unittest.main()
