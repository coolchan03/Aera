"""Lease payment schedules with dated modifications and termination events.

Pure exact-decimal logic. Dates and money are caller-supplied; no rate, discount or
accounting-standard rule is built in. A modification changes the monthly payment from its
effective date (and may set a new end date). A termination stops scheduled payments on its
effective date and includes an optional final payment on that date. Every event carries a
source reference so its terms can be tied back to the lease document.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")
KINDS = ("modification", "termination")


class LeaseScheduleError(ValueError):
    pass


def _date(value, label):
    if not isinstance(value, str):
        raise LeaseScheduleError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise LeaseScheduleError(f"{label} must be an ISO date (YYYY-MM-DD)") from None


def _money(value, label, *, positive=False):
    if isinstance(value, bool):
        raise LeaseScheduleError(f"{label} must be a number")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise LeaseScheduleError(f"{label} must be a number") from None
    if not number.is_finite():
        raise LeaseScheduleError(f"{label} must be finite")
    if number < 0:
        raise LeaseScheduleError(f"{label} cannot be negative")
    if positive and number <= 0:
        raise LeaseScheduleError(f"{label} must be positive")
    if number.as_tuple().exponent < -2:
        raise LeaseScheduleError(f"{label} can have at most 2 decimal places")
    return number.quantize(CENT)


def _text(value, label, limit=300, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise LeaseScheduleError(f"{label} must be text")
    clean = value.strip()
    if required and not clean:
        raise LeaseScheduleError(f"{label} is required")
    if len(clean) > limit:
        raise LeaseScheduleError(f"{label} must be at most {limit} characters")
    return clean


def add_months(start_iso, months):
    """The start date moved forward by months, clamped to the target month's last day."""
    start = date.fromisoformat(_date(start_iso, "Start date"))
    if isinstance(months, bool) or not isinstance(months, int):
        raise LeaseScheduleError("Months must be a whole number")
    index = start.month - 1 + months
    year = start.year + index // 12
    month = index % 12 + 1
    if not 1 <= year <= 9999:
        raise LeaseScheduleError("Month offset is outside the supported date range")
    last = monthrange(year, month)[1]
    return date(year, month, min(start.day, last)).isoformat()


def _months_between(start_iso, end_iso):
    start, end = date.fromisoformat(start_iso), date.fromisoformat(end_iso)
    months = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        months -= 1
    return max(0, months)


def normalize_events(events, start_date=None):
    """Validate event dictionaries and return normalized copies in effective-date order.

    Modification fields: kind, effective_date, monthly_payment, optional new_end_date, source.
    Termination fields: kind, effective_date, optional final_payment, source.
    """
    if events is None:
        return ()
    if not isinstance(events, (list, tuple)):
        raise LeaseScheduleError("Lease events must be a list")
    out = []
    seen_dates = set()
    for index, raw in enumerate(events):
        label = f"Lease event {index + 1}"
        if not isinstance(raw, dict):
            raise LeaseScheduleError(f"{label} must be an object")
        kind = raw.get("kind")
        if kind not in KINDS:
            raise LeaseScheduleError(f"{label} kind must be modification or termination")
        if kind == "modification":
            allowed = {"kind", "effective_date", "monthly_payment", "new_end_date", "source"}
            required = {"kind", "effective_date", "monthly_payment", "source"}
        else:
            allowed = {"kind", "effective_date", "final_payment", "source"}
            required = {"kind", "effective_date", "source"}
        if set(raw) - allowed:
            raise LeaseScheduleError(f"{label} has unknown fields")
        if not required <= set(raw):
            raise LeaseScheduleError(f"{label} is missing required fields")
        effective = _date(raw["effective_date"], f"{label} effective date")
        if start_date is not None and effective < start_date:
            raise LeaseScheduleError(f"{label} effective date cannot precede the lease start date")
        if effective in seen_dates:
            raise LeaseScheduleError("Two lease events cannot share an effective date")
        seen_dates.add(effective)
        source = _text(raw["source"], f"{label} source", required=True)
        if kind == "modification":
            event = {"kind": kind, "effective_date": effective,
                     "monthly_payment": _money(raw["monthly_payment"], f"{label} monthly payment",
                                               positive=True),
                     "new_end_date": "", "source": source}
            if raw.get("new_end_date") not in (None, ""):
                end = _date(raw["new_end_date"], f"{label} new end date")
                if start_date is not None and end < start_date:
                    raise LeaseScheduleError(f"{label} new end date cannot precede the lease start date")
                if end < effective:
                    raise LeaseScheduleError(f"{label} new end date cannot precede its effective date")
                event["new_end_date"] = end
        else:
            event = {"kind": kind, "effective_date": effective,
                     "final_payment": _money(raw.get("final_payment", "0") or "0",
                                             f"{label} final payment"), "source": source}
        out.append(event)
    out.sort(key=lambda item: item["effective_date"])
    if start_date is not None:
        _validate_event_order(out, start_date)
    return tuple(out)


def _validate_event_order(events, start_date):
    """Refuse termination followed by another event on a later date."""
    for previous, current in zip(events, events[1:]):
        if previous["kind"] == "termination":
            raise LeaseScheduleError("No lease event can follow a termination")


def _effective_end(start_date, term_months, events):
    if isinstance(term_months, bool) or not isinstance(term_months, int) or not 1 <= term_months <= 600:
        raise LeaseScheduleError("Term months must be a whole number from 1 to 600")
    end = add_months(start_date, term_months - 1)
    for event in events:
        if event["effective_date"] > end:
            raise LeaseScheduleError(
                f"Lease event on {event['effective_date']} is after the scheduled lease end {end}")
        if event["kind"] == "modification" and event.get("new_end_date"):
            candidate = event["new_end_date"]
            if _months_between(start_date, candidate) > 600:
                raise LeaseScheduleError("A modified lease end cannot exceed 600 months from the start")
            end = candidate
    return end


def lease_schedule(start_date, term_months, monthly_payment, events=()):
    """Build the monthly payment schedule with dated modifications and termination.

    Returns {"rows": tuple of {"period", "date", "amount" (Decimal), "source", "kind"},
    "total": Decimal, "events": normalized events, "end_date": effective scheduled end}.
    """
    start = _date(start_date, "Start date")
    base_payment = _money(monthly_payment, "Monthly payment")
    normalized = normalize_events(events, start)
    _validate_event_order(normalized, start)
    end_date = _effective_end(start, term_months, normalized)
    termination = next((event for event in normalized if event["kind"] == "termination"), None)
    if termination is not None and termination["effective_date"] > end_date:
        raise LeaseScheduleError("Termination effective date is after the scheduled lease end")
    modifications = [event for event in normalized if event["kind"] == "modification"]
    rows = []
    period = 0
    for offset in range(0, 602):
        day = add_months(start, offset)
        if day > end_date:
            break
        if termination is not None and day >= termination["effective_date"]:
            break
        active = [event for event in modifications if event["effective_date"] <= day]
        if active:
            amount = active[-1]["monthly_payment"]
            source = active[-1]["source"]
        else:
            amount = base_payment
            source = "scheduled"
        period += 1
        rows.append({"period": period, "date": day, "amount": amount, "source": source, "kind": "scheduled"})
    if termination is not None and termination["final_payment"] > 0:
        period += 1
        rows.append({"period": period, "date": termination["effective_date"],
                     "amount": termination["final_payment"], "source": termination["source"],
                     "kind": "termination"})
    return {"rows": tuple(rows), "total": sum((row["amount"] for row in rows), Decimal("0.00")),
            "events": normalized, "end_date": end_date}
