"""Web/Android itemized invoice and bill screen: draft, edit, approve, post and inventory-linked lines."""
import json
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aera import inventory_posting, security
from aera.company import CompanyService
from aera.company_records import load_state
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.web import make_server
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

ROOT = Path(__file__).resolve().parents[1]


class WebItemizedTests(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-web-itemized-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "ItemizedWeb.aera"
        self.service = CompanyService(ControlledLedgerEngine())
        self.service.create(self.path, name="Synthetic itemized web company")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        security.create_user(CompanyStore(self.path), "viewer", "synthetic-user-pass", role="user")
        self.server = make_server("127.0.0.1", 0, engine=ControlledLedgerEngine())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.token = self.login("admin", "synthetic-admin-pass")
        self.customer = self._party("customer", "Synthetic Customer")
        self.vendor = self._party("vendor", "Synthetic Vendor")
        self.accounts = self._account_labels()
        self._save_inventory_setup()

    def call(self, method, route, body=None, token=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(self.base + route, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", "Bearer " + token)
        try:
            with urlopen(request) as response:
                text = response.read().decode("utf-8")
                return response.status, (json.loads(text) if text.startswith(("{", "[")) else text)
        except HTTPError as error:
            text = error.read().decode("utf-8")
            return error.code, (json.loads(text) if text.startswith(("{", "[")) else text)

    def login(self, username, password):
        status, data = self.call("POST", "/api/login", {"path": str(self.path), "username": username, "password": password})
        self.assertEqual(status, 200, data)
        return data["token"]

    def _party(self, kind, name):
        status, body = self.call("POST", "/api/parties", {"path": str(self.path), "kind": kind, "name": name},
                                 token=self.token)
        self.assertEqual(status, 201, body)
        return body

    def _account_labels(self):
        chart = [a for a in (load_state(CompanyStore(self.path)).get("chart") or {}).get("accounts", [])
                 if a.get("account_id") and not a.get("placeholder") and a.get("account_type") not in ("ROOT", "GROUP")]
        by_type = {}
        for account in chart:
            by_type.setdefault(account["account_type"], []).append(account)

        def pick(kind, index=0):
            choices = by_type.get(kind, [])
            if len(choices) <= index:
                self.skipTest(f"synthetic chart has no {kind} account")
            return choices[index]["account_id"], choices[index]["name"]

        inv_id, inv = pick("ASSET")
        cogs_id, cogs = pick("EXPENSE", 0)
        adj_id, adj = pick("EXPENSE", 1)
        sales_id, sales = pick("INCOME", 0)
        pay_id, payable = pick("PAYABLE")
        rec_id, receivable = pick("RECEIVABLE")
        bank_id, bank = pick("BANK")
        return {"labels": {"inventory": inv, "cogs": cogs, "adjustment": adj, "sales": sales, "payable": payable,
                           "receivable": receivable, "bank": bank},
                "ids": {"inventory": inv_id, "cogs": cogs_id, "sales": sales_id, "payable": pay_id,
                        "receivable": rec_id, "bank": bank_id}}

    def act(self, key, action, values=None, tables=None, token=None):
        return self.call("POST", "/api/screen", {"path": str(self.path), "key": key, "action": action,
                                                 "values": values or {}, "tables": tables or {}},
                         token=token or self.token)

    def _save_inventory_setup(self):
        values = {f"acct_{role}": label for role, label in self.accounts["labels"].items()}
        status, body = self.act("inventory", "accounts", values)
        self.assertEqual(status, 200, body)
        status, body = self.act("inventory", "method", {"method": "fifo"})
        self.assertEqual(status, 200, body)
        status, body = self.act("inventory", "save", tables={
            "items": [["W1", "Synthetic widget", "ea"]], "movements": []})
        self.assertEqual(status, 200, body)

    def values(self, **overrides):
        out = {"kind": "Invoice (AR)", "party": "Synthetic Customer", "document_number": "",
               "date": "2026-03-10", "due_date": "2026-03-31", "terms": "Net 30", "discount": "0.00",
               "tax_rate": "0", "tax_account": "", "memo": "Synthetic", "draft_id": "", "doc_id": "",
               "void_reason": "", "void_date": "2026-03-11"}
        out.update(overrides)
        return out

    def screen(self, key, token=None):
        status, body = self.call("GET", f"/api/screen?path={self.path}&key={key}", token=token or self.token)
        self.assertEqual(status, 200, body)
        return body

    def _save_draft(self, values, lines):
        return self.act("itemized", "save_draft", values, {"lines": lines})

    def test_itemized_screen_and_draft_edit_approve_post(self):
        data = self.screen("itemized")
        self.assertEqual([f["name"] for f in data["fields"]][:3], ["kind", "party", "document_number"])
        actions = {a["name"]: a for a in data["actions"]}
        for name in ("preview", "open_draft", "open_doc", "save_draft", "drop_draft", "approve", "void", "post"):
            self.assertIn(name, actions)
        self.assertTrue(actions["post"]["engine"])
        tables = {t["name"]: t for t in data["tables"]}
        self.assertIn(["W1", "Synthetic widget", "ea"], tables["items"]["rows"])
        self.assertIn("Sales", [row[0] for row in tables["accounts"]["rows"]])

        sales = self.accounts["labels"]["sales"]
        lines = [["Consulting", "2", "100.00", sales, "No", ""]]
        status, body = self.act("itemized", "preview", self.values(), {"lines": lines})
        self.assertEqual(status, 200, body)
        self.assertIn("total 200.00", body["message"])

        status, body = self._save_draft(self.values(), lines)
        self.assertEqual(status, 200, body)
        draft_id = body["values"]["draft_id"]
        self.assertTrue(draft_id.startswith("DRF-"))
        self.assertIn(draft_id, [r[0] for r in body["tables"]["drafts"]])

        status, body = self.act("itemized", "open_draft", {"row": draft_id})
        self.assertEqual(status, 200, body)
        values = body["values"]
        self.assertEqual((values["draft_id"], values["kind"]), (draft_id, "Invoice (AR)"))
        self.assertEqual(body["tables"]["lines"][0][:4], ["Consulting", "2", "100.00", sales])

        # Edit the saved draft: change the price and save it again under the same draft id.
        values["memo"] = "Edited memo"
        status, body = self._save_draft(values, [["Consulting", "2", "120.00", sales, "No", ""]])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["values"]["draft_id"], draft_id)

        status, body = self.act("itemized", "approve", values, {"lines": [["Consulting", "2", "120.00", sales, "No", ""]]})
        self.assertEqual(status, 200, body)
        doc_id = body["values"]["doc_id"]
        self.assertTrue(doc_id)
        self.assertEqual(body["values"]["draft_id"], "")
        self.assertNotIn(draft_id, [r[0] for r in body["tables"]["drafts"]])
        self.assertIn(doc_id, [r[0] for r in body["tables"]["docs"]])

        status, body = self.act("itemized", "post", {"row": doc_id})
        self.assertEqual(status, 200, body)
        self.assertIn(doc_id, body["message"])
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(len(postings), 1)
        splits = postings[0]["splits"]
        self.assertEqual(sum(Decimal(str(v)) for _a, v, *_rest in splits), Decimal("0.00"))
        totals = {}
        for account_id, value, *_rest in splits:
            totals[account_id] = totals.get(account_id, Decimal("0")) + Decimal(str(value))
        self.assertEqual(totals.get(self.accounts["ids"]["sales"]), Decimal("-240.00"))
        self.assertGreater(totals.get(self.accounts["ids"]["receivable"], Decimal("0")), Decimal("0"))

        status, body = self.act("itemized", "post", {"row": doc_id})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1, "A posted document must not post twice.")

        status, body = self.act("itemized", "open_doc", {"row": doc_id})
        self.assertEqual(status, 200, body)
        self.assertIn("cannot be edited", body["message"])

        # One more unposted document can be voided before posting.
        status, body = self._save_draft(self.values(memo="To void"), [["Setup", "1", "50.00", sales, "No", ""]])
        self.assertEqual(status, 200, body)
        draft_id = body["values"]["draft_id"]
        status, body = self.act("itemized", "approve", self.values(draft_id=draft_id),
                                {"lines": [["Setup", "1", "50.00", sales, "No", ""]]})
        self.assertEqual(status, 200, body)
        void_id = body["values"]["doc_id"]
        status, body = self.act("itemized", "void", {"row": void_id, "void_reason": "Synthetic mistake",
                                                     "void_date": "2026-03-12"})
        self.assertEqual(status, 200, body)
        self.assertIn("voided before posting", body["message"])
        self.assertNotIn(void_id, [r[0] for r in body["tables"]["docs"]])
        self.assertIn(void_id, [r[0] for r in body["tables"]["voided"]])
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1)

    def test_unknown_item_is_refused_and_item_linked_bill_and_invoice_post_to_inventory(self):
        lines = [["Widgets", "2", "5.00", self.accounts["labels"]["sales"], "No", "NOPE"]]
        status, body = self._save_draft(self.values(), lines)
        self.assertEqual(status, 400, body)
        self.assertIn("NOPE", body["error"])

        sales = self.accounts["labels"]["sales"]
        # Bill: two widgets at 5.00 each debit the inventory asset, not an expense.
        bill_lines = [["Widgets", "2", "5.00", self.accounts["labels"]["cogs"], "No", "W1"]]
        bill_values = self.values(kind="Bill (AP)", party="Synthetic Vendor", date="2026-03-01",
                                  due_date="2026-03-20")
        status, body = self._save_draft(bill_values, bill_lines)
        self.assertEqual(status, 200, body)
        draft_id = body["values"]["draft_id"]
        status, body = self.act("itemized", "approve", bill_values | {"draft_id": draft_id}, {"lines": bill_lines})
        self.assertEqual(status, 200, body)
        bill_id = body["values"]["doc_id"]
        status, body = self.act("itemized", "post", {"row": bill_id})
        self.assertEqual(status, 200, body)
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(len(postings), 1)
        totals = {}
        for account_id, value, *_rest in postings[0]["splits"]:
            totals[account_id] = totals.get(account_id, Decimal("0")) + Decimal(str(value))
        self.assertEqual(totals.get(self.accounts["ids"]["inventory"]), Decimal("10.00"))
        self.assertEqual(totals.get(self.accounts["ids"]["payable"]), Decimal("-10.00"))
        self.assertNotIn(self.accounts["ids"]["cogs"], totals)

        # Invoice: sell one widget for 50.00. COGS is 5.00 and inventory drops by 5.00 in the same entry.
        status, body = self._save_draft(self.values(date="2026-03-05"),
                                        [["Widget", "1", "50.00", sales, "No", "W1"]])
        self.assertEqual(status, 200, body)
        draft_id = body["values"]["draft_id"]
        invoice_lines = [["Widget", "1", "50.00", sales, "No", "W1"]]
        status, body = self.act("itemized", "approve", self.values(date="2026-03-05", draft_id=draft_id),
                                {"lines": invoice_lines})
        self.assertEqual(status, 200, body)
        doc_id = body["values"]["doc_id"]
        status, body = self.act("itemized", "post", {"row": doc_id})
        self.assertEqual(status, 200, body)
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(len(postings), 2)
        totals = {}
        for account_id, value, *_rest in postings[1]["splits"]:
            totals[account_id] = totals.get(account_id, Decimal("0")) + Decimal(str(value))
        self.assertEqual(totals.get(self.accounts["ids"]["inventory"]), Decimal("-5.00"))
        self.assertEqual(totals.get(self.accounts["ids"]["cogs"]), Decimal("5.00"))
        self.assertEqual(totals.get(self.accounts["ids"]["sales"]), Decimal("-50.00"))

        ledger = inventory_posting.item_ledger(CompanyStore(self.path))
        document_rows = [row for row in ledger if row.get("document_id")]
        self.assertEqual({row["document_id"] for row in document_rows}, {bill_id, doc_id})
        self.assertTrue(all(row["posted"] for row in document_rows))
        self.assertTrue(inventory_posting.reconcile(CompanyStore(self.path))["reconciled"])

        # An unauthenticated caller cannot use the screen; a signed-in user role can use records actions.
        self.assertEqual(self.call("POST", "/api/screen", {"path": str(self.path), "key": "itemized",
                                                           "action": "save_draft", "values": {}, "tables": {}})[0], 401)
        viewer = self.login("viewer", "synthetic-user-pass")
        status, body = self.act("itemized", "save_draft", self.values(memo="viewer draft"),
                                {"lines": [["Review", "1", "10.00", sales, "No", ""]]}, token=viewer)
        self.assertEqual(status, 200, body)


if __name__ == "__main__":
    unittest.main()
