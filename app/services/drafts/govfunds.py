"""DRAFT (M19.04): governmental funds and government-wide results for declared treatments.

- Fund-level balances are summed as they stand (modified accrual, as reported by the funds).
- Government-wide net position = fund balances + the adjustments the company DECLARED:
  capital assets (added) and long-term debt (subtracted). Any adjustment not declared is refused.
"""

from __future__ import annotations

from decimal import Decimal

DECLARED = {"capital_assets": "add", "long_term_debt": "subtract"}


def government_wide(fund_balances: dict[str, Decimal], adjustments: dict[str, Decimal]) -> dict:
    for name in adjustments:
        if name not in DECLARED:
            raise ValueError(f"Adjustment '{name}' has no declared treatment")
    funds = sum(fund_balances.values(), Decimal("0"))
    adj = Decimal("0")
    for name, amount in adjustments.items():
        sign = 1 if DECLARED[name] == "add" else -1
        adj += sign * Decimal(amount)
    return {"fund_total": funds, "adjustments": adj, "net_position": funds + adj}


def reconcile(net: dict, gl_net_position) -> dict:
    diff = Decimal(gl_net_position) - net["net_position"]
    return {"computed": net["net_position"], "gl": Decimal(gl_net_position), "difference": diff, "matches": diff == 0}
