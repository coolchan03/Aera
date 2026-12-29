"""Route tests for the web parity extensions: checks, vehicles, statements, AI provider and Taxora return.

Synthetic data and the controlled ledger engine double only. Native GnuCash is not exercised here.
"""
from __future__ import annotations

import base64
import io
import json
import os
import stat
import tempfile
import threading
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aera import bank_review, inventory_posting, itemized_documents, security
from aera.company import CompanyService
from aera.company_records import load_state
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import ai_actions, entry_service, services
from aera.web import make_server
from tests.test_chart_accounts_controlled import ControlledLedgerEngine
from tests.test_itemized_inventory import ItemizedInventoryBase

ROOT = Path(__file__).resolve().parents[1]
MAPPING = {"name": "b", "fields": {"date": "Date", "payee": "Payee", "amount": "Amount"}}
CSV = b"Date,Payee,Amount\n2027-02-01,Coffee Shop,-25.00\n2027-02-03,Office Depot,-42.10\n"


class WebParityBase(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-web-parity-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "WebParity.aera"
        self.engine = ControlledLedgerEngine()
        self.service = CompanyService(self.engine)
        self.service.create(self.path, name="Synthetic web parity company")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        security.create_user(CompanyStore(self.path), "viewer", "synthetic-user-pass", role="user")
        security.create_user(CompanyStore(self.path), "manager", "synthetic-manager-pass", role="manager")
        self.start(self.engine)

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
        status, data = self.call("POST", "/api/login", {"path": str(self.path), "username": username,
                                                       "password": password})
        self.assertEqual(status, 200, data)
        return data["token"]

    def setUpTokens(self):
        self.admin = self.login("admin", "synthetic-admin-pass")
        self.viewer = self.login("viewer", "synthetic-user-pass")
        self.manager = self.login("manager", "synthetic-manager-pass")

    def screen(self, key, token=None):
        status, body = self.call("GET", f"/api/screen?path={self.path}&key={key}", token=token or self.admin)
        self.assertEqual(status, 200, (key, body))
        return body

    def act(self, key, action, values=None, tables=None, token=None):
        return self.call("POST", "/api/screen", {"path": str(self.path), "key": key, "action": action,
                                                 "values": values or {}, "tables": tables or {}},
                         token=token or self.admin)

    def fields(self, key):
        return {f["name"]: f.get("value", f.get("default")) for f in self.screen(key)["fields"]}

    def open_workspace(self):
        return services.open_company(self.path, self.engine)


class CheckDesignerAndPositivePayRouteTests(WebParityBase):
    def setUp(self):
        super().setUp()
        self.setUpTokens()

    def test_designer_layout_saves_to_the_shared_store_samples_and_prints(self):
        values = self.fields("checkdesigner")
        self.assertIn("open_layout", values)
        values.update({"layout_name": "Bank check", "offset_x": "3", "offset_y": "-2", "payee_x": "25"})
        status, body = self.act("checkdesigner", "save", values)
        self.assertEqual(status, 200, body)
        self.assertIn("Bank check", body["message"])
        # Shared with the desktop check_service store, not a web-only record group.
        ws = self.open_workspace()
        from aera.ui import check_service
        self.assertEqual(check_service.designer_layout(ws).name, "Bank check")
        self.assertEqual((str(check_service.designer_layout(ws).offset_x_mm),
                          str(check_service.designer_layout(ws).offset_y_mm)), ("3", "-2"))
        self.assertIn("Bank check", check_service.designer_library(ws).names())
        refreshed = self.fields("checkdesigner")
        self.assertEqual(refreshed["open_layout"], "Bank check")
        self.assertEqual(refreshed["offset_x"], "3")
        self.assertEqual(refreshed["payee_x"], "25")

        status, body = self.act("checkdesigner", "sample", refreshed)
        self.assertEqual(status, 200, body)
        self.assertTrue(base64.b64decode(body["file"]["content_b64"]).startswith(b"%PDF"))

        status, body = self.act("checks", "print", {
            "payee": "Synthetic Payee", "amount": "12.50", "date": "2026-12-04", "memo": "Rent",
            "account": "Operating expenses", "first_number": "1001", "layout": "Bank check"})
        self.assertEqual(status, 200, body)
        self.assertTrue(base64.b64decode(body["file"]["content_b64"]).startswith(b"%PDF"))
        self.assertEqual(self.screen("checks")["tables"][0]["rows"][0][:2], ["1001", "2026-12-04"])
        self.assertEqual(self.fields("checks")["layout"], "Bank check")

    def test_positive_pay_profile_saves_exports_and_includes_void_codes(self):
        values = {
            "name": "Test Bank fixed", "bank_name": "Test Bank", "format": "fixed", "delimiter": ",",
            "date_format": "%Y%m%d", "amount_places": "2", "amount_style": "decimal", "void_mode": "status",
            "include_voids": "Yes", "issued_code": "I", "void_code": "V", "column_header": "Yes",
            "fields": "account:20:left:space:acct;check_number:6:right:0:num;issue_date:8:left:space:date;"
                      "amount:10:right:0:amt;status:2:left:space:st",
            "widths": "", "aligns": "", "headers": "", "header_lines": "HDR|BANK1",
            "trailer_template": "{row_count},{issued_total}", "line_ending": "LF"}
        status, body = self.act("positivepay", "save", values)
        self.assertEqual(status, 200, body)
        from aera.ui import check_service
        ws = self.open_workspace()
        self.assertEqual(check_service.positive_pay_library(ws).names(), ("Test Bank fixed",))
        self.assertEqual(sum(1 for row in self.screen("positivepay")["tables"][0]["rows"]
                             if row[0] == "Test Bank fixed"), 1)

        status, body = self.act("checks", "print", {
            "payee": "Synthetic Payee", "amount": "20.00", "date": "2026-12-04", "memo": "Supplies",
            "account": "Operating expenses", "first_number": "2001"})
        self.assertEqual(status, 200, body)
        status, body = self.act("checks", "export", {"profile": "Test Bank fixed"})
        self.assertEqual(status, 200, body)
        text = base64.b64decode(body["file"]["content_b64"]).decode("utf-8")
        self.assertTrue(text.startswith("HDR\nBANK1\n"))
        issued_line = next(line for line in text.splitlines() if "2001" in line)
        self.assertTrue(issued_line.rstrip().endswith("I"), issued_line)

        status, body = self.act("checks", "void", {"row": "2001", "reason": "Wrong payee"})
        self.assertEqual(status, 200, body)
        status, body = self.act("checks", "export", {"profile": "Test Bank fixed"})
        self.assertEqual(status, 200, body)
        text = base64.b64decode(body["file"]["content_b64"]).decode("utf-8")
        void_line = next(line for line in text.splitlines() if "2001" in line)
        self.assertTrue(void_line.rstrip().endswith("V"), void_line)

        # A delimited profile must not carry fixed widths; the refusal is plain.
        bad = dict(values, name="Bad delimited", format="delimited")
        status, body = self.act("positivepay", "save", bad)
        self.assertEqual(status, 400, body)
        self.assertIn("width", body["error"].lower())


class InventoryReturnWebRouteTests(ItemizedInventoryBase):
    """Uses the itemized inventory fixture (controlled ledger engine, item WIDGET, mapped accounts)."""

    def setUp(self):
        super().setUp()
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        self.server = make_server("127.0.0.1", 0, engine=self.engine)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.token = WebParityBase.login(self, "admin", "synthetic-admin-pass")
        self.admin = self.token

    call = WebParityBase.call
    act = WebParityBase.act
    screen = WebParityBase.screen

    def test_partial_item_return_and_posted_document_reversal_through_screen(self):
        first = itemized_documents.approve_document(self.store, self.invoice_fields(number="INV-9001"))
        services.post_document(self.ws, first)
        before = len(read_postings(self.store))
        status, body = self.act("itemized", "return", {
            "row": first, "credit_amount": "65.00", "credit_date": "2026-03-12",
            "return_mode": "Return selected lines"}, tables={"returns": [["2", "1"]]})
        self.assertEqual(status, 200, body)
        self.assertIn("with stock returned", body["message"])
        self.assertEqual(len(read_postings(self.store)), before + 1)
        returns = inventory_posting.saved_returns(self.store)
        self.assertEqual(len(returns), 1)
        self.assertEqual(returns[0]["lines"][0]["quantity"], "1")

        second = itemized_documents.approve_document(
            self.store, self.invoice_fields(number="INV-9002", posted_on="2026-03-15"))
        services.post_document(self.ws, second)
        before_reverse = len(read_postings(self.store))
        status, body = self.act("itemized", "reverse", {
            "row": second, "void_reason": "Duplicate invoice", "void_date": "2026-03-20"})
        self.assertEqual(status, 200, body)
        self.assertIn("reversed in the ledger", body["message"])
        self.assertEqual(len(read_postings(self.store)), before_reverse + 1)
        remaining_docs = [row[0] for row in self.screen("itemized")["tables"][3]["rows"]]
        self.assertNotIn(second, remaining_docs)
        status, body = self.act("itemized", "reverse", {
            "row": second, "void_reason": "Again", "void_date": "2026-03-21"})
        self.assertEqual(status, 200, body)  # a retry is idempotent and posts nothing new
        self.assertEqual(len(read_postings(self.store)), before_reverse + 1)


class VehicleWebRouteTests(WebParityBase):
    def setUp(self):
        super().setUp()
        self.setUpTokens()

    def test_vehicle_records_evidence_reports_claims_and_tieout_through_screen(self):
        data_url = "data:text/plain;base64," + base64.b64encode(b"Fuel receipt\n").decode("ascii")
        status, body = self.act("vehicles", "add_vehicle", {"vehicle_id": "V1", "description": "Van"})
        self.assertEqual(status, 200, body)
        status, body = self.act("vehicles", "add_trip", {
            "trip_id": "T1", "trip_vehicle": "V1", "trip_date": "2026-03-02", "miles": "10",
            "purpose": "business", "odometer_start": "1000", "odometer_end": "1010"})
        self.assertEqual(status, 200, body)
        status, body = self.act("vehicles", "add_evidence", {
            "evidence_file": data_url, "evidence_file_name": "receipt.txt", "evidence_kind": "receipt",
            "evidence_vehicle": "", "evidence_trip": "T1", "evidence_year": ""})
        self.assertEqual(status, 200, body)
        self.assertIn("SHA-256", body["message"])
        evidence_rows = self.screen("vehicles")["tables"][2]["rows"]
        self.assertEqual(len(evidence_rows), 1)
        evidence_id = evidence_rows[0][0]
        self.assertEqual(evidence_rows[0][1], "receipt.txt")
        status, record = self.call("GET", f"/api/vehicles/evidence?path={self.path}&evidence_id={evidence_id}",
                                   token=self.admin)
        self.assertEqual(status, 200, record)
        self.assertEqual(base64.b64decode(record["data_b64"]), b"Fuel receipt\n")
        status, body = self.act("vehicles", "verify_evidence")
        self.assertEqual(status, 200, body)
        self.assertIn("Verified 1", body["message"])

        status, body = self.act("vehicles", "add_expense", {
            "expense_vehicle": "V1", "expense_date": "2026-03-03", "expense_amount": "20.00",
            "expense_account": "Operating expenses", "expense_description": "Fuel", "expense_posting_id": ""})
        self.assertEqual(status, 200, body)
        status, body = self.act("vehicles", "tieout", {"year_vehicle": "V1", "year": "2026"})
        self.assertEqual(status, 200, body)
        self.assertIn("do not tie", body["message"].lower())

        common = {"year_vehicle": "V1", "year": "2026", "year_odometer_start": "1000",
                  "year_odometer_end": "1010", "rate": "0.70", "rate_source": "Synthetic test rate 2026",
                  "claim_source": "Receipt file", "require_evidence": "Yes"}
        status, body = self.act("vehicles", "compare", common)
        self.assertEqual(status, 200, body)
        compared = dict(body["results"]["rows"])
        self.assertEqual(compared["Business miles"], "10")
        self.assertEqual(compared["Mileage amount"], "7.00")
        self.assertEqual(compared["Actual method amount"], "20.00")
        self.assertIn(evidence_id, compared["Evidence IDs"])

        status, body = self.act("vehicles", "claim_mileage", common)
        self.assertEqual(status, 200, body)
        self.assertIn("Claimed mileage method", body["message"])
        status, body = self.act("vehicles", "claim_mileage", common)
        self.assertEqual(status, 400, body)
        self.assertIn("already uses the mileage method", body["error"])
        status, body = self.act("vehicles", "export_csv", common)
        self.assertEqual(status, 200, body)
        csv_text = base64.b64decode(body["file"]["content_b64"]).decode("utf-8")
        self.assertIn("T1", csv_text)
        self.assertIn(evidence_id, csv_text)
        status, body = self.act("vehicles", "export_pdf", common)
        self.assertEqual(status, 200, body)
        self.assertTrue(base64.b64decode(body["file"]["content_b64"]).startswith(b"%PDF"))

    def test_evidence_upload_over_two_megabytes_is_accepted(self):
        self.act("vehicles", "add_vehicle", {"vehicle_id": "V1", "description": "Van"})
        big = b"A" * 1_600_000
        status, body = self.act("vehicles", "add_evidence", {
            "evidence_file": "data:application/octet-stream;base64," + base64.b64encode(big).decode("ascii"),
            "evidence_file_name": "large-log.bin", "evidence_kind": "trip_log", "evidence_vehicle": "V1",
            "evidence_trip": "", "evidence_year": "2026"})
        self.assertEqual(status, 200, body)
        self.assertIn("SHA-256", body["message"])


class StatementReviewWebRouteTests(WebParityBase):
    def setUp(self):
        super().setUp()
        self.setUpTokens()
        ws = self.open_workspace()
        ids = {name: identity for identity, name, _kind in entry_service.accounts(ws)}
        services.import_bank_file(ws, CSV, "synthetic.csv", bank_account_id=ids["Operating bank"],
                                  granted_by="admin", mapping=MAPPING)
        self.line_id = bank_review.read_book(CompanyStore(self.path)).lines[0].provider_id
        self.before_postings = read_postings(CompanyStore(self.path))

    def test_correction_saves_bank_line_history_and_spares_the_ledger(self):
        headers = {"Content-Type": "application/json"}
        self.assertTrue(headers)
        status, body = self.call("POST", "/api/banking/correct", {
            "path": str(self.path), "provider_id": self.line_id, "date": "", "amount": "-25.50",
            "description": "", "reason": "Statement shows 25.50"}, token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["line"]["amount"], "-25.50")
        self.assertEqual(body["review"]["reason"], "Statement shows 25.50")
        self.assertFalse(body["review"]["ledger_changed"])
        line = bank_review.read_book(CompanyStore(self.path)).line(self.line_id)
        self.assertEqual((str(line.amount), line.status), ("-25.50", "unmatched"))
        self.assertEqual(read_postings(CompanyStore(self.path)), self.before_postings)
        status, history = self.call("GET", f"/api/banking/reviews?path={self.path}", token=self.admin)
        self.assertEqual(status, 200, history)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["provider_id"], self.line_id)
        # The same values again are refused and write no second audit record.
        status, body = self.call("POST", "/api/banking/correct", {
            "path": str(self.path), "provider_id": self.line_id, "amount": "-25.50",
            "reason": "Repeat"}, token=self.admin)
        self.assertEqual(status, 400, body)
        self.assertEqual(len(self.call("GET", f"/api/banking/reviews?path={self.path}", token=self.admin)[1]), 1)
        # A signed-out caller cannot read or change the review history.
        status, body = self.call("POST", "/api/banking/correct", {
            "path": str(self.path), "provider_id": self.line_id, "description": "Nope",
            "reason": "No session"})
        self.assertEqual(status, 401, body)

    def test_pdf_statement_read_compares_rows_and_checks_page_range(self):
        from reportlab.pdfgen import canvas
        buffer = io.BytesIO()
        pdf = canvas.Canvas(buffer, pagesize=(612, 792))
        pdf.drawString(40, 700, "01/15/2026 Coffee Shop -25.50")
        pdf.showPage()
        pdf.save()
        payload = base64.b64encode(buffer.getvalue()).decode("ascii")
        status, body = self.call("POST", "/api/ocr/statement", {
            "path": str(self.path), "data_b64": payload, "year": "2026", "page": "1"}, token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["page_count"], 1)
        self.assertTrue(body["lines"], body)
        self.assertEqual(body["lines"][0]["amount"], "-25.50")
        self.assertTrue(body["diagnosis"]["rows"])
        status, body = self.call("POST", "/api/ocr/statement", {
            "path": str(self.path), "data_b64": "data:application/pdf;base64," + payload,
            "year": "2026", "page": "9"}, token=self.admin)
        self.assertEqual(status, 400, body)
        self.assertIn("not in this pdf", body["error"].lower())
        status, body = self.call("POST", "/api/ocr/statement", {
            "path": str(self.path), "data_b64": payload, "year": "26", "page": "1"}, token=self.admin)
        self.assertEqual(status, 400, body)


