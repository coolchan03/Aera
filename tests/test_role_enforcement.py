"""Role enforcement across shared services, the web API, MCP and the audit log. Synthetic data only.

Checks that a caller-supplied actor, role or override flag never bypasses the role matrix, that a refused
request writes nothing, and that an authorised override lands in the hash-chained audit entry with its
role and override flags.
"""
import http.client
import json
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from aera import audit_log, mcp_server, security
from aera.arap_posting import Link, _save_link
from aera.assets import Asset
from aera.company import CompanyService
from aera.company_records import load_state
from aera.models import SplitInput
from aera.storage import CompanyStore
from aera.ui import ai_actions, entry_service, services
from aera.web import make_server
from tests.test_chart_accounts_controlled import ControlledLedgerEngine
from tests.test_company import WorkflowOnlyEngine
from tests.test_linked_document_edits import (BANK, INCOME, INVOICE_TXN, OTHER_TXN, FakeLedger,
                                             _transaction)

PASSWORD = "synthetic-role-pass"
REASON = "Synthetic correction"


def linked_company(folder, engine=None):
    """A synthetic company with one invoice posting and one unlinked posting."""
    path = Path(folder) / "Linked.aera"
    engine = engine or FakeLedger([
        _transaction(INVOICE_TXN, "2026-03-02", "Synthetic invoice INV-1", 1000),
        _transaction(OTHER_TXN, "2026-03-03", "Synthetic plain receipt", 500)])
    service = CompanyService(engine)
    service.create(path, name="Synthetic linked documents")
    store = CompanyStore(path)
    _save_link(store, Link("INV-1", "AR", "INV-1", "", str(uuid4()), INVOICE_TXN, "2026-03-02"))
    return path, engine, service, store


class PermissionHelperTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Perm.aera"
        CompanyService(WorkflowOnlyEngine()).create(self.path, name="Synthetic permissions")
        self.addCleanup(security.sign_out_all)

    def test_role_matrix_override_is_admin_only_and_user_cannot_edit(self):
        security.check_permission(self.path, "edit", role="manager")
        security.check_permission(self.path, "override", role="admin")
        for action in ("edit", "delete", "accounts", "reconcile", "payroll", "backup", "users", "override"):
            with self.subTest(action=action), self.assertRaises(security.AccessDenied):
                security.check_permission(self.path, action, role="user")
        for action in ("users", "override"):
            with self.subTest(action=action), self.assertRaises(security.AccessDenied):
                security.check_permission(self.path, action, role="manager")
        with self.assertRaises(security.AccessDenied):
            security.check_permission(self.path, "post", role="unknown")
        # Owner mode (no users signed in, no web role) is still allowed at this layer.
        self.assertTrue(security.check_permission(self.path, "override"))

    def test_resolve_actor_uses_the_session_and_never_a_spoofed_name_or_role(self):
        security.sign_in(self.path, {"username": "manager1", "role": "manager"})
        self.assertEqual(security.current_user(self.path), ("manager1", "manager"))
        self.assertEqual(security.resolve_actor(self.path, "edit", "spoofed-admin"), "manager1")
        with self.assertRaises(security.AccessDenied):
            security.resolve_actor(self.path, "override", "admin")
        # A caller-supplied admin role cannot bypass a signed-in manager session either.
        with self.assertRaises(security.AccessDenied):
            security.resolve_actor(self.path, "override", "admin", role="admin")
        with self.assertRaises(security.AccessDenied):
            security.resolve_actor(self.path, "edit", "manager1", role="user")

    def test_api_role_requires_an_explicit_actor(self):
        other = self.path.parent / "Other.aera"
        self.assertEqual(security.resolve_actor(other, "override", "api-admin", role="admin"), "api-admin")
        for actor in ("", "   ", None, "x" * 201):
            with self.subTest(actor=actor), self.assertRaises(security.AccessDenied):
                security.resolve_actor(other, "override", actor, role="admin")
        with self.assertRaises(security.AccessDenied):
            security.resolve_actor(other, "override", "api-manager", role="manager")

    def test_effective_role_prefers_the_session(self):
        self.assertIsNone(security.effective_role(self.path))
        self.assertEqual(security.effective_role(self.path, role="manager"), "manager")
        security.sign_in(self.path, {"username": "admin1", "role": "admin"})
        self.assertEqual(security.effective_role(self.path, role="manager"), "admin")


