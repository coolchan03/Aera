"""Functional expense allocation worksheet: records group "functional_expenses".

Each pool is an expense amount split across three functions (program, management, fundraising)
by percentages the user types; there are no default percentages and the three must add up to
exactly 100. Allocation uses exact Decimal cents: each share is rounded half-up, then any
rounding difference is fixed by the largest-remainder method (ties go in function order), so
the three amounts always add up to the pool amount. Records only: nothing posts to the ledger
and no tax form is produced.
"""
import csv
import io
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from uuid import uuid4

from aera.company_records import load_state, update_group

GROUP = "functional_expenses"
FUNCTIONS = ("program", "management", "fundraising")
FIELDS = ("pool_id", "name", "amount", "period", "note", "allocations")
CENT = Decimal("0.01")
PCT = Decimal("0.0001")
HUNDRED = Decimal("100")


class FunctionalError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise FunctionalError(f"{label} must be text.")
    text = value.strip()
    if required and not text:
        raise FunctionalError(f"{label} is required.")
    if len(text) > limit:
        raise FunctionalError(f"{label} must be at most {limit} characters.")
    return text


def _amount(value):
    if isinstance(value, bool):
        raise FunctionalError("Amount must be a number from 0 with at most two decimal places.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise FunctionalError("Amount must be a number from 0 with at most two decimal places.") from None
    if not number.is_finite() or number < 0:
        raise FunctionalError("Amount must be a number from 0 with at most two decimal places.")
    if number.as_tuple().exponent < -2:
        raise FunctionalError("Amount must be a number from 0 with at most two decimal places.")
    return number.quantize(CENT)


def _percent(value, label):
    if isinstance(value, bool):
        raise FunctionalError(f"{label} percent must be a number from 0 to 100 with at most four decimals.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise FunctionalError(
            f"{label} percent must be a number from 0 to 100 with at most four decimals.") from None
    if not number.is_finite() or number < 0 or number > HUNDRED:
        raise FunctionalError(f"{label} percent must be a number from 0 to 100 with at most four decimals.")
    if number.as_tuple().exponent < -4:
        raise FunctionalError(f"{label} percent must be a number from 0 to 100 with at most four decimals.")
    return number.quantize(PCT)


def _percents(value):
    """Validate the three typed percentages and return them in fixed function order as Decimals.
    Accepts a dict {function: percent}, a list of three {function, percent} entries, or a
    sequence of three values in function order. No value is ever filled in for the caller."""
    if isinstance(value, dict):
        if set(value) != set(FUNCTIONS):
            raise FunctionalError("Allocations must give program, management and fundraising percentages.")
        raw = {name: value[name] for name in FUNCTIONS}
    elif isinstance(value, (list, tuple)):
        if len(value) != 3:
            raise FunctionalError("Allocations need exactly three percentages: program, management and fundraising.")
        if all(isinstance(item, dict) for item in value):
            names = []
            raw = {}
            for item in value:
                if set(item) != {"function", "percent"}:
                    raise FunctionalError("Each allocation entry must have a function and a percent.")
                name = item["function"]
                if name not in FUNCTIONS or name in raw:
                    raise FunctionalError("Allocations must give program, management and fundraising once each.")
                names.append(name)
                raw[name] = item["percent"]
            if tuple(names) != FUNCTIONS:
                raise FunctionalError("Allocations must be in order: program, management, fundraising.")
        elif all(isinstance(item, dict) for item in value) is False and not any(isinstance(item, dict) for item in value):
            raw = {name: value[index] for index, name in enumerate(FUNCTIONS)}
        else:
            raise FunctionalError("Each allocation entry must have a function and a percent.")
    else:
        raise FunctionalError("Allocations must give program, management and fundraising percentages.")
    percents = {name: _percent(raw[name], name.capitalize()) for name in FUNCTIONS}
    total = sum(percents.values(), Decimal("0"))
    if total != HUNDRED:
        text = format(total.normalize(), "f")
        raise FunctionalError(f"Allocation percentages must add up to 100. They add up to {text}.")
    return percents


def allocate(amount, percents):
    """Split an amount by the three typed percentages into exact cents that add up to the amount.
    Each share is rounded down to cents, then leftover cents go one at a time to the largest
    fractional remainders; ties go to program, then management, then fundraising."""
    money = _amount(amount)
    shares = _percents(percents)
    cents = int((money / CENT).to_integral_value(rounding=ROUND_HALF_UP))
    raw = {name: Decimal(cents) * shares[name] / HUNDRED for name in FUNCTIONS}
    floors = {name: int(raw[name].to_integral_value(rounding=ROUND_FLOOR)) for name in FUNCTIONS}
    leftover = cents - sum(floors.values())
    order = sorted(FUNCTIONS, key=lambda name: (-(raw[name] - floors[name]), FUNCTIONS.index(name)))
    for name in order[:leftover]:
        floors[name] += 1
    return {name: (Decimal(floors[name]) * CENT).quantize(CENT) for name in FUNCTIONS}


def make_pool(fields, pool_id=None):
    """Validate one pool record from input fields (a dict) or a full record."""
    if not isinstance(fields, dict):
        raise FunctionalError("A pool record must be an object.")
    return {
        "pool_id": pool_id or str(uuid4().hex),
        "name": _text(fields.get("name"), "Name", 200, required=True),
        "amount": _amount(fields.get("amount")),
        "period": _text(fields.get("period"), "Period", 40),
        "note": _text(fields.get("note"), "Note", 300),
        "allocations": _percents(fields.get("allocations")),
    }


def pool_summary(pool):
    """One pool with its typed percentages and exact cent amounts per function."""
    amounts = allocate(pool["amount"], pool["allocations"])
    return {
        "pool_id": pool["pool_id"],
        "name": pool["name"],
        "period": pool["period"],
        "amount": pool["amount"],
        "allocations": {name: pool["allocations"][name] for name in FUNCTIONS},
        "amounts": amounts,
    }


def _encode_pool(pool):
    return {
        "pool_id": pool["pool_id"],
        "name": pool["name"],
        "amount": format(pool["amount"], "f"),
        "period": pool["period"],
        "note": pool["note"],
        "allocations": [{"function": name, "percent": format(pool["allocations"][name], "f")}
                        for name in FUNCTIONS],
    }


def _decode_pool(item):
    if not isinstance(item, dict) or set(item) != set(FIELDS):
        raise FunctionalError("A saved pool has missing or unknown fields.")
    allocations = item["allocations"]
    if not isinstance(allocations, list) or len(allocations) != 3:
        raise FunctionalError("A saved pool must have three allocation entries.")
    names = []
    for entry in allocations:
        if not isinstance(entry, dict) or set(entry) != {"function", "percent"}:
            raise FunctionalError("A saved allocation entry has missing or unknown fields.")
        names.append(entry["function"])
    if tuple(names) != FUNCTIONS:
        raise FunctionalError("Saved allocation entries must be in order: program, management, fundraising.")
    pool_id = item["pool_id"]
    if not isinstance(pool_id, str) or not pool_id.strip():
        raise FunctionalError("A saved pool has no id.")
    pool = make_pool(item, pool_id)
    if _encode_pool(pool) != item:
        raise FunctionalError("A saved pool is not normalized.")
    return pool


def _load(store):
    raw = load_state(store).get(GROUP)
    if raw is None:
        return ()
    if not isinstance(raw, dict) or set(raw) != {"pools"} or not isinstance(raw["pools"], list):
        raise FunctionalError("Saved functional expense records have an unexpected shape.")
    pools = []
    seen = set()
    for item in raw["pools"]:
        pool = _decode_pool(item)
        if pool["pool_id"] in seen:
            raise FunctionalError("Saved pools contain a duplicate id.")
        seen.add(pool["pool_id"])
        pools.append(pool)
    return tuple(pools)


def _save(store, pools):
    update_group(store, GROUP, lambda: {"pools": []},
                 lambda _old: ({"pools": [_encode_pool(pool) for pool in pools]}, None))


def list_pools(store):
    """Saved pools in saved order."""
    return _load(store)


def add_pool(store, fields):
    """Add one pool and return it."""
    pool = make_pool(fields)
    pools = _load(store)
    _save(store, pools + (pool,))
    return pool


def update_pool(store, pool_id, fields):
    """Replace one pool's inputs. Returns the record."""
    pools = _load(store)
    if not any(item["pool_id"] == pool_id for item in pools):
        raise FunctionalError(f"No saved pool with id {pool_id!r}. Nothing was changed.")
    pool = make_pool(fields, pool_id)
    _save(store, tuple(pool if item["pool_id"] == pool_id else item for item in pools))
    return pool


def remove_pool(store, pool_id):
    """Remove one pool. Returns the remaining pools."""
    pools = _load(store)
    kept = tuple(item for item in pools if item["pool_id"] != pool_id)
    if len(kept) == len(pools):
        raise FunctionalError(f"No saved pool with id {pool_id!r}. Nothing was removed.")
    _save(store, kept)
    return kept


def summary(store, period=None):
    """All pools (or only those with the exact period text), with per-function totals and shares."""
    wanted = _text(period, "Period", 40) if period not in (None, "") else ""
    rows = []
    for pool in _load(store):
        if wanted and pool["period"] != wanted:
            continue
        rows.append(pool_summary(pool))
    totals = {"amount": sum((row["amount"] for row in rows), Decimal("0.00"))}
    for name in FUNCTIONS:
        totals[name] = sum((row["amounts"][name] for row in rows), Decimal("0.00"))
    shares = {}
    for name in FUNCTIONS:
        if totals["amount"] == 0:
            shares[name] = Decimal("0.00")
        else:
            shares[name] = (totals[name] / totals["amount"] * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)
    return {"period": wanted, "rows": rows, "totals": totals, "percent_of_total": shares}


def summary_csv(data):
    """CSV text of one summary dict (from summary())."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Pool", "Period", "Amount", "Program %", "Program", "Management %", "Management",
                     "Fundraising %", "Fundraising"])
    for row in data["rows"]:
        writer.writerow([
            row["name"], row["period"], format(row["amount"], ".2f"),
            format(row["allocations"]["program"], "f"), format(row["amounts"]["program"], ".2f"),
            format(row["allocations"]["management"], "f"), format(row["amounts"]["management"], ".2f"),
            format(row["allocations"]["fundraising"], "f"), format(row["amounts"]["fundraising"], ".2f"),
        ])
    totals = data["totals"]
    writer.writerow(["TOTAL", data.get("period", ""), format(totals["amount"], ".2f"),
                     "", format(totals["program"], ".2f"), "", format(totals["management"], ".2f"),
                     "", format(totals["fundraising"], ".2f")])
    return out.getvalue()
