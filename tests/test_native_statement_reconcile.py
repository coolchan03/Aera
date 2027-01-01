"""Reconciling a paper statement on the real GnuCash book. Runs only with AERA_RUN_NATIVE=1. Synthetic data only."""
import os
from pathlib import Path
import tempfile
import unittest
from decimal import Decimal as D

from aera.engine import GnuCashEngine
from aera.ui import entry_service, services
from aera.ui.statement_reconcile_sheet import StatementReconcileSheet


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeStatementTests(unittest.TestCase):
    def test_finish_marks_the_ticked_splits_and_undo_clears_them(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-statement-", dir=runtime) as folder:
            engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
            workspace = services.create_company(Path(folder) / "Statement synthetic.aera", "Synthetic Co", engine)
            accounts = entry_service.accounts(workspace)
            bank, name = next((i, n) for i, n, kind in accounts if kind == "BANK")
            income = next(i for i, _n, kind in accounts if kind == "INCOME")
            for day, text, amount in (("2026-01-02", "Opening", "1000.00"), ("2026-01-30", "Late", "25.00")):
                entry_service.post_command(workspace, entry_service.new_split_command(
                    workspace, day, text, [(bank, D(amount), ""), (income, -D(amount), "")]))

            def marks():
                details = workspace.service.inspect(workspace.path)[1].details
                return {t["description"]: (s["reconcile"], s["reconciled_at"][:10] if s["reconcile"] == "y" else "")
                        for t in details["transactions"] for s in t["splits"] if s["account_id"] == bank}

            sheet = StatementReconcileSheet(workspace)
            data = {"statement": [[name, "2026-01-31", "1000.00"]], "items": []}
            data.update(sheet.from_books(data))
            data["items"][0][4] = "yes"
            sheet.finish(data)
            self.assertEqual(marks(), {"Opening": ("y", "2026-01-31"), "Late": ("n", "")})
            sheet.undo(data)
            self.assertEqual(marks(), {"Opening": ("n", ""), "Late": ("n", "")})


if __name__ == "__main__":
    unittest.main()
