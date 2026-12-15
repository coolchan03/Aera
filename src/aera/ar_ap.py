"""Operational AR/AP documents and settlement lineage, without ledger posting."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from types import MappingProxyType
from collections.abc import Mapping
from contextlib import closing
import json
import sqlite3
from .provenance import content_hash
from .models import PostingCommand, SplitInput


class DocumentError(ValueError):
    pass


class SQLiteArApStore:
    """Persist a complete AR/AP book snapshot with integrity and revision checks."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS ar_ap_state ("
                        "book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)"
                    )
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise DocumentError("Durable AR/AP storage could not be opened.") from error

    @staticmethod
    def _encode(value):
        payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             sort_keys=True, separators=(",", ":"))
        return content_hash(value), payload

    def load(self, book_id="default"):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT revision, payload_hash, payload FROM ar_ap_state WHERE book_id = ?",
                    (book_id,)).fetchone()
            if row is None:
                return None
            revision, digest, payload = row
            value = json.loads(payload)
            if content_hash(value) != digest:
                raise DocumentError("Durable AR/AP snapshot failed its integrity check.")
            return revision, value
        except DocumentError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise DocumentError("Durable AR/AP snapshot could not be read.") from error

    def save(self, book_id, expected_revision, value):
        digest, payload = self._encode(value)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM ar_ap_state WHERE book_id = ?", (book_id,)).fetchone()
                    current = row[0] if row is not None else 0
                    if current != expected_revision:
                        raise DocumentError("AR/AP book changed since it was loaded; reload before saving.")
                    next_revision = current + 1
                    connection.execute(
                        "INSERT INTO ar_ap_state(book_id, revision, payload_hash, payload) "
                        "VALUES (?, ?, ?, ?) ON CONFLICT(book_id) DO UPDATE SET "
                        "revision = excluded.revision, payload_hash = excluded.payload_hash, "
                        "payload = excluded.payload",
                        (book_id, next_revision, digest, payload))
            return next_revision
        except DocumentError:
            raise
        except sqlite3.Error as error:
            raise DocumentError("Durable AR/AP snapshot could not be saved.") from error


def _amount(value, label):
    if not isinstance(value, str):
        raise DocumentError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise DocumentError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise DocumentError(f"{label} must be positive and finite.")
    return amount


