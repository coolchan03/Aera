"""Lease register and classification: records group "leases" ({"rules": [...], "leases": [...]}).

Rules hold only the user's cited rule reference and the thresholds the user typed. No threshold,
rule text or accounting-standard determination is built in. Classification calls
aera.leases.classify_lease with the saved rule, so the output names that rule as its basis.
Nothing here posts to the ledger. Exact decimals are stored as strings.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera.company_records import load_state, update_group
from aera.lease_schedule import LeaseScheduleError, lease_schedule, normalize_events
from aera.leases import LeaseInputs, LeaseRules, classify_lease
from aera.loans import LoanError, finance_lease_schedule
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore

GROUP = "leases"
RULE_FIELDS = ("rule_id", "rule_reference", "term_fraction_threshold", "pv_fraction_threshold", "note")
LEASE_BASE_FIELDS = ("lease_id", "name", "lessor", "start_date", "term_months", "economic_life_months",
                     "pv_of_payments", "fair_value", "monthly_payment", "transfers_ownership",
                     "purchase_option_reasonably_certain", "rule_id", "note")
LEASE_OPTIONAL_FIELDS = ("events", "posting_accounts", "posted_periods", "finance_rate_annual",
                         "finance_policy_reference")
LEASE_FIELDS = LEASE_BASE_FIELDS + LEASE_OPTIONAL_FIELDS
POSTING_ACCOUNT_KEYS = ("expense_account_id", "payment_account_id", "liability_account_id",
                        "interest_account_id", "asset_account_id", "accumulated_account_id")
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


def _finance_rate(value):
    if value is None or value == "":
        return ""
    number = _decimal(value, "Finance lease annual rate")
    if number < 0 or number > 100:
        raise LeaseStoreError("Finance lease annual rate must be from 0 to 100 percent. Nothing was saved.")
    return format(number, "f")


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


def _posting_accounts(raw):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise LeaseStoreError("Posting accounts must be an object. Nothing was saved.")
    unknown = set(raw) - set(POSTING_ACCOUNT_KEYS)
    if unknown:
        raise LeaseStoreError(f"Unknown lease posting account {sorted(unknown)[0]!r}. Nothing was saved.")
    out = {}
    for key in POSTING_ACCOUNT_KEYS:
        value = raw.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise LeaseStoreError(f"Lease posting account {key} must be text. Nothing was saved.")
        clean = value.strip()
        if len(clean) > 128:
            raise LeaseStoreError(f"Lease posting account {key} must be at most 128 characters. Nothing was saved.")
        out[key] = clean
    return out


def _posted_periods(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LeaseStoreError("Saved posted lease periods are damaged. Nothing was saved.")
    out = []
    for value in raw:
        if type(value) is not int or value < 1 or value > 1000:
            raise LeaseStoreError("Saved posted lease periods are damaged. Nothing was saved.")
        out.append(value)
    if out != sorted(set(out)):
        raise LeaseStoreError("Saved posted lease periods are damaged. Nothing was saved.")
    return out


def _encoded_events(events, start_date):
    """Normalize events through aera.lease_schedule and encode Decimal amounts as text."""
    try:
        normalized = normalize_events(events, start_date)
        if start_date is not None and len(normalized) > 1:
            for previous, current in zip(normalized, normalized[1:]):
                if previous["kind"] == "termination":
                    raise LeaseScheduleError("No lease event can follow a termination")
    except LeaseScheduleError as error:
        raise LeaseStoreError(f"{error}. Nothing was saved.") from None
    out = []
    for event in normalized:
        if event["kind"] == "modification":
            out.append({"kind": "modification", "effective_date": event["effective_date"],
                        "monthly_payment": format(event["monthly_payment"], "f"),
                        "new_end_date": event["new_end_date"], "source": event["source"]})
        else:
            out.append({"kind": "termination", "effective_date": event["effective_date"],
                        "final_payment": format(event["final_payment"], "f"),
                        "source": event["source"]})
    return out


def make_lease(fields, rule_id=None):
    """Validate one lease input record. rule_id must name a rule that exists (checked on save)."""
    if not isinstance(fields, dict):
        raise LeaseStoreError("A lease must be an object. Nothing was saved.")
    start = _iso(fields.get("start_date"), "Start date")
    events = _encoded_events(fields.get("events", []), start)
    # Validate the schedule once here so a lease cannot be saved with an impossible event.
    try:
        lease_schedule(start, _whole(fields.get("term_months"), "Term months", 1, 600),
                       _money(fields.get("monthly_payment", "0"), "Monthly payment"), events)
    except LeaseScheduleError as error:
        raise LeaseStoreError(f"{error}. Nothing was saved.") from None
    return {
        "lease_id": rule_id or str(uuid4().hex),
        "name": _text(fields.get("name"), "Lease name", required=True),
        "lessor": _text(fields.get("lessor"), "Lessor"),
        "start_date": start,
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
        "events": events,
        "posting_accounts": _posting_accounts(fields.get("posting_accounts", {})),
        "posted_periods": _posted_periods(fields.get("posted_periods", [])),
        "finance_rate_annual": _finance_rate(fields.get("finance_rate_annual", "")),
        "finance_policy_reference": _text(fields.get("finance_policy_reference"),
                                            "Finance lease policy reference", 300),
    }


def _encode_rule(rule):
    item = {key: rule[key] for key in RULE_FIELDS}
    for key in _RULE_DECIMALS:
        item[key] = format(rule[key], "f")
    return item


def _encode_lease(lease):
    item = {key: lease[key] for key in LEASE_BASE_FIELDS}
    for key in _LEASE_DECIMALS:
        item[key] = format(lease[key], "f")
    item["events"] = [dict(event) for event in lease["events"]]
    item["posting_accounts"] = dict(lease["posting_accounts"])
    item["posted_periods"] = list(lease["posted_periods"])
    item["finance_rate_annual"] = lease["finance_rate_annual"]
    item["finance_policy_reference"] = lease["finance_policy_reference"]
    return item


def _decode_rule(raw):
    if not isinstance(raw, dict) or set(raw) != set(RULE_FIELDS):
        raise LeaseStoreError("A saved lease rule has missing or unknown fields.")
    rule = make_rule(raw, raw.get("rule_id") if isinstance(raw.get("rule_id"), str) else None)
    if _encode_rule(rule) != raw:
        raise LeaseStoreError("A saved lease rule is not in normalized form.")
    return rule


def _decode_lease(raw):
    if not isinstance(raw, dict):
        raise LeaseStoreError("A saved lease has missing or unknown fields.")
    allowed = set(LEASE_FIELDS)
    required = set(LEASE_BASE_FIELDS)
    if not required <= set(raw) or set(raw) - allowed:
        raise LeaseStoreError("A saved lease has missing or unknown fields.")
    filled = dict(raw)
    filled.setdefault("events", [])
    accounts = filled.get("posting_accounts", {})
    if accounts is None:
        accounts = {}
    if not isinstance(accounts, dict):
        raise LeaseStoreError("A saved lease has damaged posting accounts.")
    full_accounts = {key: accounts.get(key, "") for key in POSTING_ACCOUNT_KEYS}
    if set(accounts) - set(POSTING_ACCOUNT_KEYS):
        raise LeaseStoreError("A saved lease has unknown posting accounts.")
    filled["posting_accounts"] = full_accounts
    filled.setdefault("posted_periods", [])
    filled.setdefault("finance_rate_annual", "")
    filled.setdefault("finance_policy_reference", "")
    lease = make_lease(filled, raw.get("lease_id") if isinstance(raw.get("lease_id"), str) else None)
    if _encode_lease(lease) != filled:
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
    current = next((lease for lease in state["leases"] if lease["lease_id"] == lease_id), None)
    if current is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was saved.")
    if current["posted_periods"]:
        raise LeaseStoreError("This lease has posted payments and cannot be edited. Nothing was saved.")
    if not isinstance(fields, dict):
        raise LeaseStoreError("A lease must be an object. Nothing was saved.")
    merged = dict(fields)
    for key in ("events", "posting_accounts", "posted_periods", "finance_rate_annual",
                "finance_policy_reference"):
        if key not in merged:
            merged[key] = current[key]
    lease = make_lease(merged, lease_id)
    if not any(rule["rule_id"] == lease["rule_id"] for rule in state["rules"]):
        raise LeaseStoreError("Choose a rule that exists in this company. Nothing was saved.")
    leases = tuple(lease if item["lease_id"] == lease_id else item for item in state["leases"])
    _save(store, {"rules": state["rules"], "leases": leases})
    return lease


def update_lease_events(store, lease_id, events):
    """Replace the dated modification/termination events of one saved lease."""
    state = _load(store)
    current = next((lease for lease in state["leases"] if lease["lease_id"] == lease_id), None)
    if current is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was saved.")
    if current["posted_periods"]:
        raise LeaseStoreError("This lease has posted payments and cannot be changed. Nothing was saved.")
    fields = {key: current[key] for key in LEASE_BASE_FIELDS if key != "lease_id"}
    fields["events"] = events
    fields["posting_accounts"] = current["posting_accounts"]
    lease = make_lease(fields, lease_id)
    leases = tuple(lease if item["lease_id"] == lease_id else item for item in state["leases"])
    _save(store, {"rules": state["rules"], "leases": leases})
    return lease


def set_lease_finance_terms(store, lease_id, annual_rate, policy_reference):
    """Set the explicit annual rate and policy reference used to split finance lease payments.
    Both are the user's own inputs; no financing rate or policy is built in."""
    state = _load(store)
    current = next((lease for lease in state["leases"] if lease["lease_id"] == lease_id), None)
    if current is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was saved.")
    if current["posted_periods"]:
        raise LeaseStoreError("This lease has posted payments and cannot be changed. Nothing was saved.")
    fields = {key: current[key] for key in LEASE_BASE_FIELDS if key != "lease_id"}
    fields["events"] = current["events"]
    fields["posting_accounts"] = current["posting_accounts"]
    fields["posted_periods"] = current["posted_periods"]
    fields["finance_rate_annual"] = annual_rate
    fields["finance_policy_reference"] = policy_reference
    lease = make_lease(fields, lease_id)
    leases = tuple(lease if item["lease_id"] == lease_id else item for item in state["leases"])
    _save(store, {"rules": state["rules"], "leases": leases})
    return lease


