"""Direct deposit files: record layout, totals, refusals, and no second file by accident."""
import os
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aera import direct_deposit as dd
from aera.company_records import update_group
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.sample_company import create
from aera.ui.worksheet_logic import FIELDS, saved_pay_rows
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

BANK = {"bank_name": "Synthetic Bank", "bank_routing": "021000021", "company_id": "1123456789", "company_name": "Synthetic Co"}
PEOPLE = [("E1", "Ann Example", "011000015", "12345", "checking", D("1000.10")),
          ("E2", "Bo Example", "021000021", "98-7", "savings", D("0.05"))]
WHEN = datetime(2026, 12, 16, 9, 30)


class FileTests(unittest.TestCase):
    def make(self, settings=BANK, people=PEOPLE, day=date(2026, 12, 18)):
        return dd.nacha_file(settings, people, day, created=WHEN)

    def test_every_record_is_94_characters_in_blocks_of_ten(self):
        lines = self.make().split("\r\n")[:-1]
        self.assertEqual({len(line) for line in lines}, {94})
        self.assertEqual(len(lines), 10)
        self.assertEqual([line[0] for line in lines], list("1566899999"))
        nine = [(str(n), f"P{n}", "011000015", "1", "checking", D("1.00")) for n in range(9)]
        self.assertEqual(len(self.make(people=nine).split("\r\n")[:-1]), 20)

    def test_fields_sit_in_their_positions(self):
        head, batch, first, second, batch_end, file_end = self.make().split("\r\n")[:6]
        self.assertEqual((head[3:13], head[13:23], head[23:33], head[33:40]),
                         (" 021000021", "1123456789", "2612160930", "A094101"))
        self.assertEqual((batch[1:4], batch[50:53], batch[69:75], batch[78:87]), ("220", "PPD", "261218", "102100002"))
        self.assertEqual((first[1:3], first[3:12], first[12:29].strip(), first[29:39], first[79:]),
                         ("22", "011000015", "12345", "0000100010", "021000020000001"))
        self.assertEqual((second[1:3], second[29:39]), ("32", "0000000005"))
        self.assertEqual((batch_end[4:10], batch_end[10:20], batch_end[20:32], batch_end[32:44]),
                         ("000002", "0003200003", "0" * 12, "000000100015"))
        self.assertEqual((file_end[1:7], file_end[7:13], file_end[13:21], file_end[21:31]),
                         ("000001", "000001", "00000002", "0003200003"))

    def test_a_bank_that_wants_its_own_routing_number_as_the_origin(self):
        lines = self.make(settings={**BANK, "origin": "021000021"}).split("\r\n")
        self.assertEqual((lines[0][13:23], lines[1][40:50], lines[4][44:54]),
                         (" 021000021", "1123456789", "1123456789"))

    def test_bad_details_are_refused(self):
        self.assertFalse(dd.routing_ok("021000022"))
        for change in ({2: "021000022"}, {3: ""}, {3: "1" * 18}, {4: "card"}, {5: D("0")}, {5: D("1.005")}):
            row = list(PEOPLE[0])
            for at, value in change.items():
                row[at] = value
            with self.assertRaises(dd.DirectDepositError, msg=str(change)):
                self.make(people=[tuple(row)])
        with self.assertRaisesRegex(dd.DirectDepositError, "weekend"):
            self.make(day=date(2026, 12, 19))
        with self.assertRaisesRegex(dd.DirectDepositError, "Company ID"):
            self.make(settings={**BANK, "company_id": ""})


