"""Job, project, class and fund set on an entry instead of typed into its description (M19). Synthetic data."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.ui import book_links, entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class EntryTagTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "T.aera", "T", ControlledLedgerEngine())
        rows = entry_service.accounts(self.ws)
        ids = {name: identity for identity, name, _kind in rows}
        self.bank = ids["Operating bank"]
        self.expense = next(i for i, _n, k in rows if k == "EXPENSE")
        self.income = next(i for i, _n, k in rows if k == "INCOME")

    def post(self, description, account, amount):
        entry_service.post_command(self.ws, entry_service.new_register_command(
            self.ws, self.bank, account, "2026-05-01", description, D(amount), None))
        return entry_service.saved_postings(self.ws)[-1]["command_id"]

    def test_tags_on_entries_feed_job_costs_funds_and_reports(self):
        lumber = self.post("Lumber", self.expense, "-300.00")
        paint = self.post("Paint [Job: Garage]", self.expense, "-40.00")
        grant = self.post("Grant", self.income, "1000.00")
        services.set_entry_tags(self.ws, lumber, job="Kitchen")
        services.set_entry_tags(self.ws, paint, job="Kitchen")  # wins over the description's Garage
        services.set_entry_tags(self.ws, grant, fund="GEN")
        # Kitchen: 300 lumber + 40 paint = 340 of expense.
        self.assertEqual([(job, total) for job, _account, total in book_links.job_costs(self.ws)],
                         [("Kitchen", D("340.00"))])
        self.assertEqual(book_links.fund_amounts(self.ws), [("GEN", D("1000.00"))])  # income adds to the fund
        report = services.run_report(self.ws, "by_job", "2026-01-01", "2026-12-31")
        self.assertEqual(report.rows[0][2:], ["Kitchen", "(unassigned)", "Total"])
        services.set_entry_tags(self.ws, paint, job="")  # removing the tag brings the description back
        self.assertEqual(sorted(job for job, _a, _t in book_links.job_costs(self.ws)), ["Garage", "Kitchen"])

    def test_a_tag_report_cell_lists_its_entries(self):
        lumber = self.post("Lumber", self.expense, "-300.00")
        self.post("Paint", self.expense, "-40.00")
        services.set_entry_tags(self.ws, lumber, job="Kitchen")
        report = services.run_report(self.ws, "by_job", "2026-01-01", "2026-12-31")
        label = next(r[1] for r in report.rows[1:] if r[0] == "Expense")
        saved = {p["command_id"]: p for p in entry_service.saved_postings(self.ws)}
        expense_index = next(i for i, (account, _v) in enumerate(saved[lumber]["splits"])
                             if account == self.expense)
        paint_id = next(p["command_id"] for p in saved.values() if p.get("description") == "Paint")
        self.assertEqual(services.tag_entries_text(self.ws, "2026-01-01", "2026-12-31", "by_job", "kitchen", label),
                         f"2026-05-01  Lumber: 300.00  [{lumber}:{expense_index}]")
        self.assertEqual(services.tag_entries_text(self.ws, "2026-01-01", "2026-12-31", "by_job", "(unassigned)",
                                                   label), f"2026-05-01  Paint: 40.00  [{paint_id}:{expense_index}]")
        self.assertEqual(services.tag_entries_text(self.ws, "2026-06-01", "2026-12-31", "by_job", "Kitchen", label), "")

    def test_refusals(self):
        entry = self.post("Lumber", self.expense, "-1.00")
        with self.assertRaisesRegex(ValueError, "not colour"):
            services.set_entry_tags(self.ws, entry, colour="red")
        with self.assertRaisesRegex(ValueError, "without square brackets"):
            services.set_entry_tags(self.ws, entry, job="[x]")
        with self.assertRaisesRegex(ValueError, "not in the saved postings"):
            services.set_entry_tags(self.ws, "nope", job="Kitchen")


if __name__ == "__main__":
    unittest.main()
