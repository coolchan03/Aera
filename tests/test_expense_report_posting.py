"""Opt-in posting of approved expense report reimbursements. Synthetic data only: the demo engine
stands in for the native engine. One balanced journal is posted (debit each line account, credit the
payment account), a repeat adds nothing, and every refusal saves nothing."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from aera import expense_reports
from aera.company import CompanyService
from aera.company_records import load_state
from aera.expense_reports import ExpenseReportError
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

EXPENSE = DemoEngine.INCOME   # expense account in the synthetic chart
PAYMENT = DemoEngine.BANK     # payment account in the synthetic chart


def fields(**overrides):
    base = {"employee": "Synthetic Employee", "purpose": "Synthetic client visit", "date": "2026-03-05",
            "note": "", "payment_account_id": PAYMENT,
            "lines": [
                {"date": "2026-03-04", "category": "Travel", "description": "Synthetic rail ticket",
                 "amount": "12.50", "account_id": EXPENSE},
                {"date": "2026-03-05", "category": "Meals", "description": "Synthetic lunch",
                 "amount": "10.00", "account_id": EXPENSE},
            ]}
    base.update(overrides)
    return base


class ExpenseReportPostingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Expense Posting")
        self.store = CompanyStore(self.path)

    def _approved(self, **overrides):
        report = expense_reports.create_report(self.store, fields(**overrides))
        rid = report["report_id"]
        expense_reports.submit_report(self.store, rid, "2026-03-06")
        expense_reports.approve_report(self.store, rid, "2026-03-07")
        return rid

    def _saved(self, report_id):
        return expense_reports.get_report(self.store, report_id)

    def test_posts_one_balanced_journal_and_marks_reimbursed(self):
        rid = self._approved()
        company_id = self.store.read().metadata["company_id"]
        result = expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09",
                                                    ref="SYN-REF-1", actor="tester")
        expected_command = str(uuid5(NAMESPACE_URL, f"aera-expense-reports:{company_id}:{rid}"))
        self.assertEqual(result, {"posted": True, "already_posted": False, "command_id": expected_command,
                                  "total": D("22.50")})
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["command_id"], expected_command)
        self.assertEqual(postings[0]["posted_on"], "2026-03-09")
        self.assertEqual(postings[0]["description"],
                         "Expense report ER-0001: Synthetic Employee - Synthetic client visit")
        self.assertEqual(postings[0]["splits"],
                         [[EXPENSE, "12.50"], [EXPENSE, "10.00"], [PAYMENT, "-22.50"]])
        saved = self._saved(rid)
        self.assertEqual((saved["status"], saved["reimbursement_date"], saved["reimbursement_ref"]),
                         ("reimbursed", "2026-03-09", "SYN-REF-1"))
        self.assertEqual((saved["posted"], saved["command_id"], saved["posted_on"]),
                         (True, expected_command, "2026-03-09"))
        self.assertEqual(saved["payment_account_id"], PAYMENT)

    def test_repeat_call_adds_nothing(self):
        rid = self._approved()
        first = expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09")
        self.assertTrue(first["posted"])
        before = read_postings(self.store)
        again = expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-10")
        self.assertEqual(again, {"posted": False, "already_posted": True, "command_id": first["command_id"],
                                 "total": D("22.50")})
        self.assertEqual(read_postings(self.store), before)
        self.assertEqual(self._saved(rid)["reimbursement_date"], "2026-03-09")

    def test_payment_account_argument_is_saved_on_posting(self):
        rid = self._approved(payment_account_id="")
        self.assertEqual(self._saved(rid)["payment_account_id"], "")
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09")
        self.assertIn("payment account", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        result = expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09",
                                                    payment_account_id=PAYMENT)
        self.assertTrue(result["posted"])
        self.assertEqual(self._saved(rid)["payment_account_id"], PAYMENT)
        self.assertEqual(read_postings(self.store)[0]["splits"][-1], [PAYMENT, "-22.50"])

    def test_missing_line_account_refused_and_nothing_saved(self):
        lines = [dict(fields()["lines"][0]), dict(fields()["lines"][1])]
        lines[1].pop("account_id")
        rid = self._approved(lines=lines)
        before = self.store.load_records()
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09")
        self.assertIn("Line 2 (Meals)", str(ctx.exception))
        self.assertIn("Nothing was posted", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self.store.load_records(), before)
        saved = self._saved(rid)
        self.assertEqual((saved["status"], saved["posted"]), ("approved", False))

    def test_missing_service_unknown_report_and_wrong_status_refused(self):
        rid = self._approved()
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, rid, service=None)
        self.assertEqual(str(ctx.exception), "No ledger engine is available. Nothing was posted.")
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, "missing", service=self.service)
        self.assertIn("No saved expense report", str(ctx.exception))
        draft = expense_reports.create_report(self.store, fields())
        for bad in (draft["report_id"],):
            with self.assertRaises(ExpenseReportError) as ctx:
                expense_reports.post_reimbursement(self.store, bad, service=self.service, on="2026-03-09")
            self.assertIn("not approved", str(ctx.exception))
        submitted = expense_reports.create_report(self.store, fields())
        expense_reports.submit_report(self.store, submitted["report_id"], "2026-03-06")
        with self.assertRaises(ExpenseReportError):
            expense_reports.post_reimbursement(self.store, submitted["report_id"], service=self.service,
                                               on="2026-03-09")
        manual = self._approved()
        expense_reports.reimburse_report(self.store, manual, "2026-03-08", "CASH")
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, manual, service=self.service, on="2026-03-09")
        self.assertIn("reimbursed, not approved", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])

    def test_date_before_approval_or_bad_date_refused_before_posting(self):
        rid = self._approved()
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-01")
        self.assertIn("reimbursement date cannot be before", str(ctx.exception))
        self.assertIn("Nothing was posted", str(ctx.exception))
        with self.assertRaises(ExpenseReportError):
            expense_reports.post_reimbursement(self.store, rid, service=self.service, on="not-a-date")
        with self.assertRaises(ExpenseReportError):
            expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09",
                                               ref="x" * 101)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self._saved(rid)["status"], "approved")

    def test_engine_refusal_saves_nothing(self):
        rid = self._approved()

        class Refusing:
            def post(self, *args, **kwargs):
                raise ValueError("engine refused the journal")

        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, rid, service=Refusing(), on="2026-03-09")
        self.assertIn("Posting refused: engine refused the journal", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        saved = self._saved(rid)
        self.assertEqual((saved["status"], saved["posted"], saved["command_id"]), ("approved", False, ""))

    def test_unknown_chart_account_is_refused_by_common_validator(self):
        lines = [dict(fields()["lines"][0], account_id="f" * 32), dict(fields()["lines"][1])]
        rid = self._approved(lines=lines)
        before = self.store.load_records()
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09")
        self.assertIn("Posting refused:", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self.store.load_records(), before)

    def test_manual_reimburse_still_works_and_stays_unposted(self):
        rid = self._approved()
        record = expense_reports.reimburse_report(self.store, rid, "2026-03-08", "SYN-REF-2")
        self.assertEqual((record["status"], record["posted"], record["reimbursement_date"]), ("reimbursed", False,
                                                                                              "2026-03-08"))
        self.assertEqual(read_postings(self.store), [])

    def test_draft_edit_sets_line_and_payment_accounts(self):
        base = fields(payment_account_id="")
        base["lines"] = [dict(line) for line in base["lines"]]
        for line in base["lines"]:
            line.pop("account_id")
        report = expense_reports.create_report(self.store, base)
        self.assertEqual(report["payment_account_id"], "")
        self.assertEqual([line["account_id"] for line in report["lines"]], ["", ""])
        updated = expense_reports.update_report(self.store, report["report_id"],
                                                {"payment_account_id": PAYMENT, "lines": fields()["lines"]})
        self.assertEqual(updated["payment_account_id"], PAYMENT)
        self.assertEqual([line["account_id"] for line in updated["lines"]], [EXPENSE, EXPENSE])
        with self.assertRaises(ExpenseReportError):
            expense_reports.update_report(self.store, report["report_id"], {"payment_account_id": "x" * 129})

    def test_old_saved_report_without_new_fields_loads_and_can_be_posted(self):
        record = expense_reports.create_report(self.store, fields())
        expense_reports.submit_report(self.store, record["report_id"], "2026-03-06")
        expense_reports.approve_report(self.store, record["report_id"], "2026-03-07")
        state = load_state(self.store)
        saved = state["expense_reports"]["reports"][0]
        for key in ("payment_account_id", "posted", "command_id", "posted_on"):
            saved.pop(key)
        for line in saved["lines"]:
            line.pop("account_id")
        self.store.save_records(encode_records(state))
        loaded = expense_reports.get_report(self.store, record["report_id"])
        self.assertEqual((loaded["posted"], loaded["command_id"], loaded["posted_on"], loaded["payment_account_id"]),
                         (False, "", "", ""))
        self.assertEqual([line["account_id"] for line in loaded["lines"]], ["", ""])
        self.assertEqual(loaded["status"], "approved")
        # without accounts posting is refused; the accounts are added on the report, then it posts
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, record["report_id"], service=self.service,
                                               on="2026-03-09")
        self.assertIn("payment account", str(ctx.exception))
        with self.assertRaises(ExpenseReportError) as ctx:
            expense_reports.post_reimbursement(self.store, record["report_id"], service=self.service,
                                               on="2026-03-09", payment_account_id=PAYMENT)
        self.assertIn("Line 1 (Travel)", str(ctx.exception))
        self.assertEqual(read_postings(self.store), [])

    def test_round_trip_and_damaged_posted_fields(self):
        rid = self._approved()
        expense_reports.post_reimbursement(self.store, rid, service=self.service, on="2026-03-09")
        state = load_state(self.store)
        text = encode_records(state)
        self.assertIn('"posted":true', text)
        self.assertEqual(decode_records(text)["expense_reports"], state["expense_reports"])
        self.assertEqual(encode_records(decode_records(text)), text)
        base = load_state(self.store)
        for mutate in (
            lambda group: group["reports"][0].update({"posted": "yes"}),
            lambda group: group["reports"][0].update({"posted": True, "command_id": ""}),
            lambda group: group["reports"][0].update({"posted": True, "posted_on": ""}),
            lambda group: group["reports"][0].update({"posted": True, "posted_on": "not-a-date"}),
            lambda group: group["reports"][0].update({"posted": True, "reimbursement_date": "2026-03-08"}),
            lambda group: group["reports"][0].update({"posted": False}),  # command id left on an unposted report
            lambda group: group["reports"][0]["lines"][0].update({"account_id": 5}),
        ):
            bad = load_state(self.store)
            mutate(bad["expense_reports"])
            self.store.save_records(encode_records(bad))
            with self.assertRaises(ExpenseReportError):
                expense_reports.list_reports(self.store)
            self.store.save_records(encode_records(base))
        self.assertTrue(expense_reports.get_report(self.store, rid)["posted"])


if __name__ == "__main__":
    unittest.main()