def set_lease_posting_accounts(store, lease_id, accounts):
    """Set the optional posting account ids on one saved lease."""
    state = _load(store)
    current = next((lease for lease in state["leases"] if lease["lease_id"] == lease_id), None)
    if current is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was saved.")
    if current["posted_periods"]:
        raise LeaseStoreError("This lease has posted payments and cannot be changed. Nothing was saved.")
    checked = _posting_accounts(accounts)
    leases = tuple({**lease, "posting_accounts": checked} if lease["lease_id"] == lease_id
                   else lease for lease in state["leases"])
    _save(store, {"rules": state["rules"], "leases": leases})
    return next(lease for lease in leases if lease["lease_id"] == lease_id)


def remove_lease(store, lease_id):
    state = _load(store)
    matched = next((lease for lease in state["leases"] if lease["lease_id"] == lease_id), None)
    if matched is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was removed.")
    if matched["posted_periods"]:
        raise LeaseStoreError("This lease has posted payments and cannot be removed. Nothing was removed.")
    kept = tuple(lease for lease in state["leases"] if lease["lease_id"] != lease_id)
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


def lease_schedule_for(store, lease_id):
    """Payment schedule for one saved lease, including modifications and termination."""
    state = _load(store)
    lease = next((item for item in state["leases"] if item["lease_id"] == lease_id), None)
    if lease is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}.")
    try:
        result = lease_schedule(lease["start_date"], lease["term_months"], lease["monthly_payment"],
                                lease["events"])
    except LeaseScheduleError as error:
        raise LeaseStoreError(f"{error}.") from None
    return {"lease_id": lease_id, **result}


