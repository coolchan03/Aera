"""Native round trip: a legacy net-basis deposit is reversed on the real GnuCash book and re-recorded gross.

Runs only with AERA_RUN_NATIVE=1 (scripts/run-native-gate.sh). Synthetic parties and amounts only. The old
deposit's journal is a synthetic stand-in posted through the same command service; it is not a copy of any
saved company data.
"""
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import os
import tempfile
import unittest
from uuid import uuid4

from aera import arap_posting as ap
from aera import deposit_correction as dc
from aera import party_book
from aera.ar_ap import ReceivablesBook
from aera.company import CompanyService, _decimal_text
from aera.company_records import load_state, update_group
from aera.engine import GnuCashEngine
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeDepositCorrectionTests(unittest.TestCase):
    def _company(self, folder):
        engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
        service = CompanyService(engine)
        path = Path(folder) / "Deposit correction synthetic.aera"
        service.create(path, name="Deposit correction synthetic company")
        store = CompanyStore(path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic customer"})
        return engine, service, path, store, customer["id"]

    def _balances(self, engine, path):
        reopened = CompanyStore(path).read()
        details = engine.inspect(reopened.native_payload, reopened.metadata).details
        totals = defaultdict(Decimal)
        for txn in details["transactions"]:
            for split in txn["splits"]:
                totals[split["account_id"]] += Decimal(_decimal_text(split["value"]))
        return totals, details

    def _roles(self, service, path):
        snapshot, native = service.inspect(path)
        chart = load_state(CompanyStore(path))["chart"]["accounts"]
        details = {a["account_id"]: a for a in chart}
        return snapshot, ap.choose_roles(native.book.accounts, ap.ROLES, details, fee=True)  # as a deposit posts

    def test_old_net_deposit_is_reversed_and_gross_deposit_matches_the_gross_basis(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-deposit-correct-", dir=runtime) as folder:
            engine, service, path, store, customer = self._company(folder)
            inv = party_book.create_document(store, "AR", customer, "125.20", "2026-03-01")
            ap.post_document(service, path, inv, actor="synthetic-test")

            # Old net-basis deposit: saved as the legacy book had it (applied net 122.20, gross 150.00, fee 3.00).
            legacy = ReceivablesBook.from_dict({
                "documents": [{"id": inv, "kind": "AR", "party": customer, "posted_on": "2026-03-01",
                               "total": "125.20", "payments": [["DEP-OLD", "122.20", "2026-04-02"]],
                               "credits": [], "refunds": []}],
                "fees": [{"deposit_id": "DEP-OLD", "party": customer, "fee": "3.00", "on": "2026-04-02",
                          "gross": "150.00", "unapplied": "24.80"}]})
            update_group(store, "receivables", ReceivablesBook, lambda b: (legacy, None))

            # Synthetic stand-in for the old native journal: Dr bank 147.00, Dr expense 3.00, Cr AR 150.00.
            snapshot, accounts = self._roles(service, path)
            old_command = PostingCommand(str(uuid4()), snapshot.metadata["company_id"], "2026-04-02", "USD",
                                         "Deposit DEP-OLD", (
                                             SplitInput(accounts["bank"], "147.00"),
                                             SplitInput(accounts["expense"], "3.00"),
                                             SplitInput(accounts["receivable"], "-150.00")), kind="document")
            old_receipt = service.post(path, old_command, expected_generation=snapshot.generation,
                                       actor="synthetic-test", approved=True)
            ap._save_link(store, ap.Link("deposit:DEP-OLD", "deposit", "", "DEP-OLD", old_command.command_id,
                                         old_receipt.native_transaction_id, "2026-04-02"))

            command_id = str(uuid4())
            row = dc.correct_legacy_deposit(path, "DEP-OLD", command_id, "entered net", True, service=service)
            self.assertTrue(row["native_reversal_transaction_id"])
            self.assertTrue(row["new_deposit_ledger"].startswith("posted native "), row["new_deposit_ledger"])

            balances, details = self._balances(engine, path)
            # Gross basis: invoice 125.20 debited to AR and credited to income; the gross deposit of 150.00
            # credited to AR, with 3.00 fee expensed and 147.00 to bank. AR keeps the 24.80 customer credit.
            self.assertEqual(balances[accounts["bank"]], Decimal("147.00"))
            self.assertEqual(balances[accounts["expense"]], Decimal("3.00"))
            self.assertEqual(balances[accounts["receivable"]], Decimal("-24.80"))
            self.assertEqual(sum(balances.values()), Decimal("0"))  # every journal balances
            count = len(details["transactions"])

            # Retry with the same command ID adds no native transaction.
            again = dc.correct_legacy_deposit(path, "DEP-OLD", command_id, "entered net", True, service=service)
            self.assertEqual(again["replaced_by_deposit_id"], row["replaced_by_deposit_id"])
            balances_again, details_again = self._balances(engine, path)
            self.assertEqual(len(details_again["transactions"]), count)
            self.assertEqual(balances_again, balances)

            # The saved legacy deposit row is unchanged and the record links old and new.
            saved = load_state(CompanyStore(path))
            old_row = next(f for f in saved["receivables"].to_dict()["fees"] if f["deposit_id"] == "DEP-OLD")
            self.assertEqual(old_row, next(f for f in legacy.to_dict()["fees"] if f["deposit_id"] == "DEP-OLD"))
            self.assertEqual(saved[dc.GROUP][0]["replaces_deposit_id"], "DEP-OLD")


if __name__ == "__main__":
    unittest.main()
