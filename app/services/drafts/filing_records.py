"""DRAFT (M17.04): filing records and historical rules are kept, and unsupported coverage is refused.

- rules: {jurisdiction: [(effective_from, rule_dict), ...]}; the rule in force on a date is the latest one on or before it.
- filings are append-only. An amendment links to the filing it replaces; the original is kept.
- a jurisdiction with no rule set is unsupported: a filing for it is refused, never filed blind.
"""

from __future__ import annotations

from datetime import date


class FilingLedger:
    def __init__(self, rules: dict):
        self.rules = {j: sorted(rs, key=lambda x: x[0]) for j, rs in rules.items()}
        self.filings: list[dict] = []

    def rule_on(self, jurisdiction: str, on: date) -> dict:
        if jurisdiction not in self.rules:
            raise LookupError(f"{jurisdiction} is not a supported jurisdiction")
        rule = None
        for eff, r in self.rules[jurisdiction]:
            if eff <= on:
                rule = r
        if rule is None:
            raise LookupError(f"No rule for {jurisdiction} on {on}")
        return rule

    def file(self, jurisdiction: str, period: str, amount: str, on: date, replaces: str | None = None) -> dict:
        rule = self.rule_on(jurisdiction, on)
        if replaces is not None:
            if not any(f["id"] == replaces for f in self.filings):
                raise LookupError("The filing being replaced does not exist")
        rec = {"id": f"F{len(self.filings) + 1}", "jurisdiction": jurisdiction, "period": period,
               "amount": amount, "filed_on": on, "rule_version": rule["version"], "replaces": replaces}
        self.filings.append(rec)
        return rec

    def history(self, jurisdiction: str, period: str) -> list[dict]:
        return [f for f in self.filings if f["jurisdiction"] == jurisdiction and f["period"] == period]
