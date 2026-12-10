"""Dashboard summary cards (redesign spec 13). Draft.

Shapes the data for one financial summary card: a label, the amount, and an
optional comparison. A comparison exists only when the caller supplies a real
prior-period amount; growth is never invented. An empty company shows genuine
zero balances and an empty-state flag, never a chart.
"""

from decimal import Decimal
from typing import Optional


def summary_card(
    label: str,
    amount: Decimal,
    report_link: str,
    prior_amount: Optional[Decimal] = None,
) -> dict:
    """One compact card. The change is None unless a prior amount is given
    and is not zero, so no percentage is ever made up."""
    amount = Decimal(amount)
    change = None
    if prior_amount is not None and Decimal(prior_amount) != 0:
        prior = Decimal(prior_amount)
        change = {
            "amount": amount - prior,
            "percent": ((amount - prior) / abs(prior) * 100).quantize(Decimal("0.1")),
        }
    return {
        "label": label,
        "amount": amount,
        "change": change,
        "report_link": report_link,
    }


def company_is_empty(balances: list) -> bool:
    """True when every balance is zero: show the empty state, no charts."""
    return all(Decimal(b) == 0 for b in balances)


def overview_cards(balances: dict, prior: Optional[dict] = None) -> dict:
    """The four primary cards. Missing balances read as zero, and the
    prior dict is used only for the keys it actually has."""
    links = {
        "cash": "/reports/balance-sheet",
        "receivables": "/reports/ar-aging",
        "payables": "/reports/ap-aging",
        "net_income": "/reports/profit-and-loss",
    }
    labels = {
        "cash": "Cash and Bank Balances",
        "receivables": "Accounts Receivable",
        "payables": "Accounts Payable",
        "net_income": "Net Income",
    }
    prior = prior or {}
    cards = {
        key: summary_card(
            labels[key],
            Decimal(balances.get(key, 0)),
            links[key],
            prior.get(key),
        )
        for key in labels
    }
    cards["empty"] = company_is_empty([Decimal(balances.get(k, 0)) for k in labels])
    return cards
