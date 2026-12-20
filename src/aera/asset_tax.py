"""Saved tax depreciation data by asset, year and jurisdiction (records group "asset_tax").

No tax rate, method or rule is built in. A value the user has not sourced is stored and
reported as MISSING; every line needs a source reference. The annual report reuses
aera.tax_depreciation.tax_ready_report and never plugs missing values into the total.
"""
import csv
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
from uuid import uuid4

from aera.company_records import load_state, update_group
from aera.tax_depreciation import TaxDepreciationError, tax_ready_report
from aera.tax_rules import MISSING

GROUP = "asset_tax"
_CENT = Decimal("0.01")
_FIELDS = ("line_id", "asset_id", "year", "jurisdiction", "method", "rate", "amount", "source")


class AssetTaxError(ValueError):
    pass


def _text(value, label, limit=300, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise AssetTaxError(f"{label} must be text")
    clean = value.strip()
    if required and not clean:
        raise AssetTaxError(f"{label} is required")
    if len(clean) > limit:
        raise AssetTaxError(f"{label} must be at most {limit} characters")
    return clean


def _year(value):
    if isinstance(value, bool):
        raise AssetTaxError("Year must be a four-digit whole number from 1900 to 2100")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise AssetTaxError("Year must be a four-digit whole number from 1900 to 2100") from None
    if str(value).strip() != str(number) or not 1900 <= number <= 2100:
        raise AssetTaxError("Year must be a four-digit whole number from 1900 to 2100")
    return number


def _is_missing(value):
    return value is MISSING or (isinstance(value, str) and value.strip().upper() == "MISSING")


def _money_or_missing(value, label):
    if _is_missing(value):
        return MISSING
    if isinstance(value, bool):
        raise AssetTaxError(f"{label} must be a number or MISSING")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise AssetTaxError(f"{label} must be a number or MISSING") from None
    if not number.is_finite() or number < 0:
        raise AssetTaxError(f"{label} must be a finite non-negative number or MISSING")
    if number.as_tuple().exponent < -2:
        raise AssetTaxError(f"{label} can have at most 2 decimal places")
    return number.quantize(_CENT, rounding=ROUND_HALF_UP)


def _rate_or_missing(value):
    if _is_missing(value):
        return MISSING
    if isinstance(value, bool):
        raise AssetTaxError("Rate must be a number or MISSING")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise AssetTaxError("Rate must be a number or MISSING") from None
    if not number.is_finite() or number < 0 or number > 100:
        raise AssetTaxError("Rate must be between 0 and 100 or MISSING")
    if number.as_tuple().exponent < -6:
        raise AssetTaxError("Rate can have at most 6 decimal places")
    return number


def _asset_ids(store):
    raw = load_state(store).get("assets", [])
    if not isinstance(raw, list):
        raise AssetTaxError("Saved assets group has an unexpected shape")
    ids = set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("asset_id"), str) or not item["asset_id"]:
            raise AssetTaxError("A saved asset has no usable id")
        ids.add(item["asset_id"])
    return ids


def _encode_line(fields, asset_ids, *, line_id=None):
    if not isinstance(fields, dict):
        raise AssetTaxError("Tax depreciation line must be an object")
    allowed = {"asset_id", "year", "jurisdiction", "method", "rate", "amount", "source"}
    unknown = set(fields) - allowed
    if unknown:
        raise AssetTaxError(f"Unknown tax depreciation field {sorted(unknown)[0]!r}")
    asset_id = _text(fields.get("asset_id"), "Asset id", 128, required=True)
    if asset_id not in asset_ids:
        raise AssetTaxError(f"Asset {asset_id!r} does not exist in this company")
    year = _year(fields.get("year"))
    jurisdiction = _text(fields.get("jurisdiction"), "Jurisdiction", 64, required=True)
    method_value = fields.get("method", MISSING)
    method = "MISSING" if _is_missing(method_value) else _text(method_value, "Method", 100, required=True)
    rate = _rate_or_missing(fields.get("rate", MISSING))
    rate_text = "MISSING" if rate is MISSING else format(rate, "f")
    amount = _money_or_missing(fields.get("amount", MISSING), "Amount")
    amount_text = "MISSING" if amount is MISSING else format(amount, "f")
    source = _text(fields.get("source"), "Source", 500, required=True)
    return {"line_id": line_id or uuid4().hex, "asset_id": asset_id, "year": year,
            "jurisdiction": jurisdiction, "method": method, "rate": rate_text,
            "amount": amount_text, "source": source}


def _decode_line(raw, asset_ids):
    if not isinstance(raw, dict) or set(raw) != set(_FIELDS):
        raise AssetTaxError("A saved tax depreciation line is incomplete or has unknown fields")
    line_id = raw.get("line_id")
    if not isinstance(line_id, str) or not line_id.strip() or len(line_id) > 128:
        raise AssetTaxError("A saved tax depreciation line has an invalid id")
    fields = {key: raw[key] for key in _FIELDS if key != "line_id"}
    encoded = _encode_line(fields, asset_ids, line_id=line_id.strip())
    if encoded != raw:
        raise AssetTaxError("A saved tax depreciation line is not in normalized form")
    return encoded


