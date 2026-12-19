"""Company-defined sales tax rates and customer exemptions: records group "sales_tax".

No rate or jurisdiction value is built in. The user types each rate and must give its source note.
Rates are saved in the company file with the liability account that receives the tax. Exemptions are
saved per customer with a certificate reference, a reason and an optional expiry date. Applying tax to
an invoice happens in aera.party_book.create_document; posting the tax payable split happens in
aera.arap_posting. Nothing here files a return or contacts a tax authority.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4

from aera.company_records import load_state, update_group

GROUP = "sales_tax"
_FIELDS = ("rates", "exemptions")
CENT = Decimal("0.01")


class SalesTaxStoreError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit, *, required=True):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise SalesTaxStoreError(f"{label} must be text. Nothing was saved.")
    text = value.strip()
    if required and not text:
        raise SalesTaxStoreError(f"{label} is required. Nothing was saved.")
    if len(text) > limit:
        raise SalesTaxStoreError(f"{label} must be at most {limit} characters. Nothing was saved.")
    return text


def _percent(value):
    if isinstance(value, bool):
        raise SalesTaxStoreError("Rate percent must be a number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise SalesTaxStoreError("Rate percent must be a number. Nothing was saved.") from None
    if not number.is_finite() or number <= 0 or number > 30:
        raise SalesTaxStoreError("Rate percent must be above 0 and at most 30. Nothing was saved.")
    if number.as_tuple().exponent < -4:
        raise SalesTaxStoreError("Rate percent can have at most four decimal places. Nothing was saved.")
    return number


def _percent_text(value):
    return format(_percent(value), "f")


def _iso_or_blank(value, label):
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise SalesTaxStoreError(f"{label} must be YYYY-MM-DD or blank. Nothing was saved.") from None


def _rate(raw):
    if not isinstance(raw, dict) or set(raw) != {"rate_id", "name", "rate_percent", "payable_account_id",
                                                 "source_note", "active"}:
        raise SalesTaxStoreError("a saved sales tax rate has missing or unknown fields")
    if not isinstance(raw["active"], bool):
        raise SalesTaxStoreError("saved sales tax rate active must be true or false")
    return {"rate_id": _text(raw["rate_id"], "Rate id", 128),
            "name": _text(raw["name"], "Rate name", 120),
            "rate_percent": _percent_text(raw["rate_percent"]),
            "payable_account_id": _text(raw["payable_account_id"], "Payable account", 128),
            "source_note": _text(raw["source_note"], "Source note", 300),
            "active": raw["active"]}


def _exemption(raw, customer_ids):
    if not isinstance(raw, dict) or set(raw) != {"exemption_id", "customer_id", "certificate", "reason",
                                                 "expires_on"}:
        raise SalesTaxStoreError("a saved sales tax exemption has missing or unknown fields")
    customer = _text(raw["customer_id"], "Customer", 128)
    if customer not in customer_ids:
        raise SalesTaxStoreError("a saved exemption names a customer that is not in this company")
    return {"exemption_id": _text(raw["exemption_id"], "Exemption id", 128), "customer_id": customer,
            "certificate": _text(raw["certificate"], "Certificate", 100),
            "reason": _text(raw["reason"], "Reason", 200),
            "expires_on": _iso_or_blank(raw["expires_on"], "Expiry date")}


def _customer_ids(store):
    parties = load_state(store).get("parties", [])
    return {p["id"] for p in parties if p.get("kind") == "customer"}


def _load(store):
    raw = load_state(store).get(GROUP, {"rates": [], "exemptions": []})
    if not isinstance(raw, dict) or set(raw) != set(_FIELDS):
        raise SalesTaxStoreError("saved sales tax data is damaged")
    if not isinstance(raw["rates"], list) or not isinstance(raw["exemptions"], list):
        raise SalesTaxStoreError("saved sales tax data is damaged")
    ids = _customer_ids(store)
    rates = [_rate(item) for item in raw["rates"]]
    if len({r["rate_id"] for r in rates}) != len(rates):
        raise SalesTaxStoreError("saved sales tax rates contain a duplicate id")
    if len({r["name"].casefold() for r in rates}) != len(rates):
        raise SalesTaxStoreError("saved sales tax rates contain a duplicate name")
    exemptions = [_exemption(item, ids) for item in raw["exemptions"]]
    if len({e["exemption_id"] for e in exemptions}) != len(exemptions):
        raise SalesTaxStoreError("saved sales tax exemptions contain a duplicate id")
    return {"rates": rates, "exemptions": exemptions}


def _save(store, data):
    update_group(store, GROUP, lambda: {"rates": [], "exemptions": []}, lambda _old: (data, None))


def _public_rate(rate):
    out = dict(rate)
    out["rate_percent"] = Decimal(rate["rate_percent"])
    return out


def list_rates(store, active_only=False):
    """Saved rates in saved order. rate_percent is an exact Decimal."""
    rates = [_public_rate(r) for r in _load(store)["rates"]]
    return [r for r in rates if r["active"]] if active_only else rates


def get_rate(store, rate_id):
    """One saved rate by id, or SalesTaxStoreError."""
    for rate in list_rates(store):
        if rate["rate_id"] == rate_id:
            return rate
    raise SalesTaxStoreError(f"No saved sales tax rate with id {rate_id!r}. Nothing was saved.")


def save_rate(store, fields, rate_id=None):
    """Add a rate (rate_id None) or replace one in place. Every field is validated first."""
    if not isinstance(fields, dict):
        raise SalesTaxStoreError("Rate fields must be a mapping. Nothing was saved.")
    active = fields.get("active", True)
    if not isinstance(active, bool):
        raise SalesTaxStoreError("Active must be true or false. Nothing was saved.")
    data = _load(store)
    if rate_id is not None:
        current = next((r for r in data["rates"] if r["rate_id"] == rate_id), None)
        if current is None:
            raise SalesTaxStoreError(f"No saved sales tax rate with id {rate_id!r}. Nothing was saved.")
    clean = {"rate_id": rate_id or uuid4().hex,
             "name": _text(fields.get("name"), "Rate name", 120),
             "rate_percent": _percent_text(fields.get("rate_percent")),
             "payable_account_id": _text(fields.get("payable_account_id"), "Payable account", 128),
             "source_note": _text(fields.get("source_note"), "Source note", 300),
             "active": active}
    if any(r["name"].casefold() == clean["name"].casefold() and r["rate_id"] != clean["rate_id"]
           for r in data["rates"]):
        raise SalesTaxStoreError(f"A sales tax rate named {clean['name']!r} already exists. "
                                 "Nothing was saved.")
    rates = [clean if r["rate_id"] == clean["rate_id"] else r for r in data["rates"]]
    if rate_id is None:
        rates.append(clean)
    _save(store, {"rates": rates, "exemptions": data["exemptions"]})
    return _public_rate(clean)


def set_rate_active(store, rate_id, active):
    if not isinstance(active, bool):
        raise SalesTaxStoreError("Active must be true or false. Nothing was saved.")
    data = _load(store)
    if not any(r["rate_id"] == rate_id for r in data["rates"]):
        raise SalesTaxStoreError(f"No saved sales tax rate with id {rate_id!r}. Nothing was saved.")
    rates = [dict(r, active=active) if r["rate_id"] == rate_id else r for r in data["rates"]]
    _save(store, {"rates": rates, "exemptions": data["exemptions"]})
    return get_rate(store, rate_id)


def remove_rate(store, rate_id):
    """Remove a rate that no saved invoice uses. A rate on a saved invoice must be deactivated instead."""
    data = _load(store)
    rate = next((r for r in data["rates"] if r["rate_id"] == rate_id), None)
    if rate is None:
        raise SalesTaxStoreError(f"No saved sales tax rate with id {rate_id!r}. Nothing was removed.")
    book = load_state(store).get("receivables")
    if book is not None:
        used = [d["id"] for d in book.to_dict()["documents"] if d.get("tax_rate_id") == rate_id]
        if used:
            raise SalesTaxStoreError(f"Rate {rate['name']!r} is used by saved invoice {used[0]}; deactivate it "
                                     "instead. Nothing was removed.")
    _save(store, {"rates": [r for r in data["rates"] if r["rate_id"] != rate_id],
                  "exemptions": data["exemptions"]})


def list_exemptions(store):
    """Saved exemption certificates in saved order."""
    return [dict(e) for e in _load(store)["exemptions"]]


def save_exemption(store, fields):
    """Add one customer exemption certificate. Every field is validated first."""
    if not isinstance(fields, dict):
        raise SalesTaxStoreError("Exemption fields must be a mapping. Nothing was saved.")
    customer_id = _text(fields.get("customer_id"), "Customer", 128)
    if customer_id not in _customer_ids(store):
        raise SalesTaxStoreError("Choose a customer that exists in this company. Nothing was saved.")
    data = _load(store)
    clean = {"exemption_id": uuid4().hex, "customer_id": customer_id,
             "certificate": _text(fields.get("certificate"), "Certificate", 100),
             "reason": _text(fields.get("reason"), "Reason", 200),
             "expires_on": _iso_or_blank(fields.get("expires_on"), "Expiry date")}
    _save(store, {"rates": data["rates"], "exemptions": data["exemptions"] + [clean]})
    return dict(clean)


def remove_exemption(store, exemption_id):
    data = _load(store)
    kept = [e for e in data["exemptions"] if e["exemption_id"] != exemption_id]
    if len(kept) == len(data["exemptions"]):
        raise SalesTaxStoreError(f"No saved exemption with id {exemption_id!r}. Nothing was removed.")
    _save(store, {"rates": data["rates"], "exemptions": kept})


def customer_exempt_on(store, customer_id, on_date):
    """The valid exemption for this customer on on_date, or None. An expired certificate does not count."""
    try:
        day = date.fromisoformat(str(on_date).strip()).isoformat()
    except ValueError:
        raise SalesTaxStoreError("Date must be YYYY-MM-DD. Nothing was saved.") from None
    for exemption in list_exemptions(store):
        if exemption["customer_id"] != customer_id:
            continue
        if not exemption["expires_on"] or exemption["expires_on"] >= day:
            return exemption
    return None


def tax_for(subtotal, rate_percent):
    """(subtotal, tax, total) with tax rounded half-up to cents. Exact Decimals; no rate is guessed."""
    if isinstance(subtotal, bool):
        raise SalesTaxStoreError("Subtotal must be a number. Nothing was saved.")
    try:
        value = Decimal(str(subtotal).strip())
    except (InvalidOperation, ValueError):
        raise SalesTaxStoreError("Subtotal must be a number. Nothing was saved.") from None
    if not value.is_finite() or value <= 0:
        raise SalesTaxStoreError("Subtotal must be positive. Nothing was saved.")
    if value.as_tuple().exponent < -2:
        raise SalesTaxStoreError("Subtotal can have at most two decimal places. Nothing was saved.")
    rate = _percent(rate_percent)
    tax = (value * rate / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)
    return value.quantize(CENT), tax, value.quantize(CENT) + tax
