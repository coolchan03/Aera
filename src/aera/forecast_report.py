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


# --- Per-party forecasts and profitability / spending reports -------------------------------------

PROFITABILITY_LIMIT = ("Cost of sales is not stored on saved invoices, so customer cost, gross profit "
                       "and margin are unavailable; they are shown as unavailable, never as zero.")
FORECAST_PARTY_LIMIT = ("Per-party forecast is the mean of saved document totals in the history window; "
                        "no growth, seasonality, credits, refunds or cost allocation is assumed.")


def _party_names(store):
    raw = load_state(store).get("parties", [])
    if not isinstance(raw, list):
        raise ForecastReportError("Saved party records have an unexpected shape.")
    names = {}
    for party in raw:
        if not isinstance(party, dict) or not party.get("id"):
            raise ForecastReportError("A saved party record is damaged.")
        names[str(party["id"])] = str(party.get("name") or party["id"])
    return names


def _validated_document(doc, kind=None):
    if not isinstance(doc, dict):
        raise ForecastReportError("A saved document has a damaged record.")
    if kind is not None and doc.get("kind") != kind:
        return None
    posted_on = str(doc.get("posted_on") or "")
    if len(posted_on) < 7 or posted_on[:4] < "0000":
        raise ForecastReportError("A saved document has a damaged date.")
    try:
        date.fromisoformat(posted_on[:10])
        index = _month_index(posted_on[:7])
    except ValueError:
        raise ForecastReportError("A saved document has a damaged date.") from None
    try:
        amount = Decimal(str(doc.get("total")))
    except (InvalidOperation, ValueError):
        raise ForecastReportError("A saved document has a damaged total.") from None
    if not amount.is_finite():
        raise ForecastReportError("A saved document has a damaged total.")
    return index, amount.quantize(CENT, rounding=ROUND_HALF_UP)


def forecast_by_party(store, kind, history_months=6, horizon=3, as_of=None):
    """Forecast the next horizon months for each customer (AR) or vendor (AP) separately.

    Each party's forecast is the mean of that party's saved document totals over the same history
    window as `forecast`. Read-only. A party with no documents in the window is omitted, not shown
    as a zero forecast.
    """
    if kind not in KINDS:
        raise ForecastReportError("Kind must be AR (customer invoices) or AP (vendor bills).")
    months = _int_in_range(history_months, "History months")
    steps = _int_in_range(horizon, "Horizon")
    day = _iso(as_of, "As-of date")
    end_index = _month_index(day[:7])
    indexes = list(range(end_index - months + 1, end_index + 1))
    names = _party_names(store)
    buckets = {}
    for doc in _saved_documents(store):
        checked = _validated_document(doc, kind)
        if checked is None:
            continue
        index, amount = checked
        if index not in indexes:
            continue
        party = str(doc.get("party") or "")
        if not party:
            raise ForecastReportError("A saved document has no party.")
        buckets.setdefault(party, {i: Decimal("0.00") for i in indexes})
        buckets[party][index] += amount
    parties = []
    for party in sorted(buckets, key=lambda p: (names.get(p, p).lower(), p)):
        history = [{"month": _month_text(i), "total": buckets[party][i]} for i in indexes]
        party_name = names.get(party, party)
        try:
            result = forecast_from_inputs(party_name, {row["month"]: row["total"] for row in history}, steps)
        except ForecastError as error:
            raise ForecastReportError(str(error)) from None
        monthly = result["monthly_forecast"]
        forecast_rows = [{"month": _month_text(end_index + offset), "amount": monthly}
                         for offset in range(1, steps + 1)]
        parties.append({"party_id": party, "party_name": party_name, "history": history,
                        "months_used": list(result["months_used"]), "monthly_forecast": monthly,
                        "forecast_rows": forecast_rows,
                        "forecast_total": (monthly * steps).quantize(CENT, rounding=ROUND_HALF_UP),
                        "basis": "mean of past months"})
    return {"kind": kind, "basis": "mean of past months", "history_months": months,
            "horizon": steps, "parties": parties,
            "limits": (FORECAST_PARTY_LIMIT,) + LIMITS}


