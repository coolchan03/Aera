"""Versioned forecasts modeled after budgets. Pure, exact decimals; saved versions are immutable.

A forecast version stores caller-supplied monthly amounts keyed by (party, "YYYY-MM"). It never
invents history. Revisions need a reason, versions are numbered from 1, and comparison reports the
difference version B minus version A. The forecast_versions records group saves the version book
in the company file; JSON payload helpers remain available for export and import.
"""
import csv
import io
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

from aera.forecasts import ForecastError, forecast_from_inputs

PERIOD = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
CENT = Decimal("0.01")


class ForecastVersionError(ValueError):
    pass


def _clean_party(value):
    if not isinstance(value, str) or not value.strip():
        raise ForecastVersionError("a forecast line needs a party name")
    return value.strip()


def _clean_inputs(lines):
    if not isinstance(lines, dict) or not lines:
        raise ForecastVersionError("a forecast needs at least one monthly line")
    out = {}
    for key, amount in lines.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise ForecastVersionError("forecast line keys must be (party, 'YYYY-MM') pairs")
        party, period = _clean_party(key[0]), str(key[1])
        if not PERIOD.match(period):
            raise ForecastVersionError(f"invalid period {period!r}; use YYYY-MM")
        if not isinstance(amount, Decimal) or not amount.is_finite():
            raise ForecastVersionError("forecast amounts must be finite Decimals")
        if (party, period) in out:
            raise ForecastVersionError(f"duplicate forecast line for {party} {period}")
        out[(party, period)] = amount
    return out


@dataclass(frozen=True)
class ForecastVersion:
    name: str
    version: int
    lines: dict  # (party, "YYYY-MM") -> Decimal
    created_by: str
    reason: str = ""
    method: str = "mean"

    def parties(self):
        return sorted({party for party, _period in self.lines})


