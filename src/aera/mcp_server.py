"""Lets an AI client (Model Context Protocol, over stdio) read names and propose actions.

    python -m aera.mcp_server path/to/company.aera

It can never approve or post: proposals wait in the app's AI assistant screen. A company with a password
reads it from AERA_COMPANY_PASSWORD; one with users needs AERA_USERNAME and AERA_PASSWORD.

The owner can narrow what the client may do. AERA_MCP_TOOLS lists the tools it may call
(get_context, propose_actions, list_proposals, and the opt-in get_accounts, get_bank_lines,
get_report; "all" enables every tool) and AERA_MCP_ACTIONS the actions it may propose; both default
to all core tools/actions. Anything outside them is neither listed nor run, and an unknown name
stops the server from starting.

Wire format: JSON-RPC 2.0 over newline-delimited stdio.  This works with OpenClaw, Atlas/Atlantis
and any MCP client that launches a stdio command.  No tool can approve or post a proposal.
"""
import json
import os
import sys
from datetime import date
from pathlib import Path

from aera import security
from aera.storage import CompanyStore
from aera.ui import ai_actions, services

CORE_TOOLS = [
    {"name": "get_context", "description": "Accounts, customers, vendors, uncategorised bank lines and the "
     "actions that can be proposed.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "propose_actions", "description": "Propose actions for the user to approve in Aera. Never posts.",
     "inputSchema": {"type": "object", "required": ["items"], "properties": {"items": {
         "type": "array", "items": {"type": "object", "required": ["action", "params"], "properties": {
             "action": {"type": "string"}, "params": {"type": "object"}, "reason": {"type": "string"},
             "confidence": {"type": "number", "minimum": 0, "maximum": 1}}}}}}},
    {"name": "list_proposals", "description": "Proposals and whether the user approved them.",
     "inputSchema": {"type": "object", "properties": {}}},
]

EXTRA_TOOLS = [
    {"name": "get_accounts", "description": "Chart of accounts with account_id, name, type and placeholder flag.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_bank_lines", "description": "Saved imported bank lines (no bank credentials). Optional status filter.",
     "inputSchema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["unmatched", "categorised", "matched", "posted"]},
         "limit": {"type": "integer", "minimum": 1, "maximum": 500}}}},
    {"name": "get_report", "description": "Run one report over saved postings and return its rows. Read only.",
     "inputSchema": {"type": "object", "required": ["kind", "start", "end"], "properties": {
         "kind": {"type": "string", "enum": ["profit_and_loss", "balance_sheet", "trial_balance",
                                            "general_ledger", "cash_flow", "by_customer", "by_vendor",
                                            "unemployment"]},
         "start": {"type": "string", "description": "YYYY-MM-DD"},
         "end": {"type": "string", "description": "YYYY-MM-DD"},
         "account": {"type": "string"}, "columns": {"type": "string"}}}},
]

TOOLS = CORE_TOOLS + EXTRA_TOOLS
ALL_TOOL_NAMES = frozenset(tool["name"] for tool in TOOLS)
CORE_TOOL_NAMES = frozenset(tool["name"] for tool in CORE_TOOLS)
REPORT_KINDS = frozenset(("profit_and_loss", "balance_sheet", "trial_balance", "general_ledger",
                          "cash_flow", "by_customer", "by_vendor", "unemployment"))


