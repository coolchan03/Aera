"""Native round trips for invoices, bills and their payments on the real GnuCash book.

Runs only with AERA_RUN_NATIVE=1 (scripts/run-native-gate.sh). Synthetic parties and amounts only.
"""
import os
from pathlib import Path
import tempfile
import unittest

from aera import arap_posting as ap
from aera import party_book
from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.storage import CompanyStore


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeArApTests(unittest.TestCase):
    def _company(self, folder):
        engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(folder) / "stage")
        service = CompanyService(engine)
        path = Path(folder) / "Arap synthetic.aera"
        service.create(path, name="Arap synthetic company")
        store = CompanyStore(path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic customer"})
        vendor = party_book.save_party(store, {"kind": "vendor", "name": "Synthetic vendor"})
        return engine, service, path, customer["id"], vendor["id"]

    def _transactions(self, engine, path):
        reopened = CompanyStore(path).read()
        return engine.inspect(reopened.native_payload, reopened.metadata).details

    def _by_id(self, details, txn_id):
        return next(t for t in details["transactions"] if t["id"] == txn_id)

    def test_invoice_and_payment_post_natively_once_each(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-arap-", dir=runtime) as folder:
            engine, service, path, customer, _ = self._company(folder)
            doc = party_book.create_document(CompanyStore(path), "AR", customer, "125.20", "2026-03-01")
            link = ap.post_document(service, path, doc, actor="synthetic-test")
            self.assertEqual(ap.post_document(service, path, doc, actor="synthetic-test"), link)
            details = self._transactions(engine, path)
            self.assertEqual(len(details["transactions"]), 1)
            txn = self._by_id(details, link.native_transaction_id)
            self.assertEqual(txn["posted_on"], "2026-03-01")
            self.assertEqual(len(txn["splits"]), 2)
            types = {a["id"]: a["type"] for a in details["accounts"]}
            self.assertEqual(sorted(types[s["account_id"]] for s in txn["splits"]), ["INCOME", "RECEIVABLE"])
            self.assertEqual(sorted(s["value"]["num"] * 100 // s["value"]["denom"] for s in txn["splits"]),
                             [-12520, 12520])
            pay = party_book.record_payment(CompanyStore(path), doc, "50.00", "2026-03-10")
            pay_link = ap.post_payment(service, path, doc, pay, actor="synthetic-test")
            ap.post_payment(service, path, doc, pay, actor="synthetic-test")
            details = self._transactions(engine, path)
            self.assertEqual(len(details["transactions"]), 2)
            paid = self._by_id(details, pay_link.native_transaction_id)
            self.assertEqual(sorted(types[s["account_id"]] for s in paid["splits"]), ["BANK", "RECEIVABLE"])
            rows = party_book.list_documents(CompanyStore(path), "AR")
            self.assertEqual(rows[0]["ledger"], f"posted native {link.native_transaction_id}")

    def test_bill_and_bill_payment_post_natively(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-arap-", dir=runtime) as folder:
            engine, service, path, _, vendor = self._company(folder)
            bill = party_book.create_document(CompanyStore(path), "AP", vendor, "40.00", "2026-03-02")
            link = ap.post_document(service, path, bill, actor="synthetic-test")
            pay = party_book.record_payment(CompanyStore(path), bill, "40.00", "2026-03-09")
            pay_link = ap.post_payment(service, path, bill, pay, actor="synthetic-test")
            details = self._transactions(engine, path)
            types = {a["id"]: a["type"] for a in details["accounts"]}
            bill_txn = self._by_id(details, link.native_transaction_id)
            self.assertEqual(sorted(types[s["account_id"]] for s in bill_txn["splits"]), ["EXPENSE", "PAYABLE"])
            paid = self._by_id(details, pay_link.native_transaction_id)
            self.assertEqual(sorted(types[s["account_id"]] for s in paid["splits"]), ["BANK", "PAYABLE"])
            self.assertEqual(len(details["transactions"]), 2)

    def test_credit_on_account_used_on_a_bill_paid_out_and_cancelled(self):
        from aera.ui import entry_service, party_credits, services
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-arap-", dir=runtime) as folder:
            engine, service, path, _, vendor = self._company(folder)
            workspace = services.open_company(path, service.engine)
            kinds = {str(kind).upper(): i for i, _n, kind in entry_service.accounts(workspace)}
            bill = party_book.create_document(CompanyStore(path), "AP", vendor, "40.00", "2026-03-02")
            ap.post_document(service, path, bill, actor="synthetic-test")
            credit = party_credits.record(workspace, vendor, "2026-03-03", "30.00", kinds["EXPENSE"])
            party_credits.use(workspace, credit, bill, "2026-03-04", "10.00")
            self.assertEqual(len(self._transactions(engine, path)["transactions"]), 2)  # using it posts nothing
            party_credits.pay_out(workspace, credit, kinds["BANK"], "2026-03-05")
            mistake = party_credits.record(workspace, vendor, "2026-03-06", "5.00", kinds["EXPENSE"])
            party_credits.cancel(workspace, mistake, "2026-03-07")
            details = self._transactions(engine, path)
            types, totals = {a["id"]: a["type"] for a in details["accounts"]}, {}
            for transaction in details["transactions"]:
                for split in transaction["splits"]:
                    kind = types[split["account_id"]]
                    totals[kind] = totals.get(kind, 0) + split["value"]["num"] * 100 // split["value"]["denom"]
            self.assertEqual(totals, {"PAYABLE": -3000, "EXPENSE": 1000, "BANK": 2000})

    def test_deposit_with_fee_and_excess_posts_natively_once(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        with tempfile.TemporaryDirectory(prefix="native-arap-", dir=runtime) as folder:
            engine, service, path, customer, _ = self._company(folder)
            inv = party_book.create_document(CompanyStore(path), "AR", customer, "125.20", "2026-03-01")
            ap.post_document(service, path, inv, actor="synthetic-test")
            # Gross 150.00, fee 3.00 (an expense). Invoice clears by gross 125.20; excess 24.80 held as a credit.
            result = party_book.record_deposit(CompanyStore(path), customer, "150.00", "3.00", "2026-04-02")
            deposit_id = result["deposit_id"]
            link = ap.post_deposit(service, path, deposit_id, actor="synthetic-test")
            self.assertEqual(ap.post_deposit(service, path, deposit_id, actor="synthetic-test"), link)
            details = self._transactions(engine, path)
            self.assertEqual(len(details["transactions"]), 2)
            types = {a["id"]: a["type"] for a in details["accounts"]}
            txn = self._by_id(details, link.native_transaction_id)
            self.assertEqual(txn["posted_on"], "2026-04-02")
            by_type = {types[s["account_id"]]: s["value"]["num"] * 100 // s["value"]["denom"]
                       for s in txn["splits"]}
            self.assertEqual(by_type, {"BANK": 14700, "EXPENSE": 300, "RECEIVABLE": -15000})
            self.assertEqual(sum(by_type.values()), 0)
            rows = party_book.list_documents(CompanyStore(path), "AR")
            self.assertEqual(rows[0]["balance"], "0.00")  # the invoice is cleared in the book by the gross
            self.assertEqual(rows[0]["status"], "paid")
            self.assertEqual(rows[0]["ledger"], f"posted native {ap.read_links(CompanyStore(path))[inv].native_transaction_id}")
            # The deposit's application to the invoice must not post again as a payment.
            with self.assertRaises(ap.ArapPostingError):
                ap.post_payment(service, path, inv, deposit_id, actor="synthetic-test")


if __name__ == "__main__":
    unittest.main()
