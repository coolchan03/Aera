"""The web page's script parses, and the new list and banking routes behave."""
import base64
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aera import security
from aera.storage import CompanyStore
from aera.ui.sample_company import create
from aera.web import INDEX_HTML
from tests.test_chart_accounts_controlled import ControlledLedgerEngine
from tests.test_web import WebApiTests


class PageScriptTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is needed to check the page's JavaScript")
    def test_the_page_script_parses(self):
        script = "\n".join(re.findall(r"<script>(.*?)</script>", INDEX_HTML, re.S))
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "page.js"
            page.write_text(script, encoding="utf-8")
            out = subprocess.run(["node", "--check", str(page)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr[:500])


class ListAndBankingRouteTests(unittest.TestCase):
    start, call, login = WebApiTests.start, WebApiTests.call, WebApiTests.login

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = ControlledLedgerEngine()
        self.path = Path(folder.name) / "Web.aera"
        create(self.path, engine)
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        security.create_user(CompanyStore(self.path), "viewer", "synthetic-user-pass", role="user")
        self.start(engine)
        self.token = self.login("admin", "synthetic-admin-pass")
        self.query = "?path=" + str(self.path)

    def get(self, route, extra=""):
        status, body = self.call("GET", route + self.query + extra, token=self.token)
        self.assertEqual(status, 200, body)
        return body

    def post(self, route, expect=200, **body):
        status, got = self.call("POST", route, dict(body, path=str(self.path)), token=self.token)
        self.assertEqual(status, expect, got)
        return got

    def account(self, name):
        return next(i for i, n in self.get("/api/accounts")["names"].items() if n == name)

    def test_inactive_account_is_not_offered_and_is_refused(self):
        cash, bank = self.account("Cash on hand"), self.account("Operating bank")
        self.post("/api/accounts", action="deactivate", account_id=cash)
        self.assertNotIn(cash, [c["id"] for c in self.get("/api/accounts")["choices"]])
        status, body = self.call("POST", "/api/postings", {
            "path": str(self.path), "posted_on": "2026-12-01", "description": "Synthetic", "currency": "USD",
            "splits": [{"account_id": cash, "value": "1.00"}, {"account_id": bank, "value": "-1.00"}]}, token=self.token)
        self.assertEqual(status, 400, body)
        self.assertIn("inactive", str(body))

    def test_bank_line_is_added_in_one_step(self):
        before = self.get("/api/home")["to_review"]
        line = next(x for x in self.get("/api/banking")["book"]["lines"] if x["status"] == "unmatched")
        self.post("/api/banking/add", provider_id=line["provider_id"], account_id=self.account("Sales"))
        self.assertEqual(self.get("/api/home")["to_review"], before - 1)

    def test_bank_line_cannot_use_an_inactive_account(self):
        cash = self.account("Cash on hand")
        lines = [x for x in self.get("/api/banking")["book"]["lines"] if x["status"] == "unmatched"]
        self.post("/api/banking/categorise", provider_id=lines[0]["provider_id"], account_id=cash)
        self.post("/api/accounts", action="deactivate", account_id=cash)
        self.post("/api/banking/categorise", expect=400, provider_id=lines[1]["provider_id"], account_id=cash)
        self.post("/api/banking/post", expect=400, provider_id=lines[0]["provider_id"])

    def test_pay_run_is_previewed_then_saved_from_saved_employees(self):
        key = "&key=newpayrun"
        table = self.get("/api/screen", key)["tables"][0]
        self.assertTrue(table["rows"])
        ask = {"key": "newpayrun", "values": {"run_id": "WEB-1", "date": "2026-12-18"}, "tables": {"pay": table["rows"]}}
        before = len(self.get("/api/payroll/runs"))
        shown = self.post("/api/screen", action="preview", **ask)["results"]["rows"]
        self.assertEqual(len(shown), len(table["rows"]))
        self.assertEqual(len(self.get("/api/payroll/runs")), before)
        self.post("/api/screen", action="create", **ask)
        run = next(r for r in self.get("/api/payroll/runs") if r["run_id"] == "WEB-1")
        self.assertEqual((run["status"], run["preparer"]), ("draft", "admin"))
        self.post("/api/screen", expect=400, action="create", **ask)  # the same ID again
        ask["tables"] = {"pay": [["nobody", "X"]]}
        self.post("/api/screen", expect=400, action="preview", **ask)

    def test_card_file_advice_warns_about_reversed_signs(self):
        data = b"Date,Description,Amount\n2026-12-01,Fuel,40.00\n2026-12-02,Paper,12.50\n2026-12-03,Lunch,9.00\n"
        got = self.post("/api/banking/advice", filename="card.csv", bank_account_id=self.account("Credit card"),
                        data_b64=base64.b64encode(data).decode(),
                        mapping={"name": "bank-file", "fields": {"date": "Date", "amount": "Amount", "payee": "Description"}})
        self.assertTrue(got["reversed"])

    def party(self, kind, name):
        return self.post("/api/parties", expect=201, kind=kind, name=name)["id"]

    def test_merging_customers_moves_documents_and_refuses_a_vendor(self):
        old, kept, vendor = self.party("customer", "Old"), self.party("customer", "Kept"), self.party("vendor", "Supplier")
        doc = self.post("/api/documents", expect=201, kind="AR", party_id=old, amount="50.00", posted_on="2026-12-01")["id"]
        self.post("/api/parties/merge", expect=400, party_id=old, target_id=vendor)
        self.post("/api/parties/merge", party_id=old, target_id=kept)
        self.assertNotIn(old, [p["id"] for p in self.get("/api/parties")])
        self.assertEqual(next(d for d in self.get("/api/documents") if d["id"] == doc)["party_id"], kept)

    def test_an_account_moves_to_another_group(self):
        cash = self.account("Cash on hand")
        groups = {g["name"]: g["id"] for g in self.get("/api/accounts")["groups"]}
        self.post("/api/accounts", action="edit", account_id=cash, name="Cash on hand", code="", parent_id=groups["(top level)"])
        chart = self.get("/api/accounts")["chart"]
        self.assertEqual(next(a for a in chart["accounts"] if a["account_id"] == cash)["parent_id"], groups["(top level)"])

    def test_user_role_cannot_merge_or_deactivate_accounts(self):
        user = self.login("viewer", "synthetic-user-pass")
        for body in ({"action": "merge", "account_id": "a", "target_id": "b"},
                     {"action": "deactivate", "account_id": "a"}):
            status, _ = self.call("POST", "/api/accounts", dict(body, path=str(self.path)), token=user)
            self.assertEqual(status, 403, body)
