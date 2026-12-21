"""Validated account create, update, delete and chart-import requests. Shared by the company service
and the native worker.

Editable fields: name, code, description, account type, parent and placeholder. Rules:
- A move goes only under a placeholder (group) account or to the top level, never under the account
  itself or one of its descendants.
- An account with postings cannot become a placeholder, change its type or be deleted. A placeholder
  change to false is always allowed when the account is valid.
- Deletion needs an account with no child accounts and no postings. The root account is never deleted.
- A chart import creates new accounts only; existing accounts are never changed.
"""
import re

from aera.validation import _native_text

EDITABLE_TYPES = ("ASSET", "BANK", "CASH", "CREDIT", "RECEIVABLE", "LIABILITY", "PAYABLE",
                  "EQUITY", "INCOME", "EXPENSE")
_HEX32 = re.compile(r"[0-9a-f]{32}")
_UPDATABLE = {"name", "code", "description", "account_type", "parent_id", "placeholder"}
IMPORT_LIMIT = 500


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
        raise ValueError("Only name, code, description, account type, parent and placeholder can be edited.")
    out = {}
    if "name" in changes:
        out["name"] = _text(changes["name"], "Account name", 200, required=True)
    if "code" in changes:
        out["code"] = _text(changes["code"], "Account code", 50, required=False)
    if "description" in changes:
        out["description"] = _text(changes["description"], "Description", 500, required=False)
    if "account_type" in changes:
        out["account_type"] = _account_type(changes["account_type"])
    if "parent_id" in changes:
        out["parent_id"] = _identity(changes["parent_id"], "Parent account")
    if "placeholder" in changes:
        if type(changes["placeholder"]) is not bool:
            raise ValueError("Placeholder must be true or false.")
        out["placeholder"] = changes["placeholder"]
    return out


def import_rows(rows):
    """Validate parsed chart-import rows before parent codes are resolved. Each row has name,
    account_type, optional code, optional parent_code and optional placeholder (bool)."""
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError("A chart import needs at least one account row.")
    if len(rows) > IMPORT_LIMIT:
        raise ValueError(f"A chart import can add at most {IMPORT_LIMIT} accounts at a time.")
    out = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"Row {index}: each row must be an object.")
        unknown = set(row) - {"name", "code", "account_type", "parent_code", "placeholder", "description"}
        if unknown:
            raise ValueError(f"Row {index}: unknown column(s): " + ", ".join(sorted(unknown)) + ".")
        placeholder = row.get("placeholder", False)
        if type(placeholder) is not bool:
            raise ValueError(f"Row {index}: placeholder must be true or false.")
        parent_code = row.get("parent_code", "")
        if not isinstance(parent_code, str) or len(parent_code.strip()) > 50:
            raise ValueError(f"Row {index}: parent code must be text of at most 50 characters.")
        try:
            out.append({"name": _text(row.get("name"), f"Row {index}: account name", 200, required=True),
                        "code": _text(row.get("code", ""), f"Row {index}: account code", 50, required=False),
                        "description": _text(row.get("description", ""), f"Row {index}: description", 500,
                                             required=False),
                        "account_type": _account_type(row.get("account_type")),
                        "parent_code": parent_code.strip(),
                        "placeholder": placeholder})
        except ValueError as error:
            message = str(error)
            if message.startswith("Row "):
                raise
            raise ValueError(f"Row {index}: {message}") from None
    return out


def validate_import_specs(specs):
    """Validate the worker request for a chart import: rows resolved to an existing parent id or to an
    earlier imported row number (parent_row)."""
    if not isinstance(specs, (list, tuple)) or not specs:
        raise ValueError("A chart import needs at least one account row.")
    if len(specs) > IMPORT_LIMIT:
        raise ValueError(f"A chart import can add at most {IMPORT_LIMIT} accounts at a time.")
    out = []
    for index, spec in enumerate(specs):
        if not isinstance(spec, dict) or set(spec) - {"name", "code", "description", "account_type",
                                                      "placeholder", "parent_id", "parent_row"}:
            raise ValueError("Invalid chart import request.")
        placeholder = spec.get("placeholder")
        if type(placeholder) is not bool:
            raise ValueError("Placeholder must be true or false.")
        parent_id, parent_row = spec.get("parent_id"), spec.get("parent_row")
        if (parent_id is None) == (parent_row is None):
            raise ValueError("Each imported account needs exactly one parent reference.")
        if parent_row is not None and (type(parent_row) is not int or not (0 <= parent_row < index)):
            raise ValueError("An imported parent row must come earlier in the file.")
        if parent_id is not None:
            parent_id = _identity(parent_id, "Parent account")
        out.append({"name": _text(spec.get("name"), "Account name", 200, required=True),
                    "code": _text(spec.get("code", ""), "Account code", 50, required=False),
                    "description": _text(spec.get("description", ""), "Description", 500, required=False),
                    "account_type": _account_type(spec.get("account_type")),
                    "placeholder": placeholder, "parent_id": parent_id, "parent_row": parent_row})
    return out


def account_identity(value):
    return _identity(value, "Account")
