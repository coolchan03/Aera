"""User-defined positive-pay layouts for check registers.

A bank's positive-pay file layout comes from that bank's specification.  This module does
not ship or claim any certified bank format.  A caller supplies a validated
:class:`PositivePayProfile` (or saves several in a :class:`PositivePayLibrary`) describing
delimited or fixed-width records, field order and widths, date and amount formatting,
status/void codes, header lines and an optional trailer template.  Rendering refuses data
that cannot fit or that would make checks ambiguous; it never silently truncates a check
number or amount.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import csv
import io
import json
import os
from pathlib import Path
import string
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from aera.checks import CheckError, CheckRegister


class PositivePayError(CheckError):
    """Refused positive-pay profile, save file or register export."""


POSITIVE_PAY_FIELDS = ("account", "check_number", "issue_date", "amount", "payee", "status")
PROFILE_SCHEMA = "aera-positive-pay-profile/1"
LIBRARY_SCHEMA = "aera-positive-pay-library/1"
FORMATS = ("delimited", "fixed")
AMOUNT_STYLES = ("decimal", "implied")
VOID_MODES = ("status", "debit_credit")
DATE_FORMATS = ("%Y%m%d", "%Y-%m-%d", "%m/%d/%Y", "%m%d%Y", "%d/%m/%Y", "%Y/%m/%d")
TRAILER_FIELDS = ("row_count", "issued_count", "issued_total", "void_count", "void_total",
                  "amount_total", "account")
LINE_ENDINGS = ("\n", "\r\n")
_PROFILE_KEYS = {"schema", "name", "bank_name", "format", "fields", "delimiter", "date_format",
                 "amount_places", "amount_style", "void_mode", "include_voids", "issued_code",
                 "void_code", "column_header", "header_lines", "trailer_template", "line_ending"}
_FIELD_KEYS = {"source", "header", "width", "align", "pad"}


def _text(value: Any, label: str, *, allow_empty: bool = False, limit: int = 200) -> str:
    if not isinstance(value, str):
        raise PositivePayError(f"{label} must be text.")
    if "\r" in value or "\n" in value:
        raise PositivePayError(f"{label} must be one line.")
    if not allow_empty and not value.strip():
        raise PositivePayError(f"{label} is required.")
    if len(value) > limit:
        raise PositivePayError(f"{label} has more than {limit} characters.")
    return value


def _single_code(value: Any, label: str) -> str:
    text = _text(value, label, limit=20)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise PositivePayError(f"{label} cannot contain control characters.")
    return text


@dataclass(frozen=True)
class PositivePayField:
    """One output column/field. ``width`` is required for fixed-width profiles only."""
    source: str
    header: str = ""
    width: Optional[int] = None
    align: str = "left"
    pad: str = " "

    def __post_init__(self):
        if self.source not in POSITIVE_PAY_FIELDS:
            raise PositivePayError(f"Unknown positive-pay field {self.source!r}; "
                                   f"use one of {', '.join(POSITIVE_PAY_FIELDS)}.")
        header = self.header or self.source
        object.__setattr__(self, "header", _text(header, f"{self.source} header", limit=80))
        if self.width is not None:
            if isinstance(self.width, bool) or not isinstance(self.width, int) or self.width <= 0:
                raise PositivePayError(f"{self.source} width must be a whole number above zero.")
            if self.width > 500:
                raise PositivePayError(f"{self.source} width cannot be more than 500.")
        if self.align not in ("left", "right"):
            raise PositivePayError(f"{self.source} align must be left or right.")
        if not isinstance(self.pad, str) or len(self.pad) != 1 or self.pad not in (" ", "0"):
            raise PositivePayError(f"{self.source} pad must be one space or one zero.")

    def to_dict(self) -> Dict[str, Any]:
        return {"source": self.source, "header": self.header, "width": self.width,
                "align": self.align, "pad": self.pad}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PositivePayField":
        if not isinstance(data, Mapping):
            raise PositivePayError("Each positive-pay field must be an object.")
        missing = _FIELD_KEYS - set(data)
        extra = set(data) - _FIELD_KEYS
        if missing:
            raise PositivePayError(f"Positive-pay field is missing: {', '.join(sorted(missing))}.")
        if extra:
            raise PositivePayError(f"Positive-pay field has unknown keys: {', '.join(sorted(extra))}.")
        return cls(data["source"], data["header"], data["width"], data["align"], data["pad"])


def _check_trailer_template(template: str) -> None:
    if "\r" in template or "\n" in template:
        raise PositivePayError("Trailer template must be one line.")
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as error:
        raise PositivePayError(f"Trailer template is not valid: {error}") from None
    for _literal, field_name, format_spec, conversion in parsed:
        if field_name is None:
            continue
        if field_name not in TRAILER_FIELDS:
            raise PositivePayError(
                f"Trailer template uses unknown value {{{field_name}}}; allowed: "
                f"{', '.join(TRAILER_FIELDS)}.")
        if format_spec or conversion:
            raise PositivePayError("Trailer template placeholders cannot have format specs or conversions.")


@dataclass(frozen=True)
class PositivePayProfile:
    """A validated positive-pay profile supplied from a bank specification."""
    name: str
    fields: Tuple[PositivePayField, ...]
    format: str = "delimited"
    delimiter: str = ","
    date_format: str = "%Y-%m-%d"
    amount_places: int = 2
    amount_style: str = "decimal"
    void_mode: str = "status"
    include_voids: bool = True
    issued_code: str = ""
    void_code: str = ""
    column_header: bool = True
    header_lines: Tuple[str, ...] = ()
    trailer_template: str = ""
    line_ending: str = "\n"
    bank_name: str = ""

    def __post_init__(self):
        object.__setattr__(self, "name", _text(self.name, "Profile name", limit=100))
        object.__setattr__(self, "bank_name", _text(self.bank_name, "Bank name", allow_empty=True, limit=120))
        if self.format not in FORMATS:
            raise PositivePayError("Profile format must be delimited or fixed.")
        raw_fields = tuple(self.fields)
        if not raw_fields or not all(isinstance(f, PositivePayField) for f in raw_fields):
            raise PositivePayError("A positive-pay profile needs PositivePayField entries.")
        sources = [f.source for f in raw_fields]
        if len(sources) != len(set(sources)):
            raise PositivePayError("A positive-pay profile cannot map one field twice.")
        missing = [name for name in ("check_number", "amount") if name not in sources]
        if missing:
            raise PositivePayError(f"Positive-pay profile is missing required field(s): {', '.join(missing)}.")
        object.__setattr__(self, "fields", raw_fields)
        if not isinstance(self.delimiter, str) or len(self.delimiter) != 1 or \
                self.delimiter in ("\r", "\n", '"'):
            raise PositivePayError("Delimiter must be one character other than a quote or line break.")
        if self.format == "fixed":
            for field in raw_fields:
                if field.width is None:
                    raise PositivePayError(f"Fixed-width field {field.source!r} needs a width.")
            total = sum(f.width for f in raw_fields)
            if total > 2000:
                raise PositivePayError("A fixed-width record cannot be more than 2000 characters.")
            if self.column_header:
                for field in raw_fields:
                    if len(field.header) > field.width:
                        raise PositivePayError(
                            f"Header {field.header!r} is wider than the {field.width}-character "
                            f"column for {field.source!r}.")
        else:
            for field in raw_fields:
                if field.width is not None:
                    raise PositivePayError(
                        f"Delimited field {field.source!r} must not set a fixed width.")
        if self.date_format not in DATE_FORMATS:
            raise PositivePayError(f"Date format must be one of: {', '.join(DATE_FORMATS)}.")
        if isinstance(self.amount_places, bool) or not isinstance(self.amount_places, int) or \
                not 0 <= self.amount_places <= 6:
            raise PositivePayError("amount_places must be a whole number from 0 to 6.")
        if self.amount_style not in AMOUNT_STYLES:
            raise PositivePayError("amount_style must be decimal or implied.")
        if self.void_mode not in VOID_MODES:
            raise PositivePayError("void_mode must be status or debit_credit.")
        if not isinstance(self.include_voids, bool) or not isinstance(self.column_header, bool):
            raise PositivePayError("include_voids and column_header must be true or false.")
        default_issued = "D" if self.void_mode == "debit_credit" else "issued"
        default_void = "C" if self.void_mode == "debit_credit" else "void"
        issued = _single_code(self.issued_code or default_issued, "issued_code")
        void = _single_code(self.void_code or default_void, "void_code")
        if issued == void:
            raise PositivePayError("issued_code and void_code must differ.")
        object.__setattr__(self, "issued_code", issued)
        object.__setattr__(self, "void_code", void)
        if self.include_voids and "status" not in sources:
            raise PositivePayError("A profile that includes void checks must include the status field, "
                                   "otherwise a void cannot be told apart from an issued check.")
        if self.format == "delimited":
            for code, label in ((issued, "issued_code"), (void, "void_code")):
                if self.delimiter in code:
                    raise PositivePayError(f"{label} cannot contain the delimiter.")
        else:
            status_fields = [f for f in raw_fields if f.source == "status"]
            if status_fields:
                width = status_fields[0].width
                if len(issued) > width or len(void) > width:
                    raise PositivePayError(f"Status codes do not fit the {width}-character status column.")
        headers = tuple(self.header_lines)
        if not all(isinstance(line, str) for line in headers):
            raise PositivePayError("header_lines must be text lines.")
        for line in headers:
            if "\r" in line or "\n" in line:
                raise PositivePayError("Each header line must be one line.")
        object.__setattr__(self, "header_lines", headers)
        _check_trailer_template(self.trailer_template)
        if self.line_ending not in LINE_ENDINGS:
            raise PositivePayError(r"line_ending must be \n or \r\n.")

    @property
    def field_sources(self) -> Tuple[str, ...]:
        return tuple(field.source for field in self.fields)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": PROFILE_SCHEMA,
            "name": self.name,
            "bank_name": self.bank_name,
            "format": self.format,
            "fields": [field.to_dict() for field in self.fields],
            "delimiter": self.delimiter,
            "date_format": self.date_format,
            "amount_places": self.amount_places,
            "amount_style": self.amount_style,
            "void_mode": self.void_mode,
            "include_voids": self.include_voids,
            "issued_code": self.issued_code,
            "void_code": self.void_code,
            "column_header": self.column_header,
            "header_lines": list(self.header_lines),
            "trailer_template": self.trailer_template,
            "line_ending": self.line_ending,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2) + "\n"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PositivePayProfile":
        if not isinstance(data, Mapping):
            raise PositivePayError("A positive-pay profile save must be an object.")
        missing = _PROFILE_KEYS - set(data)
        extra = set(data) - _PROFILE_KEYS
        if missing:
            raise PositivePayError(f"Positive-pay profile is missing: {', '.join(sorted(missing))}.")
        if extra:
            raise PositivePayError(f"Positive-pay profile has unknown keys: {', '.join(sorted(extra))}.")
        if data["schema"] != PROFILE_SCHEMA:
            raise PositivePayError(f"Unsupported positive-pay schema {data['schema']!r}.")
        raw_fields = data["fields"]
        if not isinstance(raw_fields, list):
            raise PositivePayError("Positive-pay fields must be a list.")
        headers = data["header_lines"]
        if not isinstance(headers, list):
            raise PositivePayError("header_lines must be a list.")
        return cls(
            name=data["name"], bank_name=data["bank_name"], format=data["format"],
            fields=tuple(PositivePayField.from_dict(item) for item in raw_fields),
            delimiter=data["delimiter"], date_format=data["date_format"],
            amount_places=data["amount_places"], amount_style=data["amount_style"],
            void_mode=data["void_mode"], include_voids=data["include_voids"],
            issued_code=data["issued_code"], void_code=data["void_code"],
            column_header=data["column_header"], header_lines=tuple(headers),
            trailer_template=data["trailer_template"], line_ending=data["line_ending"],
        )

    @classmethod
    def from_json(cls, text: str) -> "PositivePayProfile":
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as error:
            raise PositivePayError(f"Positive-pay profile is not valid JSON: {error}") from None
        return cls.from_dict(data)

    def save(self, path: Any) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".{target.name}.{os.getpid()}.partial")
        try:
            staged.write_text(self.to_json(), encoding="utf-8")
            os.replace(staged, target)
        finally:
            if staged.exists():
                staged.unlink()
        return target

    @classmethod
    def load(cls, path: Any) -> "PositivePayProfile":
        file = Path(path)
        try:
            return cls.from_json(file.read_text(encoding="utf-8"))
        except OSError as error:
            raise PositivePayError(f"Positive-pay profile cannot be read: {error}") from None


@dataclass(frozen=True)
class PositivePayLibrary:
    """Named positive-pay profiles saved together, one per bank specification."""
    profiles: Tuple[PositivePayProfile, ...] = ()

    def __post_init__(self):
        profiles = tuple(self.profiles)
        if not all(isinstance(profile, PositivePayProfile) for profile in profiles):
            raise PositivePayError("A positive-pay library holds PositivePayProfile objects.")
        names = [profile.name for profile in profiles]
        if len(names) != len(set(names)):
            raise PositivePayError("Profile names in a library must be unique.")
        object.__setattr__(self, "profiles", profiles)

    def names(self) -> Tuple[str, ...]:
        return tuple(profile.name for profile in self.profiles)

    def get(self, name: str) -> PositivePayProfile:
        for profile in self.profiles:
            if profile.name == name:
                return profile
        raise PositivePayError(f"There is no saved positive-pay profile called {name!r}.")

    def add(self, profile: PositivePayProfile, *, replace: bool = False) -> "PositivePayLibrary":
        if not isinstance(profile, PositivePayProfile):
            raise PositivePayError("A PositivePayProfile is required.")
        existing = {item.name: item for item in self.profiles}
        if profile.name in existing and not replace:
            raise PositivePayError(f"A positive-pay profile called {profile.name!r} already exists.")
        existing[profile.name] = profile
        return PositivePayLibrary(tuple(existing[name] for name in sorted(existing)))

    def remove(self, name: str) -> "PositivePayLibrary":
        if name not in self.names():
            raise PositivePayError(f"There is no saved positive-pay profile called {name!r}.")
        return PositivePayLibrary(tuple(profile for profile in self.profiles if profile.name != name))

    def to_dict(self) -> Dict[str, Any]:
        return {"schema": LIBRARY_SCHEMA, "profiles": [profile.to_dict() for profile in self.profiles]}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2) + "\n"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PositivePayLibrary":
        if not isinstance(data, Mapping):
            raise PositivePayError("A positive-pay library save must be an object.")
        if set(data) != {"schema", "profiles"}:
            raise PositivePayError("Positive-pay library must contain exactly schema and profiles.")
        if data["schema"] != LIBRARY_SCHEMA:
            raise PositivePayError(f"Unsupported positive-pay library schema {data['schema']!r}.")
        raw = data["profiles"]
        if not isinstance(raw, list):
            raise PositivePayError("Positive-pay library profiles must be a list.")
        return cls(tuple(PositivePayProfile.from_dict(item) for item in raw))

    @classmethod
    def from_json(cls, text: str) -> "PositivePayLibrary":
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as error:
            raise PositivePayError(f"Positive-pay library is not valid JSON: {error}") from None
        return cls.from_dict(data)

    def save(self, path: Any) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".{target.name}.{os.getpid()}.partial")
        try:
            staged.write_text(self.to_json(), encoding="utf-8")
            os.replace(staged, target)
        finally:
            if staged.exists():
                staged.unlink()
        return target

    @classmethod
    def load(cls, path: Any) -> "PositivePayLibrary":
        file = Path(path)
        try:
            return cls.from_json(file.read_text(encoding="utf-8"))
        except OSError as error:
            raise PositivePayError(f"Positive-pay library cannot be read: {error}") from None


# --- validation and rendering --------------------------------------------------------

def _format_date(iso: Any, pattern: str) -> str:
    if not isinstance(iso, str):
        raise PositivePayError("Check date must be an ISO date string.")
    try:
        day = date.fromisoformat(iso)
    except ValueError:
        raise PositivePayError(f"Check date {iso!r} is not YYYY-MM-DD.") from None
    return day.strftime(pattern)


def _format_amount(amount: Any, profile: PositivePayProfile, *, total: bool = False) -> str:
    if isinstance(amount, bool):
        raise PositivePayError("Amount must be an exact decimal, not a boolean.")
    if isinstance(amount, float):
        raise PositivePayError("Amount must be an exact Decimal or string, not a float.")
    try:
        value = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    except (InvalidOperation, ValueError):
        raise PositivePayError(f"Amount {amount!r} is not a number.") from None
    if not value.is_finite():
        raise PositivePayError("Amount must be finite.")
    places = profile.amount_places
    quantum = Decimal(1).scaleb(-places)
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    if profile.amount_style == "decimal":
        return f"{rounded:.{places}f}"
    # Implied decimal: digits only, padded to the number of cents digits.
    return f"{int((rounded * (Decimal(10) ** places))):0{places}d}" if places else str(int(rounded))


def _formatted_values(register: CheckRegister, check: Any, profile: PositivePayProfile) -> Dict[str, str]:
    account = _text(str(register.account), "Account", limit=500)
    payee = _text(str(check.payee), "Payee", limit=500)
    status = check.status
    if status not in ("issued", "void"):
        raise PositivePayError(f"Check {check.number} has unknown status {status!r}.")
    amount = check.amount
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise PositivePayError(f"Check {check.number} amount must be a positive exact Decimal.")
    code = profile.void_code if status == "void" else profile.issued_code
    return {
        "account": account,
        "check_number": str(check.number),
        "issue_date": _format_date(check.date, profile.date_format),
        "amount": _format_amount(amount, profile),
        "payee": payee,
        "status": code,
    }


def _controls(register: CheckRegister, profile: PositivePayProfile) -> Tuple[Dict[str, str], Dict[str, Any]]:
    if not isinstance(register, CheckRegister):
        raise PositivePayError("A CheckRegister is required.")
    rows: list[Dict[str, str]] = []
    issued_count = void_count = row_count = 0
    issued_total = void_total = Decimal("0.00")
    for check in register.checks:
        status = getattr(check, "status", None)
        if status not in ("issued", "void"):
            raise PositivePayError(f"Check {getattr(check, 'number', '?')} has unknown status {status!r}.")
        if status == "void" and not profile.include_voids:
            continue
        values = _formatted_values(register, check, profile)
        rows.append(values)
        row_count += 1
        if status == "void":
            void_count += 1
            void_total += Decimal(str(check.amount))
        else:
            issued_count += 1
            issued_total += Decimal(str(check.amount))
    controls = {
        "row_count": str(row_count),
        "issued_count": str(issued_count),
        "issued_total": _format_amount(issued_total, profile, total=True),
        "void_count": str(void_count),
        "void_total": _format_amount(void_total, profile, total=True),
        "amount_total": _format_amount(issued_total + void_total, profile, total=True),
        "account": str(register.account),
    }
    return controls, {"rows": rows, "issued_count": issued_count, "void_count": void_count,
                      "row_count": row_count, "issued_total": issued_total, "void_total": void_total}


def _csv_line(values: Sequence[Any], delimiter: str) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=delimiter, quotechar='"', doublequote=True,
                        quoting=csv.QUOTE_MINIMAL, lineterminator="")
    writer.writerow(list(values))
    return buffer.getvalue()


def _fixed_cell(field: PositivePayField, value: str, *, header: bool = False) -> str:
    width = field.width
    if len(value) > width:
        raise PositivePayError(f"Value {value!r} for {field.source!r} is wider than its {width}-character column.")
    if header:
        return value.ljust(width)
    return value.rjust(width, field.pad) if field.align == "right" else value.ljust(width, field.pad)


def validate_register(register: CheckRegister, profile: PositivePayProfile) -> Dict[str, Any]:
    """Check a register against a profile without writing anything.

    Returns counts and totals of the rows this profile would include.  Raises
    :class:`PositivePayError` for any value that cannot be represented safely.
    """
    if not isinstance(profile, PositivePayProfile):
        raise PositivePayError("A PositivePayProfile is required.")
    controls, details = _controls(register, profile)
    rows = details["rows"]
    if profile.column_header:
        headers = [field.header for field in profile.fields]
        if profile.format == "delimited":
            _csv_line(headers, profile.delimiter)
        else:
            for field in profile.fields:
                _fixed_cell(field, field.header, header=True)
    if profile.format == "delimited":
        for row in rows:
            for field in profile.fields:
                if "\r" in row[field.source] or "\n" in row[field.source]:
                    raise PositivePayError(f"A value for {field.source!r} contains a line break.")
    else:
        for row in rows:
            for field in profile.fields:
                _fixed_cell(field, row[field.source])
    if profile.trailer_template:
        rendered = profile.trailer_template.format(**controls)
        if "\r" in rendered or "\n" in rendered:
            raise PositivePayError("Rendered trailer must be one line.")
    return {
        "row_count": details["row_count"],
        "issued_count": details["issued_count"],
        "void_count": details["void_count"],
        "issued_total": details["issued_total"],
        "void_total": details["void_total"],
        "included_checks": details["row_count"],
    }


def render_positive_pay(register: CheckRegister, profile: PositivePayProfile) -> str:
    """Render the register in the supplied bank profile's layout.

    No default or built-in bank format is used.  Every line ends with the profile's line
    ending.  Bad profiles, missing fields and values too wide for a fixed column are
    refused rather than truncated.
    """
    details = validate_register(register, profile)
    controls, data = _controls(register, profile)
    assert details["row_count"] == data["row_count"]
    lines: list[str] = list(profile.header_lines)
    if profile.column_header:
        headers = [field.header for field in profile.fields]
        if profile.format == "delimited":
            lines.append(_csv_line(headers, profile.delimiter))
        else:
            lines.append("".join(_fixed_cell(field, field.header, header=True) for field in profile.fields))
    for row in data["rows"]:
        if profile.format == "delimited":
            lines.append(_csv_line([row[field.source] for field in profile.fields], profile.delimiter))
        else:
            lines.append("".join(_fixed_cell(field, row[field.source]) for field in profile.fields))
    if profile.trailer_template:
        lines.append(profile.trailer_template.format(**controls))
    return "".join(line + profile.line_ending for line in lines)


# A short alias for callers that already use "render".
render = render_positive_pay
