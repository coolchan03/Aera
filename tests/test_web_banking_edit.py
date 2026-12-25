"""Web/Android bank line editing: date, description and amount before posting. Synthetic only."""
import json
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aera import bank_review, security
from aera.bank_lines import empty_book
from aera.company import CompanyService
from aera.company_records import update_group
from aera.feeds import FeedTransaction
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.web import make_server
from tests.test_company import WorkflowOnlyEngine

ROOT = Path(__file__).resolve().parents[1]
BANK = "a" * 32
INCOME = "b" * 32


class WebBankingEditTests(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-web-bank-edit-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "BankEdit.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.service.create(self.path, name="Synthetic bank edit web company")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        security.create_user(CompanyStore(self.path), "viewer", "synthetic-user-pass", role="user")
        self.server = make_server("127.0.0.1", 0, engine=WorkflowOnlyEngine())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.admin = self.login("admin", "synthetic-admin-pass")
        self.viewer = self.login("viewer", "synthetic-user-pass")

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

    def seed(self, transactions, *, posted=()):
        book, _added = empty_book().with_bank_account(BANK).add_new(transactions)
        for provider_id in posted:
            book = book.categorise(provider_id, INCOME).mark_posted(provider_id, "synthetic-command-" + provider_id)
        update_group(CompanyStore(self.path), "bank_lines", empty_book, lambda _old: (book, None))

    @staticmethod
    def tx(provider_id, amount="-10.00", description="Synthetic payee", day="2026-03-02"):
        return FeedTransaction(provider_id, day, Decimal(amount), description)

    def test_edit_line_endpoint_updates_line_and_fingerprint(self):
        self.seed([self.tx("p1")])
        status, body = self.call("POST", "/api/banking/edit", {
            "path": str(self.path), "provider_id": "p1", "date": "2026-03-05",
            "description": "Corrected payee", "amount": "-12.50"}, token=self.admin)
        self.assertEqual(status, 200, body)
        self.assertEqual((body["provider_id"], body["date"], body["description"], body["amount"]),
                         ("p1", "2026-03-05", "Corrected payee", "-12.50"))
        line = bank_review.read_book(CompanyStore(self.path)).line("p1")
        self.assertEqual((line.date, line.amount, line.description, line.status),
                         ("2026-03-05", Decimal("-12.50"), "Corrected payee", "unmatched"))
        self.assertEqual(line.fingerprint, FeedTransaction("p1", "2026-03-05", Decimal("-12.50"),
                                                           "Corrected payee").fingerprint)
        self.assertEqual(read_postings(CompanyStore(self.path)), [])
        status, state = self.call("GET", "/api/banking?path=" + str(self.path), token=self.admin)
        self.assertEqual(status, 200, state)
        shown = state["book"]["lines"][0]
        self.assertEqual((shown["date"], shown["amount"], shown["description"]),
                         ("2026-03-05", "-12.50", "Corrected payee"))

    def test_edit_refuses_posted_line_and_invalid_input(self):
        self.seed([self.tx("p2"), self.tx("p3", "5.00", "Synthetic receipt")], posted=("p2",))
        before = bank_review.read_book(CompanyStore(self.path)).digest()
        status, body = self.call("POST", "/api/banking/edit", {
            "path": str(self.path), "provider_id": "p2", "date": "2026-03-05", "amount": "-1.00",
            "description": "Should not save"}, token=self.admin)
        self.assertEqual(status, 400, body)
        self.assertIn("posted", body["error"])
        self.assertIn("cannot be edited", body["error"])
        self.assertIn("Nothing was changed", body["error"])
        self.assertEqual(bank_review.read_book(CompanyStore(self.path)).digest(), before)
        for extra in ({"date": "2026-02-30"}, {"amount": "0.00"}, {"amount": "ten"}):
            with self.subTest(extra=extra):
                status, body = self.call("POST", "/api/banking/edit", {
                    "path": str(self.path), "provider_id": "p3", **extra}, token=self.admin)
                self.assertEqual(status, 400, body)
        status, body = self.call("POST", "/api/banking/edit", {
            "path": str(self.path), "provider_id": "missing", "amount": "1.00"}, token=self.admin)
        self.assertEqual(status, 400, body)
        self.assertEqual(bank_review.read_book(CompanyStore(self.path)).digest(), before)
        # No session: 401. A signed-in user role has the records permission and may edit a line still to review.
        status, body = self.call("POST", "/api/banking/edit", {
            "path": str(self.path), "provider_id": "p3", "amount": "6.00"}, token=None)
        self.assertEqual(status, 401, body)
        status, body = self.call("POST", "/api/banking/edit", {
            "path": str(self.path), "provider_id": "p3", "amount": "6.00"}, token=self.viewer)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["amount"], "6.00")

    def test_banking_page_has_edit_controls(self):
        with urlopen(self.base + "/") as response:
            html = response.read().decode("utf-8")
        for wanted in ("Edit a bank line", "bankEditPick", "bankEditSave", "/api/banking/edit", "bk-edit-date",
                       "bk-edit-desc", "bk-edit-amt"):
            self.assertIn(wanted, html)


if __name__ == "__main__":
    unittest.main()
