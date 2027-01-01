"""Reconciling an account against a paper statement, on the built-in engine. Figures are worked by hand."""
import unittest
from decimal import Decimal as D

from tests import test_sales_and_statements as base
from aera import bank_review
from aera.company_records import load_state
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.statement_reconcile_sheet import StatementReconcileSheet
from aera.web_screens import SCREENS


class Tests(unittest.TestCase):
    def setUp(self):
        base.Tests.setUp(self)
        self.ids = {t: i for i, _n, t in reversed(self.accounts)}
        self.store = CompanyStore(self.ws.path)
        self.bank = self.name("BANK")
        self.sheet = StatementReconcileSheet(self.ws)

    def post(self, day, text, amount, kind="BANK"):
        other = self.ids["EXPENSE"] if D(amount) < 0 else self.ids["INCOME"]
        command = entry_service.new_split_command(self.ws, day, text, [(self.ids[kind], D(amount), ""),
                                                                       (other, -D(amount), "")])
        entry_service.post_command(self.ws, command)
        return command.command_id

    def listed(self, day, ending, *ticked, account=None):
        data = {"statement": [[account or self.bank, day, ending]], "items": []}
        data.update(self.sheet.from_books(data))
        for row in data["items"]:
            row[4] = "yes" if row[2] in ticked else ""
        return data

    def line(self, data, name):
        return {r[0]: r[-1] for r in self.sheet.compute(data)}[name]

    def test_tick_finish_and_carry_forward(self):
        self.post("2026-01-02", "Opening", "1000.00")
        self.post("2026-01-10", "Rent", "-400.00")
        self.post("2026-01-30", "Late check", "-25.00")
        self.post("2026-02-03", "February sale", "60.00")
        data = self.listed("2026-01-31", "600.00")
        self.assertEqual([r[2] for r in data["items"]], ["Opening", "Rent", "Late check"])  # none after the date
        self.assertEqual(self.line(data, "Difference"), "600.00")
        with self.assertRaisesRegex(ValueError, "off by 600.00"):
            self.sheet.finish(data)
        data = self.listed("2026-01-31", "600.00", "Opening", "Rent")
        self.assertEqual(self.line(data, "Difference"), "0.00")
        self.assertIn("2 entries", self.sheet.finish(data))

        self.assertEqual(self.sheet.from_books(data | {"statement": [[self.bank, "2026-02-28", ""]]})["items"][0][2],
                         "Late check")
        with self.assertRaisesRegex(ValueError, "already reconciled through 2026-01-31"):
            self.listed("2026-01-31", "600.00")
        data = self.listed("2026-02-28", "635.00", "Late check", "February sale")
        self.assertEqual(self.line(data, "Beginning balance"), "600.00")
        self.sheet.finish(data)

        rows = services.run_report(self.ws, "reconciliation_report", "2026-01-01", "2026-01-31").rows
        self.assertIn(("2026-01-10", "Rent", "-400.00"), rows)
        self.assertEqual(rows[rows.index(("", "Not cleared", "")) + 1:], (("2026-01-30", "Late check", "-25.00"),))

    def test_undo_makes_the_entries_open_again(self):
        self.post("2026-01-02", "Opening", "1000.00")
        for _round in range(2):
            data = self.listed("2026-01-31", "1000.00", "Opening")
            self.sheet.finish(data)
            self.assertIn("2026-01-31", self.sheet.undo(data))
        self.assertEqual(load_state(self.store)["reconciliation"].records(self.ids["BANK"]), ())
        with self.assertRaisesRegex(ValueError, "no reconciliation to undo"):
            self.sheet.undo(data)

    def test_a_card_statement_reads_as_what_you_owe(self):
        card = self.name("CREDIT")
        self.post("2026-01-05", "Fuel", "-80.00", "CREDIT")
        data = self.listed("2026-01-31", "80.00", "Fuel", account=card)
        self.assertEqual(data["items"][0][3], "80.00")
        self.assertEqual((self.line(data, "Charges"), self.line(data, "Difference")), ("80.00", "0.00"))
        self.sheet.finish(data)
        self.assertEqual(load_state(self.store)["reconciliation"].latest(self.ids["CREDIT"]).ending_balance, D("-80.00"))

    def test_a_voided_entry_is_not_listed(self):
        self.post("2026-01-02", "Opening", "1000.00")
        wrong = self.post("2026-01-03", "Wrong", "-5.00")
        services.void_posting(self.ws, wrong, "2026-01-04", "Entered twice")
        self.assertEqual([r[2] for r in self.listed("2026-01-31", "1000.00")["items"]], ["Opening"])

    def test_a_changed_or_repeated_list_is_refused(self):
        self.post("2026-01-02", "Opening", "1000.00")
        data = self.listed("2026-01-31", "2000.00", "Opening")
        data["items"] *= 2
        with self.assertRaisesRegex(ValueError, "listed twice"):
            self.sheet.finish(data)

    def test_the_bank_feed_does_not_clear_a_ticked_entry_again(self):
        services.import_bank_file(self.ws, b"Date,Description,Amount\n2026-03-02,Ink,-9.00\n", "s.csv",
                                  bank_account_id=self.ids["BANK"], granted_by="A",
                                  mapping={"name": "m", "fields": {"date": "Date", "payee": "Description",
                                                                   "amount": "Amount"}})
        line = bank_review.read_book(self.store).lines[0].provider_id
        services.bank_categorise(self.ws, line, self.ids["EXPENSE"])
        services.bank_post(self.ws, line, actor="A")
        data = self.listed("2026-03-31", "-9.00", read_postings(self.store)[-1]["description"])
        self.sheet.finish(data)
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-04-30", beginning="-9.00",
                                                     ending="-9.00")
        self.assertEqual((preview.cleared_ids, preview.difference), ((), D("0.00")))

    def test_an_interrupted_finish_can_be_finished(self):
        self.post("2026-01-02", "Opening", "1000.00")
        data = self.listed("2026-01-31", "1000.00", "Opening")
        from unittest import mock
        with mock.patch("aera.statement_reconcile.update_group", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.sheet.finish(data)
        self.sheet.finish(self.listed("2026-01-31", "1000.00", "Opening"))
        self.assertEqual(len(load_state(self.store)["reconciliation"].records(self.ids["BANK"])), 1)

    def test_the_web_screen_runs_the_same_steps(self):
        self.post("2026-01-02", "Opening", "1000.00")
        screen = SCREENS["statementreconcile"]
        tables = {"statement": [[self.bank, "2026-01-31", "1000.00"]], "items": []}
        tables.update(screen.run(self.ws, "load", {}, tables, "A")["tables"])
        tables.update(screen.run(self.ws, "tickall", {}, tables, "A")["tables"])
        self.assertEqual(tables["items"][0][4], "yes")
        self.assertIn("1 entry", screen.run(self.ws, "finish", {}, tables, "A")["message"])
        self.assertIn("undone", screen.run(self.ws, "undo", {}, tables, "A")["message"])


if __name__ == "__main__":
    unittest.main()