def forecast_by_party_csv(result):
    """CSV with Party, Section, Month, Amount: History rows then Forecast rows per party."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Party", "Section", "Month", "Amount"])
    for party in result["parties"]:
        for row in party["history"]:
            writer.writerow([party["party_name"], "History", row["month"], f"{row['total']:.2f}"])
        for row in party["forecast_rows"]:
            writer.writerow([party["party_name"], "Forecast", row["month"], f"{row['amount']:.2f}"])
    return out.getvalue()


def _party_saved_totals(store, kind, as_of=None):
    """Return (names, rows) for saved documents of one kind, optionally up to an as-of date."""
    cutoff = None if as_of is None else _iso(as_of, "As-of date")
    names = _party_names(store)
    totals = {}
    for doc in _saved_documents(store):
        checked = _validated_document(doc, kind)
        if checked is None:
            continue
        posted_on = str(doc.get("posted_on"))
        if cutoff is not None and posted_on[:10] > cutoff:
            continue
        party = str(doc.get("party") or "")
        if not party:
            raise ForecastReportError("A saved document has no party.")
        row = totals.setdefault(party, {"invoiced": Decimal("0.00"), "credits": Decimal("0.00"),
                                        "refunds": Decimal("0.00"), "documents": 0})
        row["invoiced"] += checked[1]
        row["documents"] += 1
        for field, key in (("credits", "credits"), ("refunds", "refunds")):
            for entry in doc.get(field, []) or []:
                # credits are [credit_id, amount] or [credit_id, amount, date];
                # refunds are [refund_id, payment_id, amount] or with a trailing date.
                minimum = 2 if field == "credits" else 3
                if not isinstance(entry, (list, tuple)) or len(entry) < minimum:
                    raise ForecastReportError(f"A saved document has a damaged {field} record.")
                amount_text = entry[1] if field == "credits" else entry[2]
                try:
                    amount = Decimal(str(amount_text))
                except (InvalidOperation, ValueError):
                    raise ForecastReportError(f"A saved document has a damaged refund or credit amount.") from None
                if not amount.is_finite() or amount < 0:
                    raise ForecastReportError("A saved document has a damaged refund or credit amount.")
                row[key] += amount.quantize(CENT, rounding=ROUND_HALF_UP)
    rows = []
    for party in sorted(totals, key=lambda p: (names.get(p, p).lower(), p)):
        data = totals[party]
        rows.append({"party_id": party, "party_name": names.get(party, party),
                     "invoiced": data["invoiced"], "credits": data["credits"],
                     "refunds": data["refunds"],
                     "net_invoiced": data["invoiced"] - data["credits"] - data["refunds"],
                     "documents": data["documents"]})
    return rows


def customer_profitability(store, as_of=None):
    """Customer revenue from saved invoices. Cost, gross profit and margin are explicitly unavailable.

    Saved invoices do not carry a cost of sales, so this report never guesses a cost or margin.
    Credits and refunds saved on documents are shown separately and subtracted only in the
    document-value 'net_invoiced' total; no cash or ledger calculation is implied.
    """
    rows = []
    for item in _party_saved_totals(store, "AR", as_of):
        rows.append({**item, "revenue": item["invoiced"], "cost": None, "gross_profit": None,
                     "margin": None, "cost_status": "unavailable: cost data is not saved"})
    return {"as_of": None if as_of is None else _iso(as_of, "As-of date"),
            "rows": rows,
            "limits": (PROFITABILITY_LIMIT, "Revenue is the saved invoice total less saved credits and refunds."),
            "cost_available": False}


def customer_profitability_csv(result):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Customer", "Invoiced", "Credits", "Refunds", "Net invoiced", "Cost",
                     "Gross profit", "Margin", "Cost status"])
    for row in result["rows"]:
        writer.writerow([row["party_name"], f"{row['invoiced']:.2f}", f"{row['credits']:.2f}",
                         f"{row['refunds']:.2f}", f"{row['net_invoiced']:.2f}", "", "", "",
                         row["cost_status"]])
    return out.getvalue()


def vendor_spending(store, as_of=None):
    """Vendor spending from saved bills (bill totals, credits and refunds), read-only."""
    rows = _party_saved_totals(store, "AP", as_of)
    return {"as_of": None if as_of is None else _iso(as_of, "As-of date"), "rows": rows,
            "limits": ("Saved bill totals less saved credits and refunds; no cash-basis or tax-basis claim.",)}


def vendor_spending_csv(result):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Vendor", "Billed", "Credits", "Refunds", "Net billed", "Documents"])
    for row in result["rows"]:
        writer.writerow([row["party_name"], f"{row['invoiced']:.2f}", f"{row['credits']:.2f}",
                         f"{row['refunds']:.2f}", f"{row['net_invoiced']:.2f}", row["documents"]])
    return out.getvalue()
