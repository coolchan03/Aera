"""Owners and expenses by vehicle in the Taxora export. Synthetic data only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.company_records import update_group
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import sample_company, services
from aera.ui import worksheet_logic as wl
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class OwnersAndVehiclesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())
        self.store = CompanyStore(self.ws.path)
        self.names = services.company_types(self.ws)[1]
        self.by_code = {p["description"]: p for p in read_postings(self.store)}

    def save(self, group, data):
        update_group(self.store, group, dict, lambda _c: (data, None))

    def equity(self):
        return "Opening equity"  # the sample company's owner contribution of 2025-01-02 is credited here

    def test_before_anything_is_entered_the_sections_say_why(self):
        sections = services.build_taxora_export(self.ws, 2026, "accrual")["section_status"]
        self.assertIn("Owners screen", sections["ownership"]["reason"])
        self.assertIn("named Vehicle", sections["actual_vehicle_expenses"]["reason"])

    def test_owners_and_vehicle_lines_are_sent(self):
        equity = self.equity()
        self.save("owners", {"owners": [["Pat Sample", "member", "60", "60", "60", "", "2025-01-01", "", equity, ""],
                                        ["Lee Sample", "member", "40", "40", "40", "", "2025-01-01", "", "", ""],
                                        ["Gone Sample", "member", "10", "", "", "", "2024-01-01", "2024-12-31", "", ""]]})
        self.save("mileage", {"vehicles": [["V1", "Blue van"]], "trips": [], "years": []})
        kind = services.add_tag_kind(self.ws, "Vehicle")
        materials = self.by_code["Materials on the company card"]
        line = next(i for i, (a, v) in enumerate(materials["splits"]) if D(v) > 0)
        services.set_entry_tags(self.ws, materials["command_id"], line=line, **{kind: "blue van"})
        payload = services.build_taxora_export(self.ws, 2026, "accrual")
        owners = payload["ownership"]
        self.assertEqual([o["name"] for o in owners], ["Pat Sample", "Lee Sample"])  # Gone held nothing in 2026
        self.assertEqual((owners[0]["profit_percent"], owners[0]["contributions"], owners[1]["contributions"]),
                         ("60", "0", None))  # the 25,000 contribution was in 2025
        costs = payload["actual_vehicle_expenses"]
        self.assertEqual([(c["vehicle_id"], c["amount"], c["known_vehicle"]) for c in costs],
                         [("V1", "640.75", True)])
        self.assertEqual(payload["section_status"]["ownership"]["status"], "available")
        every = wl.OwnersSheet(self.ws).rows({"owners": [["Pat", "member", "", "", "", "", "", "",
                                                                          equity, ""]]})
        self.assertEqual(every[0]["contributions"], D("25000.00"))

    def test_bad_rows_are_refused(self):
        sheet = wl.OwnersSheet(self.ws)
        for row, message in ((["A", "boss"], "kind must be"), (["A", "partner", "120"], "from 0 to 100"),
                             ([" ", "partner"], "needs a name")):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                sheet.rows({"owners": [row]})
        with self.assertRaisesRegex(ValueError, "more than 100"):
            sheet.rows({"owners": [["A", "partner", "60"], ["B", "partner", "50"]]})


if __name__ == "__main__":
    unittest.main()
