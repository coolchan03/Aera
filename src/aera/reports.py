"""Profit and loss and balance sheet on a management or tax basis.

Both bases read the same native ledger. The tax basis never posts anything: it
is an overlay that lists each difference from the books as an adjustment.

Tax basis changes, as requested for Aera:
- Federal income tax is not an expense. For pass-through organizations it is
  shown as an owner withholding/distribution in equity. For a C corporation it
  is shown below taxable income as a nondeductible item.
- Depreciation and amortization use the tax amounts supplied from the asset
  register instead of the book amounts. When none are supplied the book amount
  is kept and the report carries an issue saying so; nothing is invented.

This is a reporting aid, not tax advice or a filing.
"""
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction

from .ledger import LedgerView, money, parse_money
from .templates import PASS_THROUGH

BASES = ("management", "tax")
EXEMPT = frozenset({"nonprofit", "government", "hoa"})


@dataclass
class ReportLine:
    account_id: str
    label: str
    amount: Fraction
    split_ids: tuple = ()
    note: str = ""

    def as_dict(self):
        return {"account_id": self.account_id, "label": self.label, "amount": money(self.amount),
                "split_ids": list(self.split_ids), "note": self.note}


@dataclass
class Adjustment:
    code: str
    description: str
    book_amount: Fraction
    tax_amount: Fraction
    account_ids: tuple

    def as_dict(self):
        return {"code": self.code, "description": self.description,
                "book_amount": money(self.book_amount), "tax_amount": money(self.tax_amount),
                "account_ids": list(self.account_ids)}


@dataclass
class Report:
    title: str
    basis: str
    period: dict
    sections: dict
    totals: dict
    adjustments: list = field(default_factory=list)
    issues: list = field(default_factory=list)

    def as_dict(self):
        return {"title": self.title, "basis": self.basis, "period": self.period,
                "sections": {k: [line.as_dict() for line in v] for k, v in self.sections.items()},
                "totals": {k: money(v) for k, v in self.totals.items()},
                "adjustments": [a.as_dict() for a in self.adjustments], "issues": list(self.issues)}


def _check_basis(basis, entity_type):
    if basis not in BASES:
        raise ValueError("Report basis must be management or tax.")
    if not isinstance(entity_type, str) or not entity_type:
        raise ValueError("Name the organization type so tax treatment is explicit.")


def _optional_money(value, label, basis):
    if value is None:
        return None
    if basis != "tax":
        raise ValueError(f"{label} is used only on the tax basis.")
    try:
        amount = parse_money(value)
    except ValueError as error:
        raise ValueError(f"{label} must be an exact decimal amount.") from error
    if amount < 0 or (amount * 100).denominator != 1:
        raise ValueError(f"{label} must be zero or more, in whole cents.")
    return amount


def _activity_line(ledger, account, start, end):
    pairs = ledger.splits(account.account_id, start, end)
    amount = ledger.natural(account.account_id, sum((s.value for _, s in pairs), Fraction(0)))
    return ReportLine(account.account_id, ledger.path(account.account_id), amount,
                      tuple(s.split_id for _, s in pairs))


