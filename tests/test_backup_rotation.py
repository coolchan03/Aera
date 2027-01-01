"""One company's backup cleanup never removes another company's backups."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aera import backup, backup_schedule
from aera.storage import CompanyStore
from aera.ui import sample_company
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class Tests(unittest.TestCase):
    def test_shared_folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        shared = Path(tmp.name) / "usb"
        shared.mkdir()
        stores = []
        for name in ("Zeta", "Alpha"):
            folder = Path(tmp.name) / name
            folder.mkdir()
            store = CompanyStore(sample_company.create(folder / f"{name}.aera", ControlledLedgerEngine()).path)
            backup_schedule.save_schedule(store, shared, keep=2, interval_days=1)
            stores.append(store)
        start = datetime(2027, 1, 1, tzinfo=timezone.utc)
        for day in range(3):
            for store in stores:
                backup_schedule.run_due_backup(store, now=start + timedelta(days=day), force=True)
        kept = sorted(p.name.split("-")[0] for p in shared.iterdir())
        self.assertEqual(kept, ["Alpha", "Alpha", "Zeta", "Zeta"])


if __name__ == "__main__":
    unittest.main()
