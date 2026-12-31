"""A vendor's bill number is accepted once per vendor."""
import unittest

import test_sales_and_statements as base
from aera.party_book import RecordError
from aera.ui import services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_same_vendor_number_is_refused(self):
        for name in ("Paper Co", "Ink Co"):
            services.save_party(self.ws, {"kind": "vendor", "name": name})
        paper, ink = (next(p["id"] for p in services.list_parties(self.ws) if p["name"] == n)
                      for n in ("Paper Co", "Ink Co"))
        first = services.create_document(self.ws, "AP", paper, "40.00", "2026-05-01", reference="INV-7")
        with self.assertRaisesRegex(RecordError, first):
            services.create_document(self.ws, "AP", paper, "40.00", "2026-05-02", reference=" inv-7 ")
        services.create_document(self.ws, "AP", ink, "40.00", "2026-05-02", reference="INV-7")
        services.create_document(self.ws, "AP", paper, "40.00", "2026-05-02")
        rows = {r["id"]: r["reference"] for r in services.list_documents(self.ws, "AP")}
        self.assertEqual(rows[first], "INV-7")
        self.assertEqual(sum(1 for r in rows.values() if r), 2)


if __name__ == "__main__":
    unittest.main()
