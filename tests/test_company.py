from pathlib import Path
import tempfile
import unittest
import sqlite3
from datetime import date
from datetime import date
from decimal import Decimal
from aera.company import (CompanyService, list_companies, validate_profile,
                          company_path, reversal_command_from_transaction)
from aera.engine import GnuCashEngine, NativeRuntimeUnavailable
from aera.templates import TEMPLATES
from aera.storage import CompanyFormatError, CompanyStore

class CompanyTests(unittest.TestCase):
    def test_approved_durable_payroll_run_posts_and_recovers_exact_ledger_journal(self):
        from uuid import uuid4
        from unittest.mock import patch
        from aera.engine import NativeResult
        from aera.models import AccountView, BookView
        from aera.payroll import (PayrollError, PayrollRunBook,
                                  SQLitePayrollRunStore)
        from aera.company import PayrollPostingRecoveryRequired
        from aera.permissions import Role, UserPermissions

        class PayrollEngine:
            def __init__(self):
                self.postings = []
                self.transactions = {}

            @staticmethod
            def book(company_id):
                accounts = (("a", "EXPENSE"), ("b", "LIABILITY"),
                            ("c", "EXPENSE"), ("d", "LIABILITY"),
                            ("e", "BANK"))
                return BookView(company_id, "USD", 100, tuple(
                    AccountView(code * 32, company_id, "USD", 100, kind)
                    for code, kind in accounts))

            def create(self, profile, _template):
                payload = b"payroll-ledger"
                self.transactions[payload] = ()
                return NativeResult(payload, self.book(profile.company_id),
                                    details={"transactions": []})

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.book(metadata["company_id"]),
                                    details={"transactions": list(self.transactions[payload])})

            def post(self, payload, metadata, posting):
                self.postings.append(posting)
                transaction_id = str(uuid4())
                transaction = {
                    "id": transaction_id,
                    "posted_on": posting.posted_on.isoformat(),
                    "currency": posting.currency,
                    "description": posting.description,
                    "splits": [{"account_id": split.account_id,
                                "value": {"num": split.value_minor, "denom": 100},
                                "memo": split.memo}
                               for split in posting.splits],
                }
                new_payload = payload + posting.command_id.encode("ascii")
                transactions = (*self.transactions[payload], transaction)
                self.transactions[new_payload] = transactions
                return NativeResult(new_payload, self.book(metadata["company_id"]),
                                    transaction_id, {"transactions": list(transactions)})

        with tempfile.TemporaryDirectory() as folder:
            engine = PayrollEngine()
            service = CompanyService(engine)
            path = Path(folder) / "Payroll.aera"
            store = service.create(path, name="Payroll company")
            company_id = store.read().metadata["company_id"]
            payroll = PayrollRunBook.open(
                SQLitePayrollRunStore(Path(folder) / "payroll.sqlite"),
                book_id=company_id, create=True)
            payroll.record("run-2026-12", "employee-1", "1000.00", "900.00",
                "rules-2026", source_id="calculation-source",
                tax_source_ids=("withholding-rule", "sui-rule"), pay_date=date(2026, 12, 15),
                earnings={"regular": "1000.00"}, deductions={"withholding": "100.00"},
                employer_liabilities={"fica": "76.00", "sui": "8.00"},
                jurisdictional_wages={"US-CA": {"taxable_wages": "800.00",
                                                   "source_ids": ("ca-wage-source",)}})
            payroll.approve("run-2026-12", "approver")
            permissions = UserPermissions("poster", Role.ACCOUNTANT, (company_id,))
            args = dict(posted_on="2026-12-15", cash_account_id="e" * 32,
                earnings_account_ids={"regular": "a" * 32},
                deduction_account_ids={"withholding": "b" * 32},
                employer_expense_account_ids={"fica": "c" * 32, "sui": "c" * 32},
                employer_liability_account_ids={"fica": "d" * 32, "sui": "d" * 32},
                expected_generation=0, actor="poster", approved=True,
                permissions=permissions)
            with patch.object(payroll, "record_payment",
                              side_effect=PayrollError("simulated interrupted save")):
                with self.assertRaises(PayrollPostingRecoveryRequired) as caught:
                    service.post_payroll_run(path, payroll, "run-2026-12", **args)
            self.assertEqual(caught.exception.receipt.generation, 1)
            receipt = service.post_payroll_run(path, payroll, "run-2026-12", **args)
            retry = service.post_payroll_run(path, payroll, "run-2026-12", **args)
            self.assertEqual(receipt, retry)
            self.assertEqual(len(engine.postings), 1)
            self.assertEqual(sorted((split.account_id, split.value_minor)
                                    for split in engine.postings[0].splits),
                [("a" * 32, 100000), ("b" * 32, -10000),
                 ("c" * 32, 800), ("c" * 32, 7600),
                 ("d" * 32, -7600), ("d" * 32, -800), ("e" * 32, -90000)])
            reopened = PayrollRunBook.open(
                SQLitePayrollRunStore(Path(folder) / "payroll.sqlite"), book_id=company_id)
            summary = reopened.statutory_summary(date(2026, 12, 1), date(2026, 12, 31))
            self.assertEqual(summary["net_pay"], "900.00")
            self.assertEqual(summary["recorded_liabilities"], {"fica": "76.00", "sui": "8.00"})
            self.assertTrue(summary["liabilities_reconciled"])
            self.assertEqual(summary["recorded_employee_withholdings"],
                             {"employee withholding: withholding": "100.00"})
            self.assertTrue(summary["employee_withholdings_reconciled"])
            self.assertEqual(len(reopened.ledger_receipts), 1)
            payroll_receipt = reopened.ledger_receipts[0]
            self.assertEqual(payroll_receipt["run_id"], "run-2026-12")
            self.assertEqual(payroll_receipt["native_receipt"]["native_transaction_id"],
                             receipt.native_transaction_id)
            self.assertEqual(
                [(split["value_minor"], split["memo"])
                 for split in payroll_receipt["command"]["splits"]],
                [(100000, "Payroll run run-2026-12 earnings: regular"),
                 (-10000, "Payroll run run-2026-12 deduction: withholding"),
                 (7600, "Payroll run run-2026-12 employer cost: fica"),
                 (-7600, "Payroll run run-2026-12 employer liability: fica"),
                 (800, "Payroll run run-2026-12 employer cost: sui"),
                 (-800, "Payroll run run-2026-12 employer liability: sui"),
                 (-90000, "Payroll run run-2026-12 net pay")])
            reversal_args = dict(posted_on="2026-12-16", expected_generation=1,
                                 actor="poster", approved=True, permissions=permissions)
            with patch.object(reopened, "reverse_payment",
                              side_effect=PayrollError("simulated reversal audit interruption")):
                with self.assertRaises(PayrollPostingRecoveryRequired):
                    service.reverse_payroll_run(
                        path, reopened, "run-2026-12", **reversal_args)
            reversal = service.reverse_payroll_run(
                path, reopened, "run-2026-12", **reversal_args)
            replay = service.reverse_payroll_run(
                path, reopened, "run-2026-12", **reversal_args)
            self.assertEqual(reversal["receipt"], replay["receipt"])
            self.assertEqual(len(engine.postings), 2)
            self.assertEqual(
                [split.value_minor for split in engine.postings[1].splits],
                [-100000, 10000, -7600, 7600, -800, 800, 90000])
            after_reversal = PayrollRunBook.open(
                SQLitePayrollRunStore(Path(folder) / "payroll.sqlite"), book_id=company_id)
            self.assertEqual(len(after_reversal.payment_reversals), 1)
            self.assertEqual(len(after_reversal.liability_reversals), 3)
            corrected = after_reversal.correct(
                "run-2026-12", "run-2026-12-correction", "1100.00", "990.00",
                "rules-2026", earnings={"regular": "1100.00"},
                deductions={"withholding": "110.00"},
                employer_liabilities={"fica": "82.60", "sui": "9.00"},
                jurisdictional_wages={"US-CA": {"taxable_wages": "900.00",
                                                   "source_ids": ("ca-wage-correction-source",)}})
            after_reversal.approve(corrected.run_id, "approver")
            correction_args = dict(args)
            correction_args.update(expected_generation=2)
            service.post_payroll_run(
                path, after_reversal, corrected.run_id, **correction_args)
            final_book = PayrollRunBook.open(
                SQLitePayrollRunStore(Path(folder) / "payroll.sqlite"), book_id=company_id)
            final_summary = final_book.statutory_summary(
                date(2026, 12, 1), date(2026, 12, 31))
            self.assertEqual(final_summary["gross_wages"], "1100.00")
            self.assertEqual(final_summary["net_pay"], "990.00")
            self.assertEqual(final_summary["recorded_employee_withholdings"],
                             {"employee withholding: withholding": "110.00"})
            self.assertEqual(final_summary["recorded_liabilities"],
                             {"fica": "82.60", "sui": "9.00"})
            self.assertTrue(final_summary["employee_withholdings_reconciled"])
            self.assertTrue(final_summary["liabilities_reconciled"])
            self.assertTrue(final_summary["source_coverage_complete"])
            self.assertEqual(final_summary["run_count"], 1)
            self.assertEqual(final_book.get("run-2026-12").gross, "1000.00")
            self.assertEqual(final_book.get("run-2026-12-correction").corrects_run_id,
                             "run-2026-12")
            self.assertEqual(len(final_book.ledger_receipts), 2)
            ledger_report = service.reconcile_payroll_ledger(
                path, final_book, date(2026, 12, 1), date(2026, 12, 31),
                permissions=permissions)
            self.assertTrue(ledger_report["reconciled"])
            self.assertEqual(ledger_report["missing_or_mismatched"], ())
            self.assertEqual(len(ledger_report["transactions"]), 3)
            from aera.payroll import (PayrollTaxRuleBook, PayrollReportBook,
                                      SQLitePayrollFilingStore, DirectDepositBook,
                                      PayrollCalculator)
            from aera.nacha import NachaOrigin, PayrollDeposit
            report_store = SQLitePayrollFilingStore(Path(folder) / "payroll.sqlite")
            report_book = PayrollReportBook.open(
                report_store, book_id=company_id, create=True)
            tax_rules = PayrollTaxRuleBook()
            tax_rules.register(kind="withholding", jurisdiction="US-CA", version="2026",
                               rate_percent="0", effective_on=date(2026, 1, 1),
                               source_id="withholding-rule")
            tax_rules.register(kind="unemployment", jurisdiction="US-CA", version="2026",
                               rate_percent="1.00", effective_on=date(2026, 1, 1),
                               source_id="sui-rule")
            sourced_report = service.prepare_payroll_withholding_report(
                path, final_book, date(2026, 12, 1), date(2026, 12, 31), tax_rules,
                jurisdictions=({"jurisdiction": "US-CA", "withholding_label": "withholding",
                                "taxable_wages": "900.00", "withheld_amount": "110.00",
                                "source_ids": ("ca-wage-correction-source",)},),
                permissions=permissions, report_book=report_book)
            self.assertTrue(sourced_report["reconciled"])
            self.assertEqual(sourced_report["company_id"], company_id)
            self.assertEqual(sourced_report["report"]["total_withheld"], "110.00")
            self.assertTrue(sourced_report["native_transaction_ids"])
            self.assertEqual(len(sourced_report["reconciliation_sha256"]), 64)
            repeated_report = service.prepare_payroll_withholding_report(
                path, final_book, date(2026, 12, 1), date(2026, 12, 31), tax_rules,
                jurisdictions=({"jurisdiction": "US-CA", "withholding_label": "withholding",
                                "taxable_wages": "900.00", "withheld_amount": "110.00",
                                "source_ids": ("ca-wage-correction-source",)},),
                permissions=permissions, report_book=report_book)
            self.assertEqual(repeated_report["report_snapshot_id"],
                             sourced_report["report_snapshot_id"])
            self.assertEqual(len(report_book.snapshots), 1)
            unemployment_report = service.prepare_payroll_unemployment_report(
                path, final_book, date(2026, 12, 1), date(2026, 12, 31), tax_rules,
                jurisdictions=({"jurisdiction": "US-CA", "liability_label": "sui",
                                "taxable_wages": "900.00",
                                "source_ids": ("ca-wage-correction-source",)},),
                permissions=permissions, report_book=report_book)
            self.assertTrue(unemployment_report["reconciled"])
            self.assertEqual(unemployment_report["report"]["total_contribution"], "9.00")
            self.assertTrue(unemployment_report["native_transaction_ids"])
            self.assertEqual(len(unemployment_report["reconciliation_sha256"]), 64)
            restored_reports = PayrollReportBook.open(
                SQLitePayrollFilingStore(Path(folder) / "payroll.sqlite"),
                book_id=company_id)
            self.assertEqual(len(restored_reports.snapshots), 2)
            self.assertEqual({row["kind"] for row in restored_reports.snapshots},
                             {"withholding", "unemployment"})
            self.assertEqual({row["snapshot_id"] for row in restored_reports.snapshots},
                             {sourced_report["report_snapshot_id"],
                              unemployment_report["report_snapshot_id"]})
            self.assertEqual({row["report"]["sha256"] for row in restored_reports.snapshots},
                             {sourced_report["report"]["sha256"],
                              unemployment_report["report"]["sha256"]})
            with self.assertRaisesRegex(PayrollError, "company does not match"):
                PayrollReportBook.open(report_store, book_id="another-company",
                                       create=True).record_reconciled(
                    "withholding", sourced_report)
            connection = sqlite3.connect(report_store.path)
            try:
                report_payload_row = connection.execute(
                    "SELECT payload FROM payroll_rule_state WHERE book_id=?",
                    ("reports:" + company_id,)).fetchone()
            finally:
                connection.close()
            import json
            changed_report_payload = json.loads(report_payload_row[0])
            changed_report_payload["snapshots"][0]["report"]["total_withheld"] = "111.00"
            connection = sqlite3.connect(report_store.path)
            try:
                connection.execute("UPDATE payroll_rule_state SET payload=? WHERE book_id=?",
                                   (json.dumps(changed_report_payload, sort_keys=True,
                                               separators=(",", ":")),
                                    "reports:" + company_id))
                connection.commit()
            finally:
                connection.close()
            with self.assertRaisesRegex(PayrollError, "integrity verification"):
                PayrollReportBook.open(report_store, book_id=company_id)
            direct_deposits = DirectDepositBook()
            direct_deposits.add("employee-1", "bank-destination-token", "consent-source",
                                consented=True)
            ach_file = PayrollCalculator().build_nacha_for_approved_runs(
                run_book=final_book, direct_deposit_book=direct_deposits,
                run_ids=("run-2026-12-correction",), deposits=(PayrollDeposit(
                    "employee-1", "bank-destination-token", "Ada Example", "121000248",
                    "9876543210", "checking", 99000),),
                origin=NachaOrigin("021000021", "1123456789", "Example Bank",
                    "Aera Payroll", "Example Co", "1123456789", "021000021",
                    "123456789"), ledger_reconciliation=ledger_report,
                created_on=date(2026, 12, 16), effective_on=date(2026, 12, 17),
                creation_time="0915")
            ach_lines = ach_file.splitlines()
            self.assertEqual(len(ach_lines), 10)
            employee_credit = next(row for row in ach_lines if row.startswith("622"))
            company_debit = next(row for row in ach_lines if row.startswith("627"))
            self.assertEqual(int(employee_credit[29:39]), 99000)
            self.assertEqual(int(company_debit[29:39]), 99000)
            company_snapshot = store.read()
            tampered_transactions = [dict(row) for row in
                                     engine.transactions[company_snapshot.native_payload]]
            changed_correction = dict(tampered_transactions[-1])
            changed_splits = [dict(split) for split in changed_correction["splits"]]
            changed_value = dict(changed_splits[0]["value"])
            changed_value["num"] += 1
            changed_splits[0]["value"] = changed_value
            changed_correction["splits"] = changed_splits
            tampered_transactions[-1] = changed_correction
            engine.transactions[company_snapshot.native_payload] = tuple(tampered_transactions)
            tampered_report = service.reconcile_payroll_ledger(
                path, final_book, date(2026, 12, 1), date(2026, 12, 31),
                permissions=permissions)
            self.assertFalse(tampered_report["reconciled"])
            self.assertEqual(tampered_report["missing_or_mismatched"], (
                ("run-2026-12-correction",
                 "payroll transaction missing or does not match its receipt"),))
            with self.assertRaisesRegex(PayrollError, "reconciled ledger report"):
                PayrollCalculator().build_nacha_for_approved_runs(
                    run_book=final_book, direct_deposit_book=direct_deposits,
                    run_ids=("run-2026-12-correction",), deposits=(PayrollDeposit(
                        "employee-1", "bank-destination-token", "Ada Example", "121000248",
                        "9876543210", "checking", 99000),),
                    origin=NachaOrigin("021000021", "1123456789", "Example Bank",
                        "Aera Payroll", "Example Co", "1123456789", "021000021",
                        "123456789"), ledger_reconciliation=tampered_report,
                    created_on=date(2026, 12, 16), effective_on=date(2026, 12, 17),
                    creation_time="0915")
            with self.assertRaisesRegex(PayrollError, "consented destination reference"):
                PayrollCalculator().build_nacha_for_approved_runs(
                    run_book=final_book, direct_deposit_book=direct_deposits,
                    run_ids=("run-2026-12-correction",), deposits=(PayrollDeposit(
                        "employee-1", "different-bank-token", "Ada Example", "121000248",
                        "9876543210", "checking", 99000),),
                    origin=NachaOrigin("021000021", "1123456789", "Example Bank",
                        "Aera Payroll", "Example Co", "1123456789", "021000021",
                        "123456789"), ledger_reconciliation=ledger_report,
                    created_on=date(2026, 12, 16), effective_on=date(2026, 12, 17),
                    creation_time="0915")
            with self.assertRaisesRegex(ValueError, "reconciled native ledger"):
                service.prepare_payroll_withholding_report(
                    path, final_book, date(2026, 12, 1), date(2026, 12, 31), tax_rules,
                    jurisdictions=({"jurisdiction": "US-CA", "withholding_label": "withholding",
                                    "taxable_wages": "900.00", "withheld_amount": "110.00",
                                    "source_ids": ("ca-wage-correction-source",)},),
                    permissions=permissions)
            with self.assertRaisesRegex(ValueError, "reconciled native ledger"):
                service.prepare_payroll_unemployment_report(
                    path, final_book, date(2026, 12, 1), date(2026, 12, 31), tax_rules,
                    jurisdictions=({"jurisdiction": "US-CA", "liability_label": "sui",
                                    "taxable_wages": "900.00",
                                    "source_ids": ("ca-wage-correction-source",)},),
                    permissions=permissions)

    def test_durable_overhead_allocation_posts_exact_company_scoped_journal(self):
        from pathlib import Path
        from uuid import uuid4
        from aera.engine import NativeResult
        from aera.models import AccountView, BookView
        from aera.permissions import Role, UserPermissions
        from aera.planning import (OverheadAllocationBook, SQLiteOverheadAllocationStore)

        class AllocationEngine:
            def __init__(self):
                self.postings = []

            @staticmethod
            def make_book(company_id):
                return BookView(company_id, "USD", 100, tuple(
                    AccountView(account_id, company_id, "USD", 100, "EXPENSE")
                    for account_id in ("a" * 32, "b" * 32, "c" * 32)))

            def create(self, profile, _template):
                return NativeResult(b"allocation-company", self.make_book(profile.company_id))

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.make_book(metadata["company_id"]))

            def post(self, payload, metadata, posting):
                self.postings.append(posting)
                return NativeResult(payload + posting.command_id.encode("ascii"),
                                    self.make_book(metadata["company_id"]), uuid4().hex)

        with tempfile.TemporaryDirectory() as folder:
            engine = AllocationEngine()
            service = CompanyService(engine)
            path = Path(folder) / "Allocation.aera"
            company = service.create(path, name="Allocation test")
            company_id = company.read().metadata["company_id"]
            book = OverheadAllocationBook(
                store=SQLiteOverheadAllocationStore(Path(folder) / "overhead.sqlite"),
                book_id=company_id, create=True)
            book.define_pool("rent", "Rent", "100.00", "rent-invoice")
            book.define_driver("rent", "labor_hours", {"job-a": "3", "job-b": "1"},
                               "reviewed-hours")
            book.allocate("rent", period_start=date(2026, 1, 1),
                          period_end=date(2026, 1, 31), run_id="jan-rent",
                          targets={"job-a": "hour", "job-b": "hour"})
            receipt = service.post_overhead_allocation(
                path, book, "jan-rent", pool_account_id="c" * 32,
                target_account_ids={"job-a": "a" * 32, "job-b": "b" * 32},
                expected_generation=0, actor="reviewer", approved=True,
                permissions=UserPermissions("reviewer", Role.ACCOUNTANT, (company_id,)))
            self.assertEqual(receipt.generation, 1)
            self.assertEqual(sorted((split.account_id, split.value_minor)
                                    for split in engine.postings[0].splits),
                             [("a" * 32, 7500), ("b" * 32, 2500), ("c" * 32, -10000)])
            retried = service.post_overhead_allocation(
                path, book, "jan-rent", pool_account_id="c" * 32,
                target_account_ids={"job-a": "a" * 32, "job-b": "b" * 32},
                expected_generation=0, actor="reviewer", approved=True,
                permissions=UserPermissions("reviewer", Role.ACCOUNTANT, (company_id,)))
            self.assertEqual(retried, receipt)
            self.assertEqual(len(engine.postings), 1)
            self.assertEqual(book.ledger_receipts["jan-rent"]["native_transaction_id"],
                             receipt.native_transaction_id)

    def test_prepaid_and_accrual_schedule_entries_post_and_tie_to_ledger(self):
        from dataclasses import asdict
        from datetime import date
        from uuid import uuid4
        from aera.engine import NativeResult
        from aera.models import AccountView, BookView
        from aera.schedules import (AccrualSchedule, PrepaidSchedule,
                                    SQLitePrepaidScheduleStore)

        class SchedulePostingEngine:
            def __init__(self):
                self.postings = []

            @staticmethod
            def book(metadata):
                company = metadata["company_id"]
                return BookView(company, "USD", 100, tuple(
                    AccountView(code * 32, company, "USD", 100, kind)
                    for code, kind in (("a", "ASSET"), ("b", "BANK"),
                                       ("c", "EXPENSE"), ("d", "LIABILITY"))))

            def create(self, profile, _template):
                return NativeResult(b"schedule-ledger-v1", self.book(asdict(profile)))

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.book(metadata))

            def post(self, payload, metadata, posting):
                self.postings.append(posting)
                return NativeResult(payload + posting.command_id.encode("ascii"),
                                    self.book(metadata), uuid4().hex)

        with tempfile.TemporaryDirectory() as folder:
            engine = SchedulePostingEngine()
            service = CompanyService(engine)
            path = Path(folder) / "Schedule.aera"
            company_store = service.create(path, name="Synthetic schedule company")
            company_id = company_store.read().metadata["company_id"]
            with self.assertRaisesRegex(ValueError, "durable"):
                service.post_schedule_entry(
                    path, PrepaidSchedule("ephemeral"), entry_id="funding",
                    entry_date=date(2026, 12, 31), kind="addition", amount="100.00",
                    source_id="ephemeral-funding", schedule_account_id="a" * 32,
                    counter_account_id="b" * 32, expected_generation=0,
                    actor="reviewer", approved=True)
            store = SQLitePrepaidScheduleStore(Path(folder) / "schedules.sqlite")
            prepaid = PrepaidSchedule("prepaid", company_id=company_id, store=store, create=True)
            foreign = PrepaidSchedule("foreign", company_id="another-company",
                                      store=store, create=True)
            with self.assertRaisesRegex(ValueError, "company"):
                service.post_schedule_entry(
                    path, foreign, entry_id="funding", entry_date=date(2026, 12, 31),
                    kind="addition", amount="100.00", source_id="foreign-funding",
                    schedule_account_id="a" * 32, counter_account_id="b" * 32,
                    expected_generation=0, actor="reviewer", approved=True)
            self.assertEqual(engine.postings, [])
            prepaid_first = service.post_schedule_entry(
                path, prepaid, entry_id="funding", entry_date=date(2026, 12, 31),
                kind="addition", amount="100.00", source_id="prepaid-funding",
                schedule_account_id="a" * 32, counter_account_id="b" * 32,
                expected_generation=0, actor="reviewer", approved=True)
            prepaid_second = service.post_schedule_entry(
                path, prepaid, entry_id="release", entry_date=date(2027, 1, 31),
                kind="release", amount="25.00", source_id="prepaid-release",
                schedule_account_id="a" * 32, counter_account_id="c" * 32,
                expected_generation=prepaid_first.generation,
                actor="reviewer", approved=True)
            self.assertEqual(prepaid_second.generation, 2)
            self.assertEqual(prepaid.reconcile_to_ledger(date(2027, 1, 31), "75.00")["tied"], True)
            self.assertEqual(prepaid.entry_by_source("prepaid-release").ledger_receipt["posted_on"],
                             "2027-01-31")
            self.assertEqual(prepaid.entry_by_source("prepaid-release").ledger_receipt["native_transaction_id"],
                             prepaid_second.native_transaction_id)
            self.assertEqual(prepaid.entry_by_source("prepaid-release").ledger_receipt["splits"],
                             ({"account_id": "c" * 32, "value": "25.00",
                               "memo": "Schedule source prepaid-release"},
                              {"account_id": "a" * 32, "value": "-25.00",
                               "memo": "Schedule source prepaid-release"}))
            reopened_prepaid = PrepaidSchedule("prepaid", company_id=company_id, store=store)
            self.assertEqual(reopened_prepaid.entry_by_source("prepaid-release").ledger_receipt,
                             prepaid.entry_by_source("prepaid-release").ledger_receipt)
            retry = service.post_schedule_entry(
                path, prepaid, entry_id="funding", entry_date=date(2026, 12, 31),
                kind="addition", amount="100.00", source_id="prepaid-funding",
                schedule_account_id="a" * 32, counter_account_id="b" * 32,
                expected_generation=0, actor="reviewer", approved=True)
            self.assertEqual(retry, prepaid_first)
            self.assertEqual(len(engine.postings), 2)

            accrual = AccrualSchedule("accrual", company_id=company_id, store=store, create=True)
            accrual_first = service.post_schedule_entry(
                path, accrual, entry_id="accrue", entry_date=date(2026, 12, 31),
                kind="addition", amount="250.00", source_id="accrual-addition",
                schedule_account_id="d" * 32, counter_account_id="c" * 32,
                expected_generation=prepaid_second.generation,
                actor="reviewer", approved=True)
            service.post_schedule_entry(
                path, accrual, entry_id="pay", entry_date=date(2027, 1, 15),
                kind="release", amount="100.00", source_id="accrual-payment",
                schedule_account_id="d" * 32, counter_account_id="b" * 32,
                expected_generation=accrual_first.generation,
                actor="reviewer", approved=True)
            self.assertEqual(accrual.reconcile_to_ledger(date(2027, 1, 31), "-150.00")["tied"], True)
            self.assertEqual([split.value_minor for split in engine.postings[0].splits], [10000, -10000])
            self.assertEqual([split.value_minor for split in engine.postings[1].splits], [2500, -2500])
            self.assertEqual([split.value_minor for split in engine.postings[2].splits], [25000, -25000])
            self.assertEqual([split.value_minor for split in engine.postings[3].splits], [10000, -10000])

    def test_schedule_post_recovers_if_durable_schedule_write_fails_after_ledger_post(self):
        from dataclasses import asdict
        from datetime import date
        from uuid import uuid4
        from aera.company import SchedulePostingRecoveryRequired
        from aera.engine import NativeResult
        from aera.models import AccountView, BookView
        from aera.schedules import PrepaidSchedule, ScheduleError, SQLitePrepaidScheduleStore

        class FailOnceStore(SQLitePrepaidScheduleStore):
            fail_next = False

            def save(self, schedule_id, expected_revision, value):
                if self.fail_next:
                    self.fail_next = False
                    raise ScheduleError("synthetic post-commit schedule failure")
                return super().save(schedule_id, expected_revision, value)

        class Engine:
            def __init__(self):
                self.postings = []

            @staticmethod
            def book(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("b" * 32, identity, "USD", 100, "BANK")))

            def create(self, profile, _template):
                return NativeResult(b"recovery-company", self.book(asdict(profile)))

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.book(metadata))

            def post(self, payload, metadata, posting):
                self.postings.append(posting)
                return NativeResult(payload + posting.command_id.encode("ascii"),
                                    self.book(metadata), uuid4().hex)

        with tempfile.TemporaryDirectory() as folder:
            engine = Engine()
            service = CompanyService(engine)
            path = Path(folder) / "Recovery.aera"
            company_store = service.create(path, name="Synthetic schedule recovery")
            company_id = company_store.read().metadata["company_id"]
            store = FailOnceStore(Path(folder) / "schedules.sqlite")
            schedule = PrepaidSchedule("recovery", company_id=company_id,
                                       store=store, create=True)
            values = {"entry_id": "fund-1", "entry_date": date(2026, 12, 31),
                      "kind": "addition", "amount": "20.00", "source_id": "fund-source",
                      "schedule_account_id": "a" * 32, "counter_account_id": "b" * 32,
                      "expected_generation": 0, "actor": "reviewer", "approved": True}
            store.fail_next = True
            with self.assertRaises(SchedulePostingRecoveryRequired) as caught:
                service.post_schedule_entry(path, schedule, **values)
            self.assertEqual(caught.exception.receipt.generation, 1)

            reopened = PrepaidSchedule("recovery", company_id=company_id, store=store)
            recovered_receipt = service.post_schedule_entry(path, reopened, **values)

            self.assertEqual(recovered_receipt, caught.exception.receipt)
            self.assertEqual(reopened.balance, "20.00")
            self.assertEqual(reopened.entries[0].ledger_receipt["native_transaction_id"],
                             recovered_receipt.native_transaction_id)
            self.assertEqual(len(engine.postings), 1)

    def test_reversal_command_inverts_exact_native_splits_and_links_source(self):
        transaction = {
            "id": "11111111-2222-4333-8444-555555555555",
            "posted_on": "2026-11-30", "currency": "USD",
            "description": "Synthetic original receipt",
            "splits": [
                {"account_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                 "value": {"num": 12525, "denom": 100}, "memo": "cash"},
                {"account_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                 "value": {"num": -12525, "denom": 100}, "memo": "income"},
            ],
        }

        reversal = reversal_command_from_transaction(
            transaction, company_id="12345678-1234-4234-8234-123456789abc",
            command_id="33333333-3333-4333-8333-333333333333", posted_on="2026-12-01")

        self.assertEqual(reversal.description, "Reversal of 11111111-2222-4333-8444-555555555555: Synthetic original receipt")
        self.assertEqual([split.account_id for split in reversal.splits],
                         ["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                          "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"])
        self.assertEqual([split.value for split in reversal.splits], ["-125.25", "125.25"])

    def test_reversal_preview_includes_exact_reconciliation_impact_before_posting(self):
        from datetime import date
        from aera.engine import NativeResult
        from aera.models import AccountView, BookView
        from aera.reconciliation import ReconciliationBook

        class ReversalPreviewEngine:
            def __init__(self):
                self.postings = []

            def create(self, profile, _template):
                identity = profile.company_id
                book = BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "BANK"),
                    AccountView("b" * 32, identity, "USD", 100, "INCOME")))
                return NativeResult(b"synthetic reversal fixture", book)

            def inspect(self, payload, metadata):
                identity = metadata["company_id"]
                book = BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "BANK"),
                    AccountView("b" * 32, identity, "USD", 100, "INCOME")))
                return NativeResult(payload, book, details={"transactions": [{
                    "id": "11111111-2222-4333-8444-555555555555",
                    "posted_on": "2026-11-30", "currency": "USD",
                    "description": "Original receipt", "splits": [
                        {"account_id": "a" * 32, "value": {"num": 12525, "denom": 100}},
                        {"account_id": "b" * 32, "value": {"num": -12525, "denom": 100}}]}]})

            def post(self, payload, metadata, posting):
                self.postings.append(posting)
                return NativeResult(payload + posting.command_id.encode("ascii"),
                                    self.inspect(payload, metadata).book, uuid4().hex)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Synthetic.aera"
            engine = ReversalPreviewEngine()
            service = CompanyService(engine)
            snapshot = service.create(path, name="Synthetic reversal preview").read()
            reconciliations = ReconciliationBook()
            statement = reconciliations.start("a" * 32, date(2026, 12, 1), "10.00", "135.25")
            reconciliations.match(statement.statement_id,
                                  "11111111-2222-4333-8444-555555555555", "125.25", "bank-row")
            reconciliations.finish(statement.statement_id)

            plan = service.prepare_transaction_reversal(
                path, "11111111-2222-4333-8444-555555555555", "2026-12-02",
                reconciliation_books=(reconciliations,))
            self.assertEqual(plan["expected_generation"], snapshot.generation)
            self.assertEqual([split.value for split in plan["command"].splits], ["-125.25", "125.25"])
            self.assertEqual(len(plan["reconciliation_impacts"]), 1)
            impact = plan["reconciliation_impacts"][0]
            self.assertEqual(impact["statement_id"], statement.statement_id)
            self.assertEqual(impact["status"], "reconciled")
            self.assertEqual(impact["matched_amount"], "125.25")

            reversal_receipt = service.post(
                path, plan["command"], expected_generation=plan["expected_generation"],
                actor="synthetic-reviewer", approved=True)
            replacement = PostingCommand(
                "44444444-4444-4444-8444-444444444444", snapshot.metadata["company_id"],
                "2026-12-02", "USD", "Corrected replacement receipt",
                (SplitInput("a" * 32, "120.00"), SplitInput("b" * 32, "-120.00")))
            replacement_receipt = service.post(
                path, replacement, expected_generation=reversal_receipt.generation,
                actor="synthetic-reviewer", approved=True)
            self.assertEqual((reversal_receipt.generation, replacement_receipt.generation), (1, 2))
            self.assertEqual([split.value_minor for split in engine.postings[0].splits], [-12525, 12525])
            self.assertEqual([split.value_minor for split in engine.postings[1].splits], [12000, -12000])

    def test_four_templates_have_unique_codes_and_valid_parents(self):
        self.assertEqual(set(TEMPLATES), {"business", "hoa", "nonprofit", "government"})
        for key, accounts in TEMPLATES.items():
            with self.subTest(template=key):
                seen = set()
                for item in accounts:
                    self.assertNotIn(item.code, seen)
                    if item.parent_code:
                        self.assertIn(item.parent_code, seen)
                    seen.add(item.code)
                self.assertTrue(any(a.account_type == "BANK" and not a.placeholder for a in accounts))
                self.assertTrue(any(a.account_type == "INCOME" and not a.placeholder for a in accounts))
                self.assertFalse(any("imbalance" in a.name.lower() for a in accounts))

    def test_profile_validates_settings_without_inventing_balances(self):
        profile = validate_profile("  Example HOA  ", "hoa", "USD", 7)
        self.assertEqual(profile.name, "Example HOA")
        self.assertEqual(profile.fiscal_year_start_month, 7)
        self.assertEqual(profile.currency, "USD")
        self.assertNotEqual(profile.company_id, validate_profile("Example HOA", "hoa", "USD", 7).company_id)

    def test_bad_profile_fails_before_native_work(self):
        for changes in (dict(name=""), dict(name="bad" + chr(0)),
                        dict(template="unknown"), dict(currency="BTC"),
                        dict(fiscal_year_start_month=0), dict(fiscal_year_start_month=True)):
            args = dict(name="Synthetic", template="business", currency="USD", fiscal_year_start_month=1)
            args.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_profile(**args)

    def test_file_name_is_validated_without_silent_extension_change(self):
        self.assertEqual(company_path(Path("Example.aera")).name, "Example.aera")
        for name in ("Example.sqlite", "Example.aera-journal", "CON.aera", "Example.aera."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                company_path(Path(name))

    def test_missing_native_interpreter_fails_without_company_file(self):
        with tempfile.TemporaryDirectory(prefix="company-tests-") as folder:
            target = Path(folder) / "Example.aera"
            engine = GnuCashEngine(Path(folder) / "missing-python.exe", Path(folder) / "native")
            service = CompanyService(engine)
            with self.assertRaises(NativeRuntimeUnavailable):
                service.create(target, name="Synthetic", template="business")
            self.assertFalse(target.exists())

    def test_existing_company_path_is_never_passed_to_engine(self):
        class NeverCalledEngine:
            def create(self, *args, **kwargs):
                raise AssertionError("Existing file must be rejected before native mutation.")
        with tempfile.TemporaryDirectory(prefix="company-no-overwrite-") as folder:
            target = Path(folder) / "Existing.aera"
            target.write_bytes(b"existing synthetic content")
            with self.assertRaises(FileExistsError):
                CompanyService(NeverCalledEngine()).create(target, name="Synthetic")
            self.assertEqual(target.read_bytes(), b"existing synthetic content")

    def test_setup_rejections_preserve_destinations_and_fail_closed_on_versions(self):
        class CountingEngine:
            calls = 0
            def create(self, *args, **kwargs):
                self.calls += 1
                raise AssertionError("Rejected setup must not invoke native creation.")

        with tempfile.TemporaryDirectory(prefix="company-rejections-") as folder:
            engine = CountingEngine()
            service = CompanyService(engine)
            invalid_target = Path(folder) / "invalid-fiscal.aera"
            for options in ({"fiscal_year_start_month": 0},
                            {"fiscal_year_start_month": 13},
                            {"fiscal_year_start_month": True}):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    service.create(invalid_target, name="Synthetic", **options)
                self.assertFalse(invalid_target.exists())
            target = Path(folder) / "existing.aera"
            target.write_bytes(b"preserve-me")
            with self.assertRaises(FileExistsError):
                service.create(target, name="Synthetic")
            self.assertEqual(engine.calls, 0)
            with self.assertRaises((CompanyFormatError, sqlite3.DatabaseError)):
                CompanyStore(target).read()
            # Replace with a valid synthetic envelope, then simulate a future
            # format version to verify readers reject without rewriting it.
            valid = Path(folder) / "versioned.aera"
            CompanyStore.create(valid, {
                "company_id": "11111111-1111-4111-8111-111111111111",
                "name": "Synthetic version gate",
            }, b"synthetic-native-payload")
            with sqlite3.connect(valid) as db:
                db.execute("PRAGMA user_version=999")
            db.close()
            before = valid.read_bytes()
            with self.assertRaisesRegex(CompanyFormatError, "unsupported"):
                CompanyStore(valid).read()
            self.assertEqual(valid.read_bytes(), before)

    def test_company_listing_can_read_encrypted_files_with_password(self):
        with tempfile.TemporaryDirectory(prefix="company-listing-") as folder:
            target = Path(folder) / "Encrypted.aera"
            CompanyStore.create(target, {"company_id": "11111111-1111-4111-8111-111111111111",
                                         "name": "Encrypted"}, b"native",
                                encryption_password="company password")
            self.assertIn("error", list_companies(folder)[0])
            listed = list_companies(folder, encryption_password="company password")
            self.assertEqual(listed[0]["metadata"]["name"], "Encrypted")

    def test_unauthorized_service_post_and_rename_leave_company_unchanged(self):
        from aera.permissions import Role, UserPermissions, PermissionDenied

        class NeverCalledEngine:
            def inspect(self, *args, **kwargs):
                raise AssertionError("Unauthorized operation reached the native engine.")

        with tempfile.TemporaryDirectory(prefix="company-service-denial-") as folder:
            target = Path(folder) / "company.aera"
            company_id = "11111111-1111-4111-8111-111111111111"
            store = CompanyStore.create(target, {"company_id": company_id, "name": "Synthetic"}, b"native")
            before = target.read_bytes()
            service = CompanyService(NeverCalledEngine())
            viewer = UserPermissions("viewer", Role.VIEWER, (company_id,))
            with self.assertRaises(PermissionDenied):
                service.rename(target, "Unauthorized rename", actor="viewer",
                               expected_generation=0, permissions=viewer)
            from aera.models import PostingCommand, SplitInput
            command = PostingCommand("22222222-2222-4222-8222-222222222222", company_id,
                                     "2026-12-10", "USD", "Unauthorized entry",
                                     (SplitInput("a" * 32, "1.00"),
                                      SplitInput("b" * 32, "-1.00")))
            with self.assertRaises(PermissionDenied):
                service.post(target, command, expected_generation=0, actor="viewer",
                             approved=True, permissions=viewer)
            self.assertEqual(target.read_bytes(), before)
            self.assertEqual(store.read().generation, 0)


from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict, replace, FrozenInstanceError
from datetime import date
import io
import json
import sys
from uuid import uuid4

from aera.cli import main
from aera.company import command_from_dict, list_companies
from aera.engine import NativeResult
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.storage import CompanyStore, IdempotencyConflict, RevisionConflict
from aera.validation import ValidationError
from aera.accounting_controls import BatchReviewBook

class WorkflowOnlyEngine:
    """Opaque test double for service orchestration; never a ledger substitute."""
    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView("a" * 32, identity, "USD", 100, "BANK"),
            AccountView("b" * 32, identity, "USD", 100, "INCOME"),
        ))

    def create(self, profile, template):
        metadata = asdict(profile)
        return NativeResult(b"TEST-ONLY-NOT-GNUCASH", self.view(metadata))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.view(metadata))

    def post(self, payload, metadata, posting):
        return NativeResult(b"TEST-ONLY-POSTED-" + posting.command_id.encode("ascii"),
                            self.view(metadata), uuid4().hex)