class Scope:
    """The tools and proposal actions one MCP connection may use.

    By default the three original core tools are available.  The extra read tools
    must be named explicitly in ``AERA_MCP_TOOLS`` (or ``Scope(tools=[...])``);
    ``AERA_MCP_TOOLS=all`` enables every tool.
    """

    def __init__(self, tools=None, actions=None):
        self.tools = frozenset(CORE_TOOL_NAMES if tools is None else tools)
        self.actions = frozenset(ai_actions.ACTIONS if actions is None else actions)
        unknown = sorted((self.tools - ALL_TOOL_NAMES) | (self.actions - set(ai_actions.ACTIONS)))
        if unknown:
            raise ValueError(f"unknown MCP tool or action: {', '.join(unknown)}")

    @classmethod
    def from_environ(cls, environ=os.environ):
        def names(key, *, all_names=None):
            text = environ.get(key)
            if text is None:
                return None
            text = text.strip()
            if all_names is not None and text in ("all", "*"):
                return sorted(all_names)
            return [part.strip() for part in text.split(",") if part.strip()]
        return cls(names("AERA_MCP_TOOLS", all_names=ALL_TOOL_NAMES), names("AERA_MCP_ACTIONS"))


def open_workspace(path, environ=os.environ):
    path = Path(path)
    workspace = services.open_company(path, password=environ.get("AERA_COMPANY_PASSWORD") or None)
    store = CompanyStore(path)
    if security.list_users(store):
        user = security.authenticate(store, environ.get("AERA_USERNAME", ""), environ.get("AERA_PASSWORD", ""))
        security.sign_in(path, user)
        security.permit(path, "ai")
    return workspace


def _require_access(workspace):
    """Refuse data access unless this connection is allowed to use the AI tools. A company with users
    needs a signed-in active user whose current role allows "ai"; a company with no users is owner mode."""
    store = CompanyStore(workspace.path)
    users = security.list_users(store)
    if not users:
        return
    session = security.current_user(workspace.path)
    if session is None:
        raise PermissionError("Sign in with a company user before using the AI connection. Nothing was read.")
    current = next((user for user in users if user["username"] == session[0]), None)
    if current is None or not current.get("active", True):
        raise PermissionError("This account is no longer active; sign in again. Nothing was read.")
    security.require_permission(current["role"], "ai")


