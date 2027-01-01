"""Reports on a real (non-demo) company through the native GnuCash engine.

The company is created with the native engine, its chart is read from the saved records, and every
posting is written through CompanyService.post and recorded in the saved postings group. The report
figures come from run_report, the same function the report screens call. Expected figures are
hand-computed below from the synthetic postings only. Gated by AERA_RUN_NATIVE=1 like tests/test_native.py.
"""
import os
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from uuid import NAMESPACE_URL, uuid5

from aera.chart_records import read_chart
from aera.engine import GnuCashEngine
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore
from aera.ui import services

SYNTHETIC_NAME = "Synthetic reports company"


def _account_by_code(chart, code):
    matches = [a for a in chart["accounts"] if a["code"] == code]
    assert len(matches) == 1, code
    return matches[0]["account_id"]


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeRealCompanyReportTests(unittest.TestCase):
    """Synthetic postings (USD), hand-computed:

    2025-12-01  Sales receipt                 Bank +50.00     Sales -50.00          (prior year)
    2026-02-10  Sales receipt                 Bank +300.00    Sales -300.00
    2026-03-12  Operating expense paid        Expenses +80.00 Bank -80.00
    2026-06-15  Sales receipt                 Bank +125.25    Sales -125.25
    2026-07-01  Equipment contributed         Equipment +200  Opening equity -200   (no cash)
    2026-08-03  Operating expense paid        Expenses +33.10 Bank -33.10
    2026-10-01  Expense accrued               Expenses +15.00 Loans payable -15.00  (no cash)
    2027-01-05  Sales receipt (next year)     Bank +10.00     Sales -10.00

    Period 2026-01-01..2026-12-31 (as of 2026-12-31):
      Bank closing 362.15 = 50 + 300 - 80 + 125.25 - 33.10; opening (2026-01-01) 50.00
      Equipment 200.00; Loans payable 15.00 (credit); Opening equity 200.00 (credit)
      Sales 425.25 (credit); Earnings from earlier years 50.00 (credit, the 2025 sale)
      Operating expenses 128.10 (80 + 33.10 + 15)
      Net income 297.15; current earnings 347.15 (sign-inverted sales-expenses incl. 2025 sales)
      Balance sheet: assets 562.15 = liabilities 15.00 + equity 200.00 + current earnings 347.15
      Cash flow 2026: opening 50.00, operating 312.15, net 312.15, closing 362.15
    """

    def test_reports_from_saved_chart_and_postings_match_hand_computed_figures(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-reports-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            path = Path(folder) / "Synthetic reports.aera"
            workspace = services.create_company(path, SYNTHETIC_NAME, engine)
            self.assertFalse(workspace.demo)
            company = CompanyStore(path).read().metadata["company_id"]
            chart = read_chart(CompanyStore(path))
            self.assertIsNotNone(chart, "a native company must save its chart at creation")

            bank = _account_by_code(chart, "1010")
            equipment = _account_by_code(chart, "1200")
            loans = _account_by_code(chart, "2200")
            equity = _account_by_code(chart, "3100")
            sales = _account_by_code(chart, "4100")
            expenses = _account_by_code(chart, "5100")

            def post(key, day, memo, splits):
                command = PostingCommand(str(uuid5(NAMESPACE_URL, f"reports-{key}")), company, day, "USD",
                                         memo, tuple(SplitInput(a, v) for a, v in splits))
                post_and_record(workspace.service, path, command, actor="synthetic-test")

            post("a", "2025-12-01", "Sales receipt", [(bank, "50.00"), (sales, "-50.00")])
            post("b", "2026-02-10", "Sales receipt", [(bank, "300.00"), (sales, "-300.00")])
            post("c", "2026-03-12", "Operating expense paid", [(expenses, "80.00"), (bank, "-80.00")])
            post("d", "2026-06-15", "Sales receipt", [(bank, "125.25"), (sales, "-125.25")])
            post("e", "2026-07-01", "Equipment contributed", [(equipment, "200.00"), (equity, "-200.00")])
            post("f", "2026-08-03", "Operating expense paid", [(expenses, "33.10"), (bank, "-33.10")])
            post("g", "2026-10-01", "Expense accrued", [(expenses, "15.00"), (loans, "-15.00")])
            post("h", "2027-01-05", "Sales receipt next year", [(bank, "10.00"), (sales, "-10.00")])

            start, end = "2026-01-01", "2026-12-31"

            # Trial balance as of 2026-12-31: debit positive, credit negative; sums to zero.
            tb = services.run_report(workspace, "trial_balance", start, end)
            self.assertEqual(tb.state, "ok", tb.reason)
            self.assertEqual(list(tb.rows[0]), ["Account", "Debit", "Credit"])
            tb_rows = {row[0]: (row[1], row[2]) for row in tb.rows[1:]}
            self.assertEqual(tb_rows["Operating bank"], ("362.15", ""))
            self.assertEqual(tb_rows["Equipment"], ("200.00", ""))
            self.assertEqual(tb_rows["Loans payable"], ("", "15.00"))
            self.assertEqual(tb_rows["Opening equity"], ("", "200.00"))
            self.assertEqual(tb_rows["Sales"], ("", "425.25"))  # this fiscal year only
            self.assertEqual(tb_rows["Earnings from earlier years"], ("", "50.00"))
            self.assertEqual(tb_rows["Operating expenses"], ("128.10", ""))
            self.assertEqual(tb_rows["Total"][0], tb_rows["Total"][1])

            # Profit and loss for 2026: income shown positive, expenses positive.
            pnl = services.run_report(workspace, "profit_and_loss", start, end)
            self.assertEqual(pnl.state, "ok", pnl.reason)
            pnl_rows = [row for row in pnl.rows[1:]]
            self.assertIn(["Income", "Sales", "425.25"], pnl_rows)
            self.assertIn(["Expense", "Operating expenses", "128.10"], pnl_rows)
            self.assertEqual(pnl_rows[-1], ["Net income", "", "297.15"])

            # Balance sheet as of 2026-12-31.
            bs = services.run_report(workspace, "balance_sheet", start, end)
            self.assertEqual(bs.state, "ok", bs.reason)
            bs_rows = {(row[0], row[1]): row[2] for row in bs.rows[1:] if row[1]}
            self.assertEqual(bs_rows[("Asset", "Operating bank")], "362.15")
            self.assertEqual(bs_rows[("Asset", "Equipment")], "200.00")
            self.assertEqual(bs_rows[("Liability", "Loans payable")], "15.00")
            self.assertEqual(bs_rows[("Equity", "Opening equity")], "200.00")
            summary = {row[0]: row[2] for row in bs.rows[1:] if not row[1]}
            self.assertEqual(summary["Earnings from earlier years"], "50.00")  # the 2025 receipt
            self.assertEqual(summary["Current earnings"], "297.15")  # 2026 net income
            self.assertEqual(summary["Total assets"], "562.15")
            self.assertEqual(summary["Total liabilities and equity"], "562.15")

            # General ledger for the bank account, 2026 only; opening carries the 2025 receipt.
            gl = services.run_report(workspace, "general_ledger", start, end, account=bank)
            self.assertEqual(gl.state, "ok", gl.reason)
            self.assertEqual(list(gl.rows[0]), ["Date", "Description", "Other account", "Amount", "Balance"])
            self.assertEqual(list(gl.rows[1]), ["", "Opening balance", "", "", "50.00"])
            amounts = [row[3] for row in gl.rows[2:-1]]
            balances = [row[4] for row in gl.rows[2:-1]]
            self.assertEqual(amounts, ["300.00", "-80.00", "125.25", "-33.10"])
            self.assertEqual(balances, ["350.00", "270.00", "395.25", "362.15"])
            self.assertEqual(list(gl.rows[-1]), ["", "Closing balance", "", "", "362.15"])

            # Cash flow 2026 (direct method): opening cash 50.00 from 2025, operating activity only.
            cf = services.run_report(workspace, "cash_flow", start, end)
            self.assertEqual(cf.state, "ok", cf.reason)
            cf_rows = {row[0]: row[1] for row in cf.rows[1:]}
            self.assertEqual(cf_rows["Opening cash"], "50.00")
            self.assertEqual(cf_rows["Operating"], "312.15")
            self.assertEqual(cf_rows["Investing"], "0.00")
            self.assertEqual(cf_rows["Financing"], "0.00")
            self.assertEqual(cf_rows["Net change in cash"], "312.15")
            self.assertEqual(cf_rows["Closing cash"], "362.15")

            # A cash movement against an equity account is a financing activity (owner contribution).
            post("i", "2026-11-01", "Owner cash contribution", [(bank, "10.00"), (equity, "-10.00")])
            cf2 = services.run_report(workspace, "cash_flow", start, end)
            self.assertEqual(cf2.state, "ok", cf2.reason)
            cf2_rows = {row[0]: row[1] for row in cf2.rows[1:]}
            self.assertEqual(cf2_rows["Financing"], "10.00")


if __name__ == "__main__":
    unittest.main()
