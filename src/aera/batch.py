"""Deterministic validation for batch journal entry. Never writes to a native book."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class BatchIssue:
    code: str
    entry_id: str
    message: str


@dataclass(frozen=True)
class BatchReport:
    issues: tuple

    @property
    def ok(self):
        return not self.issues


def validate_batch(entries, known_accounts):
    issues = []
    if not entries:
        return BatchReport((BatchIssue("batch.empty", "", "Batch has no entries."),))
    seen = set()
    for entry in entries:
        eid = str(entry.get("id", ""))
        if eid in seen:
            issues.append(BatchIssue("entry.duplicate_id", eid, "Entry id appears more than once."))
        seen.add(eid)
        try:
            date.fromisoformat(entry.get("posted_on", ""))
        except (TypeError, ValueError):
            issues.append(BatchIssue("date.invalid", eid, "Posting date is not a valid ISO date."))
        total = Decimal("0")
        type_ok = True
        for account, value in entry.get("splits", ()):
            if type(value) is not Decimal:
                issues.append(BatchIssue("amount.type", eid, "Amounts must be Decimal."))
                type_ok = False
                continue
            if account not in known_accounts:
                issues.append(BatchIssue("account.unknown", eid, f"Unknown account {account!r}."))
            total += value
        if type_ok and total != 0:
            issues.append(BatchIssue("entry.unbalanced", eid, "Entry splits do not sum to zero."))
    return BatchReport(tuple(issues))
