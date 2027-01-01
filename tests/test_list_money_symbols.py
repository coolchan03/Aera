"""Money typed with $ and commas in the saved lists is read back."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import terms
from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui import sample_company
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class Tests(unittest.TestCase):
    def test_dollar_sign(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = CompanyStore(sample_company.create(Path(tmp.name) / "S.aera", ControlledLedgerEngine()).path)
        for group, table, row in (("creditlimits", "limits", ["A", "$5,000", ""]),
                                  ("products", "products", ["W", "$1,200", ""]),
                                  ("pricelevels", "levels", ["Wholesale", "-10%"])):
            update_group(store, group, dict, lambda _c, table=table, row=row: ({table: [row]}, None))
        self.assertEqual(terms.credit_limit(store, "a"), D("5000"))
        self.assertEqual(terms.product(store, "w")[0], "1200")
        self.assertEqual(terms.level_price(store, {"price_level": "wholesale"}, "$1,200"), "1080.00")
        self.assertEqual(terms.level_price(store, None, "$12"), "12")


class DecimalCommaTests(unittest.TestCase):
    """"12,50" is refused everywhere it is typed or imported, never read as 1250."""

    def test_refused(self):
        from aera import bank_file_import, list_import
        with self.assertRaises(ValueError):
            list_import._price("12,50")
        self.assertEqual(list_import._price("$1,200.5"), "1200.50")
        with self.assertRaises(bank_file_import.BankFileError):
            bank_file_import.check_balances({"opening": "0", "closing": "12,50"}, [D("1250")])
        with self.assertRaises(bank_file_import.BankFileError):
            bank_file_import.parse_file(b"!Type:Bank\nD1/2/2027\nT12,50\n^\n", "qif")


if __name__ == "__main__":
    unittest.main()
