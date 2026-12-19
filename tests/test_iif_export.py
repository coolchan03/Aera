"""IIF export from the saved company file: header, chart, parties, postings and round trip."""
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aera import party_book
from aera.company_records import update_group
from aera.iif_export import TransferError, export_iif, write_iif
from aera.imports import parse_iif
from aera.storage import CompanyStore

CHART = {
    "root_id": "root",
    "accounts": [
        {"account_id": "bank", "name": "Checking", "code": "1000", "account_type": "BANK",
         "parent_id": "root", "placeholder": False},
        {"account_id": "income", "name": "Sales", "code": "4000", "account_type": "INCOME",
         "parent_id": "root", "placeholder": False},
        {"account_id": "odd", "name": "Odd account", "code": "", "account_type": "SPECIAL",
         "parent_id": "root", "placeholder": False},
    ],
    "cash_accounts": ["bank"],
}
POSTINGS = [
    {"command_id": "c1", "posted_on": "2026-01-10", "description": "Synthetic receipt",
     "splits": [["bank", "125.25"], ["income", "-125.25"]]},
    {"command_id": "c2", "posted_on": "2026-02-05", "description": "Synthetic rent",
     "splits": [["income", "10.00"], ["bank", "-10.00"], ["odd", "0.00"]]},
]


def new_store(folder):
    path = Path(folder) / f"synthetic-{uuid4().hex}.aera"
    CompanyStore.create(path, {"company_id": "11111111-1111-1111-1111-111111111111"},
                        b"synthetic native bytes")
    return CompanyStore(path)


class IifExportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)

    def test_empty_company_gives_header_and_empty_list_blocks(self):
        text = export_iif(self.store)
        self.assertTrue(text.endswith("\n"))
        lines = text.splitlines()
        self.assertEqual(lines[0], "!HDR\tPROD\tAera\tVER\t1\tREV\t1\tUNIQID\t11111111-1111-1111-1111-111111111111")
        self.assertIn("!CUST\tNAME\tADDR1\tPHONE1\tEMAIL\tTERMS", lines)
        self.assertIn("ENDCUST", lines)
        self.assertIn("!VEND\tNAME\tADDR1\tPHONE1\tEMAIL\tTERMS", lines)
        self.assertIn("ENDVEND", lines)
        self.assertFalse(any(line.startswith("!ACCN") for line in lines))
        self.assertFalse(any(line.startswith("!TRNS") for line in lines))

    def test_chart_parties_and_postings_are_written_deterministically(self):
        update_group(self.store, "chart", dict, lambda _old: (CHART, None))
        update_group(self.store, "postings", list, lambda _old: (POSTINGS, None))
        party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Customer",
                                           "address": "1 Test Way", "email": "c@example.test",
                                           "phone": "555-0100", "default_terms": "Net 30"})
        party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor"})
        text = export_iif(self.store)
        self.assertEqual(text, export_iif(self.store))
        lines = text.splitlines()
        self.assertIn("!ACCN\tNAME\tACCTTYPE\tACCNUM", lines)
        self.assertIn("ACCN\tChecking\tBank\t1000", lines)
        self.assertIn("ACCN\tSales\tIncome\t4000", lines)
        self.assertIn("ACCN\tOdd account\tSPECIAL\t", lines)
        self.assertIn("ACCN\tChecking\tBank\t1000", lines)
        self.assertIn("CUST\tSynthetic Customer\t1 Test Way\t555-0100\tc@example.test\tNet 30", lines)
        self.assertIn("VEND\tSynthetic Vendor\t\t\t\t", lines)
        self.assertIn("ENDACCN", lines)
        self.assertIn("!TRNS\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\tNAME\tMEMO", lines)
        self.assertIn("TRNS\tGENERAL JOURNAL\t01/10/2026\tChecking\t125.25\tSynthetic receipt\t", lines)
        self.assertIn("SPL\tGENERAL JOURNAL\t01/10/2026\tSales\t-125.25\t", lines)
        self.assertIn("TRNS\tGENERAL JOURNAL\t02/05/2026\tSales\t10.00\tSynthetic rent\t", lines)
        self.assertEqual(lines.count("ENDTRNS"), 2)

    def test_postings_without_a_chart_use_account_ids(self):
        update_group(self.store, "postings", list, lambda _old: (POSTINGS[:1], None))
        text = export_iif(self.store)
        self.assertIn("TRNS\tGENERAL JOURNAL\t01/10/2026\tbank\t125.25\tSynthetic receipt\t", text)
        self.assertIn("SPL\tGENERAL JOURNAL\t01/10/2026\tincome\t-125.25\t", text)

    def test_export_can_be_read_back_by_the_iif_importer(self):
        update_group(self.store, "chart", dict, lambda _old: (CHART, None))
        update_group(self.store, "postings", list, lambda _old: (POSTINGS, None))
        rows = parse_iif(export_iif(self.store).encode("ascii"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].posted, "2026-01-10")
        self.assertEqual(rows[0].account, "Checking")
        self.assertEqual(rows[0].amount, "125.25")
        self.assertEqual(rows[0].payee, "Synthetic receipt")
        self.assertEqual([(s.account, s.amount) for s in rows[0].splits], [("Sales", "-125.25")])
        self.assertEqual([(s.account, s.amount) for s in rows[1].splits],
                         [("Checking", "-10.00"), ("Odd account", "0.00")])

    def test_tabs_and_line_breaks_in_text_become_spaces(self):
        weird = [{"command_id": "c9", "posted_on": "2026-03-01", "description": "Line one\nLine two\tTabbed",
                  "splits": [["bank", "1.00"], ["income", "-1.00"]]}]
        update_group(self.store, "postings", list, lambda _old: (weird, None))
        party_book.save_party(self.store, {"kind": "customer", "name": "Tab\tName",
                                           "address": "Line A\nLine B"})
        text = export_iif(self.store)
        self.assertIn("Line one Line two Tabbed", text)
        self.assertIn("CUST\tTab Name\tLine A Line B", text)
        self.assertNotIn("\tLine two", text)

    def test_bad_saved_postings_are_refused(self):
        bad = [
            [{"command_id": "c1", "posted_on": "2026-01-10", "description": "x", "splits": []}],
            [{"command_id": "c1", "posted_on": "2026-02-31", "description": "x",
              "splits": [["bank", "1.00"], ["income", "-1.00"]]}],
            [{"command_id": "c1", "posted_on": "01/10/2026", "description": "x",
              "splits": [["bank", "1.00"], ["income", "-1.00"]]}],
            [{"command_id": "c1", "posted_on": "2026-01-10", "description": "x",
              "splits": [["bank", "not-a-number"], ["income", "-1.00"]]}],
        ]
        for rows in bad:
            update_group(self.store, "postings", list, lambda _old, r=rows: (r, None))
            with self.assertRaises(TransferError):
                export_iif(self.store)

    def test_write_iif_writes_the_text_and_refuses_bad_path(self):
        target = Path(self.folder.name) / "out.iif"
        self.assertEqual(write_iif(self.store, target), target)
        self.assertEqual(target.read_text(encoding="utf-8"), export_iif(self.store))
        with self.assertRaises(TransferError):
            write_iif(self.store, Path(self.folder.name))


if __name__ == "__main__":
    unittest.main()
