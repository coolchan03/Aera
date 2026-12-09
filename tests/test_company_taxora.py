import tempfile
import unittest
from contextlib import redirect_stdout
import io
import json
from unittest.mock import patch
from dataclasses import asdict
from datetime import date
from pathlib import Path
from uuid import uuid4

from aera.company import CompanyService
from aera.cli import main
from aera.engine import NativeResult
from aera.models import AccountView, BookView
from aera.taxora import TaxoraContractError
from aera.taxora_transfer import TransferError, transfer_hash
from aera.storage import RevisionConflict
from aera.permissions import PermissionDenied, Role, UserPermissions


class Engine:
    def create(self, profile, template):
        return NativeResult(b"synthetic", self._book(asdict(profile)))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self._book(metadata))

    def post(self, payload, metadata, posting):
        return NativeResult(payload + b"-posted", self._book(metadata), str(uuid4()))

    @staticmethod
    def _book(metadata):
        return BookView(metadata["company_id"], "USD", 100,
                        (AccountView("a" * 32, metadata["company_id"], "USD", 100, "BANK"),))


class CompanyTaxoraTests(unittest.TestCase):
    def test_service_exports_from_current_company_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            package = service.export_taxora(
                path, package_id="12345678-1234-4234-8234-123456789abc",
                tax_year=2026, period=(date(2026, 1, 1), date(2026, 12, 31)),
                generated_at="2026-12-07T12:00:00+00:00")
            self.assertEqual(package["source"]["company_generation"], store.read().generation)
            self.assertEqual(package["source"]["book_payload_sha256"], store.read().payload_hash)

    def test_service_rejects_stale_taxora_export(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            service.create(path, name="Synthetic")
            package = service.export_taxora(
                path, package_id=str(uuid4()), tax_year=2026,
                period=(date(2026, 1, 1), date(2026, 12, 31)),
                generated_at="2026-12-07T12:00:00+00:00")
            self.assertEqual(service.validate_taxora_export(path, package), package)
            package["source"] = {**package["source"], "company_generation": 99}
            package["transfer_sha256"] = transfer_hash(package)
            with self.assertRaises(TransferError):
                service.validate_taxora_export(path, package)

    def test_cli_taxora_export_returns_json_envelope(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            service.create(path, name="Synthetic")
            output = io.StringIO()
            with patch("aera.cli._engine", return_value=Engine()), redirect_stdout(output):
                status = main(["taxora-export", str(path), "--package-id",
                               "12345678-1234-4234-8234-123456789abc", "--tax-year", "2026",
                               "--period-start", "2026-01-01", "--period-end", "2026-12-31",
                               "--generated-at", "2026-12-07T12:00:00+00:00"])
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(output.getvalue())["schema_version"], "aera-taxora/1.0-draft")

    def test_taxora_export_honors_company_scoped_view_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            permissions = UserPermissions("viewer", Role.VIEWER, ("other-company",))
            with self.assertRaises(PermissionDenied):
                service.export_taxora(path, package_id=str(uuid4()), tax_year=2026,
                                      period=(date(2026, 1, 1), date(2026, 12, 31)),
                                      generated_at="2026-12-07T12:00:00+00:00",
                                      permissions=permissions)

    def test_inspect_honors_company_scoped_view_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            service.create(path, name="Synthetic")
            permissions = UserPermissions("viewer", Role.VIEWER, ("other-company",))
            with self.assertRaises(PermissionDenied):
                service.inspect(path, permissions=permissions)

    def test_taxora_adjustment_preparation_honors_company_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            snapshot = store.read()
            value = {"proposal_id": str(uuid4()), "company_id": snapshot.metadata["company_id"],
                     "source_package_id": str(uuid4()), "source_book_sha256": snapshot.payload_hash,
                     "scope": "financial_book", "tax_year": 2026, "reason": "Synthetic",
                     "source_company_generation": 0,
                     "journal": {"command_id": str(uuid4()), "company_id": snapshot.metadata["company_id"],
                                 "posted_on": "2026-12-01", "currency": "USD",
                                 "description": "Synthetic", "kind": "journal",
                                 "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                            {"account_id": "a" * 32, "value": "-1.00", "memo": ""}]}}
            with self.assertRaises(PermissionDenied):
                service.prepare_taxora_adjustment(
                    path, value, permissions=UserPermissions("viewer", Role.VIEWER, ("other",)))

    def test_adjustment_import_checks_snapshot_before_preparing_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            snapshot = store.read()
            proposal = {"proposal_id": "12345678-1234-4234-8234-123456789abc",
                        "company_id": snapshot.metadata["company_id"],
                        "source_package_id": "12345678-1234-4234-8234-123456789abd",
                        "source_book_sha256": snapshot.payload_hash, "scope": "financial_book",
                        "tax_year": 2026, "reason": "Synthetic adjustment",
                        "source_company_generation": snapshot.generation,
                        "journal": {"command_id": "12345678-1234-4234-8234-123456789abe",
                                    "company_id": snapshot.metadata["company_id"],
                                    "posted_on": "2026-12-01", "currency": "USD",
                                    "description": "Synthetic adjustment", "kind": "journal",
                                    "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                               {"account_id": "b" * 32, "value": "-1.00", "memo": ""}]}}
            with self.assertRaises(RevisionConflict):
                service.prepare_taxora_adjustment(path, {**proposal, "source_book_sha256": "b" * 64})

    def test_approved_adjustment_uses_common_posting_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            snapshot = store.read()
            proposal = {"proposal_id": "12345678-1234-4234-8234-123456789abc",
                        "company_id": snapshot.metadata["company_id"],
                        "source_package_id": "12345678-1234-4234-8234-123456789abd",
                        "source_book_sha256": snapshot.payload_hash, "scope": "financial_book",
                        "tax_year": 2026, "reason": "Synthetic adjustment",
                        "source_company_generation": 0,
                        "journal": {"command_id": "12345678-1234-4234-8234-123456789abe",
                                    "company_id": snapshot.metadata["company_id"],
                                    "posted_on": "2026-12-01", "currency": "USD",
                                    "description": "Synthetic adjustment", "kind": "journal",
                                    "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                               {"account_id": "a" * 32, "value": "-1.00", "memo": ""}]}}
            receipt = service.post_taxora_adjustment(path, proposal, actor="reviewer", approved=True)
            self.assertEqual(receipt.generation, 1)

            retry = service.post_taxora_adjustment(path, proposal, actor="reviewer", approved=True)
            self.assertEqual(retry, receipt)

    def test_taxora_adjustment_honors_posting_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            snapshot = store.read()
            proposal = {"proposal_id": "12345678-1234-4234-8234-123456789abc",
                        "company_id": snapshot.metadata["company_id"],
                        "source_package_id": "12345678-1234-4234-8234-123456789abd",
                        "source_book_sha256": snapshot.payload_hash, "scope": "financial_book",
                        "tax_year": 2026, "reason": "Synthetic adjustment",
                        "source_company_generation": snapshot.generation,
                        "journal": {"command_id": "12345678-1234-4234-8234-123456789abe",
                                    "company_id": snapshot.metadata["company_id"],
                                    "posted_on": "2026-12-01", "currency": "USD",
                                    "description": "Synthetic adjustment", "kind": "journal",
                                    "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                               {"account_id": "a" * 32, "value": "-1.00", "memo": ""}]} }
            with self.assertRaises(PermissionDenied):
                service.post_taxora_adjustment(path, proposal, actor="viewer", approved=True,
                                               permissions=UserPermissions("viewer", Role.VIEWER))

    def test_direct_taxora_post_rejects_stale_source_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            snapshot = store.read()
            proposal = {"proposal_id": "12345678-1234-4234-8234-123456789abc",
                        "company_id": snapshot.metadata["company_id"],
                        "source_package_id": "12345678-1234-4234-8234-123456789abd",
                        "source_book_sha256": "b" * 64, "scope": "financial_book",
                        "tax_year": 2026, "reason": "Synthetic adjustment",
                        "source_company_generation": snapshot.generation,
                        "journal": {"command_id": "12345678-1234-4234-8234-123456789abe",
                                    "company_id": snapshot.metadata["company_id"],
                                    "posted_on": "2026-12-01", "currency": "USD",
                                    "description": "Synthetic adjustment", "kind": "journal",
                                    "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                               {"account_id": "a" * 32, "value": "-1.00", "memo": ""}]}}
            with self.assertRaises(RevisionConflict):
                service.post_taxora_adjustment(path, proposal, actor="reviewer", approved=True)

    def test_direct_taxora_post_rejects_other_company_proposal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            snapshot = store.read()
            proposal = {"proposal_id": str(uuid4()), "company_id": str(uuid4()),
                        "source_package_id": str(uuid4()), "source_book_sha256": snapshot.payload_hash,
                        "scope": "financial_book", "tax_year": 2026, "reason": "Synthetic",
                        "source_company_generation": snapshot.generation,
                        "journal": {"command_id": str(uuid4()), "company_id": str(uuid4()),
                                    "posted_on": "2026-12-01", "currency": "USD",
                                    "description": "Synthetic", "kind": "journal",
                                    "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                               {"account_id": "b" * 32, "value": "-1.00", "memo": ""}]}}
            with self.assertRaises(TaxoraContractError):
                service.post_taxora_adjustment(path, proposal, actor="reviewer", approved=True)

    def test_direct_taxora_post_rejects_tax_only_proposal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            snapshot = store.read()
            company = snapshot.metadata["company_id"]
            proposal = {"proposal_id": str(uuid4()), "company_id": company,
                        "source_package_id": str(uuid4()), "source_book_sha256": snapshot.payload_hash,
                        "scope": "tax_only", "tax_year": 2026, "reason": "Tax-only",
                        "source_company_generation": snapshot.generation,
                        "journal": {"command_id": str(uuid4()), "company_id": company,
                                    "posted_on": "2026-12-01", "currency": "USD",
                                    "description": "Tax-only", "kind": "journal",
                                    "splits": [{"account_id": "a" * 32, "value": "1.00", "memo": ""},
                                               {"account_id": "b" * 32, "value": "-1.00", "memo": ""}]}}
            with self.assertRaises(TaxoraContractError):
                service.post_taxora_adjustment(path, proposal, actor="reviewer", approved=True)

    def test_company_rename_updates_metadata_and_audit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Before")
            service.rename(path, "After", actor="admin", expected_generation=0)
            snapshot = store.read()
            self.assertEqual(snapshot.metadata["name"], "After")
            self.assertEqual(store.audit_events()[-1]["action"], "company.renamed")

    def test_cli_rename_returns_new_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            service.create(path, name="Before")
            output = io.StringIO()
            with patch("aera.cli._engine", return_value=Engine()), redirect_stdout(output):
                status = main(["rename", str(path), "After", "--expected-generation", "0", "--actor", "admin"])
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(output.getvalue())["generation"], 1)

    def test_viewer_cannot_rename_company_at_service_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            service.create(path, name="Before")
            with self.assertRaises(PermissionDenied):
                service.rename(path, "After", actor="viewer", expected_generation=0,
                               permissions=UserPermissions("viewer", Role.VIEWER))

    def test_scoped_accountant_cannot_mutate_another_company(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "company.aera"
            service = CompanyService(Engine())
            store = service.create(path, name="Synthetic")
            company_id = store.read().metadata["company_id"]
            scoped = UserPermissions("accountant", Role.ACCOUNTANT, ("other-company",))
            with self.assertRaises(PermissionDenied):
                service.rename(path, "After", actor="accountant", expected_generation=0,
                               permissions=scoped)


if __name__ == "__main__":
    unittest.main()
