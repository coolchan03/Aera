"""An AI may only propose; a person approves."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import mcp_server
from aera.ui import ai_actions, sample_company, services
from aera.ui.ai_page import AIPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])
VENDOR = {"action": "add_customer_or_vendor", "params": {"kind": "vendor", "name": "AI Vendor"}, "reason": "r"}


class AIActionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = MainWindow(Path(folder.name) / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.ws = self.window.workspace = sample_company.create(Path(folder.name) / "T.aera",
                                                                ControlledLedgerEngine())

    def names(self):
        return [p["name"] for p in services.list_parties(self.ws)]

    def test_nothing_happens_until_approved_and_only_once(self):
        made = ai_actions.submit(self.ws, [VENDOR], "test")[0]
        self.assertNotIn("AI Vendor", self.names())
        self.assertEqual(ai_actions.approve(self.ws, made["id"])["status"], "done")
        self.assertIn("AI Vendor", self.names())
        with self.assertRaises(ai_actions.ActionError):
            ai_actions.approve(self.ws, made["id"])
        self.assertEqual(self.names().count("AI Vendor"), 1)

    def test_rejected_and_invalid_proposals_change_nothing(self):
        made = ai_actions.submit(self.ws, [VENDOR], "test")[0]
        ai_actions.reject(self.ws, made["id"])
        for bad in ({"action": "delete_everything", "params": {}},
                    {"action": "record_transaction", "params": {"amount": "-1"}},
                    dict(VENDOR, params={"kind": "vendor", "name": "x", "extra": 1})):
            with self.assertRaises(ai_actions.ActionError):
                ai_actions.submit(self.ws, [bad], "test")
        self.assertNotIn("AI Vendor", self.names())

    def test_the_screen_asks_a_model_and_approves(self):
        page = AIPage(self.window)
        page.request.setText("add the vendor")
        page.ask(llm=lambda _prompt, _messages: [VENDOR, {"action": "nope"}])
        self.assertIn("1 proposal", page.notice.text())
        self.assertIn("discarded", page.notice.text())
        page.table.selectRow(0)
        page.approve_selected()
        self.assertIn("AI Vendor", self.names())

    def test_an_ai_client_can_propose_but_has_no_way_to_approve(self):
        def call(name, arguments=None):
            out = mcp_server.handle(self.ws, {"id": 1, "method": "tools/call",
                                              "params": {"name": name, "arguments": arguments or {}}})["result"]
            return out.get("isError", False), out["content"][0]["text"]

        tools = mcp_server.handle(self.ws, {"id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["get_context", "propose_actions", "list_proposals"])
        self.assertIn("accounts", json.loads(call("get_context")[1]))
        self.assertFalse(call("propose_actions", {"items": [VENDOR]})[0])
        self.assertTrue(call("approve", {})[0])
        self.assertNotIn("AI Vendor", self.names())

    def test_an_approved_transaction_is_posted(self):
        before = len(services.read_accounts(self.ws)["postings"])
        item = {"action": "record_transaction", "params": {
            "date": "2026-12-01", "description": "AI entry", "account": "Operating bank",
            "other_account": "Sales", "direction": "in", "amount": "12.50"}}
        made = ai_actions.submit(self.ws, [item], "test")[0]
        self.assertEqual(len(services.read_accounts(self.ws)["postings"]), before)
        row = ai_actions.approve(self.ws, made["id"])
        self.assertEqual(row["status"], "done", row["result"])
        self.assertEqual(len(services.read_accounts(self.ws)["postings"]), before + 1)

    def test_batch_bank_categorisation_failure_changes_no_lines(self):
        book = services.banking_state(self.ws)["book"]
        first = book["lines"][0]
        before = {line["provider_id"]: line["category_account_id"] for line in book["lines"]}
        item = {"action": "categorise_bank_lines", "params": {"lines": [
            {"line_id": first["provider_id"], "account": "Operating expenses"},
            {"line_id": "missing-synthetic-line", "account": "Sales"}]}, "reason": "batch"}
        made = ai_actions.submit(self.ws, [item], "test")[0]
        row = ai_actions.approve(self.ws, made["id"])
        self.assertEqual(row["status"], "failed")
        self.assertIn("no saved bank line", row["result"])
        after = {line["provider_id"]: line["category_account_id"]
                 for line in services.banking_state(self.ws)["book"]["lines"]}
        self.assertEqual(after, before)
