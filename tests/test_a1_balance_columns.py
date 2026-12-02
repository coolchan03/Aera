from unittest import TestCase
from app.services.a1_balance_columns import year_end_columns, combine_snapshots, grid_rows, report_period, note_lines

TOTALS = ("total_assets", "total_liabilities", "total_equity", "current_assets")
def snap(year, cash, liab, equity, retained=0, basis="accrual"):
    return dict(as_of_date=f"{year}-12-31", basis=basis, basis_note=None, hide_zero=True,
                assets=[dict(account_id=1, account_number="0010", amount=cash)],
                liabilities=[dict(account_id=2, amount=liab)] if liab else [],
                equity=[dict(account_id=3, amount=equity-retained)]+
                    ([dict(account_id=None,line="retained_earnings",amount=retained)] if retained else []),
                total_assets=cash,total_liabilities=liab,total_equity=equity,current_assets=cash)

class BalanceColumnTests(TestCase):
    def test_nonconsecutive_order_and_stock_values(self):
        cols=year_end_columns("2025,2022,2024")
        data,keys=combine_snapshots(cols,[snap(2025,110,30,80,20),snap(2022,40,0,40),snap(2024,90,10,80)],TOTALS)
        self.assertEqual([c["total_assets"] for c in data["columns"]],[110,40,90])
        self.assertEqual([data["assets"][0][k] for k in keys],[110,40,90])
        self.assertEqual([data["liabilities"][0][k] for k in keys],[30,0,10])
        self.assertEqual([data["equity"][-1][k] for k in keys],[20,0,0])
        self.assertNotIn("2023",report_period(data))
        self.assertIn("not additive",report_period(data))
    def test_distinct_computed_and_real_accounts(self):
        a=snap(2022,10,0,10,5)
        a["equity"].append(dict(account_id=None,line="net_income",amount=5))
        b=snap(2024,20,0,20,6)
        data,keys=combine_snapshots(year_end_columns("2022,2024"),[a,b],TOTALS)
        self.assertEqual(len(data["equity"]),3)
        self.assertEqual([data["equity"][-1][k] for k in keys],[5,0])
    def test_mixed_basis_wrong_dates_and_duplicates_refused(self):
        cols=year_end_columns("2022,2024")
        with self.assertRaises(ValueError): combine_snapshots(cols,[snap(2022,10,0,10),snap(2024,10,0,10,basis="cash")],TOTALS)
        with self.assertRaises(ValueError): combine_snapshots(cols,[snap(2023,10,0,10),snap(2024,10,0,10)],TOTALS)
        a=snap(2022,10,0,10);a["assets"]*=2
        with self.assertRaises(ValueError): combine_snapshots(cols,[a,snap(2024,10,0,10)],TOTALS)
    def test_year_ends_and_invalid_input(self):
        self.assertEqual([c["as_of_date"] for c in year_end_columns("2024,2022")],["2024-12-31","2022-12-31"])
        for invalid in ("2022,2022","2022,,2024","0000","x",""):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):year_end_columns(invalid)
    def test_grid_totals_and_notes(self):
        a=snap(2022,100.01,20.02,79.99)
        a["basis_note"]="Unallocated A/R"
        b=snap(2024,200,30,170)
        data,keys=combine_snapshots(year_end_columns("2022,2024"),[a,b],TOTALS)
        def tree(rows):
            return [{**r,"kind":"account","depth":0,"label":str(r.get("account_id"))} for r in rows]
        data["groups"]={"assets":[{"heading":"Current Assets","total_key":"current_assets","tree":tree(data["assets"])}],"liabilities":[]}
        data["tree"]={"equity":tree(data["equity"])}
        rows=grid_rows(data,keys,lambda s:s)
        self.assertEqual(rows[-1]["amounts"],[100.01,200])
        self.assertIsNone(rows[-1]["account_id"])
        self.assertEqual(next(r for r in rows if r["label"]=="Total Current Assets")["amounts"],[100.01,200])
        self.assertEqual(note_lines(data),["2022-12-31: Unallocated A/R"])
