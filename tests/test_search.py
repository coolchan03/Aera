"""Read-only search across saved company data (aera.search). Synthetic fixtures only."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from aera import attachment_store, inventory, party_book, purchases
from aera.company_records import load_state
from aera.postings import record_posting
from aera.records_store import encode_records
from aera.search import SearchError, search_company
from aera.storage import CompanyStore

BANK = "a" * 32
INCOME = "b" * 32
ACCOUNTS = [(BANK, "Synthetic Checking", "BANK"), (INCOME, "Synthetic Sales", "INCOME")]


def party_fields(kind, name, **overrides):
    fields = {"kind": kind, "name": name, "address": "1 Synthetic Way", "email": "info@example.test",
              "phone": "555-0100", "default_terms": "Net 30"}
    fields.update(overrides)
    return fields


class SearchStoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")

    def populate(self):
        customer = party_book.save_party(self.store, party_fields("customer", "Synthetic Acme Ltd"))
        vendor = party_book.save_party(self.store, party_fields("vendor", "Synthetic Supplier Co",
                                                               email="billing@supplier.test"))
        invoice = party_book.create_document(self.store, "AR", customer["id"], "100.00", "2026-01-15",
                                             lines=[("Synthetic consulting", "100.00")])
        payment = party_book.record_payment(self.store, invoice, "40.00", "2026-02-01")
        party_book.record_credit(self.store, invoice, "10.00", "2026-02-03")
        party_book.record_deposit(self.store, customer["id"], "20.00", "1.00", "2026-02-05")
        bill = party_book.create_document(self.store, "AP", vendor["id"], "75.00", "2026-01-20")
        po = purchases.create_po(self.store, {"vendor_id": vendor["id"], "date": "2026-01-10",
                                              "lines": [["Synthetic boxes", "25.00"]]})
        inventory.create_item(self.store, {"sku": "WIDGET-7", "name": "Synthetic widget", "kind": "product",
                                           "sale_account_id": INCOME, "purchase_account_id": BANK,
                                           "track_stock": True, "reorder_point": "0"})
        command = SimpleNamespace(command_id="tx-synthetic-1", posted_on="2026-02-10",
                                  description="Synthetic journal note",
                                  splits=[SimpleNamespace(account_id=BANK, value="15.00"),
                                          SimpleNamespace(account_id=INCOME, value="-15.00")])
        record_posting(self.store, command)
        self.store = CompanyStore(self.path)
        attachment_store.add_attachment(self.store, "tx-synthetic-1", "att-1", "synthetic-receipt.pdf",
                                        b"synthetic receipt")
        return {"customer": customer, "vendor": vendor, "invoice": invoice, "payment": payment,
                "bill": bill, "po": po}


class SearchTests(SearchStoreCase):
    def test_party_by_name_email_and_case(self):
        self.populate()
        rows = search_company(self.store, "ACME")
        party_rows = [r for r in rows if r["kind"] == "Party"]
        self.assertEqual(len(party_rows), 1)
        self.assertEqual(party_rows[0]["title"], "Synthetic Acme Ltd")
        self.assertIn("info@example.test", party_rows[0]["detail"])
        self.assertEqual(search_company(self.store, "billing@supplier.test")[0]["title"],
                         "Synthetic Supplier Co")
        self.assertEqual(search_company(self.store, "555-0100")[0]["title"], "Synthetic Acme Ltd")

    def test_invoice_payment_credit_and_bill(self):
        ids = self.populate()
        rows = search_company(self.store, ids["invoice"])
        kinds = {r["kind"] for r in rows}
        self.assertIn("Invoice", kinds)
        self.assertTrue(any(r["kind"] == "Invoice" and r["reference"] == ids["invoice"] for r in rows))
        bill_rows = search_company(self.store, ids["bill"])
        self.assertIn("Bill", {r["kind"] for r in bill_rows})
        payment_rows = search_company(self.store, ids["payment"])
        self.assertEqual(payment_rows[0]["kind"], "Payment")
        self.assertIn("40.00", payment_rows[0]["detail"])
        self.assertIn("Credit memo", {r["kind"] for r in search_company(self.store, "CM-")})
        deposit_rows = search_company(self.store, "DEP-")
        self.assertEqual([r["kind"] for r in deposit_rows], ["Deposit"])
        self.assertIn("Gross 20.00", deposit_rows[0]["detail"])
        self.assertFalse(any(r["kind"] == "Payment" and r["title"].startswith("DEP-")
                             for r in search_company(self.store, "DEP-")))

    def test_purchase_order_inventory_and_attachment(self):
        ids = self.populate()
        po_rows = search_company(self.store, ids["po"]["po_id"])
        self.assertEqual(po_rows[0]["kind"], "Purchase order")
        self.assertIn("Total 25.00", po_rows[0]["detail"])
        item_rows = search_company(self.store, "widget-7")
        self.assertEqual(item_rows[0]["kind"], "Inventory item")
        self.assertEqual(item_rows[0]["title"], "Synthetic widget")
        att_rows = search_company(self.store, "receipt.pdf")
        self.assertEqual(att_rows[0]["kind"], "Attachment")
        self.assertEqual(att_rows[0]["reference"], "att-1")

    def test_transaction_and_accounts(self):
        self.populate()
        rows = search_company(self.store, "journal note", accounts=ACCOUNTS)
        self.assertEqual(rows[0]["kind"], "Transaction")
        self.assertEqual(rows[0]["reference"], "tx-synthetic-1")
        self.assertEqual(rows[0]["date"], "2026-02-10")
        self.assertIn("Synthetic Checking 15.00", rows[0]["detail"])
        account_rows = [r for r in search_company(self.store, "checking", accounts=ACCOUNTS)
                        if r["kind"] == "Account"]
        self.assertEqual(len(account_rows), 1)
        self.assertEqual(account_rows[0]["reference"], BANK)
        self.assertEqual(account_rows[0]["title"], "Synthetic Checking")
        self.assertEqual(account_rows[0]["detail"], "BANK")
        self.assertIn("Transaction", {r["kind"] for r in search_company(self.store, "checking",
                                                                        accounts=ACCOUNTS)})

    def test_no_accounts_means_postings_show_ids_and_accounts_are_skipped(self):
        self.populate()
        rows = search_company(self.store, "journal note")
        self.assertEqual(rows[0]["kind"], "Transaction")
        self.assertNotIn("Synthetic Checking", rows[0]["detail"])
        self.assertEqual(search_company(self.store, "checking"), [])

    def test_query_refusals(self):
        for bad in ("", "   ", None, 12):
            with self.assertRaises(SearchError):
                search_company(self.store, bad)
        with self.assertRaises(SearchError):
            search_company(self.store, "x" * 101)
        self.assertEqual(search_company(self.store, "x" * 100), [])
        with self.assertRaises(SearchError):
            search_company(self.store, "acme", limit=0)
        with self.assertRaises(SearchError):
            search_company(self.store, "acme", limit=True)

    def test_limit_sorts_and_dedupes(self):
        self.populate()
        rows = search_company(self.store, "synthetic", limit=2)
        self.assertEqual(len(rows), 2)
        keys = [(r["kind"].casefold(), r["title"].casefold(), r["date"], r["reference"]) for r in rows]
        self.assertEqual(keys, sorted(keys))
        all_rows = search_company(self.store, "synthetic", limit=200)
        self.assertGreater(len(all_rows), 2)
        unique = {(r["kind"], r["reference"], r["title"], r["date"], r["detail"]) for r in all_rows}
        self.assertEqual(len(unique), len(all_rows))

    def test_missing_groups_return_nothing(self):
        self.assertEqual(search_company(self.store, "synthetic"), [])
        self.assertEqual(search_company(None, "synthetic"), [])

    def test_damaged_source_is_skipped_not_raised(self):
        self.populate()
        state = load_state(self.store)
        state["inventory"] = "not-a-list"
        state["parties"][0] = "damaged party"  # malformed party source
        self.store.save_records(encode_records(state))
        self.assertEqual(search_company(self.store, "widget"), [])
        rows = search_company(self.store, "tx-synthetic", accounts=ACCOUNTS)
        self.assertIn("Transaction", {r["kind"] for r in rows})
        self.assertEqual(search_company(self.store, "Acme"), [])
        rows = search_company(self.store, "DEP-")
        self.assertEqual([r["kind"] for r in rows], ["Deposit"])

    def test_search_never_writes(self):
        self.populate()
        before = self.path.read_bytes()
        search_company(self.store, "synthetic", accounts=ACCOUNTS, limit=200)
        self.assertEqual(self.path.read_bytes(), before)

    def test_garbage_file_returns_nothing(self):
        self.path.write_bytes(b"not a company file")
        self.assertEqual(search_company(CompanyStore(self.path), "synthetic"), [])


if __name__ == "__main__":
    unittest.main()
