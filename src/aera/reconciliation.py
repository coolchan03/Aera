"""Bank reconciliation checks. Pure exact-decimal logic; never forces a balance."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional


class ReconciliationError(ValueError):
    pass


@dataclass(frozen=True)
class Item:
    item_id: str
    amount: Decimal


@dataclass(frozen=True)
class Result:
    balanced: bool
    difference: Decimal  # ending - (beginning + cleared); zero only when it ties


@dataclass(frozen=True)
class Discrepancy:
    item_id: str
    kind: str  # "changed", "removed" or "late"


def _dec(value, name):
    if isinstance(value, bool) or not isinstance(value, (str, Decimal)):
        raise ReconciliationError(f"{name} must be a decimal string or Decimal")
    number = Decimal(value)
    if not number.is_finite():
        raise ReconciliationError(f"{name} must be finite")
    return number


def reconcile(beginning, ending, cleared):
    begin, end = _dec(beginning, "beginning"), _dec(ending, "ending")
    difference = end - (begin + sum((i.amount for i in cleared), Decimal("0")))
    return Result(difference == 0, difference)


def find_discrepancies(reconciled, current):
    """Compare items present at reconciliation time with the ledger now."""
    before = {i.item_id: i.amount for i in reconciled}
    after = {i.item_id: i.amount for i in current}
    found = []
    for item_id, amount in before.items():
        if item_id not in after:
            found.append(Discrepancy(item_id, "removed"))
        elif after[item_id] != amount:
            found.append(Discrepancy(item_id, "changed"))
    for item_id in after:
        if item_id not in before:
            found.append(Discrepancy(item_id, "late"))
    return found


@dataclass(frozen=True)
class TieOutIssue:
    code: str
    message: str


@dataclass(frozen=True)
class TieOut:
    difference: Decimal
    issues: tuple


def tie_out(statement_beginning, statement_ending, prior_reconciled_ending,
            book_beginning, cleared_amounts):
    """Tie a statement to prior reconciled ending and cleared items; never forces a balance."""
    begin = _dec(statement_beginning, "statement_beginning")
    end = _dec(statement_ending, "statement_ending")
    prior = _dec(prior_reconciled_ending, "prior_reconciled_ending")
    book = _dec(book_beginning, "book_beginning")
    cleared = [_dec(a, "cleared amount") for a in cleared_amounts]
    issues = []
    if begin != prior:
        issues.append(TieOutIssue("beginning.mismatch",
                                  "Statement beginning balance does not equal prior reconciled ending."))
    difference = end - (book + sum(cleared, Decimal("0")))
    if difference != 0:
        issues.append(TieOutIssue("ending.mismatch",
                                  "Cleared items do not tie the statement ending balance."))
    return TieOut(difference=difference, issues=tuple(issues))


@dataclass(frozen=True)
class ReconciliationRecord:
    sequence: int
    account_id: str
    statement_date: str
    ending_balance: Decimal
    difference: Decimal
    cleared_ids: tuple
    adjusted_beginning: Optional[Decimal] = None  # None for records made before change review existed
    changes: tuple = ()  # confirmed changes to posted transactions since the previous reconciliation
    reconciled_at: Optional[str] = None  # UTC ISO-8601 with offset; None for records made before it was stored
    beginning: Optional[Decimal] = None  # statement beginning balance as entered; None for older records


class ReconciliationHistory:
    """Explicit in-memory, append-only reconciliation history. Nothing is written to a book."""

    def __init__(self):
        self._records = []

    def record(self, account_id, statement_date, ending_balance, difference, cleared_ids, *,
               adjusted_beginning=None, changes=(), reconciled_at=None, beginning=None):
        ending = _dec(ending_balance, "ending_balance")
        diff = _dec(difference, "difference")
        adjusted = None if adjusted_beginning is None else _dec(adjusted_beginning, "adjusted_beginning")
        start = None if beginning is None else _dec(beginning, "beginning")
        stamp = None if reconciled_at is None else _utc_moment(reconciled_at, "reconciled_at")
        rec = ReconciliationRecord(max((r.sequence for r in self._records), default=0) + 1, account_id, statement_date,
                                   ending, diff, tuple(cleared_ids), adjusted, tuple(dict(c) for c in changes),
                                   stamp, start)
        self._records.append(rec)
        return rec

    def without_latest(self, account_id):
        """A copy with the newest record of one account removed."""
        latest = self.latest(account_id)
        history = type(self)()
        history._records = [r for r in self._records if r is not latest]
        return history

    def records(self, account_id):
        return tuple(r for r in self._records if r.account_id == account_id)

    def latest(self, account_id):
        matching = self.records(account_id)
        return matching[-1] if matching else None

    def to_dict(self):
        return {"records": [_record_to_dict(r) for r in self._records]}

    @classmethod
    def from_dict(cls, data):
        history = cls()
        for item in data["records"]:
            history._records.append(ReconciliationRecord(
                sequence=int(item["sequence"]), account_id=item["account_id"],
                statement_date=item["statement_date"],
                ending_balance=_dec(item["ending_balance"], "ending_balance"),
                difference=_dec(item["difference"], "difference"),
                cleared_ids=tuple(item["cleared_ids"]),
                adjusted_beginning=(None if item.get("adjusted_beginning") is None
                                    else _dec(item["adjusted_beginning"], "adjusted_beginning")),
                changes=tuple(dict(c) for c in item.get("changes", [])),
                reconciled_at=item.get("reconciled_at"),
                beginning=(None if item.get("beginning") is None else _dec(item["beginning"], "beginning"))))
        return history

    def to_json(self):
        import json
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_json(cls, text):
        import json
        return cls.from_dict(json.loads(text))


def _record_to_dict(r):
    out = {"sequence": r.sequence, "account_id": r.account_id,
           "statement_date": r.statement_date, "ending_balance": str(r.ending_balance),
           "difference": str(r.difference), "cleared_ids": list(r.cleared_ids)}
    if r.adjusted_beginning is not None:
        out["adjusted_beginning"] = str(r.adjusted_beginning)
        out["changes"] = [dict(c) for c in r.changes]
    if r.reconciled_at is not None:
        out["reconciled_at"] = r.reconciled_at
    if r.beginning is not None:
        out["beginning"] = str(r.beginning)
    return out


def _utc_moment(text, name):
    """A timestamp that must carry a UTC offset. Returned as the text stored, normalised to UTC."""
    from datetime import datetime, timedelta, timezone
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        raise ReconciliationError(f"{name} must be an ISO-8601 timestamp") from None
    if moment.utcoffset() != timedelta(0):
        raise ReconciliationError(f"{name} must be UTC with an explicit offset")
    return moment.astimezone(timezone.utc).isoformat()


def tie_out_rows(result, statement_ending):
    """Render a tie-out as labelled rows for a reconciliation report (strings, exact)."""
    end = _dec(statement_ending, "statement_ending")
    book_after = end - result.difference
    return [
        {"label": "Statement ending balance", "amount": str(end)},
        {"label": "Book balance after cleared items", "amount": str(book_after)},
        {"label": "Difference", "amount": str(result.difference)},
        {"label": "Issues", "amount": str(len(result.issues))},
    ]


def tie_out_from_rows(statement_beginning, statement_ending, prior_reconciled_ending,
                      book_beginning, rows):
    """Tie-out where cleared amounts come from report rows (each row has an amount)."""
    return tie_out(statement_beginning, statement_ending, prior_reconciled_ending,
                   book_beginning, [row["amount"] for row in rows])


_DISCREPANCY_LABELS = {
    "changed": "Amount changed after reconciliation",
    "removed": "Reconciled item removed or moved",
    "late": "Item added after reconciliation",
}


def discrepancy_rows(discrepancies):
    """Render find_discrepancies output as report rows."""
    return [{"item_id": d.item_id, "kind": d.kind, "label": _DISCREPANCY_LABELS[d.kind]}
            for d in discrepancies]


def _tie_to_dict(tie):
    if tie is None:
        return None
    return {"difference": str(tie.difference),
            "issues": [{"code": i.code, "message": i.message} for i in tie.issues]}


def reconciliation_report(history, account_id, tie, changes):
    """JSON-ready reconciliation report for one account. Nothing is invented: missing inputs stay None or empty."""
    return {
        "account_id": account_id,
        "history": [{"sequence": r.sequence, "statement_date": r.statement_date,
                     "ending_balance": str(r.ending_balance), "difference": str(r.difference),
                     "cleared_ids": list(r.cleared_ids)} for r in history.records(account_id)],
        "tie_out": _tie_to_dict(tie),
        "changes": [{"item_id": c.item_id, "kind": c.kind} for c in changes],
    }
