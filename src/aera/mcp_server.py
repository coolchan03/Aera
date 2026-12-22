"""Lets an AI client (Model Context Protocol, over stdio) read names and propose actions.

    python -m aera.mcp_server path/to/company.aera

It can never approve or post: proposals wait in the app's AI assistant screen. A company with a password
reads it from AERA_COMPANY_PASSWORD; one with users needs AERA_USERNAME and AERA_PASSWORD."""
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


def open_workspace(path, environ=os.environ):
    path = Path(path)
    workspace = services.open_company(path, password=environ.get("AERA_COMPANY_PASSWORD") or None)
    store = CompanyStore(path)
    if security.list_users(store):
        user = security.authenticate(store, environ.get("AERA_USERNAME", ""), environ.get("AERA_PASSWORD", ""))
        security.sign_in(path, user)
        security.permit(path, "ai")
    return workspace


def handle(workspace, message):
    """One JSON-RPC message in, the reply (or None for a notification) out."""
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
        return reply({"tools": TOOLS})
    if method != "tools/call":
        return {"jsonrpc": "2.0", "id": identity, "error": {"code": -32601, "message": "unknown method"}}
    params = message.get("params") or {}
    try:
        name, arguments = params.get("name"), params.get("arguments") or {}
        if name == "get_context":
            out = ai_actions.context(workspace)
        elif name == "propose_actions":
            made = ai_actions.submit(workspace, arguments.get("items"), "AI client")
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
    workspace = open_workspace(argv[0])
    for line in sys.stdin:
        try:
            message = json.loads(line)
            answer = handle(workspace, message) if isinstance(message, dict) else None
        except ValueError:
            continue
        if answer is not None:
            print(json.dumps(answer), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
