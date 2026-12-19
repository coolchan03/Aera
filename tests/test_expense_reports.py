"""Employee expense reports: numbering, totals, workflow transitions, summary and saved-data checks."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import expense_reports
from aera.company import CompanyService
from aera.company_records import load_state
from aera.expense_reports import ExpenseReportError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


def fields(**overrides):
    base = {"employee": "Synthetic Employee", "purpose": "Synthetic client visit", "date": "2026-03-05",
            "note": "",
            "lines": [
                {"date": "2026-03-04", "category": "Travel", "description": "Synthetic rail ticket",
                 "amount": "12.50"},
                {"date": "2026-03-05", "category": "Meals", "description": "Synthetic lunch", "amount": "10.00"},
            ]}
    base.update(overrides)
    return base


class ExpenseReportStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Reports")
        self.store = CompanyStore(self.path)

    def test_validation_refusals(self):
        bad_cases = [
            fields(employee=""), fields(employee="   "), fields(purpose=""), fields(date="bad-date"),
            fields(date="2026-02-30"), fields(lines=[]), fields(note="x" * 501),
            fields(lines=[{"date": "2026-03-04", "category": "Travel", "description": "", "amount": "0"}]),
            fields(lines=[{"date": "2026-03-04", "category": "Travel", "description": "", "amount": "-1"}]),
            fields(lines=[{"date": "2026-03-04", "category": "Travel", "description": "", "amount": "1.234"}]),
            fields(lines=[{"date": "2026-03-04", "category": "Travel", "description": "", "amount": "abc"}]),
            fields(lines=[{"date": "bad", "category": "Travel", "description": "", "amount": "1.00"}]),
            fields(lines=[{"date": "2026-03-04", "category": "", "description": "", "amount": "1.00"}]),
            fields(lines=[{"date": "2026-03-04", "category": "Travel", "amount": "1.00"}]),
            fields(total="99.99"),
        ]
        for bad in bad_cases:
            with self.assertRaises(ExpenseReportError, msg=bad):
                expense_reports.create_report(self.store, bad)
        self.assertEqual(expense_reports.list_reports(self.store), [])
        with self.assertRaises(ExpenseReportError):
            expense_reports.create_report(self.store, fields(status="draft"))

    def test_numbers_sequential_and_never_reused(self):
        first = expense_reports.create_report(self.store, fields())
        second = expense_reports.create_report(self.store, fields(purpose="Second"))
        self.assertEqual((first["number"], second["number"]), ("ER-0001", "ER-0002"))
        self.assertEqual(first["total"], "22.50")
        self.assertEqual(first["status"], "draft")
        expense_reports.remove_report(self.store, second["report_id"])
        third = expense_reports.create_report(self.store, fields(purpose="Third"))
        self.assertEqual(third["number"], "ER-0003")

    def test_old_saved_list_shape_loads_and_derives_counter(self):
        record = dict(expense_reports.make_report(self.store, fields()), number="ER-0007")
        state = load_state(self.store)
        state["expense_reports"] = [record]
        self.store.save_records(encode_records(state))
        self.assertEqual(expense_reports.list_reports(self.store), [record])
        new = expense_reports.create_report(self.store, fields())
        self.assertEqual(new["number"], "ER-0008")

    def test_draft_edit_and_remove_only(self):
        report = expense_reports.create_report(self.store, fields())
        updated = expense_reports.update_report(self.store, report["report_id"],
                                                {"purpose": "Updated visit",
                                                 "lines": [{"date": "2026-03-06", "category": "Travel",
                                                            "description": "Synthetic taxi", "amount": "7.25"}]})
        self.assertEqual((updated["purpose"], updated["total"]), ("Updated visit", "7.25"))
        self.assertEqual(updated["number"], "ER-0001")
        expense_reports.submit_report(self.store, report["report_id"], "2026-03-07")
        with self.assertRaises(ExpenseReportError):
            expense_reports.update_report(self.store, report["report_id"], {"purpose": "Nope"})
        with self.assertRaises(ExpenseReportError):
            expense_reports.remove_report(self.store, report["report_id"])
        self.assertEqual(expense_reports.get_report(self.store, report["report_id"])["purpose"], "Updated visit")
        other = expense_reports.create_report(self.store, fields())
        self.assertEqual(len(expense_reports.remove_report(self.store, other["report_id"])), 1)

    def test_workflow_transitions(self):
        report = expense_reports.create_report(self.store, fields())
        rid = report["report_id"]
        with self.assertRaises(ExpenseReportError):
            expense_reports.approve_report(self.store, rid, "2026-03-06")
        with self.assertRaises(ExpenseReportError):
            expense_reports.reimburse_report(self.store, rid, "2026-03-08")
        with self.assertRaises(ExpenseReportError):
            expense_reports.reopen_report(self.store, rid)
        submitted = expense_reports.submit_report(self.store, rid, "2026-03-06")
        self.assertEqual((submitted["status"], submitted["submitted_on"]), ("submitted", "2026-03-06"))
        with self.assertRaises(ExpenseReportError):
            expense_reports.submit_report(self.store, rid, "2026-03-07")
        with self.assertRaises(ExpenseReportError):
            expense_reports.reimburse_report(self.store, rid, "2026-03-08")
        approved = expense_reports.approve_report(self.store, rid, "2026-03-07")
        self.assertEqual((approved["status"], approved["approved_on"]), ("approved", "2026-03-07"))
        with self.assertRaises(ExpenseReportError):
            expense_reports.refuse_report(self.store, rid, "2026-03-08")
        reimbursed = expense_reports.reimburse_report(self.store, rid, "2026-03-08", "SYN-REF-1")
        self.assertEqual((reimbursed["status"], reimbursed["reimbursement_date"], reimbursed["reimbursement_ref"]),
                         ("reimbursed", "2026-03-08", "SYN-REF-1"))
        with self.assertRaises(ExpenseReportError):
            expense_reports.reimburse_report(self.store, rid, "2026-03-09")
        with self.assertRaises(ExpenseReportError):
            expense_reports.reopen_report(self.store, rid)

    def test_refuse_and_reopen_clears_dates(self):
        report = expense_reports.create_report(self.store, fields())
        rid = report["report_id"]
        expense_reports.submit_report(self.store, rid, "2026-03-06")
        refused = expense_reports.refuse_report(self.store, rid, "2026-03-07")
        self.assertEqual((refused["status"], refused["refused_on"]), ("refused", "2026-03-07"))
        with self.assertRaises(ExpenseReportError):
            expense_reports.approve_report(self.store, rid, "2026-03-08")
        reopened = expense_reports.reopen_report(self.store, rid)
        self.assertEqual((reopened["status"], reopened["refused_on"], reopened["submitted_on"]), ("draft", "", ""))
        # editing works again after reopen
        edited = expense_reports.update_report(self.store, rid, {"purpose": "Reopened visit"})
        self.assertEqual(edited["purpose"], "Reopened visit")

    def test_bad_workflow_dates_refused(self):
        report = expense_reports.create_report(self.store, fields())
        rid = report["report_id"]
        with self.assertRaises(ExpenseReportError):
            expense_reports.submit_report(self.store, rid, "not-a-date")
        expense_reports.submit_report(self.store, rid, "2026-03-06")
        with self.assertRaises(ExpenseReportError):
            expense_reports.approve_report(self.store, rid, "")
        self.assertEqual(expense_reports.get_report(self.store, rid)["status"], "submitted")
        expense_reports.approve_report(self.store, rid, "2026-03-07")
        with self.assertRaises(ExpenseReportError):
            expense_reports.reimburse_report(self.store, rid, "2026-03-01")  # before approval date
        self.assertEqual(expense_reports.get_report(self.store, rid)["status"], "approved")

    def test_summary_year_filter_totals_and_csv(self):
        first = expense_reports.create_report(self.store, fields())
        expense_reports.submit_report(self.store, first["report_id"], "2026-03-06")
        second = expense_reports.create_report(self.store, fields(date="2025-12-31", purpose="Last year"))
        expense_reports.submit_report(self.store, second["report_id"], "2026-01-02")
        expense_reports.approve_report(self.store, second["report_id"], "2026-01-03")
        all_data = expense_reports.summary(self.store)
        self.assertEqual(all_data["count"], 2)
        self.assertEqual(all_data["totals"]["draft"], D("0.00"))
        self.assertEqual(all_data["totals"]["submitted"], D("22.50"))
        self.assertEqual(all_data["totals"]["approved"], D("22.50"))
        self.assertEqual(all_data["grand_total"], D("45.00"))
        data_2026 = expense_reports.summary(self.store, 2026)
        self.assertEqual(data_2026["count"], 1)
        self.assertEqual(data_2026["rows"][0]["number"], "ER-0001")
        self.assertEqual(data_2026["totals"]["submitted"], D("22.50"))
        self.assertEqual(data_2026["grand_total"], D("22.50"))
        text = expense_reports.reports_csv(all_data["rows"])
        lines = text.splitlines()
        self.assertEqual(lines[0], "Number,Employee,Date,Purpose,Status,Total")
        self.assertEqual(lines[1], "ER-0001,Synthetic Employee,2026-03-05,Synthetic client visit,submitted,22.50")
        self.assertTrue(text.endswith("\n"))
        for bad_year in ("26", "abcd", "1899", "2201", 20260):
            with self.assertRaises(ExpenseReportError):
                expense_reports.summary(self.store, bad_year)

    def test_round_trip_and_deterministic_encoding(self):
        report = expense_reports.create_report(self.store, fields())
        expense_reports.submit_report(self.store, report["report_id"], "2026-03-06")
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["expense_reports"], state["expense_reports"])
        self.assertEqual(encode_records(decode_records(text)), text)

    def test_damaged_saved_data_is_refused(self):
        report = expense_reports.create_report(self.store, fields())
        base = load_state(self.store)

        def write(mutate):
            state = load_state(self.store)
            mutate(state["expense_reports"])
            self.store.save_records(encode_records(state))

        write(lambda group: group["reports"][0].pop("purpose"))
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)
        self.store.save_records(encode_records(base))
        write(lambda group: group["reports"][0].update({"extra": 1}))
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)
        self.store.save_records(encode_records(base))
        write(lambda group: group["reports"][0].update({"status": "paid"}))
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)
        self.store.save_records(encode_records(base))
        write(lambda group: group["reports"][0].update({"status": "approved"}))  # missing dates
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)
        self.store.save_records(encode_records(base))
        write(lambda group: group["reports"][0]["lines"][0].update({"amount": "1.234"}))
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)
        self.store.save_records(encode_records(base))
        write(lambda group: group.update({"next_number": 1}))  # not above highest (ER-0001)
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)
        self.store.save_records(encode_records(base))
        write(lambda group: group["reports"].append(dict(group["reports"][0])))
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)
        self.store.save_records(encode_records(base))
        self.assertEqual(expense_reports.list_reports(self.store)[0]["number"], "ER-0001")
        state = load_state(self.store)
        state["expense_reports"] = "not-a-group"
        self.store.save_records(encode_records(state))
        with self.assertRaises(ExpenseReportError):
            expense_reports.list_reports(self.store)


if __name__ == "__main__":
    unittest.main()
