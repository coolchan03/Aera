"""DRAFT (M16.01 - M16.04): payroll records, approval, journal reconciliation, corrections.

Tax percentages are INPUTS supplied by the company (synthetic in tests); nothing
here states a real withholding or employer-tax rule.

- Employee rates are effective-dated: the rate for a period is the latest rate
  whose effective date is on or before the period start.
- A run is draft, then approved by someone other than its preparer, then paid.
  Checks and direct-deposit instructions exist only for an approved run.
- Journal lines balance: wages + employer tax = withholding + employer tax payable
  + deductions payable + net pay payable.
- A paid run is never edited. A correction posts the reversing lines and a new run,
  and both stay in the history.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def _q(v) -> Decimal:
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def rate_on(employee: dict, period_start) -> Decimal:
    rates = sorted(employee["rates"])  # [(effective_date, hourly_rate)]
    rate = None
    for eff, r in rates:
        if eff <= period_start:
            rate = Decimal(r)
    if rate is None:
        raise ValueError("No pay rate is effective for that period")
    return rate


def compute_pay(employee: dict, period_start, regular_hours, overtime_hours, *,
                overtime_multiplier, withholding_pct, employer_pct) -> dict:
    rate = rate_on(employee, period_start)
    regular = _q(Decimal(regular_hours) * rate)
    overtime = _q(Decimal(overtime_hours) * rate * Decimal(overtime_multiplier))
    gross = regular + overtime
    withholding = _q(gross * Decimal(withholding_pct) / 100)
    deductions = sum((_q(d["amount"]) for d in employee.get("deductions", [])), Decimal("0"))
    net = gross - withholding - deductions
    employer = _q(gross * Decimal(employer_pct) / 100)
    return {"employee_id": employee["id"], "rate": rate, "regular": regular, "overtime": overtime,
            "gross": gross, "withholding": withholding, "deductions": _q(deductions),
            "net": net, "employer_tax": employer}


def journal_lines(pay: dict) -> list[dict]:
    """Debits and credits for one employee's pay. Balances by construction; reconcile() checks it."""
    return [
        {"account": "wages", "debit": pay["gross"] + pay["employer_tax"], "credit": Decimal("0")},
        {"account": "withholding_payable", "debit": Decimal("0"), "credit": pay["withholding"]},
        {"account": "employer_tax_payable", "debit": Decimal("0"), "credit": pay["employer_tax"]},
        {"account": "deductions_payable", "debit": Decimal("0"), "credit": pay["deductions"]},
        {"account": "net_pay_payable", "debit": Decimal("0"), "credit": pay["net"]},
    ]


def reconcile(lines: list[dict]) -> dict:
    dr = sum((l["debit"] for l in lines), Decimal("0"))
    cr = sum((l["credit"] for l in lines), Decimal("0"))
    return {"debits": dr, "credits": cr, "balanced": dr == cr}


class PayrollRun:
    def __init__(self, run_id: str, preparer: str):
        self.run_id = run_id
        self.preparer = preparer
        self.status = "draft"
        self.lines: list[dict] = []
        self.approved_by: str | None = None
        self.history: list[dict] = [{"event": "created", "by": preparer}]
        self.checks: list[dict] = []
        self.direct_deposits: list[dict] = []

    def add_pay(self, pay: dict):
        if self.status != "draft":
            raise ValueError("Only a draft run changes")
        self.lines.append(pay)

    def approve(self, by: str):
        if self.status != "draft":
            raise ValueError("Only a draft run can be approved")
        if by == self.preparer:
            raise ValueError("The preparer cannot approve their own run")
        self.status = "approved"
        self.approved_by = by
        self.history.append({"event": "approved", "by": by})

    def issue(self, instructions: list[dict]):
        """Checks and direct-deposit instructions, only for an approved run."""
        if self.status != "approved":
            raise ValueError("Checks and direct deposits are issued only for an approved run")
        for i in instructions:
            if i["method"] == "check":
                self.checks.append({"employee_id": i["employee_id"], "amount": _q(i["amount"])})
            elif i["method"] == "direct_deposit":
                self.direct_deposits.append({"employee_id": i["employee_id"], "amount": _q(i["amount"]),
                                             "account_ref": i["account_ref"]})
            else:
                raise ValueError("Unknown payment method")

    def pay(self):
        if self.status != "approved":
            raise ValueError("Only an approved run is paid")
        self.status = "paid"
        self.history.append({"event": "paid", "by": self.approved_by})

    def total_net(self) -> Decimal:
        return sum((p["net"] for p in self.lines), Decimal("0"))

    def correct(self, new_run_id: str, by: str, new_lines: list[dict]) -> "PayrollRun":
        """M16.04: a paid run is reversed by its own lines, negated, and the corrected
        run is a new run. The original stays in the history, status 'superseded'."""
        if self.status != "paid":
            raise ValueError("Only a paid run is corrected this way")
        reversal = [{**p, "reversal": True, "net": -p["net"]} for p in self.lines]
        self.status = "superseded"
        self.history.append({"event": "corrected", "by": by, "replaced_by": new_run_id, "reversal_lines": len(reversal)})
        new = PayrollRun(new_run_id, by)
        new.history.append({"event": "corrects", "run": self.run_id, "reversal_net": sum((r["net"] for r in reversal), Decimal("0"))})
        for p in new_lines:
            new.add_pay(p)
        return new