class AuditAuthorizationTests(unittest.TestCase):
    def fields(self, **extra):
        base = {"actor": "synthetic-user", "command_id": str(uuid4()), "action": "edit",
                "transaction_id": "ab" * 16,
                "before": {"posted_on": "2026-03-02", "description": "Before",
                           "splits": [{"account_id": "cd" * 16, "value": "10.00", "memo": ""}]},
                "after": {"posted_on": "2026-03-02", "description": "After",
                          "splits": [{"account_id": "cd" * 16, "value": "10.00", "memo": ""}]},
                "reason": REASON, "reconciled_touched": False}
        base.update(extra)
        return base

    def test_optional_authorization_round_trips_and_verifies(self):
        authorization = {"role": "admin", "override_reconciled": False, "override_linked_documents": True}
        text, entry = audit_log.append_entry(None, self.fields(authorization=authorization))
        self.assertEqual(entry["authorization"], authorization)
        verified = audit_log.verify_chain(audit_log.entries_of(text))
        self.assertEqual(verified[0]["authorization"], authorization)
        # Entries without the optional field keep exactly the original fields.
        _text, plain = audit_log.append_entry(None, self.fields())
        self.assertNotIn("authorization", plain)

    def test_malformed_authorization_is_refused(self):
        bad = ({"role": "admin"}, {"role": 1, "override_reconciled": False, "override_linked_documents": False},
               {"role": "admin", "override_reconciled": "yes", "override_linked_documents": False},
               {"role": "admin", "override_reconciled": False, "override_linked_documents": 1}, "admin", [])
        for value in bad:
            with self.subTest(value=value), self.assertRaises(audit_log.AuditError):
                audit_log.append_entry(None, self.fields(authorization=value))


class SharedServiceRoleTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(security.sign_out_all)
        self.path = Path(self.folder.name) / "Services.aera"
        self.ws = services.create_company(self.path, "Synthetic services", ControlledLedgerEngine())
        store = CompanyStore(self.path)
        for name, role in (("admin", "admin"), ("manager", "manager"), ("clerk", "user")):
            security.create_user(store, name, PASSWORD, role=role)

    def sign_in(self, name, role):
        security.sign_in(self.path, {"username": name, "role": role})

    def asset(self, identity="A1"):
        return Asset(identity, "Synthetic laptop", "2026-01-05", "2026-01-10", Decimal("1200.00"), True,
                     "Equipment over one year", Decimal("100"))

    def test_signed_in_user_role_may_save_records_and_export_but_not_admin_actions(self):
        self.sign_in("clerk", "user")
        party = services.save_party(self.ws, {"kind": "customer", "name": "Synthetic Customer"})
        self.assertEqual(party["name"], "Synthetic Customer")
        services.save_asset(self.ws, self.asset())
        self.assertEqual([a.asset_id for a in services.list_assets(self.ws)], ["A1"])
        # A user role may post journals through the shared posting path; then export the report.
        rows = entry_service.accounts(self.ws)
        bank = next(i for i, _n, kind in rows if kind == "BANK")
        income = next(i for i, _n, kind in rows if kind == "INCOME")
        company_id = CompanyStore(self.path).read().metadata["company_id"]
        command = entry_service.new_split_command(self.ws, "2026-02-01", "Synthetic sale",
                                                  [(bank, "25.00", ""), (income, "-25.00", "")])
        entry_service.post_command(self.ws, command)
        exported = services.report_export(self.ws, "profit_and_loss", "2026-01-01", "2026-12-31")
        self.assertTrue(exported["filename"].endswith(".csv"))
        self.assertEqual(load_state(CompanyStore(self.path))["postings"][0]["description"], "Synthetic sale")
        self.assertEqual(company_id, CompanyStore(self.path).read().metadata["company_id"])
        for call in (lambda: services.save_ai_settings(self.ws, "http://127.0.0.1:11434", "synthetic-model"),
                     lambda: services.create_backup(self.ws, str(Path(self.folder.name) / "backups")),
                     lambda: services.approve_pay_run(self.ws, "missing-run", "clerk")):
            with self.assertRaises(security.AccessDenied):
                call()
        self.assertNotIn("ai_settings", load_state(CompanyStore(self.path)))
        self.assertFalse((Path(self.folder.name) / "backups").exists())

    def test_signed_in_user_cannot_edit_or_delete_through_the_entry_service(self):
        self.sign_in("clerk", "user")
        rows = entry_service.accounts(self.ws)
        bank = next(i for i, _n, kind in rows if kind == "BANK")
        income = next(i for i, _n, kind in rows if kind == "INCOME")
        command = entry_service.new_split_command(self.ws, "2026-02-01", "Synthetic sale",
                                                  [(bank, "25.00", ""), (income, "-25.00", "")])
        entry_service.post_command(self.ws, command)
        with self.assertRaises(entry_service.PostingRefused) as ctx:
            entry_service.edit_posting(self.ws, command.command_id, description="Changed",
                                       posted_on="2026-02-02", reason=REASON)
        self.assertIn("may not edit", str(ctx.exception))
        with self.assertRaises(entry_service.PostingRefused) as ctx:
            entry_service.delete_posting(self.ws, command.command_id, reason=REASON)
        self.assertIn("may not delete", str(ctx.exception))
        saved = load_state(CompanyStore(self.path))["postings"][0]
        self.assertEqual(saved["description"], "Synthetic sale")

    def test_manager_may_save_records_and_back_up_but_not_change_ai_settings(self):
        self.sign_in("manager", "manager")
        services.save_asset(self.ws, self.asset())
        services.save_party(self.ws, {"kind": "vendor", "name": "Synthetic Vendor"})
        root = Path(self.folder.name) / "manager-backups"
        root.mkdir()
        created = services.create_backup(self.ws, str(root))
        self.assertTrue(created)
        with self.assertRaises(security.AccessDenied):
            services.save_ai_settings(self.ws, "http://127.0.0.1:11434", "synthetic-model")

    def test_admin_may_save_ai_settings(self):
        self.sign_in("admin", "admin")
        services.save_ai_settings(self.ws, "http://127.0.0.1:11434", "synthetic-model")
        self.assertEqual(load_state(CompanyStore(self.path))["ai_settings"],
                         {"url": "http://127.0.0.1:11434", "model": "synthetic-model"})
        services.save_ai_settings(self.ws, "", "")
        self.assertEqual(load_state(CompanyStore(self.path)).get("ai_settings"), {})


class CompanyServiceOverrideRoleTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(security.sign_out_all)
        self.path, self.engine, self.service, self.store = linked_company(self.folder.name)

    def generation(self):
        return self.store.read().generation

    def audit(self):
        return load_state(self.store).get("audit") or []

    @staticmethod
    def splits():
        return (SplitInput(BANK, "12.00"), SplitInput(INCOME, "-12.00"))

    def edit(self, **extra):
        values = dict(command_id=str(uuid4()), transaction_id=INVOICE_TXN, description="Corrected",
                      posted_on="2026-03-02", splits=self.splits(), reason=REASON,
                      expected_generation=self.generation(), actor="api-user", approved=True)
        values.update(extra)
        return self.service.edit_transaction(self.path, **values)

    def delete(self, **extra):
        values = dict(command_id=str(uuid4()), transaction_id=INVOICE_TXN, reason=REASON,
                      expected_generation=self.generation(), actor="api-user", approved=True)
        values.update(extra)
        return self.service.delete_transaction(self.path, **values)

    def test_manager_and_user_cannot_override_linked_documents_through_the_api_role(self):
        before, entries, rows = (self.store.read().native_payload, self.generation(), list(self.audit()))
        link_rows = load_state(self.store).get("arap_links") or []
        for actor, role in (("api-manager", "manager"), ("api-user", "user")):
            with self.subTest(role=role), self.assertRaises(security.AccessDenied):
                self.edit(role=role, actor=actor, override_linked_documents=True)
            with self.subTest(role=role, action="delete"), self.assertRaises(security.AccessDenied):
                self.delete(role=role, actor=actor, override_linked_documents=True)
            with self.subTest(role=role, action="reconciled"), self.assertRaises(security.AccessDenied):
                self.edit(role=role, actor=actor, override_reconciled=True)
        self.assertEqual((self.store.read().native_payload, self.generation(), self.audit()),
                         (before, entries, rows))
        self.assertEqual(load_state(self.store).get("arap_links"), link_rows)

    def test_admin_role_override_is_audited_with_role_and_source_link(self):
        receipt = self.edit(role="admin", actor="api-admin", override_linked_documents=True)
        self.assertEqual(receipt.native_transaction_id, INVOICE_TXN)
        (entry,) = self.audit()
        self.assertEqual(entry["actor"], "api-admin")
        self.assertEqual(entry["reason"], REASON)
        self.assertEqual(entry["linked_documents_broken"][0]["key"], "INV-1")
        self.assertEqual(entry["linked_documents_broken"][0]["doc_id"], "INV-1")
        self.assertEqual(entry["authorization"], {"role": "admin", "override_reconciled": False,
                                                  "override_linked_documents": True})
        self.assertTrue(audit_log.verify_chain(self.audit()))
        (row,) = load_state(self.store).get("arap_links")
        self.assertEqual(row["broken_by"], receipt.command_id)

    def test_a_plain_edit_needs_no_override_and_records_the_manager_role(self):
        receipt = self.edit(transaction_id=OTHER_TXN, role="manager", actor="api-manager")
        self.assertEqual(receipt.native_transaction_id, OTHER_TXN)
        (entry,) = self.audit()
        self.assertEqual(entry["actor"], "api-manager")
        self.assertEqual(entry["linked_documents_broken"], [])
        self.assertEqual(entry["authorization"], {"role": "manager", "override_reconciled": False,
                                                  "override_linked_documents": False})

    def test_user_role_cannot_edit_or_delete_even_without_an_override(self):
        with self.assertRaises(security.AccessDenied):
            self.edit(transaction_id=OTHER_TXN, role="user", actor="api-user")
        with self.assertRaises(security.AccessDenied):
            self.delete(transaction_id=OTHER_TXN, role="user", actor="api-user")
        self.assertEqual(self.audit(), [])

    def test_api_override_requires_an_explicit_actor(self):
        with self.assertRaises(security.AccessDenied):
            self.edit(role="admin", actor="   ", override_linked_documents=True)
        self.assertEqual(self.audit(), [])

    def test_desktop_manager_session_overrides_caller_supplied_role_and_actor(self):
        security.sign_in(self.path, {"username": "desk-manager", "role": "manager"})
        with self.assertRaises(security.AccessDenied):
            self.edit(role="admin", actor="spoofed-admin", override_linked_documents=True)
        with self.assertRaises(security.AccessDenied):
            self.delete(role="admin", actor="spoofed-admin", override_linked_documents=True)
        self.assertEqual(self.audit(), [])

    def test_desktop_admin_session_records_the_session_name_not_the_caller_name(self):
        security.sign_in(self.path, {"username": "desk-admin", "role": "admin"})
        receipt = self.delete(actor="spoofed-owner", override_linked_documents=True)
        self.assertEqual(receipt.native_transaction_id, INVOICE_TXN)
        (entry,) = self.audit()
        self.assertEqual(entry["actor"], "desk-admin")
        self.assertEqual(entry["action"], "delete")
        self.assertEqual(entry["authorization"], {"role": "admin", "override_reconciled": False,
                                                  "override_linked_documents": True})
        self.assertEqual(entry["linked_documents_broken"][0]["key"], "INV-1")


def call_mcp(ws, name, arguments=None, scope=None):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": arguments or {}}}
    return mcp_server.handle(ws, message, scope)["result"]


