"""Durable HOA, nonprofit-fund and governmental-fund books posted to the ledger.

The domain rules stay in :mod:`aera.hoa`, :mod:`aera.funds` and
:mod:`aera.government`.  This module adds what those in-memory books lack:

* company scope and an integrity-hashed, revision-checked SQLite store;
* dated source events that are replayed through the domain rules on open, so a
  reopened book enforces exactly the same invariants as the original;
* a native account map validated against the company's account types;
* retry-stable journal posting through ``CompanyService.post`` (the common
  validation and native publication boundary), with the validated command and
  native receipt kept against the source event;
* a tie-out that reads native transactions back and reconciles the sub-ledger
  (owner balances, reserves, restricted funds, donors, fund activity and
  government-wide conversions) to the matched journals.
"""
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from uuid import NAMESPACE_URL, UUID, uuid5
import hashlib
import json
import sqlite3

from .funds import FundBook, FundError
from .government import GovernmentBook, GovernmentError
from .hoa import HoaBook, HoaError
from .models import PostingCommand, SplitInput

SCHEMA_VERSION = 1
DEBIT_NORMAL = frozenset({"ASSET", "BANK", "CASH", "RECEIVABLE", "EXPENSE"})
CREDIT_NORMAL = frozenset({"LIABILITY", "PAYABLE", "CREDIT", "EQUITY", "INCOME"})


class EntityLedgerError(ValueError):
    pass


class EntityLedgerPostingRecoveryRequired(RuntimeError):
    """The journal was published but its receipt could not be saved with the book.

    Posting the same source event again returns the published receipt and saves it.
    """

    def __init__(self, receipt):
        self.receipt = receipt
        super().__init__("Journal was posted but the book receipt was not saved; "
                         "post the same source event again to recover it.")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise EntityLedgerError(f"{label} is required.")
    return value.strip()


def _company_id(value):
    try:
        identity = UUID(value)
    except (TypeError, ValueError, AttributeError) as error:
        raise EntityLedgerError("Company identity is invalid.") from error
    if not identity.int:
        raise EntityLedgerError("Company identity is invalid.")
    return str(identity)


def _day(value, label="Event date"):
    if type(value) is not date:
        raise EntityLedgerError(f"{label} must be a calendar date.")
    return value.isoformat()


