"""End-to-end payroll entry: employee, earnings, deductions, draft taxes, approval, journal,
reversal and correction. Amounts are caller-supplied; taxes come from the DRAFT table in
tax_rules.py. Every journal is validated and reported as "pending native"; nothing is posted.
"""
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from aera.payroll import PayrollError, payroll_cost_view
from aera.payroll_records import EARNING_KINDS, Employee, validate_payroll_journal

JOURNAL_ACCOUNT_KEYS = ("wages", "employer_tax", "benefit", "withholding", "fica", "futa",
                        "deductions", "net_pay", "benefit_payable")
WAGE_KINDS = ("regular", "overtime")


class PayrollFlowError(ValueError):
    pass


def _money(value, name):
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise PayrollFlowError(f"{name} must be a non-negative finite Decimal")
    return value


@dataclass(frozen=True)
class PayrollEntry:
    entry_id: str
    employee_id: str
    pay_date: date
    tax_year: int
    earnings: tuple
    deductions: tuple
    prior: tuple
    gross: Decimal
    benefit: Decimal
    income_tax: Decimal
    ss_employee: Decimal
    medicare_employee: Decimal
    additional_medicare: Decimal
    ss_employer: Decimal
    medicare_employer: Decimal
    futa_employer: Decimal
    net_pay: Decimal
    status: str
    preparer: str
    kind: str = "payroll"
    approver: str = ""
    reversal_of: str = ""
    reason: str = ""

    def to_dict(self):
        def enc(v):
            if isinstance(v, Decimal):
                return str(v)
            if isinstance(v, date):
                return v.isoformat()
            return v
        out = {}
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if name in ("earnings", "deductions", "prior"):
                out[name] = [[k, str(v)] for k, v in value]
            else:
                out[name] = enc(value)
        return out

    @classmethod
    def from_dict(cls, data):
        kwargs = {}
        for name in cls.__dataclass_fields__:
            value = data[name]
            if name in ("earnings", "deductions", "prior"):
                kwargs[name] = tuple((k, Decimal(v)) for k, v in value)
            elif name == "pay_date":
                kwargs[name] = date.fromisoformat(value)
            elif name in ("gross", "benefit", "income_tax", "ss_employee", "medicare_employee",
                          "additional_medicare", "ss_employer", "medicare_employer", "futa_employer",
                          "net_pay"):
                kwargs[name] = Decimal(value)
            else:
                kwargs[name] = value
        return cls(**kwargs)


def _build(entry_id, employee_id, pay_date, tax_year, earnings, deductions, prior, income_tax, preparer,
           kind="payroll", reversal_of="", reason=""):
    if not preparer or not preparer.strip():
        raise PayrollFlowError("a preparer is required")
    for kind_name, amount in earnings:
        if kind_name not in EARNING_KINDS:
            raise PayrollFlowError(f"unknown earning kind {kind_name!r}")
        _money(amount, f"earning {kind_name}")
    for name, amount in deductions:
        _money(amount, f"deduction {name}")
    gross = sum((a for k, a in earnings if k in WAGE_KINDS), Decimal("0"))
    benefit = sum((a for k, a in earnings if k == "benefit_employer"), Decimal("0"))
    other = sum((a for _, a in deductions), Decimal("0"))
    try:
        view = payroll_cost_view(gross, tax_year, prior[0][1], prior[1][1], prior[2][1],
                                 _money(income_tax, "income_tax"), other)
    except PayrollError as error:
        raise PayrollFlowError(str(error)) from error
    return PayrollEntry(
        entry_id=entry_id, employee_id=employee_id, pay_date=pay_date, tax_year=tax_year,
        earnings=tuple(earnings), deductions=tuple(deductions), prior=tuple(prior),
        gross=gross, benefit=benefit, income_tax=Decimal(income_tax),
        ss_employee=view["ss_employee"], medicare_employee=view["medicare_employee"],
        additional_medicare=view["additional_medicare_employee"], ss_employer=view["ss_employer"],
        medicare_employer=view["medicare_employer"], futa_employer=view["futa_employer"],
        net_pay=view["net_pay"], status="draft", preparer=preparer.strip(), kind=kind,
        reversal_of=reversal_of, reason=reason)