class McpRoleTests(unittest.TestCase):
    VENDOR = {"action": "add_customer_or_vendor", "params": {"kind": "vendor", "name": "Synthetic Supply"},
              "reason": "Seen on two bills"}

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(security.sign_out_all)
        self.path = Path(self.folder.name) / "Mcp.aera"
        self.ws = services.create_company(self.path, "Synthetic MCP", WorkflowOnlyEngine())
        store = CompanyStore(self.path)
        security.create_user(store, "admin", PASSWORD, role="admin")
        security.create_user(store, "viewer", PASSWORD, role="user")

    def test_a_company_with_users_needs_a_signed_in_ai_user(self):
        listed = mcp_server.handle(self.ws, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertNotIn("result", listed)
        self.assertIn("Sign in", listed["error"]["message"])
        for name, arguments in (("get_context", {}), ("list_proposals", {}), ("propose_actions", {"items": [self.VENDOR]})):
            with self.subTest(tool=name):
                refused = call_mcp(self.ws, name, arguments)
                self.assertTrue(refused.get("isError"), refused)
                self.assertIn("Sign in", refused["content"][0]["text"])
        self.assertEqual(ai_actions.proposals(self.ws), [])

    def test_signed_in_user_role_can_use_ai_tools_and_a_deactivated_user_loses_access(self):
        security.sign_in(self.path, {"username": "viewer", "role": "user"})
        listed = mcp_server.handle(self.ws, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(len(listed["result"]["tools"]), 3)
        context = call_mcp(self.ws, "get_context")
        self.assertNotIn("isError", context)
        made = call_mcp(self.ws, "propose_actions", {"items": [self.VENDOR]})
        self.assertNotIn("isError", made)
        self.assertEqual(len(ai_actions.proposals(self.ws)), 1)
        # An admin deactivates the user; then sign the viewer back in for the access check below.
        security.sign_out_all()
        security.sign_in(self.path, {"username": "admin", "role": "admin"})
        security.set_active(CompanyStore(self.path), "viewer", False)
        security.sign_out_all()
        security.sign_in(self.path, {"username": "viewer", "role": "user"})
        refused = call_mcp(self.ws, "get_context")
        self.assertTrue(refused.get("isError"))
        self.assertIn("no longer active", refused["content"][0]["text"])
        denied_list = mcp_server.handle(self.ws, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertNotIn("result", denied_list)

    def test_open_workspace_signs_in_with_the_given_user_or_refuses(self):
        with self.assertRaises(security.SecurityError):
            mcp_server.open_workspace(self.path, environ={})
        ws = mcp_server.open_workspace(self.path, environ={"AERA_USERNAME": "viewer", "AERA_PASSWORD": PASSWORD})
        self.assertEqual(security.current_user(ws.path), ("viewer", "user"))
        self.assertNotIn("isError", call_mcp(ws, "get_context"))


class WebRoleBase(unittest.TestCase):
    engine = WorkflowOnlyEngine

    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-roles-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(security.sign_out_all)
        self.root = Path(self.folder.name) / "companies"
        self.root.mkdir()
        self.path = self.make_company()
        store = CompanyStore(self.path)
        for name, role in (("admin", "admin"), ("manager", "manager"), ("viewer", "user")):
            security.create_user(store, name, PASSWORD, role=role)
        self.server = make_server("127.0.0.1", 0, engine=self.engine(), root=self.root)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def make_company(self):
        path = self.root / "Roles.aera"
        CompanyService(self.engine()).create(path, name="Synthetic roles")
        return path

    def call(self, method, route, body=None, token=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = None if body is None else json.dumps(body)
        connection.request(method, route, data, headers)
        response = connection.getresponse()
        text = response.read().decode("utf-8")
        payload = json.loads(text) if text.startswith(("{", "[")) else text
        return response.status, payload

    def login(self, username):
        status, data = self.call("POST", "/api/login",
                                 {"path": str(self.path), "username": username, "password": PASSWORD})
        self.assertEqual(status, 200, data)
        return data["token"]

    def with_path(self, route):
        return route + ("&" if "?" in route else "?") + "path=" + str(self.path)

    def company_state(self):
        store = CompanyStore(self.path)
        return (store.read().generation, load_state(store).get("users"), load_state(store).get("postings"))


class WebRouteRoleTests(WebRoleBase):
    GET_ROUTES = ("/api/me", "/api/company", "/api/dashboard", "/api/accounts", "/api/postings",
                  "/api/assets", "/api/loans", "/api/reports", "/api/banking", "/api/payroll/runs",
                  "/api/payroll/roles", "/api/users", "/api/backups", "/api/backup/schedule",
                  "/api/backups/list", "/api/ai/settings", "/api/ai/proposals", "/api/screens",
                  "/api/screen?key=inventory", "/api/reports/export?format=csv", "/api/tasks",
                  "/api/parties", "/api/documents", "/api/benchmarks", "/api/register?account_id=" + "a" * 32,
                  "/api/banking/simplefin")
    POST_ROUTES = ("/api/postings", "/api/postings/edit", "/api/postings/delete", "/api/accounts",
                   "/api/accounts/import", "/api/assets", "/api/assets/delete", "/api/entries/tags",
                   "/api/loans", "/api/loans/payment", "/api/loans/delete", "/api/tax-mapping",
                   "/api/parties", "/api/parties/merge", "/api/parties/active", "/api/documents",
                   "/api/documents/payment", "/api/documents/deposit", "/api/documents/post",
                   "/api/documents/return", "/api/documents/backup-payment",
                   "/api/documents/deposit-correction/preview", "/api/documents/deposit-correction",
                   "/api/banking/sync", "/api/banking/reverse", "/api/banking/add", "/api/banking/import",
                   "/api/banking/advice", "/api/banking/categorise", "/api/banking/match", "/api/banking/edit",
                   "/api/banking/post", "/api/banking/net-of-fee",
                   "/api/banking/reconcile-preview", "/api/banking/reconcile", "/api/backup/create",
                   "/api/backup/restore", "/api/backup/schedule", "/api/backup/run", "/api/budgets",
                   "/api/attachments", "/api/attachments/delete", "/api/benchmarks", "/api/benchmarks/delete",
                   "/api/taxora/import", "/api/taxora/preview", "/api/screen/choices", "/api/company/password", "/api/payroll/approve", "/api/payroll/post",
                   "/api/payroll/accounts", "/api/ai/categorize", "/api/ai/decide", "/api/ai/settings",
                   "/api/ai/check", "/api/ai/ask", "/api/ocr/receipt", "/api/screen", "/api/users",
                   "/api/users/role", "/api/users/active", "/api/banking/simplefin/connect",
                   "/api/banking/simplefin/revoke")

    def test_every_data_route_refuses_an_unauthenticated_request(self):
        before = self.company_state()
        for route in self.GET_ROUTES:
            with self.subTest(method="GET", route=route):
                status, data = self.call("GET", self.with_path(route))
                self.assertEqual(status, 401, (route, data))
        for route in self.POST_ROUTES:
            with self.subTest(method="POST", route=route):
                status, data = self.call("POST", self.with_path(route), {"path": str(self.path)})
                self.assertEqual(status, 401, (route, data))
        self.assertEqual(self.company_state(), before)

    def test_viewer_cannot_use_privileged_routes_and_nothing_changes(self):
        token = self.login("viewer")
        before = self.company_state()
        get_forbidden = ("/api/users", "/api/backups", "/api/backup/schedule",
                         "/api/backups/list?root=" + str(self.root), "/api/payroll/runs", "/api/payroll/roles")
        for route in get_forbidden:
            with self.subTest(route=route):
                status, data = self.call("GET", self.with_path(route), token=token)
                self.assertEqual(status, 403, (route, data))
        post_forbidden = (
            ("/api/postings/edit", {"splits": [], "reason": REASON}),
            ("/api/postings/delete", {"reason": REASON}),
            ("/api/accounts", {"action": "create", "name": "Synthetic"}),
            ("/api/accounts/import", {"csv_text": ""}),
            ("/api/payroll/approve", {"run_id": "synthetic-run"}),
            ("/api/payroll/post", {"run_id": "synthetic-run"}),
            ("/api/payroll/accounts", {"action": "set", "key": "wages", "account_id": "a" * 32, "reason": REASON}),
            ("/api/backup/create", {"root": str(self.root)}),
            ("/api/backup/schedule", {"external_folder": str(self.root)}),
            ("/api/backup/run", {"force": True}),
            ("/api/backup/restore", {"folder": str(self.root), "destination": str(self.root / "Restored.aera")}),
            ("/api/company/password", {"new_password": "synthetic-new-pass"}),
            ("/api/users", {"username": "new-user", "password": PASSWORD, "role": "user"}),
            ("/api/users/role", {"username": "viewer", "role": "admin"}),
            ("/api/users/active", {"username": "admin", "active": False}),
            ("/api/banking/reconcile-preview", {"statement_date": "2026-01-01", "beginning": "0", "ending": "0"}),
            ("/api/banking/reconcile", {"token": "synthetic"}),
            ("/api/banking/simplefin/connect", {"access_url": "https://u:p@bridge.example/simplefin"}),
            ("/api/banking/simplefin/revoke", {}),
            ("/api/banking/sync", {"access_url": "https://u:p@bridge.example/simplefin",
                                   "bank_account_id": "a" * 32, "since": "2026-01-01"}),
        )
        for route, extra in post_forbidden:
            with self.subTest(route=route):
                status, data = self.call("POST", self.with_path(route), {"path": str(self.path), **extra}, token=token)
                self.assertEqual(status, 403, (route, data))
        self.assertEqual(self.company_state(), before)

    def test_viewer_may_use_records_and_posting_routes_allowed_by_the_matrix(self):
        token = self.login("viewer")
        status, party = self.call("POST", "/api/parties",
                                  {"path": str(self.path), "kind": "customer", "name": "Synthetic Customer"},
                                  token=token)
        self.assertEqual(status, 201, party)
        status, asset = self.call("POST", "/api/assets", {
            "path": str(self.path), "asset_id": "A1", "description": "Synthetic laptop",
            "acquisition_date": "2026-01-05", "placed_in_service": "2026-01-10", "cost": "1200.00",
            "depreciable": True, "depreciable_reason": "Equipment over one year", "business_use_pct": "100"},
            token=token)
        self.assertEqual(status, 201, asset)
        status, posted = self.call("POST", "/api/postings", {
            "path": str(self.path), "posted_on": "2026-02-01", "description": "Synthetic sale",
            "splits": [{"account_id": "a" * 32, "value": "25.00"},
                       {"account_id": "b" * 32, "value": "-25.00"}]}, token=token)
        self.assertEqual(status, 201, posted)
        (entry,) = [p for p in load_state(CompanyStore(self.path))["postings"]
                    if p["command_id"] == posted["receipt"]["command_id"]]
        self.assertEqual(entry["description"], "Synthetic sale")

    def test_manager_cannot_manage_users_or_ai_settings_or_override_postings(self):
        token = self.login("manager")
        before = self.company_state()
        status, data = self.call("GET", self.with_path("/api/users"), token=token)
        self.assertEqual(status, 403, data)
        for route in ("/api/backups", "/api/backup/schedule"):
            with self.subTest(route=route):
                status, data = self.call("GET", self.with_path(route), token=token)
                self.assertEqual(status, 200, (route, data))
        for route, extra in (("/api/users", {"username": "new-user", "password": PASSWORD, "role": "user"}),
                             ("/api/users/role", {"username": "manager", "role": "admin"}),
                             ("/api/users/active", {"username": "admin", "active": False}),
                             ("/api/ai/settings", {"url": "http://127.0.0.1:11434", "model": "synthetic-model"}),
                             ("/api/company/password", {"new_password": "synthetic-new-pass"})):
            with self.subTest(route=route):
                status, data = self.call("POST", self.with_path(route), {"path": str(self.path), **extra}, token=token)
                self.assertEqual(status, 403, (route, data))
        base = {"path": str(self.path), "command_id": str(uuid4()), "transaction_id": "a" * 32,
                "description": "Corrected", "posted_on": "2026-03-02",
                "splits": [{"account_id": "a" * 32, "value": "12.00"},
                           {"account_id": "b" * 32, "value": "-12.00"}], "reason": REASON}
        for route in ("/api/postings/edit", "/api/postings/delete"):
            for flag in ("override_reconciled", "override_linked_documents"):
                with self.subTest(route=route, flag=flag):
                    status, data = self.call("POST", self.with_path(route), dict(base, **{flag: True}), token=token)
                    self.assertEqual(status, 403, (route, flag, data))
        # The fields-only edit branch also refuses an override flag for a manager.
        status, data = self.call("POST", self.with_path("/api/postings/edit"),
                                 {"path": str(self.path), "command_id": "c1", "description": "x",
                                  "posted_on": "2026-03-02", "reason": REASON, "override_reconciled": True},
                                 token=token)
        self.assertEqual(status, 403, data)
        self.assertEqual(self.company_state(), before)

    def test_override_flags_must_be_true_or_false(self):
        token = self.login("admin")
        status, data = self.call("POST", self.with_path("/api/postings/edit"), {
            "path": str(self.path), "command_id": str(uuid4()), "transaction_id": "a" * 32,
            "description": "Corrected", "posted_on": "2026-03-02", "splits": [], "reason": REASON,
            "override_reconciled": "yes"}, token=token)
        self.assertEqual(status, 400, data)
        self.assertIn("true or false", data["error"])


class WebOverrideAuditTests(WebRoleBase):
    """Admin-only override through the web API, with a controlled test ledger; the audit entry records the role."""
    engine = staticmethod(lambda: FakeLedger([
        _transaction(INVOICE_TXN, "2026-03-02", "Synthetic invoice INV-1", 1000),
        _transaction(OTHER_TXN, "2026-03-03", "Synthetic plain receipt", 500)]))

    def make_company(self):
        path = self.root / "WebOverride.aera"
        CompanyService(self.engine()).create(path, name="Synthetic web override")
        _save_link(CompanyStore(path), Link("INV-1", "AR", "INV-1", "", str(uuid4()), INVOICE_TXN, "2026-03-02"))
        return path

    def payload(self, transaction_id=INVOICE_TXN, **extra):
        body = {"path": str(self.path), "command_id": str(uuid4()), "transaction_id": transaction_id,
                "description": "Corrected", "posted_on": "2026-03-02",
                "splits": [{"account_id": BANK, "value": "12.00"},
                           {"account_id": INCOME, "value": "-12.00"}], "reason": REASON}
        body.update(extra)
        return body

    def audit(self):
        return load_state(CompanyStore(self.path)).get("audit") or []

    def test_manager_plain_edit_works_but_override_is_refused_and_admin_override_is_audited(self):
        manager = self.login("manager")
        before = CompanyStore(self.path).read().generation
        status, data = self.call("POST", "/api/postings/edit",
                                 self.payload(OTHER_TXN, description="Corrected plain receipt"), token=manager)
        self.assertEqual(status, 200, data)
        status, data = self.call("POST", "/api/postings/edit",
                                 self.payload(override_linked_documents=True), token=manager)
        self.assertEqual(status, 403, data)
        self.assertIn("override", data["error"])
        self.assertEqual(CompanyStore(self.path).read().generation, before + 1)
        (entry,) = self.audit()
        self.assertEqual(entry["actor"], "manager")
        self.assertEqual(entry["linked_documents_broken"], [])
        self.assertEqual(entry["authorization"], {"role": "manager", "override_reconciled": False,
                                                  "override_linked_documents": False})
        admin = self.login("admin")
        status, data = self.call("POST", "/api/postings/edit",
                                 self.payload(override_linked_documents=True), token=admin)
        self.assertEqual(status, 200, data)
        entries = self.audit()
        self.assertEqual(len(entries), 2)
        override = entries[1]
        self.assertEqual(override["actor"], "admin")
        self.assertEqual(override["linked_documents_broken"][0]["key"], "INV-1")
        self.assertEqual(override["authorization"], {"role": "admin", "override_reconciled": False,
                                                     "override_linked_documents": True})
        self.assertEqual(override["transaction_id"], INVOICE_TXN)
        (row,) = load_state(CompanyStore(self.path)).get("arap_links")
        self.assertEqual(row["broken_by"], override["command_id"])
        audit_log.verify_chain(entries)


if __name__ == "__main__":
    unittest.main()