def _decimal(value, label):
    if not isinstance(value, str):
        raise EntityLedgerError(f"{label} must be an exact decimal string.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise EntityLedgerError(f"{label} is invalid.") from error
    if not number.is_finite():
        raise EntityLedgerError(f"{label} must be finite.")
    return number


def _amount_text(value):
    if value == 0:
        value = abs(value)
    if value.as_tuple().exponent > -2:
        value = value.quantize(Decimal("0.01"))
    return format(value, "f")


def _negate(text):
    return _amount_text(-Decimal(text))


def _fraction_text(value):
    return _amount_text(Decimal(value.numerator) / Decimal(value.denominator))


def _native_value(split):
    value = split.get("value") if isinstance(split, dict) else None
    if (not isinstance(value, dict) or type(value.get("num")) is not int or
            type(value.get("denom")) is not int or value["denom"] <= 0):
        raise EntityLedgerError("Native transaction contains an invalid split value.")
    return Fraction(value["num"], value["denom"])


class SQLiteEntityBookStore:
    """Revision-checked, integrity-hashed storage for entity fund books."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS entity_book_state ("
                    "kind TEXT NOT NULL, book_id TEXT NOT NULL, company_id TEXT NOT NULL, "
                    "revision INTEGER NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL, "
                    "PRIMARY KEY(kind, book_id))")

    def load(self, kind, book_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute(
                "SELECT company_id,revision,payload,digest FROM entity_book_state "
                "WHERE kind=? AND book_id=?", (kind, book_id)).fetchone()
        if row is None:
            raise EntityLedgerError("Entity book was not found.")
        company_id, revision, payload, digest = row
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise EntityLedgerError("Stored entity book failed integrity verification.")
        try:
            value = json.loads(payload)
        except json.JSONDecodeError as error:
            raise EntityLedgerError("Stored entity book is invalid.") from error
        if (not isinstance(value, dict) or value.get("kind") != kind or
                value.get("book_id") != book_id or value.get("company_id") != company_id or
                value.get("schema") != SCHEMA_VERSION):
            raise EntityLedgerError("Stored entity book identity does not match its record.")
        return revision, value

    def save(self, kind, book_id, company_id, expected_revision, value):
        encoded = _canonical(value)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT company_id,revision FROM entity_book_state WHERE kind=? AND book_id=?",
                    (kind, book_id)).fetchone()
                if row is not None and row[0] != company_id:
                    raise EntityLedgerError("Entity book belongs to a different company.")
                actual = row[1] if row else 0
                if actual != expected_revision or (row is None and expected_revision != 0):
                    raise EntityLedgerError("Entity book changed since it was opened; reload it.")
                revision = actual + 1
                connection.execute(
                    "INSERT INTO entity_book_state VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(kind, book_id) DO UPDATE SET revision=excluded.revision,"
                    "payload=excluded.payload,digest=excluded.digest",
                    (kind, book_id, company_id, revision, encoded, digest))
        return revision


class _EntityLedgerBook:
    KIND = None
    BOOK_CLASS = None
    DOMAIN_ERRORS = ()
    READS = frozenset()
    ROLE_TYPES = {}

    def __init__(self, store, book_id, company_id, revision, payload):
        self._store = store
        self._book_id = book_id
        self._company_id = company_id
        self._revision = revision
        events = payload.get("events")
        accounts = payload.get("accounts")
        receipts = payload.get("receipts")
        if (not isinstance(events, list) or not isinstance(accounts, dict) or
                not isinstance(receipts, dict)):
            raise EntityLedgerError("Stored entity book is invalid.")
        self._events = events
        self._accounts = accounts
        self._receipts = receipts
        try:
            self._book, self._ledger_events = self._replay(events)
        except (ValueError, TypeError, KeyError) as error:
            raise EntityLedgerError("Stored entity book events no longer replay.") from error
        self._validate_accounts(accounts)
        for key, entry in receipts.items():
            command = entry.get("command") if isinstance(entry, dict) else None
            if (key not in self._ledger_events or not isinstance(command, dict) or
                    command.get("company_id") != company_id or
                    not isinstance(entry.get("native_receipt"), dict)):
                raise EntityLedgerError("Stored entity book receipt is invalid.")

    # ----- opening and persistence -------------------------------------------------
    @classmethod
    def open(cls, store, book_id, *, company_id=None, create=False):
        if not isinstance(store, SQLiteEntityBookStore):
            raise EntityLedgerError("A durable entity book store is required.")
        key = _text(book_id, "Book ID")
        if create:
            company = _company_id(company_id)
            payload = cls._empty_payload(key, company)
            revision = store.save(cls.KIND, key, company, 0, payload)
            return cls(store, key, company, revision, payload)
        revision, payload = store.load(cls.KIND, key)
        book = cls(store, key, payload["company_id"], revision, payload)
        if company_id is not None and _company_id(company_id) != book.company_id:
            raise EntityLedgerError("Entity book belongs to a different company.")
        return book

    @classmethod
    def _empty_payload(cls, book_id, company_id):
        return {"schema": SCHEMA_VERSION, "kind": cls.KIND, "book_id": book_id,
                "company_id": company_id, "events": [], "accounts": {}, "receipts": {}}

    def _payload(self, events=None, accounts=None, receipts=None):
        return {"schema": SCHEMA_VERSION, "kind": self.KIND, "book_id": self._book_id,
                "company_id": self._company_id,
                "events": self._events if events is None else events,
                "accounts": self._accounts if accounts is None else accounts,
                "receipts": self._receipts if receipts is None else receipts}

    def _save(self, *, events=None, accounts=None, receipts=None):
        payload = json.loads(_canonical(self._payload(events, accounts, receipts)))
        revision = self._store.save(self.KIND, self._book_id, self._company_id,
                                    self._revision, payload)
        self._revision = revision
        self._events = payload["events"]
        self._accounts = payload["accounts"]
        self._receipts = payload["receipts"]

    def reload(self):
        revision, payload = self._store.load(self.KIND, self._book_id)
        fresh = type(self)(self._store, self._book_id, self._company_id, revision, payload)
        self.__dict__.update(fresh.__dict__)
        return self

    def _replay(self, events):
        book = self.BOOK_CLASS()
        ledger_events = {}
        for index, event in enumerate(events):
            if (not isinstance(event, dict) or set(event) != {"method", "args", "on"} or
                    event["method"] not in self.MUTATIONS or not isinstance(event["args"], dict)):
                raise EntityLedgerError("Entity book event is invalid.")
            if event["on"] is not None:
                date.fromisoformat(event["on"])
            result = getattr(book, event["method"])(**event["args"])
            key = self._event_key(event, result)
            if key is not None:
                if key in ledger_events:
                    raise EntityLedgerError("Entity book source event was repeated.")
                ledger_events[key] = MappingProxyType({
                    "source_id": key, "sequence": index, "method": event["method"],
                    "on": event["on"], "args": MappingProxyType(dict(event["args"])),
                    "result": MappingProxyType(dict(result))})
        return book, ledger_events

    def _mutate(self, new_events):
        events = list(self._events) + new_events
        try:
            book, ledger_events = self._replay(json.loads(_canonical(events)))
        except (*self.DOMAIN_ERRORS, TypeError) as error:
            raise EntityLedgerError(str(error)) from error
        self._save(events=events)
        self._book, self._ledger_events = book, ledger_events
        keys = [key for key, item in ledger_events.items()
                if item["sequence"] >= len(events) - len(new_events)]
        return tuple(ledger_events[key] for key in keys)

    def _event_on(self, source_id):
        event = self._ledger_events.get(source_id)
        if event is None:
            raise EntityLedgerError("Source event was not found.")
        return event["on"]

    @staticmethod
    def _not_before(on, earlier, label):
        if on < earlier:
            raise EntityLedgerError(f"{label} cannot be dated before the event it follows.")

    # ----- read surface --------------------------------------------------------------
    def __getattr__(self, name):
        if name in type(self).READS and "_book" in self.__dict__:
            return getattr(self.__dict__["_book"], name)
        raise AttributeError(name)

    @property
    def book_id(self):
        return self._book_id

    @property
    def company_id(self):
        return self._company_id

    @property
    def revision(self):
        return self._revision

    @property
    def is_durable(self):
        return True

    @property
    def accounts(self):
        return MappingProxyType(json.loads(_canonical(self._accounts)))

    @property
    def ledger_events(self):
        return tuple(self._ledger_events[key] for key in sorted(
            self._ledger_events, key=lambda item: self._ledger_events[item]["sequence"]))

    @property
    def unposted_source_ids(self):
        return tuple(item["source_id"] for item in self.ledger_events
                     if item["source_id"] not in self._receipts)

    def ledger_receipt(self, source_id):
        entry = self._receipts.get(source_id)
        return None if entry is None else MappingProxyType(json.loads(_canonical(entry)))

    # ----- account map ---------------------------------------------------------------
    def configure_accounts(self, accounts):
        if not isinstance(accounts, dict):
            raise EntityLedgerError("Account map must be a mapping.")
        normalized = json.loads(_canonical(accounts))
        self._validate_accounts(normalized)
        if self._receipts:
            self._assert_extends(self._accounts, normalized, "accounts")
        self._save(accounts=normalized)
        return self.accounts

    def _assert_extends(self, old, new, path):
        for key, value in old.items():
            if key not in new:
                raise EntityLedgerError(f"Posted account mapping {path}.{key} cannot be removed.")
            if isinstance(value, dict):
                self._assert_extends(value, new[key], f"{path}.{key}")
            elif new[key] != value:
                raise EntityLedgerError(f"Posted account mapping {path}.{key} cannot change.")

    def _validate_accounts(self, accounts):
        unknown = set(accounts) - set(self.ROLE_TYPES)
        if unknown:
            raise EntityLedgerError(f"Unknown account roles: {', '.join(sorted(unknown))}.")
        for role, account_id in accounts.items():
            _text(account_id, f"Account for {role}")

    def _role_account(self, role, account_types):
        account_id = self._accounts.get(role)
        if account_id is None:
            raise EntityLedgerError(f"No native account is mapped for {role}.")
        allowed = self.ROLE_TYPES[role]
        if account_types.get(account_id) not in allowed:
            raise EntityLedgerError(f"The {role} account must be a native "
                                    f"{' or '.join(sorted(allowed)).lower()} account.")
        return account_id

    # ----- ledger receipts -----------------------------------------------------------
    def _record_receipt(self, source_id, command, receipt, request_hash):
        if source_id in self._receipts:
            if self._receipts[source_id]["command"] != command:
                raise EntityLedgerError("Source event already has a different ledger receipt.")
            return
        receipts = dict(self._receipts)
        receipts[source_id] = {
            "command": command,
            "native_receipt": {"command_id": receipt.command_id,
                               "generation": receipt.generation,
                               "payload_hash": receipt.payload_hash,
                               "native_transaction_id": receipt.native_transaction_id,
                               "request_hash": request_hash}}
        self._save(receipts=receipts)

    # Subclasses provide MUTATIONS, _event_key, _journal and _tie_out.
    MUTATIONS = frozenset()


class DurableHoaBook(_EntityLedgerBook):
    """HOA assessments, owner payments, reversals and reserve transfers."""

    KIND = "hoa"
    BOOK_CLASS = HoaBook
    DOMAIN_ERRORS = (HoaError,)
    MUTATIONS = frozenset({"add_owner", "assess", "record_payment", "reverse_payment",
                           "transfer_to_reserve"})
    READS = frozenset({"owners", "assessments", "payments", "payment_reversals",
                       "reserve_transfers", "owner_balances", "reserve_summary"})
    ROLE_TYPES = {
        "operating_cash": frozenset({"BANK", "CASH"}),
        "reserve_cash": frozenset({"BANK", "CASH"}),
        "receivable": frozenset({"RECEIVABLE", "ASSET"}),
        "assessment_income": frozenset({"INCOME"}),
        "operating_fund_balance": frozenset({"EQUITY"}),
        "reserve_fund_balance": frozenset({"EQUITY"}),
    }

    def _validate_accounts(self, accounts):
        super()._validate_accounts(accounts)
        if ("operating_fund_balance" in accounts) != ("reserve_fund_balance" in accounts):
            raise EntityLedgerError("Map both operating and reserve fund balances, or neither.")

    @staticmethod
    def _event_key(event, result):
        method = event["method"]
        if method == "add_owner":
            return None
        if method == "reverse_payment":
            return result["reversal_source_id"]
        return result["source_id"]

    def add_owner(self, owner_id, unit):
        self._mutate([{"method": "add_owner", "args": {"owner_id": owner_id, "unit": unit},
                       "on": None}])
        return next(item for item in self._book.owners if item["owner_id"] == owner_id.strip())

    def assess(self, assessment_id, owner_id, amount, source_id, *, on):
        return self._mutate([{"method": "assess", "on": _day(on), "args": {
            "assessment_id": assessment_id, "owner_id": owner_id, "amount": amount,
            "source_id": source_id}}])[0]["result"]

    def _payment_event(self, assessment_id, amount, source_id, on):
        day = _day(on)
        key = assessment_id.strip() if isinstance(assessment_id, str) else assessment_id
        assessment = next((item for item in self._book.assessments
                           if item["assessment_id"] == key), None)
        if assessment is not None:
            self._not_before(day, self._event_on(assessment["source_id"]), "A payment")
        return {"method": "record_payment", "on": day, "args": {
            "assessment_id": assessment_id, "amount": amount, "source_id": source_id}}

    def record_payment(self, assessment_id, amount, source_id, *, on):
        return self._mutate([self._payment_event(assessment_id, amount, source_id, on)])[0]["result"]

    def record_payment_batch(self, payments, *, on):
        if not isinstance(payments, (tuple, list)) or not payments:
            raise EntityLedgerError("A nonempty payment batch is required.")
        events = []
        for values in payments:
            if not isinstance(values, dict) or set(values) != {"assessment_id", "amount", "source_id"}:
                raise EntityLedgerError("HOA payment batch fields are invalid.")
            events.append(self._payment_event(values["assessment_id"], values["amount"],
                                              values["source_id"], on))
        return tuple(item["result"] for item in self._mutate(events))

    def reverse_payment(self, source_id, reversal_source_id, *, on):
        day = _day(on)
        key = source_id.strip() if isinstance(source_id, str) else source_id
        if key in self._ledger_events:
            self._not_before(day, self._event_on(key), "A payment reversal")
        return self._mutate([{"method": "reverse_payment", "on": day, "args": {
            "source_id": source_id, "reversal_source_id": reversal_source_id}}])[0]["result"]

    def transfer_to_reserve(self, transfer_id, amount, source_id, *, on):
        return self._mutate([{"method": "transfer_to_reserve", "on": _day(on), "args": {
            "transfer_id": transfer_id, "amount": amount, "source_id": source_id}}])[0]["result"]

    def _journal(self, event, account_types):
        method, result = event["method"], event["result"]
        if method == "assess":
            receivable = self._role_account("receivable", account_types)
            income = self._role_account("assessment_income", account_types)
            memo = f"HOA assessment {result['assessment_id']} owner {result['owner_id']}"
            return (f"HOA assessment: {result['assessment_id']}", None,
                    ((receivable, result["amount"], memo), (income, _negate(result["amount"]), memo)))
        if method == "record_payment":
            cash = self._role_account("operating_cash", account_types)
            receivable = self._role_account("receivable", account_types)
            assessment = next(item for item in self._book.assessments
                              if item["assessment_id"] == result["assessment_id"])
            memo = f"HOA payment on {result['assessment_id']} owner {result['owner_id']}"
            return (f"HOA owner payment: {result['source_id']}", assessment["source_id"],
                    ((cash, result["amount"], memo), (receivable, _negate(result["amount"]), memo)))
        if method == "reverse_payment":
            cash = self._role_account("operating_cash", account_types)
            receivable = self._role_account("receivable", account_types)
            memo = f"HOA payment reversal {result['source_id']} owner {result['owner_id']}"
            return (f"HOA owner payment reversal: {result['reversal_source_id']}",
                    result["source_id"],
                    ((receivable, result["amount"], memo), (cash, _negate(result["amount"]), memo)))
        operating = self._role_account("operating_cash", account_types)
        reserve = self._role_account("reserve_cash", account_types)
        memo = f"HOA reserve transfer {result['transfer_id']}"
        lines = [(reserve, result["amount"], memo), (operating, _negate(result["amount"]), memo)]
        if "operating_fund_balance" in self._accounts:
            lines.append((self._role_account("operating_fund_balance", account_types),
                          result["amount"], memo))
            lines.append((self._role_account("reserve_fund_balance", account_types),
                          _negate(result["amount"]), memo))
        return f"HOA reserve transfer: {result['transfer_id']}", None, tuple(lines)

    def _tie_out(self, matched, native_totals, account_types):
        receivable = self._accounts.get("receivable")
        reserve = self._accounts.get("reserve_cash")
        owner_ledger = {item["owner_id"]: Fraction(0) for item in self._book.owners}
        reserve_ledger = Fraction(0)
        for event, transaction in matched:
            for split in transaction["splits"]:
                if split.get("account_id") == receivable and event["method"] != "transfer_to_reserve":
                    owner_ledger[event["result"]["owner_id"]] += _native_value(split)
                if split.get("account_id") == reserve and event["method"] == "transfer_to_reserve":
                    reserve_ledger += _native_value(split)
        owners = []
        for owner_id, row in self._book.owner_balances().items():
            book_value = Fraction(Decimal(row["balance"]))
            owners.append(MappingProxyType({
                "owner_id": owner_id, "book_balance": row["balance"],
                "ledger_balance": _fraction_text(owner_ledger[owner_id]),
                "matched": book_value == owner_ledger[owner_id],
                "source_ids": row["source_ids"]}))
        summary = self._book.reserve_summary()
        reserve_book = Fraction(Decimal(summary["reserve_balance"]))
        owner_total = sum((Fraction(Decimal(item["book_balance"])) for item in owners), Fraction(0))
        controls = []
        for role, book_value in (("receivable", owner_total), ("reserve_cash", reserve_book)):
            account_id = self._accounts.get(role)
            if account_id is None:
                continue
            native_value = native_totals.get(account_id, Fraction(0))
            controls.append(MappingProxyType({
                "role": role, "account_id": account_id,
                "book_balance": _fraction_text(book_value),
                "native_account_balance": _fraction_text(native_value),
                "other_activity": _fraction_text(native_value - book_value),
                "tied": native_value == book_value}))
        sections = {
            "owners": tuple(owners),
            "reserve": MappingProxyType({
                "book_balance": summary["reserve_balance"],
                "ledger_balance": _fraction_text(reserve_ledger),
                "matched": reserve_book == reserve_ledger,
                "source_ids": summary["source_ids"]}),
            "control_accounts": tuple(controls)}
        balanced = all(item["matched"] for item in owners) and reserve_book == reserve_ledger
        return sections, balanced


class DurableFundBook(_EntityLedgerBook):
    """Nonprofit donations into restricted and unrestricted funds, releases and reversals."""

    KIND = "nonprofit_funds"
    BOOK_CLASS = FundBook
    DOMAIN_ERRORS = (FundError,)
    MUTATIONS = frozenset({"add_fund", "record_donation", "release", "reverse_release"})
    READS = frozenset({"funds", "donations", "releases", "release_reversals",
                       "donor_summary", "fund_summary"})
    ROLE_TYPES = {
        "cash": frozenset({"BANK", "CASH"}),
        "contributions_with_restrictions": frozenset({"INCOME"}),
        "contributions_without_restrictions": frozenset({"INCOME"}),
        "released_with_restrictions": frozenset({"INCOME", "EQUITY"}),
        "released_without_restrictions": frozenset({"INCOME", "EQUITY"}),
    }

    @staticmethod
    def _event_key(event, result):
        method = event["method"]
        if method == "add_fund":
            return None
        if method == "reverse_release":
            return result["reversal_source_id"]
        return result["source_id"]

    def add_fund(self, fund_id, name, restriction):
        self._mutate([{"method": "add_fund", "on": None, "args": {
            "fund_id": fund_id, "name": name, "restriction": restriction}}])
        return next(item for item in self._book.funds if item["fund_id"] == fund_id.strip())

    def record_donation(self, donation_id, fund_id, donor_id, amount, source_id, *, on):
        return self._mutate([{"method": "record_donation", "on": _day(on), "args": {
            "donation_id": donation_id, "fund_id": fund_id, "donor_id": donor_id,
            "amount": amount, "source_id": source_id}}])[0]["result"]

    def _release_event(self, donation_id, amount, purpose, source_id, on):
        day = _day(on)
        key = donation_id.strip() if isinstance(donation_id, str) else donation_id
        donation = next((item for item in self._book.donations if item["donation_id"] == key), None)
        if donation is not None:
            fund = next(item for item in self._book.funds if item["fund_id"] == donation["fund_id"])
            if fund["restriction"] != "restricted":
                raise EntityLedgerError("Only gifts in a restricted fund can be released from restriction.")
            self._not_before(day, self._event_on(donation["source_id"]), "A release")
        return {"method": "release", "on": day, "args": {
            "donation_id": donation_id, "amount": amount, "purpose": purpose,
            "source_id": source_id}}

    def release(self, donation_id, amount, purpose, source_id, *, on):
        return self._mutate([self._release_event(donation_id, amount, purpose, source_id, on)])[0]["result"]

    def release_batch(self, releases, *, on):
        if not isinstance(releases, (tuple, list)) or not releases:
            raise EntityLedgerError("A nonempty release batch is required.")
        events = []
        for values in releases:
            if (not isinstance(values, dict) or
                    set(values) != {"donation_id", "amount", "purpose", "source_id"}):
                raise EntityLedgerError("Fund release batch fields are invalid.")
            events.append(self._release_event(values["donation_id"], values["amount"],
                                              values["purpose"], values["source_id"], on))
        return tuple(item["result"] for item in self._mutate(events))

    def reverse_release(self, source_id, reversal_source_id, *, on):
        day = _day(on)
        key = source_id.strip() if isinstance(source_id, str) else source_id
        if key in self._ledger_events:
            self._not_before(day, self._event_on(key), "A release reversal")
        return self._mutate([{"method": "reverse_release", "on": day, "args": {
            "source_id": source_id, "reversal_source_id": reversal_source_id}}])[0]["result"]

    def _fund(self, fund_id):
        return next(item for item in self._book.funds if item["fund_id"] == fund_id)

    def _journal(self, event, account_types):
        method, result = event["method"], event["result"]
        if method == "record_donation":
            restricted = self._fund(result["fund_id"])["restriction"] == "restricted"
            revenue = self._role_account("contributions_with_restrictions" if restricted
                                         else "contributions_without_restrictions", account_types)
            cash = self._role_account("cash", account_types)
            memo = f"Gift {result['donation_id']} fund {result['fund_id']} donor {result['donor_id']}"
            return (f"Contribution: {result['donation_id']}", None,
                    ((cash, result["amount"], memo), (revenue, _negate(result["amount"]), memo)))
        with_account = self._role_account("released_with_restrictions", account_types)
        without_account = self._role_account("released_without_restrictions", account_types)
        if method == "release":
            donation = next(item for item in self._book.donations
                            if item["donation_id"] == result["donation_id"])
            memo = f"Release of {result['donation_id']} fund {result['fund_id']}: {result['purpose']}"
            return (f"Net assets released from restriction: {result['source_id']}",
                    donation["source_id"],
                    ((with_account, result["amount"], memo),
                     (without_account, _negate(result["amount"]), memo)))
        memo = f"Reversal of release {result['source_id']} fund {result['fund_id']}"
        return (f"Release from restriction reversed: {result['reversal_source_id']}",
                result["source_id"],
                ((without_account, result["amount"], memo),
                 (with_account, _negate(result["amount"]), memo)))

    def _tie_out(self, matched, native_totals, account_types):
        accounts = self._accounts
        revenue_roles = {accounts.get("contributions_with_restrictions"),
                         accounts.get("contributions_without_restrictions")} - {None}
        released_with = accounts.get("released_with_restrictions")
        donations = {item["donation_id"]: item for item in self._book.donations}
        donated = {key: Fraction(0) for key in donations}
        released = {key: Fraction(0) for key in donations}
        for event, transaction in matched:
            donation_id = event["result"]["donation_id"]
            for split in transaction["splits"]:
                account_id = split.get("account_id")
                if event["method"] == "record_donation" and account_id in revenue_roles:
                    donated[donation_id] -= _native_value(split)
                elif event["method"] != "record_donation" and account_id == released_with:
                    released[donation_id] += _native_value(split)
        funds, donors = [], []
        for fund_id, row in self._book.fund_summary().items():
            keys = [key for key, item in donations.items() if item["fund_id"] == fund_id]
            ledger_donated = sum((donated[key] for key in keys), Fraction(0))
            ledger_remaining = ledger_donated - sum((released[key] for key in keys), Fraction(0))
            if row["restriction"] == "unrestricted":
                ledger_remaining = ledger_donated
                book_remaining = Fraction(Decimal(row["donated"]))
            else:
                book_remaining = Fraction(Decimal(row["remaining"]))
            book_donated = Fraction(Decimal(row["donated"]))
            funds.append(MappingProxyType({
                "fund_id": fund_id, "restriction": row["restriction"],
                "book_donated": row["donated"], "ledger_donated": _fraction_text(ledger_donated),
                "book_restricted_remaining": row["remaining"] if row["restriction"] == "restricted" else "0",
                "ledger_restricted_remaining": (_fraction_text(ledger_remaining)
                                                if row["restriction"] == "restricted" else "0"),
                "matched": book_donated == ledger_donated and book_remaining == ledger_remaining,
                "source_ids": row["source_ids"]}))
        for donor_id, row in self._book.donor_summary().items():
            keys = [key for key, item in donations.items() if item["donor_id"] == donor_id]
            ledger_donated = sum((donated[key] for key in keys), Fraction(0))
            ledger_released = sum((released[key] for key in keys), Fraction(0))
            donors.append(MappingProxyType({
                "donor_id": donor_id, "book_donated": row["donated"],
                "ledger_donated": _fraction_text(ledger_donated),
                "book_released": row["released"], "ledger_released": _fraction_text(ledger_released),
                "matched": (Fraction(Decimal(row["donated"])) == ledger_donated and
                            Fraction(Decimal(row["released"])) == ledger_released),
                "source_ids": row["source_ids"]}))
        restricted_book = sum((Fraction(Decimal(item["book_restricted_remaining"])) for item in funds),
                              Fraction(0))
        restricted_ledger = sum((Fraction(Decimal(item["ledger_restricted_remaining"])) for item in funds),
                                Fraction(0))
        sections = {"funds": tuple(funds), "donors": tuple(donors),
                    "net_assets_with_restrictions": MappingProxyType({
                        "book": _fraction_text(restricted_book),
                        "ledger": _fraction_text(restricted_ledger),
                        "matched": restricted_book == restricted_ledger})}
        balanced = (all(item["matched"] for item in funds) and
                    all(item["matched"] for item in donors) and restricted_book == restricted_ledger)
        return sections, balanced


class DurableGovernmentBook(_EntityLedgerBook):
    """Governmental, proprietary and fiduciary fund activity and government-wide conversions.

    Account map: ``{"funds": {fund_id: cash account}, "activities": {label: account}}``.
    An activity amount is in the mapped account's normal balance: positive debits an
    asset or expenditure account and credits a revenue, liability or fund-balance
    account. The offset posts to the fund's own cash account.
    """

    KIND = "government_funds"
    BOOK_CLASS = GovernmentBook
    DOMAIN_ERRORS = (GovernmentError,)
    MUTATIONS = frozenset({"add_fund", "record_activity", "reconcile_government_wide"})
    READS = frozenset({"funds", "activities", "reconciliation_history"})
    ROLE_TYPES = {"funds": None, "activities": None}
    FUND_CASH_TYPES = frozenset({"BANK", "CASH", "ASSET"})

    def _validate_accounts(self, accounts):
        unknown = set(accounts) - {"funds", "activities"}
        if unknown:
            raise EntityLedgerError(f"Unknown account roles: {', '.join(sorted(unknown))}.")
        for group in ("funds", "activities"):
            mapping = accounts.get(group, {})
            if not isinstance(mapping, dict):
                raise EntityLedgerError(f"The {group} account map must be a mapping.")
            for key, account_id in mapping.items():
                _text(key, f"{group} key")
                _text(account_id, f"Account for {group} {key}")

    @staticmethod
    def _event_key(event, result):
        if event["method"] == "record_activity":
            return result["source_id"]
        return None

    def add_fund(self, fund_id, name, fund_type):
        self._mutate([{"method": "add_fund", "on": None, "args": {
            "fund_id": fund_id, "name": name, "fund_type": fund_type}}])
        return next(item for item in self._book.funds if item["fund_id"] == fund_id.strip())

    def _activity_event(self, activity_id, fund_id, account, amount, source_id, on):
        if _decimal(amount, "Activity amount") == 0:
            raise EntityLedgerError("A ledger activity must have a nonzero amount.")
        return {"method": "record_activity", "on": _day(on), "args": {
            "activity_id": activity_id, "fund_id": fund_id, "account": account,
            "amount": amount, "source_id": source_id}}

    def record_activity(self, activity_id, fund_id, account, amount, source_id, *, on):
        return self._mutate([self._activity_event(activity_id, fund_id, account, amount,
                                                  source_id, on)])[0]["result"]

    def record_activity_batch(self, activities, *, on):
        if not isinstance(activities, (tuple, list)) or not activities:
            raise EntityLedgerError("A nonempty activity batch is required.")
        events = []
        for values in activities:
            if (not isinstance(values, dict) or
                    set(values) != {"activity_id", "fund_id", "account", "amount", "source_id"}):
                raise EntityLedgerError("Government activity batch fields are invalid.")
            events.append(self._activity_event(values["activity_id"], values["fund_id"],
                                               values["account"], values["amount"],
                                               values["source_id"], on))
        return tuple(item["result"] for item in self._mutate(events))

    def reconcile_government_wide(self, fund_id, government_wide_accounts, conversion_source_id, *, on):
        self._mutate([{"method": "reconcile_government_wide", "on": _day(on), "args": {
            "fund_id": fund_id, "government_wide_accounts": government_wide_accounts,
            "conversion_source_id": conversion_source_id}}])
        return self._book.reconciliation_history[-1]

    def _journal(self, event, account_types):
        result = event["result"]
        fund_cash = self._accounts.get("funds", {}).get(result["fund_id"])
        target = self._accounts.get("activities", {}).get(result["account"])
        if fund_cash is None:
            raise EntityLedgerError(f"No native cash account is mapped for fund {result['fund_id']}.")
        if target is None:
            raise EntityLedgerError(f"No native account is mapped for activity {result['account']}.")
        if account_types.get(fund_cash) not in self.FUND_CASH_TYPES:
            raise EntityLedgerError("A fund cash account must be a native bank, cash or asset account.")
        target_type = account_types.get(target)
        if target_type not in DEBIT_NORMAL | CREDIT_NORMAL:
            raise EntityLedgerError(f"Activity {result['account']} must map to a postable native account.")
        if target == fund_cash:
            raise EntityLedgerError("An activity account cannot be its fund's cash account.")
        value = Decimal(result["amount"])
        if target_type in CREDIT_NORMAL:
            value = -value
        memo = f"Fund {result['fund_id']} {result['account']} activity {result['activity_id']}"
        return (f"Fund activity: {result['fund_id']} / {result['activity_id']}", None,
                ((target, _amount_text(value), memo), (fund_cash, _amount_text(-value), memo)))

    def _tie_out(self, matched, native_totals, account_types):
        activity_accounts = self._accounts.get("activities", {})
        fund_cash_accounts = self._accounts.get("funds", {})
        ledger, ledger_cash, ledger_by_source = {}, {}, {}
        for event, transaction in matched:
            result = event["result"]
            target = activity_accounts.get(result["account"])
            cash = fund_cash_accounts.get(result["fund_id"])
            for split in transaction["splits"]:
                value = _native_value(split)
                if split.get("account_id") == target:
                    sign = -1 if account_types.get(target) in CREDIT_NORMAL else 1
                    key = (result["fund_id"], result["account"])
                    ledger[key] = ledger.get(key, Fraction(0)) + sign * value
                    ledger_by_source[result["source_id"]] = (
                        ledger_by_source.get(result["source_id"], Fraction(0)) + sign * value)
                elif split.get("account_id") == cash:
                    ledger_cash[result["fund_id"]] = ledger_cash.get(result["fund_id"], Fraction(0)) + value
        book_totals = {}
        sources = {}
        for activity in self._book.activities:
            key = (activity["fund_id"], activity["account"])
            book_totals[key] = book_totals.get(key, Fraction(0)) + Fraction(Decimal(activity["amount"]))
            sources.setdefault(key, []).append(activity["source_id"])
        rows = []
        for key in sorted(set(book_totals) | set(ledger)):
            book_value, ledger_value = book_totals.get(key, Fraction(0)), ledger.get(key, Fraction(0))
            rows.append(MappingProxyType({
                "fund_id": key[0], "account": key[1], "book_total": _fraction_text(book_value),
                "ledger_total": _fraction_text(ledger_value), "matched": book_value == ledger_value,
                "source_ids": tuple(sources.get(key, ()))}))
        funds = []
        for fund in self._book.funds:
            funds.append(MappingProxyType({
                "fund_id": fund["fund_id"], "fund_type": fund["fund_type"], "basis": fund["basis"],
                "ledger_cash_change": _fraction_text(ledger_cash.get(fund["fund_id"], Fraction(0)))}))
        conversions = []
        reconcile_events = [event for event in self._events
                            if event["method"] == "reconcile_government_wide"]
        for history, event in zip(self._book.reconciliation_history, reconcile_events):
            fund_id = history["fund_id"]
            converted = {account.strip(): Fraction(Decimal(amount)) for account, amount in
                         event["args"]["government_wide_accounts"].items()}
            covered = set(history["source_ids"][:-1])
            covered_ledger = {}
            all_posted = True
            for activity in self._book.activities:
                if activity["source_id"] not in covered:
                    continue
                if activity["source_id"] not in ledger_by_source:
                    all_posted = False
                    continue
                account = activity["account"]
                covered_ledger[account] = (covered_ledger.get(account, Fraction(0)) +
                                           ledger_by_source[activity["source_id"]])
            later = [activity["source_id"] for activity in self._book.activities
                     if activity["fund_id"] == fund_id and activity["source_id"] not in covered]
            conversions.append(MappingProxyType({
                "fund_id": fund_id, "basis": history["basis"],
                "conversion_source_id": history["source_ids"][-1],
                "converted_accounts": MappingProxyType({key: _fraction_text(value)
                                                        for key, value in sorted(converted.items())}),
                "ledger_matches_conversion": all_posted and covered_ledger == converted,
                "activity_after_conversion": tuple(later)}))
        balanced = (all(item["matched"] for item in rows) and
                    all(item["ledger_matches_conversion"] for item in conversions))
        return {"activities": tuple(rows), "funds": tuple(funds),
                "government_wide": tuple(conversions)}, balanced


class EntityLedgerService:
    """Post entity fund book events and tie them out through one CompanyService."""

    def __init__(self, company_service):
        self.company_service = company_service

    def _context(self, path, book, encryption_password, permissions):
        if not isinstance(book, _EntityLedgerBook):
            raise EntityLedgerError("A durable HOA, nonprofit or government fund book is required.")
        snapshot, native = self.company_service.inspect(
            path, encryption_password=encryption_password, permissions=permissions)
        if book.company_id != snapshot.metadata["company_id"]:
            raise EntityLedgerError("Entity book belongs to a different company.")
        account_types = {account.account_id: account.account_type for account in native.book.accounts}
        return snapshot, native, account_types

    def prepare_journal(self, path, book, source_id, *, encryption_password=None, permissions=None):
        """Build the exact command a source event would post, without posting it."""
        from .validation import validate_posting
        snapshot, native, account_types = self._context(path, book, encryption_password, permissions)
        command, depends_on = self._command(book, source_id, snapshot, account_types)
        validated = validate_posting(command, native.book)
        return MappingProxyType({"command": command, "request_hash": validated.request_hash,
                                 "depends_on": depends_on,
                                 "already_posted": book.ledger_receipt(source_id.strip()) is not None})

    def _command(self, book, source_id, snapshot, account_types):
        key = _text(source_id, "Source ID")
        event = book._ledger_events.get(key)
        if event is None:
            raise EntityLedgerError("Source event was not found in the entity book.")
        description, depends_on, lines = book._journal(event, account_types)
        company_id = snapshot.metadata["company_id"]
        command = PostingCommand(
            str(uuid5(NAMESPACE_URL, f"aera:entity-ledger:{company_id}:{book.KIND}:{book.book_id}:{key}")),
            company_id, event["on"], snapshot.metadata["currency"], description,
            tuple(SplitInput(account_id, value, memo) for account_id, value, memo in lines))
        return command, depends_on

    def post_event(self, path, book, source_id, *, expected_generation, actor, approved=False,
                   encryption_password=None, permissions=None):
        """Post one source event's journal; posting the same event again is a safe retry."""
        from .company import _post_authority
        from .storage import Receipt
        from .validation import validate_posting
        _post_authority(approved, actor, expected_generation)
        snapshot, native, account_types = self._context(path, book, encryption_password, permissions)
        command, depends_on = self._command(book, source_id, snapshot, account_types)
        validated = validate_posting(command, native.book)
        command_dict = validated.as_dict()
        key = source_id.strip()
        saved = book.ledger_receipt(key)
        if saved is not None:
            if dict(saved["command"]) != command_dict:
                raise EntityLedgerError("Source event already posted with a different journal.")
            native_receipt = saved["native_receipt"]
            return Receipt(native_receipt["command_id"], native_receipt["generation"],
                           native_receipt["payload_hash"], native_receipt["native_transaction_id"])
        if depends_on is not None and book.ledger_receipt(depends_on) is None:
            raise EntityLedgerError(f"Post source event {depends_on} before {key}.")
        receipt = self.company_service.post(
            path, command, expected_generation=expected_generation, actor=actor,
            approved=approved, encryption_password=encryption_password, permissions=permissions)
        try:
            book._record_receipt(key, command_dict, receipt, validated.request_hash)
        except EntityLedgerError:
            # Another handle saved first: reload and keep the receipt (a no-op if it is there).
            try:
                book.reload()._record_receipt(key, command_dict, receipt, validated.request_hash)
            except Exception as error:
                raise EntityLedgerPostingRecoveryRequired(receipt) from error
        except Exception as error:
            raise EntityLedgerPostingRecoveryRequired(receipt) from error
        return receipt

    def post_pending(self, path, book, *, expected_generation, actor, approved=False,
                     encryption_password=None, permissions=None):
        """Post every unposted source event in recorded order."""
        receipts = []
        generation = expected_generation
        for key in book.unposted_source_ids:
            receipt = self.post_event(path, book, key, expected_generation=generation,
                                      actor=actor, approved=approved,
                                      encryption_password=encryption_password,
                                      permissions=permissions)
            generation = max(generation, receipt.generation)
            receipts.append(receipt)
        return tuple(receipts)

    def reconcile(self, path, book, *, encryption_password=None, permissions=None):
        """Tie the durable book to native read-back of its posted journals."""
        from .company import _native_transaction_matches_command
        snapshot, native, account_types = self._context(path, book, encryption_password, permissions)
        transactions = native.details.get("transactions")
        if not isinstance(transactions, (tuple, list)):
            raise EntityLedgerError("Native read-back has no transaction history.")
        by_id, native_totals = {}, {}
        for transaction in transactions:
            if not isinstance(transaction, dict) or not isinstance(transaction.get("id"), str):
                raise EntityLedgerError("Native transaction history contains an invalid record.")
            try:
                identity = str(UUID(transaction["id"]))
            except (TypeError, ValueError, AttributeError) as error:
                raise EntityLedgerError("Native transaction history contains an invalid identity.") from error
            by_id.setdefault(identity, []).append(transaction)
            for split in transaction.get("splits") or ():
                account_id = split.get("account_id") if isinstance(split, dict) else None
                native_totals[account_id] = native_totals.get(account_id, Fraction(0)) + _native_value(split)
        rows, matched, problems = [], [], []
        for event in book.ledger_events:
            key = event["source_id"]
            entry = book.ledger_receipt(key)
            status, transaction_id = "unposted", None
            if entry is not None:
                command, receipt = dict(entry["command"]), entry["native_receipt"]
                command["splits"] = [dict(split) for split in command["splits"]]
                request_hash = hashlib.sha256(_canonical(command).encode("utf-8")).hexdigest()
                status = "mismatched"
                try:
                    candidate = str(UUID(receipt["native_transaction_id"]))
                except (KeyError, TypeError, ValueError, AttributeError):
                    candidate = None
                found = by_id.get(candidate, ())
                if (candidate is not None and receipt.get("request_hash") == request_hash and
                        receipt.get("command_id") == command.get("command_id") and
                        command.get("company_id") == book.company_id and len(found) == 1 and
                        _native_transaction_matches_command(found[0], command)):
                    status, transaction_id = "matched", candidate
                    matched.append((event, found[0]))
            if status != "matched":
                problems.append((key, "source event is not posted" if status == "unposted"
                                 else "journal missing or does not match its receipt"))
            rows.append(MappingProxyType({"source_id": key, "method": event["method"],
                                          "on": event["on"], "status": status,
                                          "transaction_id": transaction_id}))
        sections, balanced = book._tie_out(matched, native_totals, account_types)
        report = {"company_id": book.company_id, "company_generation": snapshot.generation,
                  "book_kind": book.KIND, "book_id": book.book_id, "book_revision": book.revision,
                  "events": tuple(rows), "problems": tuple(problems),
                  "source_transaction_ids": tuple(sorted(
                      row["transaction_id"] for row in rows if row["transaction_id"])),
                  "reconciled": bool(rows) and not problems and balanced}
        report.update(sections)
        return MappingProxyType(report)
