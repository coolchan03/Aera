# DRAFT (M21.04): MCP tool calls are limited to granted scopes; sensitive actions
# additionally need a human authorization recorded for that exact call.

from __future__ import annotations

SENSITIVE = {"post_journal", "void_invoice", "delete_record", "export_company"}


class PermissionDenied(Exception):
    pass


def authorize_call(tool: str, granted_scopes: set[str], required_scope: str,
                   human_authorization: dict | None = None) -> None:
    if required_scope not in granted_scopes:
        raise PermissionDenied(f"scope {required_scope} not granted")
    if tool in SENSITIVE:
        if not human_authorization or human_authorization.get("tool") != tool \
                or not human_authorization.get("approved_by"):
            raise PermissionDenied(f"{tool} needs a recorded human authorization")
