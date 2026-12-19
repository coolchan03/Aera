"""Donor and gift records for nonprofit use: records group "nonprofit".

Gifts are saved with a fund, a restriction class and a receipt number (R-YYYY-0001, sequential
within each gift year and never reused). Gifts are records only unless post_gift is called with
a ledger service: that posts ONE balanced journal (debit the gift's deposit account, credit its
revenue account) with a deterministic command id, and marks the gift posted. No tax status or
legal claim is made. Every refusal raises NonprofitError with one short sentence and writes
nothing.
"""
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore

GROUP = "nonprofit"
RESTRICTIONS = ("unrestricted", "temporarily restricted", "permanently restricted")
METHODS = ("cash", "check", "card", "other")
_DONOR_FIELDS = ("donor_id", "name", "address", "email", "phone")
_GIFT_BASE_FIELDS = ("gift_id", "receipt_number", "donor_id", "date", "amount", "fund", "restriction", "method",
                     "note")
_GIFT_POSTING_FIELDS = ("deposit_account_id", "revenue_account_id", "posted", "command_id", "posted_on")
_GIFT_FIELDS = _GIFT_BASE_FIELDS + _GIFT_POSTING_FIELDS
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RECEIPT_PREFIX = "R"
ACTOR = "aera-nonprofit"


class NonprofitError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise NonprofitError(f"{label} must be text. Nothing was saved.")
    text = value.strip()
    if required and not text:
        raise NonprofitError(f"{label} is required. Nothing was saved.")
    if len(text) > limit:
        raise NonprofitError(f"{label} is longer than {limit} characters. Nothing was saved.")
    return text


def _email(value):
    text = _text(value, "Email", 200)
    if text and not _EMAIL.match(text):
        raise NonprofitError("Email does not look like an address. Nothing was saved.")
    return text


def _iso_date(value):
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise NonprofitError("Date must be YYYY-MM-DD. Nothing was saved.") from None


