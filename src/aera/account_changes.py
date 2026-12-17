"""Validated account create and update requests. Shared by the company service and the native worker.

Only name, code, description, account type and parent are changeable. Moves between parents,
placeholder changes and deletion are not implemented and are refused by the caller.
"""
import re

from aera.validation import _native_text

EDITABLE_TYPES = ("ASSET", "BANK", "CASH", "CREDIT", "RECEIVABLE", "LIABILITY", "PAYABLE",
                  "EQUITY", "INCOME", "EXPENSE")
_HEX32 = re.compile(r"[0-9a-f]{32}")
_UPDATABLE = {"name", "code", "description", "account_type"}


def _text(value, label, limit, *, required):
    if not isinstance(value, str) or not _native_text(value) or len(value) > limit:
        raise ValueError(f"{label} must be text of at most {limit} characters.")
    if required and not value.strip():
        raise ValueError(f"{label} is required.")
    return value.strip()


def _account_type(value):
    if value not in EDITABLE_TYPES:
        raise ValueError("Account type must be one of: " + ", ".join(EDITABLE_TYPES) + ".")
    return value


def _identity(value, label):
    if not isinstance(value, str) or not _HEX32.fullmatch(value) or value == "0" * 32:
        raise ValueError(f"{label} must be a native account identity.")
    return value


def create_spec(name, *, account_type, parent_id, code="", description="", placeholder=False):
    if type(placeholder) is not bool:
        raise ValueError("Placeholder must be true or false.")
    return {"name": _text(name, "Account name", 200, required=True),
            "code": _text(code, "Account code", 50, required=False),
            "description": _text(description, "Description", 500, required=False),
            "account_type": _account_type(account_type),
            "parent_id": _identity(parent_id, "Parent account"),
            "placeholder": placeholder}


def update_changes(changes):
    if not isinstance(changes, dict) or not changes:
        raise ValueError("An account edit needs at least one changed field.")
    if set(changes) - _UPDATABLE:
        raise ValueError("Only name, code, description and account type can be edited.")
    out = {}
    if "name" in changes:
        out["name"] = _text(changes["name"], "Account name", 200, required=True)
    if "code" in changes:
        out["code"] = _text(changes["code"], "Account code", 50, required=False)
    if "description" in changes:
        out["description"] = _text(changes["description"], "Description", 500, required=False)
    if "account_type" in changes:
        out["account_type"] = _account_type(changes["account_type"])
    return out


def account_identity(value):
    return _identity(value, "Account")
