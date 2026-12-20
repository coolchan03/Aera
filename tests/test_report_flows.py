"""Saved-report flow: real definition hash, verified snapshot, package provenance and controls gate."""
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera import controls_store, report_flows
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.definitions import DefinitionStore, ReportDefinition
from aera.engine import NativeResult
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.package import package_to_csv
from aera.postings import post_and_record
from aera.records_store import decode_records
from aera.storage import CompanyStore
from aera.user_flows import reports_flow

BANK, INCOME, EXPENSE = "a" * 32, "b" * 32, "c" * 32
ROOT = "d" * 32


class ReportEngine:
    """Controlled test double with a saved chart; it is not GnuCash."""

    @staticmethod
    def view(metadata):
        company = metadata["company_id"]
        return BookView(company, "USD", 100, (
            AccountView(BANK, company, "USD", 100, "BANK"),
            AccountView(INCOME, company, "USD", 100, "INCOME"),
            AccountView(EXPENSE, company, "USD", 100, "EXPENSE")))

    @staticmethod
    def details(metadata):
        company = metadata["company_id"]
        return {"runtime": {"name": "controlled-test-double"}, "accounts": [
            {"id": ROOT, "name": "Root", "code": "", "type": "ROOT", "parent_id": "",
             "placeholder": False},
            {"id": BANK, "name": "Synthetic bank", "code": "100", "type": "BANK",
             "parent_id": ROOT, "placeholder": False},
            {"id": INCOME, "name": "Synthetic income", "code": "400", "type": "INCOME",
             "parent_id": ROOT, "placeholder": False},
            {"id": EXPENSE, "name": "Synthetic expense", "code": "500", "type": "EXPENSE",
             "parent_id": ROOT, "placeholder": False},
        ]}

    def create(self, profile, template):
        metadata = asdict(profile)
        return NativeResult(b"TEST-ONLY-NOT-GNUCASH", self.view(metadata),
                            details=self.details(metadata))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.view(metadata), details=self.details(metadata))

    def post(self, payload, metadata, posting):
        return NativeResult(b"POSTED-" + posting.command_id.encode("ascii"), self.view(metadata),
                            uuid4().hex, details=self.details(metadata))


def _cmd(label):
    return str(uuid5(NAMESPACE_URL, "report-flow-test|" + label))


class SavedReportFlowTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Reports.aera"
        self.service = CompanyService(ReportEngine())
        self.service.create(self.path, name="Synthetic Reports")
        self.store = CompanyStore(self.path)
        self.company_id = self.store.read().metadata["company_id"]
        self._post("sale", "2026-03-01", BANK, "125.25", INCOME, "-125.25")
        self._post("sale-2", "2026-03-05", BANK, "40.00", INCOME, "-40.00")
        self._post("cost", "2026-04-02", EXPENSE, "15.00", BANK, "-15.00")
        definition = ReportDefinition(
            "Synthetic annual P and L", "profit_and_loss",
            ({"type": "year", "year": 2026, "fiscal_start_month": 1},),
            formulas=({"label": "Net check", "expression": "Synthetic_income - Synthetic_expense"},),
            row_names=("Synthetic_income", "Synthetic_expense"))
        updated, self.definition = DefinitionStore().save(definition)
        update_group(self.store, "templates", DefinitionStore, lambda _old: (updated, None))
        self.store = CompanyStore(self.path)

    def _post(self, label, day, debit_account, debit, credit_account, credit):
        command = PostingCommand(_cmd(label), self.company_id, day, "USD", "Synthetic " + label,
                                 (SplitInput(debit_account, debit), SplitInput(credit_account, credit)))
        post_and_record(self.service, self.path, command, actor="synthetic-test")

    def test_saved_report_builds_verified_snapshot_package_and_persists(self):
        generation = CompanyStore(self.path).read().generation
        outcome = report_flows.saved_report(
            self.store, self.definition.definition_id, notes=("Synthetic report note",),
            prepared_by="synthetic-preparer")
        snapshot = outcome.snapshot
        self.assertTrue(snapshot.verify())
        self.assertEqual(snapshot.definition_id, self.definition.definition_id)
        self.assertEqual(snapshot.definition_version, self.definition.version)
        self.assertEqual(snapshot.definition_hash, self.definition.content_hash())
        self.assertEqual(snapshot.source_revision, generation)
        self.assertEqual(snapshot.company_id, self.company_id)
        self.assertEqual(snapshot.period, "2026")
        self.assertEqual(snapshot.basis, "accrual")
        self.assertEqual(snapshot.notes, ("Synthetic report note",))
        self.assertEqual(outcome.rows[0], ("Line", "2026"))
        self.assertIn("Synthetic income", [row[0] for row in outcome.rows])
        self.assertIn("Net check", [row[0] for row in outcome.rows])
        package = outcome.package
        self.assertEqual(package.cover.source_revision, generation)
        self.assertEqual(package.cover.basis, "accrual")
        self.assertEqual(package.cover.period, "2026")
        self.assertEqual(package.cover.entity, "Synthetic Reports")
        self.assertEqual(package.provenance["snapshot_hash"], snapshot.snapshot_hash)
        self.assertEqual(package.provenance["company_id"], self.company_id)
        self.assertEqual(package.provenance["definition_hash"], self.definition.content_hash())
        csv_text = package_to_csv(package)
        self.assertIn(snapshot.snapshot_hash, csv_text)
        self.assertIn("Synthetic report note", csv_text)
        reopened = CompanyStore(self.path)
        saved = load_state(reopened)["snapshots"]
        self.assertEqual(len(saved), 1)
        self.assertTrue(saved[0].verify())
        self.assertEqual(saved[0].to_dict(), snapshot.to_dict())
        again = report_flows.saved_report(
            reopened, self.definition.definition_id, notes=("Synthetic report note",),
            prepared_by="synthetic-preparer")
        self.assertFalse(again.saved_snapshot)
        self.assertEqual(len(load_state(CompanyStore(self.path))["snapshots"]), 1)

    def test_tax_basis_uses_typed_adjustments_and_refuses_unavailable_cash(self):
        outcome = report_flows.saved_report(
            self.store, self.definition.definition_id, basis="tax", tax_adjustments=[],
            prepared_by="synthetic-preparer", save_snapshot=False)
        self.assertEqual(outcome.snapshot.basis, "tax")
        self.assertTrue(outcome.snapshot.verify())
        self.assertIn("Tax basis (DRAFT)", [row[0] for row in outcome.rows])
        self.assertEqual(outcome.package.cover.basis, "tax")
        with self.assertRaises(report_flows.ReportFlowError) as cash:
            report_flows.saved_report(self.store, self.definition.definition_id, basis="cash",
                                      prepared_by="synthetic-preparer", save_snapshot=False)
        self.assertIn("settlement", str(cash.exception).lower())

    def test_multi_period_cash_refused_and_missing_definition_refused(self):
        multi = ReportDefinition(
            "Two years", "profit_and_loss",
            ({"type": "annual_columns", "years": [2025, 2026]},),
            row_names=("Synthetic income",))
        updated, saved = DefinitionStore().save(multi)
        update_group(self.store, "templates", DefinitionStore, lambda _old: (updated, None))
        with self.assertRaises(report_flows.ReportFlowError):
            report_flows.saved_report(self.store, saved.definition_id, basis="cash",
                                      prepared_by="synthetic-preparer", save_snapshot=False)
        with self.assertRaises(report_flows.ReportFlowError):
            report_flows.saved_report(self.store, "no-such-definition", prepared_by="tester",
                                      save_snapshot=False)
        with self.assertRaises(report_flows.ReportFlowError):
            report_flows.saved_report(self.store, self.definition.definition_id, basis="made-up",
                                      prepared_by="tester", save_snapshot=False)
        with self.assertRaises(report_flows.ReportFlowError):
            report_flows.saved_report(self.store, self.definition.definition_id, prepared_by=" ",
                                      save_snapshot=False)

    def test_user_flow_snapshot_has_real_hash_company_and_period(self):
        out = reports_flow(self.service, self.path, start="2026-01-01", end="2026-12-31",
                           account_types={BANK: "BANK", INCOME: "INCOME", EXPENSE: "EXPENSE"},
                           definition_id="ad-hoc-pnl")
        self.assertTrue(out["snapshot_hash"])
        snapshot = load_state(CompanyStore(self.path))["snapshots"][0]
        self.assertTrue(snapshot.verify())
        self.assertNotEqual(snapshot.definition_hash, "0" * 64)
        self.assertEqual(snapshot.company_id, self.company_id)
        self.assertEqual(snapshot.period, "2026-01-01 to 2026-12-31")


class ClosingChecklistFlowTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Controls.aera"
        self.service = CompanyService(ReportEngine())
        self.service.create(self.path, name="Synthetic Controls Flow")
        self.store = CompanyStore(self.path)

    def test_explicit_checklist_period_refuses_open_then_closes_and_stays_locked(self):
        controls_store.save_checklist(self.store, "2026-Q1", ["Bank reconciled", "Accruals posted"])
        with self.assertRaises(controls_store.ControlStoreError) as raised:
            controls_store.close_period_with_checklist(
                self.store, "2026-03-31", actor="owner", expected_generation=0,
                period="2026-Q1")
        self.assertIn("Open closing checklist items", str(raised.exception))
        self.assertIsNone(CompanyStore(self.path).read().closed_through)
        controls_store.complete_checklist_item(self.store, "2026-Q1", "Bank reconciled", "accountant")
        controls_store.complete_checklist_item(self.store, "2026-Q1", "Accruals posted", "accountant")
        generation = controls_store.close_period_with_checklist(
            self.store, "2026-03-31", actor="owner", expected_generation=0, period="2026-Q1")
        self.assertEqual(generation, 1)
        self.assertEqual(CompanyStore(self.path).read().closed_through.isoformat(), "2026-03-31")
        with self.assertRaises(controls_store.ControlStoreError):
            controls_store.close_period_with_checklist(
                self.store, "2026-03-31", actor="owner", expected_generation=0, period="2026-Q1")


if __name__ == "__main__":
    unittest.main()
