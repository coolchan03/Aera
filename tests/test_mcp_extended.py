"""Expanded, permission-scoped MCP tools and broader approved proposals (synthetic company)."""
import json
import tempfile
import unittest
from pathlib import Path

from aera import mcp_server
from aera.ui import ai_actions, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


def request(ws, method, params=None, identity=1, scope=None):
    message = {"jsonrpc": "2.0", "id": identity, "method": method}
    if params is not None:
        message["params"] = params
    return mcp_server.handle(ws, message, scope)


def call(ws, name, arguments=None, scope=None):
    return request(ws, "tools/call", {"name": name, "arguments": arguments or {}}, scope=scope)["result"]


def payload(result):
    return json.loads(result["content"][0]["text"])


JOURNAL = {
    "action": "post_journal",
    "params": {"date": "2026-12-01", "description": "AI journal proposal", "splits": [
        {"account": "Operating bank", "amount": "125.00", "memo": "debit"},
        {"account": "Sales", "amount": "-125.00", "memo": "credit"},
    ]},
    "reason": "Two lines seen on the statement",
    "confidence": 0.92,
}


class ExtendedMcpToolTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "M.aera", "MCP Extended", ControlledLedgerEngine())

    def test_default_scope_still_exposes_only_the_three_core_tools(self):
        listed = request(self.ws, "tools/list")["result"]["tools"]
        self.assertEqual([tool["name"] for tool in listed], ["get_context", "propose_actions", "list_proposals"])
        refused = call(self.ws, "get_accounts")
        self.assertTrue(refused.get("isError"))
        self.assertIn("may not use get_accounts", refused["content"][0]["text"])

    def test_all_scope_enables_read_tools_and_keeps_them_read_only(self):
        scope = mcp_server.Scope.from_environ({"AERA_MCP_TOOLS": "all"})
        listed = request(self.ws, "tools/list", scope=scope)["result"]["tools"]
        self.assertEqual([tool["name"] for tool in listed],
                         ["get_context", "propose_actions", "list_proposals", "get_accounts",
                          "get_bank_lines", "get_report"])
        accounts = payload(call(self.ws, "get_accounts", scope=scope))
        names = {row["name"]: row for row in accounts["accounts"]}
        self.assertIn("Operating bank", names)
        self.assertEqual(names["Operating bank"]["type"], "BANK")
        self.assertFalse(names["Operating bank"]["placeholder"])
        self.assertEqual(accounts["count"], len(accounts["accounts"]))

        bank = payload(call(self.ws, "get_bank_lines", scope=scope))
        self.assertEqual(bank, {"lines": [], "count": 0, "total": 0, "truncated": False})
        bad_status = call(self.ws, "get_bank_lines", {"status": "made-up"}, scope=scope)
        self.assertTrue(bad_status.get("isError"))
        bad_limit = call(self.ws, "get_bank_lines", {"limit": 0}, scope=scope)
        self.assertTrue(bad_limit.get("isError"))

        report = payload(call(self.ws, "get_report", {"kind": "profit_and_loss", "start": "2026-01-01",
                                                      "end": "2026-12-31"}, scope=scope))
        self.assertEqual(report["kind"], "profit_and_loss")
        self.assertEqual(report["start"], "2026-01-01")
        self.assertIsInstance(report["rows"], list)
        self.assertIn("state", report)

    def test_read_tool_scopes_can_be_narrowed_and_invalid_arguments_refused(self):
        scope = mcp_server.Scope(tools=["get_report"])
        listed = request(self.ws, "tools/list", scope=scope)["result"]["tools"]
        self.assertEqual([tool["name"] for tool in listed], ["get_report"])
        for arguments in ({"kind": "not_a_report", "start": "2026-01-01", "end": "2026-12-31"},
                          {"kind": "profit_and_loss", "start": "2026-13-01", "end": "2026-12-31"},
                          {"kind": "profit_and_loss", "start": "2026-01-01"},
                          {"kind": "profit_and_loss", "start": "2026-01-01", "end": "2026-12-31", "extra": 1}):
            with self.subTest(arguments=arguments):
                failed = call(self.ws, "get_report", arguments, scope=scope)
                self.assertTrue(failed.get("isError"), failed)
        self.assertNotIn("isError", call(self.ws, "get_report", {
            "kind": "balance_sheet", "start": "2026-01-01", "end": "2026-12-31"}, scope=scope))

    def test_initialize_announces_propose_only_contract_and_ping_works(self):
        init = request(self.ws, "initialize", {"protocolVersion": "2024-11-05"})["result"]
        self.assertIn("propose", init["instructions"])
        self.assertIn("No tool can approve or post", init["instructions"])
        self.assertEqual(init["capabilities"], {"tools": {}})
        self.assertEqual(request(self.ws, "ping")["result"], {})
        self.assertEqual(request(self.ws, "unknown/method")["error"]["code"], -32601)


class ExtendedMcpProposalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "P.aera", "MCP Proposals", ControlledLedgerEngine())
        self.scope = mcp_server.Scope.from_environ({"AERA_MCP_TOOLS": "all"})

    def test_journal_is_pending_until_a_person_approves_then_posts_once(self):
        before = len(services.read_accounts(self.ws)["postings"])
        made = call(self.ws, "propose_actions", {"items": [JOURNAL]}, scope=self.scope)
        self.assertNotIn("isError", made)
        waiting = payload(made)["waiting_for_approval"]
        self.assertEqual(len(waiting), 1)
        self.assertEqual(len(services.read_accounts(self.ws)["postings"]), before)
        row = next(r for r in ai_actions.proposals(self.ws) if r["id"] == waiting[0])
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["source"], "AI client")
        self.assertEqual(row["confidence"], 0.92)
        self.assertEqual(row["params"]["splits"][0]["amount"], "125.00")
        self.assertEqual(row["params"]["splits"][1]["amount"], "-125.00")
        self.assertNotIn("approve", mcp_server.ALL_TOOL_NAMES)
        approved = ai_actions.approve(self.ws, waiting[0])
        self.assertEqual(approved["status"], "done", approved["result"])
        postings = services.read_accounts(self.ws)["postings"]
        self.assertEqual(len(postings), before + 1)
        self.assertEqual(postings[-1]["description"], "AI journal proposal")
        with self.assertRaises(ai_actions.ActionError):
            ai_actions.approve(self.ws, waiting[0])
        self.assertEqual(len(services.read_accounts(self.ws)["postings"]), before + 1)

    def test_bad_journals_are_refused_before_any_proposal_is_saved(self):
        cases = {
            "unbalanced": {"date": "2026-12-01", "description": "Bad", "splits": [
                {"account": "Operating bank", "amount": "125.00"},
                {"account": "Sales", "amount": "-125.01"}]},
            "unknown account": {"date": "2026-12-01", "description": "Bad", "splits": [
                {"account": "Operating bank", "amount": "10.00"},
                {"account": "Imaginary income", "amount": "-10.00"}]},
            "zero split": {"date": "2026-12-01", "description": "Bad", "splits": [
                {"account": "Operating bank", "amount": "0"},
                {"account": "Sales", "amount": "0"}]},
            "too many decimals": {"date": "2026-12-01", "description": "Bad", "splits": [
                {"account": "Operating bank", "amount": "10.001"},
                {"account": "Sales", "amount": "-10.001"}]},
            "boolean amount": {"date": "2026-12-01", "description": "Bad", "splits": [
                {"account": "Operating bank", "amount": True},
                {"account": "Sales", "amount": False}]},
            "one split": {"date": "2026-12-01", "description": "Bad", "splits": [
                {"account": "Operating bank", "amount": "10.00"}]},
            "bad date": {"date": "12/01/2026", "description": "Bad", "splits": JOURNAL["params"]["splits"]},
            "extra split field": {"date": "2026-12-01", "description": "Bad", "splits": [
                {"account": "Operating bank", "amount": "10.00", "other": "x"},
                {"account": "Sales", "amount": "-10.00"}]},
        }
        for label, params in cases.items():
            with self.subTest(label=label):
                result = call(self.ws, "propose_actions", {"items": [dict(JOURNAL, params=params)]},
                              scope=self.scope)
                self.assertTrue(result.get("isError"), result)
                self.assertEqual(ai_actions.proposals(self.ws), [])

    def test_bad_confidence_and_unknown_proposal_fields_are_refused(self):
        for bad in (dict(JOURNAL, confidence=1.5), dict(JOURNAL, confidence="high"),
                    dict(JOURNAL, confidence=True), dict(JOURNAL, extra="field")):
            with self.subTest(bad=bad):
                result = call(self.ws, "propose_actions", {"items": [bad]}, scope=self.scope)
                self.assertTrue(result.get("isError"), result)
                self.assertEqual(ai_actions.proposals(self.ws), [])

    def test_action_scope_filters_context_and_refuses_a_journal_batch(self):
        scope = mcp_server.Scope(tools=["get_context", "propose_actions"], actions=["add_customer_or_vendor"])
        context = payload(call(self.ws, "get_context", scope=scope))
        self.assertEqual(list(context["actions"]), ["add_customer_or_vendor"])
        refused = call(self.ws, "propose_actions", {"items": [JOURNAL]}, scope=scope)
        self.assertTrue(refused.get("isError"))
        self.assertIn("may not propose post_journal", refused["content"][0]["text"])
        self.assertEqual(ai_actions.proposals(self.ws), [])
        vendor = {"action": "add_customer_or_vendor", "params": {"kind": "vendor", "name": "AI Supply"},
                  "reason": "Seen twice"}
        self.assertNotIn("isError", call(self.ws, "propose_actions", {"items": [vendor]}, scope=scope))

    def test_multi_line_bank_categorisation_proposal_validates_accounts_and_is_pending(self):
        item = {"action": "categorise_bank_lines", "params": {"lines": [
            {"line_id": "bank-1", "account": "Operating expenses", "confidence": 0.8},
            {"line_id": "bank-2", "account": "Sales"}]}, "reason": "Categorise reviewed statement"}
        result = call(self.ws, "propose_actions", {"items": [item]}, scope=self.scope)
        self.assertNotIn("isError", result)
        row = ai_actions.proposals(self.ws)[0]
        self.assertEqual(row["status"], "pending")
        self.assertEqual(len(row["params"]["lines"]), 2)
        self.assertEqual(row["params"]["lines"][0]["confidence"], 0.8)
        bad = {"action": "categorise_bank_lines", "params": {"lines": [
            {"line_id": "bank-1", "account": "No such account"}]}, "reason": "x"}
        refused = call(self.ws, "propose_actions", {"items": [bad]}, scope=self.scope)
        self.assertTrue(refused.get("isError"))
        self.assertIn("No such account", refused["content"][0]["text"])

    def test_duplicate_approval_does_not_post_twice(self):
        waiting = payload(call(self.ws, "propose_actions", {"items": [JOURNAL]}, scope=self.scope))["waiting_for_approval"]
        before = len(services.read_accounts(self.ws)["postings"])
        ai_actions.approve(self.ws, waiting[0])
        with self.assertRaises(ai_actions.ActionError):
            ai_actions.approve(self.ws, waiting[0])
        self.assertEqual(len(services.read_accounts(self.ws)["postings"]), before + 1)
        pending = [r for r in ai_actions.proposals(self.ws) if r["status"] == "pending"]
        self.assertEqual(pending, [])


if __name__ == "__main__":
    unittest.main()
