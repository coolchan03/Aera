"""Group reports driven by one fund definition set: HOA period close (owner balances and reserve
fund) and nonprofit fund, restriction and donor reporting. Scope is the reports only; GASB and
association-law rules are not applied. All amounts are exact Decimals supplied by the caller.
"""
from decimal import Decimal, ROUND_HALF_UP

from aera.funds import (FundError, FundLine, donor_restricted_report, fund_balances,
                        restriction_totals)
from aera.hoa import HoaError, statement_csv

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


def hoa_period_close_from_store(store, period, reserve_fund_id, reserve_share, reserve_spending):
    """HOA period close using the saved fund definitions and saved owner entries."""
    from aera import group_store
    return hoa_period_close(group_store.hoa_ledger(store), period, group_store.list_funds(store),
                            reserve_fund_id, reserve_share, reserve_spending)


def nonprofit_report_from_store(store, lines, gifts):
    """Nonprofit fund report using saved fund definitions; lines and gifts are caller data."""
    from aera import group_store
    return nonprofit_report(group_store.list_funds(store), lines, gifts)


def hoa_owner_statement_csv(store, unit, owner_name=""):
    """CSV owner statement compiled from this company's saved HOA owner entries."""
    from aera import group_store
    return statement_csv(group_store.hoa_ledger(store), unit, owner_name)


def hoa_owner_statement_pdf(store, unit, owner_name=""):
    """PDF owner statement from saved HOA owner entries, using the existing escaped PDF helper."""
    from aera import group_store
    from aera.export import to_pdf
    if not isinstance(unit, str) or not unit.strip():
        raise HoaError("a unit is required for an owner statement")
    if not isinstance(owner_name, str):
        raise HoaError("owner name must be text")
    unit = unit.strip()
    owner_name = owner_name.strip()
    if len(owner_name) > 200:
        raise HoaError("owner name must be at most 200 characters")
    ledger = group_store.hoa_ledger(store)
    rows = ledger.statement(unit)
    if not rows:
        raise HoaError(f"unknown unit {unit!r}")
    charges = sum((e.amount for e in rows if e.amount > 0), Decimal("0"))
    payments = sum((-e.amount for e in rows if e.amount < 0), Decimal("0"))
    table = [["Date or period", "Kind", "Reference", "Charge", "Payment", "Balance"]]
    for entry in rows:
        charge = f"{entry.amount:.2f}" if entry.amount > 0 else ""
        payment = f"{-entry.amount:.2f}" if entry.amount < 0 else ""
        table.append([entry.date_or_period, entry.kind, entry.reference, charge, payment,
                      f"{entry.running_balance:.2f}"])
    table.append(["BALANCE", "", "", f"{charges:.2f}", f"{payments:.2f}",
                  f"{ledger.balance(unit):.2f}"])
    title = f"HOA owner statement - Unit {unit}"
    if owner_name:
        title += f" - {owner_name}"
    return to_pdf(table, title, footnotes=(
        "Prepared from saved HOA owner entries. Balances show assessments and payments only; "
        "no association-law or reserve calculation is applied.",))
