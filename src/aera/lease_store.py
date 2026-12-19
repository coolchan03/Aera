"""Lease register and classification: records group "leases" ({"rules": [...], "leases": [...]}).

Rules hold only the user's cited rule reference and the thresholds the user typed. No threshold,
rule text or accounting-standard determination is built in. Classification calls
aera.leases.classify_lease with the saved rule, so the output names that rule as its basis.
Nothing here posts to the ledger. Exact decimals are stored as strings.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera.company_records import load_state, update_group
from aera.leases import LeaseInputs, LeaseRules, classify_lease

GROUP = "leases"
RULE_FIELDS = ("rule_id", "rule_reference", "term_fraction_threshold", "pv_fraction_threshold", "note")
LEASE_FIELDS = ("lease_id", "name", "lessor", "start_date", "term_months", "economic_life_months",
                "pv_of_payments", "fair_value", "monthly_payment", "transfers_ownership",
                "purchase_option_reasonably_certain", "rule_id", "note")
_RULE_DECIMALS = ("term_fraction_threshold", "pv_fraction_threshold")
_LEASE_DECIMALS = ("pv_of_payments", "fair_value", "monthly_payment")
_CENT = Decimal("0.01")


class LeaseStoreError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise LeaseStoreError(f"{label} must be text. Nothing was saved.")
    clean = value.strip()
    if required and not clean:
        raise LeaseStoreError(f"{label} is required. Nothing was saved.")
    if len(clean) > limit:
        raise LeaseStoreError(f"{label} must be at most {limit} characters. Nothing was saved.")
    return clean


def _decimal(value, label):
    if isinstance(value, bool):
        raise LeaseStoreError(f"{label} must be a number. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise LeaseStoreError(f"{label} must be a number. Nothing was saved.") from None
    if not number.is_finite():
        raise LeaseStoreError(f"{label} must be a finite number. Nothing was saved.")
    return number


def _threshold(value, label):
    number = _decimal(value, label)
    if number <= 0 or number >= 1:
        raise LeaseStoreError(f"{label} must be more than 0 and less than 1. Nothing was saved.")
    if number.as_tuple().exponent < -4:
        raise LeaseStoreError(f"{label} can have at most 4 decimal places. Nothing was saved.")
    return number.quantize(Decimal("0.0001")) if number.as_tuple().exponent > -4 else number


def _money(value, label, *, positive=False):
    number = _decimal(value, label)
    if positive and number <= 0:
        raise LeaseStoreError(f"{label} must be positive. Nothing was saved.")
    if number < 0:
        raise LeaseStoreError(f"{label} cannot be negative. Nothing was saved.")
    if number.as_tuple().exponent < -2:
        raise LeaseStoreError(f"{label} can have at most 2 decimal places. Nothing was saved.")
    return number.quantize(_CENT)


def _iso(value, label):
    if not isinstance(value, str):
        raise LeaseStoreError(f"{label} must be an ISO date (YYYY-MM-DD). Nothing was saved.")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise LeaseStoreError(f"{label} must be an ISO date (YYYY-MM-DD). Nothing was saved.") from None


def _whole(value, label, low, high):
    if isinstance(value, bool):
        raise LeaseStoreError(f"{label} must be a whole number from {low} to {high}. Nothing was saved.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise LeaseStoreError(f"{label} must be a whole number from {low} to {high}. Nothing was saved.") from None
    if str(value).strip() != str(number) or not low <= number <= high:
        raise LeaseStoreError(f"{label} must be a whole number from {low} to {high}. Nothing was saved.")
    return number


def _flag(value, label):
    if not isinstance(value, bool):
        raise LeaseStoreError(f"{label} must be yes or no. Nothing was saved.")
    return value


def make_rule(fields, rule_id=None):
    """Validate one classification rule. Thresholds and reference are the user's own inputs."""
    if not isinstance(fields, dict):
        raise LeaseStoreError("A rule must be an object. Nothing was saved.")
    return {
        "rule_id": rule_id or str(uuid4().hex),
        "rule_reference": _text(fields.get("rule_reference"), "Rule reference", required=True),
        "term_fraction_threshold": _threshold(fields.get("term_fraction_threshold"), "Term threshold"),
        "pv_fraction_threshold": _threshold(fields.get("pv_fraction_threshold"), "Present value threshold"),
        "note": _text(fields.get("note"), "Note", 300),
    }


