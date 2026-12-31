"""Check numbering, void and reprint history. Immutable: every operation returns a new register."""
from dataclasses import dataclass, replace, field
from decimal import Decimal, ROUND_HALF_UP

from aera.export import _runs_as_formula


class CheckError(ValueError):
    pass


@dataclass(frozen=True)
class Check:
    number: int
    date: str
    payee: str
    amount: Decimal
    status: str = "issued"  # "issued" or "void"
    print_count: int = 1
    reprints: tuple = ()    # (reason, actor) per reprint
    void_reason: str = ""


@dataclass(frozen=True)
class CheckRegister:
    account: str
    next_number: int
    checks: tuple = field(default=())

    def get(self, number):
        match = next((c for c in self.checks if c.number == number), None)
        if match is None:
            raise CheckError(f"unknown check number {number}")
        return match

    def _replace_check(self, check):
        return replace(self, checks=tuple(check if c.number == check.number else c for c in self.checks))

    def issue(self, date, payee, amount):
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise CheckError("amount must be a positive finite Decimal")
        if not payee or not payee.strip():
            raise CheckError("payee is required")
        check = Check(self.next_number, date, payee, amount)
        return replace(self, next_number=self.next_number + 1, checks=self.checks + (check,)), check

    def reprint(self, number, reason, by):
        check = self.get(number)
        if check.status == "void":
            raise CheckError(f"check {number} is void and cannot be reprinted")
        if not reason.strip() or not by.strip():
            raise CheckError("a reprint requires a reason and a named actor")
        return self._replace_check(replace(check, print_count=check.print_count + 1,
                                           reprints=check.reprints + ((reason, by),)))

    def void(self, number, reason, by):
        check = self.get(number)
        if check.status == "void":
            raise CheckError(f"check {number} is already void")
        if not reason.strip() or not by.strip():
            raise CheckError("voiding requires a reason and a named actor")
        return self._replace_check(replace(check, status="void", void_reason=reason))


def positive_pay_csv(register):
    """GENERIC positive-pay CSV (issued and void checks with control totals).
    Banks require their own layouts; no bank format is certified by this function."""
    import csv
    import io
    issued = [c for c in register.checks if c.status == "issued"]
    total = sum((c.amount for c in issued), Decimal("0"))
    buffer = io.StringIO()
    buffer.write("# Generic positive pay file - not a certified bank format\n")
    buffer.write(f"# issued_count={len(issued)} issued_total={total:.2f}\n")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["account", "check_number", "issue_date", "amount", "payee", "status"])
    for c in register.checks:
        payee = "'" + c.payee if _runs_as_formula(c.payee) else c.payee
        writer.writerow([register.account, c.number, c.date, f"{c.amount:.2f}", payee, c.status])
    return buffer.getvalue()


@dataclass(frozen=True)
class LayoutField:
    name: str
    x: Decimal
    y: Decimal
    width: Decimal
    height: Decimal


@dataclass(frozen=True)
class CheckLayout:
    """Data model only: caller-supplied millimetre coordinates checked against caller-supplied page bounds.
    No printer alignment or bank format is asserted."""
    page_width: Decimal
    page_height: Decimal
    fields: tuple

    def __post_init__(self):
        names = [f.name for f in self.fields]
        if len(names) != len(set(names)):
            raise CheckError("duplicate layout field name")
        for f in self.fields:
            for value in (f.x, f.y, f.width, f.height):
                if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                    raise CheckError(f"field {f.name} has an invalid coordinate")
            if f.x + f.width > self.page_width or f.y + f.height > self.page_height:
                raise CheckError(f"field {f.name} lies outside the page")

    def field(self, name):
        for f in self.fields:
            if f.name == name:
                return f
        raise CheckError(f"no layout field {name!r}")


def register_to_json(register):
    """Backup of the check register. Amounts are exact decimal strings; keys are sorted for determinism."""
    import json
    payload = {
        "account": register.account,
        "next_number": register.next_number,
        "checks": [
            {"number": c.number, "date": c.date, "payee": c.payee, "amount": str(c.amount),
             "status": c.status, "print_count": c.print_count,
             "reprints": [list(r) for r in c.reprints], "void_reason": c.void_reason}
            for c in register.checks
        ],
    }
    return json.dumps(payload, sort_keys=True, indent=2)


def register_from_json(text):
    """Strict reader: amounts must be strings (floats are refused), and next_number must follow the highest check."""
    import json
    payload = json.loads(text)
    checks = []
    for item in payload["checks"]:
        raw = item["amount"]
        if not isinstance(raw, str):
            raise CheckError("backup amounts must be exact decimal strings")
        try:
            amount = Decimal(raw)
        except Exception as error:
            raise CheckError(f"invalid amount {raw!r}") from error
        if not amount.is_finite() or amount <= 0:
            raise CheckError("backup amounts must be positive finite decimals")
        checks.append(Check(item["number"], item["date"], item["payee"], amount, item["status"],
                            item["print_count"], tuple(tuple(r) for r in item["reprints"]),
                            item["void_reason"]))
    highest = max((c.number for c in checks), default=0)
    if payload["next_number"] <= highest:
        raise CheckError("next_number must follow the highest check number")
    return CheckRegister(payload["account"], payload["next_number"], tuple(checks))


POSITIVE_PAY_COLUMNS = ("account", "check_number", "issue_date", "amount", "payee", "status")


@dataclass(frozen=True)
class PositivePaySpec:
    """Caller-supplied positive-pay layout. No bank format is assumed; this only controls
    which columns appear, their order, delimiter, header row, amount places and void rows."""
    columns: tuple
    delimiter: str
    header: bool
    amount_places: int
    include_void: bool

    def __post_init__(self):
        if not self.columns or any(c not in POSITIVE_PAY_COLUMNS for c in self.columns):
            raise CheckError(f"columns must be drawn from {POSITIVE_PAY_COLUMNS}")
        if len(self.delimiter) != 1:
            raise CheckError("delimiter must be a single character")
        if not isinstance(self.amount_places, int) or isinstance(self.amount_places, bool) \
                or not 0 <= self.amount_places <= 6:
            raise CheckError("amount_places must be an integer from 0 to 6")


def positive_pay_from_spec(register, spec):
    """Render the register using a caller-supplied spec. The spec is required; there is no default layout."""
    if not isinstance(spec, PositivePaySpec):
        raise CheckError("a PositivePaySpec is required")
    import csv
    import io
    places = Decimal(1).scaleb(-spec.amount_places)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=spec.delimiter, lineterminator="\n")
    if spec.header:
        writer.writerow(spec.columns)
    for c in register.checks:
        if c.status == "void" and not spec.include_void:
            continue
        row = {
            "account": register.account,
            "check_number": c.number,
            "issue_date": c.date,
            "amount": str(c.amount.quantize(places, rounding=ROUND_HALF_UP)),
            "payee": c.payee,
            "status": c.status,
        }
        writer.writerow([row[name] for name in spec.columns])
    return buffer.getvalue()
