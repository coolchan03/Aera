"""Bank and card reconciliation with permanent reports.

A finished reconciliation is stored once and can never be edited or deleted
(the company file refuses it). Each report keeps a snapshot of every cleared
and outstanding item. When a later reconciliation is prepared, every item from
earlier reports is compared with the native book, and anything changed,
removed or newly back-dated into a reconciled period is listed as an error or
warning in that new report.
"""
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
import hashlib
import json
from uuid import uuid4

from .ledger import LedgerView, money, parse_money

RECONCILABLE = frozenset({"BANK", "CASH", "CREDIT", "ASSET", "LIABILITY"})


class ReconciliationError(ValueError):
    pass


@dataclass(frozen=True)
class Finding:
    severity: str          # "error" or "warning"
    code: str
    split_id: str
    statement_date: str
    message: str
    was: dict
    now: dict | None

    @property
    def key(self):
        state = json.dumps(self.now, sort_keys=True) if self.now is not None else "removed"
        return f"{self.code}:{self.split_id}:{hashlib.sha256(state.encode()).hexdigest()[:16]}"

    def as_dict(self):
        return {"severity": self.severity, "code": self.code, "split_id": self.split_id,
                "statement_date": self.statement_date, "message": self.message,
                "was": self.was, "now": self.now, "key": self.key}


def _snapshot(transaction, split):
    return {"split_id": split.split_id, "transaction_id": transaction.transaction_id,
            "account_id": split.account_id, "posted_on": transaction.posted_on.isoformat(),
            "value": money(split.value), "description": transaction.description, "memo": split.memo}


def changes_since_reconciled(ledger: LedgerView, reports):
    """Compare every earlier report with the native book as it is now."""
    findings = []
    ordered = sorted((r["content"] if "content" in r else r for r in reports),
                     key=lambda c: (c["account_id"], c["statement_date"]))
    account_known = {}  # items seen by this or an earlier report of the same account
    for content in ordered:
        statement = content["statement_date"]
        known = account_known.setdefault(content["account_id"], set())
        for group in ("cleared", "outstanding"):
            for was in content.get(group, ()):
                known.add(was["split_id"])
                found = ledger.split(was["split_id"])
                if found is None:
                    if group == "cleared":
                        findings.append(Finding("error", "reconciled.removed", was["split_id"], statement,
                                                "A reconciled item was deleted after reconciliation.", was, None))
                    else:
                        findings.append(Finding("warning", "outstanding.removed", was["split_id"], statement,
                                                "An outstanding item was deleted.", was, None))
                    continue
                now = _snapshot(*found)
                if now == was:
                    continue
                money_moved = (now["account_id"] != was["account_id"] or now["value"] != was["value"])
                date_crossed = (now["posted_on"] > statement) != (was["posted_on"] > statement)
                if group == "cleared":
                    if money_moved or date_crossed:
                        findings.append(Finding("error", "reconciled.changed", was["split_id"], statement,
                                                "The amount, account or date of a reconciled item changed "
                                                "after reconciliation.", was, now))
                    else:
                        findings.append(Finding("warning", "reconciled.edited", was["split_id"], statement,
                                                "The description, memo or date of a reconciled item changed "
                                                "after reconciliation.", was, now))
                else:
                    findings.append(Finding("warning", "outstanding.changed", was["split_id"], statement,
                                            "An item outstanding at reconciliation was changed.", was, now))
        # Anything dated inside the reconciled period that the report never saw
        # was added (or back-dated) after the reconciliation.
        account_id = content["account_id"]
        for transaction, split in ledger.splits(account_id, None, date.fromisoformat(statement)):
            if split.split_id not in known:
                findings.append(Finding("error", "reconciled.period_added", split.split_id, statement,
                                        "An item was added to, or back-dated into, an already reconciled "
                                        "period.", {}, _snapshot(transaction, split)))
    # One finding per item and problem: report the oldest statement it affects.
    unique = {}
    for finding in findings:
        unique.setdefault((finding.code, finding.split_id), finding)
    return sorted(unique.values(), key=lambda f: (f.statement_date, f.severity, f.split_id))


def prepare(ledger: LedgerView, store, account_id, statement_date, ending_balance, cleared_split_ids):
    """Work out a reconciliation without saving anything."""
    account = ledger.accounts.get(account_id)
    if account is None or account.placeholder or account.account_type not in RECONCILABLE:
        raise ReconciliationError("Choose a bank, cash, card, asset or loan account.")
    if type(statement_date) is not date:
        raise ReconciliationError("Use a calendar statement date.")
    ending = parse_money(ending_balance)
    reports = store.list_reconciliations(account_id)
    last = reports[-1]["content"] if reports else None
    if last is not None and statement_date.isoformat() <= last["statement_date"]:
        raise ReconciliationError("This statement date is already reconciled.")
    beginning = parse_money(last["ending_balance"]) if last else Fraction(0)
    previously_cleared = {item["split_id"] for r in reports for item in r["content"]["cleared"]}
    candidates = {s.split_id: (t, s) for t, s in ledger.splits(account_id, None, statement_date)
                  if s.split_id not in previously_cleared}
    cleared_ids = list(dict.fromkeys(cleared_split_ids))
    unknown = [i for i in cleared_ids if i not in candidates]
    if unknown:
        raise ReconciliationError("Some cleared items are not open items of this account on or "
                                  "before the statement date: " + ", ".join(sorted(unknown)))
    cleared = [_snapshot(*candidates[i]) for i in cleared_ids]
    outstanding = [_snapshot(t, s) for i, (t, s) in sorted(candidates.items()) if i not in set(cleared_ids)]
    cleared_total = ledger.natural(account_id, sum((candidates[i][1].value for i in cleared_ids), Fraction(0)))
    difference = ending - (beginning + cleared_total)
    findings = changes_since_reconciled(ledger, reports)
    seen = {key for r in reports for key in r["content"].get("acknowledged", ())}
    return {
        "reconciliation_id": str(uuid4()), "account_id": account_id, "account": ledger.path(account_id),
        "statement_date": statement_date.isoformat(),
        "beginning_balance": money(beginning), "ending_balance": money(ending),
        "cleared_total": money(cleared_total), "difference": money(difference),
        "cleared": cleared, "outstanding": outstanding,
        "findings": [dict(f.as_dict(), previously_reported=f.key in seen) for f in findings],
        "previous_hash": reports[-1]["content_hash"] if reports else None,
    }


def finish(store, prepared, *, actor, acknowledge_findings=False):
    """Save a prepared reconciliation permanently."""
    if parse_money(prepared["difference"]) != 0:
        raise ReconciliationError("The statement does not match: difference is " + prepared["difference"] +
                                  ". Find the missing item or post an adjustment first.")
    new_errors = [f for f in prepared["findings"] if f["severity"] == "error" and not f["previously_reported"]]
    if new_errors and acknowledge_findings is not True:
        raise ReconciliationError(f"{len(new_errors)} reconciled item(s) changed since an earlier "
                                  "reconciliation. Review them and acknowledge to continue.")
    content = dict(prepared)
    content["acknowledged"] = [f["key"] for f in prepared["findings"]]
    return store.add_reconciliation(content, actor=actor)
