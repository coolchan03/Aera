"""Indirect-method cash flow built from caller-supplied accrual figures, and a tie to the direct method.

Pure exact-Decimal arithmetic. A mismatch with the direct method is reported, never forced to zero.
"""
from decimal import Decimal


class CashFlowMethodError(ValueError):
    pass


def _require(value, label):
    if type(value) is not Decimal or not value.is_finite():
        raise CashFlowMethodError(f"{label} must be a finite Decimal")


def indirect_cash_flow(opening_cash, net_income, noncash_adjustments, working_capital, investing, financing):
    for label, value in (("opening_cash", opening_cash), ("net_income", net_income),
                         ("investing", investing), ("financing", financing)):
        _require(value, label)
    for mapping in (noncash_adjustments, working_capital):
        for name, value in mapping.items():
            _require(value, name)
    operating = net_income + sum(noncash_adjustments.values(), Decimal("0")) \
        + sum(working_capital.values(), Decimal("0"))
    net = operating + investing + financing
    return {"opening_cash": opening_cash, "operating": operating, "investing": investing,
            "financing": financing, "net_change": net, "closing": opening_cash + net}


def reconcile_to_direct(indirect, direct_closing_cash):
    _require(direct_closing_cash, "direct_closing_cash")
    difference = indirect["closing"] - direct_closing_cash
    return {"indirect_closing": indirect["closing"], "direct_closing": direct_closing_cash,
            "difference": difference, "ties": difference == 0}
