"""Payroll account auto-create on a real GnuCash book. Gated by AERA_RUN_NATIVE like tests/test_native.py.
Uses synthetic data only; the company is the synthetic one created by this test."""
from pathlib import Path
import os
import tempfile
import unittest

from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.payroll_accounts import create_missing_accounts, read_mapping
from aera.payroll_roles import PAYROLL_ROLES
from aera.storage import CompanyStore


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativePayrollAccountsTests(unittest.TestCase):
    def test_auto_create_adds_one_native_account_per_role_and_is_idempotent(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-payacct-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            service = CompanyService(engine)
            path = Path(folder) / "Native payroll accounts.aera"
            service.create(path, name="Native payroll accounts synthetic company")

            first = create_missing_accounts(service, path, actor="synthetic-payroll")
            self.assertEqual(len(first), len(PAYROLL_ROLES))
            mapping = read_mapping(CompanyStore(path))["roles"]
            self.assertEqual(set(mapping), {role.key for role in PAYROLL_ROLES})

            saved = CompanyStore(path).read()
            native = engine.inspect(saved.native_payload, saved.metadata)
            native_ids = {a.account_id for a in native.book.accounts}
            for role_key, account_id in first:
                self.assertIn(account_id, native_ids, role_key)

            second = create_missing_accounts(service, path, actor="synthetic-payroll")
            self.assertEqual(second, [])
            after = engine.inspect(CompanyStore(path).read().native_payload, saved.metadata)
            self.assertEqual(len(after.book.accounts), len(native.book.accounts))
