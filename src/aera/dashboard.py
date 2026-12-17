"""Dashboard figures computed from saved postings with the existing report functions.

Pure functions: no file or engine access. With no postings the summary says so
(has_data False) and every figure is None, never zero.
"""
from decimal import Decimal

from aera import reports
from aera.reports import Split


def postings_to_splits(postings):
    """Convert saved posting records (see aera.postings) into report splits."""
    splits = []
    for posting in postings:
        for index, (account, value) in enumerate(posting["splits"]):
            splits.append(Split(split_id=f"{posting['command_id']}:{index}",
                                transaction_id=posting["command_id"],
                                date=posting["posted_on"], account=account,
                                amount=Decimal(str(value))))
    return splits


def dashboard_summary(postings, account_types, as_of, recent_limit=5):
    """Summary of the saved ledger up to as_of. Raises ValueError on unclassified accounts."""
    if not postings:
        return {"has_data": False, "as_of": as_of, "income": None, "expenses": None,
                "net_income": None, "balances": {}, "recent": []}
    splits = [s for s in postings_to_splits(postings)]
    in_scope = [s for s in splits if s.date <= as_of]
    try:
        pnl = reports.profit_and_loss(in_scope, account_types, as_of[:4] + "-01-01", as_of,
                                      source_revision=0)
        tb = reports.trial_balance(in_scope, as_of, source_revision=0)
    except reports.ReportError as error:
        raise ValueError(str(error)) from error
    income = sum((f.amount for f in pnl.income.values()), Decimal("0"))
    expenses = sum((f.amount for f in pnl.expenses.values()), Decimal("0"))
    recent = sorted((p for p in postings if p["posted_on"] <= as_of),
                    key=lambda p: (p["posted_on"], p["command_id"]))[-recent_limit:]
    return {"has_data": True, "as_of": as_of, "income": income, "expenses": expenses,
            "net_income": pnl.net_income,
            "balances": {a: f.amount for a, f in tb.balances.items()},
            "recent": [dict(p) for p in recent]}
