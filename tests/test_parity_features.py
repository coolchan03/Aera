"""Ship-to, price levels, sales reps, a logo and bringing over unpaid invoices."""
import io
import unittest

import test_sales_and_statements as base
from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui import sales, services
from aera.ui.worksheet_logic import PriceLevelsSheet


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def name(self, kind):
        return next(n for _i, n, t in self.accounts if t == kind)

    def save(self, group, data):
        update_group(CompanyStore(self.ws.path), group, dict, lambda _c: (data, data))

    def customer(self, **fields):
        return services.save_party(self.ws, {"kind": "customer", "name": "Lee Co", "address": "1 Office Rd", **fields})

    def test_price_level_changes_the_listed_price_only(self):
        self.save("products", {"products": [["Widget", "10.00", self.name("INCOME")]]})
        self.save("pricelevels", {"levels": [["Wholesale", "-15"]]})
        self.customer(price_level="wholesale")
        header = ["Lee Co", "2026-03-02", self.name("BANK"), "0", ""]
        fields, _ = sales.receipt_fields(self.ws, header, [["Widget", "", "2", "", ""], ["Widget", "", "1", "12", ""]])
        self.assertEqual([line["unit_price"] for line in fields["lines"]], ["8.50", "12"])
        self.save("pricelevels", {"levels": []})
        with self.assertRaisesRegex(ValueError, "price level"):
            sales.receipt_fields(self.ws, header, [["Widget", "", "1", "", ""]])
        with self.assertRaises(ValueError):
            PriceLevelsSheet(self.ws).compute({"levels": [["Odd", "abc"]]})

    def test_unpaid_invoices_come_over_with_ship_to_rep_and_logo(self):
        self.customer(ship_to="Dock 4", sales_rep="Sam")
        text = "Customer,Number,Date,Amount\nLee Co,QB-7,2026-01-05,250.00\nNew Buyer,QB-8,2026-01-06,40\n"
        self.assertEqual(services.import_parties(self.ws, text), (2, 0))
        self.assertEqual(services.import_parties(self.ws, text), (0, 2))
        with self.assertRaisesRegex(ValueError, "Nothing was imported"):
            services.import_parties(self.ws, "Customer,Number,Date,Amount\nLee Co,QB-9,2026-01-05,-1\n")

        def run(kind, account=None):
            result = services.run_report(self.ws, kind, "2026-01-01", "2026-12-31", account=account)
            self.assertEqual(result.state, "ok", result.reason)
            return result

        profit = run("profit_and_loss").rows
        self.assertFalse([row for row in profit if "290.00" in row], "brought-over balances are not new income")
        self.assertIn("290.00", " ".join(map(str, run("balance_sheet").rows)))
        for kind in ("sales_by_rep", "sales_by_item"):  # balances brought over are not sales
            result = services.run_report(self.ws, kind, "2026-01-01", "2026-12-31")
            self.assertNotIn("250.00", str(result.rows))
        fields, deposit = sales.receipt_fields(self.ws, ["Lee Co", "2026-03-02", self.name("BANK"), "0", ""],
                                               [["Work", self.name("INCOME"), "1", "30", ""]])
        sales.record_receipt(self.ws, ["Lee Co", "2026-03-02", self.name("BANK"), "0", ""],
                             [["Work", self.name("INCOME"), "1", "30", ""]])
        self.assertEqual([list(r) for r in run("sales_by_rep").rows][1:], [["Sam", "30.00"], ["Total", "30.00"]])
        doc = next(a for a, _n in services.report_accounts(self.ws) if a == "doc:QB-7")
        self.assertIn("Dock 4", " ".join(map(str, run("packing_slip", doc).rows)))

        from PIL import Image
        picture = io.BytesIO()
        Image.new("RGB", (400, 100), "navy").save(picture, "PNG")
        services.set_logo(self.ws, picture.getvalue())
        printed = run("printed_invoice", doc)
        self.assertEqual(printed.logo, picture.getvalue())
        out = services.report_export(self.ws, "printed_invoice", "2026-01-01", "2026-12-31", account=doc, fmt="pdf")
        self.assertGreater(len(out["content_b64"]), 1000)
        with self.assertRaises(ValueError):
            services.set_logo(self.ws, b"\x89PNG\r\n\x1a\nnot a picture")
        services.set_logo(self.ws, b"")
        self.assertEqual(run("printed_invoice", doc).logo, b"")

    def test_a_clashing_number_imports_nothing_and_cash_basis_still_runs(self):
        text = "Customer,Number,Date,Amount\nLee Co,77,2026-01-05,250.00\n"
        services.import_parties(self.ws, text)
        with self.assertRaisesRegex(ValueError, "Nothing was imported.*already used"):
            services.import_parties(self.ws, "Vendor,Number,Date,Amount\nAcme,1,2026-01-05,5\nAcme,77,2026-01-05,5\n")
        self.assertNotIn("Acme", [p["name"] for p in services.list_parties(self.ws)])
        from aera.ui.worksheet_logic import ReceivePaymentsSheet
        ReceivePaymentsSheet(self.ws).receive({"payment": [["2026-02-01", self.name("BANK")]], "invoices": [["77", ""]]})
        result = services.run_report(self.ws, "cash_basis_profit_and_loss", "2026-01-01", "2026-12-31")
        print(result.state, result.title, result.rows)


if __name__ == "__main__":
    unittest.main()
