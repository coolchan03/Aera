import tempfile
import unittest
from pathlib import Path

from aera import chart_records
from aera.chart_import import ChartImportError, build_chart_plan, import_chart_csv, parse_chart_csv
from aera.company import CompanyService
from aera.storage import CompanyStore
from tests.test_chart_accounts_controlled import ControlledLedgerEngine, _cmd


class ChartImportParsingTests(unittest.TestCase):
    def test_valid_csv_parses_names_types_and_optional_columns(self):
        rows = parse_chart_csv("code,name,type,parent_code,placeholder\n1100,New bank,BANK,1000,false\n")
        self.assertEqual(rows, [{"name": "New bank", "account_type": "BANK", "code": "1100",
                                 "parent_code": "1000", "placeholder": False}])

    def test_missing_columns_bad_type_and_bad_placeholder_are_refused_with_line_numbers(self):
        cases = {
            "name\nOnly name\n": "missing column",
            "name,type\nX,ROOT\n": "type must be one of",
            "name,type,extra\nX,BANK,1\n": "unknown chart column",
            "name,type,placeholder\nX,BANK,maybe\n": "line 2",
            "name,type\n,BANK\n": "line 2: name is required",
        }
        for text, message in cases.items():
            with self.subTest(text=text):
                with self.assertRaises(ChartImportError) as raised:
                    parse_chart_csv(text)
                self.assertIn(message, str(raised.exception))

    def test_empty_file_is_refused(self):
        for text in ("", "   "):
            with self.assertRaises(ChartImportError):
                parse_chart_csv(text)


class ChartImportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = ControlledLedgerEngine()
        self.path = self.folder / "Import.aera"
        CompanyService(self.engine).create(self.path, name="Synthetic import")
        self.service = CompanyService(self.engine)
        self.chart = chart_records.read_chart(CompanyStore(self.path))
        self.code_to_id = {a["code"]: a["account_id"] for a in self.chart["accounts"]}

    def test_import_creates_accounts_with_parent_by_existing_code_and_by_earlier_row(self):
        csv_text = ("code,name,type,parent_code,placeholder\n"
                    "1900,New group,ASSET,1000,true\n"
                    "1910,New bank,BANK,1900,false\n")
        created = import_chart_csv(self.service, self.path, csv_text, actor="synthetic-test", approved=True)
        self.assertEqual([c["name"] for c in created], ["New group", "New bank"])
        chart = chart_records.read_chart(CompanyStore(self.path))
        by_code = {a["code"]: a for a in chart["accounts"]}
        self.assertEqual(by_code["1900"]["parent_id"], self.code_to_id["1000"])
        self.assertTrue(by_code["1900"]["placeholder"])
        self.assertEqual(by_code["1910"]["parent_id"], by_code["1900"]["account_id"])
        self.assertEqual(by_code["1910"]["account_type"], "BANK")
        self.assertIn(by_code["1910"]["account_id"], chart["cash_accounts"])

    def test_duplicate_existing_code_and_unknown_parent_refuse_before_any_write(self):
        before = self.path.read_bytes()
        for csv_text, message in (
            ("name,type,code\nDup,BANK,1010\n", "already exists"),
            ("name,type,code,parent_code\nX,BANK,1990,9999\n", "parent_code"),
            ("name,type,code\nA,BANK,1990\nB,ASSET,1990\n", "already exists"),
        ):
            with self.subTest(csv_text=csv_text):
                with self.assertRaises(ChartImportError) as raised:
                    import_chart_csv(self.service, self.path, csv_text, actor="synthetic-test", approved=True)
                self.assertIn(message, str(raised.exception))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.engine.operations, [])

    def test_missing_company_chart_refuses_import(self):
        with self.assertRaises(ChartImportError) as raised:
            build_chart_plan(parse_chart_csv("name,type\nX,BANK\n"), {})
        self.assertIn("no saved chart", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