@dataclass(frozen=True)
class ForecastBook:
    versions: tuple = field(default=())

    def history(self, name):
        return [v for v in self.versions if v.name == name]

    def latest(self, name):
        history = self.history(name)
        if not history:
            raise ForecastVersionError(f"unknown forecast {name!r}")
        return history[-1]

    def get(self, name, version):
        match = next((v for v in self.history(name) if v.version == version), None)
        if match is None:
            raise ForecastVersionError(f"forecast {name!r} has no version {version}")
        return match

    def save(self, name, lines, created_by, reason=""):
        if not isinstance(name, str) or not name.strip():
            raise ForecastVersionError("a forecast needs a name")
        if not isinstance(created_by, str) or not created_by.strip():
            raise ForecastVersionError("a forecast needs a creator")
        frozen = _clean_inputs(lines)
        history = self.history(name.strip())
        if history:
            if history[-1].lines == frozen:
                return self, history[-1]
            if not isinstance(reason, str) or not reason.strip():
                raise ForecastVersionError("revising a forecast requires a reason")
        saved = ForecastVersion(name.strip(), len(history) + 1, frozen, created_by.strip(),
                                reason.strip() if isinstance(reason, str) else "")
        return ForecastBook(self.versions + (saved,)), saved

    def to_payload(self):
        return {"versions": [
            {"name": v.name, "version": v.version, "created_by": v.created_by, "reason": v.reason,
             "method": v.method,
             "lines": [[party, period, str(amount)]
                       for (party, period), amount in sorted(v.lines.items())]}
            for v in self.versions]}

    @classmethod
    def from_payload(cls, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("versions"), list):
            raise ForecastVersionError("saved forecast versions have an unexpected shape")
        versions = []
        seen = set()
        for item in payload["versions"]:
            if not isinstance(item, dict):
                raise ForecastVersionError("a saved forecast version is damaged")
            try:
                name = str(item["name"])
                number = item["version"]
                created_by = str(item["created_by"])
                reason = str(item.get("reason") or "")
                method = str(item.get("method") or "mean")
                lines = {(str(p), str(period)): Decimal(str(amount)) for p, period, amount in item["lines"]}
            except (KeyError, TypeError, ValueError):
                raise ForecastVersionError("a saved forecast version is damaged") from None
            if not isinstance(number, int) or isinstance(number, bool) or number < 1:
                raise ForecastVersionError("a saved forecast version number is invalid")
            if (name, number) in seen:
                raise ForecastVersionError("duplicate saved forecast version")
            seen.add((name, number))
            versions.append(ForecastVersion(name, number, _clean_inputs(lines), created_by, reason, method))
        return cls(tuple(versions))

    def to_json(self):
        return json.dumps(self.to_payload(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_json(cls, text):
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            raise ForecastVersionError("saved forecast versions are not valid JSON") from None
        return cls.from_payload(payload)


def forecast_version_csv(book, name, version=None):
    """CSV of one saved forecast version: Party, Period, Amount (sorted)."""
    chosen = book.latest(name) if version is None else book.get(name, version)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Forecast", "Version", "Party", "Period", "Amount"])
    for (party, period), amount in sorted(chosen.lines.items()):
        writer.writerow([chosen.name, chosen.version, party, period, f"{amount.quantize(CENT, rounding=ROUND_HALF_UP):.2f}"])
    return out.getvalue()


def run_forecast_version(book, name, horizon, version=None):
    """Forecast every party in a saved version from its months, using the mean method."""
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon < 1 or horizon > 60:
        raise ForecastVersionError("horizon must be a whole number from 1 to 60")
    chosen = book.latest(name) if version is None else book.get(name, version)
    results = []
    for party in chosen.parties():
        monthly = {period: amount for (p, period), amount in chosen.lines.items() if p == party}
        try:
            result = forecast_from_inputs(party, monthly, horizon)
        except ForecastError as error:
            raise ForecastVersionError(str(error)) from None
        results.append(result)
    return {"forecast": chosen.name, "version": chosen.version, "horizon": horizon,
            "method": chosen.method, "parties": results}


def compare_forecast_versions(book, name, version_a, version_b):
    """Compare two saved forecast versions. Difference is B minus A; a missing line counts as zero."""
    first = book.get(name, version_a)
    second = book.get(name, version_b)
    keys = sorted(set(first.lines) | set(second.lines))
    rows = []
    total_a = Decimal("0.00")
    total_b = Decimal("0.00")
    for party, period in keys:
        amount_a = first.lines.get((party, period), Decimal("0.00"))
        amount_b = second.lines.get((party, period), Decimal("0.00"))
        total_a += amount_a
        total_b += amount_b
        rows.append({"party": party, "period": period, "amount_a": amount_a, "amount_b": amount_b,
                     "difference": amount_b - amount_a})
    return {"name": first.name, "version_a": first.version, "version_b": second.version, "rows": rows,
            "total_a": total_a, "total_b": total_b, "total_difference": total_b - total_a}


def compare_versions(book, name, version_a, version_b):
    """Alias matching budget_tools.compare_versions for callers that treat budgets and forecasts alike."""
    return compare_forecast_versions(book, name, version_a, version_b)


def load_forecast_book(store):
    """Load saved forecast versions from the company file, or an empty book."""
    from aera.company_records import load_state
    return load_state(store).get("forecast_versions") or ForecastBook()


def save_forecast_version(store, name, lines, created_by, reason=""):
    """Save one immutable forecast version in the company file and return the saved version."""
    from aera.company_records import update_group

    def mutate(book):
        updated, saved = book.save(name, lines, created_by, reason)
        return updated, saved

    return update_group(store, "forecast_versions", ForecastBook, mutate)


def export_forecast_json(book):
    """Validated JSON text for a forecast version book; the caller stores it in an approved place."""
    if not isinstance(book, ForecastBook):
        raise ForecastVersionError("a forecast book is required")
    return book.to_json()


def import_forecast_json(text):
    """Read JSON text produced by export_forecast_json (or ForecastBook.to_json)."""
    return ForecastBook.from_json(text)


def forecast_version_payload(book, name, version=None):
    """JSON-able payload of one saved version, including its lines, creator and reason."""
    if not isinstance(book, ForecastBook):
        raise ForecastVersionError("a forecast book is required")
    chosen = book.latest(name) if version is None else book.get(name, version)
    return {"name": chosen.name, "version": chosen.version, "created_by": chosen.created_by,
            "reason": chosen.reason, "method": chosen.method,
            "lines": [[party, period, str(amount)]
                      for (party, period), amount in sorted(chosen.lines.items())]}


def save_forecast_version_json(text, name, lines, created_by, reason=""):
    """Load JSON text, save one new version and return (new JSON text, saved version).

    Pure helper: nothing is written to a company file. An identical version returns the same JSON.
    """
    book = import_forecast_json(text)
    updated, saved = book.save(name, lines, created_by, reason)
    return export_forecast_json(updated), saved