def _rule_id(value):
    if not isinstance(value, str) or not value.strip():
        raise LeaseStoreError("Choose a saved rule. Nothing was saved.")
    return value.strip()


def make_lease(fields, rule_id=None):
    """Validate one lease input record. rule_id must name a rule that exists (checked on save)."""
    if not isinstance(fields, dict):
        raise LeaseStoreError("A lease must be an object. Nothing was saved.")
    return {
        "lease_id": rule_id or str(uuid4().hex),
        "name": _text(fields.get("name"), "Lease name", required=True),
        "lessor": _text(fields.get("lessor"), "Lessor"),
        "start_date": _iso(fields.get("start_date"), "Start date"),
        "term_months": _whole(fields.get("term_months"), "Term months", 1, 600),
        "economic_life_months": _whole(fields.get("economic_life_months"), "Economic life months", 1, 1200),
        "pv_of_payments": _money(fields.get("pv_of_payments"), "Present value of payments"),
        "fair_value": _money(fields.get("fair_value"), "Fair value", positive=True),
        "monthly_payment": _money(fields.get("monthly_payment", "0"), "Monthly payment"),
        "transfers_ownership": _flag(fields.get("transfers_ownership", False), "Transfers ownership"),
        "purchase_option_reasonably_certain": _flag(fields.get("purchase_option_reasonably_certain", False),
                                                     "Purchase option"),
        "rule_id": _rule_id(fields.get("rule_id")),
        "note": _text(fields.get("note"), "Note", 300),
    }


def _encode_rule(rule):
    item = {key: rule[key] for key in RULE_FIELDS}
    for key in _RULE_DECIMALS:
        item[key] = format(rule[key], "f")
    return item


def _encode_lease(lease):
    item = {key: lease[key] for key in LEASE_FIELDS}
    for key in _LEASE_DECIMALS:
        item[key] = format(lease[key], "f")
    return item


def _decode_rule(raw):
    if not isinstance(raw, dict) or set(raw) != set(RULE_FIELDS):
        raise LeaseStoreError("A saved lease rule has missing or unknown fields.")
    rule = make_rule(raw, raw.get("rule_id") if isinstance(raw.get("rule_id"), str) else None)
    if _encode_rule(rule) != raw:
        raise LeaseStoreError("A saved lease rule is not in normalized form.")
    return rule


def _decode_lease(raw):
    if not isinstance(raw, dict) or set(raw) != set(LEASE_FIELDS):
        raise LeaseStoreError("A saved lease has missing or unknown fields.")
    lease = make_lease(raw, raw.get("lease_id") if isinstance(raw.get("lease_id"), str) else None)
    if _encode_lease(lease) != raw:
        raise LeaseStoreError("A saved lease is not in normalized form.")
    return lease


def _decode(raw):
    if not isinstance(raw, dict) or set(raw) != {"rules", "leases"}:
        raise LeaseStoreError("Saved leases data has an unexpected shape.")
    if not isinstance(raw["rules"], list) or not isinstance(raw["leases"], list):
        raise LeaseStoreError("Saved leases rules and leases must be lists.")
    rules = []
    seen = set()
    for item in raw["rules"]:
        rule = _decode_rule(item)
        if rule["rule_id"] in seen:
            raise LeaseStoreError("Saved lease rules contain a duplicate id.")
        seen.add(rule["rule_id"])
        rules.append(rule)
    leases = []
    lease_ids = set()
    for item in raw["leases"]:
        lease = _decode_lease(item)
        if lease["lease_id"] in lease_ids:
            raise LeaseStoreError("Saved leases contain a duplicate id.")
        if not any(rule["rule_id"] == lease["rule_id"] for rule in rules):
            raise LeaseStoreError("A saved lease refers to a rule that does not exist.")
        lease_ids.add(lease["lease_id"])
        leases.append(lease)
    return {"rules": tuple(rules), "leases": tuple(leases)}


