"""Estimated employer payroll taxes from the draft tax table in tax_rules.py.

Every line is labelled "estimate, not for filing" and cites the table's source keys. Values the
table marks MISSING are excluded and reported; nothing is guessed. Wages are caller input.
"""
from decimal import Decimal

from aera.tax_rules import MISSING, DRAFT_STATUS, TaxRulesError, get_year

ESTIMATE_LABEL = "estimate, not for filing"


class TaxEstimateError(ValueError):
    pass


def _wages_ok(wages):
    if not isinstance(wages, (list, tuple)) or not wages:
        raise TaxEstimateError("wages must be a non-empty list of Decimal amounts")
    for w in wages:
        if type(w) is not Decimal or not w.is_finite() or w < 0:
            raise TaxEstimateError("each wage must be a non-negative finite Decimal")


def estimate_employer_payroll_taxes(year, wages):
    _wages_ok(wages)
    try:
        table = get_year(year)
    except TaxRulesError as error:
        raise TaxEstimateError(str(error)) from None
    lines, excluded = [], []

    def add(key, name, amount, sources, **extra):
        lines.append({"key": key, "label": f"{ESTIMATE_LABEL}: {name}", "amount": amount,
                      "sources": tuple(sources), **extra})

    if table.ss_rate_employer is not MISSING and table.ss_wage_base is not MISSING:
        taxable = sum((min(w, table.ss_wage_base) for w in wages), Decimal("0"))
        add("ss_employer", "employer Social Security", taxable * table.ss_rate_employer,
            table.sources["ss_rate_employer"] + table.sources["ss_wage_base"], taxable_wages=taxable)
    if table.medicare_rate is not MISSING:
        taxable = sum(wages, Decimal("0"))
        add("medicare_employer", "employer Medicare", taxable * table.medicare_rate,
            table.sources["medicare_rate"], taxable_wages=taxable)
    if table.futa_gross_rate is not MISSING and table.futa_wage_base is not MISSING:
        taxable = sum((min(w, table.futa_wage_base) for w in wages), Decimal("0"))
        add("futa", "FUTA before any state credit reduction", taxable * table.futa_gross_rate,
            table.sources["futa_gross_rate"] + table.sources["futa_wage_base"], taxable_wages=taxable)
    for name in ("income_tax_percentage_method", "futa_net_rate"):
        if getattr(table, name) is MISSING:
            excluded.append({"key": "income_tax_withholding" if name.startswith("income") else "futa_net",
                             "reason": f"table value {name} is not sourced (MISSING)"})
    return {"year": year, "table_status": DRAFT_STATUS, "lines": lines, "not_estimated": excluded}