def profit_and_loss(ledger: LedgerView, start: date, end: date, *, basis="management",
                    entity_type="business", tax_depreciation=None):
    """Income statement for an inclusive date range.

    ``tax_depreciation`` is the total tax depreciation and amortization for the
    period from the asset register, as exact decimal text.
    """
    _check_basis(basis, entity_type)
    if type(start) is not date or type(end) is not date or end < start:
        raise ValueError("Use a valid inclusive date range.")
    tax_depreciation = _optional_money(tax_depreciation, "Tax depreciation", basis)
    income, cogs, expenses, below = [], [], [], []
    adjustments, issues = [], []
    federal_tax = ledger.role_ids("federal_income_tax")
    depreciation = ledger.role_ids("depreciation_expense") | ledger.role_ids("amortization_expense")
    cogs_ids = ledger.role_ids("cogs")
    federal_lines, depreciation_lines = [], []
    for account in sorted(ledger.accounts.values(), key=lambda a: (a.code, a.name)):
        if account.account_type not in ("INCOME", "EXPENSE"):
            continue
        line = _activity_line(ledger, account, start, end)
        if not line.split_ids and account.placeholder:
            continue
        if account.account_type == "INCOME":
            income.append(line)
        elif basis == "tax" and account.account_id in federal_tax:
            federal_lines.append(line)
        elif basis == "tax" and account.account_id in depreciation:
            depreciation_lines.append(line)
        elif account.account_id in cogs_ids:
            cogs.append(line)
        else:
            expenses.append(line)
    if basis == "tax":
        fed_total = sum((l.amount for l in federal_lines), Fraction(0))
        if federal_lines and fed_total:
            if entity_type == "c_corporation":
                for line in federal_lines:
                    line.note = "Nondeductible federal income tax"
                below.extend(federal_lines)
                adjustments.append(Adjustment("federal_tax.nondeductible",
                                              "Federal income tax is not deducted from taxable income.",
                                              fed_total, Fraction(0),
                                              tuple(l.account_id for l in federal_lines)))
            elif entity_type == "business":
                expenses.extend(federal_lines)
                issues.append("tax_type.missing: choose a tax type (sole proprietorship, partnership, "
                              "S corporation or C corporation) so federal income tax is treated "
                              "correctly; it is shown unchanged as an expense.")
            else:
                if entity_type not in PASS_THROUGH:
                    issues.append("federal_tax.unexpected: this organization type is usually exempt; "
                                  "the amount is still shown as an equity withholding.")
                adjustments.append(Adjustment("federal_tax.to_equity",
                                              "Federal income tax paid for the owners is an equity "
                                              "withholding or distribution, not an expense.",
                                              fed_total, Fraction(0),
                                              tuple(l.account_id for l in federal_lines)))
        book_dep = sum((l.amount for l in depreciation_lines), Fraction(0))
        if tax_depreciation is None:
            expenses.extend(depreciation_lines)
            if depreciation_lines and book_dep:
                issues.append("tax_depreciation.missing: no tax depreciation was supplied, so the "
                              "book depreciation is shown unchanged.")
        else:
            expenses.append(ReportLine("", "Tax depreciation and amortization", tax_depreciation,
                                       note="From the asset register's tax schedule"))
            if tax_depreciation != book_dep:
                adjustments.append(Adjustment("depreciation.tax_schedule",
                                              "Book depreciation replaced with tax depreciation.",
                                              book_dep, tax_depreciation,
                                              tuple(l.account_id for l in depreciation_lines)))
    total = lambda lines: sum((l.amount for l in lines), Fraction(0))
    totals = {"income": total(income), "cost_of_goods_sold": total(cogs)}
    totals["gross_profit"] = totals["income"] - totals["cost_of_goods_sold"]
    totals["expenses"] = total(expenses)
    totals["net_income"] = totals["gross_profit"] - totals["expenses"]
    sections = {"income": income, "cost_of_goods_sold": cogs, "expenses": expenses}
    if basis == "tax":
        totals["taxable_income"] = totals["net_income"]
        if below:
            sections["nondeductible"] = below
            totals["nondeductible"] = total(below)
            totals["net_income"] = totals["taxable_income"] - totals["nondeductible"]
    title = "Profit and loss" + (" (tax basis)" if basis == "tax" else "")
    return Report(title, basis, {"start": start.isoformat(), "end": end.isoformat()},
                  sections, totals, adjustments, issues)


