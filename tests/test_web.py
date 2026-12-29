"""Web API tests: auth, roles, reads and writes against the controlled test engine. Synthetic only."""
import json
import tempfile
import threading
import unittest
from decimal import Decimal as D
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from aera import encryption, security
from aera.company import CompanyService
from aera.loans import LoanRecord
from aera.assets import Asset
from aera.storage import CompanyStore
from aera.web import make_server
from tests.test_company import WorkflowOnlyEngine


class WebApiTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-web-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Web.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.service.create(self.path, name="Synthetic web company")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        security.create_user(CompanyStore(self.path), "viewer", "synthetic-user-pass", role="user")
        self.start(WorkflowOnlyEngine())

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

    def login(self, username, password, path=None):
        status, data = self.call("POST", "/api/login", {"path": str(path or self.path), "username": username, "password": password})
        self.assertEqual(status, 200, data)
        return data["token"]

    def test_login_refuses_wrong_password_and_missing_token(self):
        status, data = self.call("POST", "/api/login", {"path": str(self.path), "username": "admin", "password": "bad-password"})
        self.assertEqual(status, 401)
        status, data = self.call("GET", "/api/dashboard?path=" + str(self.path))
        self.assertEqual(status, 401)
        with urlopen(self.base + "/") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"Aera Web", response.read())

    def test_user_role_cannot_edit_or_manage_users(self):
        token = self.login("viewer", "synthetic-user-pass")
        status, _ = self.call("GET", "/api/users?path=" + str(self.path), token=token)
        self.assertEqual(status, 403)
        status, data = self.call("POST", "/api/accounts", {"path": str(self.path), "action": "create",
                                                           "name": "Synthetic", "account_type": "EXPENSE",
                                                           "parent_id": "0" * 32}, token=token)
        self.assertEqual(status, 403)

    def test_admin_posts_journal_and_reads_it_back(self):
        token = self.login("admin", "synthetic-admin-pass")
        bank, income = "a" * 32, "b" * 32
        status, data = self.call("POST", "/api/postings", {
            "path": str(self.path), "posted_on": "2026-02-01", "description": "Synthetic sale",
            "splits": [{"account_id": bank, "value": "25.00"}, {"account_id": income, "value": "-25.00"}]},
            token=token)
        self.assertEqual(status, 201, data)
        status, data = self.call("GET", "/api/postings?path=" + str(self.path), token=token)
        self.assertEqual(status, 200)
        self.assertEqual(len(data["postings"]), 1)
        self.assertEqual(data["postings"][0]["description"], "Synthetic sale")
        command_id = data["postings"][0]["command_id"]
        status, report = self.call("GET", f"/api/reports?path={self.path}&kind=general_ledger&start=2026-01-01"
                                           f"&end=2026-12-31&account={'a' * 32}", token=token)
        self.assertEqual(status, 200, report)
        self.assertEqual(report["entries"][command_id]["split_ids"],
                         [f"{command_id}:0", f"{command_id}:1"])

    def test_assets_loans_and_taxora_round_trip(self):
        token = self.login("admin", "synthetic-admin-pass")
        status, data = self.call("POST", "/api/assets", {
            "path": str(self.path), "asset_id": "A1", "description": "Synthetic laptop",
            "acquisition_date": "2026-01-05", "placed_in_service": "2026-01-10", "cost": "1200.00",
            "depreciable": True, "depreciable_reason": "Equipment over one year", "business_use_pct": "100"},
            token=token)
        self.assertEqual(status, 201, data)
        status, data = self.call("POST", "/api/loans", {
            "path": str(self.path), "loan_id": "L1", "name": "Synthetic loan",
            "principal": "5000.00", "annual_rate": "0.05", "periods": 12}, token=token)
        self.assertEqual(status, 201, data)
        status, assets = self.call("GET", "/api/assets?path=" + str(self.path), token=token)
        self.assertEqual([a["asset_id"] for a in assets], ["A1"])
        status, loans = self.call("GET", "/api/loans?path=" + str(self.path), token=token)
        self.assertEqual([l["loan_id"] for l in loans], ["L1"])
        status, payload = self.call("GET", "/api/taxora?path=" + str(self.path), token=token)
        self.assertEqual(status, 200)
        self.assertEqual(payload["assets"][0]["asset_id"], "A1")

    def test_setup_creates_first_admin_only_when_no_users(self):
        other = Path(self.folder.name) / "Empty.aera"
        service = CompanyService(WorkflowOnlyEngine())
        service.create(other, name="Synthetic empty")
        status, data = self.call("POST", "/api/setup", {"path": str(other), "username": "founder", "password": "synthetic-founder-pass"})
        self.assertEqual(status, 201, data)
        status, data = self.call("POST", "/api/setup", {"path": str(other), "username": "again", "password": "synthetic-founder-pass"})
        self.assertEqual(status, 409)
        self.assertEqual(self.login("founder", "synthetic-founder-pass", other) is not None, True)

    def test_encrypted_company_login_unlocks_file(self):
        other = Path(self.folder.name) / "Locked.aera"
        service = CompanyService(WorkflowOnlyEngine())
        service.create(other, name="Synthetic locked", password="synthetic-company-pass")
        self.addCleanup(lambda: encryption.forget_key(other))
        security.create_user(CompanyStore(other), "admin", "synthetic-admin-pass", role="admin")
        encryption.forget_key(other)
        status, data = self.call("POST", "/api/login", {"path": str(other), "username": "admin",
                                                        "password": "synthetic-admin-pass",
                                                        "company_password": "synthetic-company-pass"})
        self.assertEqual(status, 200, data)
        self.assertIs(data["encrypted"], True)

    def test_attachments_parties_documents_benchmarks_and_ai(self):
        import base64
        token = self.login("admin", "synthetic-admin-pass")
        status, data = self.call("POST", "/api/postings", {
            "path": str(self.path), "posted_on": "2026-02-01", "description": "Synthetic sale",
            "splits": [{"account_id": "a" * 32, "value": "25.00"}, {"account_id": "b" * 32, "value": "-25.00"}]},
            token=token)
        self.assertEqual(status, 201, data)
        command_id = data["receipt"]["command_id"]
        status, record = self.call("POST", "/api/attachments", {
            "path": str(self.path), "transaction_id": command_id, "file_name": "receipt.txt",
            "data_b64": base64.b64encode(b"synthetic receipt").decode()}, token=token)
        self.assertEqual(status, 201, record)
        status, listing = self.call("GET", "/api/attachments?path=" + str(self.path), token=token)
        self.assertEqual(len(listing), 1)
        status, content = self.call("GET", "/api/attachments/content?path=" + str(self.path)
                                    + "&attachment_id=" + record["attachment_id"], token=token)
        self.assertEqual(base64.b64decode(content["data_b64"]), b"synthetic receipt")
        status, party = self.call("POST", "/api/parties", {
            "path": str(self.path), "kind": "customer", "name": "Synthetic customer"}, token=token)
        self.assertEqual(status, 201, party)
        status, doc = self.call("POST", "/api/documents", {
            "path": str(self.path), "kind": "AR", "party_id": party["id"], "amount": "10.00",
            "posted_on": "2026-02-02"}, token=token)
        self.assertEqual(status, 201, doc)
        status, docs = self.call("GET", "/api/documents?path=" + str(self.path), token=token)
        self.assertEqual(len(docs), 1)
        status, _ = self.call("POST", "/api/benchmarks", {
            "path": str(self.path), "metric": "net_income", "value": "100.00", "unit": "USD",
            "source": "Synthetic", "as_of": "2026-01-01", "limits": "Synthetic only"}, token=token)
        self.assertEqual(status, 201)
        status, benchmarks = self.call("GET", "/api/benchmarks?path=" + str(self.path), token=token)
        self.assertEqual(len(benchmarks), 1)
        status, answer = self.call("POST", "/api/ai/ask", {
            "path": str(self.path), "question": "How do I reconcile?"}, token=token)
        self.assertEqual(status, 200, answer)
        self.assertIn("Reconciliation", answer["answer"])
        self.assertFalse(answer["used_ai"])

    def test_backup_schedule_and_taxora_import(self):
        import shutil
        external = Path(self.folder.name).parent / ("aera-web-backup-" + uuid4().hex)
        external.mkdir()
        self.addCleanup(shutil.rmtree, external, True)
        token = self.login("admin", "synthetic-admin-pass")
        status, data = self.call("POST", "/api/backup/schedule", {
            "path": str(self.path), "external_folder": str(external), "keep": 2, "interval_days": 1}, token=token)
        self.assertEqual(status, 200, data)
        status, data = self.call("POST", "/api/backup/run", {"path": str(self.path), "force": True}, token=token)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ran"])
        status, backups = self.call("GET", "/api/backups?path=" + str(self.path), token=token)
        self.assertEqual(status, 200)
        self.assertEqual(len(backups), 1)
        from aera.taxora_import import book_sha256
        proposal = {
            "proposal_id": str(uuid4()), "company_id": CompanyStore(self.path).read().metadata["company_id"],
            "source_package_id": str(uuid4()), "source_book_sha256": book_sha256([], {}), "scope": "financial_book",
            "tax_year": 2026, "reason": "Synthetic adjustment", "source_company_generation": 0,
            "journal": {"command_id": str(uuid4()), "company_id": CompanyStore(self.path).read().metadata["company_id"],
                        "posted_on": "2026-12-31", "currency": "USD", "description": "Tax adjustment",
                        "kind": "journal", "splits": [
                            {"account_id": "a" * 32, "value": "25.00", "memo": "adj"},
                            {"account_id": "b" * 32, "value": "-25.00", "memo": "adj"}]},
        }
        status, data = self.call("POST", "/api/taxora/import", {
            "path": str(self.path), "proposals": [proposal], "approved": True}, token=token)
        self.assertEqual(status, 200, data)
        status, data = self.call("POST", "/api/taxora/import", {
            "path": str(self.path), "proposals": [proposal], "approved": False}, token=token)
        self.assertEqual(status, 400)
        status, postings = self.call("GET", "/api/postings?path=" + str(self.path), token=token)
        self.assertEqual(len(postings["postings"]), 1)

    def test_payroll_taxes_tasks_reports_and_banking(self):
        import base64
        token = self.login("admin", "synthetic-admin-pass")
        for route in ("/api/tasks", "/api/reconciliation", "/api/payroll/runs", "/api/payroll/roles"):
            status, data = self.call("GET", route + "?path=" + str(self.path), token=token)
            self.assertEqual(status, 200, (route, data))
        status, data = self.call("GET", "/api/taxes/estimate?path=" + str(self.path)
                                 + "&year=2026&wages=60000", token=token)
        self.assertEqual(status, 200, data)
        status, data = self.call("POST", "/api/payroll/approve", {
            "path": str(self.path), "run_id": "missing-run"}, token=token)
        self.assertEqual(status, 400)
        status, data = self.call("GET", "/api/reports?path=" + str(self.path), token=token)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["state"], "no data")
        csv = b"date,description,amount\n2026-01-05,Customer payment,25.00\n2026-01-06,Office supplies,-5.00\n"
        status, counts = self.call("POST", "/api/banking/import", {
            "path": str(self.path), "bank_account_id": "a" * 32, "filename": "bank.csv",
            "mapping": {"name": "Synthetic bank", "fields": {"date": "date", "amount": "amount", "payee": "description"}},
            "data_b64": base64.b64encode(csv).decode()}, token=token)
        self.assertEqual(status, 200, counts)
        self.assertEqual(counts["added"], 2)
        status, state = self.call("GET", "/api/banking?path=" + str(self.path), token=token)
        self.assertEqual(status, 200, state)
        self.assertEqual(len(state["book"]["lines"]), 2)
        provider_id = state["book"]["lines"][0]["provider_id"]
        status, data = self.call("POST", "/api/banking/post", {
            "path": str(self.path), "provider_id": provider_id}, token=token)
        self.assertEqual(status, 400)
        self.assertIn("unmatched", data["error"])
        status, data = self.call("POST", "/api/budgets", {
            "path": str(self.path), "name": "Operating", "reason": "Synthetic budget",
            "rows": [{"account": "a" * 32, "period": "2026-01", "amount": "100.00"}]}, token=token)
        self.assertEqual(status, 201, data)
        status, data = self.call("GET", "/api/budgets/variance?path=" + str(self.path) + "&name=Operating", token=token)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["name"], "Operating")

    def test_register_parties_documents_backups_and_new_company(self):
        import shutil
        external = Path(self.folder.name).parent / ("aera-web-ext-" + uuid4().hex)
        external.mkdir()
        self.addCleanup(shutil.rmtree, external, True)
        token = self.login("admin", "synthetic-admin-pass")
        status, data = self.call("POST", "/api/postings", {
            "path": str(self.path), "posted_on": "2026-02-01", "description": "Synthetic sale",
            "splits": [{"account_id": "a" * 32, "value": "25.00"}, {"account_id": "b" * 32, "value": "-25.00"}]}, token=token)
        self.assertEqual(status, 201, data)
        status, register = self.call("GET", "/api/register?path=" + str(self.path) + "&account_id=" + "a" * 32, token=token)
        self.assertEqual(status, 200, register)
        self.assertEqual(len(register["rows"]), 1)
        self.assertEqual(register["rows"][0]["balance"], "25.00")
        status, party = self.call("POST", "/api/parties", {
            "path": str(self.path), "kind": "customer", "name": "Synthetic customer"}, token=token)
        self.assertEqual(status, 201, party)
        status, edited = self.call("POST", "/api/parties", {
            "path": str(self.path), "party_id": party["id"], "kind": "customer", "name": "Synthetic customer two"}, token=token)
        self.assertEqual(status, 201, edited)
        self.assertEqual(edited["name"], "Synthetic customer two")
        status, doc = self.call("POST", "/api/documents", {
            "path": str(self.path), "kind": "AR", "party_id": party["id"], "amount": "100.00",
            "posted_on": "2026-02-02"}, token=token)
        self.assertEqual(status, 201, doc)
        doc_id = doc["id"] if isinstance(doc, dict) else doc
        status, payment = self.call("POST", "/api/documents/payment", {
            "path": str(self.path), "doc_id": doc_id, "amount": "40.00", "posted_on": "2026-02-03"}, token=token)
        self.assertEqual(status, 201, payment)
        status, deposit = self.call("POST", "/api/documents/deposit", {
            "path": str(self.path), "party_id": party["id"], "gross": "60.00", "merchant_fee": "2.00",
            "posted_on": "2026-02-04"}, token=token)
        self.assertEqual(status, 201, deposit)
        deposit_id = deposit["deposit_id"] if isinstance(deposit, dict) else deposit
        status, history = self.call("GET", "/api/parties/history?path=" + str(self.path)
                                    + "&party_id=" + party["id"], token=token)
        self.assertEqual(status, 200, history)
        self.assertEqual(len(history["documents"]), 1)
        self.assertEqual(len(history["payments"]), 1)
        self.assertEqual(len(history["deposits"]), 1)
        status, plan = self.call("POST", "/api/documents/deposit-correction/preview", {
            "path": str(self.path), "deposit_id": deposit_id}, token=token)
        self.assertEqual(status, 400, plan)
        status, data = self.call("GET", "/api/reports/export?path=" + str(self.path) + "&format=zip", token=token)
        self.assertEqual(status, 400)
        status, data = self.call("POST", "/api/accounts/import", {
            "path": str(self.path), "csv_text": ""}, token=token)
        self.assertEqual(status, 400)
        status, backup = self.call("POST", "/api/backup/create", {
            "path": str(self.path), "root": str(external)}, token=token)
        self.assertEqual(status, 201, backup)
        destination = Path(self.folder.name) / "Restored.aera"
        status, restored = self.call("POST", "/api/backup/restore", {
            "path": str(self.path), "folder": backup["folder"], "destination": str(destination)}, token=token)
        self.assertEqual(status, 201, restored)
        self.assertTrue(destination.is_file())
        status, again = self.call("POST", "/api/backup/restore", {
            "path": str(self.path), "folder": backup["folder"], "destination": str(destination)}, token=token)
        self.assertEqual(status, 400)
        status, demo = self.call("POST", "/api/demo", {"dir": str(Path(self.folder.name) / "demo-root")})
        self.assertEqual(status, 201, demo)
        self.assertTrue(Path(demo["path"]).is_file())
        status, created = self.call("POST", "/api/companies/create", {
            "dir": str(external), "name": "Synthetic New", "password": "synthetic-pass-1"})
        self.assertEqual(status, 201, created)
        self.assertTrue(Path(created["path"]).is_file())
        status, data = self.call("POST", "/api/banking/sync", {
            "path": str(self.path), "access_url": "", "bank_account_id": "a" * 32}, token=token)
        self.assertEqual(status, 400, data)

    def test_the_journal_can_ask_for_only_the_newest_entries(self):
        from aera.company_records import update_group
        entries = [{"command_id": f"c{i}", "posted_on": f"2026-01-{i:02d}", "description": f"Entry {i}",
                    "splits": [["a", "1.00"], ["b", "-1.00"]]} for i in (3, 1, 2)]
        update_group(CompanyStore(self.path), "postings", list, lambda _current: (entries, None))
        _status, body = self.call("GET", f"/api/postings?path={self.path}&limit=2", token=self.login("admin", "synthetic-admin-pass"))
        self.assertEqual([p["command_id"] for p in body["postings"]], ["c3", "c2"])
        self.assertEqual(body["total"], 3)

    def test_login_and_company_report_encryption_state_and_version(self):
        status, data = self.call("POST", "/api/login", {"path": str(self.path), "username": "admin",
                                                        "password": "synthetic-admin-pass"})
        self.assertEqual(status, 200, data)
        self.assertIs(data["encrypted"], False)
        status, company = self.call("GET", "/api/company?path=" + str(self.path), token=data["token"])
        self.assertEqual(status, 200, company)
        self.assertIs(company["encrypted"], False)
        self.assertTrue(company["version"])

    def test_login_notice_and_read_payloads_do_not_leak_server_paths(self):
        status, data = self.call("POST", "/api/login", {"path": str(self.path), "username": "admin",
                                                        "password": "synthetic-admin-pass"})
        self.assertEqual(status, 200, data)
        notice = data.get("notice", "")
        self.assertNotIn(self.folder.name, notice)
        self.assertNotIn("Aera backups", notice)
        self.assertNotIn(".runtime", notice)
        token = data["token"]
        for route in ("/api/home", "/api/dashboard", "/api/tasks"):
            with self.subTest(route=route):
                status, payload = self.call("GET", f"{route}?path={self.path}", token=token)
                self.assertEqual(status, 200, payload)
                text = json.dumps(payload)
                self.assertNotIn(self.folder.name, text)
                self.assertNotIn(str(self.path), text)

    def test_authenticated_dispatch_enforces_request_scope_for_domain_helpers(self):
        from unittest import mock

        seen = []

        def guarded_dashboard(workspace, as_of=None):
            seen.append(security.current_request(workspace.path))
            security.permit(workspace.path, "users")
            return {"as_of": "", "income": "0.00", "expenses": "0.00", "net_income": "0.00", "recent": []}

        with mock.patch("aera.web.read_dashboard", side_effect=guarded_dashboard):
            viewer = self.login("viewer", "synthetic-user-pass")
            status, data = self.call("GET", f"/api/dashboard?path={self.path}", token=viewer)
            self.assertEqual(status, 403, data)
            admin = self.login("admin", "synthetic-admin-pass")
            status, data = self.call("GET", f"/api/dashboard?path={self.path}", token=admin)
            self.assertEqual(status, 200, data)
        self.assertEqual([entry[1] for entry in seen], ["user", "admin"])

    def test_write_without_engine_is_refused(self):
        server = make_server("127.0.0.1", 0, engine=None, engine_error="synthetic no engine")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(method, route, body=None, token=None):
            request = Request(base + route, data=None if body is None else json.dumps(body).encode(), method=method)
            request.add_header("Content-Type", "application/json")
            if token:
                request.add_header("Authorization", "Bearer " + token)
            try:
                with urlopen(request) as response:
                    return response.status, json.loads(response.read().decode())
            except HTTPError as error:
                return error.code, json.loads(error.read().decode())

        status, data = call("POST", "/api/login", {"path": str(self.path), "username": "admin", "password": "synthetic-admin-pass"})
        token = data["token"]
        status, data = call("POST", "/api/postings", {"path": str(self.path), "posted_on": "2026-02-01",
                                                      "description": "x", "splits": []}, token=token)
        self.assertEqual(status, 503)
        self.assertIn("native engine", data["error"])


if __name__ == "__main__":
    unittest.main()


class WebAiApprovalTests(unittest.TestCase):
    setUp, start, call, login = WebApiTests.setUp, WebApiTests.start, WebApiTests.call, WebApiTests.login

    def test_ai_proposals_are_listed_and_need_an_explicit_approval(self):
        from aera.company_records import load_state
        from aera.ui import ai_actions, services
        token = self.login("admin", "synthetic-admin-pass")
        item = {"action": "add_customer_or_vendor", "params": {"kind": "vendor", "name": "Web AI"}}
        made = ai_actions.submit(services.open_company(self.path), [item], "test")[0]
        status, rows = self.call("GET", "/api/ai/proposals", token=token)
        self.assertEqual((status, rows[0]["status"]), (200, "pending"), rows)
        self.assertFalse(load_state(CompanyStore(self.path)).get("parties"))
        status, out = self.call("POST", "/api/ai/decide", {"id": made["id"], "approve": True}, token)
        self.assertEqual((status, out["status"]), (200, "done"), out)
        status, _ = self.call("POST", "/api/ai/decide", {"id": made["id"], "approve": True}, token)
        self.assertEqual(status, 400)
