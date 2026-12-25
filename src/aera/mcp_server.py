"""Lets an AI client (Model Context Protocol, over stdio) read names and propose actions.

    python -m aera.mcp_server path/to/company.aera

It can never approve or post: proposals wait in the app's AI assistant screen. A company with a password
reads it from AERA_COMPANY_PASSWORD; one with users needs AERA_USERNAME and AERA_PASSWORD.

The owner can narrow what the client may do. AERA_MCP_TOOLS lists the tools it may call (get_context,
propose_actions, list_proposals) and AERA_MCP_ACTIONS the actions it may propose; both default to all.
Anything outside them is neither listed nor run, and an unknown name stops the server from starting."""
import json
import os
import sys
from pathlib import Path

from aera import security
from aera.storage import CompanyStore
from aera.ui import ai_actions, services

TOOLS = [
    {"name": "get_context", "description": "Accounts, customers, vendors, uncategorised bank lines and the "
     "actions that can be proposed.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "propose_actions", "description": "Propose actions for the user to approve in Aera.",
     "inputSchema": {"type": "object", "required": ["items"], "properties": {"items": {
         "type": "array", "items": {"type": "object", "required": ["action", "params"], "properties": {
             "action": {"type": "string"}, "params": {"type": "object"}, "reason": {"type": "string"}}}}}}},
    {"name": "list_proposals", "description": "Proposals and whether the user approved them.",
     "inputSchema": {"type": "object", "properties": {}}},
]


class Scope:
    """The tools and proposal actions one MCP connection may use."""

    def __init__(self, tools=None, actions=None):
        known_tools = {tool["name"] for tool in TOOLS}
        self.tools = frozenset(known_tools if tools is None else tools)
        self.actions = frozenset(ai_actions.ACTIONS if actions is None else actions)
        unknown = sorted((self.tools - known_tools) | (self.actions - set(ai_actions.ACTIONS)))
        if unknown:
            raise ValueError(f"unknown MCP tool or action: {', '.join(unknown)}")

    @classmethod
    def from_environ(cls, environ=os.environ):
        def names(key):
            text = environ.get(key)
            return None if text is None else [part.strip() for part in text.split(",") if part.strip()]
        return cls(names("AERA_MCP_TOOLS"), names("AERA_MCP_ACTIONS"))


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


def handle(workspace, message, scope=None):
    """One JSON-RPC message in, the reply (or None for a notification) out."""
    scope = scope or Scope()
    method, identity = message.get("method"), message.get("id")
    if identity is None:
        return None

    def reply(result):
        return {"jsonrpc": "2.0", "id": identity, "result": result}

    if method == "initialize":
        return reply({"protocolVersion": message.get("params", {}).get("protocolVersion", "2024-11-05"),
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "aera", "version": "1"}})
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
        name, arguments = params.get("name"), params.get("arguments") or {}
        if name in {tool["name"] for tool in TOOLS} and name not in scope.tools:
            raise PermissionError(f"This connection may not use {name}.")
        if name == "get_context":
            out = ai_actions.context(workspace)
            out["actions"] = {key: value for key, value in out["actions"].items() if key in scope.actions}
            if "categorise_bank_line" not in scope.actions:
                out.pop("uncategorised_bank_lines", None)
        elif name == "propose_actions":
            items = arguments.get("items")
            refused = sorted({item.get("action") for item in items if isinstance(item, dict)
                              and item.get("action") not in scope.actions}) if isinstance(items, list) else []
            if refused:
                raise PermissionError(f"This connection may not propose {', '.join(map(str, refused))}. "
                                      "Nothing was proposed.")
            made = ai_actions.submit(workspace, items, "AI client")
            out = {"waiting_for_approval": [m["id"] for m in made]}
        elif name == "list_proposals":
            out = ai_actions.proposals(workspace)
        else:
            raise ValueError(f"unknown tool {name!r}")
    except (ValueError, PermissionError) as error:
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
