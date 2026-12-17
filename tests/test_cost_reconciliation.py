"""Inventory and job costs tied to the ordinary company books (M19.01).

Synthetic March 2026 fixture, worked by hand with FIFO:

    Mar 1  receive 10 bolts at $2.00 = $20.00   (ledger: inventory +20.00, cash -20.00)
    Mar 5  receive 10 bolts at $3.00 = $30.00   (ledger: inventory +30.00, cash -30.00)
    Mar 10 sell 4 on invoice INV-1               FIFO 4 x 2.00 = $8.00
    Mar 12 issue 8 to job "kitchen"              FIFO 6 x 2.00 + 2 x 3.00 = $18.00
    Mar 20 issue 3 to job "kitchen"              FIFO 3 x 3.00 = $9.00
    Mar 25 issue 1 to job "kitchen"              FIFO 1 x 3.00 = $3.00

    On hand Mar 31: 20 - 16 = 4 bolts at $3.00 = $12.00 (50 - 8 - 18 - 9 - 3 = 12).
    On hand Mar 15: 50 - 8 - 18 = $24.00.

The invoice posts $20.00 revenue and relieves $8.00 to cost of goods sold. A
Mar 20 job relief moves the first two job issues, $18.00 + $9.00 = $27.00,
into job materials. The inventory account then reads 20 + 30 - 8 - 27 =
$15.00 against $12.00 of stock: $3.00 over, exactly the unrelieved Mar 25
issue. After a Mar 31 relief of that $3.00 the account reads $12.00 and ties.

Job "kitchen" also has $25.00 of labor tagged on Mar 15. Its estimate is
$40.00 of cost with a $35.00 materials budget (so $5.00 uncoded). Ledger
materials 18 + 9 + 3 = $30.00 equal the stock issued to the job; total cost
30 + 25 = $55.00, a cost variance of 40 - 55 = -$15.00.
"""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import unittest

from aera.ar_ap import ArApBook, SQLiteArApStore
from aera.company import CompanyService
from aera.cost_reconciliation import (
    CostReconciliationError, inventory_value_as_of, job_cost_postings,
    post_job_inventory_relief, reconcile_inventory_to_ledger, reconcile_job_costs)
from aera.engine import NativeResult
from aera.inventory import InventoryBook, SQLiteInventoryStore
from aera.job_costing import JobCostBook
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.native_reports import build_native_report
from aera.permissions import Role, UserPermissions
from aera.report_dimensions import ReportDimensionBook, SQLiteReportDimensionStore
from aera.sales_tax import SalesTaxBook

INVENTORY, CASH, RECEIVABLE, REVENUE, COGS, MATERIALS, LABOR = (
    "1" * 32, "2" * 32, "3" * 32, "4" * 32, "5" * 32, "6" * 32, "7" * 32)
NATIVE_TYPES = {INVENTORY: "ASSET", CASH: "BANK", RECEIVABLE: "ASSET", REVENUE: "INCOME",
                COGS: "EXPENSE", MATERIALS: "EXPENSE", LABOR: "EXPENSE"}
BOOK_TYPES = {"BANK": "ASSET"}


class LedgerEngine:
    """Engine double that keeps one company's posted transactions with split IDs."""

    def __init__(self):
        self.transactions = []

    @staticmethod
    def book(company_id):
        return BookView(company_id, "USD", 100, tuple(
            AccountView(account_id, company_id, "USD", 100, BOOK_TYPES.get(kind, kind))
            for account_id, kind in NATIVE_TYPES.items()))

    def details(self):
        return {"accounts": [{"id": key, "type": kind} for key, kind in NATIVE_TYPES.items()],
                "transactions": [dict(item) for item in self.transactions]}

    def create(self, profile, _template):
        return NativeResult(b"company", self.book(profile.company_id), details=self.details())

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.book(metadata["company_id"]), details=self.details())

    def post(self, payload, metadata, posting):
        transaction_id = str(uuid4())
        self.transactions.append({
            "id": transaction_id, "posted_on": str(posting.posted_on),
            "splits": [{"id": uuid4().hex, "account_id": split.account_id, "memo": split.memo,
                        "value": {"num": split.value_minor, "denom": 100}}
                       for split in posting.splits]})
        return NativeResult(payload + posting.command_id.encode("ascii"),
                            self.book(metadata["company_id"]), transaction_id, self.details())


class CostReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        root = Path(self.folder.name)
        self.engine = LedgerEngine()
        self.service = CompanyService(self.engine)
        self.path = root / "Costs.aera"
        company = self.service.create(self.path, name="Cost reconciliation test")
        self.company_id = company.read().metadata["company_id"]
        self.permissions = UserPermissions("reviewer", Role.ACCOUNTANT, (self.company_id,))
        self.generation = 0
        self.inventory_store = SQLiteInventoryStore(root / "inventory.sqlite")
        self.inventory = InventoryBook(store=self.inventory_store, book_id=self.company_id,
                                       create=True)
        self.dimensions = ReportDimensionBook(
            self.company_id, store=SQLiteReportDimensionStore(root / "dimensions.sqlite"),
            create=True)
        self.inventory.add_item("bolt", "Bolt")
        self.inventory.assign_tax_code("bolt", "exempt", date(2026, 1, 1), source_id="bolt-tax")
        self.inventory.receive("r1", "bolt", "10", "2.00", "po-1", occurred_on=date(2026, 3, 1))
        self.post("2026-03-01", (INVENTORY, "20.00"), (CASH, "-20.00"))
        self.inventory.receive("r2", "bolt", "10", "3.00", "po-2", occurred_on=date(2026, 3, 5))
        self.post("2026-03-05", (INVENTORY, "30.00"), (CASH, "-30.00"))
        self.inventory.issue("i1", "bolt", "4", "inv-line-1", occurred_on=date(2026, 3, 10))
        self.inventory.issue("i2", "bolt", "8", "job-issue-1", job_id="kitchen",
                             occurred_on=date(2026, 3, 12))
        self.inventory.issue("i3", "bolt", "3", "job-issue-2", job_id="kitchen",
                             occurred_on=date(2026, 3, 20))
        self.inventory.issue("i4", "bolt", "1", "job-issue-3", job_id="kitchen",
                             occurred_on=date(2026, 3, 25))
        self.post_invoice()
        labor = self.post("2026-03-15", (LABOR, "25.00"), (CASH, "-25.00"))
        labor_split = next(split["id"] for split in self.transaction(labor)["splits"]
                           if split["account_id"] == LABOR)
        self.dimensions.assign_split(labor_split, {"project": "kitchen", "custom:cost_code": "labor"},
                                     date(2026, 3, 15), source_id="timesheet-mar",
                                     actor=self.permissions)
        self.relieve(("job-issue-1", "job-issue-2"), date(2026, 3, 20))
        self.jobs = JobCostBook()
        self.jobs.define_job("kitchen", "customer-1", "100.00", "40.00", "estimate-1")
        self.jobs.record_cost_budget("kitchen", "materials", "35.00", "budget-1")

    def tearDown(self):
        self.folder.cleanup()

    def post(self, posted_on, *splits):
        receipt = self.service.post(
            self.path, PostingCommand(str(uuid4()), self.company_id, posted_on, "USD", "entry",
                                      tuple(SplitInput(account, value, "line")
                                            for account, value in splits)),
            expected_generation=self.generation, actor="reviewer", approved=True,
            permissions=self.permissions)
        self.generation += 1
        return receipt

    def transaction(self, receipt):
        from uuid import UUID
        key = UUID(receipt.native_transaction_id).hex
        return next(item for item in self.engine.transactions if UUID(item["id"]).hex == key)

    def post_invoice(self):
        tax = SalesTaxBook()
        tax.add_rule("TX", "rate", "8.25", date(2026, 1, 1), "rate-source")
        tax.add_tax_code("exempt", "TX", "sales", taxable=False, effective_on=date(2026, 1, 1),
                         source_id="code-source", exemption_reason="resale")
        tax.assign_item_tax_code("bolt", "exempt", date(2026, 1, 1), source_id="bolt-tax")
        self.ar = ArApBook(store=SQLiteArApStore(Path(self.folder.name) / "ar.sqlite"),
                           create=True)
        self.ar.add_taxed_invoice(
            "INV-1", "customer-1", date(2026, 3, 10), "2026-03", tax,
            ({"item_id": "bolt", "description": "Bolts", "quantity": "4",
              "unit_price": "5.00", "source_id": "inv-line-1"},),
            source_id="invoice-source", inventory_book=self.inventory)
        self.service.post_invoice(
            self.path, self.ar, "INV-1", command_id=str(uuid4()), posted_on="2026-03-10",
            receivables_account_id=RECEIVABLE, revenue_account_ids={"bolt": REVENUE},
            inventory_book=self.inventory, cogs_account_ids={"bolt": COGS},
            inventory_asset_account_id=INVENTORY, expected_generation=self.generation,
            actor="reviewer", approved=True, permissions=self.permissions)
        self.generation += 1

    def relieve(self, sources, posted_on, *, command_id=None, inventory=None):
        receipt = post_job_inventory_relief(
            self.service, self.path, inventory or self.inventory, "kitchen", sources,
            command_id=command_id or str(uuid4()), posted_on=posted_on,
            job_cost_account_id=MATERIALS, inventory_asset_account_id=INVENTORY,
            expected_generation=self.generation, actor="reviewer", approved=True,
            permissions=self.permissions, dimension_book=self.dimensions,
            dimension_actor=self.permissions)
        if receipt.generation > self.generation:
            self.generation = receipt.generation
        return receipt

    def report(self, start=date(2026, 3, 1), end=date(2026, 3, 31)):
        snapshot, native = self.service.inspect(self.path, permissions=self.permissions)
        return build_native_report(snapshot, native, "trial_balance", start, end, "accrual")

    def test_fifo_value_on_a_date_matches_the_hand_count(self):
        self.assertEqual(inventory_value_as_of(self.inventory, date(2026, 3, 15))["value"], "24.00")
        end = inventory_value_as_of(self.inventory, date(2026, 3, 31))
        self.assertEqual((end["value"], end["items"]["bolt"]["quantity_on_hand"]), ("12.00", "4"))
        self.assertEqual(end["value"], self.inventory.valuation()["value"])

    def test_inventory_account_ties_once_every_issue_is_relieved(self):
        report = self.report()
        self.assertEqual(report.trial_balance[INVENTORY], "15.00")
        self.assertEqual(report.trial_balance[COGS], "8.00")
        self.assertEqual(report.trial_balance[MATERIALS], "27.00")
        before = reconcile_inventory_to_ledger(report, self.inventory,
                                               inventory_account_ids=(INVENTORY,),
                                               as_of=date(2026, 3, 31))
        self.assertEqual((before["ledger_balance"], before["inventory_value"],
                          before["difference"], before["tied"], before["explained"]),
                         ("15.00", "12.00", "3.00", False, True))
        self.assertEqual([(item["source_id"], item["cost"], item["job_id"])
                          for item in before["unrelieved_issues"]],
                         [("job-issue-3", "3.00", "kitchen")])
        self.assertEqual(before["relieved_source_ids"],
                         ("inv-line-1", "job-issue-1", "job-issue-2"))
        self.relieve(("job-issue-3",), date(2026, 3, 31))
        after = reconcile_inventory_to_ledger(self.report(), self.inventory,
                                              inventory_account_ids=(INVENTORY,),
                                              as_of=date(2026, 3, 31))
        self.assertEqual((after["ledger_balance"], after["inventory_value"], after["difference"],
                          after["tied"], after["unrelieved_issues"]),
                         ("12.00", "12.00", "0.00", True, ()))
        self.assertEqual(len(after["ledger_source_ids"]), 5)

    def test_job_summary_reads_tagged_ledger_rows_and_ties_materials(self):
        before = reconcile_job_costs(self.report(), self.dimensions, self.jobs, self.inventory,
                                     "kitchen", period_start=date(2026, 3, 1),
                                     period_end=date(2026, 3, 31))
        self.assertEqual((before["ledger_materials_cost"], before["issued_inventory_cost"],
                          before["difference"], before["tied"], before["explained"]),
                         ("27.00", "30.00", "-3.00", False, True))
        self.relieve(("job-issue-3",), date(2026, 3, 31))
        report = self.report()
        postings = job_cost_postings(report, self.dimensions)
        self.assertEqual(sorted((posting.account_id, posting.amount,
                                 posting.dimensions.get("cost_code")) for posting in postings),
                         sorted([(MATERIALS, "27.00", "materials"), (MATERIALS, "3.00", "materials"),
                                 (LABOR, "25.00", "labor")]))
        result = reconcile_job_costs(report, self.dimensions, self.jobs, self.inventory, "kitchen",
                                     period_start=date(2026, 3, 1), period_end=date(2026, 3, 31))
        self.assertTrue(result["tied"])
        self.assertEqual((result["ledger_materials_cost"], result["issued_inventory_cost"]),
                         ("30.00", "30.00"))
        summary = result["summary"]
        self.assertEqual((summary["actual_cost"], summary["cost_variance"]), ("55.00", "-15.00"))
        self.assertEqual(dict(summary["cost_by_code"]), {"labor": "25.00", "materials": "30.00"})
        self.assertEqual(dict(summary["estimated_cost_by_code"]),
                         {"materials": "35.00", "uncoded": "5.00"})

    def test_relief_claims_each_issue_once_and_retries_safely(self):
        command_id = str(uuid4())
        first = self.relieve(("job-issue-3",), date(2026, 3, 31), command_id=command_id)
        reopened = InventoryBook(store=self.inventory_store, book_id=self.company_id)
        retry = self.relieve(("job-issue-3",), date(2026, 3, 31), command_id=command_id,
                             inventory=reopened)
        self.assertEqual(retry, first)
        self.assertEqual(len(self.engine.transactions), 6)
        with self.assertRaisesRegex(CostReconciliationError, "already claimed"):
            self.relieve(("job-issue-3",), date(2026, 3, 31))
        with self.assertRaisesRegex(CostReconciliationError, "issued to this job"):
            self.relieve(("inv-line-1",), date(2026, 3, 31))
        with self.assertRaisesRegex(CostReconciliationError, "before its issue date"):
            post_job_inventory_relief(
                self.service, self.path, self.inventory, "kitchen", ("job-issue-3",),
                command_id=str(uuid4()), posted_on=date(2026, 3, 24),
                job_cost_account_id=MATERIALS, inventory_asset_account_id=INVENTORY,
                expected_generation=self.generation, actor="reviewer", approved=True,
                permissions=self.permissions)
        with self.assertRaisesRegex(CostReconciliationError, "expense account"):
            post_job_inventory_relief(
                self.service, self.path, self.inventory, "kitchen", ("job-issue-3",),
                command_id=str(uuid4()), posted_on=date(2026, 3, 31),
                job_cost_account_id=CASH, inventory_asset_account_id=INVENTORY,
                expected_generation=self.generation, actor="reviewer", approved=True,
                permissions=self.permissions)
        self.assertEqual(len(self.engine.transactions), 6)

    def test_refuses_reports_and_books_that_cannot_be_tied(self):
        with self.assertRaisesRegex(CostReconciliationError, "first inventory movement"):
            reconcile_inventory_to_ledger(self.report(start=date(2026, 3, 2)), self.inventory,
                                          inventory_account_ids=(INVENTORY,),
                                          as_of=date(2026, 3, 31))
        with self.assertRaisesRegex(CostReconciliationError, "ends before"):
            reconcile_inventory_to_ledger(self.report(end=date(2026, 3, 20)), self.inventory,
                                          inventory_account_ids=(INVENTORY,),
                                          as_of=date(2026, 3, 31))
        with self.assertRaisesRegex(CostReconciliationError, "asset accounts"):
            reconcile_inventory_to_ledger(self.report(), self.inventory,
                                          inventory_account_ids=(COGS,), as_of=date(2026, 3, 31))
        undated = InventoryBook()
        undated.add_item("nut", "Nut")
        undated.receive("n1", "nut", "1", "1.00", "nut-po")
        with self.assertRaisesRegex(CostReconciliationError, "needs a date"):
            inventory_value_as_of(undated, date(2026, 3, 31))


if __name__ == "__main__":
    unittest.main()
