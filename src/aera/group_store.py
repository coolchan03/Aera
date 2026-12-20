"""Persistence for M19 group records in the company file (records group "group_records").

Stores validated fund definitions, HOA owner entries, intercompany entries and elimination
history, plus posting links for fund releases and HOA assessments/payments. Amounts are exact
decimal strings. Records are validated on every read; damaged data is refused with a reason.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from aera.company_records import load_state, update_group
from aera.funds import (FundDefinition, FundError, FundLine, fund_balances,
                        reconcile_governmental_funds, restriction_totals)
from aera.hoa import HoaError, OwnerEntry, OwnerLedger
from aera.intercompany import (Consolidated, Elimination, IcEntry, IcIssue,
                               IntercompanyError)

GROUP = "group_records"
_SECTIONS = ("funds", "hoa_entries", "intercompany", "eliminations", "fund_releases",
             "hoa_postings", "governmental_activity", "governmental_tie_outs",
             "governmental_postings", "job_postings", "consolidations")
POSTING_SECTIONS = ("fund_releases", "hoa_postings", "governmental_postings", "job_postings")
GOVERNMENTAL_KINDS = ("receipt", "expenditure", "transfer_in", "transfer_out")


class GroupStoreError(ValueError):
    pass


def _text(value, label, limit=200, *, required=False):
    if not isinstance(value, str):
        raise GroupStoreError(f"{label} must be text")
    text = value.strip()
    if required and not text:
        raise GroupStoreError(f"{label} is required")
    if len(text) > limit:
        raise GroupStoreError(f"{label} must be at most {limit} characters")
    return text


def _money(value, label, *, positive=False):
    if isinstance(value, bool):
        raise GroupStoreError(f"{label} must be a number with at most two decimal places")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise GroupStoreError(f"{label} must be a number with at most two decimal places") from None
    if not number.is_finite() or number.as_tuple().exponent < -2:
        raise GroupStoreError(f"{label} must be a number with at most two decimal places")
    if positive and number <= 0:
        raise GroupStoreError(f"{label} must be greater than zero")
    return number.quantize(Decimal("0.01"))


def _decimal(value, label):
    if isinstance(value, bool):
        raise GroupStoreError(f"{label} must be a decimal number")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise GroupStoreError(f"{label} must be a decimal number") from None
    if not number.is_finite():
        raise GroupStoreError(f"{label} must be finite")
    return number


def _empty_state():
    return {key: [] for key in _SECTIONS}


def _load_raw(store):
    raw = load_state(store).get(GROUP, {})
    if not isinstance(raw, dict):
        raise GroupStoreError("saved group records have an unexpected shape")
    unknown = set(raw) - set(_SECTIONS)
    if unknown:
        raise GroupStoreError(f"saved group records have unknown sections: {', '.join(sorted(unknown))}")
    state = {}
    for key in _SECTIONS:
        value = raw.get(key, [])
        if not isinstance(value, list):
            raise GroupStoreError(f"saved group section {key!r} must be a list")
        state[key] = value
    return state


def _save_raw(store, state):
    update_group(store, GROUP, dict, lambda _old: (state, None))


def load_group_state(store):
    """Raw saved group records with every known section present as a list."""
    return _load_raw(store)


def save_group_state(store, state):
    """Replace the saved group records after checking the top-level shape."""
    if not isinstance(state, dict) or set(state) - set(_SECTIONS):
        raise GroupStoreError("group records must hold only the known sections")
    clean = {}
    for key in _SECTIONS:
        value = state.get(key, [])
        if not isinstance(value, list):
            raise GroupStoreError(f"group section {key!r} must be a list")
        clean[key] = value
    _save_raw(store, clean)


# ----- funds ---------------------------------------------------------------------------------

def _encode_fund(fund):
    return {"fund_id": fund.fund_id, "name": fund.name, "restriction": fund.restriction}


def _decode_fund(raw):
    if not isinstance(raw, dict) or set(raw) != {"fund_id", "name", "restriction"}:
        raise GroupStoreError("saved fund has missing or unknown fields")
    try:
        return FundDefinition(_text(raw["fund_id"], "Fund id", 128, required=True),
                              _text(raw["name"], "Fund name", 200, required=True),
                              raw["restriction"])
    except FundError as error:
        raise GroupStoreError(str(error)) from None


def list_funds(store):
    """Saved fund definitions in saved order."""
    entries = tuple(_decode_fund(item) for item in _load_raw(store)["funds"])
    if len({f.fund_id for f in entries}) != len(entries):
        raise GroupStoreError("saved funds contain a duplicate fund id")
    return entries


def save_fund(store, fund):
    """Save one fund definition. Accepts a FundDefinition or a mapping."""
    if isinstance(fund, dict):
        try:
            fund = FundDefinition(_text(fund.get("fund_id"), "Fund id", 128, required=True),
                                  _text(fund.get("name"), "Fund name", 200, required=True),
                                  fund.get("restriction"))
        except FundError as error:
            raise GroupStoreError(str(error)) from None
    if not isinstance(fund, FundDefinition):
        raise GroupStoreError("fund must be a FundDefinition")
    state = _load_raw(store)
    funds = [_decode_fund(item) for item in state["funds"]]
    if any(item.fund_id == fund.fund_id for item in funds):
        raise GroupStoreError(f"fund {fund.fund_id!r} already exists")
    state["funds"] = state["funds"] + [_encode_fund(fund)]
    _save_raw(store, state)
    return fund


def remove_fund(store, fund_id):
    """Remove one unused fund definition."""
    state = _load_raw(store)
    funds = [_decode_fund(item) for item in state["funds"]]
    if not any(item.fund_id == fund_id for item in funds):
        raise GroupStoreError(f"fund {fund_id!r} does not exist")
    if any(item.get("fund_id") == fund_id for item in state.get("governmental_activity", [])):
        raise GroupStoreError(f"fund {fund_id!r} has saved activity and cannot be removed")
    state["funds"] = [_encode_fund(item) for item in funds if item.fund_id != fund_id]
    _save_raw(store, state)
    return True


# ----- HOA owner entries ---------------------------------------------------------------------

def _encode_hoa(entry):
    return {"unit": entry.unit, "kind": entry.kind, "date_or_period": entry.date_or_period,
            "amount": f"{entry.amount:.2f}", "reference": entry.reference}


def _decode_hoa(raw):
    if not isinstance(raw, dict) or set(raw) != {"unit", "kind", "date_or_period", "amount", "reference"}:
        raise GroupStoreError("saved HOA entry has missing or unknown fields")
    unit = _text(raw["unit"], "HOA unit", 128, required=True)
    kind = raw["kind"]
    if kind not in ("assessment", "payment"):
        raise GroupStoreError("saved HOA entry kind must be assessment or payment")
    when = _text(raw["date_or_period"], "HOA date or period", 64, required=True)
    amount = _money(raw["amount"], "HOA amount")
    if kind == "assessment" and amount <= 0:
        raise GroupStoreError("a saved HOA assessment must be positive")
    if kind == "payment" and amount >= 0:
        raise GroupStoreError("a saved HOA payment must be negative")
    reference = _text(raw.get("reference", ""), "HOA reference", 200)
    return OwnerEntry(unit, kind, when, amount, reference)


def _validate_hoa(entries):
    seen = set()
    units = set()
    out = []
    for entry in entries:
        if not isinstance(entry, OwnerEntry):
            raise GroupStoreError("HOA entries must be OwnerEntry values")
        if entry.kind == "assessment":
            key = (entry.unit, entry.date_or_period)
            if key in seen:
                raise GroupStoreError(f"{entry.unit} already assessed for {entry.date_or_period}")
            seen.add(key)
            units.add(entry.unit)
        else:
            if entry.unit not in units:
                raise GroupStoreError(f"payment for unknown HOA unit {entry.unit!r}")
        out.append(_decode_hoa(_encode_hoa(entry)))
    return tuple(out)


def list_hoa_entries(store):
    entries = tuple(_decode_hoa(item) for item in _load_raw(store)["hoa_entries"])
    return _validate_hoa(entries)


def hoa_ledger(store):
    """The saved HOA entries as an OwnerLedger."""
    return OwnerLedger(entries=list_hoa_entries(store))


def save_hoa_entries(store, entries):
    """Replace the HOA owner entries. Accepts an OwnerLedger or OwnerEntry values."""
    if isinstance(entries, OwnerLedger):
        entries = entries.entries
    clean = _validate_hoa(tuple(entries))
    state = _load_raw(store)
    state["hoa_entries"] = [_encode_hoa(item) for item in clean]
    _save_raw(store, state)
    return clean


def add_hoa_assessment(store, unit, period, amount, reference):
    amount = _money(amount, "HOA assessment amount", positive=True)
    ledger = hoa_ledger(store)
    try:
        updated = ledger.assess(_text(unit, "HOA unit", 128, required=True),
                                _text(period, "HOA period", 64, required=True), amount,
                                _text(reference, "HOA reference", 200))
    except HoaError as error:
        raise GroupStoreError(str(error)) from None
    save_hoa_entries(store, updated)
    return updated


def add_hoa_payment(store, unit, amount, date, reference):
    amount = _money(amount, "HOA payment amount", positive=True)
    ledger = hoa_ledger(store)
    try:
        updated = ledger.pay(_text(unit, "HOA unit", 128, required=True), amount,
                             _text(date, "HOA payment date", 64, required=True),
                             _text(reference, "HOA reference", 200))
    except HoaError as error:
        raise GroupStoreError(str(error)) from None
    save_hoa_entries(store, updated)
    return updated


# ----- intercompany -------------------------------------------------------------------------

def _encode_ic(entry):
    return {"entity": entry.entity, "counterparty": entry.counterparty, "link_id": entry.link_id,
            "amount": f"{entry.amount:f}", "date": entry.date, "currency": entry.currency,
            "source_id": entry.source_id}


def _decode_ic(raw):
    if not isinstance(raw, dict):
        raise GroupStoreError("saved intercompany entry must be an object")
    required = {"entity", "counterparty", "link_id", "amount", "date"}
    if not required <= set(raw) or set(raw) - required - {"currency", "source_id"}:
        raise GroupStoreError("saved intercompany entry has missing or unknown fields")
    try:
        return IcEntry(_text(raw["entity"], "Intercompany entity", 128, required=True),
                       _text(raw["counterparty"], "Intercompany counterparty", 128, required=True),
                       _text(raw["link_id"], "Intercompany link", 128, required=True),
                       _decimal(raw["amount"], "Intercompany amount"),
                       _text(raw["date"], "Intercompany date", 128, required=True),
                       raw.get("currency", "USD"), raw.get("source_id", ""))
    except IntercompanyError as error:
        raise GroupStoreError(str(error)) from None


def _validate_ic(entries):
    clean = []
    by_link = {}
    for entry in entries:
        if isinstance(entry, dict):
            try:
                entry = IcEntry(entry.get("entity"), entry.get("counterparty"), entry.get("link_id"),
                                _decimal(entry.get("amount"), "Intercompany amount"),
                                entry.get("date"), entry.get("currency", "USD"),
                                entry.get("source_id", ""))
            except IntercompanyError as error:
                raise GroupStoreError(str(error)) from None
        if not isinstance(entry, IcEntry):
            raise GroupStoreError("intercompany entries must be IcEntry values")
        group = by_link.setdefault(entry.link_id, [])
        if group and group[0].currency != entry.currency:
            raise GroupStoreError(f"intercompany link {entry.link_id!r} mixes currencies")
        group.append(entry)
        if len(group) > 2:
            raise GroupStoreError(f"intercompany link {entry.link_id!r} has more than two entries")
        clean.append(_decode_ic(_encode_ic(entry)))
    return tuple(clean)


def list_intercompany_entries(store):
    entries = tuple(_decode_ic(item) for item in _load_raw(store)["intercompany"])
    return _validate_ic(entries)


def save_intercompany_entries(store, entries):
    clean = _validate_ic(tuple(entries))
    state = _load_raw(store)
    state["intercompany"] = [_encode_ic(item) for item in clean]
    _save_raw(store, state)
    return clean


def add_intercompany_entry(store, entry):
    if isinstance(entry, dict):
        try:
            entry = IcEntry(_text(entry.get("entity"), "Intercompany entity", 128, required=True),
                            _text(entry.get("counterparty"), "Intercompany counterparty", 128, required=True),
                            _text(entry.get("link_id"), "Intercompany link", 128, required=True),
                            _decimal(entry.get("amount"), "Intercompany amount"),
                            _text(entry.get("date"), "Intercompany date", 128, required=True),
                            entry.get("currency", "USD"), entry.get("source_id", ""))
        except IntercompanyError as error:
            raise GroupStoreError(str(error)) from None
    if not isinstance(entry, IcEntry):
        raise GroupStoreError("intercompany entries must be IcEntry values")
    existing = list_intercompany_entries(store)
    clean = _validate_ic(existing + (entry,))
    state = _load_raw(store)
    state["intercompany"] = [_encode_ic(item) for item in clean]
    _save_raw(store, state)
    return clean[-1]


def _encode_elimination(elimination):
    return {"elimination_id": elimination.elimination_id,
            "adjustments": [[account, f"{amount:f}"]
                            for account, amount in sorted(elimination.adjustments.items())],
            "approved_by": elimination.approved_by, "description": elimination.description,
            "currency": elimination.currency, "source_ids": list(elimination.source_ids),
            "approved_on": elimination.approved_on, "reverses": elimination.reverses,
            "reversed_by": elimination.reversed_by}


def _decode_elimination(raw):
    expected = {"elimination_id", "adjustments", "approved_by", "description", "currency",
                "source_ids", "approved_on", "reverses", "reversed_by"}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise GroupStoreError("saved elimination has missing or unknown fields")
    if not isinstance(raw["adjustments"], list):
        raise GroupStoreError("saved elimination adjustments must be a list")
    adjustments = {}
    for pair in raw["adjustments"]:
        if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
            raise GroupStoreError("saved elimination adjustment is damaged")
        if pair[0] in adjustments:
            raise GroupStoreError("saved elimination adjustment repeats an account")
        adjustments[pair[0]] = _decimal(pair[1], "Elimination adjustment")
    if not isinstance(raw["source_ids"], list):
        raise GroupStoreError("saved elimination source ids must be a list")
    try:
        return Elimination(_text(raw["elimination_id"], "Elimination id", 128, required=True),
                           adjustments, raw["approved_by"], raw["description"],
                           raw["currency"], raw["source_ids"], raw["approved_on"],
                           raw["reverses"], raw["reversed_by"])
    except IntercompanyError as error:
        raise GroupStoreError(str(error)) from None


def _validate_eliminations(eliminations):
    clean = []
    seen = set()
    for elimination in eliminations:
        if isinstance(elimination, dict):
            try:
                elimination = Elimination(elimination.get("elimination_id"), dict(elimination.get("adjustments") or {}),
                                          elimination.get("approved_by", ""), elimination.get("description", ""),
                                          elimination.get("currency", "USD"), tuple(elimination.get("source_ids") or ()),
                                          elimination.get("approved_on", ""), elimination.get("reverses", ""),
                                          elimination.get("reversed_by", ""))
            except (IntercompanyError, TypeError) as error:
                raise GroupStoreError(str(error)) from None
        if not isinstance(elimination, Elimination):
            raise GroupStoreError("eliminations must be Elimination values")
        if elimination.elimination_id in seen:
            raise GroupStoreError(f"elimination {elimination.elimination_id!r} is saved twice")
        seen.add(elimination.elimination_id)
        if not elimination.approved_by or not elimination.approved_by.strip():
            raise GroupStoreError(f"elimination {elimination.elimination_id!r} is not approved")
        if sum(elimination.adjustments.values(), Decimal("0")) != 0:
            raise GroupStoreError(f"elimination {elimination.elimination_id!r} does not balance")
        clean.append(_decode_elimination(_encode_elimination(elimination)))
    for elimination in clean:
        if elimination.reverses and elimination.reverses not in seen:
            raise GroupStoreError(
                f"elimination {elimination.elimination_id!r} reverses unknown {elimination.reverses!r}")
        if elimination.reversed_by and elimination.reversed_by not in seen:
            raise GroupStoreError(
                f"elimination {elimination.elimination_id!r} names unknown replacement "
                f"{elimination.reversed_by!r}")
    return tuple(clean)


def list_eliminations(store):
    return _validate_eliminations(tuple(_decode_elimination(item) for item in
                                        _load_raw(store)["eliminations"]))


def save_eliminations(store, eliminations):
    clean = _validate_eliminations(tuple(eliminations))
    state = _load_raw(store)
    state["eliminations"] = [_encode_elimination(item) for item in clean]
    _save_raw(store, state)
    return clean


def add_elimination(store, elimination):
    if isinstance(elimination, dict):
        try:
            elimination = Elimination(elimination.get("elimination_id"),
                                      {k: _decimal(v, "Elimination adjustment")
                                       for k, v in (elimination.get("adjustments") or {}).items()},
                                      elimination.get("approved_by", ""), elimination.get("description", ""),
                                      elimination.get("currency", "USD"),
                                      tuple(elimination.get("source_ids") or ()),
                                      elimination.get("approved_on", ""), elimination.get("reverses", ""),
                                      elimination.get("reversed_by", ""))
        except (IntercompanyError, AttributeError) as error:
            raise GroupStoreError(str(error)) from None
    if not isinstance(elimination, Elimination):
        raise GroupStoreError("eliminations must be Elimination values")
    existing = list_eliminations(store)
    clean = _validate_eliminations(existing + (elimination,))
    state = _load_raw(store)
    state["eliminations"] = [_encode_elimination(item) for item in clean]
    _save_raw(store, state)
    return clean[-1]


# ----- posting records for group flows -------------------------------------------------------

def list_posting_records(store, section):
    if section not in POSTING_SECTIONS:
        raise GroupStoreError(f"unknown posting record section {section!r}")
    return tuple(dict(item) for item in _load_raw(store)[section])


def get_posting_record(store, section, record_id):
    if section not in POSTING_SECTIONS:
        raise GroupStoreError(f"unknown posting record section {section!r}")
    for item in _load_raw(store)[section]:
        if isinstance(item, dict) and item.get("record_id") == record_id:
            return dict(item)
    return None


def append_posting_record(store, section, record):
    if section not in POSTING_SECTIONS:
        raise GroupStoreError(f"unknown posting record section {section!r}")
    if not isinstance(record, dict) or not isinstance(record.get("record_id"), str) \
            or not record["record_id"].strip():
        raise GroupStoreError("a posting record needs a record_id")
    state = _load_raw(store)
    for item in state[section]:
        if isinstance(item, dict) and item.get("record_id") == record["record_id"]:
            raise GroupStoreError(f"posting record {record['record_id']!r} already exists")
    state[section] = state[section] + [dict(record)]
    _save_raw(store, state)
    return dict(record)


def commit_hoa_posting(store, entries, record):
    """Save HOA owner entries and a posting record in one records update."""
    if not isinstance(record, dict) or not isinstance(record.get("record_id"), str) \
            or not record["record_id"].strip():
        raise GroupStoreError("a posting record needs a record_id")
    state = _load_raw(store)
    clean = _validate_hoa(tuple(entries.entries if isinstance(entries, OwnerLedger) else entries))
    for item in state["hoa_postings"]:
        if isinstance(item, dict) and item.get("record_id") == record["record_id"]:
            raise GroupStoreError(f"posting record {record['record_id']!r} already exists")
    state["hoa_entries"] = [_encode_hoa(item) for item in clean]
    state["hoa_postings"] = state["hoa_postings"] + [dict(record)]
    _save_raw(store, state)
    return dict(record)


# ----- governmental fund activity and tie-outs -----------------------------------------------

def _iso_date(value, label):
    if not isinstance(value, str):
        raise GroupStoreError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise GroupStoreError(f"{label} must be an ISO date (YYYY-MM-DD)") from None


def _encode_gov_activity(activity):
    return {"activity_id": activity["activity_id"], "fund_id": activity["fund_id"],
            "kind": activity["kind"], "amount": activity["amount"],
            "date": activity["date"], "description": activity["description"],
            "reference": activity["reference"]}


def _decode_gov_activity(raw):
    expected = {"activity_id", "fund_id", "kind", "amount", "date", "description", "reference"}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise GroupStoreError("saved governmental activity has missing or unknown fields")
    if raw["kind"] not in GOVERNMENTAL_KINDS:
        raise GroupStoreError("saved governmental activity kind is unknown")
    amount = _money(raw["amount"], "Governmental activity amount", positive=True)
    return {"activity_id": _text(raw["activity_id"], "Activity id", 128, required=True),
            "fund_id": _text(raw["fund_id"], "Fund id", 128, required=True),
            "kind": raw["kind"], "amount": f"{amount:.2f}",
            "date": _iso_date(raw["date"], "Activity date"),
            "description": _text(raw["description"], "Activity description", 200, required=True),
            "reference": _text(raw["reference"], "Activity reference", 200)}


def _normalize_gov_activity(activity_id, fund_id, kind, amount, activity_date,
                            description, reference):
    if kind not in GOVERNMENTAL_KINDS:
        raise GroupStoreError(f"activity kind must be one of {GOVERNMENTAL_KINDS}")
    value = _money(amount, "Governmental activity amount", positive=True)
    return _decode_gov_activity({
        "activity_id": _text(activity_id, "Activity id", 128, required=True),
        "fund_id": _text(fund_id, "Fund id", 128, required=True),
        "kind": kind, "amount": f"{value:.2f}",
        "date": _iso_date(activity_date, "Activity date"),
        "description": _text(description, "Activity description", 200, required=True),
        "reference": _text(reference, "Activity reference", 200),
    })


def list_governmental_activity(store, fund_id=None):
    """Saved governmental/general fund activity rows in saved order."""
    entries = tuple(_decode_gov_activity(item) for item in _load_raw(store)["governmental_activity"])
    if len({item["activity_id"] for item in entries}) != len(entries):
        raise GroupStoreError("saved governmental activity contains a duplicate id")
    if fund_id is not None:
        fund_id = _text(fund_id, "Fund id", 128, required=True)
        entries = tuple(item for item in entries if item["fund_id"] == fund_id)
    return entries


def save_governmental_activity(store, activity_id, fund_id, kind, amount, activity_date,
                               description, reference=""):
    """Validate and append one fund receipt, expenditure or transfer."""
    clean = _normalize_gov_activity(activity_id, fund_id, kind, amount, activity_date,
                                    description, reference)
    state = _load_raw(store)
    funds = {_decode_fund(item).fund_id for item in state["funds"]}
    if clean["fund_id"] not in funds:
        raise GroupStoreError(f"fund {clean['fund_id']!r} is not saved in this company")
    for item in state["governmental_activity"]:
        if isinstance(item, dict) and item.get("activity_id") == clean["activity_id"]:
            raise GroupStoreError(f"governmental activity {clean['activity_id']!r} already exists")
    state["governmental_activity"] = state["governmental_activity"] + [_encode_gov_activity(clean)]
    _save_raw(store, state)
    return clean


def commit_governmental_posting(store, activity, record):
    """Save one governmental activity row and its posting record in one records update."""
    clean = _decode_gov_activity(activity)
    if not isinstance(record, dict) or not isinstance(record.get("record_id"), str) \
            or not record["record_id"].strip():
        raise GroupStoreError("a posting record needs a record_id")
    state = _load_raw(store)
    funds = {_decode_fund(item).fund_id for item in state["funds"]}
    if clean["fund_id"] not in funds:
        raise GroupStoreError(f"fund {clean['fund_id']!r} is not saved in this company")
    for item in state["governmental_postings"]:
        if isinstance(item, dict) and item.get("record_id") == record["record_id"]:
            raise GroupStoreError(f"posting record {record['record_id']!r} already exists")
    for item in state["governmental_activity"]:
        if isinstance(item, dict) and item.get("activity_id") == clean["activity_id"]:
            raise GroupStoreError(f"governmental activity {clean['activity_id']!r} already exists")
    state["governmental_activity"] = state["governmental_activity"] + [_encode_gov_activity(clean)]
    state["governmental_postings"] = state["governmental_postings"] + [dict(record)]
    _save_raw(store, state)
    return dict(record)


def governmental_signed_amount(activity):
    """Signed fund movement: receipts and transfers in add; expenditures and transfers out subtract."""
    clean = _decode_gov_activity(activity)
    amount = Decimal(clean["amount"])
    return -amount if clean["kind"] in ("expenditure", "transfer_out") else amount


def saved_fund_balances(store):
    """Fund balances from saved fund definitions and saved governmental activity."""
    funds = list_funds(store)
    lines = tuple(FundLine(item["fund_id"], governmental_signed_amount(item))
                  for item in list_governmental_activity(store))
    return fund_balances(funds, lines)


def saved_restriction_totals(store):
    """Restriction-class totals over the saved fund balances."""
    funds = list_funds(store)
    return restriction_totals(funds, saved_fund_balances(store))


def _fund_ids(value, label="Governmental fund ids"):
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise GroupStoreError(f"{label} must be a list of fund ids")
    out = []
    for item in value:
        fid = _text(item, label, 128, required=True)
        if fid not in out:
            out.append(fid)
    if not out:
        raise GroupStoreError(f"{label} cannot be empty")
    return tuple(out)


def _decimal_map(value, label):
    if not isinstance(value, dict):
        raise GroupStoreError(f"{label} must be a mapping")
    out = {}
    for key, amount in value.items():
        name = _text(key, label, 200, required=True)
        if name in out:
            raise GroupStoreError(f"{label} repeats {name!r}")
        out[name] = _decimal(amount, f"{label} value for {name!r}")
    return out


def governmental_tie_out(store, governmental_fund_ids, reconciling_items, government_wide_total):
    """Compare saved governmental fund activity plus caller reconciling items to a caller
    government-wide total. A difference is reported exactly, never plugged. No GASB rule is applied."""
    funds = list_funds(store)
    ids = _fund_ids(governmental_fund_ids)
    missing = [fid for fid in ids if fid not in {fund.fund_id for fund in funds}]
    if missing:
        raise GroupStoreError(f"governmental fund {missing[0]!r} is not saved in this company")
    items = _decimal_map(reconciling_items, "Reconciling items")
    wide = _decimal(government_wide_total, "Government-wide total")
    balances = saved_fund_balances(store)
    return reconcile_governmental_funds(funds, ids, balances.by_fund, wide, items)


def save_governmental_tie_out(store, tie_out_id, period, governmental_fund_ids,
                              reconciling_items, government_wide_total, notes="",
                              prepared_by=""):
    """Compute and save a governmental fund tie-out result with all inputs and exact difference."""
    tie_out_id = _text(tie_out_id, "Tie-out id", 128, required=True)
    period = _text(period, "Tie-out period", 64, required=True)
    ids = _fund_ids(governmental_fund_ids)
    items = _decimal_map(reconciling_items, "Reconciling items")
    wide = _decimal(government_wide_total, "Government-wide total")
    notes = _text(notes, "Tie-out notes", 500)
    prepared_by = _text(prepared_by, "Prepared by", 200)
    result = governmental_tie_out(store, ids, items, wide)
    record = {"tie_out_id": tie_out_id, "period": period,
              "governmental_fund_ids": list(ids),
              "reconciling_items": [[key, str(items[key])] for key in sorted(items)],
              "government_wide_total": str(wide),
              "governmental_total": str(result.governmental_total),
              "reconciling_total": str(result.reconciling_total),
              "difference": str(result.difference), "ties": result.ties,
              "notes": notes, "prepared_by": prepared_by}
    state = _load_raw(store)
    for item in state["governmental_tie_outs"]:
        if isinstance(item, dict) and item.get("tie_out_id") == tie_out_id:
            raise GroupStoreError(f"governmental tie-out {tie_out_id!r} already exists")
    state["governmental_tie_outs"] = state["governmental_tie_outs"] + [record]
    _save_raw(store, state)
    return _decode_governmental_tie_out(record)


def _decode_governmental_tie_out(raw):
    expected = {"tie_out_id", "period", "governmental_fund_ids", "reconciling_items",
                "government_wide_total", "governmental_total", "reconciling_total",
                "difference", "ties", "notes", "prepared_by"}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise GroupStoreError("saved governmental tie-out has missing or unknown fields")
    if type(raw["ties"]) is not bool:
        raise GroupStoreError("saved governmental tie-out flag must be true or false")
    ids = _fund_ids(raw["governmental_fund_ids"])
    if not isinstance(raw["reconciling_items"], list):
        raise GroupStoreError("saved governmental tie-out reconciling items must be a list")
    items = {}
    for pair in raw["reconciling_items"]:
        if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
            raise GroupStoreError("saved governmental tie-out reconciling item is damaged")
        key = _text(pair[0], "Reconciling item", 200, required=True)
        if key in items:
            raise GroupStoreError("saved governmental tie-out repeats a reconciling item")
        items[key] = _decimal(pair[1], "Reconciling item")
    wide = _decimal(raw["government_wide_total"], "Government-wide total")
    total = _decimal(raw["governmental_total"], "Governmental total")
    rec = _decimal(raw["reconciling_total"], "Reconciling total")
    difference = _decimal(raw["difference"], "Difference")
    if wide - (total + rec) != difference or (difference == 0) != raw["ties"]:
        raise GroupStoreError("saved governmental tie-out is inconsistent")
    return {"tie_out_id": _text(raw["tie_out_id"], "Tie-out id", 128, required=True),
            "period": _text(raw["period"], "Tie-out period", 64, required=True),
            "governmental_fund_ids": ids, "reconciling_items": items,
            "government_wide_total": wide, "governmental_total": total,
            "reconciling_total": rec, "difference": difference, "ties": raw["ties"],
            "notes": _text(raw["notes"], "Tie-out notes", 500),
            "prepared_by": _text(raw["prepared_by"], "Prepared by", 200)}


def list_governmental_tie_outs(store):
    rows = tuple(_decode_governmental_tie_out(item)
                 for item in _load_raw(store)["governmental_tie_outs"])
    if len({item["tie_out_id"] for item in rows}) != len(rows):
        raise GroupStoreError("saved governmental tie-outs contain a duplicate id")
    return rows


# ----- saved consolidations ------------------------------------------------------------------

def _currency_code(value):
    if not isinstance(value, str) or len(value) != 3 or value != value.upper() or not value.isalpha():
        raise GroupStoreError("currency must be a three-letter uppercase code")
    return value


def _encode_consolidated(consolidated):
    provenance = consolidated.provenance
    matched = []
    for link in provenance.get("matched_entries", ()):
        matched.append({"link_id": link["link_id"], "currency": link["currency"],
                        "entries": [{"entity": item["entity"],
                                     "counterparty": item["counterparty"],
                                     "source_id": item["source_id"],
                                     "amount": str(item["amount"]),
                                     "date": item["date"]}
                                    for item in link["entries"]]})
    return {
        "balances": {key: str(consolidated.balances[key]) for key in sorted(consolidated.balances)},
        "eliminations": [_encode_elimination(item) for item in consolidated.eliminations],
        "issues": [{"kind": item.kind, "link_id": item.link_id,
                    "difference": str(item.difference), "detail": item.detail}
                   for item in consolidated.issues],
        "provenance": {"policy_currency": provenance["policy_currency"],
                       "entity_currencies": dict(provenance.get("entity_currencies", {})),
                       "matched_entries": matched,
                       "elimination_ids": list(provenance.get("elimination_ids", ())),
                       "source_ids": list(provenance.get("source_ids", ())),
                       "reversed_eliminations": list(provenance.get("reversed_eliminations", ())),
                       "replacement_eliminations": list(provenance.get("replacement_eliminations", ()))},
    }


def _decode_consolidated(raw):
    expected = {"balances", "eliminations", "issues", "provenance"}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise GroupStoreError("saved consolidation has missing or unknown fields")
    if not isinstance(raw["balances"], dict) or not isinstance(raw["issues"], list):
        raise GroupStoreError("saved consolidation is damaged")
    balances = {}
    for account, amount in raw["balances"].items():
        name = _text(account, "Consolidation account", 200, required=True)
        if name in balances:
            raise GroupStoreError("saved consolidation repeats an account")
        balances[name] = _decimal(amount, f"Consolidation balance for {name!r}")
    if not isinstance(raw["eliminations"], list):
        raise GroupStoreError("saved consolidation eliminations must be a list")
    eliminations = tuple(_decode_elimination(item) for item in raw["eliminations"])
    issues = []
    for item in raw["issues"]:
        if not isinstance(item, dict) or set(item) != {"kind", "link_id", "difference", "detail"}:
            raise GroupStoreError("saved consolidation issue is damaged")
        if item["kind"] not in ("unmatched", "amount_mismatch", "timing_difference", "entity_mismatch"):
            raise GroupStoreError("saved consolidation issue kind is unknown")
        issues.append(IcIssue(item["kind"], _text(item["link_id"], "Issue link", 128, required=True),
                              _decimal(item["difference"], "Issue difference"),
                              _text(item["detail"], "Issue detail", 300)))
    prov = raw["provenance"]
    prov_keys = {"policy_currency", "entity_currencies", "matched_entries", "elimination_ids",
                 "source_ids", "reversed_eliminations", "replacement_eliminations"}
    if not isinstance(prov, dict) or set(prov) != prov_keys:
        raise GroupStoreError("saved consolidation provenance is damaged")
    policy = _currency_code(prov["policy_currency"])
    if not isinstance(prov["entity_currencies"], dict):
        raise GroupStoreError("saved consolidation entity currencies must be a mapping")
    currencies = {}
    for entity, code in prov["entity_currencies"].items():
        currencies[_text(entity, "Entity", 128, required=True)] = _currency_code(code)
    if not isinstance(prov["matched_entries"], list):
        raise GroupStoreError("saved consolidation matched entries must be a list")
    matched = []
    for link in prov["matched_entries"]:
        if not isinstance(link, dict) or set(link) != {"link_id", "currency", "entries"}:
            raise GroupStoreError("saved consolidation matched link is damaged")
        if not isinstance(link["entries"], list) or len(link["entries"]) != 2:
            raise GroupStoreError("saved consolidation matched link needs two entries")
        entries = []
        for entry in link["entries"]:
            if not isinstance(entry, dict) or set(entry) != {"entity", "counterparty", "source_id", "amount", "date"}:
                raise GroupStoreError("saved consolidation matched entry is damaged")
            entries.append({"entity": _text(entry["entity"], "Entity", 128, required=True),
                            "counterparty": _text(entry["counterparty"], "Counterparty", 128, required=True),
                            "source_id": _text(entry["source_id"], "Source id", 128),
                            "amount": str(_decimal(entry["amount"], "Matched amount")),
                            "date": _text(entry["date"], "Entry date", 128, required=True)})
        matched.append({"link_id": _text(link["link_id"], "Link id", 128, required=True),
                        "currency": _currency_code(link["currency"]), "entries": tuple(entries)})
    def id_tuple(value, label):
        if not isinstance(value, list):
            raise GroupStoreError(f"saved consolidation {label} must be a list")
        return tuple(_text(item, label, 128, required=True) for item in value)
    provenance = {"policy_currency": policy, "entity_currencies": currencies,
                  "matched_entries": tuple(matched),
                  "elimination_ids": id_tuple(prov["elimination_ids"], "Elimination ids"),
                  "source_ids": id_tuple(prov["source_ids"], "Source ids"),
                  "reversed_eliminations": id_tuple(prov["reversed_eliminations"], "Reversed eliminations"),
                  "replacement_eliminations": id_tuple(prov["replacement_eliminations"], "Replacement eliminations")}
    return Consolidated(balances, eliminations, tuple(issues), provenance)


def add_consolidation(store, consolidation_id, consolidated):
    """Save one immutable consolidation result with its elimination and matching provenance."""
    consolidation_id = _text(consolidation_id, "Consolidation id", 128, required=True)
    if not isinstance(consolidated, Consolidated):
        raise GroupStoreError("consolidated must be a Consolidated result")
    state = _load_raw(store)
    for item in state["consolidations"]:
        if isinstance(item, dict) and item.get("consolidation_id") == consolidation_id:
            raise GroupStoreError(f"consolidation {consolidation_id!r} already exists")
    encoded = _encode_consolidated(consolidated)
    record = {"consolidation_id": consolidation_id, **encoded}
    state["consolidations"] = state["consolidations"] + [record]
    _save_raw(store, state)
    return {"consolidation_id": consolidation_id, "result": _decode_consolidated(encoded)}


def list_consolidations(store):
    rows = []
    for item in _load_raw(store)["consolidations"]:
        if not isinstance(item, dict) or set(item) != {"consolidation_id", "balances", "eliminations",
                                                       "issues", "provenance"}:
            raise GroupStoreError("saved consolidation record has missing or unknown fields")
        cid = _text(item["consolidation_id"], "Consolidation id", 128, required=True)
        result = _decode_consolidated({key: item[key] for key in
                                       ("balances", "eliminations", "issues", "provenance")})
        rows.append({"consolidation_id": cid, "result": result})
    if len({row["consolidation_id"] for row in rows}) != len(rows):
        raise GroupStoreError("saved consolidations contain a duplicate id")
    return tuple(rows)
