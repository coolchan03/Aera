"""Kinds of tag a company adds itself, such as Truck. Synthetic data."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.ui import entry_service, services
from aera.web_screens import SCREENS
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

YEAR = ("2026-01-01", "2026-12-31")


class TagKindTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "T.aera", "T", ControlledLedgerEngine())
        rows = entry_service.accounts(self.ws)
        self.bank = next(i for i, n, _k in rows if n == "Operating bank")
        self.expense = next(i for i, _n, k in rows if k == "EXPENSE")
        command = entry_service.new_split_command(self.ws, "2026-05-02", "Fuel", [
            (self.expense, D("60"), ""), (self.expense, D("40"), ""), (self.bank, D("-100"), "")])
        entry_service.post_command(self.ws, command)
        self.entry = command.command_id

    def test_a_kind_of_its_own_tags_entries_and_lines_and_has_a_report(self):
        kind = services.add_tag_kind(self.ws, "Truck")
        self.assertEqual(services.tag_kinds(self.ws)[-1], (kind, "Truck"))
        services.set_entry_tags(self.ws, self.entry, **{kind: "Ford"})
        services.set_entry_tags(self.ws, self.entry, line=1, **{kind: "Ram"})
        report = services.run_report(self.ws, f"by_{kind}", *YEAR)
        self.assertEqual(report.title, "Profit and Loss by Truck 2026-01-01 to 2026-12-31")
        self.assertEqual(report.rows[0][2:], ["Ford", "Ram", "Total"])
        self.assertEqual(report.rows[1][2:], ["60.00", "40.00", "100.00"])  # 60 + 40 of fuel
        self.assertEqual(services.tag_entries_text(self.ws, *YEAR, f"by_{kind}", "Ram", report.rows[1][1]),
                         "2026-05-02  Fuel: 40.00")
        self.assertIn((f"by_{kind}", "Profit and Loss by Truck"), services.report_choices(self.ws))

    def test_renaming_and_stopping_keep_what_was_recorded(self):
        kind = services.add_tag_kind(self.ws, "Truck")
        services.set_entry_tags(self.ws, self.entry, **{kind: "Ford"})
        services.change_tag_kind(self.ws, kind, name="Vehicle")
        self.assertEqual(services.run_report(self.ws, f"by_{kind}", *YEAR).rows[0][2:], ["Ford", "Total"])
        services.change_tag_kind(self.ws, kind, active=False)
        self.assertNotIn((kind, "Vehicle"), services.tag_kinds(self.ws))
        self.assertIn((f"by_{kind}", "Profit and Loss by Vehicle"), services.report_choices(self.ws))
        with self.assertRaisesRegex(ValueError, "no longer in use"):
            services.set_entry_tags(self.ws, self.entry, **{kind: "Ram"})
        services.set_entry_tags(self.ws, self.entry, job="Deck")  # leaves the old tag alone
        self.assertEqual(services.run_report(self.ws, f"by_{kind}", *YEAR).rows[0][2:], ["Ford", "Total"])
        self.assertNotEqual(services.add_tag_kind(self.ws, "Truck"), kind)  # a new kind never takes old tags

    def test_kept_reports_work_for_a_kind_of_its_own(self):
        kind = services.add_tag_kind(self.ws, "Truck")
        services.set_entry_tags(self.ws, self.entry, **{kind: "Ford"})
        number = services.keep_report(self.ws, f"by_{kind}", *YEAR)["number"]
        self.assertIn("same figures", services.compare_kept_report(self.ws, number)[1])

    def test_refusals(self):
        services.add_tag_kind(self.ws, "Truck")
        for name, reason in (("truck", "already"), ("Job", "already"), ("  ", "name"), ("a[b", "brackets"),
                             ("x" * 31, "30")):
            with self.assertRaisesRegex(ValueError, reason):
                services.add_tag_kind(self.ws, name)
        with self.assertRaisesRegex(ValueError, "no such kind"):
            services.change_tag_kind(self.ws, "job", name="Site")
        with self.assertRaisesRegex(ValueError, "unknown report"):
            services.run_report(self.ws, "by_tag99", *YEAR)

    def test_the_web_screen_adds_renames_and_stops_kinds(self):
        screen = SCREENS["entrytags"]
        screen.run(self.ws, "addkind", {"kind": "Truck"}, {}, "ana")
        row = screen.tables(self.ws)[2]["rows"][0]
        self.assertEqual(row[1:], ["Truck", "In use"])
        self.assertIn("Truck", [f["label"] for f in screen.fields(self.ws)])
        screen.run(self.ws, "save", {"row": self.entry, row[0]: "Ford"}, {}, "ana")
        self.assertIn("Ford", screen.tables(self.ws)[0]["rows"][0])
        screen.run(self.ws, "renamekind", {"row": row[0], "kind": "Vehicle"}, {}, "ana")
        screen.run(self.ws, "stopkind", {"row": row[0]}, {}, "ana")
        self.assertEqual(screen.tables(self.ws)[2]["rows"][0][1:], ["Vehicle", "Not in use"])


if __name__ == "__main__":
    unittest.main()
