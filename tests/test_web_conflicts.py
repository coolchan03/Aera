"""Two people, or one device without a connection, working on the same company through the web server."""
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aera import security
from aera.company import CompanyService
from aera.storage import CompanyStore
from tests import test_web_page_script
from tests.ui.test_register_changes import BANK, INCOME, RegisterLedgerDouble

Base = test_web_page_script.ListAndBankingRouteTests


class ConflictTests(unittest.TestCase):
    start, call, login, get, post = Base.start, Base.call, Base.login, Base.get, Base.post

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = RegisterLedgerDouble()
        self.path = Path(folder.name) / "Web.aera"
        CompanyService(engine).create(self.path, name="Synthetic Web")
        security.create_user(CompanyStore(self.path), "admin", "synthetic-admin-pass", role="admin")
        self.start(engine)
        self.token = self.login("admin", "synthetic-admin-pass")
        self.query = "?path=" + str(self.path)

    def entry(self, text="Synthetic paper"):
        sent = {"command_id": str(uuid4()), "posted_on": "2026-12-21", "description": text,
                "splits": [{"account_id": BANK, "value": "12.50"},
                           {"account_id": INCOME, "value": "-12.50"}]}
        self.post("/api/postings", expect=201, **sent)
        return sent

    def saved(self, command_id):
        rows = self.get("/api/postings", "&limit=500")["postings"]
        return next((r for r in rows if r["command_id"] == command_id), None)

    def test_a_waiting_entry_sent_twice_is_posted_once(self):
        sent = self.entry()
        before = self.get("/api/postings")["total"]
        self.post("/api/postings", expect=201, **sent)  # the first answer was lost with the connection
        self.assertEqual(self.get("/api/postings")["total"], before)

    def test_an_edit_of_an_entry_someone_else_changed_is_refused(self):
        sent = self.entry()
        was = {"description": "Synthetic paper", "posted_on": "2026-12-21"}
        change = {"command_id": sent["command_id"], "posted_on": "2026-12-21", "reason": "test", "was": was}
        self.post("/api/postings/edit", description="First person", **change)
        got = self.post("/api/postings/edit", expect=409, description="Second person", **change)
        self.assertIn("changed", got["error"])
        self.assertEqual(self.saved(sent["command_id"])["description"], "First person")

    def test_delete_works_and_is_refused_after_someone_else_changed_it(self):
        sent = self.entry()
        native = self.saved(sent["command_id"])["native_transaction_id"]
        was = {"description": "Synthetic paper", "posted_on": "2026-12-21"}
        ask = {"command_id": sent["command_id"], "transaction_id": native, "reason": "test", "was": was}
        self.post("/api/postings/edit", command_id=sent["command_id"], posted_on="2026-12-21", reason="t",
                  description="Changed")
        self.post("/api/postings/delete", expect=409, **ask)
        self.post("/api/postings/delete", **{**ask, "was": {**was, "description": "Changed"}})
        self.assertIsNone(self.saved(sent["command_id"]))
        self.post("/api/postings/delete", expect=409, **ask)

    def test_editing_a_contact_keeps_the_rest_and_refuses_a_stale_copy(self):
        made = self.post("/api/parties", expect=201, kind="vendor", name="Synthetic Supply", phone="555-0100",
                         address="1 Example St")
        was = {"name": "Synthetic Supply", "email": ""}
        edit = {"party_id": made["id"], "kind": "vendor", "was": was}
        got = self.post("/api/parties", expect=201, name="Synthetic Supplies", email="a@example.com", **edit)
        self.assertEqual((got["phone"], got["address"]), ("555-0100", "1 Example St"))
        self.post("/api/parties", expect=409, name="Other", email="", **edit)


del Base  # so its own tests are not collected twice