class CompanyWorkflowTests(unittest.TestCase):
    def create_test_company(self, path, *, name, template="business", currency="USD",
                            fiscal_year_start_month=1, encryption_password=None):
        from dataclasses import replace
        profile = validate_profile(name, template, currency, fiscal_year_start_month)
        return CompanyStore.create(path, asdict(profile), b"TEST-ONLY-NOT-GNUCASH")

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="workflow-tests-")
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Workflow.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.store = self.service.create(self.path, name="Synthetic workflow only")
        self.initial = self.store.read()
        self.command = PostingCommand(str(uuid4()), self.initial.metadata["company_id"],
            "2026-11-30", "USD", "Synthetic receipt",
            (SplitInput("a" * 32, "125.25"), SplitInput("b" * 32, "-125.25")))

    def post(self, command=None, **changes):
        args = {"expected_generation": 0, "actor": "synthetic-test", "approved": True}
        args.update(changes)
        return self.service.post(self.path, command or self.command, **args)

    def test_post_requires_explicit_approval_and_actor(self):
        for approval in (False, None, 1, "yes"):
            with self.subTest(approval=approval), self.assertRaises(PermissionError):
                self.post(approved=approval)
        with self.assertRaises(ValueError):
            self.post(actor=" ")
        self.assertEqual(self.store.read(), self.initial)

    def test_approved_batch_routes_through_company_posting_boundary(self):
        batch = BatchReviewBook()
        batch.create("batch-1", "reclassification",
                     ({"account_id": "a" * 32, "amount": "10.00", "memo": "move"},
                      {"account_id": "b" * 32, "amount": "-10.00", "memo": "move"}))
        batch.approve("batch-1", "reviewer")
        receipt = self.service.post_batch(
            self.path, batch, batch_id="batch-1", command_id=str(uuid4()), posted_on="2026-11-30",
            description="Approved batch", expected_generation=0,
            actor="synthetic-test", approved=True)
        self.assertEqual(receipt.generation, 1)

    def test_saved_invoice_routes_through_common_posting_boundary(self):
        from datetime import date
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook
        from aera.ar_ap import SQLiteArApStore
        from aera.sales_tax import SalesTaxBook
        class InvoiceEngine(WorkflowOnlyEngine):
            def __init__(self):
                self.transactions = {}

            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("b" * 32, identity, "USD", 100, "INCOME"),
                    AccountView("c" * 32, identity, "USD", 100, "LIABILITY"),
                ))

            def create(self, profile, template):
                metadata = asdict(profile)
                payload = b"TAX-INVOICE-LEDGER"
                self.transactions[payload] = ()
                return NativeResult(payload, self.view(metadata), details={"transactions": []})

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.view(metadata),
                                    details={"transactions": self.transactions[payload]})

            def post(self, payload, metadata, posting):
                result = super().post(payload, metadata, posting)
                transaction = {"id": result.transaction_id,
                               "posted_on": posting.posted_on.isoformat(),
                               "currency": posting.currency,
                               "description": posting.description,
                               "splits": [{"account_id": split.account_id,
                                           "value": {"num": split.value_minor, "denom": 100},
                                           "memo": split.memo} for split in posting.splits]}
                self.transactions[result.native_payload] = (*self.transactions[payload], transaction)
                return NativeResult(result.native_payload, result.book, result.transaction_id,
                                    {"transactions": self.transactions[result.native_payload]})
        self.service = CompanyService(InvoiceEngine())
        self.path = Path(self.folder.name) / "InvoiceWorkflow.aera"
        self.store = self.service.create(self.path, name="Synthetic workflow only")
        self.initial = self.store.read()
        from aera.sales_tax import SQLiteSalesTaxActivityStore
        tax = SalesTaxBook.open(
            SQLiteSalesTaxActivityStore(Path(self.folder.name) / "tax.sqlite"),
            self.store.read().metadata["company_id"], create=True)
        tax.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax.add_tax_code("taxable", "TX", "sales", taxable=True,
                         effective_on=date(2026, 1, 1), source_id="code-source")
        tax.assign_item_tax_code("item-1", "taxable", date(2026, 1, 1),
                                 source_id="assignment-source")
        ar_folder = TemporaryDirectory()
        self.addCleanup(ar_folder.cleanup)
        ar = ArApBook(store=SQLiteArApStore(f"{ar_folder.name}/ar.sqlite"),
                      book_id=self.store.read().metadata["company_id"], create=True)
        ar.create_taxed_invoice("INV-COMPANY", "customer-1", date(2026, 11, 30),
                                "2026-11", tax, ({"item_id": "item-1", "description": "Sale",
                                                  "quantity": "1", "unit_price": "20.00",
                                                  "source_id": "line-source",
                                                  "location_id": "store-1"},),
                                source_id="invoice-source")
        receipt = self.service.post_invoice(
            self.path, ar, "INV-COMPANY", command_id=str(uuid4()), posted_on="2026-11-30",
            receivables_account_id="a" * 32,
            revenue_account_ids={"item-1": "b" * 32},
            tax_payable_account_id="c" * 32, expected_generation=0,
            actor="synthetic-test", approved=True)
        self.assertEqual(receipt.generation, 1)
        self.assertEqual(self.store.read().generation, 1)
        self.assertEqual(ar.ledger_receipts[0]["event_id"], "invoice:INV-COMPANY")
        self.assertEqual(ArApBook.open(ar._store, book_id=ar._book_id).ledger_receipts,
                         ar.ledger_receipts)
        tax_report = self.service.reconcile_sales_tax_activity_ledger(
            self.path, tax, ar, "TX", "2026-11")
        self.assertTrue(tax_report["reconciled"])
        self.assertEqual(tax_report["activities"][0]["source_id"], "line-source")
        self.assertEqual(tax_report["activities"][0]["transaction_id"], receipt.native_transaction_id)
        self.assertEqual(tax_report["activities"][0]["location_id"], "store-1")
        saved_activities = dict(tax._activities)
        tax._activities.clear()
        missing_activity = self.service.reconcile_sales_tax_activity_ledger(
            self.path, tax, ar, "TX", "2026-11")
        self.assertFalse(missing_activity["reconciled"])
        self.assertIn("taxed AR/AP line has no sales-tax activity record",
                      tuple(reason for _, reason in missing_activity["missing_or_mismatched"]))
        tax._activities.update(saved_activities)
        native_payload = self.store.read().native_payload
        transactions = list(self.service.engine.transactions[native_payload])
        tampered = dict(transactions[0])
        tampered_splits = [dict(split) for split in tampered["splits"]]
        tampered_value = dict(tampered_splits[-1]["value"])
        tampered_value["num"] -= 1
        tampered_splits[-1]["value"] = tampered_value
        tampered["splits"] = tampered_splits
        self.service.engine.transactions[native_payload] = (tampered,)
        rejected = self.service.reconcile_sales_tax_activity_ledger(
            self.path, tax, ar, "TX", "2026-11")
        self.assertFalse(rejected["reconciled"])
        self.assertEqual(self.service.post_invoice(
            self.path, ar, "INV-COMPANY", command_id=receipt.command_id, posted_on="2026-11-30",
            receivables_account_id="a" * 32, revenue_account_ids={"item-1": "b" * 32},
            tax_payable_account_id="c" * 32, expected_generation=0,
            actor="synthetic-test", approved=True), receipt)

    def test_invoice_cogs_posts_exact_fifo_issue_through_company_service(self):
        from datetime import date
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.inventory import InventoryBook, SQLiteInventoryStore
        from aera.sales_tax import SalesTaxBook

        class InventoryInvoiceEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("b" * 32, identity, "USD", 100, "INCOME"),
                    AccountView("c" * 32, identity, "USD", 100, "LIABILITY"),
                    AccountView("d" * 32, identity, "USD", 100, "EXPENSE"),
                    AccountView("e" * 32, identity, "USD", 100, "ASSET"),
                ))

        service = CompanyService(InventoryInvoiceEngine())
        path = Path(self.folder.name) / "InventoryInvoice.aera"
        service.create(path, name="Synthetic inventory invoice")
        snapshot, _ = service.inspect(path)
        ar_folder = TemporaryDirectory(dir=self.folder.name)
        inventory_folder = TemporaryDirectory(dir=self.folder.name)
        self.addCleanup(ar_folder.cleanup)
        self.addCleanup(inventory_folder.cleanup)
        ar = ArApBook(store=SQLiteArApStore(f"{ar_folder.name}/ar.sqlite"), create=True)
        inventory = InventoryBook(
            store=SQLiteInventoryStore(f"{inventory_folder.name}/inventory.sqlite"),
            book_id=snapshot.metadata["company_id"], create=True)
        inventory.add_item("item-1", "Widget")
        inventory.assign_tax_code("item-1", "taxable", date(2026, 1, 1),
                                  source_id="tax-assignment-source")
        inventory.receive("stock-receipt", "item-1", "2", "4.00", "purchase-receipt")
        inventory.issue("stock-issue", "item-1", "1", "invoice-line-1",
                        occurred_on=date(2026, 6, 10))
        tax = SalesTaxBook()
        tax.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax.add_tax_code("taxable", "TX", "sales", taxable=True,
                         effective_on=date(2026, 1, 1), source_id="code-source")
        tax.assign_item_tax_code("item-1", "taxable", date(2026, 1, 1),
                                 source_id="tax-assignment-source")
        ar.add_taxed_invoice(
            "INV-COGS-SERVICE", "customer-1", date(2026, 6, 10), "2026-06", tax,
            ({"item_id": "item-1", "description": "Widget", "quantity": "1",
              "unit_price": "10.00", "source_id": "invoice-line-1"},),
            source_id="invoice-source", inventory_book=inventory)

        with self.assertRaisesRegex(ValueError, "native expense account"):
            service.post_invoice(
                path, ar, "INV-COGS-SERVICE", command_id=str(uuid4()), posted_on="2026-06-10",
                receivables_account_id="a" * 32, revenue_account_ids={"item-1": "b" * 32},
                tax_payable_account_id="c" * 32, inventory_book=inventory,
                cogs_account_ids={"item-1": "b" * 32}, inventory_asset_account_id="e" * 32,
                expected_generation=0, actor="synthetic-test", approved=True)
        self.assertEqual(service.inspect(path)[0].generation, 0)
        command_id = str(uuid4())
        receipt = service.post_invoice(
            path, ar, "INV-COGS-SERVICE", command_id=command_id, posted_on="2026-06-10",
            receivables_account_id="a" * 32, revenue_account_ids={"item-1": "b" * 32},
            tax_payable_account_id="c" * 32, inventory_book=inventory,
            cogs_account_ids={"item-1": "d" * 32}, inventory_asset_account_id="e" * 32,
            expected_generation=0, actor="synthetic-test", approved=True)

        self.assertEqual(receipt.generation, 1)
        posted_splits = ar.ledger_receipts[0]["splits"]
        self.assertEqual([(item["account_id"], item["value"]) for item in posted_splits], [
            ("a" * 32, "10.83"), ("b" * 32, "-10.00"), ("c" * 32, "-0.83"),
            ("d" * 32, "4.00"), ("e" * 32, "-4.00")])
        reopened_inventory = InventoryBook(
            store=inventory._store, book_id=snapshot.metadata["company_id"])
        retry = service.post_invoice(
            path, ar, "INV-COGS-SERVICE", command_id=command_id, posted_on="2026-06-10",
            receivables_account_id="a" * 32, revenue_account_ids={"item-1": "b" * 32},
            tax_payable_account_id="c" * 32, inventory_book=reopened_inventory,
            cogs_account_ids={"item-1": "d" * 32}, inventory_asset_account_id="e" * 32,
            expected_generation=0, actor="synthetic-test", approved=True)
        self.assertEqual(retry, receipt)
        self.assertEqual(service.inspect(path)[0].generation, 1)

    def test_customer_payment_reversal_posts_exact_inverse_and_survives_reopen(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore

        class PaymentEngine(WorkflowOnlyEngine):
            def __init__(self):
                self.transactions = []
                self.posted = []

            def inspect(self, payload, metadata):
                identity = metadata["company_id"]
                book = BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "BANK"),
                    AccountView("b" * 32, identity, "USD", 100, "RECEIVABLE"),
                    AccountView("c" * 32, identity, "USD", 100, "EXPENSE"),
                ))
                return NativeResult(payload, book, details={"transactions": self.transactions})

            def post(self, payload, metadata, posting):
                self.posted.append(posting)
                transaction_id = str(uuid4())
                self.transactions.append({
                    "id": transaction_id, "posted_on": posting.posted_on.isoformat(),
                    "currency": posting.currency, "description": posting.description,
                    "splits": [{"id": f"split-{index}", "account_id": split.account_id,
                                "memo": split.memo,
                                "value": {"num": split.value_minor, "denom": posting.fraction}}
                               for index, split in enumerate(posting.splits)]})
                return NativeResult(payload + posting.command_id.encode("ascii"),
                                    self.inspect(payload, metadata).book, transaction_id,
                                    details={"transactions": self.transactions})

        with TemporaryDirectory(dir=self.folder.name) as directory:
            path = Path(directory) / "PaymentReversal.aera"
            engine = PaymentEngine()
            service = CompanyService(engine)
            service.create(path, name="Synthetic payment reversal")
            ar_store = SQLiteArApStore(Path(directory) / "ar.sqlite")
            ar = ArApBook(store=ar_store, create=True)
            ar.create_document("invoice", "INV-REVERSAL", "customer-1", "40.00")
            ar.record_customer_payment(
                "payment-reversal", "customer-1", "40.00",
                ({"document_id": "INV-REVERSAL", "amount": "40.00"},), fee="1.00")
            original = service.post_customer_payment(
                path, ar, "payment-reversal", command_id=str(uuid4()), posted_on="2026-11-30",
                bank_account_id="a" * 32, receivables_account_id="b" * 32,
                fee_expense_account_id="c" * 32, expected_generation=0,
                actor="synthetic-test", approved=True)
            ar.record_customer_payment_reversal("payment-reversal", "reverse-customer-payment")

            result = service.post_customer_payment_reversal(
                path, ar, "payment-reversal", "reverse-customer-payment",
                posted_on="2026-12-01", expected_generation=1,
                actor="synthetic-test", approved=True)
            retry = service.post_customer_payment_reversal(
                path, ar, "payment-reversal", "reverse-customer-payment",
                posted_on="2026-12-01", expected_generation=1,
                actor="synthetic-test", approved=True)
            reopened = ArApBook.open(ar_store)

            self.assertEqual(result["receipt"].generation, 2)
            self.assertEqual(retry["receipt"], result["receipt"])
            self.assertEqual(service.inspect(path)[0].generation, 2)
            self.assertEqual([split.value_minor for split in engine.posted[1].splits],
                             [-3900, 4000, -100])
            self.assertEqual(reopened.document_snapshot("INV-REVERSAL").balance, "40.00")
            reversal = next(item for item in reopened.ledger_receipts
                            if item["event_type"] == "customer_payment_reversal")
            self.assertEqual(reversal["native_transaction_id"], result["receipt"].native_transaction_id)
            self.assertEqual(reversal["reversal_source_id"], "reverse-customer-payment")

    def test_invoice_posting_requires_approval_and_leaves_company_and_ar_unmodified(self):
        from datetime import date
        from aera.ar_ap import ArApBook
        from aera.sales_tax import SalesTaxBook
        tax = SalesTaxBook()
        tax.add_rule("TX", "rate", "0", date(2026, 1, 1), "approval-rate")
        tax.add_tax_code("approval-code", "TX", "sales", taxable=True,
                         effective_on=date(2026, 1, 1), source_id="approval-code-source")
        tax.assign_item_tax_code("item-1", "approval-code", date(2026, 1, 1),
                                 source_id="approval-assignment-source")
        ar = ArApBook()
        ar.add_taxed_invoice("INV-APPROVAL", "customer-1", date(2026, 11, 30),
                             "2026-11", tax, ({"item_id": "item-1", "description": "Sale",
                                               "quantity": "1", "unit_price": "20.00",
                                               "source_id": "approval-line-source"},),
                             source_id="invoice-source")
        before = self.store.read()
        with self.assertRaises(PermissionError):
            self.service.post_invoice(
                self.path, ar, "INV-APPROVAL", command_id=str(uuid4()), posted_on="2026-11-30",
                receivables_account_id="a" * 32, revenue_account_ids={"item-1": "b" * 32},
                expected_generation=0, actor="synthetic-test", approved=False)
        self.assertEqual(self.store.read(), before)
        self.assertEqual(ar.document_snapshot("INV-APPROVAL").balance, "20.00")

    def test_customer_payment_routes_to_bank_receivables_and_fee_through_company_boundary(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook
        from aera.ar_ap import SQLiteArApStore
        class PaymentEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("b" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("c" * 32, identity, "USD", 100, "EXPENSE"),
                    AccountView("d" * 32, identity, "USD", 100, "INCOME"),
                ))
        self.path = Path(self.folder.name) / "PaymentWorkflow.aera"
        self.service = CompanyService(PaymentEngine())
        self.store = self.service.create(self.path, name="Synthetic payment workflow")
        ar_folder = TemporaryDirectory()
        self.addCleanup(ar_folder.cleanup)
        ar = ArApBook(store=SQLiteArApStore(f"{ar_folder.name}/ar.sqlite"), create=True)
        from datetime import date
        from aera.sales_tax import SalesTaxBook
        tax = SalesTaxBook()
        tax.add_rule("TX", "rate", "0", date(2026, 1, 1), "cash-rate")
        tax.add_tax_code("cash-code", "TX", "sales", taxable=True,
                         effective_on=date(2026, 1, 1), source_id="cash-code-source")
        tax.assign_item_tax_code("cash-item", "cash-code", date(2026, 1, 1),
                                 source_id="cash-assignment-source")
        ar.create_taxed_invoice("INV-CASH-RECEIPT", "customer-1", date(2026, 11, 1),
                                "2026-11", tax, ({"item_id": "cash-item", "description": "Sale",
                                                   "quantity": "1", "unit_price": "100.00",
                                                   "source_id": "cash-line-source"},),
                                source_id="cash-invoice-source")
        invoice_receipt = self.service.post_invoice(
            self.path, ar, "INV-CASH-RECEIPT", command_id=str(uuid4()), posted_on="2026-11-01",
            receivables_account_id="b" * 32, revenue_account_ids={"cash-item": "d" * 32},
            expected_generation=0, actor="synthetic-test", approved=True)
        ar.record_customer_payment(
            "payment-cash", "customer-1", "33.33",
            ({"document_id": "INV-CASH-RECEIPT", "amount": "33.33"},), fee="1.00")
        receipt = self.service.post_customer_payment(
            self.path, ar, "payment-cash", command_id=str(uuid4()), posted_on="2026-11-30",
            bank_account_id="a" * 32, receivables_account_id="b" * 32,
            fee_expense_account_id="c" * 32, expected_generation=1,
            actor="synthetic-test", approved=True)
        self.assertEqual(receipt.generation, 2)
        self.assertEqual(ar.ledger_receipts[0]["event_id"], "customer-payment:payment-cash")
        reopened = ArApBook.open(ar._store)
        lineage = reopened.cash_basis_settlement_lineage
        self.assertEqual(len(lineage), 1)
        self.assertEqual(lineage[0]["payment_posting"]["posted_on"], "2026-11-30")
        self.assertEqual(lineage[0]["allocations"][0]["amount"], "33.33")
        self.assertEqual(lineage[0]["allocations"][0]["document_original_amount"], "100.00")
        self.assertEqual(lineage[0]["allocations"][0]["document_posting"]["native_transaction_id"],
                         invoice_receipt.native_transaction_id)
        self.assertEqual(lineage[0]["allocations"][0]["document_posting"]["posted_on"],
                         "2026-11-01")
        self.assertEqual({(split["account_id"], split["value"])
                          for split in lineage[0]["allocations"][0]["document_posting"]["splits"]},
                         {("b" * 32, "100.00"), ("d" * 32, "-100.00")})
        self.assertEqual(lineage[0]["payment_posting"]["native_transaction_id"],
                         receipt.native_transaction_id)
        self.assertEqual({(split["account_id"], split["value"])
                          for split in lineage[0]["payment_posting"]["splits"]},
                         {("a" * 32, "32.33"), ("b" * 32, "-33.33"),
                          ("c" * 32, "1.00")})
        self.assertEqual({(split["account_id"], split["value"])
                          for split in lineage[0]["allocations"][0]["cash_recognition_splits"]},
                         {("b" * 32, "33.33"), ("d" * 32, "-33.33")})
        ar.record_customer_payment(
            "payment-cash-second", "customer-1", "33.33",
            ({"document_id": "INV-CASH-RECEIPT", "amount": "33.33"},))
        second = self.service.post_customer_payment(
            self.path, ar, "payment-cash-second", command_id=str(uuid4()), posted_on="2026-12-15",
            bank_account_id="a" * 32, receivables_account_id="b" * 32,
            expected_generation=2, actor="synthetic-test", approved=True)
        ar.record_customer_payment(
            "payment-cash-final", "customer-1", "33.34",
            ({"document_id": "INV-CASH-RECEIPT", "amount": "33.34"},))
        self.service.post_customer_payment(
            self.path, ar, "payment-cash-final", command_id=str(uuid4()), posted_on="2026-12-30",
            bank_account_id="a" * 32, receivables_account_id="b" * 32,
            expected_generation=second.generation, actor="synthetic-test", approved=True)
        all_lineage = ArApBook.open(ar._store).cash_basis_settlement_lineage
        self.assertEqual([item["payment_id"] for item in all_lineage],
                         ["payment-cash", "payment-cash-second", "payment-cash-final"])
        allocated_revenue = [item["allocations"][0]["cash_recognition_splits"][1]["value"]
                             for item in all_lineage]
        self.assertEqual(allocated_revenue, ["-33.33", "-33.33", "-33.34"])
        self.assertEqual(sum((Decimal(value) for value in allocated_revenue), Decimal("0")),
                         Decimal("-100.00"))

    def test_customer_credit_memo_and_refund_post_and_reopen_as_cash_lineage(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore

        class CreditEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata.get("company_id", metadata.get("company"))
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "BANK"),
                    AccountView("b" * 32, identity, "USD", 100, "RECEIVABLE"),
                    AccountView("c" * 32, identity, "USD", 100, "INCOME"),
                    AccountView("d" * 32, identity, "USD", 100, "EXPENSE"),
                ))

        self.path = Path(self.folder.name) / "CustomerRefund.aera"
        self.service = CompanyService(CreditEngine())
        company = self.service.create(self.path, name="Synthetic customer refund")
        with TemporaryDirectory() as ar_folder:
            ar = ArApBook(store=SQLiteArApStore(f"{ar_folder}/ar.sqlite"), create=True)
            ar.create_document("credit", "CM-REFUND", "customer-1", "30.00")
            credit_receipt = self.service.post_credit_memo(
                self.path, ar, "CM-REFUND", command_id=str(uuid4()), posted_on="2026-12-01",
                receivables_account_id="b" * 32, returns_account_id="c" * 32,
                expected_generation=0, actor="synthetic-test", approved=True)
            ar.apply_refund("CM-REFUND", "10.00", "refund-1", fee="1.00")
            refund_receipt = self.service.post_customer_refund(
                self.path, ar, "refund-1", command_id=str(uuid4()), posted_on="2026-12-10",
                bank_account_id="a" * 32, receivables_account_id="b" * 32,
                fee_expense_account_id="d" * 32, expected_generation=1,
                actor="synthetic-test", approved=True)
            self.assertEqual((credit_receipt.generation, refund_receipt.generation), (1, 2))
            reopened = ArApBook.open(ar._store)
            lineage = reopened.cash_basis_settlement_lineage
            self.assertEqual(len(lineage), 1)
            self.assertEqual(lineage[0]["document_posting"]["native_transaction_id"],
                             credit_receipt.native_transaction_id)
            self.assertEqual(lineage[0]["payment_posting"]["native_transaction_id"],
                             refund_receipt.native_transaction_id)
            self.assertEqual([(split["account_id"], split["value"])
                              for split in lineage[0]["cash_recognition_splits"]],
                             [("b" * 32, "-10.00"), ("c" * 32, "10.00")])
            self.assertEqual(reopened.document_snapshot("CM-REFUND").balance, "20.00")

    def test_credit_application_is_persisted_without_recognizing_cash(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore
        class CreditEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "BANK"),
                    AccountView("b" * 32, identity, "USD", 100, "RECEIVABLE"),
                    AccountView("c" * 32, identity, "USD", 100, "INCOME"),
                ))
            def create(self, profile, template):
                metadata = asdict(profile)
                return NativeResult(b"TEST-ONLY-NOT-GNUCASH", self.view(metadata))

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.view(metadata))

            def post(self, payload, metadata, posting):
                return NativeResult(b"TEST-ONLY-POSTED-" + posting.command_id.encode("ascii"),
                                    self.view(metadata), uuid4().hex)
        self.path = Path(self.folder.name) / "CreditApplication.aera"
        self.service = CompanyService(CreditEngine())
        self.store = self.service.create(self.path, name="Credit application")
        with TemporaryDirectory() as folder:
            ar = ArApBook(store=SQLiteArApStore(f"{folder}/ar.sqlite"), create=True)
            from datetime import date
            from aera.sales_tax import SalesTaxBook
            tax = SalesTaxBook()
            tax.add_rule("TX", "zero", "0", date(2026, 1, 1), "rate")
            tax.add_tax_code("zero", "TX", "sales", taxable=True,
                             effective_on=date(2026, 1, 1), source_id="tax-code")
            tax.assign_item_tax_code("item", "zero", date(2026, 1, 1),
                                     source_id="tax-assignment")
            invoice = ar.add_taxed_invoice(
                "INV-CREDIT", "customer", date(2026, 12, 1), "2026-12", tax,
                ({"item_id": "item", "description": "Service", "quantity": "1",
                  "unit_price": "100.00", "source_id": "invoice-line"},),
                source_id="invoice-source")
            credit = ar.add_taxed_credit_memo(
                "CM-APP", "INV-CREDIT", date(2026, 12, 2), "2026-12", tax,
                ({"item_id": "item", "quantity": "0.2", "source_id": "credit-line",
                  "original_line_source_id": "invoice-line"},), source_id="credit-source")
            self.assertEqual(credit.original_amount, "20.00")
            company_id = self.store.read().metadata["company_id"]
            commands = (
                ("invoice", invoice.document_id, ar.posting_command(
                    invoice.document_id, command_id=str(uuid4()), company_id=company_id,
                    posted_on="2026-12-01", currency="USD",
                    receivables_account_id="b" * 32, revenue_account_ids={"item": "c" * 32})),
                ("credit", credit.document_id, ar.credit_posting_command(
                    credit.document_id, command_id=str(uuid4()), company_id=company_id,
                    posted_on="2026-12-02", currency="USD",
                    receivables_account_id="b" * 32, returns_account_id="c" * 32)))
            for generation, (kind, document_id, command) in enumerate(commands):
                event = f"{kind}:{document_id}"
                validated = self.service.validate(self.path, command)
                ar.begin_ledger_posting(event, command, validated.request_hash, event_type=kind,
                                        document_id=document_id)
                receipt = self.service.post(self.path, command, expected_generation=(
                    generation), actor="test", approved=True)
                ar.record_ledger_receipt(event, command, receipt,
                                         request_hash=validated.request_hash, event_type=kind,
                                         document_id=document_id)
            ar.record_credit_application("CM-APP", "INV-CREDIT", "20.00", "application-source")
            reopened = ArApBook.open(ar._store)
            self.assertEqual((reopened.document_snapshot("INV-CREDIT").balance,
                              reopened.document_snapshot("CM-APP").balance), ("80.00", "0.00"))
            self.assertEqual(reopened.settlements[0]["type"], "credit")
            self.assertEqual(reopened.settlements[0]["credit_id"], "CM-APP")

    def test_vendor_bill_routes_through_common_posting_boundary_and_persists_receipt(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore
        class BillEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "EXPENSE"),
                    AccountView("b" * 32, identity, "USD", 100, "LIABILITY"),
                ))
        self.path = Path(self.folder.name) / "BillWorkflow.aera"
        self.service = CompanyService(BillEngine())
        self.store = self.service.create(self.path, name="Synthetic bill workflow")
        from aera.permissions import Role, UserPermissions
        permissions = UserPermissions("synthetic-test", Role.ACCOUNTANT,
                                      (self.store.read().metadata["company_id"],))
        ar_folder = TemporaryDirectory()
        self.addCleanup(ar_folder.cleanup)
        ar_store = SQLiteArApStore(f"{ar_folder.name}/ar.sqlite")
        ar = ArApBook(store=ar_store, create=True)
        ar.create_document("bill", "BILL-COMPANY", "vendor-1", "75.00")
        from aera.ar_ap import DocumentError
        with self.assertRaises(DocumentError):
            self.service.post_bill(
                self.path, ar, "BILL-COMPANY", command_id=str(uuid4()), posted_on="2026-11-30",
                payables_account_id="b" * 32, expense_account_id="a" * 32,
                expected_generation=0, actor="synthetic-test", approved=True,
                permissions=permissions)
        self.assertEqual(self.store.read().generation, 0)
        ar.request_document_approval("BILL-COMPANY", "bookkeeper")
        ar.approve_document("BILL-COMPANY", "controller")
        receipt = self.service.post_bill(
            self.path, ar, "BILL-COMPANY", command_id=str(uuid4()), posted_on="2026-11-30",
            payables_account_id="b" * 32, expense_account_id="a" * 32,
            expected_generation=0, actor="synthetic-test", approved=True,
            permissions=permissions)
        self.assertEqual(receipt.generation, 1)
        self.assertEqual(ArApBook.open(ar_store).ledger_receipts[0]["event_id"], "bill:BILL-COMPANY")

    def test_payables_approval_actions_enforce_company_roles_and_retain_policy_actor(self):
        from aera.ar_ap import ArApBook, SQLiteArApStore
        from aera.permissions import PermissionBook, PermissionDenied, Role, UserPermissions
        company_id = self.initial.metadata["company_id"]
        directory = PermissionBook()
        root = UserPermissions("root", Role.ADMIN)
        directory.add(root, "buyer", Role.BOOKKEEPER, (company_id,))
        directory.add(root, "reviewer", Role.ACCOUNTANT, (company_id,))
        directory.add(root, "outsider", Role.ACCOUNTANT, ("different-company",))
        ar_store = SQLiteArApStore(f"{self.folder.name}/ap-roles.sqlite")
        ar = ArApBook(store=ar_store, create=True)
        ar.create_document("bill", "BILL-ROLE", "vendor-1", "25.00")
        policy = self.service.configure_ap_approval_policy(
            self.path, ar, "bill", approver_ids=("reviewer",), source_id="role-policy",
            permissions=root, permission_book=directory)

        self.assertEqual(policy["configured_by"], "root")
        with self.assertRaises(PermissionDenied):
            self.service.request_ap_approval(
                self.path, ar, "BILL-ROLE",
                permissions=UserPermissions("viewer", Role.VIEWER, (company_id,)))
        self.service.request_ap_approval(
            self.path, ar, "BILL-ROLE", permissions=directory.get("buyer"),
            source_id="submit-event", submitted_on=date(2026, 1, 1))
        reminders = self.service.ap_approval_reminders(
            self.path, ar, date(2026, 1, 8), permissions=directory.get("buyer"))
        self.assertEqual(reminders[0]["recipient_ids"], ("reviewer",))
        self.service.record_ap_approval_reminder(
            self.path, ar, "BILL-ROLE", reminders[0]["reminder_id"],
            recorded_on=date(2026, 1, 8), source_id="reminder-event",
            permissions=directory.get("buyer"))
        self.assertEqual(self.service.ap_approval_reminders(
            self.path, ar, date(2026, 1, 14), permissions=directory.get("buyer")), ())
        with self.assertRaises(PermissionDenied):
            self.service.approve_ap_document(
                self.path, ar, "BILL-ROLE", permissions=directory.get("buyer"))
        with self.assertRaises(PermissionDenied):
            self.service.approve_ap_document(
                self.path, ar, "BILL-ROLE", permissions=directory.get("outsider"))
        approval = self.service.approve_ap_document(
            self.path, ar, "BILL-ROLE", permissions=directory.get("reviewer"),
            source_id="review-event")

        self.assertEqual(approval["status"], "approved")
        self.assertEqual(approval["history"][-1]["actor"], "reviewer")
        reopened = ArApBook.open(ar_store)
        self.assertEqual(reopened._approval_policies["bill"]["versions"][0]["configured_by"], "root")
        self.assertEqual(reopened.document_approval("BILL-ROLE")["status"], "approved")

    def test_itemized_bill_routes_each_expense_line_to_mapped_native_account(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore
        class ItemizedBillEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "EXPENSE"),
                    AccountView("b" * 32, identity, "USD", 100, "EXPENSE"),
                    AccountView("c" * 32, identity, "USD", 100, "LIABILITY"),
                ))
        self.path = Path(self.folder.name) / "ItemizedBillWorkflow.aera"
        self.service = CompanyService(ItemizedBillEngine())
        self.store = self.service.create(self.path, name="Synthetic itemized bill")
        from aera.permissions import Role, UserPermissions
        permissions = UserPermissions("synthetic-test", Role.ACCOUNTANT,
                                      (self.store.read().metadata["company_id"],))
        ar_folder = TemporaryDirectory()
        self.addCleanup(ar_folder.cleanup)
        ar = ArApBook(store=SQLiteArApStore(f"{ar_folder.name}/ar.sqlite"), create=True)
        ar.create_itemized_bill(
            "BILL-ITEMIZED", "vendor-1",
            ({"item_id": "materials", "description": "Materials", "quantity": "2",
              "unit_price": "10.00", "source_id": "bill-materials"},
             {"item_id": "shipping", "description": "Shipping", "quantity": "1",
              "unit_price": "5.00", "source_id": "bill-shipping"}),
            source_id="bill-itemized-source")
        ar.request_document_approval("BILL-ITEMIZED", "bookkeeper")
        ar.approve_document("BILL-ITEMIZED", "controller")
        receipt = self.service.post_bill(
            self.path, ar, "BILL-ITEMIZED", command_id=str(uuid4()), posted_on="2026-11-30",
            payables_account_id="c" * 32,
            expense_account_ids={"materials": "a" * 32, "shipping": "b" * 32},
            expected_generation=0, actor="synthetic-test", approved=True,
            permissions=permissions)
        self.assertEqual(receipt.generation, 1)

    def test_vendor_payment_routes_through_common_posting_boundary(self):
        from tempfile import TemporaryDirectory
        from aera.ar_ap import ArApBook, SQLiteArApStore
        class VendorPaymentEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("b" * 32, identity, "USD", 100, "LIABILITY"),
                    AccountView("c" * 32, identity, "USD", 100, "EXPENSE"),
                ))
        self.path = Path(self.folder.name) / "VendorPaymentWorkflow.aera"
        self.service = CompanyService(VendorPaymentEngine())
        self.store = self.service.create(self.path, name="Synthetic vendor payment")
        ar_folder = TemporaryDirectory()
        self.addCleanup(ar_folder.cleanup)
        ar_store = SQLiteArApStore(f"{ar_folder.name}/ar.sqlite")
        ar = ArApBook(store=ar_store, create=True)
        from aera.permissions import Role, UserPermissions
        permissions = UserPermissions("synthetic-test", Role.ACCOUNTANT,
                                      (self.store.read().metadata["company_id"],))
        ar.create_document("bill", "BILL-VENDOR-PAY", "vendor-1", "50.00")
        ar.request_document_approval("BILL-VENDOR-PAY", "bookkeeper")
        ar.approve_document("BILL-VENDOR-PAY", "controller")
        bill_receipt = self.service.post_bill(
            self.path, ar, "BILL-VENDOR-PAY", command_id=str(uuid4()),
            posted_on="2026-11-01", payables_account_id="b" * 32,
            expense_account_id="c" * 32, expected_generation=0,
            actor="synthetic-test", approved=True, permissions=permissions)
        ar.receive_payment("BILL-VENDOR-PAY", "20.00", "vendor-payment-source", fee="1.00")
        receipt = self.service.post_vendor_payment(
            self.path, ar, "BILL-VENDOR-PAY", "vendor-payment-source",
            command_id=str(uuid4()), posted_on="2026-11-30", bank_account_id="a" * 32,
            payables_account_id="b" * 32, fee_expense_account_id="c" * 32,
            expected_generation=1, actor="synthetic-test", approved=True,
            permissions=permissions)
        self.assertEqual(receipt.generation, 2)
        reopened = ArApBook.open(ar_store)
        self.assertEqual({item["event_type"] for item in reopened.ledger_receipts},
                         {"bill", "vendor_payment"})
        lineage = reopened.cash_basis_settlement_lineage
        self.assertEqual(len(lineage), 1)
        self.assertEqual(lineage[0]["side"], "vendor")
        self.assertEqual(lineage[0]["amount"], "20.00")
        self.assertEqual(lineage[0]["fee"], "1.00")
        self.assertEqual(lineage[0]["document_id"], "BILL-VENDOR-PAY")
        self.assertEqual(lineage[0]["document_original_amount"], "50.00")
        self.assertEqual(lineage[0]["document_posting"]["posted_on"], "2026-11-01")
        self.assertEqual({(split["account_id"], split["value"])
                          for split in lineage[0]["document_posting"]["splits"]},
                         {("c" * 32, "50.00"), ("b" * 32, "-50.00")})
        self.assertEqual(lineage[0]["document_posting"]["native_transaction_id"],
                         bill_receipt.native_transaction_id)
        self.assertEqual({(split["account_id"], split["value"])
                          for split in lineage[0]["payment_posting"]["splits"]},
                         {("b" * 32, "20.00"), ("a" * 32, "-21.00"),
                          ("c" * 32, "1.00")})
        self.assertEqual({(split["account_id"], split["value"])
                          for split in lineage[0]["cash_recognition_splits"]},
                         {("c" * 32, "20.00"), ("b" * 32, "-20.00")})

    def test_interrupted_ar_ap_receipt_save_recovers_same_company_command_without_double_post(self):
        from datetime import date
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from aera.ar_ap import ArApBook, DocumentError, SQLiteArApStore
        from aera.sales_tax import SalesTaxBook
        class RecoveryEngine(WorkflowOnlyEngine):
            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("b" * 32, identity, "USD", 100, "INCOME"),
                ))
        self.path = Path(self.folder.name) / "PostingRecovery.aera"
        self.service = CompanyService(RecoveryEngine())
        self.store = self.service.create(self.path, name="Synthetic posting recovery")
        ar_folder = TemporaryDirectory()
        self.addCleanup(ar_folder.cleanup)
        ar_store = SQLiteArApStore(f"{ar_folder.name}/ar.sqlite")
        ar = ArApBook(store=ar_store, create=True)
        tax = SalesTaxBook()
        tax.add_rule("TX", "rate", "0", date(2026, 1, 1), "recovery-rate")
        tax.add_tax_code("recovery-code", "TX", "sales", taxable=True,
                         effective_on=date(2026, 1, 1), source_id="recovery-code-source")
        tax.assign_item_tax_code("item-1", "recovery-code", date(2026, 1, 1),
                                 source_id="recovery-assignment-source")
        ar.create_taxed_invoice("INV-RECOVER", "customer-1", date(2026, 11, 30),
                                "2026-11", tax, ({"item_id": "item-1", "description": "Sale",
                                                  "quantity": "1", "unit_price": "10.00",
                                                  "source_id": "recovery-line"},),
                                source_id="recovery-invoice")
        command_id = str(uuid4())
        args = dict(posted_on="2026-11-30", receivables_account_id="a" * 32,
                    revenue_account_ids={"item-1": "b" * 32}, expected_generation=0,
                    actor="synthetic-test", approved=True)
        with patch.object(ar, "record_ledger_receipt", side_effect=OSError("simulated interruption")):
            with self.assertRaises(OSError):
                self.service.post_invoice(self.path, ar, "INV-RECOVER", command_id=command_id, **args)
        self.assertEqual(self.store.read().generation, 1)
        recovered = ArApBook.open(ar_store)
        with self.assertRaises(DocumentError):
            self.service.post_invoice(
                self.path, recovered, "INV-RECOVER", command_id=str(uuid4()), **args)
        self.assertEqual(self.store.read().generation, 1)
        receipt = self.service.post_invoice(
            self.path, recovered, "INV-RECOVER", command_id=command_id, **args)
        self.assertEqual(receipt.generation, 1)
        ledger_receipts = ArApBook.open(ar_store).ledger_receipts
        self.assertEqual(len(ledger_receipts), 1)
        self.assertEqual(ledger_receipts[0]["posted_on"], "2026-11-30")
        self.assertEqual({(split["account_id"], split["value"])
                          for split in ledger_receipts[0]["splits"]},
                         {("a" * 32, "10.00"), ("b" * 32, "-10.00")})

    def test_retry_survives_stale_generation_and_period_close(self):
        receipt = self.post()
        self.store.close_period(date(2026, 11, 30), actor="closer", expected_generation=1)
        alias = replace(self.command, command_id=self.command.command_id.replace("-", ""))
        self.assertEqual(self.post(alias), receipt)
        self.assertEqual(self.store.read().generation, 2)
        self.assertEqual([event["action"] for event in self.store.audit_events()],
                         ["company.created", "journal.posted", "period.closed"])

    def test_reused_id_with_changed_content_conflicts(self):
        self.post()
        saved = self.store.read()
        with self.assertRaises(IdempotencyConflict):
            self.post(replace(self.command, description="Different approved content"))
        self.assertEqual(self.store.read(), saved)

    def test_stale_new_command_and_locked_period_leave_payload_unchanged(self):
        with self.assertRaises(RevisionConflict):
            self.post(expected_generation=1)
        self.store.close_period(date(2026, 11, 30), actor="closer", expected_generation=0)
        closed = self.store.read()
        with self.assertRaises(ValidationError):
            self.post(expected_generation=1)
        self.assertEqual(self.store.read(), closed)
        self.assertEqual(closed.native_payload, self.initial.native_payload)

    def test_invalid_journal_does_not_publish(self):
        bad = replace(self.command, splits=(SplitInput("a" * 32, "1"), SplitInput("b" * 32, "-2")))
        with self.assertRaises(ValidationError):
            self.post(bad)
        self.assertEqual(self.store.read(), self.initial)
        self.assertEqual(len(self.store.audit_events()), 1)

    def test_exact_draft_revision_is_consumed_with_post(self):
        self.store.save_draft("reviewed", json.loads(json.dumps(asdict(self.command))), 0)
        receipt = self.post(draft_id="reviewed", draft_revision=1)
        self.assertIsNone(self.store.get_draft("reviewed"))
        self.assertEqual(self.store.read().generation, receipt.generation)
        self.assertIsNotNone(self.store.get_receipt(receipt.command_id,
                             self.service.validate(self.path, self.command).request_hash))

    def test_unrelated_or_stale_draft_is_preserved(self):
        other = replace(self.command, description="Other draft")
        payload = json.loads(json.dumps(asdict(other)))
        self.store.save_draft("unrelated", payload, 0)
        for revision in (1, 2):
            with self.subTest(revision=revision), self.assertRaises(RevisionConflict):
                self.post(draft_id="unrelated", draft_revision=revision)
        self.assertEqual(self.store.get_draft("unrelated")["payload"], payload)
        self.assertEqual(self.store.read(), self.initial)

    def test_command_json_rejects_unknown_fields_and_preserves_numeric_types(self):
        payload = json.loads(json.dumps(asdict(self.command)))
        with self.assertRaises(ValueError):
            command_from_dict({**payload, "silent_adjustment": True})
        payload["splits"][0]["value"] = 125.25
        with self.assertRaises(ValidationError):
            self.service.validate(self.path, command_from_dict(payload))

    def test_cli_drafts_and_info_work_without_native_runtime(self):
        source = Path(self.folder.name) / "incomplete.json"
        source.write_text('{"description":"unfinished","splits":[]}', encoding="utf-8")
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["--gnucash-python", str(Path(self.folder.name) / "missing.exe"),
                           "draft-save", str(self.path), "draft", str(source), "--expected-revision", "0"])
        self.assertEqual(status, 0, errors.getvalue())
        self.assertEqual(json.loads(output.getvalue())["revision"], 1)
        self.assertEqual(self.store.read(), self.initial)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["info", str(self.path)]), 0)
        self.assertEqual(json.loads(output.getvalue())["generation"], 0)

    def test_company_profile_is_immutable(self):
        profile = validate_profile("Synthetic")
        with self.assertRaises(FrozenInstanceError):
            profile.name = "Changed"

    def test_windows_reserved_and_trailing_names_are_rejected(self):
        for name in ("LPT1.aera", "com2.aera", "Example.aera ", "bad?.aera"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                company_path(Path(name))

    def test_company_list_preserves_valid_entries_beside_invalid_file(self):
        bad = Path(self.folder.name) / "Broken.aera"
        bad.write_bytes(b"not a database")
        entries = list_companies(self.folder.name)
        valid = [item for item in entries if "metadata" in item]
        invalid = [item for item in entries if "error" in item]
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["metadata"]["company_id"], self.initial.metadata["company_id"])
        self.assertEqual(len(invalid), 1)

    def test_worker_revalidates_constructed_commands_before_native_mutation(self):
        from aera._gnucash_worker import post as native_post, NativeInvariantError
        checked = self.service.validate(self.path, self.command).as_dict()
        view = asdict(WorkflowOnlyEngine.view(self.initial.metadata))
        class NoNativeMutation:
            def Transaction(self, *args):
                raise AssertionError("Invalid command reached native mutation.")
        class Session:
            book = None
        changes = (
            ("description", "bad" + chr(0)),
            ("command_id", "invalid"),
            ("posted_on", "1399-12-31"),
        )
        for field, value in changes:
            request = {**checked, field: value}
            with self.subTest(field=field), self.assertRaises((ValidationError, NativeInvariantError)):
                native_post(NoNativeMutation(), Session(), self.initial.metadata, request, view, {})

    def test_unsupported_bindings_fail_closed_through_real_worker_process(self):
        fake_modules = Path(self.folder.name) / "unsupported-runtime"
        fake_modules.mkdir()
        (fake_modules / "gnucash.py").write_text(
            "from types import SimpleNamespace\n"
            "_sw_core_utils = SimpleNamespace(gnc_version=lambda: '99.0', "
            "gnc_vcs_rev=lambda: '99.0', gnc_build_id=lambda: 'test-only-unsupported')\n",
            encoding="utf-8")
        stage = Path(self.folder.name) / "unsupported-stage"
        target = Path(self.folder.name) / "Must not exist.aera"
        engine = GnuCashEngine(Path(sys.executable), stage, module_paths=(fake_modules,), dll_paths=())
        with self.assertRaises(NativeRuntimeUnavailable):
            CompanyService(engine).create(target, name="Synthetic runtime rejection")
        self.assertFalse(target.exists())
        self.assertEqual(list(stage.iterdir()), [])

    def test_sales_tax_payment_posts_to_ledger_and_records_idempotent_receipt(self):
        from datetime import date
        from aera.sales_tax import SalesTaxBook, SQLiteSalesTaxActivityStore

        class SalesTaxPaymentEngine(WorkflowOnlyEngine):
            def __init__(self):
                self.commands = []
                self.transactions = []

            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "BANK"),
                    AccountView("b" * 32, identity, "USD", 100, "LIABILITY"),
                ))

            def post(self, payload, metadata, posting):
                self.commands.append(posting)
                result = super().post(payload, metadata, posting)
                self.transactions.append({
                    "id": result.transaction_id,
                    "posted_on": posting.posted_on.isoformat(),
                    "currency": posting.currency,
                    "description": posting.description,
                    "splits": [{"account_id": split.account_id,
                                "value": {"num": split.value_minor, "denom": 100},
                                "memo": split.memo} for split in posting.splits],
                })
                return result

            def inspect(self, payload, metadata):
                result = super().inspect(payload, metadata)
                return NativeResult(payload, result.book,
                                    details={"transactions": tuple(self.transactions)})

        engine = SalesTaxPaymentEngine()
        self.path = Path(self.folder.name) / "SalesTaxPayment.aera"
        self.service = CompanyService(engine)
        self.store = self.service.create(self.path, name="Synthetic tax remittance")
        tax = SalesTaxBook.open(
            SQLiteSalesTaxActivityStore(Path(self.folder.name) / "sales-tax.sqlite"),
            self.store.read().metadata["company_id"], create=True)
        tax.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "tax-rate-source")
        result = tax.calculate("TX", "100.00", date(2026, 11, 15))
        tax.record_activity("sale-1", "2026-11", result, "invoice-1")
        package = tax.filing_package("TX", "2026-11")
        tax.prepare_filing_for_review(package, review_id="prep-" + package["sha256"][:8], preparer="preparer", occurred_on=date(2026, 12, 31))
        tax.review_filing_package(package, review_id="review-" + package["sha256"][:8], reviewer="reviewer", decision="approved", occurred_on=date(2026, 12, 31))
        tax.record_filing_receipt(package, action="submitted", receipt_id="submission-1",
                                  actor="tax-user", occurred_on=date(2026, 12, 1),
                                  approved=True, external_reference="state-confirmation")
        args = dict(receipt_id="payment-1", amount="8.25", occurred_on=date(2026, 12, 2),
                    posted_on="2026-12-02", bank_account_id="a" * 32,
                    tax_payable_account_id="b" * 32, expected_generation=0,
                    actor="tax-user", approved=True)
        from aera.permissions import Role, UserPermissions
        args["permissions"] = UserPermissions(
            "tax-user", Role.ADMIN, (self.store.read().metadata["company_id"],))

        from unittest.mock import patch
        from aera.sales_tax import TaxRuleError
        with patch.object(tax, "record_filing_receipt", side_effect=TaxRuleError("simulated save interruption")):
            with self.assertRaisesRegex(ValueError, "needs recovery"):
                self.service.post_sales_tax_payment(self.path, tax, package, **args)
        receipt = self.service.post_sales_tax_payment(self.path, tax, package, **args)
        replay = self.service.post_sales_tax_payment(self.path, tax, package, **args)

        self.assertEqual(receipt, replay)
        self.assertEqual(receipt.generation, 1)
        self.assertEqual(len(engine.commands), 1)
        self.assertEqual(tuple(split.value_minor for split in engine.commands[0].splits),
                         (825, -825))
        payment = next(item for item in tax.filing_receipts if item["receipt_id"] == "payment-1")
        self.assertEqual(payment["ledger_command_id"], receipt.command_id)
        self.assertEqual(payment["ledger_transaction_id"], receipt.native_transaction_id)
        self.assertEqual(len(payment["ledger_command"]["splits"]), 2)
        self.assertEqual(len(payment["ledger_request_hash"]), 64)
        tax = SalesTaxBook.open(
            SQLiteSalesTaxActivityStore(Path(self.folder.name) / "sales-tax.sqlite"),
            self.store.read().metadata["company_id"])
        payment = next(item for item in tax.filing_receipts if item["receipt_id"] == "payment-1")
        self.assertEqual(payment["ledger_command_id"], receipt.command_id)
        report = self.service.reconcile_sales_tax_ledger(self.path, tax)
        self.assertTrue(report["reconciled"])
        self.assertEqual(report["source_transaction_ids"], (receipt.native_transaction_id,))
        engine.transactions[0]["splits"][0]["value"]["num"] -= 1
        report = self.service.reconcile_sales_tax_ledger(self.path, tax)
        self.assertFalse(report["reconciled"])
        self.assertEqual(len(report["missing_or_mismatched"]), 1)

if __name__ == "__main__":
    unittest.main()
