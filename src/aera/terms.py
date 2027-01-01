"""Payment terms, the products list and customer credit limits."""
import re
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from aera import amounts
from aera.company_records import load_state

_NET = re.compile(r"(?:(\d+(?:\.\d+)?)\s*%\s*(\d+)\s*,?\s*)?net\s*(\d+)", re.I)


def parse(terms):
    """(discount percent, discount days, days to pay) for "Net 30", "2% 10 Net 30" or "Due on receipt"."""
    text = str(terms or "").strip()
    if text.lower() == "due on receipt":
        return Decimal("0"), 0, 0
    found = _NET.fullmatch(text)
    if not found:
        return None
    percent, within, days = found.groups()
    return Decimal(percent or "0"), int(within or 0), int(days)


def due_date(terms, posted_on):
    """The due date the terms give, or "" when the terms are not one of the forms above."""
    parsed = parse(terms)
    if parsed is None:
        return ""
    try:
        return str(date.fromisoformat(str(posted_on)) + timedelta(days=parsed[2]))
    except (ValueError, OverflowError):
        return ""


def early_discount(terms, posted_on, paid_on, total):
    """The discount earned by paying on paid_on, or zero."""
    parsed = parse(terms)
    if not parsed or not parsed[0] or (date.fromisoformat(paid_on) - date.fromisoformat(posted_on)).days > parsed[1]:
        return Decimal("0.00")
    return (Decimal(total) * parsed[0] / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _rows(store, group, table, width):
    saved = load_state(store).get(group) or {}
    return [[str(v).strip() for v in (list(r) + [""] * width)[:width]] for r in saved.get(table, [])]


def product(store, name):
    """(price, account name) saved for a product or service, or None."""
    wanted = str(name).strip().lower()
    for item, price, account in _rows(store, "products", "products", 3):
        if wanted and item.lower() == wanted:
            return amounts.plain(price), account
    return None


def level_price(store, party, price):
    """The list price adjusted by the customer's price level; unchanged when they have none."""
    price = amounts.plain(price)  # "$1,200" as typed in a list
    level = str((party or {}).get("price_level") or "").strip()
    if not level or not str(price).strip():
        return price
    for name, percent in _rows(store, "pricelevels", "levels", 2):
        if name.lower() == level.lower():
            adjusted = Decimal(price) * (1 + Decimal(percent.replace("%", "")) / 100)
            return f"{adjusted.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):f}"
    raise ValueError(f"{party.get('name')} has the price level {level!r}, which is not set up under Price levels.")


def credit_limit(store, customer_name):
    for name, limit, _note in _rows(store, "creditlimits", "limits", 3):
        if name.lower() == str(customer_name).strip().lower() and limit:
            return Decimal(amounts.plain(limit))
    return None