class AiProviderAndActionsWebTests(WebParityBase):
    def setUp(self):
        super().setUp()
        self.setUpTokens()

    def test_provider_key_lifecycle_keeps_secret_out_of_company_file_and_api(self):
        secret = "sk-synthetic-atlas-secret-123"
        credentials = Path(self.folder.name) / "llm-credentials.json"
        env = {"AERA_LLM_CREDENTIALS": str(credentials), "AERA_LLM_API_KEY": "", "AERA_OPENAI_API_KEY": "",
               "AERA_ATLAS_API_KEY": "", "ATLAS_API_KEY": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            status, body = self.call("POST", "/api/ai/provider", {
                "path": str(self.path), "provider": "atlas", "url": "https://models.example.org/v1",
                "model": "atlas-1"}, token=self.viewer)
            self.assertEqual(status, 403, body)
            status, body = self.call("POST", "/api/ai/provider", {
                "path": str(self.path), "provider": "openai", "url": "https://user:pass@models.example.org/v1",
                "model": "atlas-1"}, token=self.admin)
            self.assertEqual(status, 400, body)
            self.assertIn("API key field", body["error"])
            status, body = self.call("POST", "/api/ai/provider", {
                "path": str(self.path), "provider": "atlas", "url": "https://models.example.org/v1",
                "model": "atlas-1"}, token=self.admin)
            self.assertEqual(status, 200, body)
            self.assertEqual(body["settings"], {"provider": "openai", "url": "https://models.example.org/v1",
                                                "model": "atlas-1"})
            self.assertFalse(body["status"]["api_key_set"])

            status, body = self.call("POST", "/api/ai/key", {
                "path": str(self.path), "action": "save", "url": "https://models.example.org/v1",
                "key": secret}, token=self.admin)
            self.assertEqual(status, 200, body)
            self.assertTrue(body["api_key_set"])
            self.assertNotIn(secret, json.dumps(body))
            self.assertTrue(credentials.is_file())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(credentials.stat().st_mode), 0o600)
            self.assertIn(secret, credentials.read_text(encoding="utf-8"))
            self.assertNotIn(secret.encode("utf-8"), self.path.read_bytes())
            status, status_body = self.call("GET", f"/api/ai/provider?path={self.path}", token=self.viewer)
            self.assertEqual(status, 200, status_body)
            self.assertTrue(status_body["status"]["api_key_set"])
            self.assertNotIn(secret, json.dumps(status_body))

            with mock.patch("aera.llm_client.list_models", return_value=["atlas-1"]):
                status, checked = self.call("POST", "/api/ai/check", {"path": str(self.path)}, token=self.admin)
            self.assertEqual(status, 200, checked)
            self.assertIn("Ready", checked["message"])

            status, body = self.call("POST", "/api/ai/key", {
                "path": str(self.path), "action": "delete", "url": "https://models.example.org/v1"},
                token=self.admin)
            self.assertEqual(status, 200, body)
            self.assertFalse(body["api_key_set"])

    def test_post_journal_and_batch_categorise_proposals_need_approval_and_work_once(self):
        ws = self.open_workspace()
        made = ai_actions.submit(ws, [{
            "action": "post_journal",
            "params": {"date": "2026-04-01", "description": "Synthetic AI journal",
                       "splits": [{"account": "Operating expenses", "amount": "12.34", "memo": "test"},
                                  {"account": "Operating bank", "amount": "-12.34", "memo": "test"}]},
            "reason": "Synthetic test"}], "pytest")
        proposal_id = made[0]["id"]
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 0)
        status, body = self.call("POST", "/api/ai/decide", {
            "path": str(self.path), "id": proposal_id, "approve": True}, token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "done", body)
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1)

        ids = {name: identity for identity, name, _kind in entry_service.accounts(ws)}
        services.import_bank_file(ws, CSV, "synthetic.csv", bank_account_id=ids["Operating bank"],
                                  granted_by="admin", mapping=MAPPING)
        book = bank_review.read_book(CompanyStore(self.path))
        line_id = book.lines[0].provider_id
        made = ai_actions.submit(ws, [{
            "action": "categorise_bank_lines",
            "params": {"lines": [{"line_id": line_id, "account": "Operating expenses", "confidence": 0.9}]},
            "reason": "Synthetic batch"}], "pytest")
        status, body = self.call("POST", "/api/ai/decide", {
            "path": str(self.path), "id": made[0]["id"], "approve": True}, token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "done", body)
        self.assertEqual(bank_review.read_book(CompanyStore(self.path)).line(line_id).category_account_id,
                         ids["Operating expenses"])