def finance_lease_schedule_for(store, lease_id):
    """Interest/principal split of a saved finance lease using its saved explicit annual rate.

    The opening liability is the saved present value of payments. A finance lease with no
    saved rate fails clearly; no rate or accounting policy is assumed here. The returned rows
    keep each payment's date, source and kind from the lease schedule.
    """
    classification = classification_for(store, lease_id)
    if classification["classification"] != "finance":
        raise LeaseStoreError("Only a finance lease has an interest and principal split.")
    lease = next(item for item in list_leases(store) if item["lease_id"] == lease_id)
    if not lease["finance_rate_annual"]:
        raise LeaseStoreError("Finance lease splitting needs an explicit annual rate. Nothing was saved.")
    schedule = lease_schedule_for(store, lease_id)
    try:
        rows = finance_lease_schedule(schedule["rows"], Decimal(lease["pv_of_payments"]),
                                      Decimal(lease["finance_rate_annual"]) / 100)
    except LoanError as error:
        raise LeaseStoreError(f"Finance lease split refused: {error}.") from None
    return {"lease_id": lease_id, "rows": tuple(rows),
            "total_interest": sum((row.interest for row in rows), Decimal("0.00")),
            "total_principal": sum((row.principal for row in rows), Decimal("0.00")),
            "rate": lease["finance_rate_annual"],
            "policy_reference": lease["finance_policy_reference"]}