def _amount(value):
    if isinstance(value, bool):
        raise NonprofitError("Amount must be a positive money value. Nothing was saved.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise NonprofitError("Amount must be a number. Nothing was saved.") from None
    if not number.is_finite() or number <= 0:
        raise NonprofitError("Amount must be positive. Nothing was saved.")
    if number.as_tuple().exponent < -2:
        raise NonprofitError("Amount can have at most two decimal places. Nothing was saved.")
    return number.quantize(Decimal("0.01"))


def _donor_record(fields, donor_id):
    if not isinstance(fields, dict):
        raise NonprofitError("Donor fields must be a mapping. Nothing was saved.")
    return {
        "donor_id": donor_id,
        "name": _text(fields.get("name"), "Donor name", 200, required=True),
        "address": _text(fields.get("address"), "Address", 300),
        "email": _email(fields.get("email")),
        "phone": _text(fields.get("phone"), "Phone", 30),
    }


def _gift_record(fields, donor_ids, receipt_number):
    if not isinstance(fields, dict):
        raise NonprofitError("Gift fields must be a mapping. Nothing was saved.")
    donor_id = _text(fields.get("donor_id"), "Donor", 128, required=True)
    if donor_id not in donor_ids:
        raise NonprofitError("Choose a donor that exists in this company. Nothing was saved.")
    restriction = _text(fields.get("restriction"), "Restriction", 40, required=True).lower()
    if restriction not in RESTRICTIONS:
        raise NonprofitError(f"Restriction must be one of: {', '.join(RESTRICTIONS)}. Nothing was saved.")
    method = _text(fields.get("method"), "Method", 40, required=True).lower()
    if method not in METHODS:
        raise NonprofitError(f"Method must be one of: {', '.join(METHODS)}. Nothing was saved.")
    deposit = _text(fields.get("deposit_account_id"), "Deposit account", 128)
    revenue = _text(fields.get("revenue_account_id"), "Revenue account", 128)
    posted = fields.get("posted", False)
    if type(posted) is not bool:
        raise NonprofitError("Posted must be true or false. Nothing was saved.")
    command_id = _text(fields.get("command_id"), "Posting command id", 128)
    posted_on = _text(fields.get("posted_on"), "Posted date", 10)
    if posted_on:
        posted_on = _iso_date(posted_on)
    if posted and not command_id:
        raise NonprofitError("A posted gift needs its posting journal id. Nothing was saved.")
    if not posted and (command_id or posted_on):
        raise NonprofitError("A gift that is not posted cannot carry posting details. Nothing was saved.")
    return {
        "gift_id": "gift-" + uuid4().hex[:12],
        "receipt_number": receipt_number,
        "donor_id": donor_id,
        "date": _iso_date(fields.get("date")),
        "amount": f"{_amount(fields.get('amount')):.2f}",
        "fund": _text(fields.get("fund"), "Fund", 120, required=True),
        "restriction": restriction,
        "method": method,
        "note": _text(fields.get("note"), "Note", 200),
        "deposit_account_id": deposit,
        "revenue_account_id": revenue,
        "posted": posted,
        "command_id": command_id,
        "posted_on": posted_on,
    }


def _saved_gift(raw, donor_ids):
    if not isinstance(raw, dict) or set(raw) not in (set(_GIFT_BASE_FIELDS), set(_GIFT_FIELDS)):
        raise NonprofitError("A saved gift record has missing or unknown fields.")
    data = dict(raw)
    for key, default in (("deposit_account_id", ""), ("revenue_account_id", ""), ("posted", False),
                         ("command_id", ""), ("posted_on", "")):
        data.setdefault(key, default)  # gifts saved before posting existed have no posting fields
    text_keys = _GIFT_BASE_FIELDS + ("deposit_account_id", "revenue_account_id", "command_id", "posted_on")
    if any(not isinstance(data[key], str) for key in text_keys):
        raise NonprofitError("A saved gift record has a field that is not text.")
    if type(data["posted"]) is not bool:
        raise NonprofitError("A saved gift record has a damaged posting flag.")
    gift_id = _text(data["gift_id"], "Gift id", 128, required=True)
    receipt = _text(data["receipt_number"], "Receipt number", 40, required=True)
    record = _gift_record({key: data[key] for key in ("donor_id", "date", "amount", "fund", "restriction",
                                                       "method", "note", "deposit_account_id",
                                                       "revenue_account_id", "posted", "command_id",
                                                       "posted_on")}, donor_ids, receipt)
    record["gift_id"] = gift_id
    return record


def _state(store):
    raw = load_state(store).get(GROUP)
    if raw is None:
        return {"donors": [], "gifts": []}
    if not isinstance(raw, dict) or set(raw) != {"donors", "gifts"}:
        raise NonprofitError("Saved nonprofit records have an unexpected shape.")
    donors_raw, gifts_raw = raw["donors"], raw["gifts"]
    if not isinstance(donors_raw, list) or not isinstance(gifts_raw, list):
        raise NonprofitError("Saved nonprofit records have an unexpected shape.")
    donors, seen = [], set()
    for item in donors_raw:
        if not isinstance(item, dict) or set(item) != set(_DONOR_FIELDS):
            raise NonprofitError("A saved donor record has missing or unknown fields.")
        donor_id = _text(item["donor_id"], "Donor id", 128, required=True)
        if donor_id in seen:
            raise NonprofitError("Saved donors contain a duplicate donor id.")
        seen.add(donor_id)
        record = _donor_record(item, donor_id)
        donors.append(record)
    gifts, receipts = [], set()
    for item in gifts_raw:
        record = _saved_gift(item, seen)
        if record["receipt_number"] in receipts:
            raise NonprofitError("Saved gifts contain a duplicate receipt number.")
        receipts.add(record["receipt_number"])
        gifts.append(record)
    return {"donors": donors, "gifts": gifts}


def _save(store, state):
    update_group(store, GROUP, lambda: {"donors": [], "gifts": []}, lambda _old: (state, None))


def list_donors(store):
    """Saved donors in saved order."""
    return list(_state(store)["donors"])


def save_donor(store, fields, donor_id=None):
    """Create a donor, or edit the saved donor with donor_id. Returns the saved donor."""
    state = _state(store)
    if donor_id is None:
        record = _donor_record(fields, "donor-" + uuid4().hex[:12])
        state["donors"].append(record)
    else:
        index = next((i for i, d in enumerate(state["donors"]) if d["donor_id"] == donor_id), None)
        if index is None:
            raise NonprofitError("That donor does not exist. Nothing was saved.")
        record = _donor_record(fields, donor_id)
        state["donors"][index] = record
    _save(store, state)
    return record


def list_gifts(store, donor_id=None):
    """Saved gifts in saved order, optionally for one donor."""
    gifts = _state(store)["gifts"]
    if donor_id is None:
        return list(gifts)
    return [gift for gift in gifts if gift["donor_id"] == donor_id]


def _next_receipt(state, gift_date):
    year = gift_date[:4]
    prefix = f"{RECEIPT_PREFIX}-{year}-"
    highest = 0
    for gift in state["gifts"]:
        number = gift["receipt_number"]
        if number.startswith(prefix) and number[len(prefix):].isdigit():
            highest = max(highest, int(number[len(prefix):]))
    return f"{prefix}{highest + 1:04d}"


def create_gift(store, fields):
    """Save one gift and assign its receipt number for the gift year. Returns the saved gift.
    Optional deposit_account_id and revenue_account_id are saved for a later post_gift call;
    a new gift always starts unposted."""
    state = _state(store)
    donor_ids = {donor["donor_id"] for donor in state["donors"]}
    if not isinstance(fields, dict):
        raise NonprofitError("Gift fields must be a mapping. Nothing was saved.")
    gift_date = _iso_date(fields.get("date"))
    allowed = ("donor_id", "amount", "fund", "restriction", "method", "note",
               "deposit_account_id", "revenue_account_id")
    inputs = {key: fields.get(key) for key in allowed}
    inputs["date"] = gift_date
    record = _gift_record(inputs, donor_ids, _next_receipt(state, gift_date))
    state["gifts"].append(record)
    _save(store, state)
    return record


def set_gift_posting_accounts(store, gift_id, deposit_account_id, revenue_account_id):
    """Set the two posting accounts on an unposted gift. Returns the updated gift."""
    state = _state(store)
    gift = next((g for g in state["gifts"] if g["gift_id"] == gift_id), None)
    if gift is None:
        raise NonprofitError("Choose a gift that exists in this company. Nothing was saved.")
    if gift["posted"]:
        raise NonprofitError("This gift is already posted to the ledger and cannot be changed. Nothing was saved.")
    updated = _gift_record(dict(gift, deposit_account_id=deposit_account_id,
                                revenue_account_id=revenue_account_id),
                           {donor["donor_id"] for donor in state["donors"]}, gift["receipt_number"])
    updated["gift_id"] = gift["gift_id"]
    state["gifts"] = [updated if g["gift_id"] == gift_id else g for g in state["gifts"]]
    _save(store, state)
    return updated


def post_gift(store, gift_id, *, service, actor=ACTOR):
    """Post one saved gift to the ledger: debit its deposit account, credit its revenue account.

    One balanced journal is posted on the gift date with a deterministic command id:
    uuid5(NAMESPACE_URL, f"aera-nonprofit:{company_id}:{gift_id}"). A repeated call posts nothing
    more and reports already_posted. Returns {"posted": bool, "already_posted": bool,
    "command_id": str, "amount": Decimal}. The two accounts must be set on the gift first and a
    ledger service is required; refuse otherwise and save nothing.
    """
    if service is None:
        raise NonprofitError("No ledger engine is available. Nothing was posted.")
    state = _state(store)
    gift = next((g for g in state["gifts"] if g["gift_id"] == gift_id), None)
    if gift is None:
        raise NonprofitError("Choose a gift that exists in this company. Nothing was posted.")
    if not gift["deposit_account_id"]:
        raise NonprofitError("Set the deposit account on this gift before posting. Nothing was posted.")
    if not gift["revenue_account_id"]:
        raise NonprofitError("Set the revenue account on this gift before posting. Nothing was posted.")
    amount = Decimal(gift["amount"])
    if gift["posted"]:
        return {"posted": False, "already_posted": True, "command_id": gift["command_id"],
                "amount": amount}
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    command_id = str(uuid5(NAMESPACE_URL, f"aera-nonprofit:{company_id}:{gift_id}"))
    donor = next((d for d in state["donors"] if d["donor_id"] == gift["donor_id"]), None)
    donor_name = donor["name"] if donor is not None else gift["donor_id"]
    description = f"Donation: {donor_name} - {gift['fund']}"[:300]
    text_amount = format(amount, "f")
    command = PostingCommand(command_id, company_id, gift["date"], currency, description,
                             (SplitInput(gift["deposit_account_id"], text_amount),
                              SplitInput(gift["revenue_account_id"], "-" + text_amount)))
    existing = next((p for p in read_postings(store) if p["command_id"] == command_id), None)
    if existing is None:
        try:
            post_and_record(service, store.path, command, actor=actor)
        except (ValueError, PermissionError) as error:
            raise NonprofitError(f"Posting refused: {error}. Nothing was posted.") from None
    updated = _gift_record(dict(gift, posted=True, command_id=command_id, posted_on=gift["date"]),
                           {donor["donor_id"] for donor in state["donors"]}, gift["receipt_number"])
    updated["gift_id"] = gift["gift_id"]
    state["gifts"] = [updated if g["gift_id"] == gift_id else g for g in state["gifts"]]
    _save(store, state)
    return {"posted": True, "already_posted": False, "command_id": command_id, "amount": amount}


def totals_by_fund(gifts):
    """Fund name -> Decimal totals per restriction class and in total. Exact decimals."""
    out = {}
    for gift in gifts:
        fund = out.setdefault(gift["fund"], {"unrestricted": Decimal("0"),
                                              "temporarily restricted": Decimal("0"),
                                              "permanently restricted": Decimal("0"), "total": Decimal("0")})
        amount = Decimal(str(gift["amount"]))
        fund[gift["restriction"]] += amount
        fund["total"] += amount
    return out


def donor_gifts(gifts, donor_id, year=None):
    """Gifts for one donor, in saved order, optionally only in one year (int or text)."""
    wanted = None if year in (None, "") else str(year).strip()
    return [gift for gift in gifts
            if gift["donor_id"] == donor_id and (wanted is None or gift["date"][:4] == wanted)]


def year_totals(gifts, donor_id, year):
    """Exact total given by one donor in one year."""
    return sum((Decimal(str(gift["amount"])) for gift in donor_gifts(gifts, donor_id, year)), Decimal("0"))
