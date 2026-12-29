"""Statement-page review: compare read statement rows with saved bank lines, apply reviewed corrections.

A correction goes through the same rules as Bank review's Edit line (aera.bank_lines.BankLineBook.edit_line):
only unmatched or categorised lines can change, the fingerprint is recomputed, status and category stay, and
no ledger entry is created or changed. A successful correction also writes one audit record in the company
file's "statement_reviews" record group in the same save as the bank line, so the before/after values, the
actor, the reason and the statement evidence stay together. Nothing here posts.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera import security
from aera.bank_lines import BankLineError
from aera.company_records import load_state
from aera.records_store import encode_records

GROUP = "statement_reviews"
_REVIEW_FIELDS = ("date", "amount", "description")


class StatementReviewError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _money(value):
    return format(Decimal(str(value)), "f")


def _text(value):
    return "" if value is None else str(value).strip()


def _provider_page(provider_id):
    parts = str(provider_id or "").split(":")
    if len(parts) == 4 and parts[0] == "pdf" and parts[1].isdigit():
        return int(parts[1])
    return None


def _saved_line_dict(line):
    if isinstance(line, dict):
        return {"provider_id": str(line.get("provider_id", "")), "date": str(line.get("date", "")),
                "amount": _money(line.get("amount", "0")), "description": str(line.get("description", "")),
                "fingerprint": str(line.get("fingerprint", "")), "status": str(line.get("status", "")),
                "category_account_id": line.get("category_account_id"),
                "command_id": line.get("command_id")}
    return {"provider_id": line.provider_id, "date": line.date, "amount": _money(line.amount),
            "description": line.description, "fingerprint": line.fingerprint, "status": line.status,
            "category_account_id": getattr(line, "category_account_id", None),
            "command_id": getattr(line, "command_id", None)}


def _saved_lines(saved_lines):
    if saved_lines is None:
        return []
    if hasattr(saved_lines, "lines"):
        rows = saved_lines.lines
    elif isinstance(saved_lines, dict):
        rows = saved_lines.get("lines", [])
    else:
        rows = saved_lines
    return [_saved_line_dict(row) for row in rows]


def _statement_line_dict(line):
    if not isinstance(line, dict):
        raise StatementReviewError("Each statement line must be an object.")
    amount = line.get("amount", "")
    try:
        amount_text = _money(amount) if amount not in ("", None) else ""
    except (InvalidOperation, ValueError, TypeError):
        amount_text = str(amount)
    flags = line.get("flags") or ()
    if isinstance(flags, str):
        flags = (flags,)
    page = line.get("page")
    try:
        page = int(page) if page not in (None, "") else None
    except (TypeError, ValueError):
        page = None
    try:
        confidence = float(line.get("confidence")) if line.get("confidence") not in (None, "") else None
    except (TypeError, ValueError):
        confidence = None
    out = {"date": _text(line.get("date")), "description": _text(line.get("description")),
           "amount": amount_text, "page": page, "flags": [str(flag) for flag in flags],
           "confidence": confidence}
    if line.get("provider_id"):
        out["provider_id"] = str(line["provider_id"])
    if line.get("running_balance") not in (None, ""):
        out["running_balance"] = _text(line.get("running_balance"))
    return out


def _differences(statement, saved):
    """Field names whose reviewed statement value differs from the saved bank line."""
    out = []
    for field in _REVIEW_FIELDS:
        if field == "amount":
            try:
                different = Decimal(statement["amount"]) != Decimal(saved["amount"])
            except (InvalidOperation, ValueError):
                different = statement["amount"] != saved["amount"]
        else:
            different = statement[field] != saved[field]
        if different:
            out.append(field)
    return out


def _candidate_for(statement, saved, used):
    """Pick a saved line to compare with. Pairing is for diagnostics only; corrections name provider_id."""
    explicit = statement.get("provider_id")
    if explicit:
        return next((item for item in saved if item["provider_id"] == explicit), None)
    available = [item for item in saved if item["provider_id"] not in used]
    if not available:
        return None

    def same(field, item):
        if field == "amount":
            try:
                return Decimal(statement["amount"]) == Decimal(item["amount"])
            except (InvalidOperation, ValueError):
                return False
        return statement[field] == item[field]

    exact = [item for item in available if all(same(field, item) for field in _REVIEW_FIELDS)]
    if len(exact) == 1:
        return exact[0]
    page_equal = statement.get("page")
    pools = []
    for fields in (("date", "amount"), ("date", "description"), ("amount", "description")):
        pool = [item for item in available if all(same(field, item) for field in fields)
                and (page_equal is None or _provider_page(item["provider_id"]) in (None, page_equal))]
        if len(pool) == 1:
            pools.append(pool[0])
    return pools[0] if pools else None


def diagnose_statement(statement, saved_lines, *, page=None):
    """Compare statement rows with saved bank lines without writing anything.

    ``statement`` is a dict from ocr.statement_lines_report (or a list of line dicts). ``saved_lines`` is a
    BankLineBook, its saved dict form or a list of lines. Each paired row reports the differing fields
    (date, amount, description), unresolved flags and low-confidence flags. Saved lines on the chosen page
    that no statement row paired with are listed under ``missing_from_statement``. No row is changed.
    """
    unresolved_input = []
    if isinstance(statement, dict):
        lines = list(statement.get("lines") or [])
        unresolved_input = list(statement.get("unresolved") or [])
    else:
        lines = list(statement or [])
    try:
        page_filter = int(page) if page not in (None, "") else None
    except (TypeError, ValueError):
        page_filter = None
    saved = _saved_lines(saved_lines)
    if page_filter is not None:
        saved = [item for item in saved if _provider_page(item["provider_id"]) == page_filter]
    used = set()
    rows = []
    for index, raw in enumerate(lines):
        row = _statement_line_dict(raw)
        if page_filter is not None and row.get("page") is not None and row["page"] != page_filter:
            continue
        candidate = _candidate_for(row, saved, used)
        if candidate is not None:
            used.add(candidate["provider_id"])
            differences = _differences(row, candidate)
        else:
            differences = []
        unresolved = list(row.get("flags") or [])
        if candidate is None:
            status = "missing_in_books"
        elif differences:
            status = "mismatch"
        elif unresolved:
            status = "needs_review"
        else:
            status = "match"
        rows.append({"index": index, "page": row.get("page"), "statement": row, "saved": candidate,
                     "matched_provider_id": None if candidate is None else candidate["provider_id"],
                     "differences": differences, "unresolved": unresolved, "status": status})
    unresolved_rows = []
    for raw in unresolved_input:
        if not isinstance(raw, dict):
            continue
        try:
            row_page = int(raw.get("page")) if raw.get("page") not in (None, "") else None
        except (TypeError, ValueError):
            row_page = None
        if page_filter is not None and row_page is not None and row_page != page_filter:
            continue
        unresolved_rows.append({"page": row_page, "line": raw.get("line"), "text": str(raw.get("text", "")),
                                "reason": str(raw.get("reason", "")),
                                "flags": [str(flag) for flag in (raw.get("flags") or ["unresolved"])]})
    missing = [item for item in saved if item["provider_id"] not in used]
    counts = {
        "rows": len(rows),
        "match": sum(1 for row in rows if row["status"] == "match"),
        "mismatch": sum(1 for row in rows if row["status"] == "mismatch"),
        "needs_review": sum(1 for row in rows if row["status"] == "needs_review"),
        "missing_in_books": sum(1 for row in rows if row["status"] == "missing_in_books"),
        "missing_from_statement": len(missing),
        "unresolved_rows": len(unresolved_rows),
    }
    return {"rows": rows, "unresolved_rows": unresolved_rows, "missing_from_statement": missing,
            "counts": counts, "page": page_filter}


def diagnose_saved(store, statement, *, page=None):
    """diagnose_statement over the company file's saved bank lines. Reads only; writes nothing."""
    book = load_state(store).get("bank_lines")
    return diagnose_statement(statement, [] if book is None else book, page=page)