class NachaSelfCheckTests(unittest.TestCase):
    def make(self, people=PEOPLE):
        return dd.nacha_file(BANK, people, date(2026, 12, 18), created=WHEN)

    def test_validator_reports_control_totals_for_a_generated_file(self):
        self.assertEqual(dd.validate_nacha(self.make()),
                         {"batches": 1, "entries": 2, "credit_cents": 100015, "debit_cents": 0, "blocks": 1})
        nine = [(str(n), f"P{n}", "011000015", "1", "checking", D("1.00")) for n in range(9)]
        self.assertEqual(dd.validate_nacha(self.make(nine)),
                         {"batches": 1, "entries": 9, "credit_cents": 900, "debit_cents": 0, "blocks": 2})

    def test_tampered_lengths_and_blocks_are_refused(self):
        text = self.make()
        lines = text.split("\r\n")[:-1]
        cases = {
            "short record": lines[0][:-1] + "\r\n" + "\r\n".join(lines[1:]) + "\r\n",
            "missing padding": "\r\n".join(lines[:-1]) + "\r\n",
            "empty": "",
            "non-numeric header date": "\r\n".join([lines[0][:23] + "XXXXXXXXXX" + lines[0][33:], *lines[1:]]) + "\r\n",
            "bad padding": "\r\n".join([*lines[:-1], " " * 94]) + "\r\n",
        }
        for name, bad in cases.items():
            with self.subTest(name=name), self.assertRaises(dd.DirectDepositError):
                dd.validate_nacha(bad)

    def test_tampered_entry_and_control_totals_are_refused(self):
        text = self.make()
        lines = text.split("\r\n")[:-1]
        assert lines[2][29:39] == "0000100010"
        tampered = {
            "entry amount changed": [lines[0], lines[1], lines[2][:29] + "0000100011" + lines[2][39:], *lines[3:]],
            "entry amount not numeric": [lines[0], lines[1], lines[2][:29] + "ABCDEFGHIJ" + lines[2][39:], *lines[3:]],
            "wrong service class": [lines[0], lines[1][:1] + "225" + lines[1][4:], *lines[2:]],
            "wrong entry code": [lines[0], lines[1], lines[2][:1] + "27" + lines[2][3:], *lines[3:]],
            "bad entry routing": [lines[0], lines[1], lines[2][:3] + "021000022" + lines[2][12:], *lines[3:]],
            "blank account": [lines[0], lines[1], lines[2][:12] + " " * 17 + lines[2][29:], *lines[3:]],
            "batch entry count": [*lines[:4], lines[4][:4] + "000003" + lines[4][10:], *lines[5:]],
            "batch entry hash": [*lines[:4], lines[4][:10] + "9999999999" + lines[4][20:], *lines[5:]],
            "batch credit total": [*lines[:4], lines[4][:32] + "000000100016" + lines[4][44:], *lines[5:]],
            "batch company": [*lines[:4], lines[4][:44] + "9999999999" + lines[4][54:], *lines[5:]],
            "file batch count": [*lines[:5], lines[5][:1] + "000002" + lines[5][7:]],
            "file block count": [*lines[:5], lines[5][:7] + "000002" + lines[5][13:]],
            "file entry count": [*lines[:5], lines[5][:13] + "00000003" + lines[5][21:]],
            "file credit total": [*lines[:5], lines[5][:43] + "000000100016" + lines[5][55:]],
        }
        for name, rows in tampered.items():
            with self.subTest(name=name), self.assertRaises(dd.DirectDepositError):
                dd.validate_nacha("\r\n".join(rows) + "\r\n")

    def test_a_batch_with_no_entries_is_refused(self):
        text = self.make()
        lines = text.split("\r\n")[:-1]
        rows = [lines[0], lines[1], lines[4], lines[5]] + ["9" * 94] * 6
        with self.assertRaisesRegex(dd.DirectDepositError, "no entries"):
            dd.validate_nacha("\r\n".join(rows) + "\r\n")


class RunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ws = create(self.folder / "Pay.aera", ControlledLedgerEngine())
        self.store = CompanyStore(self.ws.path)
        rows = saved_pay_rows(self.ws, "2026-12-18")
        services.create_pay_run(self.ws, "DD-1", "2026-12-18", "Preparer", rows)
        self.people = len(rows)

    def bank_details(self):
        keys = [key for key, _label in FIELDS]

        def fill(saved):
            rows = []
            for row in saved["employees"]:
                row = list(row) + [""] * (len(keys) - len(row))
                row[keys.index("bank_routing")], row[keys.index("bank_account")] = "011000015", "555"
                rows.append(row)
            return {**saved, "employees": rows}, None
        update_group(self.store, "employees_pay", dict, fill)

    def test_only_an_approved_run_with_bank_details_and_only_once(self):
        with self.assertRaisesRegex(dd.DirectDepositError, "approved"):
            dd.make_file(self.ws, "DD-1", BANK)
        services.approve_pay_run(self.ws, "DD-1", "Approver")
        with self.assertRaisesRegex(dd.DirectDepositError, "Nobody"):
            dd.make_file(self.ws, "DD-1", BANK)
        self.assertEqual(dd.read(self.ws)["files"], {})
        self.bank_details()
        text, left_out = dd.make_file(self.ws, "DD-1", BANK)
        run = next(r for r in services.pay_runs(self.ws) if r.run_id == "DD-1")
        self.assertEqual(int(text.split("\r\n")[2 + self.people][32:44]), sum(r.net_pay for r in run.results) * 100)
        self.assertEqual(left_out, [])
        with self.assertRaisesRegex(dd.DirectDepositError, "pay everyone twice"):
            dd.make_file(self.ws, "DD-1", BANK)
        self.assertEqual(dd.make_file(self.ws, "DD-1", BANK, again=True)[1], [])

    def test_desktop_dialog_writes_the_file_and_warns_the_second_time(self):
        from PySide6.QtWidgets import QApplication
        from aera.ui.payroll_page import DirectDepositDialog
        self.app = QApplication.instance() or QApplication([])
        services.approve_pay_run(self.ws, "DD-1", "Approver")
        self.bank_details()
        run = next(r for r in services.pay_runs(self.ws) if r.run_id == "DD-1")
        target = self.folder / "pay.ach"
        dialog = DirectDepositDialog(self.ws, run)
        for key, field in dialog.fields.items():
            field.setText(BANK.get(key, ""))
        dialog.make(target)
        self.assertTrue(target.read_bytes().startswith(b"101 021000021"))
        second = DirectDepositDialog(self.ws, run)
        self.assertEqual(second.fields["bank_routing"].text(), BANK["bank_routing"])
        second.make(self.folder / "again.ach")
        self.assertIn("twice", second.notice.text())
        self.assertFalse((self.folder / "again.ach").exists())
