"""Year-end closing entry preview (advanced accounting).

Builds a balanced proposal that closes every INCOME and EXPENSE account balance to one
EQUITY account (retained earnings). Figures come from the caller's trial-balance amounts
in ledger sign (debit positive, credit negative). Nothing here posts to the ledger; the
proposal is a preview and must still go through the common posting boundary if used.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from aera.controls import ControlError, check_postable


class ClosingError(ValueError):
    """Refused with a reason. Nothing was proposed."""


@dataclass(frozen=True)
class ClosingLine:
    account: str
    amount: Decimal


@dataclass(frozen=True)
class ClosingProposal:
    entry_date: str
    description: str
    retained_account: str
    lines: tuple
    income_total: Decimal
    expense_total: Decimal
    net_income: Decimal

    @property
    def posts_to_ledger(self):
        return False


def closing_proposal(balances, types, retained_account, entry_date, *, closed_through=None,
                     description="Year-end closing entries"):
    """Balanced closing lines for INCOME and EXPENSE balances to one EQUITY account.

    balances maps account id -> exact Decimal in ledger sign (debit positive, credit negative).
    types maps account id -> account type (INCOME, EXPENSE, EQUITY, ...). Zero balances are
    ignored. An account with a non-zero balance and no saved type is refused. A locked date
    (closed_through) is refused. Raises ClosingError on any bad input.
    """
    try:
        day = date.fromisoformat(str(entry_date))
    except (TypeError, ValueError):
        raise ClosingError(f"Entry date {entry_date!r} must be YYYY-MM-DD.") from None
    try:
        check_postable(day.isoformat(), closed_through)
    except ControlError as error:
        raise ClosingError(str(error)) from None
    if not isinstance(retained_account, str) or not retained_account.strip():
        raise ClosingError("Choose the retained earnings (equity) account.")
    if not isinstance(types, dict) or types.get(retained_account) != "EQUITY":
        raise ClosingError("The retained earnings account must be an EQUITY account.")
    if not isinstance(description, str) or not description.strip():
        raise ClosingError("The closing entry needs a description.")
    if not isinstance(balances, dict):
        raise ClosingError("Balances must be a map of account id to amount.")

    lines = []
    income_total = Decimal("0.00")
    expense_total = Decimal("0.00")
    for account in sorted(balances):
        raw = balances[account]
        if not isinstance(raw, Decimal) or not raw.is_finite():
            raise ClosingError(f"Balance for {account!r} must be a finite Decimal.")
        amount = raw.quantize(Decimal("0.01"))
        if amount == 0:
            continue
        if account not in types:
            raise ClosingError(f"Account {account!r} has no saved account type.")
        account_type = types[account]
        if account_type == "INCOME":
            income_total += -amount
            lines.append(ClosingLine(account, -amount))
        elif account_type == "EXPENSE":
            expense_total += amount
            lines.append(ClosingLine(account, -amount))
    if not lines:
        raise ClosingError("No income or expense balances to close.")
    net_income = income_total - expense_total
    retained = -(income_total - expense_total)
    if retained != 0:
        lines.append(ClosingLine(retained_account, retained))
    if sum((line.amount for line in lines), Decimal("0.00")) != 0:
        raise ClosingError("Closing lines do not balance.")  # defensive; cannot happen with exact math
    return ClosingProposal(day.isoformat(), description.strip(), retained_account, tuple(lines),
                           income_total.quantize(Decimal("0.01")),
                           expense_total.quantize(Decimal("0.01")),
                           net_income.quantize(Decimal("0.01")))


def proposal_rows(proposal, names=None):
    """Rows for the preview table and CSV: Account, Amount (debit positive, credit negative)."""
    names = names or {}
    rows = [["Account", "Amount"]]
    for line in proposal.lines:
        rows.append([names.get(line.account) or line.account, f"{line.amount:.2f}"])
    rows.append(["Income closed", f"{proposal.income_total:.2f}"])
    rows.append(["Expenses closed", f"{proposal.expense_total:.2f}"])
    rows.append(["Net income", f"{proposal.net_income:.2f}"])
    return rows


def proposal_to_dict(proposal):
    return {"entry_date": proposal.entry_date, "description": proposal.description,
            "retained_account": proposal.retained_account,
            "lines": [[line.account, f"{line.amount:.2f}"] for line in proposal.lines],
            "income_total": f"{proposal.income_total:.2f}",
            "expense_total": f"{proposal.expense_total:.2f}",
            "net_income": f"{proposal.net_income:.2f}"}