def _save_posted_periods(store, lease_id, periods):
    def mutate(raw):
        data = _decode(raw)
        updated = tuple({**lease, "posted_periods": list(periods)} if lease["lease_id"] == lease_id
                        else lease for lease in data["leases"])
        encoded = {"rules": [_encode_rule(rule) for rule in data["rules"]],
                   "leases": [_encode_lease(lease) for lease in updated]}
        return encoded, None

    update_group(store, GROUP, dict, mutate)


def post_lease_payments(store, lease_id, through_date, *, service, actor="aera-leases"):
    """Post operating-lease payments due on or before through_date through the common boundary.

    Operating leases post one balanced journal per payment: debit lease expense and credit the
    payment account. Finance lease splitting is refused because it needs a sourced policy and
    rate. Each posted period is saved on the lease, and a repeated call posts nothing.
    """
    if service is None:
        raise LeaseStoreError("No ledger engine is available. Nothing was posted.")
    state = _load(store)
    lease = next((item for item in state["leases"] if item["lease_id"] == lease_id), None)
    if lease is None:
        raise LeaseStoreError(f"No saved lease with id {lease_id!r}. Nothing was posted.")
    try:
        through = _iso(through_date, "Through date")
    except LeaseStoreError:
        raise
    if through < lease["start_date"]:
        raise LeaseStoreError("Through date cannot precede the lease start date. Nothing was posted.")
    classification = classification_for(store, lease_id)
    accounts = lease["posting_accounts"]
    finance = classification["classification"] == "finance"
    closing_liability = None
    if finance:
        if not lease["finance_rate_annual"] or not lease["finance_policy_reference"]:
            raise LeaseStoreError("Finance lease posting needs an explicit annual rate and policy "
                                  "reference. Nothing was posted.")
        missing = [label for key, label in (("liability_account_id", "lease liability account"),
                                            ("interest_account_id", "lease interest account"),
                                            ("payment_account_id", "payment account")) if not accounts[key]]
        if missing:
            raise LeaseStoreError("Set the " + " and ".join(missing) + " on this lease before posting. "
                                  "Nothing was posted.")
        rows = finance_lease_schedule_for(store, lease_id)["rows"]
    else:
        missing = [label for key, label in (("expense_account_id", "lease expense account"),
                                            ("payment_account_id", "payment account")) if not accounts[key]]
        if missing:
            raise LeaseStoreError("Set the " + " and ".join(missing) + " on this lease before posting. "
                                  "Nothing was posted.")
        rows = lease_schedule_for(store, lease_id)["rows"]
    posted = list(lease["posted_periods"])
    company_id = CompanyStore(store.path).read().metadata["company_id"]
    currency = CompanyStore(store.path).read().metadata.get("currency", "USD")
    count, already, total, command_ids = 0, 0, Decimal("0.00"), []
    for row in rows:
        day = row.date if finance else row["date"]
        if day > through:
            if finance:
                closing_liability = row.closing_liability
            break
        period = row.period if finance else row["period"]
        if period in posted:
            already += 1
            continue
        amount = row.payment if finance else row["amount"]
        if amount <= 0:
            continue
        if finance:
            splits = []
            if row.interest > 0:
                splits.append(SplitInput(accounts["interest_account_id"], format(row.interest, "f")))
            if row.principal > 0:
                splits.append(SplitInput(accounts["liability_account_id"], format(row.principal, "f")))
            splits.append(SplitInput(accounts["payment_account_id"], format(-amount, "f")))
        else:
            splits = (SplitInput(accounts["expense_account_id"], format(amount, "f")),
                      SplitInput(accounts["payment_account_id"], format(-amount, "f")))
        command_id = str(uuid5(NAMESPACE_URL, f"aera-leases:{company_id}:{lease_id}:{period}"))
        command = PostingCommand(command_id, company_id, day, currency,
                                 f"Lease payment: {lease['name']} period {period}"[:300], tuple(splits))
        try:
            post_and_record(service, store.path, command, actor=actor)
        except (ValueError, PermissionError) as error:
            raise LeaseStoreError(f"Posting refused: {error}. Earlier rows, if any, were kept.") from None
        posted.append(period)
        posted.sort()
        _save_posted_periods(store, lease_id, posted)
        count += 1
        total += amount
        command_ids.append(command_id)
        if finance:
            closing_liability = row.closing_liability
    result = {"posted": count, "already_posted": already, "total": total.quantize(_CENT),
              "command_ids": command_ids}
    if finance:
        result["closing_liability"] = (closing_liability if closing_liability is not None else
                                       rows[-1].closing_liability)
    return result
