"""DRAFT (M13.03): loan payment splits against a lender statement.

A split says how one payment divides into interest and principal. It can be
manual (typed in), suggested (the schedule's own figures) or approved automatic
(a suggestion a named person approved). Only an approved automatic split may be
posted without a person typing it. Every split is compared to the lender
statement cent for cent; any difference is reported, never absorbed.
"""

from __future__ import annotations

from decimal import Decimal

KINDS = ("manual", "suggested", "approved_auto")


def suggested_split(schedule_row: dict) -> dict:
    return {"kind": "suggested", "interest": schedule_row["interest"],
            "principal": schedule_row["principal"], "approved_by": None}


def make_split(kind: str, interest: Decimal, principal: Decimal, approved_by: str | None = None) -> dict:
    if kind not in KINDS:
        raise ValueError("Unknown split kind")
    if kind == "approved_auto" and not (approved_by or "").strip():
        raise ValueError("An automatic split posts only after a named person approves it")
    return {"kind": kind, "interest": Decimal(interest), "principal": Decimal(principal),
            "approved_by": (approved_by or None)}


def can_post(split: dict) -> bool:
    if split["kind"] == "manual":
        return True  # typed in by the person who posts it
    if split["kind"] == "approved_auto":
        return bool((split.get("approved_by") or "").strip())
    return False  # a bare suggestion is never posted on its own


def compare_to_statement(split: dict, statement: dict) -> dict:
    """Cent-for-cent comparison. diff = split minus statement for each part."""
    d_int = Decimal(split["interest"]) - Decimal(statement["interest"])
    d_prin = Decimal(split["principal"]) - Decimal(statement["principal"])
    return {"interest_diff": d_int, "principal_diff": d_prin, "matches": d_int == 0 and d_prin == 0}
