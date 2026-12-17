"""Explicit effective-dated sales-tax rules and exact calculations."""
from calendar import monthrange
from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import zipfile
from pathlib import Path
from types import MappingProxyType
from .provenance import content_hash


class TaxRuleError(ValueError):
    pass


def _json_value(value):
    if type(value) is date:
        return value.isoformat()
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    return value


def _record_payload(record):
    return _json_value(asdict(record))


def _durable_tax_mutation(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        outermost = self._mutation_depth == 0
        before = self._activity_payload() if outermost and self._activity_store is not None else None
        previous_revision = self._revision
        self._mutation_depth += 1
        try:
            result = method(self, *args, **kwargs)
        except Exception:
            self._mutation_depth -= 1
            if outermost and before is not None:
                self._reset_state()
                self._restore_activity_payload(before)
                self._revision = previous_revision
            raise
        self._mutation_depth -= 1
        if outermost and before is not None and self._activity_payload() != before:
            try:
                self._revision = self._activity_store.save(
                    self._book_id, self._revision, self._activity_payload())
            except Exception:
                self._reset_state()
                self._restore_activity_payload(before)
                self._revision = previous_revision
                raise
        return result
    return wrapped


class SQLiteSalesTaxActivityStore:
    """Persist signed activity history with integrity and optimistic revision checks."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS sales_tax_activity_state ("
                        "book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise TaxRuleError("Durable sales-tax activity storage could not be opened.") from error

    def load(self, book_id):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM sales_tax_activity_state WHERE book_id=?",
                    (book_id,)).fetchone()
            if row is None:
                return None
            revision, digest, payload = row
            value = json.loads(payload)
            if content_hash(value) != digest:
                raise TaxRuleError("Durable sales-tax activity snapshot failed its integrity check.")
            return revision, value
        except TaxRuleError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise TaxRuleError("Durable sales-tax activity snapshot could not be read.") from error

    def save(self, book_id, expected_revision, value):
        try:
            payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                                 sort_keys=True, separators=(",", ":"))
            digest = content_hash(value)
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM sales_tax_activity_state WHERE book_id=?",
                        (book_id,)).fetchone()
                    current = row[0] if row else 0
                    if current != expected_revision:
                        raise TaxRuleError("Sales-tax activity history changed; reload before saving.")
                    connection.execute(
                        "INSERT INTO sales_tax_activity_state VALUES(?,?,?,?) "
                        "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision, "
                        "payload_hash=excluded.payload_hash,payload=excluded.payload",
                        (book_id, current + 1, digest, payload))
            return current + 1
        except TaxRuleError:
            raise
        except (sqlite3.Error, TypeError, ValueError) as error:
            raise TaxRuleError("Durable sales-tax activity snapshot could not be saved.") from error


def _decimal(value, label):
    if not isinstance(value, str):
        raise TaxRuleError(f"{label} must be an exact decimal string.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise TaxRuleError(f"{label} is invalid.") from error
    if not result.is_finite() or result < 0:
        raise TaxRuleError(f"{label} must be nonnegative and finite.")
    return result


def _period_details(period):
    if not isinstance(period, str):
        raise TaxRuleError("Filing period must use YYYY-MM, YYYY-Qn, or YYYY format.")
    value = period.strip()
    if match := re.fullmatch(r"(\d{4})-(\d{2})", value):
        year, month = int(match.group(1)), int(match.group(2))
        try:
            return "monthly", date(year, month, 1), date(year, month, monthrange(year, month)[1])
        except ValueError as error:
            raise TaxRuleError("Filing period month is invalid.") from error
    if match := re.fullmatch(r"(\d{4})-Q([1-4])", value):
        year, quarter = int(match.group(1)), int(match.group(2))
        start_month = (quarter - 1) * 3 + 1
        month = quarter * 3
        try:
            return "quarterly", date(year, start_month, 1), date(year, month, monthrange(year, month)[1])
        except ValueError as error:
            raise TaxRuleError("Filing period year is invalid.") from error
    if match := re.fullmatch(r"(\d{4})", value):
        try:
            year = int(match.group(1))
            return "annual", date(year, 1, 1), date(year, 12, 31)
        except ValueError as error:
            raise TaxRuleError("Filing period year is invalid.") from error
    raise TaxRuleError("Filing period must use YYYY-MM, YYYY-Qn, or YYYY format.")


@dataclass(frozen=True)
class TaxRule:
    jurisdiction: str
    rule_id: str
    rate_percent: str
    effective_on: date
    source_id: str | None = None


@dataclass(frozen=True)
class TaxNexus:
    jurisdiction: str
    effective_on: date
    source_id: str


@dataclass(frozen=True)
class TaxFilingRule:
    jurisdiction: str
    frequency: str
    effective_on: date
    due_month_offset: int
    due_day: int | None
    roll_weekends: bool
    source_id: str


@dataclass(frozen=True)
class TaxCalendarClosure:
    jurisdiction: str
    closed_on: date
    source_id: str


@dataclass(frozen=True)
class SalesTaxCode:
    code_id: str
    jurisdiction: str
    tax_type: str
    taxable: bool
    effective_on: date
    source_id: str
    exemption_reason: str | None = None


@dataclass(frozen=True)
class TaxExemptionCertificate:
    certificate_id: str
    customer_id: str
    jurisdiction: str
    valid_from: date
    valid_to: date
    tax_code_ids: tuple
    reason: str
    source_id: str


@dataclass(frozen=True)
class ItemTaxCodeAssignment:
    item_id: str
    code_id: str
    effective_on: date
    source_id: str


@dataclass(frozen=True)
class TaxResult:
    taxable_amount: str
    tax: str
    jurisdiction: str
    rule_id: str
    exemption_reason: str | None
    tax_type: str = "sales"
    source_id: str | None = None
    calculated_on: date | None = None
    tax_code_id: str | None = None
    tax_code_source_id: str | None = None
    exemption_certificate_id: str | None = None
    exemption_source_id: str | None = None
    customer_id: str | None = None
    item_id: str | None = None
    assignment_source_id: str | None = None


@dataclass(frozen=True)
class TaxFiling:
    jurisdiction: str
    period: str
    liability: str
    payment: str
    filed_on: date
    source_id: str
    status: str
    corrects_source_id: str | None = None
    due_on: date | None = None
    due_source_id: str | None = None
    due_adjustment_source_ids: tuple = ()


@dataclass(frozen=True)
class TaxActivity:
    activity_id: str
    jurisdiction: str
    period: str
    tax_type: str
    taxable_amount: str
    tax: str
    exemption_reason: str | None
    marketplace: bool
    rule_id: str
    rule_source_id: str | None
    source_id: str
    tax_code_id: str | None = None
    tax_code_source_id: str | None = None
    exemption_certificate_id: str | None = None
    exemption_source_id: str | None = None
    exemption_customer_id: str | None = None
    customer_id: str | None = None
    item_id: str | None = None
    assignment_source_id: str | None = None
    location_id: str | None = None
    reverses_activity_id: str | None = None


class SalesTaxBook:
    def __init__(self, *, activity_store=None, book_id="default", create=False):
        if activity_store is not None and not isinstance(activity_store, SQLiteSalesTaxActivityStore):
            raise TaxRuleError("Sales-tax activity storage must use SQLiteSalesTaxActivityStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise TaxRuleError("Sales-tax book identity is required.")
        self._activity_store = activity_store
        self._book_id = book_id.strip()
        self._revision = 0
        self._mutation_depth = 0
        self._batching_activities = False
        self._reset_state()
        if activity_store is not None:
            saved = activity_store.load(self._book_id)
            if saved is None:
                if not create:
                    raise TaxRuleError("Durable sales-tax activity book was not found.")
                self._revision = activity_store.save(self._book_id, 0, self._activity_payload())
            else:
                self._revision, payload = saved
                self._restore_activity_payload(payload)

    def _reset_state(self):
        self._rules = {}
        self._filings = {}
        self._nexus = {}
        self._sources = set()
        self._filing_history = {}
        self._activities = {}
        self._activity_sources = set()
        self._filing_receipts = {}
        self._filing_receipt_sources = {}
        self._filing_reviews = {}
        self._filing_rules = {}
        self._calendar_closures = {}
        self._tax_codes = {}
        self._tax_certificates = {}
        self._item_tax_assignments = {}
        self._legacy_activity_ids = set()

    @classmethod
    def open(cls, store, book_id="default", *, create=False):
        return cls(activity_store=store, book_id=book_id, create=create)

    @property
    def has_durable_activity_history(self):
        return self._activity_store is not None

    @property
    def is_durable(self):
        return self._activity_store is not None

    @property
    def book_id(self):
        return self._book_id

    def _activity_payload(self):
        return {
            "schema_version": 3,
            "activities": [_record_payload(row) for row in sorted(
                self._activities.values(), key=lambda item: item.activity_id)],
            "legacy_activity_ids": sorted(self._legacy_activity_ids),
            "rules": [_record_payload(row) for row in self.rules],
            "filing_history": [{
                "jurisdiction": key[0], "period": key[1],
                "records": [_record_payload(row) for row in values]}
                for key, values in sorted(self._filing_history.items())],
            "nexus": [_record_payload(row) for row in self.nexus],
            "sources": sorted(self._sources),
            "filing_receipts": [{"receipt_id": key, "digest": value["digest"],
                                 "record": dict(value["record"])}
                                for key, value in sorted(self._filing_receipt_sources.items())],
            "filing_rules": [_record_payload(row) for row in self.filing_rules],
            "calendar_closures": [_record_payload(row) for row in self.calendar_closures],
            "tax_codes": [_record_payload(row) for row in self.tax_codes],
            "tax_certificates": [_record_payload(row) for row in self.exemption_certificates],
            "item_tax_assignments": [_record_payload(row)
                                     for row in self.item_tax_code_assignments],
            "filing_reviews": [dict(event) for sha in sorted(self._filing_reviews)
                               for event in self._filing_reviews[sha]],
        }

    def _persist_activities(self):
        # Durable writes are coordinated by _durable_tax_mutation, including batches.
        return None

    def _restore_activity_payload(self, payload):
        legacy = isinstance(payload, dict) and set(payload) == {"activities"}
        expected = {"schema_version", "activities", "legacy_activity_ids", "rules", "filing_history", "nexus",
                    "sources", "filing_receipts", "filing_rules", "calendar_closures",
                    "tax_codes", "tax_certificates", "item_tax_assignments"}
        # Version 2 snapshots predate the filing review workflow and hold no reviews.
        version_two = isinstance(payload, dict) and set(payload) == expected and payload.get("schema_version") == 2
        version_three = (isinstance(payload, dict) and set(payload) == expected | {"filing_reviews"}
                         and payload.get("schema_version") == 3)
        if not isinstance(payload, dict) or not (legacy or version_two or version_three):
            raise TaxRuleError("Durable sales-tax snapshot has an unsupported shape.")

        def decode(record_type, value, *, date_fields=(), tuple_fields=()):
            if not isinstance(value, dict) or set(value) != set(record_type.__dataclass_fields__):
                raise ValueError
            fields = dict(value)
            for field in date_fields:
                fields[field] = date.fromisoformat(fields[field]) if fields[field] is not None else None
            for field in tuple_fields:
                fields[field] = tuple(fields[field])
            return record_type(**fields)

        try:
            rules = [decode(TaxRule, value, date_fields=("effective_on",))
                     for value in payload.get("rules", ())]
            nexus = [decode(TaxNexus, value, date_fields=("effective_on",))
                     for value in payload.get("nexus", ())]
            filing_rules = [decode(TaxFilingRule, value, date_fields=("effective_on",))
                            for value in payload.get("filing_rules", ())]
            closures = [decode(TaxCalendarClosure, value, date_fields=("closed_on",))
                        for value in payload.get("calendar_closures", ())]
            tax_codes = [decode(SalesTaxCode, value, date_fields=("effective_on",))
                         for value in payload.get("tax_codes", ())]
            certificates = [decode(
                TaxExemptionCertificate, value,
                date_fields=("valid_from", "valid_to"), tuple_fields=("tax_code_ids",))
                for value in payload.get("tax_certificates", ())]
            assignments = [decode(ItemTaxCodeAssignment, value, date_fields=("effective_on",))
                           for value in payload.get("item_tax_assignments", ())]
            activities = [decode(TaxActivity, value)
                          for value in payload.get("activities", ())]
            legacy_activity_ids = (set(row.activity_id for row in activities) if legacy else
                                   set(payload["legacy_activity_ids"]))
            if (not legacy and
                    (not isinstance(payload["legacy_activity_ids"], list) or
                     any(not isinstance(value, str) or not value
                         for value in payload["legacy_activity_ids"]) or
                     len(payload["legacy_activity_ids"]) != len(legacy_activity_ids) or
                     not legacy_activity_ids <= {row.activity_id for row in activities})):
                raise ValueError

            filing_history = {}
            if not legacy:
                for item in payload["filing_history"]:
                    if (not isinstance(item, dict) or set(item) !=
                            {"jurisdiction", "period", "records"}):
                        raise ValueError
                    key = (item["jurisdiction"], item["period"])
                    if key in filing_history or not isinstance(item["records"], list) or not item["records"]:
                        raise ValueError
                    filing_history[key] = tuple(decode(
                        TaxFiling, value,
                        date_fields=("filed_on", "due_on"),
                        tuple_fields=("due_adjustment_source_ids",))
                        for value in item["records"])

            def group_by(rows, key):
                return {
                    value: sorted(
                        (row for row in rows if getattr(row, key) == value),
                        key=lambda row: getattr(
                            row, "effective_on", getattr(row, "closed_on", date.min)))
                    for value in sorted({getattr(row, key) for row in rows})
                }
            rules_by_jurisdiction = group_by(rules, "jurisdiction")
            nexus_by_jurisdiction = group_by(nexus, "jurisdiction")
            filing_rules_by_jurisdiction = group_by(filing_rules, "jurisdiction")
            closures_by_jurisdiction = group_by(closures, "jurisdiction")
            tax_codes_by_id = group_by(tax_codes, "code_id")
            certificates_by_id = {row.certificate_id: row for row in certificates}
            assignments_by_item = group_by(assignments, "item_id")
            activities_by_id = {row.activity_id: row for row in activities}
            if len(activities_by_id) != len(activities):
                raise ValueError
            activity_sources = {row.source_id for row in activities}
            if len(activity_sources) != len(activities):
                raise ValueError

            filings = {}
            filing_sources = set()
            for key, history in filing_history.items():
                prior = None
                for row in history:
                    if ((row.jurisdiction, row.period) != key or
                            row.status not in {"filed", "paid"} or not row.source_id or
                            row.source_id in filing_sources or
                            (prior is None and row.corrects_source_id is not None) or
                            (prior is not None and row.corrects_source_id != prior.source_id) or
                            _decimal(row.liability, "Filing liability") < 0 or
                            _decimal(row.payment, "Filing payment") > _decimal(row.liability, "Filing liability")):
                        raise ValueError
                    _period_details(row.period)
                    filing_sources.add(row.source_id)
                    prior = row
                filings[key] = history[-1]

            owner_sources = []
            for row in rules:
                if (not row.jurisdiction or not row.rule_id.startswith(row.jurisdiction + ":") or
                        _decimal(row.rate_percent, "Tax rule rate") > 100):
                    raise ValueError
                if row.source_id is not None:
                    owner_sources.append(row.source_id)
            owner_sources.extend(row.source_id for row in nexus)
            owner_sources.extend(row.source_id for row in filing_rules)
            owner_sources.extend(row.source_id for row in closures)
            owner_sources.extend(row.source_id for row in tax_codes)
            owner_sources.extend(row.source_id for row in certificates)
            owner_sources.extend(row.source_id for row in assignments)
            owner_sources.extend(filing_sources)
            owner_sources.extend(activity_sources)
            if (any(not isinstance(source, str) or not source for source in owner_sources) or
                    len(owner_sources) != len(set(owner_sources))):
                raise ValueError

            for row in nexus:
                if (not isinstance(row.jurisdiction, str) or not row.jurisdiction or
                        row.jurisdiction != row.jurisdiction.strip() or not row.source_id):
                    raise ValueError
            if len({(row.jurisdiction, row.effective_on) for row in nexus}) != len(nexus):
                raise ValueError
            for row in filing_rules:
                if (not isinstance(row.jurisdiction, str) or not row.jurisdiction or
                        row.jurisdiction != row.jurisdiction.strip() or
                        row.frequency not in {"monthly", "quarterly", "annual"} or
                        type(row.due_month_offset) is not int or not 0 <= row.due_month_offset <= 12 or
                        (row.due_day is not None and
                         (type(row.due_day) is not int or not 1 <= row.due_day <= 31)) or
                        type(row.roll_weekends) is not bool or not row.source_id):
                    raise ValueError
            if len({(row.jurisdiction, row.effective_on) for row in filing_rules}) != len(filing_rules):
                raise ValueError
            for row in closures:
                if (not isinstance(row.jurisdiction, str) or not row.jurisdiction or
                        row.jurisdiction != row.jurisdiction.strip() or not row.source_id):
                    raise ValueError
            if len({(row.jurisdiction, row.closed_on) for row in closures}) != len(closures):
                raise ValueError
            if len({(row.jurisdiction, row.effective_on) for row in rules}) != len(rules):
                raise ValueError
            if len({row.rule_id for row in rules}) != len(rules):
                raise ValueError

            known_code_ids = set(tax_codes_by_id)
            for code_id, rows in tax_codes_by_id.items():
                if (not code_id or len({row.effective_on for row in rows}) != len(rows) or
                        any(not row.jurisdiction or row.jurisdiction != row.jurisdiction.strip() or
                            not row.source_id for row in rows) or
                        any(row.tax_type not in {"sales", "use"} or type(row.taxable) is not bool or
                            (row.taxable and row.exemption_reason is not None) or
                            (not row.taxable and (not isinstance(row.exemption_reason, str) or
                                                 not row.exemption_reason.strip()))
                            for row in rows) or
                        len({(row.jurisdiction, row.tax_type) for row in rows}) != 1):
                    raise ValueError
            for row in certificates:
                if (not row.certificate_id or row.certificate_id in certificates_by_id and
                        certificates_by_id[row.certificate_id] != row or
                        row.valid_from > row.valid_to or not row.customer_id or
                        len(set(row.tax_code_ids)) != len(row.tax_code_ids) or
                        not row.reason or not row.source_id or
                        not row.tax_code_ids or not set(row.tax_code_ids) <= known_code_ids):
                    raise ValueError
                if any(not any(code.jurisdiction == row.jurisdiction and code.tax_type == "sales"
                               for code in tax_codes_by_id[code_id]) for code_id in row.tax_code_ids):
                    raise ValueError
            if len({(row.item_id, row.effective_on) for row in assignments}) != len(assignments):
                raise ValueError
            for row in assignments:
                if (not row.item_id or not row.code_id or not row.source_id or
                        not any(code.effective_on <= row.effective_on
                                for code in tax_codes_by_id.get(row.code_id, ()))):
                    raise ValueError

            rule_lookup = {row.rule_id: row for row in rules}
            referenced_sources = set()
            verified_references = set()
            for row in activities:
                base, tax = Decimal(row.taxable_amount), Decimal(row.tax)
                rule = rule_lookup.get(row.rule_id)
                if (not row.activity_id or not row.source_id or row.tax_type not in {"sales", "use"} or
                        not base.is_finite() or not tax.is_finite() or
                        base.quantize(Decimal("0.01")) != base or
                        tax.quantize(Decimal("0.01")) != tax or
                        (row.activity_id not in legacy_activity_ids and
                         (rule is None or rule.jurisdiction != row.jurisdiction or
                          rule.source_id != row.rule_source_id))):
                    raise ValueError
                row_references = {source for source in (
                    row.rule_source_id, row.tax_code_source_id, row.exemption_source_id,
                    row.assignment_source_id) if source is not None}
                referenced_sources.update(row_references)
                if row.activity_id not in legacy_activity_ids:
                    verified_references.update(row_references)
                if row.reverses_activity_id is None:
                    if base < 0 or tax < 0:
                        raise ValueError
                elif base >= 0 or tax > 0 or row.tax_type != "sales":
                    raise ValueError
            for row in activities:
                if row.reverses_activity_id is not None:
                    original = activities_by_id.get(row.reverses_activity_id)
                    if (original is None or original.reverses_activity_id is not None or
                            original.jurisdiction != row.jurisdiction or
                            original.tax_code_id != row.tax_code_id or
                            original.location_id != row.location_id):
                        raise ValueError

            receipts = {}
            receipts_by_package = {}
            for item in (() if legacy else payload["filing_receipts"]):
                if (not isinstance(item, dict) or set(item) != {"receipt_id", "digest", "record"} or
                        not isinstance(item["record"], dict) or
                        item["record"].get("receipt_id") != item["receipt_id"]):
                    raise ValueError
                encoded = json.dumps(item["record"], ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")
                digest = hashlib.sha256(encoded).hexdigest()
                receipt_record = item["record"]
                base_fields = {"receipt_id", "action", "jurisdiction", "period",
                               "package_sha256", "actor", "occurred_on",
                               "external_reference", "status", "amount"}
                optional_fields = {"ledger_command_id", "ledger_generation",
                                   "ledger_payload_hash", "ledger_transaction_id",
                                   "ledger_command", "ledger_request_hash"}
                try:
                    date.fromisoformat(receipt_record["occurred_on"])
                    _period_details(receipt_record["period"])
                except (KeyError, TypeError, ValueError):
                    raise ValueError
                if (not item["receipt_id"] or item["receipt_id"] in receipts or
                        digest != item["digest"] or
                        not base_fields <= set(receipt_record) or
                        set(receipt_record) - base_fields - optional_fields or
                        receipt_record["receipt_id"] != item["receipt_id"] or
                        receipt_record["action"] not in {"submitted", "payment"} or
                        not isinstance(receipt_record["jurisdiction"], str) or
                        not receipt_record["jurisdiction"].strip() or
                        not isinstance(receipt_record["actor"], str) or
                        not receipt_record["actor"].strip() or
                        (receipt_record["external_reference"] is not None and
                         (not isinstance(receipt_record["external_reference"], str) or
                          not receipt_record["external_reference"].strip())) or
                        not isinstance(receipt_record["package_sha256"], str) or
                        len(receipt_record["package_sha256"]) != 64 or
                        any(character not in "0123456789abcdef"
                            for character in receipt_record["package_sha256"])):
                    raise ValueError
                ledger_fields = set(receipt_record) & optional_fields
                if receipt_record["action"] == "submitted":
                    if (receipt_record["status"] != "submitted" or
                            receipt_record["amount"] is not None or ledger_fields):
                        raise ValueError
                else:
                    amount = _decimal(receipt_record["amount"], "Tax payment")
                    if (amount == 0 or amount.quantize(Decimal("0.01")) != amount or
                            receipt_record["status"] not in {"paid", "partially_paid"}):
                        raise ValueError
                    if ledger_fields and ledger_fields != optional_fields:
                        raise ValueError
                    if ledger_fields:
                        if (not isinstance(receipt_record["ledger_command_id"], str) or
                                not receipt_record["ledger_command_id"] or
                                type(receipt_record["ledger_generation"]) is not int or
                                receipt_record["ledger_generation"] < 1 or
                                not isinstance(receipt_record["ledger_payload_hash"], str) or
                                len(receipt_record["ledger_payload_hash"]) != 64 or
                                any(character not in "0123456789abcdef"
                                    for character in receipt_record["ledger_payload_hash"]) or
                                not isinstance(receipt_record["ledger_transaction_id"], str) or
                                not receipt_record["ledger_transaction_id"] or
                                not isinstance(receipt_record["ledger_command"], dict) or
                                not isinstance(receipt_record["ledger_request_hash"], str) or
                                len(receipt_record["ledger_request_hash"]) != 64 or
                                any(character not in "0123456789abcdef"
                                    for character in receipt_record["ledger_request_hash"])):
                            raise ValueError
                        command = receipt_record["ledger_command"]
                        required_command_fields = {"command_id", "company_id", "posted_on",
                                                   "currency", "description", "splits", "fraction", "kind"}
                        if (set(command) != required_command_fields or
                                command["command_id"] != receipt_record["ledger_command_id"] or
                                not isinstance(command["company_id"], str) or
                                not isinstance(command["posted_on"], str) or
                                command["currency"] != "USD" or
                                not isinstance(command["description"], str) or
                                not isinstance(command["splits"], list) or
                                type(command["fraction"]) is not int or command["fraction"] <= 0 or
                                command["kind"] != "journal"):
                            raise ValueError
                        for split in command["splits"]:
                            if (not isinstance(split, dict) or
                                    set(split) != {"account_id", "value_minor", "memo"} or
                                    not isinstance(split["account_id"], str) or
                                    type(split["value_minor"]) is not int or
                                    not isinstance(split["memo"], str)):
                                raise ValueError
                        encoded_command = json.dumps(command, ensure_ascii=False, sort_keys=True,
                                                     separators=(",", ":")).encode("utf-8")
                        if hashlib.sha256(encoded_command).hexdigest() != receipt_record["ledger_request_hash"]:
                            raise ValueError
                frozen = MappingProxyType(dict(item["record"]))
                receipts[item["receipt_id"]] = {"digest": digest, "record": frozen}
                receipts_by_package.setdefault(receipt_record["package_sha256"], []).append(frozen)
            for package_receipts in receipts_by_package.values():
                submissions = [row for row in package_receipts if row["action"] == "submitted"]
                payments = [row for row in package_receipts if row["action"] == "payment"]
                if (len(submissions) > 1 or (payments and not submissions) or
                        len({row["receipt_id"] for row in submissions}) != len(submissions)):
                    raise ValueError

            if not verified_references <= set(owner_sources):
                raise ValueError
            sources = set(owner_sources) | referenced_sources
            if not legacy:
                declared_sources = payload["sources"]
                if (not isinstance(declared_sources, list) or
                        any(not isinstance(source, str) or not source for source in declared_sources) or
                        len(declared_sources) != len(set(declared_sources)) or
                        set(declared_sources) != sources):
                    raise ValueError

            self._rules = rules_by_jurisdiction
            self._filings = filings
            self._nexus = nexus_by_jurisdiction
            self._sources = sources
            self._filing_history = filing_history
            self._activities = activities_by_id
            self._activity_sources = activity_sources
            reviews = {}
            review_ids = set()
            for event in (payload["filing_reviews"] if version_three else ()):
                if not isinstance(event, dict):
                    raise ValueError
                checked = self._checked_review_event(event)
                if checked["review_id"] in review_ids:
                    raise ValueError
                review_ids.add(checked["review_id"])
                history = reviews.setdefault(checked["package_sha256"], [])
                self._check_review_sequence(history, checked)
                history.append(checked)
            self._filing_receipts = receipts_by_package
            self._filing_receipt_sources = receipts
            self._filing_reviews = {key: tuple(value) for key, value in reviews.items()}
            self._filing_rules = filing_rules_by_jurisdiction
            self._calendar_closures = closures_by_jurisdiction
            self._tax_codes = tax_codes_by_id
            self._tax_certificates = certificates_by_id
            self._item_tax_assignments = assignments_by_item
            self._legacy_activity_ids = legacy_activity_ids
        except (TypeError, ValueError, InvalidOperation, KeyError, OverflowError) as error:
            self._reset_state()
            raise TaxRuleError("Durable sales-tax snapshot failed semantic validation.") from error

    @property
    def filings(self):
        return tuple(self._filings[key] for key in sorted(self._filings))

    @property
    def rules(self):
        return tuple(rule for jurisdiction in sorted(self._rules)
                     for rule in self._rules[jurisdiction])

    @property
    def nexus(self):
        return tuple(record for jurisdiction in sorted(self._nexus)
                     for record in self._nexus[jurisdiction])

    @property
    def filing_rules(self):
        return tuple(rule for jurisdiction in sorted(self._filing_rules)
                     for rule in self._filing_rules[jurisdiction])

    @property
    def calendar_closures(self):
        return tuple(record for jurisdiction in sorted(self._calendar_closures)
                     for record in self._calendar_closures[jurisdiction])

    @property
    def activities(self):
        return tuple(self._activities[key] for key in sorted(self._activities))

    @property
    def tax_codes(self):
        return tuple(code for key in sorted(self._tax_codes)
                     for code in self._tax_codes[key])

    @property
    def exemption_certificates(self):
        return tuple(self._tax_certificates[key]
                     for key in sorted(self._tax_certificates))

    @property
    def item_tax_code_assignments(self):
        return tuple(assignment for key in sorted(self._item_tax_assignments)
                     for assignment in self._item_tax_assignments[key])

    @property
    def filing_receipts(self):
        return tuple(self._filing_receipt_sources[key]["record"]
                     for key in sorted(self._filing_receipt_sources))

    @_durable_tax_mutation
    def add_tax_code(self, code_id, jurisdiction, tax_type, *, taxable,
                     effective_on, source_id, exemption_reason=None):
        """Register dated, sourced taxability treatment for a sales/use code."""
        if not all(isinstance(value, str) and value.strip()
                   for value in (code_id, jurisdiction, tax_type, source_id)):
            raise TaxRuleError("Tax code, jurisdiction, tax type, and source ID are required.")
        if tax_type.strip() not in {"sales", "use"}:
            raise TaxRuleError("Tax code type must be sales or use.")
        if type(taxable) is not bool or type(effective_on) is not date:
            raise TaxRuleError("Tax code taxability and effective date must be explicit.")
        if taxable and exemption_reason is not None:
            raise TaxRuleError("Taxable codes cannot carry an exemption reason.")
        if not taxable and (not isinstance(exemption_reason, str) or not exemption_reason.strip()):
            raise TaxRuleError("Non-taxable codes require a sourced treatment reason.")
        code_key, jurisdiction_key = code_id.strip(), jurisdiction.strip()
        codes = self._tax_codes.get(code_key, ())
        if any(code.effective_on == effective_on for code in codes):
            raise TaxRuleError("Tax code already has a version for this effective date.")
        if codes and any((code.jurisdiction, code.tax_type) != (jurisdiction_key, tax_type.strip())
                         for code in codes):
            raise TaxRuleError("A tax code cannot change jurisdiction or tax type across versions.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        code = SalesTaxCode(code_key, jurisdiction_key, tax_type.strip(), taxable,
                            effective_on, source_key,
                            exemption_reason.strip() if exemption_reason else None)
        self._tax_codes.setdefault(code_key, []).append(code)
        self._tax_codes[code_key].sort(key=lambda item: item.effective_on)
        self._sources.add(source_key)
        return code

    @_durable_tax_mutation
    def add_exemption_certificate(self, certificate_id, customer_id, jurisdiction,
                                  valid_from, valid_to, *, tax_code_ids, reason, source_id):
        values = (certificate_id, customer_id, jurisdiction, reason, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise TaxRuleError("Certificate, customer, jurisdiction, reason, and source IDs are required.")
        if type(valid_from) is not date or type(valid_to) is not date or valid_from > valid_to:
            raise TaxRuleError("Exemption certificate validity dates are invalid.")
        if not isinstance(tax_code_ids, (tuple, list, set, frozenset)) or not tax_code_ids:
            raise TaxRuleError("Exemption certificate must name at least one tax code.")
        if any(not isinstance(value, str) or not value.strip() for value in tax_code_ids):
            raise TaxRuleError("Certificate tax code IDs must be unique nonempty strings.")
        code_ids = tuple(sorted({value.strip() for value in tax_code_ids}))
        if len(code_ids) != len(tax_code_ids):
            raise TaxRuleError("Certificate tax code IDs must be unique nonempty strings.")
        jurisdiction_key = jurisdiction.strip()
        for code_id in code_ids:
            codes = self._tax_codes.get(code_id, ())
            if not any(code.jurisdiction == jurisdiction_key and code.tax_type == "sales"
                       for code in codes):
                raise TaxRuleError("Certificate references an unknown sales tax code or jurisdiction.")
        key, source_key = certificate_id.strip(), source_id.strip()
        if key in self._tax_certificates:
            raise TaxRuleError("Exemption certificate ID already exists.")
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        certificate = TaxExemptionCertificate(
            key, customer_id.strip(), jurisdiction_key, valid_from, valid_to,
            code_ids, reason.strip(), source_key)
        self._tax_certificates[key] = certificate
        self._sources.add(source_key)
        return certificate

    def calculate_with_code(self, code_id, taxable_amount, on_date, *,
                            customer_id=None, exemption_certificate_id=None,
                            require_nexus=False):
        if not isinstance(code_id, str) or not code_id.strip() or type(on_date) is not date:
            raise TaxRuleError("Tax code and calculation date are required.")
        codes = [code for code in self._tax_codes.get(code_id.strip(), ())
                 if code.effective_on <= on_date]
        if not codes:
            raise TaxRuleError("No effective sales/use tax code is available.")
        code = codes[-1]
        certificate = None
        if exemption_certificate_id is not None:
            if not isinstance(exemption_certificate_id, str) or not exemption_certificate_id.strip():
                raise TaxRuleError("Exemption certificate ID must be nonempty when supplied.")
            certificate = self._tax_certificates.get(exemption_certificate_id.strip())
            customer_key = customer_id.strip() if isinstance(customer_id, str) else ""
            if (not code.taxable or certificate is None or not customer_key or
                    certificate.customer_id != customer_key or
                    certificate.jurisdiction != code.jurisdiction or
                    code.code_id not in certificate.tax_code_ids or
                    not certificate.valid_from <= on_date <= certificate.valid_to):
                raise TaxRuleError("Exemption certificate does not cover this customer, code, jurisdiction, and date.")
        elif customer_id is not None and (not isinstance(customer_id, str) or not customer_id.strip()):
            raise TaxRuleError("Customer ID must be nonempty when supplied.")
        reason = certificate.reason if certificate is not None else code.exemption_reason
        result = self.calculate(code.jurisdiction, taxable_amount, on_date,
                                exemption_reason=reason, require_nexus=require_nexus,
                                tax_type=code.tax_type)
        if result.source_id is None:
            raise TaxRuleError("Tax-code calculations require a sourced effective rate rule.")
        return replace(result, tax_code_id=code.code_id,
                       tax_code_source_id=code.source_id,
                       exemption_certificate_id=(certificate.certificate_id if certificate else None),
                       exemption_source_id=(certificate.source_id if certificate else None),
                       customer_id=(customer_id.strip() if isinstance(customer_id, str) else None))

    @_durable_tax_mutation
    def assign_item_tax_code(self, item_id, code_id, effective_on, *, source_id,
                             inventory_book=None):
        values = (item_id, code_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise TaxRuleError("Item, tax code, and assignment source IDs are required.")
        if type(effective_on) is not date:
            raise TaxRuleError("Item tax-code effective date is required.")
        item_key, code_key, source_key = (value.strip() for value in values)
        codes = [code for code in self._tax_codes.get(code_key, ())
                 if code.effective_on <= effective_on]
        if not codes:
            raise TaxRuleError("Item assignment requires an effective registered tax code.")
        assignments = self._item_tax_assignments.get(item_key, ())
        if any(item.effective_on == effective_on for item in assignments):
            raise TaxRuleError("Item already has a tax-code assignment for this effective date.")
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        if inventory_book is not None:
            from .inventory import InventoryBook
            if not isinstance(inventory_book, InventoryBook):
                raise TaxRuleError("Inventory catalog must use InventoryBook.")
            try:
                inventory_book.assign_tax_code(item_key, code_key, effective_on,
                                               source_id=source_key)
            except ValueError as error:
                raise TaxRuleError("Inventory item tax assignment could not be retained.") from error
        assignment = ItemTaxCodeAssignment(item_key, code_key, effective_on, source_key)
        self._item_tax_assignments.setdefault(item_key, []).append(assignment)
        self._item_tax_assignments[item_key].sort(key=lambda item: item.effective_on)
        self._sources.add(source_key)
        return assignment

    def calculate_item_tax(self, item_id, taxable_amount, on_date, *,
                           customer_id=None, exemption_certificate_id=None,
                           require_nexus=False):
        if not isinstance(item_id, str) or not item_id.strip() or type(on_date) is not date:
            raise TaxRuleError("Item ID and tax calculation date are required.")
        item_key = item_id.strip()
        assignments = [item for item in self._item_tax_assignments.get(item_key, ())
                       if item.effective_on <= on_date]
        if not assignments:
            raise TaxRuleError("No effective tax-code assignment exists for this item.")
        assignment = assignments[-1]
        result = self.calculate_with_code(
            assignment.code_id, taxable_amount, on_date, customer_id=customer_id,
            exemption_certificate_id=exemption_certificate_id,
            require_nexus=require_nexus)
        return replace(result, item_id=item_key,
                       assignment_source_id=assignment.source_id)

    @_durable_tax_mutation
    def record_activities_batch(self, activities):
        """Record source-linked invoice tax rows atomically within this book."""
        if not isinstance(activities, (tuple, list)) or not activities:
            raise TaxRuleError("A nonempty tax activity batch is required.")
        original_activities = dict(self._activities)
        original_activity_sources = set(self._activity_sources)
        original_sources = set(self._sources)
        self._batching_activities = True
        recorded = []
        try:
            for values in activities:
                if not isinstance(values, dict) or set(values) - {
                        "activity_id", "period", "result", "source_id", "marketplace", "customer_id",
                        "location_id"}:
                    raise TaxRuleError("Tax activity batch fields are invalid.")
                recorded.append(self.record_activity(
                    values["activity_id"], values["period"], values["result"],
                    values["source_id"], marketplace=values.get("marketplace", False),
                    customer_id=values.get("customer_id"), location_id=values.get("location_id")))
            self._batching_activities = False
            self._persist_activities()
        except Exception:
            self._batching_activities = False
            self._activities = original_activities
            self._activity_sources = original_activity_sources
            self._sources = original_sources
            raise
        return tuple(recorded)

    @_durable_tax_mutation
    def record_return_activities_batch(self, activities):
        """Record signed sales returns against original tax activities and locations."""
        if not isinstance(activities, (tuple, list)) or not activities:
            raise TaxRuleError("A nonempty sales-tax return batch is required.")
        prior_activities = dict(self._activities)
        prior_activity_sources = set(self._activity_sources)
        prior_sources = set(self._sources)
        self._batching_activities = True
        try:
            recorded = []
            for values in activities:
                allowed = {"activity_id", "period", "occurred_on", "original_source_id",
                           "source_id", "taxable_amount", "tax"}
                if not isinstance(values, dict) or set(values) != allowed:
                    raise TaxRuleError("Sales-tax return activity fields are invalid.")
                activity_id = values["activity_id"].strip() if isinstance(values["activity_id"], str) else ""
                source_id = values["source_id"].strip() if isinstance(values["source_id"], str) else ""
                original_source = (values["original_source_id"].strip()
                                   if isinstance(values["original_source_id"], str) else "")
                original = next((row for row in self._activities.values()
                                 if row.source_id == original_source and row.reverses_activity_id is None), None)
                period = values["period"].strip() if isinstance(values["period"], str) else ""
                occurred = values["occurred_on"]
                if not activity_id or not source_id or not original or type(occurred) is not date:
                    raise TaxRuleError("A return must reference a dated, source-linked original sales activity.")
                if original.tax_type != "sales" or values["activity_id"].strip() in self._activities:
                    raise TaxRuleError("Only a new return activity against original sales can be recorded.")
                _, start, end = _period_details(period)
                if not start <= occurred <= end:
                    raise TaxRuleError("Sales-tax return date does not match its filing period.")
                try:
                    taxable = Decimal(values["taxable_amount"])
                    tax = Decimal(values["tax"])
                except (InvalidOperation, TypeError) as error:
                    raise TaxRuleError("Returned taxable amount and tax must be exact decimals.") from error
                if (not taxable.is_finite() or not tax.is_finite() or taxable <= 0 or tax < 0 or
                        taxable.quantize(Decimal("0.01")) != taxable or
                        tax.quantize(Decimal("0.01")) != tax):
                    raise TaxRuleError("Returned taxable amount and tax must be positive cent values.")
                if original.exemption_reason is not None and tax != 0:
                    raise TaxRuleError("An exempt original sale cannot carry a tax reversal.")
                prior = [row for row in self._activities.values()
                         if row.reverses_activity_id == original.activity_id]
                credited_base = sum((abs(Decimal(row.taxable_amount)) for row in prior), Decimal("0"))
                credited_tax = sum((abs(Decimal(row.tax)) for row in prior), Decimal("0"))
                if (credited_base + taxable > Decimal(original.taxable_amount) or
                        credited_tax + tax > Decimal(original.tax)):
                    raise TaxRuleError("Sales-tax returns exceed the uncredited original activity.")
                original_base, original_tax = Decimal(original.taxable_amount), Decimal(original.tax)
                if original_base <= 0:
                    raise TaxRuleError("Original sales-tax activity must have a positive taxable base.")
                expected_tax_cumulative = (original_tax * (credited_base + taxable) / original_base).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP)
                expected_tax_previous = (original_tax * credited_base / original_base).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP)
                if tax != expected_tax_cumulative - expected_tax_previous:
                    raise TaxRuleError("Sales-tax return does not match the original activity's cumulative tax allocation.")
                if source_id in self._sources or source_id in self._activity_sources:
                    raise TaxRuleError("Sales-tax return source ID was already recorded.")
                row = replace(
                    original, activity_id=activity_id, period=period,
                    taxable_amount=format(-taxable, "f"), tax=format(-tax, "f"),
                    source_id=source_id, reverses_activity_id=original.activity_id)
                self._activities[activity_id] = row
                self._activity_sources.add(source_id)
                self._sources.add(source_id)
                recorded.append(row)
            self._batching_activities = False
            self._persist_activities()
        except Exception:
            self._batching_activities = False
            self._activities = prior_activities
            self._activity_sources = prior_activity_sources
            self._sources = prior_sources
            raise
        return tuple(recorded)

    @_durable_tax_mutation
    def record_activity(self, activity_id, period, result, source_id, *, marketplace=False,
                        customer_id=None, location_id=None):
        values = (activity_id, period, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise TaxRuleError("Tax activity, period, and source IDs are required.")
        if type(marketplace) is not bool:
            raise TaxRuleError("Marketplace status must be an explicit boolean.")
        if not isinstance(result, TaxResult):
            raise TaxRuleError("Activity must reference a calculated sales-tax result.")
        if customer_id is not None and (not isinstance(customer_id, str) or not customer_id.strip()):
            raise TaxRuleError("Activity customer ID must be nonempty when supplied.")
        if location_id is not None and (not isinstance(location_id, str) or not location_id.strip()):
            raise TaxRuleError("Sale location ID must be nonempty when supplied.")
        if result.customer_id is not None and (
                not isinstance(result.customer_id, str) or not result.customer_id.strip()):
            raise TaxRuleError("Calculated customer ID must be nonempty when supplied.")
        normalized_customer = customer_id.strip() if isinstance(customer_id, str) else None
        if result.customer_id is not None and normalized_customer != result.customer_id:
            raise TaxRuleError("Recorded customer does not match the customer used for tax calculation.")
        assignment = None
        if result.item_id is not None or result.assignment_source_id is not None:
            if (not isinstance(result.item_id, str) or not result.item_id.strip() or
                    not isinstance(result.assignment_source_id, str) or
                    not result.assignment_source_id.strip()):
                raise TaxRuleError("Item tax-code assignment identity and source are required.")
            assignments = [item for item in self._item_tax_assignments.get(result.item_id, ())
                           if item.effective_on <= result.calculated_on]
            if not assignments:
                raise TaxRuleError("Tax activity references no effective item tax-code assignment.")
            assignment = assignments[-1]
            if (assignment.source_id != result.assignment_source_id or
                    assignment.code_id != result.tax_code_id):
                raise TaxRuleError("Tax activity does not match its effective item tax-code assignment.")
        key = activity_id.strip()
        source_key = source_id.strip()
        if key in self._activities:
            raise TaxRuleError("Tax activity ID already exists.")
        if source_key in self._sources or source_key in self._activity_sources:
            raise TaxRuleError("Tax activity source ID was already recorded.")
        if result.tax_type not in {"sales", "use"}:
            raise TaxRuleError("Tax result type is unsupported.")
        if marketplace and result.tax_type != "sales":
            raise TaxRuleError("Marketplace treatment applies only to sales-tax activity.")
        jurisdiction = result.jurisdiction.strip() if isinstance(result.jurisdiction, str) else ""
        if not isinstance(result.calculated_on, date):
            raise TaxRuleError("Tax activity must retain its calculation date.")
        period_key = period.strip()
        if re.fullmatch(r"\d{4}-\d{2}", period_key):
            year, month = (int(piece) for piece in period_key.split("-"))
            if not 1 <= month <= 12 or (result.calculated_on.year, result.calculated_on.month) != (year, month):
                raise TaxRuleError("Tax activity date does not match the monthly filing period.")
        elif match := re.fullmatch(r"(\d{4})-Q([1-4])", period_key):
            quarter = (result.calculated_on.month - 1) // 3 + 1
            if (result.calculated_on.year, quarter) != (int(match.group(1)), int(match.group(2))):
                raise TaxRuleError("Tax activity date does not match the quarterly filing period.")
        elif re.fullmatch(r"\d{4}", period_key):
            if result.calculated_on.year != int(period_key):
                raise TaxRuleError("Tax activity date does not match the annual filing period.")
        else:
            raise TaxRuleError("Filing period must use YYYY-MM, YYYY-Qn, or YYYY format.")
        rules = [rule for rule in self._rules.get(jurisdiction, ()) if rule.rule_id == result.rule_id]
        if not rules or rules[-1].source_id != result.source_id:
            raise TaxRuleError("Tax calculation must reference an evidenced rule registered in this book.")
        effective_rules = [rule for rule in self._rules.get(jurisdiction, ())
                           if rule.effective_on <= result.calculated_on]
        if not effective_rules or effective_rules[-1] != rules[-1]:
            raise TaxRuleError("Tax activity must use the latest rule effective on its calculation date.")
        taxable = _decimal(result.taxable_amount, "Taxable amount")
        tax_amount = _decimal(result.tax, "Tax amount")
        if taxable.quantize(Decimal("0.01")) != taxable:
            raise TaxRuleError("Tax activity amount must use cent precision.")
        if result.exemption_reason is not None and (
                not isinstance(result.exemption_reason, str) or not result.exemption_reason.strip()):
            raise TaxRuleError("Tax exemption reason must be nonempty when supplied.")
        certificate = None
        if result.tax_code_id is not None or result.tax_code_source_id is not None:
            if (not isinstance(result.tax_code_id, str) or not result.tax_code_id.strip() or
                    not isinstance(result.tax_code_source_id, str) or
                    not result.tax_code_source_id.strip()):
                raise TaxRuleError("Tax code identity and source must be nonempty strings.")
            code_rows = self._tax_codes.get(result.tax_code_id, ())
            effective_codes = [code for code in code_rows if code.effective_on <= result.calculated_on]
            if not effective_codes:
                raise TaxRuleError("Tax activity references no effective tax code.")
            code = effective_codes[-1]
            if (result.tax_code_source_id != code.source_id or code.jurisdiction != jurisdiction or
                    code.tax_type != result.tax_type):
                raise TaxRuleError("Tax activity does not match its effective tax code evidence.")
            if code.taxable:
                if result.exemption_certificate_id is None:
                    if result.exemption_reason is not None or result.exemption_source_id is not None:
                        raise TaxRuleError("A taxable code requires a valid certificate for an exemption.")
                else:
                    if (not isinstance(result.exemption_certificate_id, str) or
                            not result.exemption_certificate_id.strip() or
                            not isinstance(result.exemption_source_id, str) or
                            not result.exemption_source_id.strip()):
                        raise TaxRuleError("Exemption certificate identity and source are required.")
                    certificate = self._tax_certificates.get(result.exemption_certificate_id)
                    customer_key = customer_id.strip() if isinstance(customer_id, str) else ""
                    if (certificate is None or certificate.jurisdiction != jurisdiction or
                            code.code_id not in certificate.tax_code_ids or
                            not certificate.valid_from <= result.calculated_on <= certificate.valid_to or
                            result.exemption_source_id != certificate.source_id or
                            result.exemption_reason != certificate.reason or
                            not customer_key or customer_key != certificate.customer_id or
                            result.customer_id != customer_key):
                        raise TaxRuleError("Tax exemption does not match its customer certificate evidence.")
            elif (result.exemption_certificate_id is not None or
                  result.exemption_reason != code.exemption_reason or
                  result.exemption_source_id is not None):
                raise TaxRuleError("Tax result does not match its non-taxable code treatment.")
        elif (result.exemption_certificate_id is not None or result.exemption_source_id is not None):
            raise TaxRuleError("An exemption certificate requires a registered tax code.")
        expected_tax = (Decimal("0") if result.exemption_reason else
                        taxable * Decimal(rules[-1].rate_percent) / Decimal("100"))
        expected_tax = expected_tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if tax_amount != expected_tax:
            raise TaxRuleError("Tax result amount does not reconcile to its registered rule.")
        activity = TaxActivity(
            key, jurisdiction, period.strip(), result.tax_type,
            format(taxable, "f"), format(tax_amount, "f"),
            result.exemption_reason, marketplace, result.rule_id,
            result.source_id, source_key, result.tax_code_id, result.tax_code_source_id,
            result.exemption_certificate_id, result.exemption_source_id,
            certificate.customer_id if certificate is not None else None,
            normalized_customer, result.item_id,
            assignment.source_id if assignment is not None else None,
            location_id.strip() if isinstance(location_id, str) else None)
        self._activities[key] = activity
        self._activity_sources.add(source_key)
        self._sources.add(source_key)
        try:
            self._persist_activities()
        except Exception:
            self._activities.pop(key, None)
            self._activity_sources.discard(source_key)
            self._sources.discard(source_key)
            raise
        return activity

    def filing_summary(self, jurisdiction, period):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(period, str) or not period.strip():
            raise TaxRuleError("Filing jurisdiction and period are required.")
        jurisdiction_key, period_key = jurisdiction.strip(), period.strip()
        rows = [item for item in self._activities.values()
                if item.jurisdiction == jurisdiction_key and item.period == period_key]
        sums = {name: Decimal("0") for name in (
            "taxable_sales", "exempt_sales", "marketplace_taxable_sales",
            "sales_tax_due", "marketplace_tax_assessed", "use_tax_base", "use_tax_due")}
        for row in rows:
            base, tax = Decimal(row.taxable_amount), Decimal(row.tax)
            if row.tax_type == "use":
                sums["use_tax_base"] += base
                sums["use_tax_due"] += tax
            else:
                sums["taxable_sales" if row.exemption_reason is None else "exempt_sales"] += base
                if row.marketplace:
                    sums["marketplace_taxable_sales"] += base
                    sums["marketplace_tax_assessed"] += tax
                else:
                    sums["sales_tax_due"] += tax
        formatted = {key: format(value.quantize(Decimal("0.01")), ".2f")
                     for key, value in sums.items()}
        formatted["total_tax_due"] = format(
            sums["sales_tax_due"] + sums["use_tax_due"], ".2f")
        formatted.update({"jurisdiction": jurisdiction_key, "period": period_key,
                          "activity_count": len(rows),
                          "source_ids": tuple(sorted({source for row in rows
                                                      for source in (row.source_id, row.rule_source_id,
                                                                     row.tax_code_source_id,
                                                                     row.exemption_source_id,
                                                                     row.assignment_source_id)
                                                      if source is not None})),
                          "activity_ids": tuple(sorted(row.activity_id for row in rows))})
        return MappingProxyType(formatted)

    def location_sales_report(self, jurisdiction, period):
        """Summarize sales by explicitly assigned location with source drill-through."""
        summary = self.filing_summary(jurisdiction, period)
        rows = [item for item in self._activities.values()
                if item.jurisdiction == summary["jurisdiction"] and
                item.period == summary["period"] and item.tax_type == "sales"]
        missing = tuple(sorted((item.activity_id, item.source_id) for item in rows
                               if item.location_id is None))
        groups = {}
        for row in rows:
            if row.location_id is None:
                continue
            group = groups.setdefault(row.location_id, {
                "total_sales": Decimal("0"), "taxable_sales": Decimal("0"),
                "exempt_sales": Decimal("0"), "estimated_sales_tax": Decimal("0"),
                "marketplace_tax_assessed": Decimal("0"), "activity_ids": [],
                "source_ids": []})
            amount, tax = Decimal(row.taxable_amount), Decimal(row.tax)
            group["total_sales"] += amount
            if row.exemption_reason is None:
                group["taxable_sales"] += amount
                if row.marketplace:
                    group["marketplace_tax_assessed"] += tax
                else:
                    group["estimated_sales_tax"] += tax
            else:
                group["exempt_sales"] += amount
            group["activity_ids"].append(row.activity_id)
            group["source_ids"].extend((row.source_id, row.rule_source_id,
                                        row.tax_code_source_id, row.exemption_source_id,
                                        row.assignment_source_id))
        locations = {}
        for location, group in sorted(groups.items()):
            locations[location] = MappingProxyType({
                name: format(group[name].quantize(Decimal("0.01")), ".2f")
                for name in ("total_sales", "taxable_sales", "exempt_sales",
                             "estimated_sales_tax", "marketplace_tax_assessed")}
                | {"activity_ids": tuple(sorted(group["activity_ids"])),
                   "source_ids": tuple(sorted({source for source in group["source_ids"]
                                                if source is not None}))})
        expected = {
            "total_sales": Decimal(summary["taxable_sales"]) + Decimal(summary["exempt_sales"]),
            "taxable_sales": Decimal(summary["taxable_sales"]),
            "exempt_sales": Decimal(summary["exempt_sales"]),
            "estimated_sales_tax": Decimal(summary["sales_tax_due"]),
            "marketplace_tax_assessed": Decimal(summary["marketplace_tax_assessed"]),
        }
        if not missing:
            for name, value in expected.items():
                actual = sum((Decimal(group[name]) for group in locations.values()), Decimal("0"))
                if actual != value:
                    raise TaxRuleError(f"Location {name} does not reconcile to the jurisdiction filing summary.")
        return MappingProxyType({"jurisdiction": summary["jurisdiction"],
                                 "period": summary["period"],
                                 "assignment_complete": not missing,
                                 "missing_location_activities": missing,
                                 "locations": MappingProxyType(locations),
                                 "total_sales": format(expected["total_sales"], ".2f"),
                                 "taxable_sales": summary["taxable_sales"],
                                 "estimated_sales_tax": summary["sales_tax_due"],
                                 "marketplace_tax_assessed": summary["marketplace_tax_assessed"],
                                 "activity_ids": tuple(sorted(row.activity_id for row in rows)),
                                 "source_ids": tuple(sorted({row.source_id for row in rows} |
                                                             set(summary["source_ids"])))} )

    def filing_package(self, jurisdiction, period):
        """Build deterministic review/export content with activity-level lineage.

        The package is a jurisdiction schedule, not a claim that Aera knows
        every official return line or filing rule for that jurisdiction.
        """
        summary = self.filing_summary(jurisdiction, period)
        due_on, due_source_id, closure_source_ids = self._filing_deadline(
            summary["jurisdiction"], period)
        rows = [row for row in self._activities.values()
                if row.jurisdiction == summary["jurisdiction"] and row.period == summary["period"]]
        location_report = self.location_sales_report(jurisdiction, period)
        payload = {
            "schema": "aera.sales-tax-filing.v1",
            "jurisdiction": summary["jurisdiction"], "period": summary["period"],
            "due_on": due_on.isoformat() if due_on else None,
            "filing_rule_source_id": due_source_id,
            "filing_calendar_closure_source_ids": closure_source_ids,
            "summary": {key: value for key, value in summary.items()},
            "location_sales": {"total_sales": location_report["total_sales"],
                               "assignment_complete": location_report["assignment_complete"],
                               "missing_location_activities": location_report["missing_location_activities"],
                               "taxable_sales": location_report["taxable_sales"],
                               "estimated_sales_tax": location_report["estimated_sales_tax"],
                               "marketplace_tax_assessed": location_report["marketplace_tax_assessed"],
                               "locations": {location: dict(values)
                                             for location, values in location_report["locations"].items()}},
            "activities": [
                {"activity_id": row.activity_id, "tax_type": row.tax_type,
                 "taxable_amount": row.taxable_amount, "tax": row.tax,
                 "exemption_reason": row.exemption_reason,
                 "marketplace": row.marketplace, "rule_id": row.rule_id,
                 "rule_source_id": row.rule_source_id, "source_id": row.source_id,
                 "tax_code_id": row.tax_code_id,
                 "tax_code_source_id": row.tax_code_source_id,
                 "exemption_certificate_id": row.exemption_certificate_id,
                 "exemption_source_id": row.exemption_source_id,
                 "exemption_customer_id": row.exemption_customer_id,
                 "customer_id": row.customer_id,
                 "item_id": row.item_id,
                 "assignment_source_id": row.assignment_source_id,
                 "location_id": row.location_id,
                 "reverses_activity_id": row.reverses_activity_id}
                for row in sorted(rows, key=lambda item: item.activity_id)
            ],
        }
        content = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"))
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        return MappingProxyType({"jurisdiction": summary["jurisdiction"],
                                 "period": summary["period"], "sha256": digest,
                                 "content": content})

    def export_filing_package(self, package, destination):
        """Export a reviewed package and source schedules as a deterministic ZIP.

        The archive is refused when the package is stale or the destination
        already exists. Its manifest hashes each included file independently.
        """
        if not isinstance(package, MappingProxyType) or set(package) != {
                "jurisdiction", "period", "sha256", "content"}:
            raise TaxRuleError("A generated sales-tax filing package is required.")
        current = self.filing_package(package["jurisdiction"], package["period"])
        if dict(current) != dict(package):
            raise TaxRuleError("Sales-tax filing package is stale; regenerate and review it.")
        try:
            content_bytes = package["content"].encode("utf-8")
            payload = json.loads(content_bytes.decode("utf-8"))
        except (AttributeError, UnicodeError, json.JSONDecodeError) as error:
            raise TaxRuleError("Sales-tax filing package content is invalid.") from error
        if hashlib.sha256(content_bytes).hexdigest() != package["sha256"]:
            raise TaxRuleError("Sales-tax filing package checksum is invalid.")
        if not isinstance(destination, (str, os.PathLike)):
            raise TaxRuleError("Sales-tax export destination must be a file path.")
        path = Path(destination)
        if path.suffix.lower() != ".zip" or not path.parent.is_dir():
            raise TaxRuleError("Choose a ZIP destination in an existing folder.")
        if path.exists():
            raise TaxRuleError("Sales-tax export destination already exists.")

        def csv_content(headers, rows):
            stream = io.StringIO(newline="")
            writer = csv.writer(stream, lineterminator="\r\n")
            writer.writerow(headers)
            writer.writerows(rows)
            return stream.getvalue().encode("utf-8")

        location_columns = ("total_sales", "taxable_sales", "exempt_sales",
                            "estimated_sales_tax", "marketplace_tax_assessed")
        location_rows = []
        for location_id, values in sorted(payload["location_sales"]["locations"].items()):
            location_rows.append([location_id, *(values[column] for column in location_columns),
                                  json.dumps(values["activity_ids"], ensure_ascii=False,
                                             separators=(",", ":")),
                                  json.dumps(values["source_ids"], ensure_ascii=False,
                                             separators=(",", ":"))])
        location_csv = csv_content(
            ("location_id", *location_columns, "activity_ids", "source_ids"), location_rows)
        activity_fields = ("activity_id", "tax_type", "taxable_amount", "tax",
            "exemption_reason", "marketplace", "rule_id", "rule_source_id", "source_id",
            "tax_code_id", "tax_code_source_id", "exemption_certificate_id",
            "exemption_source_id", "exemption_customer_id", "customer_id", "item_id",
            "assignment_source_id", "location_id", "reverses_activity_id")
        activity_rows = [[json.dumps(row.get(key), ensure_ascii=False, separators=(",", ":"))
                          if isinstance(row.get(key), (dict, list, tuple)) else row.get(key, "")
                          for key in activity_fields]
                         for row in payload["activities"]]
        activity_csv = csv_content(activity_fields, activity_rows)
        coverage_json = json.dumps({
            "assignment_complete": payload["location_sales"]["assignment_complete"],
            "missing_location_activities": payload["location_sales"]["missing_location_activities"],
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        files = {"filing-package.json": content_bytes,
                 "location-sales.csv": location_csv,
                 "activities.csv": activity_csv,
                 "location-coverage.json": coverage_json}
        manifest = {"schema": "aera.sales-tax-export.v1",
                    "jurisdiction": package["jurisdiction"], "period": package["period"],
                    "package_sha256": package["sha256"],
                    "files": {name: hashlib.sha256(data).hexdigest()
                              for name, data in sorted(files.items())}}
        files["manifest.json"] = json.dumps(
            manifest, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")
        created = False
        try:
            with path.open("xb") as output:
                created = True
                with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED,
                                     compresslevel=9) as archive:
                    for name, data in sorted(files.items()):
                        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                        info.compress_type = zipfile.ZIP_DEFLATED
                        info.external_attr = 0o600 << 16
                        archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED,
                                         compresslevel=9)
        except Exception:
            if created:
                try:
                    path.unlink()
                except OSError:
                    pass
            raise
        archive_bytes = path.read_bytes()
        return MappingProxyType({"path": str(path.absolute()),
                                 "sha256": hashlib.sha256(archive_bytes).hexdigest(),
                                 "package_sha256": package["sha256"],
                                 "files": tuple(sorted(files))})

    def validate_filing_receipt(self, package, *, action, receipt_id, actor,
                                occurred_on, approved, amount=None,
                                external_reference=None, ledger_command_id=None):
        """Validate a filing receipt without changing the tax book."""
        if approved is not True:
            raise TaxRuleError("Recording a filing receipt requires explicit user approval.")
        if not isinstance(package, MappingProxyType) or set(package) != {
                "jurisdiction", "period", "sha256", "content"}:
            raise TaxRuleError("A generated Aera filing package is required.")
        current = self.filing_package(package["jurisdiction"], package["period"])
        if dict(current) != dict(package):
            raise TaxRuleError("Filing package is stale; regenerate and review it.")
        if not isinstance(receipt_id, str) or not receipt_id.strip() or not isinstance(actor, str) or not actor.strip():
            raise TaxRuleError("Receipt ID and approving user are required.")
        if not isinstance(occurred_on, date):
            raise TaxRuleError("Receipt date is required.")
        if action not in {"submitted", "payment"}:
            raise TaxRuleError("Filing receipt action must be submitted or payment.")
        if external_reference is not None and (not isinstance(external_reference, str) or
                                               not external_reference.strip()):
            raise TaxRuleError("External receipt reference must be nonempty when supplied.")
        if ledger_command_id is not None and (
                action != "payment" or not isinstance(ledger_command_id, str)
                or not ledger_command_id.strip()):
            raise TaxRuleError("A native ledger command can be attached only to a tax payment receipt.")
        receipt_key = receipt_id.strip()
        prior = self._filing_receipt_sources.get(receipt_key)
        record = {"receipt_id": receipt_key, "action": action,
                  "jurisdiction": package["jurisdiction"], "period": package["period"],
                  "package_sha256": package["sha256"], "actor": actor.strip(),
                  "occurred_on": occurred_on.isoformat(),
                  "external_reference": external_reference.strip() if external_reference else None}
        if action == "submitted":
            if amount is not None:
                raise TaxRuleError("Submission receipts do not accept a payment amount.")
            prior_submission = next((item for item in self._filing_receipts.get(package["sha256"], ())
                                     if item["action"] == "submitted"), None)
            if prior is None and prior_submission is None:
                review = self.filing_review_status(package)
                if review["status"] != "approved":
                    raise TaxRuleError("A reviewer must approve this exact filing package before it is submitted.")
                if date.fromisoformat(review["history"][-1]["occurred_on"]) > occurred_on:
                    raise TaxRuleError("A filing package cannot be submitted before the date it was approved.")
            if prior_submission is not None and prior_submission["receipt_id"] != receipt_key:
                raise TaxRuleError("This filing package already has a submission receipt.")
            record["status"] = "submitted"
            record["amount"] = None
        else:
            if package["sha256"] not in self._filing_receipts:
                raise TaxRuleError("A submission receipt is required before recording payment.")
            normalized_amount = self.normalize_payment_amount(amount)
            paid = Decimal(normalized_amount)
            liability = Decimal(self.filing_summary(package["jurisdiction"], package["period"])["total_tax_due"])
            prior_paid = sum((Decimal(item["amount"]) for item in self._filing_receipts[package["sha256"]]
                              if item["action"] == "payment" and item["receipt_id"] != receipt_key), Decimal("0"))
            if prior_paid + paid > liability:
                raise TaxRuleError("Recorded tax payments cannot exceed the package liability.")
            record["amount"] = normalized_amount
            record["status"] = "paid" if prior_paid + paid == liability else "partially_paid"
        if ledger_command_id is not None:
            record["ledger_command_id"] = ledger_command_id.strip()
        if prior is not None:
            prior_record = dict(prior["record"])
            for field in ("ledger_generation", "ledger_payload_hash", "ledger_transaction_id",
                          "ledger_command", "ledger_request_hash"):
                prior_record.pop(field, None)
            if prior_record != record:
                raise TaxRuleError("Filing receipt ID was reused with changed details.")
        return MappingProxyType(record)

    _REVIEW_FIELDS = {"review_id", "action", "package_sha256", "jurisdiction", "period",
                      "actor", "occurred_on", "note"}

    @classmethod
    def _checked_review_event(cls, event):
        if not isinstance(event, Mapping) or set(event) != cls._REVIEW_FIELDS:
            raise TaxRuleError("Filing review event has an unsupported shape.")
        values = dict(event)
        if values["action"] not in {"prepared", "approved", "rejected"}:
            raise TaxRuleError("Filing review action must be prepared, approved or rejected.")
        for field in ("review_id", "actor", "jurisdiction", "period"):
            if not isinstance(values[field], str) or not values[field].strip():
                raise TaxRuleError("Filing review ID, user, jurisdiction and period are required.")
        if (not isinstance(values["package_sha256"], str) or
                not re.fullmatch(r"[0-9a-f]{64}", values["package_sha256"])):
            raise TaxRuleError("Filing review must name a package digest.")
        try:
            date.fromisoformat(values["occurred_on"])
        except (TypeError, ValueError) as error:
            raise TaxRuleError("Filing review date must use YYYY-MM-DD.") from error
        note = values["note"]
        if note is not None and (not isinstance(note, str) or not note.strip()):
            raise TaxRuleError("Filing review note must be nonempty when supplied.")
        if values["action"] == "rejected" and note is None:
            raise TaxRuleError("A rejected filing package needs a note saying what to fix.")
        return MappingProxyType(values)

    @staticmethod
    def _check_review_sequence(history, event):
        last = history[-1] if history else None
        if last is not None and (event["jurisdiction"], event["period"]) != (
                last["jurisdiction"], last["period"]):
            raise TaxRuleError("Filing review does not match the prepared package.")
        if last is not None and date.fromisoformat(event["occurred_on"]) < date.fromisoformat(last["occurred_on"]):
            raise TaxRuleError("A filing review step cannot be dated before the step it follows.")
        if event["action"] == "prepared":
            # A rejected package may be sent back for review once the preparer
            # has rechecked it; an approved or waiting package may not.
            if last is not None and last["action"] != "rejected":
                raise TaxRuleError("This filing package was already sent for review.")
            return
        if last is None or last["action"] != "prepared":
            raise TaxRuleError("A filing package must be prepared before it is reviewed.")
        if event["actor"].casefold() == last["actor"].casefold():
            raise TaxRuleError("The person who prepared a filing package cannot also review it.")

    def _current_package(self, package):
        if not isinstance(package, MappingProxyType) or set(package) != {
                "jurisdiction", "period", "sha256", "content"}:
            raise TaxRuleError("A generated Aera filing package is required.")
        current = self.filing_package(package["jurisdiction"], package["period"])
        if dict(current) != dict(package):
            raise TaxRuleError("Filing package is stale; regenerate and review it.")
        return current

    def _record_review(self, package, action, review_id, actor, occurred_on, note):
        current = self._current_package(package)
        if type(occurred_on) is not date:
            raise TaxRuleError("Filing review date is required.")
        event = self._checked_review_event({
            "review_id": review_id.strip() if isinstance(review_id, str) else review_id,
            "action": action, "package_sha256": current["sha256"],
            "jurisdiction": current["jurisdiction"], "period": current["period"],
            "actor": actor.strip() if isinstance(actor, str) else actor,
            "occurred_on": occurred_on.isoformat(),
            "note": note.strip() if isinstance(note, str) and note.strip() else note})
        for history in self._filing_reviews.values():
            for prior in history:
                if prior["review_id"] == event["review_id"]:
                    if dict(prior) != dict(event):
                        raise TaxRuleError("Filing review ID was reused with changed details.")
                    return prior
        history = list(self._filing_reviews.get(current["sha256"], ()))
        self._check_review_sequence(history, event)
        history.append(event)
        self._filing_reviews[current["sha256"]] = tuple(history)
        return event

    @_durable_tax_mutation
    def prepare_filing_for_review(self, package, *, review_id, preparer, occurred_on, note=None):
        """Send one exact filing package to a second person for review."""
        return self._record_review(package, "prepared", review_id, preparer, occurred_on, note)

    @_durable_tax_mutation
    def review_filing_package(self, package, *, review_id, reviewer, decision, occurred_on, note=None):
        """Approve or reject a prepared package. Any later change makes a new package."""
        if decision not in {"approved", "rejected"}:
            raise TaxRuleError("Review decision must be approved or rejected.")
        return self._record_review(package, decision, review_id, reviewer, occurred_on, note)

    def filing_review_status(self, package):
        """Where one package stands: not prepared, awaiting review, approved or rejected."""
        current = self._current_package(package)
        history = self._filing_reviews.get(current["sha256"], ())
        if not history:
            status = "not_prepared"
        elif history[-1]["action"] == "prepared":
            status = "awaiting_review"
        else:
            status = history[-1]["action"]
        return MappingProxyType({"status": status, "package_sha256": current["sha256"],
                                 "history": tuple(history)})

    @staticmethod
    def normalize_payment_amount(amount):
        paid = _decimal(amount, "Tax payment")
        if paid == 0 or paid.quantize(Decimal("0.01")) != paid:
            raise TaxRuleError("Tax payment must be positive and use cent precision.")
        return format(paid, ".2f")

    @_durable_tax_mutation
    def record_filing_receipt(self, package, *, action, receipt_id, actor,
                              occurred_on, approved, amount=None,
                              external_reference=None, ledger_receipt=None,
                              ledger_command=None, ledger_request_hash=None):
        """Retain approved filing evidence and an optional matching Aera posting receipt."""
        ledger_command_id = None
        if ledger_receipt is not None:
            from .storage import Receipt
            if not isinstance(ledger_receipt, Receipt):
                raise TaxRuleError("A native company posting receipt is required.")
            ledger_command_id = ledger_receipt.command_id
            if (type(ledger_receipt.generation) is not int or ledger_receipt.generation < 1
                    or not isinstance(ledger_receipt.payload_hash, str)
                    or len(ledger_receipt.payload_hash) != 64
                    or not isinstance(ledger_receipt.native_transaction_id, str)
                    or not ledger_receipt.native_transaction_id.strip()):
                raise TaxRuleError("Native tax-payment posting receipt is invalid.")
            if not isinstance(ledger_command, Mapping) or not isinstance(ledger_request_hash, str):
                raise TaxRuleError("Exact ledger command and request hash are required for reconciliation.")
            ledger_command = dict(ledger_command)
            canonical_command = json.dumps(ledger_command, ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":")).encode("utf-8")
            if (hashlib.sha256(canonical_command).hexdigest() != ledger_request_hash or
                    ledger_command.get("command_id") != ledger_receipt.command_id):
                raise TaxRuleError("Tax-payment ledger command does not match its native receipt.")
        receipt = self.validate_filing_receipt(
            package, action=action, receipt_id=receipt_id, actor=actor,
            occurred_on=occurred_on, approved=approved, amount=amount,
            external_reference=external_reference, ledger_command_id=ledger_command_id)
        receipt_key = receipt["receipt_id"]
        prior = self._filing_receipt_sources.get(receipt_key)
        record = dict(receipt)
        if ledger_receipt is not None:
            record.update({"ledger_generation": ledger_receipt.generation,
                           "ledger_payload_hash": ledger_receipt.payload_hash,
                           "ledger_transaction_id": ledger_receipt.native_transaction_id,
                           "ledger_command": json.loads(json.dumps(
                               dict(ledger_command), ensure_ascii=False, sort_keys=True)),
                           "ledger_request_hash": ledger_request_hash})
        receipt_digest = hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True,
                                                   separators=(",", ":")).encode("utf-8")).hexdigest()
        if prior is not None:
            if prior["digest"] != receipt_digest:
                raise TaxRuleError("Filing receipt ID was reused with changed details.")
            return prior["record"]
        frozen = MappingProxyType(record)
        self._filing_receipt_sources[receipt_key] = {"digest": receipt_digest, "record": frozen}
        self._filing_receipts.setdefault(package["sha256"], []).append(frozen)
        return frozen

    @_durable_tax_mutation
    def add_nexus(self, jurisdiction, effective_on, source_id):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(effective_on, date):
            raise TaxRuleError("Jurisdiction and nexus effective date are required.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Nexus evidence source ID is required.")
        jurisdiction_key = jurisdiction.strip()
        if any(item.effective_on == effective_on for item in self._nexus.get(jurisdiction_key, ())):
            raise TaxRuleError("Nexus evidence already exists for this jurisdiction and effective date.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        nexus = TaxNexus(jurisdiction_key, effective_on, source_id.strip())
        self._nexus.setdefault(nexus.jurisdiction, []).append(nexus)
        self._nexus[nexus.jurisdiction].sort(key=lambda item: item.effective_on)
        self._sources.add(source_key)
        return nexus

    @_durable_tax_mutation
    def add_filing_rule(self, jurisdiction, frequency, effective_on, *,
                        due_month_offset, due_day, roll_weekends, source_id):
        """Register a sourced deadline rule; no jurisdiction calendar is assumed."""
        if not isinstance(jurisdiction, str) or not jurisdiction.strip():
            raise TaxRuleError("Filing-rule jurisdiction is required.")
        if not isinstance(frequency, str) or frequency not in {"monthly", "quarterly", "annual"}:
            raise TaxRuleError("Filing frequency must be monthly, quarterly, or annual.")
        if type(effective_on) is not date:
            raise TaxRuleError("Filing-rule effective date is required.")
        if (isinstance(due_month_offset, bool) or not isinstance(due_month_offset, int)
                or not 0 <= due_month_offset <= 12):
            raise TaxRuleError("Due-month offset must be an integer from zero through twelve.")
        if due_day is not None and (isinstance(due_day, bool) or not isinstance(due_day, int)
                                    or not 1 <= due_day <= 31):
            raise TaxRuleError("Due day must be a calendar day from 1 through 31 or month end.")
        if type(roll_weekends) is not bool:
            raise TaxRuleError("Weekend adjustment must be an explicit boolean.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Filing-rule source ID is required.")
        jurisdiction_key, source_key = jurisdiction.strip(), source_id.strip()
        rules = self._filing_rules.get(jurisdiction_key, ())
        if any(rule.effective_on == effective_on for rule in rules):
            raise TaxRuleError("A filing rule already exists for this jurisdiction and effective date.")
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        rule = TaxFilingRule(jurisdiction_key, frequency, effective_on,
                             due_month_offset, due_day, roll_weekends, source_key)
        self._filing_rules.setdefault(jurisdiction_key, []).append(rule)
        self._filing_rules[jurisdiction_key].sort(key=lambda item: item.effective_on)
        self._sources.add(source_key)
        return rule

    @_durable_tax_mutation
    def add_calendar_closure(self, jurisdiction, closed_on, source_id):
        """Record an explicitly sourced closure date for deadline rollover."""
        if not isinstance(jurisdiction, str) or not jurisdiction.strip():
            raise TaxRuleError("Calendar-closure jurisdiction is required.")
        if type(closed_on) is not date:
            raise TaxRuleError("Calendar-closure date is required.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Calendar-closure evidence source ID is required.")
        jurisdiction_key, source_key = jurisdiction.strip(), source_id.strip()
        closures = self._calendar_closures.get(jurisdiction_key, ())
        if any(item.closed_on == closed_on for item in closures):
            raise TaxRuleError("Calendar closure already exists for this jurisdiction and date.")
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        closure = TaxCalendarClosure(jurisdiction_key, closed_on, source_key)
        for filing in self._filings.values():
            if filing.jurisdiction != jurisdiction_key:
                continue
            current = self._filing_deadline(jurisdiction_key, filing.period)
            proposed = self._filing_deadline(jurisdiction_key, filing.period,
                                             additional_closure=closure)
            if proposed != current:
                raise TaxRuleError("Calendar closure would revise an already recorded filing deadline.")
        self._calendar_closures.setdefault(jurisdiction_key, []).append(closure)
        self._calendar_closures[jurisdiction_key].sort(key=lambda item: item.closed_on)
        self._sources.add(source_key)
        return closure

    def filing_due_date(self, jurisdiction, period):
        due_on, _, _ = self._filing_deadline(jurisdiction, period)
        if due_on is None:
            raise TaxRuleError("No sourced filing calendar is configured for this period.")
        return due_on

    def _filing_deadline(self, jurisdiction, period, *, additional_closure=None):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip():
            raise TaxRuleError("Filing jurisdiction is required.")
        frequency, period_start, period_end = _period_details(period)
        rules = [rule for rule in self._filing_rules.get(jurisdiction.strip(), ())
                 if rule.effective_on <= period_start]
        if not rules:
            return None, None, ()
        rule = rules[-1]
        if rule.frequency != frequency:
            raise TaxRuleError("Filing period frequency does not match the sourced filing calendar.")
        month_index = period_end.year * 12 + period_end.month - 1 + rule.due_month_offset
        year, month_zero = divmod(month_index, 12)
        month = month_zero + 1
        due_day = min(rule.due_day or monthrange(year, month)[1], monthrange(year, month)[1])
        try:
            due_on = date(year, month, due_day)
        except ValueError as error:
            raise TaxRuleError("Filing deadline is outside the supported calendar range.") from error
        closure_map = {item.closed_on: item.source_id
                       for item in self._calendar_closures.get(jurisdiction.strip(), ())}
        if (additional_closure is not None
                and additional_closure.jurisdiction == jurisdiction.strip()):
            closure_map[additional_closure.closed_on] = additional_closure.source_id
        closure_sources = []
        if rule.roll_weekends:
            while due_on.weekday() >= 5 or due_on in closure_map:
                if due_on in closure_map:
                    closure_sources.append(closure_map[due_on])
                due_on += timedelta(days=1)
        return due_on, rule.source_id, tuple(closure_sources)

    @_durable_tax_mutation
    def add_rule(self, jurisdiction, rule_id, rate_percent, effective_on, source_id=None):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(rule_id, str) or not rule_id.strip():
            raise TaxRuleError("Jurisdiction and rule ID are required.")
        if not isinstance(effective_on, date):
            raise TaxRuleError("Effective date is required.")
        rate = _decimal(rate_percent, "Rate")
        if rate > 100:
            raise TaxRuleError("Rate cannot exceed 100 percent.")
        if source_id is not None and (not isinstance(source_id, str) or not source_id.strip()):
            raise TaxRuleError("Tax rule source ID must be nonempty when supplied.")
        jurisdiction_key = jurisdiction.strip()
        rule_key = rule_id.strip()
        if any(item.rule_id == f"{jurisdiction_key}:{rule_key}"
               for item in self._rules.get(jurisdiction_key, ())):
            raise TaxRuleError("Tax rule ID already exists for this jurisdiction.")
        if any(item.effective_on == effective_on for item in self._rules.get(jurisdiction_key, ())):
            raise TaxRuleError("A tax rule already exists for this jurisdiction and effective date.")
        source_key = source_id.strip() if isinstance(source_id, str) else None
        if source_key is not None and source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        rule = TaxRule(jurisdiction_key, f"{jurisdiction_key}:{rule_key}", format(rate, "f"),
                       effective_on, source_key)
        self._rules.setdefault(rule.jurisdiction, []).append(rule)
        self._rules[rule.jurisdiction].sort(key=lambda item: item.effective_on)
        if source_key is not None:
            self._sources.add(source_key)
        return rule

    def calculate(self, jurisdiction, taxable_amount, on_date, *, exemption_reason=None,
                  require_nexus=False, tax_type="sales"):
        if require_nexus is not True and require_nexus is not False:
            raise TaxRuleError("Nexus requirement must be an explicit boolean.")
        if not isinstance(jurisdiction, str) or not jurisdiction.strip():
            raise TaxRuleError("Jurisdiction is required.")
        jurisdiction_key = jurisdiction.strip()
        if not isinstance(on_date, date):
            raise TaxRuleError("Calculation date is required.")
        amount = _decimal(taxable_amount, "Taxable amount")
        if tax_type not in {"sales", "use"}:
            raise TaxRuleError("Tax type must be sales or use.")
        if require_nexus and not any(item.effective_on <= on_date for item in self._nexus.get(jurisdiction_key, ())):
            raise TaxRuleError("No effective nexus evidence is available for this jurisdiction and date.")
        rules = [rule for rule in self._rules.get(jurisdiction_key, ()) if rule.effective_on <= on_date]
        if not rules:
            raise TaxRuleError("No effective tax rule is available for this jurisdiction and date.")
        rule = rules[-1]
        if exemption_reason is not None and (not isinstance(exemption_reason, str) or not exemption_reason.strip()):
            raise TaxRuleError("Exemption reason must be nonempty.")
        tax = Decimal("0") if exemption_reason else (amount * _decimal(rule.rate_percent, "Rate") / Decimal("100"))
        return TaxResult(format(amount, "f"), format(tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f"),
                         rule.jurisdiction, rule.rule_id, exemption_reason.strip() if exemption_reason else None,
                         tax_type, rule.source_id, on_date)

    @_durable_tax_mutation
    def record_filing(self, jurisdiction, period, liability, payment, filed_on, source_id,
                      *, due_on=None):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(period, str) or not period.strip():
            raise TaxRuleError("Jurisdiction and filing period are required.")
        if not isinstance(filed_on, date) or not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Filing date and source ID are required.")
        liability_value = _decimal(liability, "Liability")
        payment_value = _decimal(payment, "Payment")
        if payment_value > liability_value:
            raise TaxRuleError("Payment cannot exceed filed liability.")
        key = (jurisdiction.strip(), period.strip())
        expected_due, due_source, closure_sources = self._filing_deadline(*key)
        if due_on is not None and type(due_on) is not date:
            raise TaxRuleError("Filing due date must be a calendar date.")
        if (due_on is not None and expected_due is None) or (
                due_on is not None and due_on != expected_due):
            raise TaxRuleError("Filing due date does not match its sourced calendar rule.")
        due_on = expected_due
        if key in self._filings:
            raise TaxRuleError("A filing already exists for this jurisdiction and period.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        filing = TaxFiling(key[0], key[1], format(liability_value, "f"), format(payment_value, "f"),
                            filed_on, source_key, "paid" if payment_value == liability_value else "filed",
                            due_on=due_on, due_source_id=due_source,
                            due_adjustment_source_ids=closure_sources)
        self._filings[key] = filing
        self._filing_history[key] = (filing,)
        self._sources.add(source_key)
        return filing

    @_durable_tax_mutation
    def record_filing_batch(self, filings):
        """Record multiple tax filings atomically."""
        if not isinstance(filings, (tuple, list)) or not filings:
            raise TaxRuleError("A nonempty filing batch is required.")
        required = {"jurisdiction", "period", "liability", "payment", "filed_on", "source_id"}
        allowed = required | {"due_on"}
        original_filings = dict(self._filings)
        original_history = dict(self._filing_history)
        original_sources = set(self._sources)
        try:
            recorded = []
            for values in filings:
                if not isinstance(values, dict) or not required <= set(values) or set(values) - allowed:
                    raise TaxRuleError("Filing batch fields are invalid.")
                recorded.append(self.record_filing(values["jurisdiction"], values["period"],
                                                   values["liability"], values["payment"],
                                                   values["filed_on"], values["source_id"],
                                                   due_on=values.get("due_on")))
        except Exception:
            self._filings = original_filings
            self._filing_history = original_history
            self._sources = original_sources
            raise
        return tuple(recorded)

    def filing_history(self, jurisdiction, period):
        key = (jurisdiction.strip() if isinstance(jurisdiction, str) else jurisdiction,
               period.strip() if isinstance(period, str) else period)
        if key not in self._filing_history:
            raise TaxRuleError("Tax filing was not found.")
        return tuple(self._filing_history[key])

    @_durable_tax_mutation
    def amend_filing(self, jurisdiction, period, liability, payment, filed_on, source_id,
                     *, corrects_source_id, due_on=None):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(period, str) or not period.strip():
            raise TaxRuleError("Jurisdiction and filing period are required.")
        key = (jurisdiction.strip(), period.strip())
        original = self._filings.get(key)
        if original is None:
            raise TaxRuleError("Tax filing was not found.")
        corrected_source = (corrects_source_id.strip()
                            if isinstance(corrects_source_id, str)
                            else corrects_source_id)
        if corrected_source != original.source_id:
            raise TaxRuleError("Amendment must identify the current filing source.")
        if not isinstance(filed_on, date) or not isinstance(source_id, str) or not source_id.strip():
            raise TaxRuleError("Filing date and source ID are required.")
        liability_value = _decimal(liability, "Liability")
        payment_value = _decimal(payment, "Payment")
        if payment_value > liability_value:
            raise TaxRuleError("Payment cannot exceed filed liability.")
        expected_due, due_source, closure_sources = self._filing_deadline(*key)
        if due_on is not None and type(due_on) is not date:
            raise TaxRuleError("Filing due date must be a calendar date.")
        if (due_on is not None and expected_due is None) or (
                due_on is not None and due_on != expected_due):
            raise TaxRuleError("Filing due date does not match its sourced calendar rule.")
        due_on = expected_due
        source_key = source_id.strip()
        if source_key in self._sources:
            raise TaxRuleError("Tax source ID was already recorded.")
        amended = TaxFiling(key[0], key[1], format(liability_value, "f"),
                            format(payment_value, "f"), filed_on, source_key,
                            "paid" if payment_value == liability_value else "filed",
                            original.source_id, due_on, due_source, closure_sources)
        self._filings[key] = amended
        self._filing_history[key] = self._filing_history[key] + (amended,)
        self._sources.add(source_key)
        return amended