def _load(store):
    raw = load_state(store).get(GROUP, {"rules": [], "leases": []})
    return _decode(raw)


def _save(store, state):
    data = {"rules": [_encode_rule(rule) for rule in state["rules"]],
            "leases": [_encode_lease(lease) for lease in state["leases"]]}
    update_group(store, GROUP, dict, lambda _old: (data, None))


def list_rules(store):
    return _load(store)["rules"]


def add_rule(store, fields):
    rule = make_rule(fields)
    state = _load(store)
    _save(store, {"rules": state["rules"] + (rule,), "leases": state["leases"]})
    return rule


def remove_rule(store, rule_id):
    state = _load(store)
    if not any(rule["rule_id"] == rule_id for rule in state["rules"]):
        raise LeaseStoreError(f"No saved rule with id {rule_id!r}. Nothing was removed.")
    used = [lease["name"] for lease in state["leases"] if lease["rule_id"] == rule_id]
    if used:
        raise LeaseStoreError("That rule is used by saved leases (" + ", ".join(used) +
                              "). Nothing was removed. Remove or change those leases first.")
    _save(store, {"rules": tuple(r for r in state["rules"] if r["rule_id"] != rule_id),
                  "leases": state["leases"]})
    return True


def list_leases(store):
    return _load(store)["leases"]


def add_lease(store, fields):
    state = _load(store)
    lease = make_lease(fields)
    if not any(rule["rule_id"] == lease["rule_id"] for rule in state["rules"]):
        raise LeaseStoreError("Choose a rule that exists in this company. Nothing was saved.")
    _save(store, {"rules": state["rules"], "leases": state["leases"] + (lease,)})
    return lease


def update_lease(store, lease_id, fields):
    state = _load(store)
    if not any(lease["lease_id"] == lease_id for lease in state["leases"]):
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was saved.")
    lease = make_lease(fields, lease_id)
    if not any(rule["rule_id"] == lease["rule_id"] for rule in state["rules"]):
        raise LeaseStoreError("Choose a rule that exists in this company. Nothing was saved.")
    leases = tuple(lease if item["lease_id"] == lease_id else item for item in state["leases"])
    _save(store, {"rules": state["rules"], "leases": leases})
    return lease


def remove_lease(store, lease_id):
    state = _load(store)
    kept = tuple(lease for lease in state["leases"] if lease["lease_id"] != lease_id)
    if len(kept) == len(state["leases"]):
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was removed.")
    _save(store, {"rules": state["rules"], "leases": kept})
    return kept


def _result(lease, rule, classification):
    return {"lease_id": lease["lease_id"], "name": lease["name"],
            "classification": classification.classification,
            "criteria_met": classification.criteria_met,
            "rule_reference": classification.rule_reference}


def classification_for(store, lease_id):
    """Classify one saved lease with its saved rule. Returns the classification and its rule name."""
    state = _load(store)
    lease = next((item for item in state["leases"] if item["lease_id"] == lease_id), None)
    if lease is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}.")
    rule = next(item for item in state["rules"] if item["rule_id"] == lease["rule_id"])
    rules = LeaseRules(rule["rule_reference"], rule["term_fraction_threshold"], rule["pv_fraction_threshold"])
    inputs = LeaseInputs(lease["lease_id"], lease["term_months"], lease["economic_life_months"],
                         lease["pv_of_payments"], lease["fair_value"], lease["transfers_ownership"],
                         lease["purchase_option_reasonably_certain"])
    return _result(lease, rule, classify_lease(inputs, rules))


def classify_all(store):
    """Classify every saved lease in saved order."""
    return [classification_for(store, lease["lease_id"]) for lease in list_leases(store)]
