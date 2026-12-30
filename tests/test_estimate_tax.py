"""Sales tax on an estimate is carried to the invoice made from its lines."""
import unittest
from decimal import Decimal as D

from aera.ui import services
from aera.ui.worksheet_logic import OrdersSheet
from tests import test_itemized_inventory as base


class Tests(base.ItemizedInventoryBase):
    def test_tax_reaches_the_invoice_and_amount_conversion_is_refused(self):
        sheet = OrdersSheet(self.ws)
        tax = next(name for identity, name, kind in base.entry_service.accounts(self.ws) if kind == "LIABILITY")
        row = ["E-1", "estimate", "Synthetic Customer", "100.00", "draft", "", "", "8.25", tax]
        data = {"orders": [row], "lines": [["E-1", "", "Work", "Sales", "4", "25.00", "", ""]]}
        take = sheet.take_lines(data, "E-1")
        sheet.convert_lines(data, "E-1", row, self.customer, "AR", take)
        self.assertEqual(row[4], "converted")
        self.assertEqual(row[7:], ["8.25", tax])
        (document,) = services.list_documents(self.ws)
        self.assertEqual(D(str(document["total"])), D("108.25"))
        with self.assertRaisesRegex(ValueError, "item lines"):
            sheet.next_part(["E-2", "estimate", "x", "10", "draft", "", "", "8", tax])


if __name__ == "__main__":
    unittest.main()
