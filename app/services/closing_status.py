"""Closing-center status rules (redesign spec 19). Draft.

Pure functions: no database, no HTTP. A caller gathers the facts for each
closing activity from the books and from the reviewer's checklist, then asks
here for the status. An activity is only Completed when a reviewer has
explicitly ticked it off and nothing open is left; a missing fact never
counts as done.
"""

from dataclasses import dataclass

NOT_STARTED = "not_started"
IN_PROGRESS = "in_progress"
REQUIRES_REVIEW = "requires_review"
COMPLETED = "completed"

STATUS_LABELS = {
    NOT_STARTED: "Not Started",
    IN_PROGRESS: "In Progress",
    REQUIRES_REVIEW: "Requires Review",
    COMPLETED: "Completed",
}

# Activity ids in the order the spec lists them (section 19).
ACTIVITIES = (
    "bank_reconciliations",
    "ar_review",
    "ap_review",
    "adjusting_entries",
    "prepaid_schedules",
    "accrual_schedules",
    "depreciation",
    "loan_balances",
    "temporary_equity_closing",
    "financial_statement_review",
    "period_lock",
)


@dataclass(frozen=True)
class ActivityFacts:
    """What the books and the checklist say about one activity."""

    has_data: bool = False  # the books hold anything for this activity yet
    open_items: int = 0  # unreconciled items, unposted entries, and so on
    reviewed: bool = False  # a reviewer explicitly ticked the checklist item


def activity_status(facts: ActivityFacts) -> str:
    if facts.open_items < 0:
        raise ValueError("open_items cannot be negative")
    if not facts.has_data:
        return NOT_STARTED
    if facts.open_items > 0:
        return IN_PROGRESS
    if not facts.reviewed:
        return REQUIRES_REVIEW
    return COMPLETED


def closing_status(facts_by_activity: dict) -> dict:
    """Status for every known activity. Activities with no facts given are
    Not Started, never Completed. Unknown activity ids are rejected."""
    unknown = set(facts_by_activity) - set(ACTIVITIES)
    if unknown:
        raise ValueError("unknown closing activities: " + ", ".join(sorted(unknown)))
    return {
        name: activity_status(facts_by_activity.get(name, ActivityFacts()))
        for name in ACTIVITIES
    }


def period_ready_to_lock(statuses: dict) -> bool:
    """True only when every activity except the lock itself is Completed."""
    return all(
        statuses.get(name) == COMPLETED
        for name in ACTIVITIES
        if name != "period_lock"
    )