class TaxoraAndBackupRouteTests(WebParityBase):
    def setUp(self):
        super().setUp()
        self.setUpTokens()

    def test_taxora_returned_package_requires_approval_posts_once_and_stores_tax_only(self):
        from aera import taxora_import
        status, export = self.call("GET", f"/api/taxora?path={self.path}&year=2026&basis=accrual",
                                   token=self.admin)
        self.assertEqual(status, 200, export)
        ws = self.open_workspace()
        chart = {a["name"]: a["account_id"] for a in load_state(CompanyStore(self.path))["chart"]["accounts"]}
        journal = taxora_import.journal_entry(
            export, splits=[{"account_id": chart["Office and administration"], "value": "10.00", "memo": "Adj"},
                            {"account_id": chart["Loans payable"], "value": "-10.00", "memo": "Adj"}],
            posted_on="2026-12-31", description="Taxora synthetic adjustment")
        adjustment = taxora_import.make_adjustment(export, scope="financial_book", reason="Synthetic return",
                                                   journal=journal)
        overlay = taxora_import.make_adjustment(
            export, scope="tax_only", reason="Tax-only memo",
            overlay={"basis": "tax", "tax_year": 2026, "lines": [
                {"line_id": "A1", "account_id": chart["Sales"], "amount": "5.00", "memo": "Tax only"}]})
        package = taxora_import.build_return_package(export, adjustments=[adjustment],
                                                     tax_only_overlays=[overlay], returned_by="Synthetic test")
        status, body = self.call("POST", "/api/taxora/returned", {
            "path": str(self.path), "package": package, "approved": False}, token=self.admin)
        self.assertEqual(status, 400, body)
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 0)
        status, body = self.call("POST", "/api/taxora/returned", {
            "path": str(self.path), "package": package, "approved": True}, token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ledger_changed"])
        self.assertEqual(len(body["posted"]), 1)
        self.assertEqual(len(body["tax_only_overlays"]), 1)
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1)
        status, body = self.call("POST", "/api/taxora/returned", {
            "path": str(self.path), "package": package, "approved": True}, token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["ledger_changed"])
        self.assertTrue(body["posted"][0]["already_posted"])
        self.assertEqual(len(read_postings(CompanyStore(self.path))), 1)
        tampered = json.loads(json.dumps(package))
        tampered["adjustments"][0]["reason"] = "Changed after sealing"
        status, body = self.call("POST", "/api/taxora/returned", {
            "path": str(self.path), "package": tampered, "approved": True}, token=self.admin)
        self.assertEqual(status, 400, body)
        self.assertIn("package_sha256", body["error"])
        status, body = self.call("POST", "/api/taxora/returned", {
            "path": str(self.path), "package": package, "approved": True}, token=self.viewer)
        self.assertEqual(status, 200, body)  # user role has post; a repeat is idempotent

    def test_backup_schedule_and_run_hide_external_folder_from_non_admin(self):
        external = tempfile.TemporaryDirectory(prefix="aera-backup-ext-", dir=ROOT / ".runtime")
        self.addCleanup(external.cleanup)
        external = Path(external.name) / "backups"
        external.mkdir()
        status, body = self.call("POST", "/api/backup/schedule", {
            "path": str(self.path), "external_folder": str(external), "keep": 3, "interval_days": 7},
            token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["external_folder"], str(external.absolute()))
        status, body = self.call("GET", f"/api/backup/schedule?path={self.path}", token=self.manager)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["external_folder"], "")
        self.assertTrue(body["external_folder_configured"])
        self.assertNotIn(str(external.absolute()), json.dumps(body))
        self.assertNotIn("external_folder_name", body)
        # A non-admin form posts the blank folder it was shown; keep the configured path.
        status, changed = self.call("POST", "/api/backup/schedule", {
            "path": str(self.path), "external_folder": "", "keep": 2, "interval_days": 5},
            token=self.manager)
        self.assertEqual(status, 200, changed)
        self.assertEqual(changed["external_folder"], "")
        self.assertTrue(changed["external_folder_configured"])
        self.assertNotIn(str(external.absolute()), json.dumps(changed))
        status, saved = self.call("GET", f"/api/backup/schedule?path={self.path}", token=self.admin)
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved["external_folder"], str(external.absolute()))
        self.assertEqual((saved["keep"], saved["interval_days"]), (2, 5))
        status, body = self.call("POST", "/api/backup/run", {"path": str(self.path), "force": True},
                                 token=self.manager)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ran"])
        self.assertEqual(body["backup"]["folder"], "")
        self.assertTrue(body["backup"]["folder_configured"])
        self.assertNotIn(str(external.absolute()), json.dumps(body))
        status, listed = self.call("GET", f"/api/backups?path={self.path}", token=self.manager)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed), 1)
        self.assertNotIn(str(external.absolute()), json.dumps(listed))
        self.assertNotIn("/", listed[0]["folder"])
        status, listed2 = self.call("GET", f"/api/backups/list?path={self.path}&root=", token=self.manager)
        self.assertEqual(status, 200, listed2)
        self.assertEqual([row["folder"] for row in listed2], [listed[0]["folder"]])
        destination = Path(self.folder.name) / "Restored by manager.aera"
        status, restored = self.call("POST", "/api/backup/restore", {
            "path": str(self.path), "folder": listed[0]["folder"], "destination": str(destination)},
            token=self.manager)
        self.assertEqual(status, 201, restored)
        self.assertTrue(destination.is_file())
        # A manager cannot probe server paths through the restore field.
        status, answer = self.call("POST", "/api/backup/restore", {
            "path": str(self.path), "folder": str(external), "destination": str(destination) + ".2.aera"},
            token=self.manager)
        self.assertEqual(status, 400, answer)

    def test_ai_and_provider_routes_require_expected_roles(self):
        for route, body in (
                ("/api/ai/provider", {"provider": "ollama", "url": "http://127.0.0.1:11434", "model": "m"}),
                ("/api/ai/key", {"action": "save", "url": "http://127.0.0.1:11434", "key": "synthetic"}),
                ("/api/ai/check", {})):
            status, answer = self.call("POST", route, dict(body, path=str(self.path)), token=self.viewer)
            self.assertEqual(status, 403, (route, answer))
        for route in ("/api/ai/provider", "/api/ai/key", "/api/ai/check", "/api/taxora/returned"):
            status, answer = self.call("POST", route, {"path": str(self.path)})
            self.assertEqual(status, 401, (route, answer))


if __name__ == "__main__":
    unittest.main()
