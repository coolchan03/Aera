"""Web/Android inventory screen: posting accounts, method, post, reconcile and void. Synthetic only."""
import json
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aera import security
from aera.company import CompanyService
from aera.company_records import load_state
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.web import make_server
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

ROOT = Path(__file__).resolve().parents[1]


class WebInventoryTests(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-web-inventory-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "InventoryWeb.aera"
        self.service = CompanyService(ControlledLedgerEngine())
        self.service.create(self.path, name="Synthetic inventory web company")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        security.create_user(CompanyStore(self.path), "viewer", "synthetic-user-pass", role="user")
        self.start(ControlledLedgerEngine())
        self.token = self.login("admin", "synthetic-admin-pass")
        self.accounts = self._account_labels()

    def start(self, engine):
        self.server = make_server("127.0.0.1", 0, engine=engine)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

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

    def _account_labels(self):
        """Account ID -> label for the non-placeholder chart accounts used by the test roles."""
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
        labels = {"inventory": inv, "cogs": cogs, "adjustment": adj, "sales": sales, "payable": payable,
                  "receivable": receivable, "bank": bank}
        ids = {"inventory": inv_id, "cogs": cogs_id, "adjustment": adj_id, "sales": sales_id,
               "payable": pay_id, "receivable": rec_id, "bank": bank_id}
        return {"labels": labels, "ids": ids, "counts": {}}

    def screen(self, key, token=None):
        status, body = self.call("GET", f"/api/screen?path={self.path}&key={key}", token=token or self.token)
        self.assertEqual(status, 200, body)
        return body

    def act(self, key, action, values=None, tables=None, token=None):
        return self.call("POST", "/api/screen", {"path": str(self.path), "key": key, "action": action,
                                                 "values": values or {}, "tables": tables or {}},
                         token=token or self.token)

    def _save_accounts_and_method(self):
        values = {f"acct_{role}": label for role, label in self.accounts["labels"].items()}
        status, body = self.act("inventory", "accounts", values)
        self.assertEqual(status, 200, body)
        status, body = self.act("inventory", "method", {"method": "fifo"})
        self.assertEqual(status, 200, body)

    def _save_movements(self, rows):
        tables = {"items": [["W1", "Synthetic widget", "ea"]], "movements": rows}
        status, body = self.act("inventory", "save", tables=tables)
        self.assertEqual(status, 200, body)

    def test_inventory_screen_lists_posting_actions_and_validates_accounts(self):
        status, screens = self.call("GET", "/api/screens", token=self.token)
        keys = [s["key"] for s in screens]
        self.assertIn("inventory", keys)
        self.assertIn("itemized", keys)
        self.assertIn("statereturns", keys)
        data = self.screen("inventory")
        field_names = [f["name"] for f in data["fields"]]
        for role in ("inventory", "cogs", "sales", "adjustment", "payable", "receivable", "bank"):
            self.assertIn("acct_" + role, field_names)
        action_names = [a["name"] for a in data["actions"]]
        for name in ("save", "accounts", "method", "post", "void", "reconcile"):
            self.assertIn(name, action_names)
        status, body = self.act("inventory", "accounts", {"acct_inventory": "No such account"})
        self.assertEqual(status, 400, body)
        self.assertIn("inventory asset", body["error"].lower())
        # A signed-in user role may open the inventory screen; admin-only actions stay protected elsewhere.
        viewer = self.login("viewer", "synthetic-user-pass")
        data = self.screen("inventory", token=viewer)
        self.assertIn("Posting account: Inventory asset", [f["label"] for f in data["fields"]])

    def test_post_reconcile_void_flow_on_the_web_screen(self):
        self._save_accounts_and_method()
        self._save_movements([["M1", "W1", "2026-03-01", "purchase", "10", "4.00", ""],
                              ["M2", "W1", "2026-03-05", "sale", "2", "", ""]])
        ledger = next(t for t in self.screen("inventory")["tables"] if t["name"] == "ledger")
        self.assertEqual([r[0] for r in ledger["rows"]], ["M1", "M2"])

        status, body = self.act("inventory", "post", {"row": "M1", "unit_price": "", "settlement": ""})
        self.assertEqual(status, 200, body)
        self.assertIn("Posted M1", body["message"])
        status, body = self.act("inventory", "post", {"row": "M1", "unit_price": "", "settlement": ""})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1, "A posted movement must not post twice.")

        status, body = self.act("inventory", "post", {"row": "M2", "unit_price": "10.00", "settlement": ""})
        self.assertEqual(status, 200, body)
        self.assertIn("Posted M2", body["message"])
        postings = read_postings(CompanyStore(self.path))
        self.assertEqual(len(postings), 2)
        totals = {}
        for posting in postings:
            for account_id, value in posting["splits"]:
                totals[account_id] = totals.get(account_id, Decimal("0")) + Decimal(str(value))
        ids = self.accounts["ids"]
        self.assertEqual(totals.get(ids["inventory"]), Decimal("32.00"))   # 40.00 in, 8.00 out
        self.assertEqual(totals.get(ids["cogs"]), Decimal("8.00"))
        self.assertEqual(totals.get(ids["sales"]), Decimal("-20.00"))

        status, body = self.act("inventory", "reconcile")
        self.assertEqual(status, 200, body)
        self.assertTrue(body["message"].startswith("Ties out"), body)

        status, body = self.act("inventory", "void", {"row": "M2", "void_on": "2026-03-06",
                                                      "void_reason": "Synthetic return"})
        self.assertEqual(status, 200, body)
        self.assertIn("Voided M2", body["message"])
        posted = next(t for t in self.screen("inventory")["tables"] if t["name"] == "posted")
        row = next(r for r in posted["rows"] if r[0] == "M2")
        self.assertEqual(row[3], "voided native")
        self.assertEqual(row[8], "2026-03-06")
        self.assertEqual(row[10], "Synthetic return")
        status, body = self.act("inventory", "reconcile")
        self.assertEqual(status, 200, body)
        self.assertTrue(body["message"].startswith("Ties out"), body)
        status, body = self.act("inventory", "void", {"row": "M2", "void_on": "2026-03-07",
                                                      "void_reason": "Again"})
        self.assertEqual(status, 400, body)
        self.assertIn("already voided", body["error"])

    def test_post_without_engine_is_refused(self):
        self._save_accounts_and_method()
        self._save_movements([["M1", "W1", "2026-03-01", "purchase", "10", "4.00", ""]])
        self.start(None)
        token = self.login("admin", "synthetic-admin-pass")
        status, body = self.act("inventory", "post", {"row": "M1", "unit_price": "", "settlement": ""}, token=token)
        self.assertEqual(status, 503, body)
        self.assertIn("native engine", body["error"].lower())
        self.assertEqual(read_postings(CompanyStore(self.path)), [])


if __name__ == "__main__":
    unittest.main()