def _fee(value):
    if not isinstance(value, str):
        raise DocumentError("Settlement fee must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise DocumentError("Settlement fee is invalid.") from error
    if not amount.is_finite() or amount < 0:
        raise DocumentError("Settlement fee must be nonnegative and finite.")
    return amount


def _format(value):
    return format(value, "f")


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _plain(value):
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


@dataclass
class Document:
    kind: str
    document_id: str
    counterparty_id: str
    original_amount: str
    balance: str
    status: str
    posting_required: bool
    due_date: date | None = None
    source_id: str | None = None
    project_id: str | None = None
    cost_code: str | None = None
    subtotal: str | None = None
    tax_amount: str = "0.00"
    lines: tuple = ()
    tax_source_ids: tuple = ()


class ArApBook:
    _KINDS = {"invoice", "bill", "credit", "refund", "estimate", "purchase_order"}

    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLiteArApStore):
            raise DocumentError("AR/AP storage must use SQLiteArApStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise DocumentError("AR/AP book identity is required.")
        self._store = store
        self._book_id = book_id.strip()
        self._revision = 0
        self._stale = False
        self._documents = {}
        self._payments = []
        self._fees = {}
        self._settlement_types = {}
        self._credit_sources = {}
        self._review_notes = {}
        self._reversals = {}
        self._source_ids = set()
        self._payment_allocations = {}
        self._ledger_receipts = {}
        self._conversions = {}
        self._posting_intents = {}
        self._approval_policies = {}
        self._document_approvals = {}
        self._collection_events = {}
        if store is not None:
            saved = store.load(self._book_id)
            if saved is None and not create:
                raise DocumentError("Durable AR/AP book was not found.")
            if saved is not None:
                self._revision, payload = saved
                self._restore(payload)

    def _payload(self):
        def document_value(document):
            return {"kind": document.kind, "document_id": document.document_id,
                    "counterparty_id": document.counterparty_id,
                    "original_amount": document.original_amount, "balance": document.balance,
                    "status": document.status, "posting_required": document.posting_required,
                    "due_date": document.due_date.isoformat() if document.due_date else None,
                    "source_id": document.source_id, "project_id": document.project_id,
                    "cost_code": document.cost_code, "subtotal": document.subtotal,
                    "tax_amount": document.tax_amount, "lines": [dict(line) for line in document.lines],
                    "tax_source_ids": list(document.tax_source_ids)}
        return {"documents": [document_value(self._documents[key]) for key in sorted(self._documents)],
                "payments": [list(item) for item in self._payments],
                "fees": {key: _format(value) for key, value in self._fees.items()},
                "settlement_types": dict(self._settlement_types),
                "credit_sources": dict(self._credit_sources),
                "review_notes": {key: [dict(note) for note in notes]
                                 for key, notes in self._review_notes.items()},
                "reversals": {key: dict(value) for key, value in self._reversals.items()},
                "source_ids": sorted(self._source_ids),
                "ledger_receipts": {key: _plain(value) for key, value in self._ledger_receipts.items()},
                "conversions": {key: _plain(value) for key, value in self._conversions.items()},
                "posting_intents": {key: _plain(value) for key, value in self._posting_intents.items()},
                "approval_policies": {key: _plain(value) for key, value in self._approval_policies.items()},
                "document_approvals": {key: _plain(value) for key, value in self._document_approvals.items()},
                "collection_events": {key: [_plain(event) for event in events]
                                      for key, events in self._collection_events.items()},
                "payment_allocations": {
                    key: {"digest": value["digest"], "receipt": _plain(value["receipt"])}
                    for key, value in self._payment_allocations.items()}}

    def _restore(self, payload):
        expected = {"documents", "payments", "fees", "settlement_types", "review_notes",
                    "reversals", "source_ids", "payment_allocations", "ledger_receipts"}
        optional = {"conversions", "posting_intents", "approval_policies",
                    "document_approvals", "collection_events", "credit_sources"}
        if (not isinstance(payload, dict) or not expected <= set(payload) or
                set(payload) - expected - optional):
            raise DocumentError("Durable AR/AP snapshot has an unsupported shape.")
        try:
            for value in payload["documents"]:
                if not isinstance(value, dict) or set(value) != {
                        "kind", "document_id", "counterparty_id", "original_amount", "balance",
                        "status", "posting_required", "due_date", "source_id", "project_id",
                        "cost_code", "subtotal", "tax_amount", "lines", "tax_source_ids"}:
                    raise ValueError
                due_date = date.fromisoformat(value["due_date"]) if value["due_date"] else None
                document = Document(value["kind"], value["document_id"], value["counterparty_id"],
                                    value["original_amount"], value["balance"], value["status"],
                                    value["posting_required"], due_date, value["source_id"],
                                    value["project_id"], value["cost_code"], value["subtotal"],
                                    value["tax_amount"], tuple(_freeze(line) for line in value["lines"]),
                                    tuple(value["tax_source_ids"]))
                if (document.document_id in self._documents or document.kind not in self._KINDS or
                        type(document.posting_required) is not bool or
                        (document.posting_required == (document.kind in {"estimate", "purchase_order"}))):
                    raise ValueError
                original, balance = Decimal(document.original_amount), Decimal(document.balance)
                if not original.is_finite() or not balance.is_finite() or not 0 <= balance <= original:
                    raise ValueError
                self._documents[document.document_id] = document
            self._payments = [tuple(item) for item in payload["payments"]]
            self._fees = {key: Decimal(value) for key, value in payload["fees"].items()}
            self._settlement_types = dict(payload["settlement_types"])
            self._credit_sources = dict(payload.get("credit_sources", {}))
            if set(self._credit_sources) != {
                    key for key, kind in self._settlement_types.items() if kind == "credit"}:
                raise ValueError
            self._review_notes = {key: [dict(note) for note in notes]
                                  for key, notes in payload["review_notes"].items()}
            self._reversals = {key: dict(value) for key, value in payload["reversals"].items()}
            self._source_ids = set(payload["source_ids"])
            self._ledger_receipts = {key: dict(value)
                                     for key, value in payload["ledger_receipts"].items()}
            self._conversions = {key: dict(value)
                                 for key, value in payload.get("conversions", {}).items()}
            self._posting_intents = {key: dict(value)
                                     for key, value in payload.get("posting_intents", {}).items()}
            self._approval_policies = {key: dict(value)
                                       for key, value in payload.get("approval_policies", {}).items()}
            self._document_approvals = {key: dict(value)
                                        for key, value in payload.get("document_approvals", {}).items()}
            self._collection_events = {
                key: [dict(event) for event in events]
                for key, events in payload.get("collection_events", {}).items()}
            self._payment_allocations = {
                key: {"digest": value["digest"],
                      "receipt": _freeze(value["receipt"])}
                for key, value in payload["payment_allocations"].items()}
            if len(self._source_ids) != len(payload["source_ids"]):
                raise ValueError
            if (set(self._fees) != {source for _, source, _ in self._payments} or
                    set(self._settlement_types) != set(self._fees) or
                    set(self._review_notes) - set(self._documents) or
                    set(self._payment_allocations) - self._source_ids or
                    any(key != value.get("event_id") for key, value in self._ledger_receipts.items()) or
                    any(key != value.get("source_document_id") for key, value in self._conversions.items()) or
                    any(key != value.get("event_id") for key, value in self._posting_intents.items()) or
                    set(self._ledger_receipts) - set(self._posting_intents) or
                    set(self._document_approvals) - set(self._documents) or
                    set(self._collection_events) - set(self._documents) or
                    any(key != value.get("kind") for key, value in self._approval_policies.items())):
                raise ValueError
            for key, value in self._ledger_receipts.items():
                intent = self._posting_intents[key]
                if (value.get("command_id") != intent.get("command_id") or
                        value.get("request_hash") != intent.get("request_hash") or
                        value.get("event_type") != intent.get("event_type")):
                    raise ValueError
                if value.get("event_type") == "customer_payment_reversal":
                    payment_id = value.get("payment_id")
                    reversal_source = value.get("reversal_source_id")
                    intent_reversal_source = intent.get("reversal_source_id")
                    payment = self._payment_allocations.get(payment_id)
                    original = self._ledger_receipts.get(f"customer-payment:{payment_id}")
                    reversal_rows = [row for row in self._reversals.values()
                                     if row.get("customer_payment_id") == payment_id and
                                     row.get("payment_reversal_source_id") == reversal_source]
                    if (not isinstance(reversal_source, str) or not reversal_source or
                            reversal_source != intent_reversal_source or payment is None or
                            intent.get("payment_id") != payment_id or
                            original is None or original.get("event_type") != "customer_payment" or
                            {row["source_id"] for row in reversal_rows} != {
                                row["source_id"] for row in payment["receipt"]["allocations"]} or
                            self._posting_intents[original["event_id"]].get("company_id") !=
                                intent.get("company_id") or
                            original.get("currency") != value.get("currency")):
                        raise ValueError
                    expected = sorted((item["account_id"], -Decimal(item["value"]))
                                      for item in original["splits"])
                    actual = sorted((item["account_id"], Decimal(item["value"]))
                                    for item in value.get("splits", ()))
                    if actual != expected:
                        raise ValueError
                elif value.get("event_type") == "credit":
                    document = self._documents.get(value.get("document_id"))
                    if (document is None or document.kind != "credit" or
                            intent.get("document_id") != document.document_id or
                            value.get("event_id") != f"credit:{document.document_id}"):
                        raise ValueError
                elif value.get("event_type") == "customer_refund":
                    payment_id = value.get("payment_id")
                    settlement = next((row for row in self._payments if row[1] == payment_id), None)
                    document = self._documents.get(settlement[0]) if settlement else None
                    credit_receipt = (self._ledger_receipts.get(f"credit:{document.document_id}")
                                      if document is not None else None)
                    credit_intent = (self._posting_intents.get(credit_receipt.get("event_id"))
                                     if credit_receipt is not None else None)
                    if (not isinstance(payment_id, str) or not payment_id or settlement is None or
                            self._settlement_types.get(payment_id) != "refund" or
                            document is None or document.kind != "credit" or
                            credit_receipt is None or credit_intent is None or
                            credit_intent.get("company_id") != intent.get("company_id") or
                            credit_receipt.get("currency") != value.get("currency") or
                            intent.get("payment_id") != payment_id or
                            intent.get("document_id") != document.document_id or
                            value.get("document_id") != document.document_id or
                            value.get("event_id") != f"customer-refund:{payment_id}"):
                        raise ValueError
                elif "reversal_source_id" in value or "reversal_source_id" in intent:
                    raise ValueError
                if "splits" in value:
                    splits = value["splits"]
                    posted_on = value.get("posted_on")
                    if (not isinstance(posted_on, str) or
                            date.fromisoformat(posted_on).isoformat() != posted_on or
                            posted_on != intent.get("posted_on") or
                            not isinstance(value.get("currency"), str) or
                            not value["currency"].strip() or
                            not isinstance(splits, list) or len(splits) < 2 or
                            any(not isinstance(split, dict) or set(split) != {
                                "account_id", "value", "memo"} or
                                not isinstance(split["account_id"], str) or
                                not split["account_id"].strip() or
                                not isinstance(split["memo"], str) or
                                not isinstance(split["value"], str) or
                                not Decimal(split["value"]).is_finite()
                                for split in splits) or
                            sum((Decimal(split["value"]) for split in splits), Decimal("0")) != 0):
                        raise ValueError
            used = {document.source_id for document in self._documents.values()
                    if document.source_id is not None}
            used.update(source for _, source, _ in self._payments)
            used.update(self._reversals)
            used.update(value["reversal_source_id"] for value in self._reversals.values())
            used.update(note["source_id"] for notes in self._review_notes.values()
                        for note in notes if note.get("source_id") is not None)
            used.update(self._payment_allocations)
            line_sources = [line["source_id"] for document in self._documents.values()
                            for line in document.lines]
            used.update(line_sources)
            used.update(version["source_id"] for policy in self._approval_policies.values()
                        for version in policy["versions"])
            used.update(event["source_id"] for approval in self._document_approvals.values()
                        for event in approval["history"] if event.get("source_id") is not None)
            used.update(event["source_id"] for approval in self._document_approvals.values()
                        for event in approval.get("reminders", []))
            used.update(event["source_id"] for events in self._collection_events.values()
                        for event in events)
            if len(line_sources) != len(set(line_sources)):
                raise ValueError
            if not used <= self._source_ids:
                raise ValueError
            for target_id, source, _ in self._payments:
                if source in self._credit_sources:
                    credit = self._documents[self._credit_sources[source]]
                    target = self._documents[target_id]
                    if (credit.kind != "credit" or target.kind not in {"invoice", "bill"} or
                            credit.counterparty_id != target.counterparty_id or self._fees[source] != 0):
                        raise ValueError
            for document in self._documents.values():
                original = Decimal(document.original_amount)
                settled = sum((Decimal(amount) for doc_id, source_id, amount in self._payments
                               if source_id not in self._reversals and
                               document.document_id in (doc_id, self._credit_sources.get(source_id))),
                              Decimal("0"))
                expected_balance = original - settled
                if (expected_balance < 0 or expected_balance != Decimal(document.balance) or
                        document.status != ("open" if settled == 0 else
                                            "paid" if expected_balance == 0 else "partially_paid")):
                    raise ValueError
            for document_id, source_id, amount in self._payments:
                if (document_id not in self._documents or source_id not in self._fees or
                        source_id not in self._settlement_types or Decimal(amount) <= 0 or
                        self._settlement_types[source_id] not in {"payment", "deposit", "refund", "credit"}):
                    raise ValueError
            for document_id, notes in self._review_notes.items():
                if any(note.get("document_id") != document_id or not note.get("text") or
                       not note.get("actor") or note.get("sequence") != index
                       for index, note in enumerate(notes, start=1)):
                    raise ValueError
            for document_id, events in self._collection_events.items():
                document = self._documents[document_id]
                if (document.kind != "invoice" or not events or
                        any(set(event) != {"source_id", "contacted_on", "actor_id", "method",
                                           "outcome", "next_follow_up_on"} or
                            not isinstance(event["source_id"], str) or not event["source_id"].strip() or
                            not isinstance(event["actor_id"], str) or not event["actor_id"].strip() or
                            event["method"] not in {"email", "phone", "letter", "portal"} or
                            event["outcome"] not in {"reached", "left_message", "no_response",
                                                     "dispute", "promise_to_pay"} or
                            type(date.fromisoformat(event["contacted_on"])) is not date or
                            (document.due_date is None or
                             date.fromisoformat(event["contacted_on"]) <= document.due_date) or
                            (event["next_follow_up_on"] is not None and
                             date.fromisoformat(event["next_follow_up_on"]) <
                             date.fromisoformat(event["contacted_on"]))
                            for event in events) or
                        len({event["source_id"] for event in events}) != len(events)):
                    raise ValueError
            for document_id, document in self._documents.items():
                if document.source_id is not None and document.source_id in {
                        source for _, source, _ in self._payments}:
                    raise ValueError
                if document.lines:
                    if (document.kind not in {"invoice", "bill", "credit", "purchase_order"} or
                            sum((Decimal(line["subtotal"]) for line in document.lines), Decimal("0")) !=
                            Decimal(document.subtotal) or
                            sum((Decimal(line["tax"]) for line in document.lines), Decimal("0")) !=
                            Decimal(document.tax_amount) or
                            Decimal(document.original_amount) != Decimal(document.subtotal) +
                            (Decimal(document.tax_amount) if document.kind in {"invoice", "credit"} else Decimal("0")) or
                            (document.kind in {"bill", "purchase_order"} and
                             Decimal(document.tax_amount) != 0)):
                        raise ValueError
                elif document.kind == "credit" and document.subtotal is not None:
                    if (not Decimal(document.subtotal).is_finite() or
                            not Decimal(document.tax_amount).is_finite() or
                            Decimal(document.subtotal) < 0 or Decimal(document.tax_amount) < 0 or
                            Decimal(document.original_amount) != Decimal(document.subtotal) +
                            Decimal(document.tax_amount)):
                        raise ValueError
            for key, value in self._reversals.items():
                if value.get("credit_id") != self._credit_sources.get(key):
                    raise ValueError
                if (value.get("source_id") != key or value.get("reversal_source_id") not in self._source_ids or
                        not any(source == key and document_id == value.get("document_id") and amount == value.get("amount")
                                for document_id, source, amount in self._payments)):
                    raise ValueError
                if value.get("payment_reversal_source_id") is not None:
                    allocation = next((row for payment in self._payment_allocations.values()
                                       for row in payment["receipt"]["allocations"]
                                       if row["source_id"] == key), None)
                    if (value.get("payment_reversal_source_id") not in self._source_ids or
                            allocation is None or
                            allocation["document_id"] != value.get("document_id") or
                            value.get("customer_payment_id") not in self._payment_allocations or
                            allocation["source_id"] not in {
                                row["source_id"] for row in
                                self._payment_allocations[value["customer_payment_id"]]["receipt"]["allocations"]}):
                        raise ValueError
            for key, value in self._conversions.items():
                source = self._documents.get(key)
                target = self._documents.get(value.get("target_document_id"))
                if (source is None or target is None or source.kind != value.get("source_kind") or
                        target.kind != value.get("target_kind") or
                        source.kind not in {"estimate", "purchase_order"} or
                        target.kind != ("invoice" if source.kind == "estimate" else "bill") or
                        target.source_id != value.get("source_id") or
                        source.original_amount != target.original_amount or
                        source.counterparty_id != target.counterparty_id):
                    raise ValueError
            for kind, policy in self._approval_policies.items():
                if kind not in {"bill", "purchase_order"} or policy.get("kind") != kind or not policy["versions"]:
                    raise ValueError
                for version in policy["versions"]:
                    approvers = version["approver_ids"]
                    required = version["required_approvals"]
                    if (len(approvers) != len(set(approvers)) or
                            type(required) is not int or required < 1 or
                            (approvers and required > len(approvers)) or
                            ("configured_by" in version and
                             (not isinstance(version["configured_by"], str) or
                              not version["configured_by"].strip()))):
                        raise ValueError
            for key, approval in self._document_approvals.items():
                document = self._documents[key]
                if (document.kind not in {"bill", "purchase_order"} or
                        approval.get("document_id") != key or approval.get("kind") != document.kind or
                        approval.get("status") not in {"submitted", "pending_approval", "approved", "rejected"} or
                        not approval.get("submitted_by") or not approval.get("history") or
                        type(approval.get("required_approvals")) is not int or
                        approval["required_approvals"] < 1):
                    raise ValueError
                submitted_on = approval.get("submitted_on")
                if submitted_on is not None and date.fromisoformat(submitted_on).isoformat() != submitted_on:
                    raise ValueError
                reminder_sources = []
                for cycle, event in enumerate(approval.get("reminders", []), start=1):
                    expected_reminder = content_hash({"document_id": key,
                        "submitted_on": approval["submitted_on"], "cycle": cycle})
                    if (event.get("reminder_id") != expected_reminder or
                            not event.get("actor") or not event.get("source_id") or
                            type(event.get("interval_days")) is not int or event["interval_days"] < 1 or
                            date.fromisoformat(event["recorded_on"]).isoformat() != event["recorded_on"]):
                        raise ValueError
                    reminder_sources.append(event["source_id"])
                if len(reminder_sources) != len(set(reminder_sources)):
                    raise ValueError
                actors = [item["approver_id"] for item in approval["approvals"]]
                if (len(actors) != len(set(actors)) or approval["submitted_by"] in actors or
                        any(actor not in {event.get("actor") for event in approval["history"]}
                            for actor in actors)):
                    raise ValueError
                policy = self._approval_policies.get(document.kind)
                version = next((item for item in policy["versions"]
                                if item["source_id"] == approval.get("policy_source_id")), None) if policy else None
                required = version["required_approvals"] if version else 1
                if (approval.get("policy_source_id") != (version["source_id"] if version else None) or
                        approval["required_approvals"] != required):
                    raise ValueError
                expected_status = ("rejected" if approval["history"][-1]["action"] == "rejected" else
                                   "approved" if len(actors) >= required else
                                   "pending_approval" if actors else "submitted")
                if approval["status"] != expected_status:
                    raise ValueError
        except (KeyError, TypeError, ValueError, InvalidOperation) as error:
            raise DocumentError("Durable AR/AP snapshot failed semantic validation.") from error

    def save(self):
        if self._store is None:
            raise DocumentError("This AR/AP book has no durable store.")
        if self._stale:
            raise DocumentError("AR/AP book is stale; reopen it before making further changes.")
        try:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())
        except DocumentError as error:
            if "changed since it was loaded" in str(error):
                self._stale = True
            raise
        return self._revision

    def _atomic(self, operation):
        if self._store is None:
            return operation()
        if self._stale:
            raise DocumentError("AR/AP book is stale; reopen it before making further changes.")
        backup = (self._payload(), self._revision)
        try:
            result = operation()
            self.save()
            return result
        except Exception:
            self._documents.clear()
            self._payments = []
            self._fees = {}
            self._settlement_types = {}
            self._credit_sources = {}
            self._review_notes = {}
            self._reversals = {}
            self._source_ids = set()
            self._payment_allocations = {}
            self._ledger_receipts = {}
            self._conversions = {}
            self._posting_intents = {}
            self._approval_policies = {}
            self._document_approvals = {}
            self._collection_events = {}
            self._revision = backup[1]
            self._restore(backup[0])
            raise

    def create_document(self, kind, document_id, counterparty_id, amount, **options):
        return self._atomic(lambda: self.add_document(
            kind, document_id, counterparty_id, amount, **options))

    def create_itemized_bill(self, bill_id, vendor_id, lines, *, source_id,
                             due_date=None, project_id=None, cost_code=None):
        return self._atomic(lambda: self.add_itemized_bill(
            bill_id, vendor_id, lines, source_id=source_id, due_date=due_date,
            project_id=project_id, cost_code=cost_code))

    def create_itemized_purchase_order(self, purchase_order_id, vendor_id, lines, *, source_id,
                                       due_date=None, project_id=None, cost_code=None):
        return self._atomic(lambda: self.add_itemized_purchase_order(
            purchase_order_id, vendor_id, lines, source_id=source_id, due_date=due_date,
            project_id=project_id, cost_code=cost_code))

    def convert_to_posting_document(self, source_document_id, target_document_id, *,
                                    source_id, due_date=None):
        source_key = (source_document_id.strip() if isinstance(source_document_id, str)
                      else "")
        source = self._documents.get(source_key)
        if source is None or source.kind not in {"estimate", "purchase_order"}:
            raise DocumentError("Only a saved estimate or purchase order can be converted.")
        if source_key in self._conversions:
            raise DocumentError("Nonposting document was already converted.")
        if source.kind == "purchase_order" and (
                self._document_approvals.get(source_key, {}).get("status") != "approved"):
            raise DocumentError("Purchase orders must be approved before conversion to bills.")
        if due_date is not None and not isinstance(due_date, date):
            raise DocumentError("Converted document due date must be a date.")
        target_kind = "invoice" if source.kind == "estimate" else "bill"

        def operation():
            target = self.add_document(
                target_kind, target_document_id, source.counterparty_id,
                source.original_amount, due_date=due_date or source.due_date,
                source_id=source_id,
                project_id=source.project_id if target_kind == "bill" else None,
                cost_code=source.cost_code if target_kind == "bill" else None)
            if source.kind == "purchase_order":
                target.subtotal = source.subtotal
                converted_lines = []
                for line in source.lines:
                    line_source = f"{source_id.strip()}:line:{line['line_number']}"
                    if line_source in self._source_ids:
                        raise DocumentError("Converted purchase-order line source ID was already used.")
                    copied = dict(line)
                    copied["purchase_order_line_source_id"] = line["source_id"]
                    copied["source_id"] = line_source
                    converted_lines.append(_freeze(copied))
                    self._source_ids.add(line_source)
                target.lines = tuple(converted_lines)
            self._conversions[source_key] = {
                "source_document_id": source_key, "source_kind": source.kind,
                "target_document_id": target.document_id, "target_kind": target.kind,
                "source_id": source_id.strip() if isinstance(source_id, str) else source_id,
            }
            return target
        return self._atomic(operation)

    def conversion_snapshot(self, source_document_id):
        key = source_document_id.strip() if isinstance(source_document_id, str) else source_document_id
        value = self._conversions.get(key)
        if value is None:
            raise DocumentError("Nonposting document conversion was not found.")
        return MappingProxyType(dict(value))

    def receive_payment(self, document_id, amount, source_id, *, fee="0.00"):
        return self._atomic(lambda: self.apply_payment(document_id, amount, source_id, fee=fee))

    def record_customer_payment(self, payment_id, customer_id, amount, allocations, *, fee="0.00"):
        return self._atomic(lambda: self.apply_customer_payment(
            payment_id, customer_id, amount, allocations, fee=fee))

    def record_credit_application(self, credit_id, target_id, amount, source_id):
        return self._atomic(lambda: self.apply_credit(credit_id, target_id, amount, source_id))

    def record_settlement_reversal(self, source_id, reversal_source_id):
        return self._atomic(lambda: self.reverse_settlement(source_id, reversal_source_id))

    def record_customer_payment_reversal(self, payment_id, reversal_source_id):
        return self.reverse_customer_payment(payment_id, reversal_source_id)

    def create_taxed_invoice(self, invoice_id, customer_id, on_date, period,
                             sales_tax_book, lines, *, source_id, due_date=None):
        return self._atomic(lambda: self.add_taxed_invoice(
            invoice_id, customer_id, on_date, period, sales_tax_book, lines,
            source_id=source_id, due_date=due_date))

    def record_review_note(self, document_id, text, actor, source_id=None):
        return self._atomic(lambda: self.add_review_note(document_id, text, actor, source_id))

    def _customer_payment_reversal_allocations(self, payment_id, reversal_source_id, command):
        payment = self._payment_allocations.get(payment_id)
        if payment is None:
            raise DocumentError("Payment reversal must reference a saved customer payment.")
        allocations = payment["receipt"]["allocations"]
        reversals = [value for value in self._reversals.values()
                     if value.get("payment_reversal_source_id") == reversal_source_id and
                     value.get("customer_payment_id") == payment_id]
        if {value["source_id"] for value in reversals} != {
                value["source_id"] for value in allocations}:
            raise DocumentError("Every customer payment allocation must be reversed before ledger posting.")
        original = self._ledger_receipts.get(f"customer-payment:{payment_id}")
        if original is None or original.get("event_type") != "customer_payment":
            raise DocumentError("A posted customer payment is required before its reversal.")
        expected_splits = sorted((item["account_id"], -Decimal(item["value"]))
                                 for item in original["splits"])
        actual_splits = sorted((split.account_id, Decimal(split.value)) for split in command.splits)
        if actual_splits != expected_splits:
            raise DocumentError("Customer payment reversal must exactly invert its original ledger splits.")
        return allocations

    def _customer_refund_document(self, payment_id, document_id, command):
        settlement = next((row for row in self._payments if row[1] == payment_id), None)
        document = self._documents.get(document_id)
        if (settlement is None or settlement[0] != document_id or
                self._settlement_types.get(payment_id) != "refund" or
                document is None or document.kind != "credit"):
            raise DocumentError("Customer refund must reference a saved settlement on a credit memo.")
        credit_receipt = self._ledger_receipts.get(f"credit:{document_id}")
        if credit_receipt is None or credit_receipt.get("event_type") != "credit":
            raise DocumentError("Customer refunds require a previously posted credit memo.")
        credit_intent = self._posting_intents.get(credit_receipt["event_id"])
        if (credit_intent is None or credit_intent.get("company_id") != command.company_id or
                credit_receipt.get("currency") != command.currency):
            raise DocumentError("Customer refund and credit memo must match company and currency.")
        return document

    def record_ledger_receipt(self, event_id, command, receipt, *, request_hash,
                              event_type, document_id=None, payment_id=None,
                              reversal_source_id=None):
        """Attach a verified company posting receipt to an AR/AP business event."""
        from .storage import Receipt
        if self._store is None:
            raise DocumentError("Durable AR/AP storage is required for ledger receipts.")
        if (not isinstance(event_id, str) or not event_id.strip() or
                not isinstance(command, PostingCommand) or not isinstance(receipt, Receipt) or
                not isinstance(request_hash, str) or len(request_hash) != 64 or
                type(receipt.generation) is not int or receipt.generation < 1 or
                command.command_id != receipt.command_id or
                not isinstance(event_type, str) or event_type not in {
                    "invoice", "bill", "credit", "customer_payment", "customer_refund",
                    "vendor_payment", "customer_payment_reversal"}):
            raise DocumentError("A matching, successful ledger posting receipt is required.")
        event_key = event_id.strip()
        intent = self._posting_intents.get(event_key)
        if (intent is None or
                (intent["command_id"], intent["request_hash"]) !=
                (command.command_id, request_hash) or
                intent.get("event_type") != event_type or
                intent.get("document_id") != document_id or
                intent.get("payment_id") != payment_id or
                (event_type == "customer_payment_reversal" and
                 (not isinstance(reversal_source_id, str) or
                  intent.get("reversal_source_id") != reversal_source_id.strip())) or
                (event_type != "customer_payment_reversal" and
                 "reversal_source_id" in intent)):
            raise DocumentError("Native ledger receipt has no matching durable posting intent.")
        if event_type in {"invoice", "bill"}:
            expected_kind = event_type
            if document_id not in self._documents or self._documents[document_id].kind != expected_kind:
                raise DocumentError(f"Ledger {event_type} receipt must reference a saved {event_type}.")
        elif event_type == "credit":
            if document_id not in self._documents or self._documents[document_id].kind != "credit":
                raise DocumentError("Ledger credit receipt must reference a saved customer credit memo.")
        elif event_type == "customer_payment" and payment_id not in self._payment_allocations:
            raise DocumentError("Ledger payment receipt must reference a saved customer payment.")
        elif event_type == "vendor_payment" and not any(
                source == payment_id and self._settlement_types.get(source) in {"payment", "deposit"}
                for _, source, _ in self._payments):
            raise DocumentError("Ledger payment receipt must reference a saved vendor settlement.")
        elif event_type == "customer_refund":
            self._customer_refund_document(payment_id, document_id, command)
        elif event_type == "customer_payment_reversal":
            if not isinstance(reversal_source_id, str) or not reversal_source_id.strip():
                raise DocumentError("Customer payment reversal source ID is required.")
            self._customer_payment_reversal_allocations(payment_id, reversal_source_id.strip(), command)
        record = {"event_id": event_key, "event_type": event_type,
                  "document_id": document_id, "payment_id": payment_id,
                  "command_id": receipt.command_id, "generation": receipt.generation,
                  "payload_hash": receipt.payload_hash,
                  "native_transaction_id": receipt.native_transaction_id,
                  "request_hash": request_hash, "posted_on": command.posted_on,
                  "currency": command.currency,
                  "splits": [{"account_id": split.account_id, "value": split.value,
                              "memo": split.memo} for split in command.splits]}
        if event_type == "customer_payment_reversal":
            record["reversal_source_id"] = reversal_source_id.strip()
        existing = getattr(self, "_ledger_receipts", {}).get(event_key)
        if existing is not None:
            if existing != record:
                raise DocumentError("AR/AP ledger event already has a different posting receipt.")
            return MappingProxyType(dict(existing))
        def operation():
            if not hasattr(self, "_ledger_receipts"):
                self._ledger_receipts = {}
            self._ledger_receipts[event_key] = record
            return MappingProxyType(dict(record))
        return self._atomic(operation)

    def begin_ledger_posting(self, event_id, command, request_hash, *, event_type,
                             document_id=None, payment_id=None, reversal_source_id=None):
        """Durably bind a business event to one journal before native mutation."""
        if self._store is None:
            raise DocumentError("Durable AR/AP storage is required for posting intents.")
        if (not isinstance(event_id, str) or not event_id.strip() or
                not isinstance(command, PostingCommand) or
                not isinstance(request_hash, str) or len(request_hash) != 64 or
                any(character not in "0123456789abcdef" for character in request_hash) or
                event_type not in {"invoice", "bill", "credit", "customer_payment",
                                   "customer_refund", "vendor_payment", "customer_payment_reversal"}):
            raise DocumentError("A valid business event and canonical posting request are required.")
        event_key = event_id.strip()
        if event_type in {"invoice", "bill"}:
            document = self._documents.get(document_id)
            if document is None or document.kind != event_type:
                raise DocumentError(f"Posting intent must reference a saved {event_type}.")
        elif event_type == "credit":
            if document_id not in self._documents or self._documents[document_id].kind != "credit":
                raise DocumentError("Posting intent must reference a saved customer credit memo.")
        elif event_type == "customer_payment" and payment_id not in self._payment_allocations:
            raise DocumentError("Posting intent must reference a saved customer payment.")
        elif event_type == "vendor_payment" and not any(
                source == payment_id and self._settlement_types.get(source) in {"payment", "deposit"}
                for _, source, _ in self._payments):
            raise DocumentError("Posting intent must reference a saved vendor settlement.")
        elif event_type == "customer_refund":
            self._customer_refund_document(payment_id, document_id, command)
        elif event_type == "customer_payment_reversal":
            if not isinstance(reversal_source_id, str) or not reversal_source_id.strip():
                raise DocumentError("Customer payment reversal source ID is required.")
            self._customer_payment_reversal_allocations(payment_id, reversal_source_id.strip(), command)
        intent = {"event_id": event_key, "event_type": event_type,
                  "document_id": document_id, "payment_id": payment_id,
                  "command_id": command.command_id, "request_hash": request_hash,
                  "company_id": command.company_id, "posted_on": command.posted_on}
        if event_type == "customer_payment_reversal":
            intent["reversal_source_id"] = reversal_source_id.strip()
        receipt = self._ledger_receipts.get(event_key)
        if receipt is not None:
            if (receipt["command_id"], receipt["request_hash"]) != (command.command_id, request_hash):
                raise DocumentError("Business event already has a different posted command.")
            return MappingProxyType(dict(self._posting_intents[event_key]))
        existing = self._posting_intents.get(event_key)
        if existing is not None:
            if existing != intent:
                raise DocumentError("Business event is bound to a different posting command.")
            return MappingProxyType(dict(existing))
        def operation():
            self._posting_intents[event_key] = intent
            return MappingProxyType(dict(intent))
        return self._atomic(operation)

    @classmethod
    def open(cls, store, book_id="default", *, create=False):
        return cls(store=store, book_id=book_id, create=create)

    @property
    def is_durable(self):
        return self._store is not None

    @property
    def book_id(self):
        return self._book_id

    @property
    def settlements(self):
        return tuple(MappingProxyType({"document_id": document_id, "source_id": source_id,
                                       "amount": amount, "fee": _format(self._fees.get(source_id, Decimal("0"))),
                                       "type": self._settlement_types.get(source_id, "payment"),
                                       **({"credit_id": self._credit_sources[source_id]}
                                          if source_id in self._credit_sources else {})})
                     for document_id, source_id, amount in self._payments)

    @property
    def settlement_history(self):
        """Return settlement and reversal lineage for review/export consumers."""
        events = [{"action": "settled", **row} for row in self.settlements]
        events.extend({"action": "reversed", **dict(self._reversals[key])}
                      for key in self._reversals)
        return tuple(MappingProxyType(dict(event)) for event in events)

    @property
    def reversals(self):
        return tuple(MappingProxyType(dict(self._reversals[key])) for key in sorted(self._reversals))

    @property
    def ledger_receipts(self):
        return tuple(MappingProxyType(dict(self._ledger_receipts[key]))
                     for key in sorted(self._ledger_receipts))

    @property
    def cash_basis_settlement_lineage(self):
        """Join posted customer/vendor settlements to their exact native splits.

        This is source evidence for cash-basis reporting, not itself a cash-basis
        statement. An invoice without a posted source receipt fails closed.
        """
        payment_receipts = {record.get("payment_id"): record
                            for record in self._ledger_receipts.values()
                            if record.get("event_type") in {"customer_payment", "customer_refund",
                                                             "vendor_payment"}}
        reversal_receipts = tuple(record for record in self._ledger_receipts.values()
                                  if record.get("event_type") == "customer_payment_reversal")
        document_receipts = {record.get("document_id"): record
                             for record in self._ledger_receipts.values()
                             if record.get("event_type") in {"invoice", "bill", "credit"}}
        intents = self._posting_intents
        results = []
        cumulative_principal = {}
        cumulative_split_values = {}
        allocations_by_payment = {}
        refunded_credit_amounts = {}
        refunded_credit_splits = {}

        def allocated_document_splits(document_id, allocation, document, posting):
            original = Decimal(document.original_amount)
            previous = cumulative_principal.get(document_id, Decimal("0"))
            cumulative = previous + Decimal(allocation)
            if original <= 0 or cumulative > original:
                raise DocumentError("Cash-basis allocations exceed the original posted document.")
            values = []
            for index, split in enumerate(posting["splits"]):
                key = (document_id, index)
                prior_value = cumulative_split_values.get(key, Decimal("0"))
                full_value = Decimal(split["value"])
                target_value = (full_value * cumulative / original).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP)
                allocated_value = target_value - prior_value
                cumulative_split_values[key] = target_value
                values.append({
                    "account_id": split["account_id"],
                    "value": _format(allocated_value),
                    "memo": split["memo"],
                    "source_id": f"{posting['native_transaction_id']}:split:{index}",
                })
            cumulative_principal[document_id] = cumulative
            return values

        for payment_id, payment_posting in sorted(
                payment_receipts.items(), key=lambda pair: (pair[1].get("posted_on", ""), pair[0])):
            if not payment_posting.get("splits"):
                raise DocumentError("Settlement posting lacks exact split evidence.")
            if payment_posting["event_type"] == "customer_payment":
                payment = self._payment_allocations.get(payment_id)
                if payment is None:
                    raise DocumentError("Customer payment posting lacks durable allocation details.")
                allocations = []
                for item in payment["receipt"]["allocations"]:
                    document_id = item["document_id"]
                    document = self._documents.get(document_id)
                    document_posting = document_receipts.get(document_id)
                    if (document is None or document.kind != "invoice" or
                            document_posting is None or not document_posting.get("splits")):
                        raise DocumentError("Cash-basis payment allocation lacks its posted invoice source.")
                    document_intent = intents[document_posting["event_id"]]
                    payment_intent = intents[payment_posting["event_id"]]
                    if (document_intent.get("company_id") != payment_intent.get("company_id") or
                            document_intent.get("currency") != payment_intent.get("currency")):
                        raise DocumentError("Cash-basis invoice and payment postings have mixed company or currency.")
                    recognized_splits = allocated_document_splits(
                        document_id, item["amount"], document, document_posting)
                    allocations.append({
                        "document_id": document_id,
                        "amount": item["amount"], "fee": item["fee"],
                        "document_original_amount": document.original_amount,
                        "document_posting": document_posting,
                        "cash_recognition_splits": recognized_splits,
                    })
                allocations_by_payment[payment_id] = allocations
                results.append({
                    "side": "customer", "payment_id": payment_id,
                    "amount": payment["receipt"]["amount"],
                    "fee": payment["receipt"]["fee"],
                    "payment_posting": payment_posting,
                    "allocations": allocations,
                })
            elif payment_posting["event_type"] == "customer_refund":
                settlements = [item for item in self._payments if item[1] == payment_id]
                if len(settlements) != 1:
                    raise DocumentError("Customer refund lacks one unambiguous credit settlement.")
                document_id, _, amount = settlements[0]
                credit = self._documents.get(document_id)
                credit_posting = document_receipts.get(document_id)
                if (credit is None or credit.kind != "credit" or credit_posting is None or
                        credit_posting.get("event_type") != "credit"):
                    raise DocumentError("Cash-basis refund lacks its posted credit memo source.")
                credit_intent = intents[credit_posting["event_id"]]
                refund_intent = intents[payment_posting["event_id"]]
                if (credit_intent.get("company_id") != refund_intent.get("company_id") or
                        credit_intent.get("currency") != refund_intent.get("currency")):
                    raise DocumentError("Credit memo and refund postings have mixed company or currency.")
                cumulative = refunded_credit_amounts.get(document_id, Decimal("0")) + Decimal(amount)
                original_amount = Decimal(credit.original_amount)
                if original_amount <= 0 or cumulative > original_amount:
                    raise DocumentError("Refund allocations exceed the posted credit memo amount.")
                cash_recognition = []
                for index, split in enumerate(credit_posting["splits"]):
                    value = Decimal(split["value"])
                    if value == 0:
                        continue
                    key = (document_id, index)
                    target = (value * cumulative / original_amount).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP)
                    previous = refunded_credit_splits.get(key, Decimal("0"))
                    allocated = target - previous
                    refunded_credit_splits[key] = target
                    if allocated:
                        cash_recognition.append({
                            "account_id": split["account_id"], "value": _format(allocated),
                            "memo": split["memo"],
                            "source_id": f"{credit_posting['native_transaction_id']}:split:{index}",
                        })
                refunded_credit_amounts[document_id] = cumulative
                results.append({
                    "side": "customer_refund", "payment_id": payment_id,
                    "document_id": document_id, "amount": amount,
                    "fee": _format(self._fees.get(payment_id, Decimal("0"))),
                    "document_original_amount": credit.original_amount,
                    "document_posting": credit_posting,
                    "payment_posting": payment_posting,
                    "cash_recognition_splits": cash_recognition,
                })
            else:
                settlements = [item for item in self._payments if item[1] == payment_id]
                if len(settlements) != 1:
                    raise DocumentError("Cash-basis vendor posting lacks one unambiguous settlement.")
                document_id, _, amount = settlements[0]
                document = self._documents.get(document_id)
                document_posting = document_receipts.get(document_id)
                if (document is None or document.kind != "bill" or
                        document_posting is None or not document_posting.get("splits")):
                    raise DocumentError("Cash-basis vendor settlement lacks its posted bill source.")
                document_intent = intents[document_posting["event_id"]]
                payment_intent = intents[payment_posting["event_id"]]
                if (document_intent.get("company_id") != payment_intent.get("company_id") or
                        document_intent.get("currency") != payment_intent.get("currency")):
                    raise DocumentError("Cash-basis bill and payment postings have mixed company or currency.")
                recognized_splits = allocated_document_splits(
                    document_id, amount, document, document_posting)
                results.append({
                    "side": "vendor", "payment_id": payment_id,
                    "document_id": document_id, "amount": amount,
                    "fee": _format(self._fees.get(payment_id, Decimal("0"))),
                    "document_original_amount": document.original_amount,
                    "document_posting": document_posting,
                    "payment_posting": payment_posting,
                    "cash_recognition_splits": recognized_splits,
                })
        for reversal in sorted(reversal_receipts,
                              key=lambda item: (item.get("posted_on", ""), item.get("payment_id", ""))):
            payment_id = reversal.get("payment_id")
            original = payment_receipts.get(payment_id)
            allocations = allocations_by_payment.get(payment_id)
            reversal_source = reversal.get("reversal_source_id")
            if original is None or allocations is None or not reversal_source:
                raise DocumentError("Customer payment reversal lacks its original posted allocation.")
            original_intent = intents[original["event_id"]]
            reversal_intent = intents[reversal["event_id"]]
            if (original_intent.get("company_id") != reversal_intent.get("company_id") or
                    original_intent.get("currency") != reversal_intent.get("currency")):
                raise DocumentError("Customer payment and reversal have mixed company or currency.")
            history = [event for event in self.settlement_history
                       if event.get("action") == "reversed" and
                       event.get("payment_reversal_source_id") == reversal_source]
            allocation_sources = {item["source_id"] for item in
                                  self._payment_allocations[payment_id]["receipt"]["allocations"]}
            if ({item.get("source_id") for item in history} != allocation_sources or
                    any(item.get("customer_payment_id") != payment_id for item in history)):
                raise DocumentError("Customer payment reversal does not cover its exact settlement allocations.")
            reversed_allocations = []
            for allocation in allocations:
                reversed_splits = [{
                    "account_id": split["account_id"],
                    "value": _format(-Decimal(split["value"])),
                    "memo": split["memo"],
                    "source_id": f"cash-reversal:{reversal_source}:{split['source_id']}",
                } for split in allocation["cash_recognition_splits"]]
                reversed_allocations.append({
                    "document_id": allocation["document_id"],
                    "amount": allocation["amount"],
                    "cash_recognition_splits": reversed_splits,
                })
            results.append({
                "side": "customer", "payment_id": payment_id,
                "reversal_source_id": reversal_source,
                "payment_posting": reversal, "allocations": reversed_allocations,
            })
        return tuple(_freeze(result) for result in results)

    @property
    def ledger_posting_intents(self):
        return tuple(MappingProxyType(dict(self._posting_intents[key]))
                     for key in sorted(self._posting_intents))

    def documents(self, *, counterparty_id=None, kind=None):
        if counterparty_id is not None and (not isinstance(counterparty_id, str) or not counterparty_id.strip()):
            raise DocumentError("Counterparty filter is invalid.")
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind is not None and kind_key not in self._KINDS:
            raise DocumentError("Document kind filter is unsupported.")
        counterparty = counterparty_id.strip() if isinstance(counterparty_id, str) else None
        records = (document for document in self._documents.values()
                   if (counterparty is None or document.counterparty_id == counterparty)
                   and (kind is None or document.kind == kind_key))
        return tuple(Document(document.kind, document.document_id, document.counterparty_id,
                              document.original_amount, document.balance, document.status,
                              document.posting_required, document.due_date, document.source_id,
                              document.project_id, document.cost_code, document.subtotal,
                              document.tax_amount, document.lines, document.tax_source_ids)
                     for document in sorted(records, key=lambda item: item.document_id))

    def document_snapshot(self, document_id):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        document = self._documents.get(key)
        if document is None:
            raise DocumentError("Document was not found.")
        return Document(document.kind, document.document_id, document.counterparty_id,
                        document.original_amount, document.balance, document.status,
                        document.posting_required, document.due_date, document.source_id,
                        document.project_id, document.cost_code, document.subtotal,
                        document.tax_amount, document.lines, document.tax_source_ids)

    def configure_document_approval(self, kind, *, approver_ids, source_id,
                                    required_approvals=1, configured_by=None):
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind_key not in {"bill", "purchase_order"}:
            raise DocumentError("Approval policies apply to bills and purchase orders.")
        if (not isinstance(approver_ids, (tuple, list, set, frozenset)) or
                any(not isinstance(value, str) or not value.strip() for value in approver_ids)):
            raise DocumentError("Approver IDs must be a sequence of nonempty strings.")
        normalized = tuple(sorted({value.strip() for value in approver_ids}))
        if len(normalized) != len(approver_ids):
            raise DocumentError("Approver IDs must be unique.")
        if type(required_approvals) is not int or required_approvals < 1 or (
                normalized and required_approvals > len(normalized)):
            raise DocumentError("Required approval count is outside the configured approver list.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Approval policy source ID is required.")
        source_key = source_id.strip()
        if source_key in self._source_ids:
            raise DocumentError("Approval policy source ID was already applied.")
        version = {"approver_ids": list(normalized), "required_approvals": required_approvals,
                   "source_id": source_key}
        if configured_by is not None:
            if not isinstance(configured_by, str) or not configured_by.strip():
                raise DocumentError("Approval policy administrator ID is invalid.")
            version["configured_by"] = configured_by.strip()
        def operation():
            policy = self._approval_policies.setdefault(kind_key, {"kind": kind_key, "versions": []})
            policy["versions"].append(version)
            self._source_ids.add(source_key)
            return MappingProxyType(dict(version))
        return self._atomic(operation)

    def request_document_approval(self, document_id, submitter_id, *, source_id=None,
                                  submitted_on=None):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        document = self._documents.get(key)
        if document is None or document.kind not in {"bill", "purchase_order"}:
            raise DocumentError("Only bills and purchase orders can be submitted for approval.")
        if not isinstance(submitter_id, str) or not submitter_id.strip():
            raise DocumentError("Document submitter ID is required.")
        if key in self._document_approvals and self._document_approvals[key]["status"] != "rejected":
            raise DocumentError("Document already has an active or completed approval request.")
        source_key = source_id.strip() if isinstance(source_id, str) else None
        if source_id is not None and (not isinstance(source_key, str) or not source_key):
            raise DocumentError("Approval request source ID must be nonempty.")
        if source_key is not None and source_key in self._source_ids:
            raise DocumentError("Approval request source ID was already applied.")
        requested = submitted_on if submitted_on is not None else date.today()
        if type(requested) is not date:
            raise DocumentError("Approval submission date must be a calendar date.")
        previous = self._document_approvals.get(key)
        history = list(previous["history"]) if previous is not None else []
        history.append({"action": "submitted", "actor": submitter_id.strip(),
                        "source_id": source_key})
        policy = self._approval_policies.get(document.kind)
        active = policy["versions"][-1] if policy else {
            "approver_ids": [], "required_approvals": 1, "source_id": None}
        record = {"document_id": key, "kind": document.kind, "status": "submitted",
                  "submitted_by": submitter_id.strip(), "approvals": [], "history": history,
                  "policy_source_id": active["source_id"],
                  "required_approvals": active["required_approvals"],
                  "submitted_on": requested.isoformat(),
                  "reminders": list(previous["reminders"]) if previous is not None else []}
        def operation():
            self._document_approvals[key] = record
            if source_key is not None:
                self._source_ids.add(source_key)
            return self.document_approval(key)
        return self._atomic(operation)

    def approve_document(self, document_id, approver_id, *, source_id=None):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        record = self._document_approvals.get(key)
        if record is None or record["status"] not in {"submitted", "pending_approval"}:
            raise DocumentError("Document has no approval request awaiting review.")
        if not isinstance(approver_id, str) or not approver_id.strip():
            raise DocumentError("Approver ID is required.")
        approver = approver_id.strip()
        if approver == record["submitted_by"]:
            raise DocumentError("Document submitters cannot approve their own documents.")
        if any(item["approver_id"] == approver for item in record["approvals"]):
            raise DocumentError("Approver has already reviewed this document.")
        policy = self._approval_policies.get(record["kind"])
        active = next((version for version in policy["versions"]
                       if version["source_id"] == record["policy_source_id"]), None) if policy else None
        active = active or {"approver_ids": []}
        if active["approver_ids"] and approver not in active["approver_ids"]:
            raise DocumentError("Approver is not authorized by the active approval policy.")
        source_key = source_id.strip() if isinstance(source_id, str) else None
        if source_id is not None and (not isinstance(source_key, str) or not source_key):
            raise DocumentError("Approval decision source ID must be nonempty.")
        if source_key is not None and source_key in self._source_ids:
            raise DocumentError("Approval decision source ID was already applied.")
        updated = {**record, "approvals": list(record["approvals"]),
                   "history": list(record["history"])}
        updated["approvals"].append({"approver_id": approver, "source_id": source_key})
        needed = record["required_approvals"]
        updated["status"] = "approved" if len(updated["approvals"]) >= needed else "pending_approval"
        updated["history"].append({"action": "approved", "actor": approver,
                                   "source_id": source_key})
        def operation():
            self._document_approvals[key] = updated
            if source_key is not None:
                self._source_ids.add(source_key)
            return self.document_approval(key)
        return self._atomic(operation)

    def reject_document(self, document_id, reviewer_id, *, source_id=None):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        record = self._document_approvals.get(key)
        if record is None or record["status"] not in {"submitted", "pending_approval"}:
            raise DocumentError("Document has no approval request awaiting review.")
        if not isinstance(reviewer_id, str) or not reviewer_id.strip():
            raise DocumentError("Reviewer ID is required.")
        reviewer = reviewer_id.strip()
        if reviewer == record["submitted_by"]:
            raise DocumentError("Document submitters cannot reject their own documents.")
        policy = self._approval_policies.get(record["kind"])
        active = next((version for version in policy["versions"]
                       if version["source_id"] == record["policy_source_id"]), None) if policy else None
        active = active or {"approver_ids": []}
        if active["approver_ids"] and reviewer not in active["approver_ids"]:
            raise DocumentError("Reviewer is not authorized by the active approval policy.")
        source_key = source_id.strip() if isinstance(source_id, str) else None
        if source_id is not None and (not isinstance(source_key, str) or not source_key):
            raise DocumentError("Rejection source ID must be nonempty.")
        if source_key is not None and source_key in self._source_ids:
            raise DocumentError("Rejection source ID was already applied.")
        updated = {**record, "status": "rejected", "history": list(record["history"])}
        updated["history"].append({"action": "rejected", "actor": reviewer,
                                   "source_id": source_key})
        def operation():
            self._document_approvals[key] = updated
            if source_key is not None:
                self._source_ids.add(source_key)
            return self.document_approval(key)
        return self._atomic(operation)

    def document_approval(self, document_id):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        record = self._document_approvals.get(key)
        if record is None:
            raise DocumentError("Document approval history was not found.")
        return _freeze(record)

    def approval_reminders(self, as_of, *, interval_days=7):
        if type(as_of) is not date:
            raise DocumentError("Reminder date must be a calendar date.")
        if type(interval_days) is not int or interval_days < 1:
            raise DocumentError("Reminder interval must be a positive whole number of days.")
        reminders = []
        for document_id, record in sorted(self._document_approvals.items()):
            if record["status"] not in {"submitted", "pending_approval"} or not record.get("submitted_on"):
                continue
            submitted = date.fromisoformat(record["submitted_on"])
            last_reminder = max((date.fromisoformat(event["recorded_on"])
                                 for event in record.get("reminders", [])), default=submitted)
            reference = max(submitted, last_reminder)
            if (as_of - reference).days < interval_days:
                continue
            cycle = len(record.get("reminders", [])) + 1
            reminder_id = content_hash({"document_id": document_id,
                                        "submitted_on": record["submitted_on"],
                                        "cycle": cycle})
            policy = self._approval_policies.get(record["kind"])
            version = next((item for item in policy["versions"]
                            if item["source_id"] == record["policy_source_id"]), None) if policy else None
            approvers = tuple(version["approver_ids"]) if version else ()
            approved_by = {item["approver_id"] for item in record["approvals"]}
            reminders.append(_freeze({
                "reminder_id": reminder_id, "document_id": document_id,
                "kind": record["kind"], "status": record["status"],
                "submitted_by": record["submitted_by"],
                "submitted_on": record["submitted_on"],
                "last_reminded_on": last_reminder.isoformat() if record.get("reminders") else None,
                "overdue_days": (as_of - submitted).days,
                "recipient_ids": tuple(user for user in approvers if user not in approved_by),
                "due_on": (reference + timedelta(days=interval_days)).isoformat(),
            }))
        return tuple(reminders)

    def record_approval_reminder(self, document_id, reminder_id, actor_id, *, recorded_on,
                                 source_id, interval_days=7):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        record = self._document_approvals.get(key)
        if record is None or record["status"] not in {"submitted", "pending_approval"}:
            raise DocumentError("An active payables approval is required for a reminder.")
        if type(recorded_on) is not date:
            raise DocumentError("Reminder recording date must be a calendar date.")
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise DocumentError("Reminder actor ID is required.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Reminder source ID must be nonempty and unused.")
        source_key = source_id.strip()
        existing_event = next((item for item in record.get("reminders", [])
                               if item["reminder_id"] == reminder_id), None)
        if existing_event is not None:
            expected_existing = {"reminder_id": reminder_id, "actor": actor_id.strip(),
                                 "recorded_on": recorded_on.isoformat(), "source_id": source_key,
                                 "interval_days": interval_days}
            if existing_event != expected_existing:
                raise DocumentError("Reminder ID was reused with different evidence.")
            return _freeze(existing_event)
        if source_key in self._source_ids:
            raise DocumentError("Reminder source ID must be unused.")
        due = next((item for item in self.approval_reminders(
            recorded_on, interval_days=interval_days) if item["document_id"] == key), None)
        if due is None or due["reminder_id"] != reminder_id:
            raise DocumentError("Reminder is not due or does not match the current approval cycle.")
        event = {"reminder_id": reminder_id, "actor": actor_id.strip(),
                 "recorded_on": recorded_on.isoformat(), "source_id": source_key,
                 "interval_days": interval_days}
        updated = {**record, "reminders": list(record.get("reminders", [])) + [event]}
        def operation():
            self._document_approvals[key] = updated
            self._source_ids.add(source_key)
            return _freeze(event)
        return self._atomic(operation)

    def require_document_approved(self, document_id, expected_kind):
        key = document_id.strip() if isinstance(document_id, str) else document_id
        document = self._documents.get(key)
        record = self._document_approvals.get(key)
        if (document is None or document.kind != expected_kind or record is None or
                record["status"] != "approved"):
            raise DocumentError(f"{expected_kind.replace('_', ' ').title()} must be approved before posting.")
        return self.document_approval(key)

    def add_document(self, kind, document_id, counterparty_id, amount, *, due_date=None, source_id=None,
                     project_id=None, cost_code=None):
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind_key not in self._KINDS:
            raise DocumentError("Unsupported AR/AP document kind.")
        if not isinstance(document_id, str) or not document_id.strip():
            raise DocumentError("Document ID is required.")
        if not isinstance(counterparty_id, str) or not counterparty_id.strip():
            raise DocumentError("Counterparty ID is required.")
        document_key = document_id.strip()
        counterparty_key = counterparty_id.strip()
        if document_key in self._documents:
            raise DocumentError("Document ID already exists.")
        value = _amount(amount, "Document amount")
        if due_date is not None and not isinstance(due_date, date):
            raise DocumentError("Due date must be a date.")
        if project_id is not None and (not isinstance(project_id, str) or not project_id.strip()):
            raise DocumentError("Project ID must be a nonempty string.")
        if cost_code is not None and (not isinstance(cost_code, str) or not cost_code.strip()):
            raise DocumentError("Cost code must be a nonempty string.")
        if (project_id is None) != (cost_code is None):
            raise DocumentError("Project and cost code must be assigned together.")
        if project_id is not None and kind_key not in {"purchase_order", "bill"}:
            raise DocumentError("Only purchase orders and bills can carry job-cost dimensions.")
        source_key = None
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise DocumentError("Document source ID must be a nonempty string.")
            source_key = source_id.strip()
            if source_key in self._source_ids:
                raise DocumentError("Document source ID was already applied.")
        posting_required = kind_key not in {"estimate", "purchase_order"}
        document = Document(kind_key, document_key, counterparty_key, _format(value),
                            _format(value), "open", posting_required, due_date, source_key,
                            project_id.strip() if project_id is not None else None,
                            cost_code.strip() if cost_code is not None else None)
        self._documents[document_key] = document
        if source_key is not None:
            self._source_ids.add(source_key)
        return document

    def add_taxed_invoice(self, invoice_id, customer_id, on_date, period,
                          sales_tax_book, lines, *, source_id, due_date=None,
                          inventory_book=None):
        """Create a taxed invoice; optionally require catalog tax assignments to agree."""
        from .sales_tax import SalesTaxBook
        from .inventory import InventoryBook

        if not isinstance(sales_tax_book, SalesTaxBook):
            raise DocumentError("A sourced sales-tax book is required.")
        if inventory_book is not None and not isinstance(inventory_book, InventoryBook):
            raise DocumentError("Inventory catalog must use InventoryBook.")
        if type(on_date) is not date or not isinstance(period, str) or not period.strip():
            raise DocumentError("Invoice tax date and filing period are required.")
        if not isinstance(lines, (tuple, list)) or not lines:
            raise DocumentError("A taxed invoice requires at least one line.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Invoice source ID is required.")
        invoice_key = invoice_id.strip() if isinstance(invoice_id, str) else ""
        customer_key = customer_id.strip() if isinstance(customer_id, str) else ""
        if not invoice_key or not customer_key:
            raise DocumentError("Invoice and customer IDs are required.")
        if invoice_key in self._documents:
            raise DocumentError("Document ID already exists.")
        source_key = source_id.strip()
        if source_key in self._source_ids:
            raise DocumentError("Invoice source ID was already applied.")
        allowed = {"item_id", "description", "quantity", "unit_price", "source_id",
                   "exemption_certificate_id", "marketplace", "location_id"}
        normalized_lines, activity_rows, seen_sources = [], [], set()
        subtotal = Decimal("0")
        tax_total = Decimal("0")
        tax_sources = set()
        for index, values in enumerate(lines, start=1):
            if not isinstance(values, dict) or set(values) - allowed or not {
                    "item_id", "description", "quantity", "unit_price", "source_id"}.issubset(values):
                raise DocumentError("Invoice line fields are invalid or incomplete.")
            item_id = values["item_id"].strip() if isinstance(values["item_id"], str) else ""
            description = values["description"].strip() if isinstance(values["description"], str) else ""
            line_source = values["source_id"].strip() if isinstance(values["source_id"], str) else ""
            if not item_id or not description or not line_source:
                raise DocumentError("Invoice item, description, and line source are required.")
            if line_source in seen_sources or line_source in self._source_ids or line_source == source_key:
                raise DocumentError("Invoice line source IDs must be unique and unused.")
            seen_sources.add(line_source)
            quantity = _amount(values["quantity"], "Invoice line quantity")
            unit_price = _amount(values["unit_price"], "Invoice unit price")
            line_subtotal = (quantity * unit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            tax_result = sales_tax_book.calculate_item_tax(
                item_id, format(line_subtotal, ".2f"), on_date, customer_id=customer_key,
                exemption_certificate_id=values.get("exemption_certificate_id"))
            if inventory_book is not None:
                try:
                    catalog_assignment = inventory_book.tax_code_assignment(item_id, on_date)
                except ValueError as error:
                    raise DocumentError("Invoice item was not found in the inventory tax catalog.") from error
                if (catalog_assignment is None or
                        catalog_assignment["code_id"] != tax_result.tax_code_id or
                        catalog_assignment["source_id"] != tax_result.assignment_source_id):
                    raise DocumentError(
                        "Inventory catalog tax assignment does not match the effective sales-tax assignment.")
            marketplace = values.get("marketplace", False)
            if type(marketplace) is not bool:
                raise DocumentError("Invoice marketplace status must be an explicit boolean.")
            location_id = values.get("location_id")
            if location_id is not None and (not isinstance(location_id, str) or not location_id.strip()):
                raise DocumentError("Invoice sale location must be a nonempty string when supplied.")
            line_tax = Decimal(tax_result.tax)
            subtotal += line_subtotal
            tax_total += line_tax
            tax_sources.update(source for source in (
                line_source, tax_result.source_id, tax_result.tax_code_source_id,
                tax_result.assignment_source_id, tax_result.exemption_source_id)
                               if source is not None)
            normalized_lines.append(MappingProxyType({
                "line_number": index, "item_id": item_id, "description": description,
                "quantity": _format(quantity), "unit_price": _format(unit_price),
                "subtotal": format(line_subtotal, ".2f"), "tax": format(line_tax, ".2f"),
                "tax_code_id": tax_result.tax_code_id,
                "tax_code_source_id": tax_result.tax_code_source_id,
                "assignment_source_id": tax_result.assignment_source_id,
                "exemption_certificate_id": tax_result.exemption_certificate_id,
                "exemption_source_id": tax_result.exemption_source_id,
                "source_id": line_source,
            }))
            activity_rows.append({
                "activity_id": f"{invoice_key}:sales-tax:{index}", "period": period.strip(),
                "result": tax_result, "source_id": line_source,
                "marketplace": marketplace, "customer_id": customer_key,
                "location_id": location_id.strip() if location_id else None,
            })
        total = subtotal + tax_total
        if total <= 0:
            raise DocumentError("Taxed invoice total must be greater than zero.")
        try:
            document = self.add_document(
                "invoice", invoice_key, customer_key, format(total, ".2f"),
                due_date=due_date, source_id=source_key)
        except DocumentError:
            raise
        document.subtotal = format(subtotal, ".2f")
        document.tax_amount = format(tax_total, ".2f")
        document.lines = tuple(normalized_lines)
        document.tax_source_ids = tuple(sorted(tax_sources))
        try:
            sales_tax_book.record_activities_batch(activity_rows)
            self._source_ids.update(seen_sources)
        except Exception as error:
            self._documents.pop(invoice_key, None)
            self._source_ids.discard(source_key)
            raise DocumentError("Invoice and tax activities could not be recorded atomically.") from error
        return document

    def add_taxed_credit_memo(self, credit_id, invoice_id, on_date, period,
                              sales_tax_book, lines, *, source_id):
        return self._atomic(lambda: self._add_taxed_credit_memo(
            credit_id, invoice_id, on_date, period, sales_tax_book, lines,
            source_id=source_id))

    def _add_taxed_credit_memo(self, credit_id, invoice_id, on_date, period,
                               sales_tax_book, lines, *, source_id):
        """Create a source-linked return credit using the original invoice tax evidence."""
        from .sales_tax import SalesTaxBook
        if not isinstance(sales_tax_book, SalesTaxBook):
            raise DocumentError("A sourced sales-tax book is required.")
        if type(on_date) is not date or not isinstance(period, str) or not period.strip():
            raise DocumentError("Credit-memo tax date and filing period are required.")
        original = self._documents.get(invoice_id.strip() if isinstance(invoice_id, str) else "")
        if original is None or original.kind != "invoice" or not original.lines:
            raise DocumentError("Taxed credit memos require a saved itemized source invoice.")
        if original.tax_source_ids == ():
            raise DocumentError("Taxed credit memos require original sales-tax source evidence.")
        if not isinstance(lines, (tuple, list)) or not lines:
            raise DocumentError("A taxed credit memo requires one or more returned lines.")
        allowed = {"item_id", "quantity", "source_id", "original_line_source_id"}
        originals = {line["source_id"]: line for line in original.lines}
        seen, normalized = set(), []
        subtotal = tax_total = Decimal("0")
        for index, values in enumerate(lines, start=1):
            if not isinstance(values, dict) or set(values) != allowed:
                raise DocumentError("Credit-memo lines must identify item, quantity and original invoice line.")
            item_id = values["item_id"].strip() if isinstance(values["item_id"], str) else ""
            line_source = values["source_id"].strip() if isinstance(values["source_id"], str) else ""
            original_source = (values["original_line_source_id"].strip()
                               if isinstance(values["original_line_source_id"], str) else "")
            source_line = originals.get(original_source)
            if (not item_id or not line_source or not source_line or
                    source_line["item_id"] != item_id or line_source in seen or
                    line_source in self._source_ids):
                raise DocumentError("Credit-memo source lines must uniquely match the original invoice item.")
            quantity = _amount(values["quantity"], "Returned quantity")
            original_quantity = Decimal(source_line["quantity"])
            returned_before = sum((Decimal(line["quantity"]) for credit in self._documents.values()
                                   if credit.kind == "credit"
                                   for line in credit.lines
                                   if line.get("original_line_source_id") == original_source), Decimal("0"))
            if quantity <= 0 or returned_before + quantity > original_quantity:
                raise DocumentError("Returned quantity exceeds the uncredited original invoice quantity.")
            original_subtotal, original_tax = Decimal(source_line["subtotal"]), Decimal(source_line["tax"])
            cumulative = returned_before + quantity
            target_subtotal = (original_subtotal * cumulative / original_quantity).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            target_tax = (original_tax * cumulative / original_quantity).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            prior_subtotal = (original_subtotal * returned_before / original_quantity).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            prior_tax = (original_tax * returned_before / original_quantity).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            line_subtotal, line_tax = target_subtotal - prior_subtotal, target_tax - prior_tax
            subtotal += line_subtotal
            tax_total += line_tax
            seen.add(line_source)
            normalized.append(MappingProxyType({
                "line_number": index, "item_id": item_id, "quantity": _format(quantity),
                "unit_price": source_line["unit_price"], "subtotal": format(line_subtotal, ".2f"),
                "tax": format(line_tax, ".2f"), "source_id": line_source,
                "original_line_source_id": original_source,
            }))
        total = subtotal + tax_total
        if total <= 0:
            raise DocumentError("Credit memo total must be greater than zero.")
        credit_source = source_id.strip() if isinstance(source_id, str) else ""
        if not credit_source or credit_source in self._source_ids:
            raise DocumentError("Credit-memo source ID must be unique and nonempty.")
        document = self.add_document("credit", credit_id, original.counterparty_id,
                                     format(total, ".2f"), source_id=credit_source)
        document.subtotal = format(subtotal, ".2f")
        document.tax_amount = format(tax_total, ".2f")
        document.lines = tuple(normalized)
        self._source_ids.update(seen)
        try:
            sales_tax_book.record_return_activities_batch(tuple({
                "activity_id": f"{document.document_id}:sales-tax-return:{index}",
                "period": period.strip(), "occurred_on": on_date,
                "original_source_id": line["original_line_source_id"],
                "source_id": line["source_id"],
                "taxable_amount": line["subtotal"], "tax": line["tax"],
            } for index, line in enumerate(normalized, start=1)))
        except Exception as error:
            self._documents.pop(document.document_id, None)
            self._source_ids.discard(credit_source)
            self._source_ids.difference_update(seen)
            raise DocumentError("Credit memo and sales-tax return activities could not both be recorded.") from error
        return document

    def add_itemized_bill(self, bill_id, vendor_id, lines, *, source_id, due_date=None,
                          project_id=None, cost_code=None):
        """Create a sourced vendor bill from quantity and unit-cost lines."""
        if not isinstance(lines, (tuple, list)) or not lines:
            raise DocumentError("An itemized bill requires at least one line.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Bill source ID is required.")
        bill_key = bill_id.strip() if isinstance(bill_id, str) else ""
        vendor_key = vendor_id.strip() if isinstance(vendor_id, str) else ""
        if not bill_key or not vendor_key:
            raise DocumentError("Bill and vendor IDs are required.")
        if bill_key in self._documents:
            raise DocumentError("Document ID already exists.")
        bill_source = source_id.strip()
        if bill_source in self._source_ids:
            raise DocumentError("Bill source ID was already applied.")
        allowed = {"item_id", "description", "quantity", "unit_price", "source_id",
                   "purchase_receipt_id", "po_line_number"}
        normalized, sources, total = [], set(), Decimal("0")
        for index, values in enumerate(lines, start=1):
            if (not isinstance(values, dict) or
                    set(values) not in (allowed - {"purchase_receipt_id", "po_line_number"}, allowed)):
                raise DocumentError("Bill line fields are invalid or incomplete.")
            item_id = values["item_id"].strip() if isinstance(values["item_id"], str) else ""
            description = values["description"].strip() if isinstance(values["description"], str) else ""
            line_source = values["source_id"].strip() if isinstance(values["source_id"], str) else ""
            if not item_id or not description or not line_source:
                raise DocumentError("Bill item, description, and line source are required.")
            receipt_id = values.get("purchase_receipt_id")
            po_line_number = values.get("po_line_number")
            if ((receipt_id is None) != (po_line_number is None) or
                    (receipt_id is not None and (not isinstance(receipt_id, str) or not receipt_id.strip()
                                                 or type(po_line_number) is not int or po_line_number < 1))):
                raise DocumentError("Bill receipt lineage must include a receipt ID and PO line number.")
            if line_source in sources or line_source in self._source_ids or line_source == bill_source:
                raise DocumentError("Bill line source IDs must be unique and unused.")
            sources.add(line_source)
            quantity = _amount(values["quantity"], "Bill line quantity")
            unit_cost = _amount(values["unit_price"], "Bill unit cost")
            line_total = (quantity * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if line_total <= 0:
                raise DocumentError("Bill line total must be greater than zero.")
            total += line_total
            normalized_line = {
                "line_number": index, "item_id": item_id, "description": description,
                "quantity": _format(quantity), "unit_price": _format(unit_cost),
                "subtotal": format(line_total, ".2f"), "tax": "0.00",
                "source_id": line_source,
            }
            if receipt_id is not None:
                normalized_line["purchase_receipt_id"] = receipt_id.strip()
                normalized_line["po_line_number"] = po_line_number
            normalized.append(MappingProxyType(normalized_line))
        try:
            document = self.add_document(
                "bill", bill_key, vendor_key, format(total, ".2f"), due_date=due_date,
                source_id=bill_source, project_id=project_id, cost_code=cost_code)
            document.subtotal = format(total, ".2f")
            document.lines = tuple(normalized)
            self._source_ids.update(sources)
            return document
        except Exception:
            self._documents.pop(bill_key, None)
            self._source_ids.discard(bill_source)
            self._source_ids.difference_update(sources)
            raise

    def add_itemized_purchase_order(self, purchase_order_id, vendor_id, lines, *, source_id,
                                    due_date=None, project_id=None, cost_code=None):
        """Create a nonposting PO with sourced item, quantity and agreed-cost lines."""
        if not isinstance(lines, (tuple, list)) or not lines:
            raise DocumentError("An itemized purchase order requires at least one line.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Purchase-order source ID is required.")
        po_key = purchase_order_id.strip() if isinstance(purchase_order_id, str) else ""
        vendor_key = vendor_id.strip() if isinstance(vendor_id, str) else ""
        po_source = source_id.strip()
        if not po_key or not vendor_key:
            raise DocumentError("Purchase-order and vendor IDs are required.")
        if po_key in self._documents or po_source in self._source_ids:
            raise DocumentError("Purchase-order ID or source ID was already used.")
        allowed = {"item_id", "description", "quantity", "unit_price", "source_id"}
        normalized, sources, total = [], set(), Decimal("0")
        for index, values in enumerate(lines, start=1):
            if not isinstance(values, Mapping) or set(values) != allowed:
                raise DocumentError("Purchase-order line fields are invalid or incomplete.")
            item_id = values["item_id"].strip() if isinstance(values["item_id"], str) else ""
            description = values["description"].strip() if isinstance(values["description"], str) else ""
            line_source = values["source_id"].strip() if isinstance(values["source_id"], str) else ""
            if not item_id or not description or not line_source:
                raise DocumentError("Purchase-order item, description and line source are required.")
            if line_source in sources or line_source in self._source_ids or line_source == po_source:
                raise DocumentError("Purchase-order line source IDs must be unique and unused.")
            quantity = _amount(values["quantity"], "Purchase-order quantity")
            unit_cost = _amount(values["unit_price"], "Purchase-order unit cost")
            subtotal = (quantity * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if subtotal <= 0:
                raise DocumentError("Purchase-order line total must be greater than zero.")
            total += subtotal
            sources.add(line_source)
            normalized.append(MappingProxyType({
                "line_number": index, "item_id": item_id, "description": description,
                "quantity": _format(quantity), "unit_price": _format(unit_cost),
                "subtotal": format(subtotal, ".2f"), "tax": "0.00", "source_id": line_source,
            }))
        document = self.add_document("purchase_order", po_key, vendor_key, format(total, ".2f"),
                                     due_date=due_date, source_id=po_source,
                                     project_id=project_id, cost_code=cost_code)
        document.subtotal = format(total, ".2f")
        document.lines = tuple(normalized)
        self._source_ids.update(sources)
        return document

    def posting_command(self, invoice_id, *, command_id, company_id, posted_on,
                        currency, receivables_account_id, revenue_account_ids,
                        tax_payable_account_id=None, inventory_book=None,
                        cogs_account_ids=None, inventory_asset_account_id=None):
        """Build a balanced invoice journal, optionally relieving matched FIFO inventory."""
        if not isinstance(invoice_id, str) or not invoice_id.strip():
            raise DocumentError("Invoice ID is required.")
        document = self._documents.get(invoice_id.strip())
        if document is None or document.kind != "invoice":
            raise DocumentError("A saved invoice is required for journal preparation.")
        if not document.lines:
            raise DocumentError("Invoice journal preparation requires sourced item lines.")
        if any(not isinstance(value, str) or not value.strip()
               for value in (command_id, company_id, posted_on, currency, receivables_account_id)):
            raise DocumentError("Command, company, date, currency, and receivables account are required.")
        try:
            if date.fromisoformat(posted_on).isoformat() != posted_on:
                raise ValueError
        except ValueError as error:
            raise DocumentError("Posting date must use canonical YYYY-MM-DD format.") from error
        if not isinstance(revenue_account_ids, Mapping):
            raise DocumentError("Every invoice item requires a revenue account mapping.")
        normalized_accounts = {}
        for item_id, account_id in revenue_account_ids.items():
            if (not isinstance(item_id, str) or not item_id.strip() or
                    not isinstance(account_id, str) or not account_id.strip() or
                    item_id.strip() in normalized_accounts):
                raise DocumentError("Item revenue account mappings must have unique nonempty IDs.")
            normalized_accounts[item_id.strip()] = account_id.strip()
        item_ids = {line["item_id"] for line in document.lines}
        if set(normalized_accounts) != item_ids:
            raise DocumentError("Revenue account mappings must exactly cover the invoice items.")
        receivable_account = receivables_account_id.strip()
        if tax_payable_account_id is not None and (
                not isinstance(tax_payable_account_id, str) or
                not tax_payable_account_id.strip()):
            raise DocumentError("Tax-payable account must be nonempty when supplied.")
        tax_account = tax_payable_account_id.strip() if tax_payable_account_id is not None else None
        tax_total = Decimal(document.tax_amount)
        if tax_total > 0 and (not tax_account or not tax_account.strip()):
            raise DocumentError("A tax-payable account is required for a taxed invoice.")
        inventory_arguments = (inventory_book, cogs_account_ids, inventory_asset_account_id)
        inventory_enabled = any(value is not None for value in inventory_arguments)
        cogs_totals = {}
        if inventory_enabled:
            from .inventory import InventoryBook
            if (not isinstance(inventory_book, InventoryBook) or not inventory_book.is_durable or
                    inventory_book.book_id != company_id.strip() or
                    not isinstance(cogs_account_ids, Mapping) or
                    not isinstance(inventory_asset_account_id, str) or
                    not inventory_asset_account_id.strip()):
                raise DocumentError("Invoice COGS requires durable company-matched inventory and account mappings.")
            normalized_cogs_accounts = {}
            for item_id, account_id in cogs_account_ids.items():
                if (not isinstance(item_id, str) or not item_id.strip() or
                        not isinstance(account_id, str) or not account_id.strip() or
                        item_id.strip() in normalized_cogs_accounts):
                    raise DocumentError("Item COGS mappings must have unique nonempty IDs.")
                normalized_cogs_accounts[item_id.strip()] = account_id.strip()
            if set(normalized_cogs_accounts) != item_ids:
                raise DocumentError("COGS mappings must exactly cover the invoice items.")
            issue_costs = inventory_book.issue_costs_by_source()
            for line in document.lines:
                issue = issue_costs.get(line["source_id"])
                if (issue is None or issue["item_id"] != line["item_id"] or
                        Decimal(issue["quantity"]) != Decimal(line["quantity"]) or
                        issue["occurred_on"] is None or issue["occurred_on"] > posted_on):
                    raise DocumentError("Each invoice line must match one dated inventory issue by source, item and quantity.")
                cost = Decimal(issue["cost"])
                rounded_cost = cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if cost <= 0 or rounded_cost != cost:
                    raise DocumentError("FIFO issue cost must be positive and exact to currency cents.")
                account_id = normalized_cogs_accounts[line["item_id"]]
                cogs_totals[account_id] = cogs_totals.get(account_id, Decimal("0")) + cost
        elif cogs_account_ids is not None or inventory_asset_account_id is not None:
            raise DocumentError("Inventory COGS account mappings require a durable inventory book.")
        revenue_totals = {}
        revenue_items = {}
        for line in document.lines:
            account_id = normalized_accounts[line["item_id"]]
            revenue_totals[account_id] = revenue_totals.get(account_id, Decimal("0")) + Decimal(line["subtotal"])
            revenue_items.setdefault(account_id, []).append(line["item_id"])
        accounts = set(revenue_totals)
        if receivable_account in accounts or (tax_total > 0 and tax_account in accounts) or (
                tax_total > 0 and tax_account == receivable_account):
            raise DocumentError("Receivable, revenue, and tax-payable accounts must be distinct.")
        splits = [SplitInput(receivable_account, document.original_amount,
                             f"Invoice {document.document_id} receivable")]
        for account_id in sorted(revenue_totals):
            amount = revenue_totals[account_id]
            if amount == 0:
                continue
            items = ", ".join(sorted(set(revenue_items[account_id])))
            splits.append(SplitInput(account_id, format(-amount, ".2f"),
                                     f"Invoice {document.document_id} revenue; items {items}"))
        if tax_total > 0:
            splits.append(SplitInput(tax_account, format(-tax_total, ".2f"),
                                     f"Invoice {document.document_id} sales-tax liability"))
        if inventory_enabled:
            inventory_asset = inventory_asset_account_id.strip()
            reserved_accounts = set(revenue_totals) | set(cogs_totals) | {receivable_account}
            if tax_account is not None:
                reserved_accounts.add(tax_account)
            if inventory_asset in reserved_accounts:
                raise DocumentError("Inventory asset, receivable, revenue, COGS and tax accounts must be distinct.")
            for account_id in sorted(cogs_totals):
                splits.append(SplitInput(account_id, format(cogs_totals[account_id], ".2f"),
                                         f"Invoice {document.document_id} FIFO cost of goods sold"))
            splits.append(SplitInput(inventory_asset,
                                     format(-sum(cogs_totals.values(), Decimal("0")), ".2f"),
                                     f"Invoice {document.document_id} inventory relieved"))
        if len(splits) < 2 or sum((Decimal(split.value) for split in splits), Decimal("0")) != 0:
            raise DocumentError("Invoice journal splits do not balance exactly.")
        return PostingCommand(command_id.strip(), company_id.strip(), posted_on.strip(),
                              currency.strip(), f"Invoice {document.document_id}", tuple(splits))

    def credit_posting_command(self, credit_id, *, command_id, company_id, posted_on,
                               currency, receivables_account_id, returns_account_id,
                               tax_payable_account_id=None):
        """Build a balanced sales-return credit memo journal."""
        key = credit_id.strip() if isinstance(credit_id, str) else ""
        document = self._documents.get(key)
        if document is None or document.kind != "credit" or not document.posting_required:
            raise DocumentError("A saved customer credit memo is required for journal preparation.")
        required = (command_id, company_id, posted_on, currency,
                    receivables_account_id, returns_account_id)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise DocumentError("Command, company, date, currency and credit memo accounts are required.")
        try:
            if date.fromisoformat(posted_on).isoformat() != posted_on:
                raise ValueError
        except ValueError as error:
            raise DocumentError("Posting date must use canonical YYYY-MM-DD format.") from error
        receivables, returns = receivables_account_id.strip(), returns_account_id.strip()
        if receivables == returns:
            raise DocumentError("Receivables and sales-return accounts must be distinct.")
        amount = Decimal(document.original_amount)
        tax = Decimal(document.tax_amount)
        if tax and (not isinstance(tax_payable_account_id, str) or
                    not tax_payable_account_id.strip()):
            raise DocumentError("A tax-payable account is required for a taxed credit memo.")
        tax_account = tax_payable_account_id.strip() if tax else None
        if tax_account and tax_account in {receivables, returns}:
            raise DocumentError("Receivables, returns and tax-payable accounts must be distinct.")
        splits = [SplitInput(receivables, format(-amount, ".2f"),
                             f"Credit memo {key} receivables"),
                  SplitInput(returns, format(Decimal(document.subtotal or document.original_amount), ".2f"),
                             f"Credit memo {key} sales returns")]
        if tax:
            splits.append(SplitInput(tax_account, format(tax, ".2f"),
                                     f"Credit memo {key} sales-tax liability reversal"))
        return PostingCommand(command_id.strip(), company_id.strip(), posted_on.strip(),
                              currency.strip(), f"Credit memo {key}", tuple(splits))

    def refund_posting_command(self, refund_source_id, *, command_id, company_id, posted_on,
                               currency, bank_account_id, receivables_account_id,
                               fee_expense_account_id=None):
        """Build a balanced cash payout against an issued customer credit memo."""
        source = refund_source_id.strip() if isinstance(refund_source_id, str) else ""
        settlement = next((row for row in self._payments if row[1] == source), None)
        if (settlement is None or self._settlement_types.get(source) != "refund" or
                self._documents[settlement[0]].kind != "credit"):
            raise DocumentError("A refund applied to a customer credit memo is required.")
        if any(not isinstance(value, str) or not value.strip() for value in
               (command_id, company_id, posted_on, currency, bank_account_id,
                receivables_account_id)):
            raise DocumentError("Command, company, date, currency, bank and receivables account are required.")
        try:
            if date.fromisoformat(posted_on).isoformat() != posted_on:
                raise ValueError
        except ValueError as error:
            raise DocumentError("Posting date must use canonical YYYY-MM-DD format.") from error
        amount = Decimal(settlement[2])
        fee = self._fees.get(source, Decimal("0"))
        bank, receivables = bank_account_id.strip(), receivables_account_id.strip()
        fee_id = fee_expense_account_id.strip() if fee else None
        if fee and (not isinstance(fee_expense_account_id, str) or not fee_id):
            raise DocumentError("A refund processor-fee expense account is required when fees were charged.")
        account_ids = {bank, receivables} | ({fee_id} if fee_id else set())
        if len(account_ids) != (3 if fee else 2):
            raise DocumentError("Bank, receivables and fee-expense accounts must be distinct.")
        splits = [SplitInput(receivables, format(amount, ".2f"),
                             f"Customer refund {source} credit balance"),
                  SplitInput(bank, format(-(amount + fee), ".2f"),
                             f"Customer refund {source} cash payout")]
        if fee:
            splits.append(SplitInput(fee_id, format(fee, ".2f"),
                                     f"Customer refund {source} processor fee"))
        return PostingCommand(command_id.strip(), company_id.strip(), posted_on.strip(),
                              currency.strip(), f"Customer refund {source}", tuple(splits))

    def payment_posting_command(self, payment_id, *, command_id, company_id, posted_on,
                                currency, bank_account_id, receivables_account_id,
                                fee_expense_account_id=None):
        """Build a balanced cash-receipt journal from a recorded customer payment."""
        payment_key = payment_id.strip() if isinstance(payment_id, str) else ""
        payment = self._payment_allocations.get(payment_key)
        if payment is None:
            raise DocumentError("A saved customer payment is required for journal preparation.")
        if any(not isinstance(value, str) or not value.strip() for value in
               (command_id, company_id, posted_on, currency, bank_account_id,
                receivables_account_id)):
            raise DocumentError("Command, company, date, currency, bank, and receivables account are required.")
        try:
            if date.fromisoformat(posted_on).isoformat() != posted_on:
                raise ValueError
        except ValueError as error:
            raise DocumentError("Posting date must use canonical YYYY-MM-DD format.") from error
        receipt = payment["receipt"]
        amount, fee = Decimal(receipt["amount"]), Decimal(receipt["fee"])
        bank_id, receivable_id = bank_account_id.strip(), receivables_account_id.strip()
        if fee > 0 and (not isinstance(fee_expense_account_id, str) or
                        not fee_expense_account_id.strip()):
            raise DocumentError("A processor-fee expense account is required when fees were charged.")
        fee_id = fee_expense_account_id.strip() if fee > 0 else None
        accounts = {bank_id, receivable_id}
        if fee_id is not None:
            accounts.add(fee_id)
        if len(accounts) != (3 if fee > 0 else 2):
            raise DocumentError("Bank, receivables, and fee-expense accounts must be distinct.")
        splits = [SplitInput(bank_id, format(amount - fee, ".2f"),
                             f"Customer payment {payment_key} net deposit"),
                  SplitInput(receivable_id, format(-amount, ".2f"),
                             f"Customer payment {payment_key} receivables")]
        if fee > 0:
            splits.append(SplitInput(fee_id, format(fee, ".2f"),
                                     f"Customer payment {payment_key} processor fee"))
        return PostingCommand(command_id.strip(), company_id.strip(), posted_on.strip(),
                              currency.strip(), f"Customer payment {payment_key}", tuple(splits))

    def bill_posting_command(self, bill_id, *, command_id, company_id, posted_on,
                             currency, payables_account_id, expense_account_id=None,
                             expense_account_ids=None, goods_received_account_id=None):
        """Build the balanced expense/payable journal for a saved vendor bill."""
        key = bill_id.strip() if isinstance(bill_id, str) else ""
        document = self._documents.get(key)
        if document is None or document.kind != "bill" or not document.posting_required:
            raise DocumentError("A saved posting-required vendor bill is required.")
        required = (command_id, company_id, posted_on, currency, payables_account_id)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise DocumentError("Command, company, date, currency, and payable account are required.")
        try:
            if date.fromisoformat(posted_on).isoformat() != posted_on:
                raise ValueError
        except ValueError as error:
            raise DocumentError("Posting date must use canonical YYYY-MM-DD format.") from error
        payable = payables_account_id.strip()
        if document.lines:
            receipt_lines = [line for line in document.lines if line.get("purchase_receipt_id") is not None]
            expense_lines = [line for line in document.lines if line.get("purchase_receipt_id") is None]
            if (receipt_lines and (not isinstance(goods_received_account_id, str) or
                                   not goods_received_account_id.strip())):
                raise DocumentError("Receipt-linked bill lines require a goods-received account.")
            if expense_account_id is not None:
                raise DocumentError("An itemized bill requires item-to-account mappings.")
            if expense_lines and not isinstance(expense_account_ids, Mapping):
                raise DocumentError("Every non-receipt bill item requires an expense mapping.")
            if not expense_lines and expense_account_ids not in (None, {}):
                raise DocumentError("An itemized bill requires item-to-expense account mappings.")
            normalized = {}
            for item_id, account_id in (expense_account_ids or {}).items():
                if (not isinstance(item_id, str) or not item_id.strip() or
                        not isinstance(account_id, str) or not account_id.strip() or
                        item_id.strip() in normalized):
                    raise DocumentError("Item expense mappings must have unique nonempty IDs.")
                normalized[item_id.strip()] = account_id.strip()
            item_ids = {line["item_id"] for line in expense_lines}
            if set(normalized) != item_ids:
                raise DocumentError("Expense mappings must exactly cover non-receipt bill items.")
            grouped = {}
            for line in document.lines:
                if line.get("purchase_receipt_id") is not None:
                    account_id = goods_received_account_id.strip()
                else:
                    account_id = normalized[line["item_id"]]
                grouped[account_id] = grouped.get(account_id, Decimal("0")) + Decimal(line["subtotal"])
            if payable in grouped or (receipt_lines and
                                      goods_received_account_id.strip() in set(normalized.values())):
                raise DocumentError("Payable, goods-received, and expense accounts must be distinct.")
            splits = [SplitInput(account_id, format(amount, ".2f"),
                                 f"Vendor bill {document.document_id} expense")
                      for account_id, amount in sorted(grouped.items())]
        else:
            if (not isinstance(expense_account_id, str) or not expense_account_id.strip() or
                    expense_account_ids is not None):
                raise DocumentError("A single expense account is required for this bill.")
            expense = expense_account_id.strip()
            if payable == expense:
                raise DocumentError("Payable and expense accounts must be distinct.")
            splits = [SplitInput(expense, document.original_amount,
                                 f"Vendor bill {document.document_id} expense")]
        splits.append(SplitInput(payable, format(-Decimal(document.original_amount), ".2f"),
                                 f"Vendor bill {document.document_id} payable"))
        return PostingCommand(command_id.strip(), company_id.strip(), posted_on.strip(),
                              currency.strip(), f"Vendor bill {document.document_id}", tuple(splits))

    def vendor_payment_posting_command(self, bill_id, settlement_source_id, *, command_id,
                                       company_id, posted_on, currency, bank_account_id,
                                       payables_account_id, fee_expense_account_id=None):
        """Build a vendor payment journal from an applied bill settlement."""
        bill_key = bill_id.strip() if isinstance(bill_id, str) else ""
        source_key = settlement_source_id.strip() if isinstance(settlement_source_id, str) else ""
        document = self._documents.get(bill_key)
        settlement = next((item for item in self._payments if item[0] == bill_key and
                           item[1] == source_key), None)
        if (document is None or document.kind != "bill" or settlement is None or
                self._settlement_types.get(source_key) not in {"payment", "deposit"}):
            raise DocumentError("A saved vendor bill payment is required for journal preparation.")
        if any(not isinstance(value, str) or not value.strip() for value in
               (command_id, company_id, posted_on, currency, bank_account_id, payables_account_id)):
            raise DocumentError("Command, company, date, currency, bank, and payable accounts are required.")
        try:
            if date.fromisoformat(posted_on).isoformat() != posted_on:
                raise ValueError
        except ValueError as error:
            raise DocumentError("Posting date must use canonical YYYY-MM-DD format.") from error
        bank, payable = bank_account_id.strip(), payables_account_id.strip()
        amount, fee = Decimal(settlement[2]), self._fees[source_key]
        if fee > 0 and (not isinstance(fee_expense_account_id, str) or
                        not fee_expense_account_id.strip()):
            raise DocumentError("A processor-fee expense account is required when fees were charged.")
        fee_account = fee_expense_account_id.strip() if fee > 0 else None
        accounts = {bank, payable}
        if fee_account is not None:
            accounts.add(fee_account)
        if len(accounts) != (3 if fee > 0 else 2):
            raise DocumentError("Bank, payable, and fee-expense accounts must be distinct.")
        # The vendor payment reduces AP by the settlement amount; processor
        # fees are an additional expense and cash outflow.
        splits = [SplitInput(bank, format(-(amount + fee), ".2f"),
                             f"Vendor payment {source_key} cash including fee"),
                  SplitInput(payable, format(amount, ".2f"),
                             f"Vendor payment {source_key} payable reduction")]
        if fee > 0:
            splits.append(SplitInput(fee_account, format(fee, ".2f"),
                                     f"Vendor payment {source_key} processor fee"))
        return PostingCommand(command_id.strip(), company_id.strip(), posted_on.strip(),
                              currency.strip(), f"Vendor payment {source_key}", tuple(splits))

    def add_documents(self, documents):
        if not isinstance(documents, (tuple, list)) or not documents:
            raise DocumentError("A nonempty document batch is required.")
        original = dict(self._documents)
        original_sources = set(self._source_ids)
        created = []
        try:
            for values in documents:
                if not isinstance(values, dict):
                    raise DocumentError("Batch documents must be objects.")
                allowed = {"kind", "document_id", "counterparty_id", "amount", "due_date", "source_id",
                           "project_id", "cost_code"}
                if set(values) - allowed:
                    raise DocumentError("Batch document fields are invalid.")
                created.append(self.add_document(values["kind"], values["document_id"],
                                                 values["counterparty_id"], values["amount"],
                                                 due_date=values.get("due_date"),
                                                 source_id=values.get("source_id"),
                                                 project_id=values.get("project_id"),
                                                 cost_code=values.get("cost_code")))
        except Exception:
            self._documents = original
            self._source_ids = original_sources
            raise
        return tuple(created)

    def aging(self, as_of):
        """Return open AR/AP balances in standard due-date aging buckets."""
        if not isinstance(as_of, date):
            raise DocumentError("Aging date must be a date.")
        buckets = {name: {"total": "0.00", "documents": []}
                   for name in ("current", "1_30", "31_60", "61_90", "over_90")}
        for document in self._documents.values():
            if not document.posting_required or document.due_date is None or Decimal(document.balance) <= 0:
                continue
            days_overdue = max(0, (as_of - document.due_date).days)
            bucket = ("current" if days_overdue == 0 else
                      "1_30" if days_overdue <= 30 else
                      "31_60" if days_overdue <= 60 else
                      "61_90" if days_overdue <= 90 else "over_90")
            entry = buckets[bucket]
            entry["total"] = _format(Decimal(entry["total"]) + Decimal(document.balance))
            entry["documents"].append({"document_id": document.document_id,
                                       "counterparty_id": document.counterparty_id,
                                       "kind": document.kind,
                                       "balance": document.balance,
                                       "due_date": document.due_date.isoformat(),
                                       "source_id": document.source_id})
        return _freeze(buckets)

    def record_collection_contact(self, document_id, *, contacted_on, actor_id, method,
                                  outcome, source_id, next_follow_up_on=None):
        """Durably record a sourced customer collection contact without posting a journal."""
        key = document_id.strip() if isinstance(document_id, str) else ""
        document = self._documents.get(key)
        if document is None or document.kind != "invoice" or not document.posting_required:
            raise DocumentError("Collection contacts require a saved customer invoice.")
        if Decimal(document.balance) <= 0:
            raise DocumentError("A paid invoice cannot receive a collection contact.")
        if (type(contacted_on) is not date or document.due_date is None or
                contacted_on <= document.due_date or not isinstance(actor_id, str) or
                not actor_id.strip()):
            raise DocumentError("Collection date and actor are required.")
        if not isinstance(method, str) or method not in {"email", "phone", "letter", "portal"}:
            raise DocumentError("Collection contact method is unsupported.")
        if (not isinstance(outcome, str) or
                outcome not in {"reached", "left_message", "no_response", "dispute", "promise_to_pay"}):
            raise DocumentError("Collection contact outcome is unsupported.")
        if next_follow_up_on is not None and (
                type(next_follow_up_on) is not date or next_follow_up_on < contacted_on):
            raise DocumentError("Collection follow-up date cannot precede the contact date.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Collection contact source ID is required.")
        source_key = source_id.strip()
        if source_key in self._source_ids:
            raise DocumentError("Collection contact source ID was already recorded.")
        event = {"source_id": source_key, "contacted_on": contacted_on.isoformat(),
                 "actor_id": actor_id.strip(), "method": method, "outcome": outcome,
                 "next_follow_up_on": (next_follow_up_on.isoformat()
                                       if next_follow_up_on is not None else None)}

        def operation():
            self._collection_events.setdefault(key, []).append(event)
            self._source_ids.add(source_key)
            return _freeze(event)
        return self._atomic(operation)

    def collection_history(self, document_id):
        key = document_id.strip() if isinstance(document_id, str) else ""
        if key not in self._documents:
            raise DocumentError("Collection invoice was not found.")
        return tuple(_freeze(event) for event in self._collection_events.get(key, ()))

    def collection_queue(self, as_of):
        if not isinstance(as_of, date):
            raise DocumentError("Collection queue date must be a date.")
        queue = []
        for document in self._documents.values():
            if (document.kind != "invoice" or not document.posting_required or
                    document.due_date is None or document.due_date >= as_of or
                    Decimal(document.balance) <= 0):
                continue
            events = self._collection_events.get(document.document_id, ())
            latest = events[-1] if events else None
            queue.append({"document_id": document.document_id,
                          "counterparty_id": document.counterparty_id,
                          "balance": document.balance,
                          "due_date": document.due_date.isoformat(),
                          "days_overdue": (as_of - document.due_date).days,
                          "source_id": document.source_id,
                          "last_contacted_on": latest["contacted_on"] if latest else None,
                          "last_outcome": latest["outcome"] if latest else None,
                          "next_follow_up_on": latest["next_follow_up_on"] if latest else None})
        return tuple(_freeze(item) for item in sorted(
            queue, key=lambda item: (item["due_date"], item["document_id"])))

    def forecast(self, start_date, horizon_days):
        if not isinstance(start_date, date) or type(horizon_days) is not int or horizon_days < 0:
            raise DocumentError("Forecast start date and horizon are invalid.")
        end_date = start_date.fromordinal(start_date.toordinal() + horizon_days)
        totals = {}
        for document in self._documents.values():
            if (not document.posting_required or document.due_date is None or
                    Decimal(document.balance) <= 0 or not start_date <= document.due_date <= end_date):
                continue
            counterparty = document.counterparty_id
            totals[counterparty] = _format(Decimal(totals.get(counterparty, "0")) + Decimal(document.balance))
        return _freeze(totals)

    def counterparty_summary(self):
        summary = {}
        for document in self._documents.values():
            if not document.posting_required:
                continue
            row = summary.setdefault(document.counterparty_id, {"original": Decimal("0"),
                                                                 "open": Decimal("0"),
                                                                 "settled": Decimal("0"),
                                                                 "source_ids": []})
            sign = Decimal("-1") if document.kind in {"credit", "refund"} else Decimal("1")
            original = Decimal(document.original_amount) * sign
            open_balance = Decimal(document.balance) * sign
            row["original"] += original
            row["open"] += open_balance
            row["settled"] += original - open_balance
            if document.source_id is not None:
                row["source_ids"].append(document.source_id)
            row["source_ids"].extend(source_id for document_id, source_id, amount in self._payments
                                     if document_id == document.document_id)
            row["source_ids"].extend(reversal["reversal_source_id"] for reversal in self._reversals.values()
                                     if reversal["document_id"] == document.document_id)
        return _freeze({counterparty: {key: (_format(value) if key != "source_ids" else
                                            tuple(sorted(set(value))))
                                      for key, value in values.items()}
                        for counterparty, values in sorted(summary.items())})

    def apply_payment(self, document_id, amount, source_id, *, fee="0.00"):
        if not isinstance(document_id, str) or not document_id.strip():
            raise DocumentError("Document ID is required.")
        document_key = document_id.strip()
        document = self._documents.get(document_key)
        if document is None:
            raise DocumentError("Document was not found.")
        if not document.posting_required:
            raise DocumentError("Nonposting documents cannot receive payments.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Payment source ID is required.")
        source_key = source_id.strip()
        if source_key in self._source_ids:
            raise DocumentError("Payment source was already applied.")
        payment = _amount(amount, "Payment amount")
        settlement_fee = _fee(fee)
        balance = Decimal(document.balance)
        if payment > balance:
            raise DocumentError("Payment exceeds the open balance.")
        document.balance = _format(balance - payment)
        document.status = "paid" if balance == payment else "partially_paid"
        self._payments.append((document_key, source_key, _format(payment)))
        self._fees[source_key] = settlement_fee
        self._settlement_types[source_key] = "payment"
        self._source_ids.add(source_key)
        return document

    def apply_refund(self, document_id, amount, source_id, *, fee="0.00"):
        return self._atomic(lambda: self._apply_refund(
            document_id, amount, source_id, fee=fee))

    def _apply_refund(self, document_id, amount, source_id, *, fee="0.00"):
        key = document_id.strip() if isinstance(document_id, str) else ""
        document = self._documents.get(key)
        if document is None or document.kind != "credit":
            raise DocumentError("Customer refunds must settle a saved credit memo.")
        document = self.apply_payment(document_id, amount, source_id, fee=fee)
        self._settlement_types[source_id.strip()] = "refund"
        return document

    def apply_deposit(self, document_id, amount, source_id, *, fee="0.00"):
        return self._atomic(lambda: self._apply_deposit(
            document_id, amount, source_id, fee=fee))

    def _apply_deposit(self, document_id, amount, source_id, *, fee):
        document = self.apply_payment(document_id, amount, source_id, fee=fee)
        self._settlement_types[source_id.strip()] = "deposit"
        return document

    def apply_settlements(self, settlements):
        return self._atomic(lambda: self._apply_settlements(settlements))

    def _apply_settlements(self, settlements):
        """Apply payment-like settlements atomically as one import batch."""
        if not isinstance(settlements, (tuple, list)) or not settlements:
            raise DocumentError("A nonempty settlement batch is required.")
        allowed = {"document_id", "amount", "source_id", "fee", "type"}
        original_documents = {
            key: Document(document.kind, document.document_id, document.counterparty_id,
                          document.original_amount, document.balance, document.status,
                          document.posting_required, document.due_date, document.source_id,
                          document.project_id, document.cost_code, document.subtotal,
                          document.tax_amount, document.lines, document.tax_source_ids)
            for key, document in self._documents.items()
        }
        original_payments = list(self._payments)
        original_fees = dict(self._fees)
        original_types = dict(self._settlement_types)
        original_sources = set(self._source_ids)
        try:
            results = []
            for values in settlements:
                if not isinstance(values, dict) or set(values) - allowed:
                    raise DocumentError("Batch settlement fields are invalid.")
                settlement_type = values.get("type", "payment")
                if settlement_type not in {"payment", "deposit", "refund"}:
                    raise DocumentError("Batch settlement type is unsupported.")
                if settlement_type == "refund":
                    document_id = (values.get("document_id").strip()
                                   if isinstance(values.get("document_id"), str) else "")
                    document = self._documents.get(document_id)
                    if document is None or document.kind != "credit":
                        raise DocumentError("Customer refund settlements must apply to a credit memo.")
                document = self.apply_payment(values.get("document_id"), values.get("amount"),
                                              values.get("source_id"), fee=values.get("fee", "0.00"))
                source_key = values["source_id"].strip()
                self._settlement_types[source_key] = settlement_type
                results.append(document)
        except Exception:
            self._documents = original_documents
            self._payments = original_payments
            self._fees = original_fees
            self._settlement_types = original_types
            self._source_ids = original_sources
            raise
        return tuple(results)

    def apply_customer_payment(self, payment_id, customer_id, amount, allocations, *, fee="0.00"):
        """Allocate one received customer payment across invoices atomically.

        Processor fees are distributed proportionally to applied invoice
        amounts; leftover cents go to the largest fractional remainder, with
        invoice ID as a deterministic tie-breaker.
        """
        if not all(isinstance(value, str) and value.strip()
                   for value in (payment_id, customer_id)):
            raise DocumentError("Payment and customer IDs are required.")
        payment_key, customer_key = payment_id.strip(), customer_id.strip()
        total = _amount(amount, "Payment amount")
        fee_value = _fee(fee)
        if fee_value.quantize(Decimal("0.01")) != fee_value or fee_value > total:
            raise DocumentError("Payment fee must use cent precision and not exceed the payment.")
        if not isinstance(allocations, (tuple, list)) or not allocations:
            raise DocumentError("A nonempty invoice allocation list is required.")
        normalized = []
        seen_documents = set()
        for item in allocations:
            if not isinstance(item, dict) or set(item) != {"document_id", "amount"}:
                raise DocumentError("Each invoice allocation requires document_id and amount.")
            document_id = item["document_id"].strip() if isinstance(item["document_id"], str) else ""
            if not document_id or document_id in seen_documents:
                raise DocumentError("Invoice allocation IDs must be nonempty and unique.")
            seen_documents.add(document_id)
            allocation_amount = _amount(item["amount"], "Invoice allocation")
            try:
                document = self.document_snapshot(document_id)
            except DocumentError:
                raise
            if (document.kind != "invoice" or document.counterparty_id != customer_key or
                    not document.posting_required):
                raise DocumentError("Every allocation must target an open invoice for the specified customer.")
            normalized.append((document_id, allocation_amount))
        if sum((item[1] for item in normalized), Decimal("0")) != total:
            raise DocumentError("Invoice allocations must equal the received payment amount exactly.")
        normalized.sort(key=lambda item: item[0])
        payload = {"customer_id": customer_key, "amount": _format(total),
                   "fee": _format(fee_value),
                   "allocations": [{"document_id": doc_id, "amount": _format(part)}
                                   for doc_id, part in normalized]}
        digest = content_hash(payload)
        prior = self._payment_allocations.get(payment_key)
        if prior is not None:
            if prior["digest"] != digest:
                raise DocumentError("Payment ID was reused with changed allocation details.")
            return prior["receipt"]
        if payment_key in self._source_ids:
            raise DocumentError("Payment ID was already used by another source record.")
        fee_cents = int((fee_value * 100).to_integral_value())
        shares = []
        for document_id, part in normalized:
            exact_cents = fee_value * part / total * 100
            cents = int(exact_cents.to_integral_value(rounding=ROUND_DOWN))
            shares.append({"document_id": document_id, "amount": part,
                           "fee_cents": cents, "remainder": exact_cents - cents})
        unassigned = fee_cents - sum(item["fee_cents"] for item in shares)
        for item in sorted(shares, key=lambda value: (-value["remainder"], value["document_id"]))[:unassigned]:
            item["fee_cents"] += 1
        settlements = []
        for item in shares:
            settlements.append({"document_id": item["document_id"],
                                "amount": _format(item["amount"]),
                                "source_id": f"customer-payment:{payment_key}:{item['document_id']}",
                                "fee": format(Decimal(item["fee_cents"]) / 100, ".2f"),
                                "type": "payment"})
        try:
            # The enclosing payment must save its allocation metadata in the same revision.
            self._apply_settlements(settlements)
        except DocumentError:
            raise
        receipt = MappingProxyType({"payment_id": payment_key, "customer_id": customer_key,
                                    "amount": format(total, ".2f"), "fee": format(fee_value, ".2f"),
                                    "unapplied": "0.00",
                                    "allocations": tuple(MappingProxyType(dict(item)) for item in settlements)})
        self._payment_allocations[payment_key] = {"digest": digest, "receipt": receipt}
        self._source_ids.add(payment_key)
        return receipt

    def reverse_customer_payment(self, payment_id, reversal_source_id):
        return self._atomic(lambda: self._reverse_customer_payment(payment_id, reversal_source_id))

    def _reverse_customer_payment(self, payment_id, reversal_source_id):
        """Reverse every invoice allocation attached to one posted customer payment."""
        payment_key = payment_id.strip() if isinstance(payment_id, str) else ""
        reversal_key = reversal_source_id.strip() if isinstance(reversal_source_id, str) else ""
        if not payment_key or not reversal_key:
            raise DocumentError("Customer payment and reversal source IDs are required.")
        payment = self._payment_allocations.get(payment_key)
        if payment is None:
            raise DocumentError("A saved customer payment is required for reversal.")
        allocations = payment["receipt"]["allocations"]
        prior = [value for value in self._reversals.values()
                 if value.get("payment_reversal_source_id") == reversal_key]
        if prior:
            if ({item["source_id"] for item in prior} !=
                    {item["source_id"] for item in allocations} or
                    any(item.get("customer_payment_id") != payment_key for item in prior)):
                raise DocumentError("Payment reversal source is already bound to another settlement.")
            return tuple(MappingProxyType(dict(item)) for item in sorted(
                prior, key=lambda value: value["document_id"]))
        if reversal_key in self._source_ids:
            raise DocumentError("Customer payment reversal source ID was already applied.")
        results = []
        for allocation in allocations:
            settlement_source = allocation["source_id"]
            if self._settlement_types.get(settlement_source) != "payment":
                raise DocumentError("Only ordinary customer payments can use this reversal workflow.")
            child_source = f"{reversal_key}:{allocation['document_id']}"
            reversal = dict(self.reverse_settlement(settlement_source, child_source))
            reversal["customer_payment_id"] = payment_key
            reversal["payment_reversal_source_id"] = reversal_key
            self._reversals[settlement_source] = reversal
            results.append(MappingProxyType(dict(reversal)))
        self._source_ids.add(reversal_key)
        return tuple(results)

    def reverse_settlement(self, source_id, reversal_source_id):
        if not isinstance(source_id, str) or not source_id.strip():
            raise DocumentError("Settlement source ID is required.")
        if not isinstance(reversal_source_id, str) or not reversal_source_id.strip():
            raise DocumentError("Settlement reversal source ID is required.")
        source_key, reversal_key = source_id.strip(), reversal_source_id.strip()
        if source_key in self._reversals:
            raise DocumentError("Settlement was already reversed.")
        if reversal_key in self._source_ids:
            raise DocumentError("Settlement reversal source ID was already applied.")
        payment = next((item for item in self._payments if item[1] == source_key), None)
        if payment is None:
            raise DocumentError("Settlement was not found.")
        document_id, _, amount = payment
        document = self._documents[document_id]
        restored = Decimal(document.balance) + Decimal(amount)
        if restored > Decimal(document.original_amount):
            raise DocumentError("Settlement reversal exceeds the original document amount.")
        credit_id = self._credit_sources.get(source_key)
        if credit_id is not None:
            credit = self._documents[credit_id]
            available = Decimal(credit.balance) + Decimal(amount)
            if available > Decimal(credit.original_amount):
                raise DocumentError("Reversal exceeds the original credit.")
            credit.balance = _format(available)
            credit.status = "open" if available == Decimal(credit.original_amount) else "partially_paid"
        document.balance = _format(restored)
        document.status = "open" if restored == Decimal(document.original_amount) else "partially_paid"
        reversal = {"document_id": document_id, "source_id": source_key,
                    "reversal_source_id": reversal_key, "amount": amount,
                    "fee": _format(self._fees.get(source_key, Decimal("0"))),
                    "type": self._settlement_types.get(source_key, "payment")}
        if credit_id is not None:
            reversal["credit_id"] = credit_id
        self._reversals[source_key] = reversal
        self._source_ids.add(reversal_key)
        return MappingProxyType(dict(reversal))

    def add_review_note(self, document_id, text, actor, source_id=None):
        document_key = document_id.strip() if isinstance(document_id, str) else document_id
        if document_key not in self._documents:
            raise DocumentError("Document was not found.")
        if not isinstance(text, str) or not text.strip() or not isinstance(actor, str) or not actor.strip():
            raise DocumentError("Review note text and actor are required.")
        source_key = None
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise DocumentError("Review note source ID must be a nonempty string.")
            source_key = source_id.strip()
            if source_key in self._source_ids:
                raise DocumentError("Review note source ID was already applied.")
        note = {"document_id": document_key, "text": text.strip(), "actor": actor.strip(),
                "sequence": len(self._review_notes.get(document_key, ())) + 1}
        if source_key is not None:
            note["source_id"] = source_key
            self._source_ids.add(source_key)
        self._review_notes.setdefault(document_key, []).append(note)
        return dict(note)

    def review_notes(self, document_id):
        document_key = document_id.strip() if isinstance(document_id, str) else document_id
        if document_key not in self._documents:
            raise DocumentError("Document was not found.")
        return tuple(MappingProxyType(dict(note))
                     for note in self._review_notes.get(document_key, ()))

    def apply_credit(self, credit_id, target_id, amount, source_id):
        credit_key = credit_id.strip() if isinstance(credit_id, str) else credit_id
        target_key = target_id.strip() if isinstance(target_id, str) else target_id
        credit = self._documents.get(credit_key)
        target = self._documents.get(target_key)
        if credit is None or target is None or credit.kind != "credit":
            raise DocumentError("A valid credit and target document are required.")
        if target.kind not in {"invoice", "bill"} or credit.counterparty_id != target.counterparty_id:
            raise DocumentError("Credit and target counterparty/document are incompatible.")
        if not isinstance(source_id, str) or not source_id.strip() or source_id.strip() in self._source_ids:
            raise DocumentError("Credit source ID was already applied or is missing.")
        value = _amount(amount, "Credit amount")
        credit_balance, target_balance = Decimal(credit.balance), Decimal(target.balance)
        if value > credit_balance or value > target_balance:
            raise DocumentError("Credit exceeds an open balance.")
        credit.balance = _format(credit_balance - value)
        target.balance = _format(target_balance - value)
        credit.status = "paid" if credit_balance == value else "partially_paid"
        target.status = "paid" if target_balance == value else "partially_paid"
        source_key = source_id.strip()
        self._payments.append((target_key, source_key, _format(value)))
        self._fees[source_key] = Decimal("0")
        self._settlement_types[source_key] = "credit"
        self._credit_sources[source_key] = credit_key
        self._source_ids.add(source_key)
        return target
