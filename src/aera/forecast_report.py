"""Revenue and bill forecast from saved documents (read-only).

The history is the sum of saved invoice totals (AR) or saved bill totals (AP) for each of the
last calendar months ending with the as-of month. The forecast is the mean of those months
(aera.forecasts.forecast_from_inputs): no growth, seasonality or outside data is assumed.
Saved totals include any tax saved on the document. Nothing is written and nothing is posted.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import csv
import io

from aera.company_records import load_state
from aera.forecasts import ForecastError, forecast_from_inputs

CENT = Decimal("0.01")
KINDS = {"AR": "Customer invoices (AR)", "AP": "Vendor bills (AP)"}
LIMITS = ("Mean of saved document totals only; no growth or seasonality is assumed.",
          "Saved totals include any sales or purchase tax saved on the documents.",
          "A forecast is an estimate, not a guarantee; no ledger postings are made or changed.")


class ForecastReportError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _int_in_range(value, label):
    if isinstance(value, bool):
        raise ForecastReportError(f"{label} must be a whole number from 1 to 60.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ForecastReportError(f"{label} must be a whole number from 1 to 60.") from None
    if str(value).strip() != str(number) or not 1 <= number <= 60:
        raise ForecastReportError(f"{label} must be a whole number from 1 to 60.")
    return number


def _iso(value, label):
    if value is None or str(value).strip() == "":
        return date.today().isoformat()
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise ForecastReportError(f"{label} must be an ISO date (YYYY-MM-DD).") from None


def _month_index(ym):
    year, month = ym.split("-")
    return int(year) * 12 + int(month) - 1


def _month_text(index):
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _saved_documents(store):
    raw = load_state(store).get("receivables")
    if raw is None:
        return []
    try:
        data = raw.to_dict() if hasattr(raw, "to_dict") else raw
    except Exception as error:  # damaged saved book is reported, not raised raw
        raise ForecastReportError(f"Saved receivable records cannot be read: {error}") from None
    if not isinstance(data, dict) or not isinstance(data.get("documents", []), list):
        raise ForecastReportError("Saved receivable records have an unexpected shape.")
    return data.get("documents", [])


def monthly_history(store, kind, history_months, as_of=None):
    """Saved document totals for each of the last history_months calendar months (oldest first)."""
    if kind not in KINDS:
        raise ForecastReportError("Kind must be AR (customer invoices) or AP (vendor bills).")
    months = _int_in_range(history_months, "History months")
    day = _iso(as_of, "As-of date")
    end_index = _month_index(day[:7])
    indexes = list(range(end_index - months + 1, end_index + 1))
    totals = {index: Decimal("0.00") for index in indexes}
    for doc in _saved_documents(store):
        if not isinstance(doc, dict) or doc.get("kind") != kind:
            continue
        posted_on = str(doc.get("posted_on") or "")
        if len(posted_on) < 7 or posted_on[:4] < "0000":
            raise ForecastReportError("A saved document has a damaged date.")
        try:
            index = _month_index(posted_on[:7])
        except ValueError:
            raise ForecastReportError("A saved document has a damaged date.") from None
        if index not in totals:
            continue
        try:
            amount = Decimal(str(doc.get("total")))
        except (InvalidOperation, ValueError):
            raise ForecastReportError("A saved document has a damaged total.") from None
        if not amount.is_finite():
            raise ForecastReportError("A saved document has a damaged total.")
        totals[index] += amount.quantize(CENT, rounding=ROUND_HALF_UP)
    return [{"month": _month_text(index), "total": totals[index]} for index in indexes]


def forecast(store, kind, history_months=6, horizon=3, as_of=None):
    """Forecast the next horizon months as the mean of the history months. Read-only."""
    if kind not in KINDS:
        raise ForecastReportError("Kind must be AR (customer invoices) or AP (vendor bills).")
    months = _int_in_range(history_months, "History months")
    steps = _int_in_range(horizon, "Horizon")
    day = _iso(as_of, "As-of date")
    history = monthly_history(store, kind, months, day)
    try:
        result = forecast_from_inputs(KINDS[kind], {row["month"]: row["total"] for row in history}, steps)
    except ForecastError as error:
        raise ForecastReportError(str(error)) from None
    monthly = result["monthly_forecast"]
    end_index = _month_index(day[:7])
    forecast_rows = [{"month": _month_text(end_index + offset), "amount": monthly}
                     for offset in range(1, steps + 1)]
    return {"kind": kind, "basis": "mean of past months", "history": history,
            "monthly_forecast": monthly, "horizon": steps,
            "forecast_total": (monthly * steps).quantize(CENT, rounding=ROUND_HALF_UP),
            "forecast_rows": forecast_rows, "limits": LIMITS}


def forecast_csv(result):
    """CSV text with a Section, Month, Amount header: History rows then Forecast rows."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Section", "Month", "Amount"])
    for row in result["history"]:
        writer.writerow(["History", row["month"], f"{row['total']:.2f}"])
    for row in result["forecast_rows"]:
        writer.writerow(["Forecast", row["month"], f"{row['amount']:.2f}"])
    return out.getvalue()