def _iso_date(value, name):
    if not isinstance(value, str):
        raise ValueError(f"{name} must be YYYY-MM-DD.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"{name} must be a real date in YYYY-MM-DD form.") from None


def _get_accounts(workspace):
    data = services.read_accounts(workspace)
    types, names = data["types"], data["names"]
    placeholders = {a["account_id"]: bool(a.get("placeholder")) for a in (data.get("chart") or {}).get("accounts", ())}
    accounts = [{"account_id": identity, "name": names.get(identity, identity), "type": types[identity],
                 "placeholder": placeholders.get(identity, False)}
                for identity in sorted(types, key=lambda key: (str(names.get(key, key)).lower(), key))]
    return {"accounts": accounts, "count": len(accounts)}


def _get_bank_lines(workspace, arguments):
    status = arguments.get("status")
    if status is not None and status not in ("unmatched", "categorised", "matched", "posted"):
        raise ValueError("status must be unmatched, categorised, matched or posted.")
    limit = arguments.get("limit", 200)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be a whole number from 1 to 500.")
    book = services.banking_state(workspace).get("book")
    lines = [] if book is None else list(book.get("lines", ()))
    if status is not None:
        lines = [line for line in lines if line.get("status") == status]
    return {"lines": lines[:limit], "count": min(len(lines), limit), "total": len(lines),
            "truncated": len(lines) > limit}


def _get_report(workspace, arguments):
    if not isinstance(arguments, dict):
        raise ValueError("Arguments must be an object.")
    allowed = {"kind", "start", "end", "account", "columns"}
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        raise ValueError(f"Unknown arguments: {', '.join(unknown)}.")
    kind = arguments.get("kind")
    if kind not in REPORT_KINDS:
        raise ValueError("kind must be one of: " + ", ".join(sorted(REPORT_KINDS)) + ".")
    start = _iso_date(arguments.get("start"), "start")
    end = _iso_date(arguments.get("end"), "end")
    account = arguments.get("account")
    if account is not None and not isinstance(account, str):
        raise ValueError("account must be a text account id.")
    columns = arguments.get("columns", "total")
    if columns not in ("total", "years", "quarters", "months"):
        raise ValueError("columns must be total, years, quarters or months.")
    result = services.run_report(workspace, kind, start, end, account=account, columns=columns)
    rows = list(result.rows)
    limit = 2000
    payload = {"kind": result.kind, "title": result.title, "state": result.state,
               "reason": result.reason, "start": start, "end": end,
               "rows": rows[:limit], "truncated": len(rows) > limit}
    if result.kind == "general_ledger":
        payload["entries"] = services.report_entries(workspace, result.rows)
    if result.kind in ("by_customer", "by_vendor"):
        payload["documents"] = services.report_documents(workspace, start, end, result.kind)
    return payload


def _call_tool(workspace, name, arguments, scope):
    if name not in ALL_TOOL_NAMES:
        raise ValueError(f"unknown tool {name!r}")
    if name not in scope.tools:
        raise PermissionError(f"This connection may not use {name}.")
    if name == "get_context":
        out = ai_actions.context(workspace)
        out["actions"] = {key: value for key, value in out["actions"].items() if key in scope.actions}
        if "categorise_bank_line" not in scope.actions and "categorise_bank_lines" not in scope.actions:
            out.pop("uncategorised_bank_lines", None)
        return out
    if name == "propose_actions":
        items = arguments.get("items")
        if not isinstance(items, list) or not items:
            raise ValueError("items must be a non-empty list of actions.")
        refused = sorted({item.get("action") for item in items if isinstance(item, dict)
                          and item.get("action") not in scope.actions})
        if refused:
            raise PermissionError(f"This connection may not propose {', '.join(map(str, refused))}. "
                                  "Nothing was proposed.")
        made = ai_actions.submit(workspace, items, "AI client")
        return {"waiting_for_approval": [m["id"] for m in made]}
    if name == "list_proposals":
        return ai_actions.proposals(workspace)
    if name == "get_accounts":
        return _get_accounts(workspace)
    if name == "get_bank_lines":
        return _get_bank_lines(workspace, arguments)
    if name == "get_report":
        return _get_report(workspace, arguments)
    raise ValueError(f"unknown tool {name!r}")


def handle(workspace, message, scope=None):
    """One JSON-RPC message in, the reply (or None for a notification) out."""
    scope = scope or Scope()
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    method, identity = message.get("method"), message.get("id")
    if identity is None:
        return None

    def reply(result):
        return {"jsonrpc": "2.0", "id": identity, "result": result}

    if method == "initialize":
        return reply({"protocolVersion": message.get("params", {}).get("protocolVersion", "2024-11-05"),
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "aera", "version": "2"},
                      "instructions": "Aera tools only read data or propose actions for a person to approve. "
                                      "No tool can approve or post."})
    if method == "ping":
        return reply({})
    if method == "tools/list":
        try:
            _require_access(workspace)
        except (PermissionError, ValueError) as error:
            return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32001, "message": str(error)}}
        return reply({"tools": [tool for tool in TOOLS if tool["name"] in scope.tools]})
    if method != "tools/call":
        return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32601, "message": "unknown method"}}
    params = message.get("params") or {}
    try:
        _require_access(workspace)
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object.")
        out = _call_tool(workspace, name, arguments, scope)
    except (ValueError, PermissionError, TypeError, KeyError) as error:
        return reply({"content": [{"type": "text", "text": str(error)}], "isError": True})
    return reply({"content": [{"type": "text", "text": json.dumps(out)}]})


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m aera.mcp_server COMPANY.aera", file=sys.stderr)
        return 2
    try:
        scope = Scope.from_environ()
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    workspace = open_workspace(argv[0])
    for line in sys.stdin:
        try:
            message = json.loads(line)
            answer = handle(workspace, message, scope) if isinstance(message, dict) else None
        except ValueError:
            continue
        if answer is not None:
            print(json.dumps(answer), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
