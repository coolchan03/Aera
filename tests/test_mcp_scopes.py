"""Permission-scoped MCP: the owner narrows which tools and proposal actions an AI client may use."""
import json
import tempfile
import unittest
from pathlib import Path

from aera import mcp_server
from aera.ui import ai_actions, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

VENDOR = {"action": "add_customer_or_vendor", "params": {"kind": "vendor", "name": "Acme Supply"},
          "reason": "Seen on two bills"}


def call(ws, name, arguments=None, scope=None):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": arguments or {}}}
    return mcp_server.handle(ws, message, scope)["result"]


class ScopeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "M.aera", "M", ControlledLedgerEngine())

    def test_default_scope_keeps_every_tool_and_action(self):
        listed = mcp_server.handle(self.ws, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(len(listed["result"]["tools"]), 3)
        result = call(self.ws, "propose_actions", {"items": [VENDOR]})
        self.assertNotIn("isError", result)

    def test_read_only_scope_lists_and_runs_only_reading_tools(self):
        scope = mcp_server.Scope.from_environ({"AERA_MCP_TOOLS": "get_context, list_proposals"})
        listed = mcp_server.handle(self.ws, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, scope)
        self.assertEqual([t["name"] for t in listed["result"]["tools"]], ["get_context", "list_proposals"])
        refused = call(self.ws, "propose_actions", {"items": [VENDOR]}, scope)
        self.assertTrue(refused["isError"])
        self.assertIn("may not use propose_actions", refused["content"][0]["text"])
        self.assertEqual(ai_actions.proposals(self.ws), [])
        self.assertNotIn("isError", call(self.ws, "get_context", scope=scope))

    def test_action_scope_filters_context_and_refuses_a_whole_batch(self):
        scope = mcp_server.Scope(actions=["add_customer_or_vendor"])
        context = json.loads(call(self.ws, "get_context", scope=scope)["content"][0]["text"])
        self.assertEqual(list(context["actions"]), ["add_customer_or_vendor"])
        self.assertNotIn("uncategorised_bank_lines", context)
        other = {"action": "record_transaction", "params": {}, "reason": "x"}
        refused = call(self.ws, "propose_actions", {"items": [VENDOR, other]}, scope)
        self.assertIn("may not propose record_transaction", refused["content"][0]["text"])
        self.assertEqual(ai_actions.proposals(self.ws), [])
        self.assertNotIn("isError", call(self.ws, "propose_actions", {"items": [VENDOR]}, scope))

    def test_unknown_names_stop_the_server(self):
        with self.assertRaisesRegex(ValueError, "unknown MCP tool or action: post_everything"):
            mcp_server.Scope.from_environ({"AERA_MCP_ACTIONS": "post_everything"})


if __name__ == "__main__":
    unittest.main()
