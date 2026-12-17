"""Group reports driven by one fund definition set: HOA period close (owner balances and reserve
fund) and nonprofit fund, restriction and donor reporting. Scope is the reports only; GASB and
association-law rules are not applied. All amounts are exact Decimals supplied by the caller.
"""
from decimal import Decimal, ROUND_HALF_UP

from aera.funds import (FundError, FundLine, donor_restricted_report, fund_balances,
                        restriction_totals)

CENT = Decimal("0.01")


def hoa_period_close(ledger, period, funds, reserve_fund_id, reserve_share, reserve_spending):
    """Owner balances from the OwnerLedger; reserve contributions are the caller's share of the
    period's assessments; reserve balance = contributions - spending. Negative balance is flagged."""
    if reserve_fund_id not in {f.fund_id for f in funds}:
        raise FundError(f"reserve fund {reserve_fund_id!r} is not in the definition set")
    if not isinstance(reserve_share, Decimal) or not reserve_share.is_finite() \
            or not Decimal("0") <= reserve_share <= Decimal("1"):
        raise FundError("reserve_share must be a Decimal between 0 and 1")
    if not isinstance(reserve_spending, Decimal) or not reserve_spending.is_finite() or reserve_spending < 0:
        raise FundError("reserve_spending must be a non-negative Decimal")
    units = sorted({e.unit for e in ledger.entries})
    owner_balances = {u: ledger.balance(u) for u in units}
    total_receivable = sum((max(b, Decimal("0")) for b in owner_balances.values()), Decimal("0"))
    assessed = sum((e.amount for e in ledger.entries
                    if e.kind == "assessment" and e.date_or_period == period), Decimal("0"))
    contributions = (assessed * reserve_share).quantize(CENT, rounding=ROUND_HALF_UP)
    lines = (FundLine(reserve_fund_id, contributions), FundLine(reserve_fund_id, -reserve_spending))
    balance = fund_balances(funds, lines).by_fund[reserve_fund_id]
    return {
        "owner_balances": owner_balances,
        "total_receivable": total_receivable,
        "period_assessments": assessed,
        "reserve_contributions": contributions,
        "reserve_balance": balance,
        "reserve_ok": balance >= 0,
    }


def nonprofit_report(funds, lines, gifts):
    """One definition set drives fund balances, restriction totals and donor totals.
    Lines and gifts that name a fund outside the set are rejected by the underlying helpers."""
    balances = fund_balances(funds, lines)
    restrictions = restriction_totals(funds, balances)
    donors = donor_restricted_report(funds, gifts)
    return {
        "by_fund": balances.by_fund,
        "total_fund_balance": balances.total,
        "by_restriction": restrictions,
        "by_donor": donors["by_donor"],
        "gift_total": donors["total"],
    }
