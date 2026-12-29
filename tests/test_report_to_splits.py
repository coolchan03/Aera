"""Every report summary figure traces to exact saved split IDs (command_id:index). Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import reports
from aera.dashboard import postings_to_splits
from aera.ui import entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class ReportToSplitTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "D.aera", "D", ControlledLedgerEngine())
        rows = entry_service.accounts(self.ws)
        self.bank = next(identity for identity, name, _kind in rows if name == "Operating bank")
        self.expense = next(identity for identity, _name, kind in rows if kind == "EXPENSE")
        self.income = next(identity for identity, _name, kind in rows if kind == "INCOME")

    def post(self, description, account, amount, date="2026-05-01"):
        before = {p["command_id"] for p in entry_service.saved_postings(self.ws)}
        entry_service.post_command(self.ws, entry_service.new_register_command(
            self.ws, self.bank, account, date, description, D(amount), None))
        return next(p["command_id"] for p in entry_service.saved_postings(self.ws)
                    if p["command_id"] not in before)

    def test_report_figures_and_drill_text_reach_exact_saved_splits(self):
        lumber = self.post("Lumber", self.expense, "-300.00")
        sale = self.post("Sale", self.income, "1000.00")
        rent = self.post("Rent", self.expense, "-120.00")
        self.assertNotEqual(len({lumber, sale, rent}), 1)
        services.set_entry_tags(self.ws, lumber, job="Kitchen")
        saved = entry_service.saved_postings(self.ws)
        splits = postings_to_splits(saved)
        known = {s.split_id: s for s in splits}
        self.assertEqual(len(known), sum(len(p["splits"]) for p in saved))
        self.assertTrue(all(s.split_id == f"{s.transaction_id}:{s.split_id.split(':')[1]}" for s in splits))
        types, names, _cash = services.company_types(self.ws)

        pnl = reports.profit_and_loss(splits, types, "2026-01-01", "2026-12-31", 0)
        for figures, sign in ((pnl.income, -1), (pnl.expenses, 1)):
            for _account, fig in figures.items():
                self.assertTrue(set(fig.split_ids) <= set(known))
                self.assertEqual(sum((known[i].amount for i in fig.split_ids), D("0")), sign * fig.amount)
        sheet = reports.balance_sheet(splits, types, "2026-12-31", 0)
        for figures, sign in ((sheet.assets, 1), (sheet.liabilities, -1), (sheet.equity, -1)):
            for _account, fig in figures.items():
                self.assertTrue(set(fig.split_ids) <= set(known))
                self.assertEqual(sum((known[i].amount for i in fig.split_ids), D("0")), sign * fig.amount)
        trial = reports.trial_balance(splits, "2026-12-31", 0)
        self.assertTrue(trial.balances)
        for _account, fig in trial.balances.items():
            self.assertTrue(set(fig.split_ids) <= set(known))
            self.assertEqual(sum((known[i].amount for i in fig.split_ids), D("0")), fig.amount)

        entry = next(p for p in saved if p["command_id"] == lumber)
        index = next(i for i, (account, _value) in enumerate(entry["splits"]) if account == self.expense)
        split_id = f"{lumber}:{index}"
        self.assertIn(split_id, pnl.expenses[self.expense].split_ids)
        gl = reports.general_ledger(splits, self.expense, "2026-01-01", "2026-12-31", 0)
        self.assertIn(split_id, [line.split_id for line in gl.lines])
        ledger = services.run_report(self.ws, "general_ledger", "2026-01-01", "2026-12-31", account=self.expense)
        row = next(r for r in ledger.rows[1:] if r[1] == lumber)
        entries = services.report_entries(self.ws, [["Date", "Transaction", "Amount", "Balance"], list(row)])
        self.assertEqual(entries[lumber]["split_ids"][index], split_id)
        self.assertEqual(entries[lumber]["lines"][index], [names.get(self.expense, self.expense), row[2]])
        tag_text = services.tag_entries_text(self.ws, "2026-01-01", "2026-12-31", "by_job", "Kitchen",
                                             names.get(self.expense, self.expense))
        self.assertIn(f"[{split_id}]", tag_text)
        flow = reports.cash_flow_statement(
            splits, {self.bank}, {self.income: "operating", self.expense: "operating"},
            "2026-01-01", "2026-12-31", 0)
        self.assertEqual(flow.net_change, sum((s.amount for s in known.values() if s.account == self.bank), D("0")))


if __name__ == "__main__":
    unittest.main()
