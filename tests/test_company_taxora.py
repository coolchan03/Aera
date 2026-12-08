import tempfile
import unittest
from contextlib import redirect_stdout
import io
import json
from unittest.mock import patch
from dataclasses import asdict
from datetime import date
from pathlib import Path

from aera.company import CompanyService
from aera.cli import main
from aera.engine import NativeResult
from aera.models import AccountView, BookView


class Engine:
    def create(self, profile, template):
        return NativeResult(b"synthetic", self._book(asdict(profile)))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self._book(metadata))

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


if __name__ == "__main__":
    unittest.main()
