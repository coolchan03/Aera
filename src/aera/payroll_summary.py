"""Payroll summary report from saved pay runs (read-only).

It only adds the money figures already stored in saved pay-run results. It applies no tax rules,
recomputes nothing from rates, and is not a tax form. Quarters are calendar quarters (Q1 =
January to March, and so on) used only to group pay dates; they are not filing periods.
"""
import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation

from aera.company_records import load_state
from aera.payroll_v1 import _RESULT_MONEY, pay_run_from_dict

CENT = Decimal("0.01")
QUARTERS = ("Q1", "Q2", "Q3", "Q4")
LIMITS = ("This report only adds the amounts saved in pay-run results; it applies no tax rules.",
          "Quarters are calendar quarters used only to group saved pay dates, not filing periods.",
          "No tax form or filing is produced.")


class PayrollSummaryError(ValueError):
    """Refused with a reason. Nothing was written (this module is read-only)."""


def _q(value):
    return Decimal(value).quantize(CENT)


def _year(value):
    if isinstance(value, bool):
        raise PayrollSummaryError("Year must be a whole number from 1900 to 2200.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise PayrollSummaryError("Year must be a whole number from 1900 to 2200.") from None
    if str(value).strip() != str(number) or not 1900 <= number <= 2200:
        raise PayrollSummaryError("Year must be a whole number from 1900 to 2200.")
    return number


def quarter_of(pay_date):
    """Calendar quarter Q1..Q4 of an ISO date or date."""
    try:
        day = pay_date if isinstance(pay_date, date) else date.fromisoformat(str(pay_date))
    except ValueError:
        raise PayrollSummaryError("Pay date must be an ISO date (YYYY-MM-DD).") from None
    return f"Q{(day.month - 1) // 3 + 1}"


def saved_runs(store):
    """Saved pay runs decoded from the records group pay_runs. Raises on damaged data."""
    try:
        raw = load_state(store).get("pay_runs", ())
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise PayrollSummaryError(f"Saved pay runs could not be read: {error}") from None
    if not isinstance(raw, (list, tuple)):
        raise PayrollSummaryError("Saved pay runs have an unexpected shape.")
    runs = []
    for item in raw:
        try:
            run = item if hasattr(item, "results") and hasattr(item, "pay_date") else pay_run_from_dict(item)
        except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation) as error:
            raise PayrollSummaryError(f"A saved pay run could not be read: {error}") from None
        for result in run.results:
            for key in _RESULT_MONEY:
                value = getattr(result, key, None)
                if not isinstance(value, Decimal) or not value.is_finite():
                    raise PayrollSummaryError("A saved pay result has a money value that is not a number.")
        runs.append(run)
    return runs


def _empty_totals():
    totals = {key: Decimal("0.00") for key in _RESULT_MONEY}
    totals["run_count"] = 0
    totals["employee_count"] = 0
    return totals


def _run_money(run, key):
    return sum((getattr(result, key) for result in run.results), Decimal("0.00"))


def yearly_summary(store, year):
    """Quarter rows, year totals and per-run rows for saved pay runs dated in the year."""
    wanted = _year(year)
    buckets = {name: {"quarter": name, "row_sum": _empty_totals(), "employees": set(), "runs": []}
               for name in QUARTERS}
    year_totals = _empty_totals()
    year_employees = set()
    runs_year = []
    for run in saved_runs(store):
        if run.pay_date.year != wanted:
            continue
        bucket = buckets[quarter_of(run.pay_date)]
        ids = {result.employee_id for result in run.results}
        bucket["employees"].update(ids)
        year_employees.update(ids)
        bucket["row_sum"]["run_count"] += 1
        year_totals["run_count"] += 1
        for key in _RESULT_MONEY:
            amount = _run_money(run, key)
            bucket["row_sum"][key] += amount
            year_totals[key] += amount
        runs_year.append({"run_id": run.run_id, "pay_date": run.pay_date.isoformat(), "status": run.status,
                          "gross": _q(_run_money(run, "gross")), "net_pay": _q(_run_money(run, "net_pay")),
                          "employee_count": len(ids)})
    rows = []
    for name in QUARTERS:
        bucket = buckets[name]
        row = {"quarter": name}
        row.update({key: _q(bucket["row_sum"][key]) for key in _RESULT_MONEY})
        row["run_count"] = bucket["row_sum"]["run_count"]
        row["employee_count"] = len(bucket["employees"])
        rows.append(row)
    totals = {key: _q(year_totals[key]) for key in _RESULT_MONEY}
    totals["run_count"] = year_totals["run_count"]
    totals["employee_count"] = len(year_employees)
    runs_year.sort(key=lambda item: (item["pay_date"], item["run_id"]))
    return {"year": wanted, "rows": rows, "totals": totals, "runs": runs_year, "limits": LIMITS}


_CSV_COLUMNS = (("Quarter", "quarter"), ("Runs", "run_count"), ("Employees", "employee_count"),
                ("Gross", "gross"), ("Federal income tax", "income_tax"),
                ("Social Security employee", "ss_employee"), ("Medicare employee", "medicare_employee"),
                ("Additional Medicare", "additional_medicare"), ("Social Security employer", "ss_employer"),
                ("Medicare employer", "medicare_employer"), ("FUTA employer", "futa_employer"),
                ("State income tax", "state_income_tax"), ("Net pay", "net_pay"))
_STATE_CSV_COLUMNS = (("SUTA employer", "suta_employer"),
                      ("State leave employee", "leave_employee"),
                      ("State leave employer", "leave_employer"))


def _csv_cell(key, value):
    if key in ("quarter", "run_count", "employee_count"):
        return str(value)
    return format(_q(value), "f")


def summary_csv(summary, include_state_costs=False):
    """CSV text of quarterly rows plus a TOTAL row. Deterministic, newline terminated.

    The default columns are unchanged for older reports. Pass include_state_costs=True to
    append SUTA employer, state leave employee and state leave employer columns.
    """
    columns = _CSV_COLUMNS + (_STATE_CSV_COLUMNS if include_state_costs else ())
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([label for label, _ in columns])
    for row in summary["rows"]:
        writer.writerow([_csv_cell(key, row[key]) for _, key in columns])
    totals = dict(summary["totals"])
    totals["quarter"] = "TOTAL"
    writer.writerow([_csv_cell(key, totals[key]) for _, key in columns])
    return output.getvalue()