def balance_sheet(ledger: LedgerView, as_of: date, *, basis="management", entity_type="business",
                  tax_accumulated_depreciation=None):
    """Balance sheet at the end of a date.

    ``tax_accumulated_depreciation`` is the total tax accumulated depreciation
    from the asset register, as exact positive decimal text.
    """
    _check_basis(basis, entity_type)
    if type(as_of) is not date:
        raise ValueError("Use a calendar date.")
    tax_accumulated = _optional_money(tax_accumulated_depreciation, "Tax accumulated depreciation", basis)
    assets, liabilities, equity = [], [], []
    adjustments, issues = [], []
    accumulated = ledger.role_ids("accumulated_depreciation")
    accumulated_lines = []
    for account in sorted(ledger.accounts.values(), key=lambda a: (a.code, a.name)):
        kind = account.account_type
        if kind in ("ROOT", "INCOME", "EXPENSE"):
            continue
        line = _activity_line(ledger, account, None, as_of)
        if not line.split_ids:
            continue
        if kind in ("LIABILITY", "CREDIT", "PAYABLE"):
            liabilities.append(line)
        elif kind == "EQUITY":
            equity.append(line)
        else:
            if account.account_id in accumulated:
                accumulated_lines.append(line)
            assets.append(line)
    # Income and expenses not yet closed into equity belong to equity.
    federal = ledger.role_ids("federal_income_tax")
    earnings, fed_paid, earning_splits, fed_splits = Fraction(0), Fraction(0), [], []
    for account in ledger.accounts.values():
        if account.account_type not in ("INCOME", "EXPENSE"):
            continue
        for _, split in ledger.splits(account.account_id, None, as_of):
            if basis == "tax" and account.account_id in federal and entity_type in PASS_THROUGH | EXEMPT:
                fed_paid -= split.value
                fed_splits.append(split.split_id)
            else:
                earnings -= split.value
                earning_splits.append(split.split_id)
    if earning_splits:
        equity.append(ReportLine("", "Net income not yet closed", earnings, tuple(earning_splits)))
    if fed_splits:
        target = sorted(a.name for a in ledger.with_role("owner_distribution")) or ["Owner distributions"]
        equity.append(ReportLine("", "Federal income tax paid for owners (" + target[0] + ")",
                                 fed_paid, tuple(fed_splits),
                                 note="Tax basis: equity withholding, not an expense"))
        adjustments.append(Adjustment("federal_tax.to_equity", "Federal income tax shown as an owner "
                                      "withholding or distribution.", Fraction(0), fed_paid,
                                      tuple(sorted(federal))))
    if basis == "tax" and entity_type == "business" and any(
            ledger.splits(a, None, as_of) for a in federal):
        issues.append("tax_type.missing: choose a tax type (sole proprietorship, partnership, "
                      "S corporation or C corporation) so federal income tax is treated "
                      "correctly; it is left in net income unchanged.")
    if basis == "tax":
        book_accumulated = sum((l.amount for l in accumulated_lines), Fraction(0))
        if tax_accumulated is None:
            if accumulated_lines and book_accumulated:
                issues.append("tax_depreciation.missing: no tax accumulated depreciation was supplied, "
                              "so book accumulated depreciation is shown.")
        else:
            tax_value = -tax_accumulated
            difference = tax_value - book_accumulated
            if difference:
                assets.append(ReportLine("", "Tax depreciation difference", difference,
                                         note="Tax accumulated depreciation less book"))
                equity.append(ReportLine("", "Tax depreciation difference", difference,
                                         note="Book-to-tax difference in owners' equity"))
                adjustments.append(Adjustment("depreciation.tax_accumulated",
                                              "Accumulated depreciation stated on the tax schedule.",
                                              book_accumulated, tax_value,
                                              tuple(l.account_id for l in accumulated_lines)))
    total = lambda lines: sum((l.amount for l in lines), Fraction(0))
    totals = {"assets": total(assets), "liabilities": total(liabilities), "equity": total(equity)}
    totals["liabilities_and_equity"] = totals["liabilities"] + totals["equity"]
    if totals["assets"] != totals["liabilities_and_equity"]:
        raise ValueError("Balance sheet does not balance; the native book needs review.")
    title = "Balance sheet" + (" (tax basis)" if basis == "tax" else "")
    return Report(title, basis, {"as_of": as_of.isoformat()},
                  {"assets": assets, "liabilities": liabilities, "equity": equity},
                  totals, adjustments, issues)
