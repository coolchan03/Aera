"""Backup withholding on vendor bill payments (IRC 3406, 24%), and the figures for Form 945.

A bill payment with backup withholding is saved as two payments on the bill: what the vendor is paid from the
bank, and the amount withheld ("BW-..."), which posts to a liability account instead of the bank. Together they
settle the bill and are the gross amount reportable on Form 1099."""
from decimal import ROUND_HALF_UP, Decimal

from aera.company_records import load_state, update_group

RATE = Decimal("0.24")
PREFIX = "BW-"
GROUP = "backup_withholding"


def withheld_on(gross):
    return (Decimal(gross) * RATE).quantize(Decimal("0.01"), ROUND_HALF_UP)


def rows(store):
    """(payment id, bill id, vendor id, gross, withheld, date, liability account id), oldest first."""
    return [tuple(r) for r in (load_state(store).get(GROUP) or [])]


def account_for(store, payment_id):
    return next((r[6] for r in rows(store) if r[0] == payment_id), None)


def save(store, row):
    update_group(store, GROUP, list, lambda past: (list(past) + [list(row)], None))


def totals(store, year):
    """{vendor id: amount withheld} for one calendar year."""
    out = {}
    for _payment, _bill, vendor, _gross, withheld, day, _account in rows(store):
        if day.startswith(str(year)):
            out[vendor] = out.get(vendor, Decimal("0.00")) + Decimal(withheld)
    return out
