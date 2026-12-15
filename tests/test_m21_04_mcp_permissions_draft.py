"""DRAFT M21.04. Expected: read-only scope can call a read tool; an ungranted scope is
refused; a sensitive tool is refused without human approval and allowed with an approval
naming that same tool; an approval for a different tool does not carry over."""

import pytest

from app.services.mcp_permissions import PermissionDenied, authorize_call


def test_granted_read_call_is_allowed():
    authorize_call("list_accounts", {"read"}, "read")


def test_ungranted_scope_is_refused():
    with pytest.raises(PermissionDenied):
        authorize_call("list_accounts", {"read"}, "write")


def test_sensitive_call_needs_human_authorization():
    with pytest.raises(PermissionDenied):
        authorize_call("post_journal", {"write"}, "write")


def test_sensitive_call_allowed_with_matching_approval():
    authorize_call("post_journal", {"write"}, "write", {"tool": "post_journal", "approved_by": "Alex"})


def test_approval_for_other_tool_does_not_carry_over():
    with pytest.raises(PermissionDenied):
        authorize_call("post_journal", {"write"}, "write", {"tool": "void_invoice", "approved_by": "Alex"})
