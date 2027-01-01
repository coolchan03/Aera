"""Wages paid and taxes withheld before this company file, so annual forms can include them.

Each row is a total for one employee paid through one date (usually a quarter's end). The rows become approved
pay runs that exist only for forms and reports: they are never posted to the ledger, and deposits already made are
not scheduled again. Social security and Medicare withheld must agree with the wages within a dollar, which allows
for the previous system's rounding on each paycheck."""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from aera import amounts
from aera.payroll_v1 import EmployeeResult, PayRun
from aera.tax_rules import get_year

YEARS = (2026, 2027)
COLUMNS = ("Paid through", "Employee ID", "Name", "State", "Gross pay", "Cafeteria pre-tax", "HSA pre-tax",
           "Retirement deferred", "Federal income tax", "State income tax", "Social security withheld",
           "Medicare withheld", "Employer unemployment paid")


def _cents(value):
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def opening_runs(rows):
    """Approved, forms-only pay runs for the saved rows, oldest first. Raises ValueError for a row that
    cannot be right."""
    entries = []
    for row in rows:
        cells = [str(c).strip() for c in row] + [""] * len(COLUMNS)
        if not any(cells):
            continue
        day, employee_id, name, state = cells[0], cells[1], cells[2], cells[3].upper()
        try:
            paid_on = date.fromisoformat(day)
        except ValueError:
            raise ValueError(f"{employee_id or 'A row'}: give the paid-through date as YYYY-MM-DD.") from None
        if paid_on.year not in YEARS or not employee_id or not name or len(state) != 2:
            raise ValueError(f"{employee_id or 'A row'}: give a 2026 or 2027 date, employee ID, name and two-letter state.")
        try:
            money = [Decimal(amounts.plain(c) or "0") for c in cells[4:len(COLUMNS)]]
        except ArithmeticError:
            raise ValueError(f"{employee_id}: an amount is not a number.") from None
        if any(not m.is_finite() or m < 0 for m in money):
            raise ValueError(f"{employee_id}: amounts cannot be negative.")
        entries.append((paid_on, employee_id, name, state, money))
    seen, by_day = {}, {}
    for paid_on, employee_id, name, state, money in sorted(entries, key=lambda e: (e[0], e[1])):
        gross, cafeteria, hsa, retirement, federal, state_tax, ss, medicare, suta = money
        wages = gross - cafeteria - hsa
        if wages < 0 or retirement > wages:
            raise ValueError(f"{employee_id}: the pre-tax amounts are more than gross pay.")
        table = get_year(paid_on.year)
        prior = seen.get((paid_on.year, employee_id), Decimal("0"))
        ss_wages = max(Decimal("0"), min(wages, table.ss_wage_base - prior))
        over = max(Decimal("0"), prior + wages - table.additional_medicare_threshold) - max(
            Decimal("0"), prior - table.additional_medicare_threshold)
        expected_ss = _cents(ss_wages * Decimal("0.062"))
        base_medicare = _cents(wages * Decimal("0.0145"))
        extra = _cents(over * Decimal("0.009"))
        if abs(ss - expected_ss) > 1 or abs(medicare - base_medicare - extra) > 1:
            raise ValueError(f"{employee_id} through {paid_on}: {wages} of wages should have about {expected_ss} "
                             f"social security and {base_medicare + extra} Medicare withheld.")
        futa = _cents(max(Decimal("0"), min(wages, table.futa_wage_base - prior)) * Decimal("0.006"))
        state_hsa = hsa if state == "CA" else Decimal("0")
        by_day.setdefault(paid_on, []).append(EmployeeResult(
            employee_id=employee_id, name=name, state=state, gross=gross, pretax=cafeteria, posttax=Decimal("0"),
            fica_wages=wages, income_tax=federal, state_income_tax=state_tax, ss_employee=ss,
            medicare_employee=medicare - extra, additional_medicare=extra, ss_employer=ss,
            medicare_employer=medicare - extra, futa_employer=futa,
            net_pay=gross - cafeteria - hsa - retirement - federal - state_tax - ss - medicare,
            suta_employer=suta, suta_figured=suta > 0, retirement=retirement, hsa=hsa, prior_ss=prior,
            prior_medicare=prior, prior_futa=prior, prior_suta=prior + state_hsa, suta_wages=wages + state_hsa,
            opening=True))
        seen[paid_on.year, employee_id] = prior + wages
    return tuple(PayRun(f"opening-{day}", day, day.year, "opening balances", "approved", "opening balances",
                        tuple(results)) for day, results in sorted(by_day.items()))