def create_entry(entry_id, employee, earnings, deductions, tax_year, income_tax, preparer, pay_date,
                 prior=None):
    if not isinstance(employee, Employee):
        raise PayrollFlowError("an Employee record is required")
    if employee.status != "active":
        raise PayrollFlowError(f"employee {employee.employee_id} is not active")
    prior = prior or {}
    prior_tuple = (("prior_ss_wages", prior.get("prior_ss_wages", Decimal("0"))),
                   ("prior_medicare_wages", prior.get("prior_medicare_wages", Decimal("0"))),
                   ("prior_futa_wages", prior.get("prior_futa_wages", Decimal("0"))))
    return _build(entry_id, employee.employee_id, pay_date, tax_year, tuple(earnings.items()) if isinstance(
        earnings, dict) else tuple((e.kind, e.amount) for e in earnings),
        tuple(sorted((k, v) for k, v in deductions.items())), prior_tuple, income_tax, preparer)


def approve_entry(entry, approver):
    if entry.status != "draft":
        raise PayrollFlowError(f"only a draft can be approved; this entry is {entry.status}")
    if not approver or not approver.strip():
        raise PayrollFlowError("approval requires a named approver")
    if approver.strip() == entry.preparer:
        raise PayrollFlowError("the preparer cannot approve their own payroll entry")
    return replace(entry, status="approved", approver=approver.strip())


@dataclass(frozen=True)
class FlowJournal:
    lines: tuple
    balanced: bool
    posting_status: str


def entry_journal(entry, accounts):
    if entry.status != "approved":
        raise PayrollFlowError(f"journal requires an approved entry; this entry is {entry.status}")
    missing = [k for k in JOURNAL_ACCOUNT_KEYS if k not in accounts]
    if missing:
        raise PayrollFlowError(f"missing journal accounts: {', '.join(missing)}")
    employee_fica = entry.ss_employee + entry.medicare_employee + entry.additional_medicare
    employer_fica = entry.ss_employer + entry.medicare_employer
    deductions = sum((a for _, a in entry.deductions), Decimal("0"))
    raw = (
        (accounts["wages"], entry.gross),
        (accounts["employer_tax"], employer_fica + entry.futa_employer),
        (accounts["benefit"], entry.benefit),
        (accounts["withholding"], -entry.income_tax),
        (accounts["fica"], -(employee_fica + employer_fica)),
        (accounts["futa"], -entry.futa_employer),
        (accounts["deductions"], -deductions),
        (accounts["net_pay"], -entry.net_pay),
        (accounts["benefit_payable"], -entry.benefit),
    )
    sign = Decimal("-1") if entry.kind == "reversal" else Decimal("1")
    lines = tuple((acct, amount * sign) for acct, amount in raw if amount != 0)
    check = validate_payroll_journal(lines)
    return FlowJournal(lines, check.balanced, check.posting_status)


def reverse_entry(entry, by, reason):
    if entry.kind != "payroll":
        raise PayrollFlowError("only an original payroll entry can be reversed")
    if entry.status != "approved":
        raise PayrollFlowError(f"only an approved entry can be reversed; this entry is {entry.status}")
    if not by or not by.strip() or not reason or not reason.strip():
        raise PayrollFlowError("a reversal needs a named actor and a reason")
    reversed_entry = replace(entry, status="reversed")
    reversal = replace(entry, entry_id=f"{entry.entry_id}-R", kind="reversal", status="approved",
                       approver=by.strip(), reversal_of=entry.entry_id, reason=reason.strip())
    return reversed_entry, reversal


def correct_entry(entry, by, reason, new_income_tax, preparer):
    reversed_entry, reversal = reverse_entry(entry, by, reason)
    replacement = _build(f"{entry.entry_id}-C", entry.employee_id, entry.pay_date, entry.tax_year,
                         entry.earnings, entry.deductions, entry.prior, new_income_tax, preparer,
                         reversal_of=entry.entry_id, reason=reason.strip())
    return reversed_entry, reversal, replacement
