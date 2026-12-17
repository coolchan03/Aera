"""Tax-basis presentation of income next to management income. DRAFT, presentation only.

This module contains no tax rules. Every adjustment is caller input with a label and a source.
Missing adjustments are an error, never a silent zero or a default.
"""
from decimal import Decimal


class TaxBasisError(ValueError):
    pass


def tax_basis_presentation(management_income, adjustments):
    if type(management_income) is not Decimal or not management_income.is_finite():
        raise TaxBasisError("management income must be a finite Decimal")
    if adjustments is None:
        raise TaxBasisError("tax adjustments must be supplied explicitly (use [] for none)")
    lines = []
    for index, adj in enumerate(adjustments):
        label = adj.get("label") if isinstance(adj, dict) else None
        source = adj.get("source") if isinstance(adj, dict) else None
        amount = adj.get("amount") if isinstance(adj, dict) else None
        if not isinstance(label, str) or not label.strip():
            raise TaxBasisError(f"adjustment {index} needs a label")
        if not isinstance(source, str) or not source.strip():
            raise TaxBasisError(f"adjustment {label!r} needs a source")
        if type(amount) is not Decimal or not amount.is_finite():
            raise TaxBasisError(f"adjustment {label!r} needs a finite Decimal amount")
        lines.append({"label": label, "amount": amount, "source": source})
    total = sum((line["amount"] for line in lines), Decimal("0"))
    return {"draft": True, "management_income": management_income, "lines": lines,
            "total_adjustment": total, "tax_adjusted_income": management_income + total}


def tax_basis_with_estimates(management_income, year, wages, caller_adjustments):
    """Tax-basis view that adds estimated employer payroll taxes (from the draft table) to the
    caller's own adjustments. Estimated lines reduce income; each is labelled and sourced."""
    from aera.tax_estimate import estimate_employer_payroll_taxes
    if caller_adjustments is None:
        raise TaxBasisError("tax adjustments must be supplied explicitly (use [] for none)")
    estimate = estimate_employer_payroll_taxes(year, wages)
    estimated = [{"label": line["label"], "amount": -line["amount"],
                  "source": ", ".join(line["sources"])} for line in estimate["lines"]]
    result = tax_basis_presentation(management_income, list(caller_adjustments) + estimated)
    return dict(result, estimate_status=estimate["table_status"],
                not_estimated=estimate["not_estimated"])
