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
        self.assertEqual(services.tag_entries_text(self.ws, "2026-01-01", "2026-12-31", "by_job", "kitchen", label),
                         "2026-05-01  Lumber: 300.00")
        self.assertEqual(services.tag_entries_text(self.ws, "2026-01-01", "2026-12-31", "by_job", "(unassigned)",
                                                   label), "2026-05-01  Paint: 40.00")
        self.assertEqual(services.tag_entries_text(self.ws, "2026-06-01", "2026-12-31", "by_job", "Kitchen", label), "")

    def split_bill(self):
        """Hardware store 1,000.00 paid once: 600.00 and 400.00 on two lines of the same expense account."""
        command = entry_service.new_split_command(self.ws, "2026-05-02", "Hardware store", [
            (self.expense, D("600.00"), ""), (self.expense, D("400.00"), ""), (self.bank, D("-1000.00"), "")])
        entry_service.post_command(self.ws, command)
        return command.command_id

    def test_lines_of_one_entry_can_have_their_own_tags(self):
        entry = self.split_bill()
        services.set_entry_tags(self.ws, entry, job="Kitchen", location="North")
        services.set_entry_tags(self.ws, entry, line=1, job="Deck", department="Yard")
        # The second line has its own job; the first keeps the entry's. 600 + 400 = 1,000.
        self.assertEqual([(job, total) for job, _a, total in book_links.job_costs(self.ws)],
                         [("Deck", D("400.00")), ("Kitchen", D("600.00"))])
        report = services.run_report(self.ws, "by_department", "2026-01-01", "2026-12-31")
        self.assertEqual(report.rows[0][2:], ["Yard", "(unassigned)", "Total"])
        self.assertEqual(report.rows[1][2:], ["400.00", "600.00", "1000.00"])
        report = services.run_report(self.ws, "by_location", "2026-01-01", "2026-12-31")
        self.assertEqual(report.rows[1][2:], ["1000.00", "1000.00"])  # both lines take the entry's location
        label = report.rows[1][1]
        self.assertEqual(services.tag_entries_text(self.ws, "2026-01-01", "2026-12-31", "by_job", "Deck", label),
                         "2026-05-02  Hardware store: 400.00")
        services.set_entry_tags(self.ws, entry, line=1, job="", department="")
        self.assertEqual([(job, total) for job, _a, total in book_links.job_costs(self.ws)],
                         [("Kitchen", D("1000.00"))])

    def test_funds_follow_the_line(self):
        entry = self.split_bill()
        services.set_entry_tags(self.ws, entry, line=0, fund="GEN")
        self.assertEqual(book_links.fund_amounts(self.ws), [("GEN", D("-600.00"))])

    def test_voiding_and_memorizing_carry_line_tags(self):
        from aera.ui import sales
        entry = self.split_bill()
        services.set_entry_tags(self.ws, entry, line=1, job="Deck")
        sales.enter_again(self.ws, "Hardware store", "2026-06-02")
        self.assertEqual([t for _j, _a, t in book_links.job_costs(self.ws)], [D("800.00")])
        services.void_posting(self.ws, entry, "2026-06-03", "Entered twice")
        self.assertEqual([t for _j, _a, t in book_links.job_costs(self.ws)], [D("400.00")])

    def test_a_line_tag_is_dropped_when_the_line_is_no_longer_there(self):
        from aera.company_records import update_group
        from aera.storage import CompanyStore
        entry = self.split_bill()
        services.set_entry_tags(self.ws, entry, line=1, job="Deck")

        def reorder(postings):
            return [dict(p, splits=[p["splits"][0], p["splits"][2], p["splits"][1]])
                    if p["command_id"] == entry else p for p in postings], None
        update_group(CompanyStore(self.ws.path), "postings", list, reorder)
        self.assertEqual(book_links.job_costs(self.ws), [])  # never moved to another account's line

    def test_the_web_screen_lists_and_tags_single_lines(self):
        from aera.web_screens import SCREENS
        self.split_bill()
        screen = SCREENS["entrytags"]
        lines = screen.tables(self.ws)[1]["rows"]
        self.assertEqual([row[4] for row in lines], ["600.00", "400.00"])
        done = screen.run(self.ws, "saveline", {"row": lines[1][0], "job": "Deck"}, {}, "ana")
        self.assertEqual(done["message"], "Saved for that line.")
        self.assertEqual(screen.tables(self.ws)[1]["rows"][1][5], "Deck")
        self.assertEqual([(job, total) for job, _a, total in book_links.job_costs(self.ws)], [("Deck", D("400.00"))])

    def test_line_refusals(self):
        entry = self.split_bill()
        for line in (3, -1, "x"):
            with self.assertRaisesRegex(ValueError, "no such line"):
                services.set_entry_tags(self.ws, entry, line=line, job="Deck")
        with self.assertRaisesRegex(ValueError, "income or expense line"):
            services.set_entry_tags(self.ws, entry, line=2, job="Deck")

    def test_the_custom_field_has_its_own_report(self):
        entry = self.split_bill()
        services.set_entry_tags(self.ws, entry, line=0, custom="Truck 4")
        report = services.run_report(self.ws, "by_custom", "2026-01-01", "2026-12-31")
        self.assertEqual(report.rows[0][2:], ["Truck 4", "(unassigned)", "Total"])
        self.assertEqual(report.rows[1][2:], ["600.00", "400.00", "1000.00"])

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
