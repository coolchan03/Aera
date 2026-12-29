"""Synthetic Taxora round trip: export -> sealed return package -> approved import.

The external Taxora application is not present in this repository. These tests exercise the
documented contract with deterministic synthetic fixtures and a controlled engine double; they
do not claim a live Taxora run.
"""
from __future__ import annotations

import copy
import sqlite3
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import backup, encryption
from aera.assets import Asset
from aera.company import CompanyService
from aera.company_records import load_state
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyLocked, CompanyStore
from aera.taxora_export import TaxoraExportError, build_export, validate_export
from aera.taxora_import import (
    TaxoraImportError,
    build_return_package,
    import_returned_package,
    journal_entry,
    make_adjustment,
    read_tax_only_overlays,
    validate_return_package,
)
from tests.test_company import WorkflowOnlyEngine

BANK, INCOME = "a" * 32, "b" * 32


class TaxoraRoundTripTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-taxora-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "RoundTrip.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.store = self.service.create(self.path, name="Synthetic Taxora round trip")
        self.company = self.store.read().metadata["company_id"]
        self._save_chart()
        first = PostingCommand(str(uuid4()), self.company, "2026-02-10", "USD", "Sale",
                               (SplitInput(BANK, "300.00"), SplitInput(INCOME, "-300.00")))
        second = PostingCommand(str(uuid4()), self.company, "2026-03-12", "USD", "Expense refund",
                                (SplitInput(BANK, "80.00"), SplitInput(INCOME, "-80.00")))
        post_and_record(self.service, self.path, first, actor="synthetic-roundtrip")
        post_and_record(self.service, self.path, second, actor="synthetic-roundtrip")
        self.asset = Asset("A1", "Synthetic equipment", "2026-07-01", "2026-07-15", D("200.00"),
                           True, "useful life over one year", D("100"))

    def _save_chart(self):
        from aera.chart_records import save_chart
        save_chart(self.store, [
            {"id": "r" * 32, "name": "Root", "code": "", "type": "ROOT", "parent_id": None,
             "placeholder": True},
            {"id": BANK, "name": "Bank", "code": "1000", "type": "BANK", "parent_id": "r" * 32,
             "placeholder": False},
            {"id": INCOME, "name": "Income", "code": "4000", "type": "INCOME", "parent_id": "r" * 32,
             "placeholder": False},
        ])

    def _export(self, *, export_id=None, assets=True):
        return self._export_from(self.store, self.company, export_id=export_id, assets=assets)

    def _export_from(self, store, company, *, export_id=None, assets=True):
        snapshot = store.read()
        postings = read_postings(store)
        return build_export(
            company_id=company,
            tax_year=2026,
            accounting_basis="accrual",
            period_start="2026-01-01",
            period_end="2026-12-31",
            postings=postings,
            account_types={BANK: "BANK", INCOME: "INCOME"},
            account_names={BANK: "Bank", INCOME: "Income"},
            assets=[self.asset] if assets else None,
            vehicles=[{"vehicle_id": "V1", "description": "Delivery van"}],
            trips=[{"trip_id": "T1", "vehicle_id": "V1", "trip_date": "2026-04-02",
                    "miles": "12.5", "purpose": "business"}],
            mileage=[{"vehicle_id": "V1", "year": 2026, "business_miles": "12.5"}],
            actual_vehicle_expenses=[{"vehicle_id": "V1", "amount": "18.00"}],
            payroll=[{"run_id": "PR1", "pay_date": "2026-03-06"}],
            ownership=[{"owner_id": "O1", "percent": "100"}],
            supporting_records=[{"record_id": "S1", "kind": "receipt"}],
            tax_mapping={BANK: "cash", INCOME: "sales"},
            company_generation=snapshot.generation,
            source_revision=snapshot.generation,
            export_id=export_id or str(uuid4()),
            generated_at="2026-12-31T10:00:00+00:00",
            records_sha256="c" * 64,
        )

    def _journal(self, export, *, value="25.00", suffix="", command_id=None):
        # WorkflowOnlyEngine knows BANK and INCOME, so the adjusting entry uses those accounts.
        return journal_entry(export, splits=[
            {"account_id": BANK, "value": value, "memo": f"tax adjustment{suffix}"},
            {"account_id": INCOME, "value": f"-{value}", "memo": f"tax adjustment{suffix}"},
        ], posted_on="2026-12-31", description=f"Tax adjustment{suffix}",
            command_id=command_id or str(uuid4()))

    def _adjusted_tb(self, export, value="25.00"):
        rows = []
        adjustment = D(value)
        for row in export["trial_balance"]:
            net = D(row["net_debit_balance"])
            debit, credit = D(row["debit"]), D(row["credit"])
            ids = list(row["source_split_ids"])
            if row["account_id"] == BANK:
                net += adjustment
                debit += adjustment
                ids.append("synthetic-adjustment:0")
            elif row["account_id"] == INCOME:
                net -= adjustment
                credit += adjustment
                ids.append("synthetic-adjustment:1")
            rows.append({
                "account_id": row["account_id"], "account_name": row["account_name"],
                "debit": format(debit, "f"), "credit": format(credit, "f"),
                "net_debit_balance": format(net, "f"), "source_split_ids": ids,
            })
        return {"rows": rows, "generated_by": "Synthetic Taxora fixture", "note": "test only"}

    def test_export_is_complete_and_validates_with_native_ids_present(self):
        export = self._export()
        self.assertTrue(any(p.get("native_transaction_id") for p in read_postings(self.store)))
        validate_export(export)
        self.assertEqual(export["id_version"], "aera-id/1")
        self.assertEqual(len(export["transactions"]), 2)
        self.assertEqual(export["sections"]["assets"]["status"], "available")
        self.assertEqual(export["sections"]["transactions"]["count"], 2)
        self.assertEqual(export["sections"]["accounts"]["status"], "available")
        self.assertEqual(export["tax_mappings"][0]["account_id"], BANK)
        self.assertEqual(export["assets"][0]["placed_in_service_date"], "2026-07-15")
        self.assertEqual(len(export["depreciation_schedule"]), 1)
        self.assertEqual(export["vehicles"][0]["vehicle_id"], "V1")
        self.assertEqual(export["trips"][0]["trip_id"], "T1")
        self.assertEqual(export["source"]["records_sha256"], "c" * 64)
        first_txn = export["transactions"][0]
        self.assertEqual(first_txn["source_split_ids"], [f"{first_txn['transaction_id']}:0",
                                                         f"{first_txn['transaction_id']}:1"])
        # Empty supplied sections are available with count 0; unsupplied sections stay unavailable.
        no_assets = build_export(company_id="11111111-2222-3333-4444-555555555555",
                                 tax_year=2026, accounting_basis="accrual",
                                 period_start="2026-01-01", period_end="2026-12-31",
                                 postings=[], account_types={}, assets=[],
                                 supporting_records=None)
        self.assertEqual(no_assets["sections"]["assets"], {"status": "available", "count": 0})
        self.assertEqual(no_assets["sections"]["supporting_records"]["status"], "unavailable")
        # Changing any field after sealing is detected.
        tampered = copy.deepcopy(export)
        tampered["trial_balance"][0]["account_name"] = "Changed"
        with self.assertRaises(TaxoraExportError):
            validate_export(tampered)

    def test_export_return_package_import_and_idempotent_retry(self):
        export = self._export()
        adjust = make_adjustment(export, proposal_id=str(uuid4()), reason="Accrue tax adjustment",
                                 journal=self._journal(export), supporting_record_ids=["S1"])
        overlay = make_adjustment(export, proposal_id=str(uuid4()), scope="tax_only",
                                  reason="Tax-only depreciation overlay",
                                  overlay={"depreciation": "500.00", "note": "not a ledger entry"})
        package = build_return_package(export, adjustments=[adjust], tax_only_overlays=[overlay],
                                       adjusted_trial_balance=self._adjusted_tb(export),
                                       package_id=str(uuid4()), returned_by="Synthetic Taxora",
                                       generated_at="2026-12-31T12:00:00+00:00")
        validate_return_package(package, original_export=export)
        generation_before = self.store.read().generation
        count_before = len(read_postings(self.store))
        result = import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                         approved=True, original_export=export)
        self.assertTrue(result["ledger_changed"])
        self.assertEqual(len(result["posted"]), 1)
        self.assertFalse(result["posted"][0]["already_posted"])
        self.assertEqual(len(read_postings(self.store)), count_before + 1)
        self.assertEqual(self.store.read().generation, generation_before + 1)
        self.assertEqual(len(result["tax_only_overlays"]), 1)
        self.assertFalse(Path(str(self.path) + ".taxora-tax-only.json").exists())
        state = load_state(self.store)
        self.assertEqual(len(state["taxora_overlays"]), 1)
        stored = read_tax_only_overlays(self.path)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["overlay"]["depreciation"], "500.00")
        self.assertEqual(stored[0]["source_export_id"], export["export_id"])
        self.assertEqual(stored[0]["return_package_sha256"], package["package_sha256"])
        self.assertIsNotNone(result["adjusted_trial_balance"])
        # Tax-only overlay never becomes a posting: the ledger gained exactly one transaction.
        self.assertEqual([p["command_id"] for p in read_postings(self.store)].count(
            adjust["journal"]["command_id"]), 1)
        self.assertNotIn(overlay["proposal_id"], [p["command_id"] for p in read_postings(self.store)])

        # Retry after the book moved: no second posting, no duplicate overlay, same ledger.
        generation_after = self.store.read().generation
        again = import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                        approved=True, original_export=export)
        self.assertFalse(again["ledger_changed"])
        self.assertTrue(again["posted"][0]["already_posted"])
        self.assertIn(adjust["proposal_id"], again["already_posted_proposal_ids"])
        self.assertEqual(self.store.read().generation, generation_after)
        self.assertEqual(len(read_postings(self.store)), count_before + 1)
        self.assertEqual(len(read_tax_only_overlays(self.path)), 1)

    def test_package_with_two_adjustments_must_be_older_than_only_its_own_postings(self):
        export = self._export()
        first = make_adjustment(export, reason="First adjustment", journal=self._journal(export, value="10.00", suffix=" one"))
        second = make_adjustment(export, reason="Second adjustment", journal=self._journal(export, value="15.00", suffix=" two"))
        package = build_return_package(export, adjustments=[first, second], package_id=str(uuid4()))
        # Simulate a retry after the first adjustment posted but the second did not.
        from aera.models import PostingCommand, SplitInput
        from aera.postings import post_and_record
        command = PostingCommand(first["journal"]["command_id"], self.company, "2026-12-31", "USD",
                                 first["journal"]["description"],
                                 (SplitInput(BANK, "10.00"), SplitInput(INCOME, "-10.00")), "journal")
        post_and_record(self.service, self.path, command, actor="synthetic-accountant")
        result = import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                         approved=True, original_export=export)
        self.assertEqual([row["already_posted"] for row in result["posted"]], [True, False])
        self.assertTrue(result["ledger_changed"])
        self.assertEqual(len(read_postings(self.store)), 4)

    def test_tax_only_only_package_never_changes_the_ledger(self):
        export = self._export()
        overlay = make_adjustment(export, scope="tax_only", reason="Only overlay",
                                  overlay={"memo": "tax only"})
        package = build_return_package(export, tax_only_overlays=[overlay], package_id=str(uuid4()))
        generation = self.store.read().generation
        count = len(read_postings(self.store))
        result = import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                         approved=True, original_export=export)
        self.assertFalse(result["ledger_changed"])
        self.assertEqual(result["posted"], [])
        self.assertEqual(self.store.read().generation, generation)
        self.assertEqual(len(read_postings(self.store)), count)
        self.assertEqual(len(read_tax_only_overlays(self.path)), 1)
        self.assertNotIn(package["adjustments"], [p["command_id"] for p in read_postings(self.store)])

    def test_stale_tampered_unapproved_and_mismatched_packages_are_refused(self):
        export = self._export()
        adjust = make_adjustment(export, reason="Accrue adjustment", journal=self._journal(export))
        package = build_return_package(export, adjustments=[adjust])
        before = self.store.read()
        with self.assertRaises(TaxoraImportError):
            import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                    approved=False, original_export=export)
        self.assertEqual(self.store.read(), before)
        # Tampered package checksum.
        bad = copy.deepcopy(package)
        bad["adjustments"][0]["reason"] = "Changed after sealing"
        with self.assertRaises(TaxoraImportError):
            import_returned_package(self.service, self.path, bad, actor="synthetic-accountant",
                                    approved=True)
        # Wrong original export.
        other_export = self._export(export_id=str(uuid4()))
        with self.assertRaises(TaxoraImportError):
            import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                    approved=True, original_export=other_export)
        # Ledger moves after the export -> stale package refused with no writes.
        movement = PostingCommand(str(uuid4()), self.company, "2026-12-15", "USD", "Later movement",
                                  (SplitInput(BANK, "5.00"), SplitInput(INCOME, "-5.00")))
        post_and_record(self.service, self.path, movement, actor="synthetic-accountant")
        after_move = self.store.read()
        count = len(read_postings(self.store))
        with self.assertRaises(TaxoraImportError) as cm:
            import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                    approved=True, original_export=export)
        self.assertIn("stale", str(cm.exception).lower())
        self.assertEqual(self.store.read(), after_move)
        self.assertEqual(len(read_postings(self.store)), count)

    def test_overlay_conflict_refuses_before_financial_posting(self):
        export = self._export()
        overlay = make_adjustment(export, scope="tax_only", reason="First overlay",
                                  overlay={"amount": "10.00"})
        first = build_return_package(export, tax_only_overlays=[overlay], package_id=str(uuid4()))
        import_returned_package(self.service, self.path, first, actor="synthetic-accountant",
                                 approved=True, original_export=export)
        fresh_export = self._export(export_id=str(uuid4()))
        conflicting = make_adjustment(fresh_export, proposal_id=overlay["proposal_id"], scope="tax_only",
                                      reason="Conflicting overlay", overlay={"amount": "20.00"})
        adjust = make_adjustment(fresh_export, reason="Would post", journal=self._journal(fresh_export))
        package = build_return_package(fresh_export, adjustments=[adjust],
                                       tax_only_overlays=[conflicting], package_id=str(uuid4()))
        before = self.store.read()
        count = len(read_postings(self.store))
        with self.assertRaises(TaxoraImportError) as cm:
            import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                    approved=True, original_export=fresh_export)
        self.assertIn("already exists", str(cm.exception).lower())
        self.assertEqual(self.store.read(), before)
        self.assertEqual(len(read_postings(self.store)), count)

    def test_changed_content_with_same_command_id_is_refused_before_posting(self):
        export = self._export()
        command_id = str(uuid4())
        first = make_adjustment(export, reason="First", journal=self._journal(export, command_id=command_id))
        package = build_return_package(export, adjustments=[first], package_id=str(uuid4()))
        import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                approved=True, original_export=export)
        count = len(read_postings(self.store))
        generation = self.store.read().generation
        fresh = self._export(export_id=str(uuid4()))
        for label, changed_journal in (
                ("description", self._journal(fresh, suffix=" changed", command_id=command_id)),
                ("amount", self._journal(fresh, value="26.00", command_id=command_id))):
            changed = make_adjustment(fresh, reason=f"Changed {label}", journal=changed_journal)
            conflict = build_return_package(fresh, adjustments=[changed], package_id=str(uuid4()))
            with self.assertRaises(TaxoraImportError) as raised:
                import_returned_package(self.service, self.path, conflict, actor="synthetic-accountant",
                                        approved=True, original_export=fresh)
            self.assertIn("different posting content", str(raised.exception))
            self.assertEqual(len(read_postings(self.store)), count)
            self.assertEqual(self.store.read().generation, generation)

    def test_tax_only_overlays_survive_backup_restore_and_encrypted_reopen(self):
        export = self._export()
        overlay = make_adjustment(export, scope="tax_only", reason="Backup overlay",
                                  overlay={"note": "inside company file"})
        package = build_return_package(export, tax_only_overlays=[overlay], package_id=str(uuid4()))
        import_returned_package(self.service, self.path, package, actor="synthetic-accountant",
                                approved=True, original_export=export)
        root = Path(self.folder.name)
        result = backup.backup_company(self.path, root / "backups")
        restored = root / "restored" / "Restored.aera"
        restored.parent.mkdir()
        backup.restore_backup(result["folder"], restored)
        self.assertEqual(list((root / "backups").rglob("*taxora-tax-only*")), [])
        self.assertEqual(read_tax_only_overlays(restored)[0]["overlay"]["note"], "inside company file")

        locked_path = root / "Locked.aera"
        locked_service = CompanyService(WorkflowOnlyEngine())
        locked_store = locked_service.create(locked_path, name="Synthetic encrypted Taxora",
                                             password="synthetic-pass-1")
        self.addCleanup(encryption.forget_key, locked_path)
        company = locked_store.read().metadata["company_id"]
        from aera.chart_records import save_chart
        save_chart(locked_store, [
            {"id": "r" * 32, "name": "Root", "code": "", "type": "ROOT", "parent_id": None,
             "placeholder": True},
            {"id": BANK, "name": "Bank", "code": "1000", "type": "BANK", "parent_id": "r" * 32,
             "placeholder": False},
            {"id": INCOME, "name": "Income", "code": "4000", "type": "INCOME", "parent_id": "r" * 32,
             "placeholder": False},
        ])
        post_and_record(locked_service, locked_path, PostingCommand(
            str(uuid4()), company, "2026-02-10", "USD", "Sale",
            (SplitInput(BANK, "300.00"), SplitInput(INCOME, "-300.00"))), actor="synthetic-accountant")
        locked_export = self._export_from(locked_store, company, assets=False)
        marker = "encrypted overlay marker 4242"
        locked_overlay = make_adjustment(locked_export, scope="tax_only", reason="Encrypted overlay",
                                         overlay={"note": marker})
        locked_package = build_return_package(locked_export, tax_only_overlays=[locked_overlay],
                                              package_id=str(uuid4()))
        import_returned_package(locked_service, locked_path, locked_package, actor="synthetic-accountant",
                                approved=True, original_export=locked_export)
        raw_body = sqlite3.connect(locked_path).execute(
            "SELECT body FROM records WHERE singleton=1").fetchone()[0]
        self.assertNotIn(marker, raw_body)
        encryption.forget_key(locked_path)
        with self.assertRaises(CompanyLocked):
            read_tax_only_overlays(locked_path)
        encryption.unlock_company(locked_path, "synthetic-pass-1")
        self.assertEqual(read_tax_only_overlays(locked_path)[0]["overlay"]["note"], marker)

    def test_rejects_float_and_unsupported_overlay_values(self):
        export = self._export()
        with self.assertRaises(TaxoraImportError):
            make_adjustment(export, scope="tax_only", reason="Bad float", overlay={"amount": 10.5})


if __name__ == "__main__":
    unittest.main()
