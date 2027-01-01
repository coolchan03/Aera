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


if __name__ == "__main__":
    unittest.main()