def _load(store):
    raw = load_state(store).get(GROUP, {"lines": []})
    if not isinstance(raw, dict) or set(raw) != {"lines"}:
        raise AssetTaxError("Saved asset tax data has an unexpected shape")
    if not isinstance(raw["lines"], list):
        raise AssetTaxError("Saved asset tax lines must be a list")
    asset_ids = _asset_ids(store)
    lines, seen = [], set()
    for item in raw["lines"]:
        line = _decode_line(item, asset_ids)
        if line["line_id"] in seen:
            raise AssetTaxError("A tax depreciation line id is saved twice")
        seen.add(line["line_id"])
        lines.append(line)
    return lines


def _save(store, lines):
    update_group(store, GROUP, dict, lambda _old: ({"lines": [dict(line) for line in lines]}, None))


def _view(line):
    def value(text):
        return MISSING if text == "MISSING" else Decimal(text)

    return {"line_id": line["line_id"], "asset_id": line["asset_id"], "year": line["year"],
            "jurisdiction": line["jurisdiction"],
            "method": MISSING if line["method"] == "MISSING" else line["method"],
            "rate": MISSING if line["rate"] == "MISSING" else Decimal(line["rate"]),
            "amount": value(line["amount"]), "source": line["source"]}


def save_line(store, fields):
    """Save one per-asset/year/jurisdiction tax depreciation line with its source.

    amount, rate and method may be MISSING; no value is guessed. A line with no source is
    refused. One line per asset, year, jurisdiction and method is allowed.
    """
    line = _encode_line(fields, _asset_ids(store))
    existing = _load(store)
    for other in existing:
        if (other["asset_id"], other["year"], other["jurisdiction"], other["method"]) == (
                line["asset_id"], line["year"], line["jurisdiction"], line["method"]):
            raise AssetTaxError("A tax depreciation line for that asset, year, jurisdiction and method "
                                "already exists. Nothing was saved.")
    _save(store, existing + [line])
    return _view(line)


def list_lines(store, year=None, jurisdiction=None):
    """Saved tax depreciation lines, optionally filtered by year and jurisdiction."""
    out = _load(store)
    if year is not None:
        year = _year(year)
    if jurisdiction is not None:
        jurisdiction = _text(jurisdiction, "Jurisdiction", 64, required=True)
    return [_view(line) for line in out
            if (year is None or line["year"] == year)
            and (jurisdiction is None or line["jurisdiction"] == jurisdiction)]


def remove_line(store, line_id):
    """Remove one saved tax depreciation line. Raises when it does not exist."""
    lines = _load(store)
    found = next((line for line in lines if line["line_id"] == line_id), None)
    if found is None:
        raise AssetTaxError(f"No saved tax depreciation line with id {line_id!r}")
    _save(store, [line for line in lines if line["line_id"] != line_id])
    return _view(found)


def annual_report(store, year, jurisdiction=None):
    """Annual tax-ready report for one year, optionally one jurisdiction.

    Lines keep MISSING values; the total includes only sourced amounts. Every line names its
    source. Returns {"lines", "total", "missing" (asset ids), "missing_fields", "year",
    "jurisdiction"}.
    """
    year = _year(year)
    if jurisdiction is not None:
        jurisdiction = _text(jurisdiction, "Jurisdiction", 64, required=True)
    lines = _load(store)
    selected = [line for line in lines
                if line["year"] == year
                and (jurisdiction is None or line["jurisdiction"] == jurisdiction)]
    report_lines = []
    missing_fields = []
    for line in selected:
        missing = tuple(name for name in ("amount", "rate", "method") if line[name] == "MISSING")
        if missing:
            missing_fields.append({"line_id": line["line_id"], "asset_id": line["asset_id"],
                                   "fields": missing})
        report_lines.append({"asset_id": line["asset_id"], "jurisdiction": line["jurisdiction"],
                             "year": line["year"],
                             "method": MISSING if line["method"] == "MISSING" else line["method"],
                             "rate": MISSING if line["rate"] == "MISSING" else Decimal(line["rate"]),
                             "amount": MISSING if line["amount"] == "MISSING" else Decimal(line["amount"]),
                             "source": line["source"], "line_id": line["line_id"]})
    try:
        checked = tax_ready_report(report_lines)
    except TaxDepreciationError as error:
        raise AssetTaxError(str(error)) from None
    return {"year": year, "jurisdiction": jurisdiction, "lines": checked["lines"],
            "total": checked["total"], "missing": checked["missing"],
            "missing_fields": missing_fields}


def annual_csv(store, year, jurisdiction=None):
    """CSV of the annual tax-ready report. Missing values are written as MISSING, never 0."""
    report = annual_report(store, year, jurisdiction)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["line_id", "asset_id", "year", "jurisdiction", "method", "rate", "amount", "source"])
    for line in report["lines"]:
        writer.writerow([
            line["line_id"], line["asset_id"], line["year"], line["jurisdiction"],
            "MISSING" if line["method"] is MISSING else line["method"],
            "MISSING" if line["rate"] is MISSING else format(line["rate"], "f"),
            "MISSING" if line["amount"] is MISSING else format(line["amount"], "f"),
            line["source"],
        ])
    return out.getvalue()