def _statement_evidence(statement_line):
    if statement_line is None:
        return None
    if not isinstance(statement_line, dict):
        raise StatementReviewError("statement_line must be an object when given.")
    clean = _statement_line_dict(statement_line)
    for extra in ("text", "raw_text", "reason", "line"):
        if extra in statement_line:
            value = statement_line[extra]
            clean[extra] = str(value)[:500] if value is not None else ""
    return clean


def apply_reviewed_correction(store, provider_id, *, date=None, amount=None, description=None, actor, reason,
                              page=None, statement_line=None, flags=(), confidence=None):
    """Correct one saved bank line from a reviewed statement row and save an audit record with it.

    Only date, amount and/or description can change. The line must be unmatched or categorised: the same
    refusal applies to matched and posted lines as in Bank review. Status, category and ledger stay unchanged.
    Requires the "records" permission. An explicit actor and reason are required. The bank line and its
    history record are written in one save, so a refused correction writes neither.
    """
    actor_text, reason_text = _text(actor), _text(reason)
    if not actor_text:
        raise StatementReviewError("An explicit actor is required. Nothing was changed.")
    if not reason_text:
        raise StatementReviewError("A reason for the correction is required. Nothing was changed.")
    if date is None and amount is None and description is None:
        raise StatementReviewError("Give a date, amount or description to change. Nothing was changed.")
    security.permit(store.path, "records")
    state = load_state(store)
    book = state.get("bank_lines")
    if book is None:
        raise StatementReviewError("No saved bank lines exist in this company file. Nothing was changed.")
    try:
        before = book.line(provider_id)
    except BankLineError as error:
        raise StatementReviewError(f"{error}. Nothing was changed.") from None
    try:
        new_book = book.edit_line(provider_id, date=date, amount=amount, description=description)
    except BankLineError as error:
        raise StatementReviewError(f"{error}. Nothing was changed.") from None
    after = new_book.line(provider_id)
    if (before.date, before.amount, before.description) == (after.date, after.amount, after.description):
        raise StatementReviewError("The reviewed values are the same as the saved line. Nothing was changed.")
    evidence = _statement_evidence(statement_line)
    clean_flags = [str(flag) for flag in (flags or ())]
    if evidence is not None:
        clean_flags = list(dict.fromkeys(clean_flags + evidence.get("flags", [])))
    try:
        conf = float(confidence) if confidence not in (None, "") else (evidence or {}).get("confidence")
        conf = None if conf is None else round(float(conf), 4)
    except (TypeError, ValueError):
        conf = None
    review = {
        "review_id": uuid4().hex,
        "provider_id": provider_id,
        "page": page if page not in (None, "") else _provider_page(provider_id),
        "reviewed_at": _utc_now(),
        "actor": actor_text[:120],
        "reason": reason_text[:500],
        "before": _saved_line_dict(before),
        "after": _saved_line_dict(after),
        "statement": evidence,
        "flags": clean_flags,
        "confidence": conf,
        "ledger_changed": False,
    }
    history = list(state.get(GROUP) or [])
    history.append(review)
    state["bank_lines"] = new_book
    state[GROUP] = history
    store.save_records(encode_records(state))
    return {"line": _saved_line_dict(after), "review": deepcopy(review)}


def review_history(store, provider_id=None):
    """Saved correction records in order, optionally for one bank line. A copy; changing it writes nothing."""
    rows = load_state(store).get(GROUP) or []
    if provider_id is not None:
        rows = [row for row in rows if row.get("provider_id") == provider_id]
    return deepcopy(list(rows))
