"""Provider-neutral, token-scoped invoice payment links and verified callbacks.

Provider adapters own checkout creation and provider-native webhook signature
verification. This module never treats an unverified callback as a payment.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import secrets
import sqlite3
from contextlib import closing
from types import MappingProxyType
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, UUID, uuid5

from .ar_ap import ArApBook, DocumentError
from .models import PostingCommand, SplitInput
from .provenance import content_hash
from .storage import Receipt


class PaymentLinkError(ValueError):
    """Invalid link request or untrusted/mismatched provider event."""


def _plain(value):
    if isinstance(value, dict) or isinstance(value, MappingProxyType):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


@dataclass(frozen=True)
class VerifiedPaymentEvent:
    event_id: str
    token: str
    document_id: str
    amount: str
    currency: str
    fee: str
    status: str
    provider_reference: str


class SQLitePaymentLinkStore:
    """Persist checkout identities and verified settlement events without raw tokens."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS payment_links ("
                        "link_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)"
                    )
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS payment_events ("
                        "provider TEXT NOT NULL, event_id TEXT NOT NULL, event_hash TEXT NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL, "
                        "PRIMARY KEY (provider, event_id))"
                    )
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise PaymentLinkError("Durable payment-link storage could not be opened.") from error

    @staticmethod
    def _encode(value):
        payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             sort_keys=True, separators=(",", ":"))
        return content_hash(value), payload

    def load(self):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                links = connection.execute(
                    "SELECT payload_hash, payload FROM payment_links ORDER BY link_id").fetchall()
                events = connection.execute(
                    "SELECT event_hash, payload_hash, payload FROM payment_events "
                    "ORDER BY rowid").fetchall()
            decoded_links = []
            for digest, payload in links:
                value = json.loads(payload)
                if content_hash(value) != digest:
                    raise PaymentLinkError("Durable payment-link record failed its integrity check.")
                decoded_links.append(value)
            decoded_events = []
            for event_digest, payload_digest, payload in events:
                value = json.loads(payload)
                if content_hash(value) != payload_digest:
                    raise PaymentLinkError("Durable payment event failed its integrity check.")
                if value.get("event_digest") != event_digest:
                    raise PaymentLinkError("Durable payment event identity failed its integrity check.")
                decoded_events.append(value)
            return tuple(decoded_links), tuple(decoded_events)
        except PaymentLinkError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise PaymentLinkError("Durable payment-link records could not be read.") from error

    def create_link(self, link):
        value = dict(link)
        value["collected"] = format(value["collected"], "f")
        digest, payload = self._encode(value)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "INSERT INTO payment_links(link_id, payload_hash, payload) VALUES (?, ?, ?)",
                        (value["link_id"], digest, payload))
        except sqlite3.IntegrityError as error:
            raise PaymentLinkError("Payment link ID already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise PaymentLinkError("Payment link could not be saved.") from error

    def commit_event(self, link, event):
        link_value = dict(link)
        link_value["collected"] = format(link_value["collected"], "f")
        link_digest, link_payload = self._encode(link_value)
        event_digest = event["event_digest"]
        # The provider event digest also covers the raw token; the durable payload does not.
        event_payload = json.dumps(event, ensure_ascii=False, allow_nan=False,
                                   sort_keys=True, separators=(",", ":"))
        event_payload_hash = content_hash(event)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    prior = connection.execute(
                        "SELECT event_hash FROM payment_events WHERE provider = ? AND event_id = ?",
                        (event["provider"], event["event_id"])).fetchone()
                    if prior is not None:
                        if prior[0] != event_digest:
                            raise PaymentLinkError("Provider event identity was replayed with changed details.")
                        return
                    updated = connection.execute(
                        "UPDATE payment_links SET payload_hash = ?, payload = ? WHERE link_id = ?",
                        (link_digest, link_payload, link_value["link_id"]))
                    if updated.rowcount != 1:
                        raise PaymentLinkError("Payment link was not found in durable storage.")
                    connection.execute(
                        "INSERT INTO payment_events(provider, event_id, event_hash, payload_hash, payload) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (event["provider"], event["event_id"], event_digest,
                         event_payload_hash, event_payload))
        except PaymentLinkError:
            raise
        except sqlite3.Error as error:
            raise PaymentLinkError("Verified payment event could not be saved.") from error

    def save_receipt(self, provider, event_id, receipt):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    row = connection.execute(
                        "SELECT event_hash, payload FROM payment_events WHERE provider = ? AND event_id = ?",
                        (provider, event_id)).fetchone()
                    if row is None:
                        raise PaymentLinkError("Verified payment event was not found in durable storage.")
                    event_digest, payload = row
                    event = json.loads(payload)
                    event["receipt"] = _plain(receipt)
                    payload_hash, encoded = self._encode(event)
                    connection.execute(
                        "UPDATE payment_events SET payload_hash = ?, payload = ? "
                        "WHERE provider = ? AND event_id = ? AND event_hash = ?",
                        (payload_hash, encoded, provider, event_id, event_digest))
        except PaymentLinkError:
            raise
        except sqlite3.Error as error:
            raise PaymentLinkError("Payment posting receipt could not be saved.") from error


def _money(value, *, positive):
    if not isinstance(value, str):
        raise PaymentLinkError("Payment amounts must be exact decimal strings.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise PaymentLinkError("Payment amount is invalid.") from error
    if not amount.is_finite() or (amount <= 0 if positive else amount < 0):
        raise PaymentLinkError("Payment amount is outside the allowed range.")
    if amount.as_tuple().exponent < -2:
        raise PaymentLinkError("USD payment amounts may have at most two decimal places.")
    return amount


def _instant(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise PaymentLinkError("Link timestamps must be timezone-aware.")
    return value.astimezone(timezone.utc)


class PaymentLinkBook:
    """In-memory links; persist this book and adapter secrets in a secured service."""
    _PROVIDERS = frozenset({"stripe", "paypal", "square"})

    def __init__(self, ar_book, adapters, *, link_store=None):
        if not isinstance(ar_book, ArApBook) or not isinstance(adapters, dict):
            raise PaymentLinkError("An AR/AP book and provider adapter mapping are required.")
        if link_store is not None and not isinstance(link_store, SQLitePaymentLinkStore):
            raise PaymentLinkError("Payment-link storage must use SQLitePaymentLinkStore.")
        self._ar = ar_book
        self._adapters = dict(adapters)
        self._link_store = link_store
        if any(provider not in self._PROVIDERS or
               getattr(adapter, "provider", None) != provider or
               not callable(getattr(adapter, "create_checkout", None)) or
               not callable(getattr(adapter, "verify_webhook", None))
               for provider, adapter in self._adapters.items()):
            raise PaymentLinkError("Provider adapters must implement supported checkout and verification methods.")
        self._links = {}
        self._receipts = {}
        self._events = {}
        if link_store is not None:
            self._restore(link_store.load())

    def _restore(self, saved):
        links, events = saved
        for value in links:
            required = ("link_id", "document_id", "provider", "amount_limit", "currency",
                        "expires_at", "url", "status", "collected", "token_hash")
            if (not isinstance(value, dict)
                    or any(not isinstance(value.get(field), str) or not value[field].strip()
                           for field in required)
                    or value["provider"] not in self._PROVIDERS
                    or value["provider"] not in self._adapters
                    or value["currency"] != "USD"
                    or len(value["token_hash"]) != 64
                    or any(char not in "0123456789abcdef" for char in value["token_hash"])):
                raise PaymentLinkError("Durable payment-link identity is invalid.")
            try:
                amount = _money(value["amount_limit"], positive=True)
                collected = _money(value["collected"], positive=False)
                expires = datetime.fromisoformat(value["expires_at"])
            except (PaymentLinkError, ValueError) as error:
                raise PaymentLinkError("Durable payment-link values are invalid.") from error
            if (collected > amount or expires.tzinfo is None or not value["url"].startswith("https://")
                    or value["link_id"] in self._links):
                raise PaymentLinkError("Durable payment-link state is invalid.")
            try:
                document = self._ar.document_snapshot(value["document_id"])
            except DocumentError as error:
                raise PaymentLinkError("Durable payment link refers to a missing invoice.") from error
            if document.kind != "invoice":
                raise PaymentLinkError("Durable payment link does not refer to an invoice.")
            restored = dict(value)
            restored["collected"] = collected
            self._links[value["link_id"]] = restored
        totals = {link_id: Decimal("0") for link_id in self._links}
        for event in events:
            required = ("provider", "event_id", "event_digest", "link_id", "token_hash",
                        "document_id", "amount", "currency", "fee", "status",
                        "provider_reference", "receipt")
            if (not isinstance(event, dict)
                    or any(field not in event for field in required)
                    or any(not isinstance(event.get(field), str) or not event[field].strip()
                           for field in required if field != "receipt")
                    or not isinstance(event["receipt"], dict)):
                raise PaymentLinkError("Durable payment event is invalid.")
            link = self._links.get(event["link_id"])
            if (link is None or link["provider"] != event["provider"]
                    or link["document_id"] != event["document_id"]
                    or not hmac.compare_digest(link["token_hash"], event["token_hash"])
                    or event["currency"] != link["currency"] or event["status"] != "succeeded"):
                raise PaymentLinkError("Durable payment event does not match its invoice link.")
            amount = _money(event["amount"], positive=True)
            fee = _money(event["fee"], positive=False)
            if fee >= amount and fee != 0:
                raise PaymentLinkError("Durable payment event has an invalid processor fee.")
            if (len(event["event_digest"]) != 64
                    or any(char not in "0123456789abcdef" for char in event["event_digest"])):
                raise PaymentLinkError("Durable payment event digest is invalid.")
            receipt = event["receipt"]
            if (receipt.get("provider") != event["provider"]
                    or receipt.get("event_id") != event["event_id"]
                    or receipt.get("document_id") != event["document_id"]
                    or receipt.get("amount") != format(amount, ".2f")
                    or receipt.get("fee") != format(fee, ".2f")
                    or receipt.get("posting_status") not in {"not_posted", "posted"}):
                raise PaymentLinkError("Durable payment receipt does not match its verified event.")
            source_id = f"payment-link:{event['provider']}:{event['event_id']}"
            existing = next((item for item in self._ar.settlements if item["source_id"] == source_id), None)
            if existing is not None:
                if (existing["document_id"] != event["document_id"]
                        or Decimal(existing["amount"]) != amount
                        or Decimal(existing["fee"]) != fee):
                    raise PaymentLinkError("Existing AR settlement conflicts with durable payment evidence.")
            else:
                try:
                    self._ar.receive_payment(event["document_id"], format(amount, "f"), source_id,
                                             fee=format(fee, "f"))
                except DocumentError as error:
                    raise PaymentLinkError("Durable payment could not be restored to the invoice.") from error
            totals[event["link_id"]] += amount
            key = (event["provider"], event["event_id"])
            frozen_receipt = MappingProxyType(receipt)
            self._events[key] = (event["event_digest"], frozen_receipt)
            self._receipts[key] = frozen_receipt
        for link_id, total in totals.items():
            link = self._links[link_id]
            if total != link["collected"]:
                raise PaymentLinkError("Durable payment-link total does not match its events.")
            expected_status = ("paid" if total == Decimal(link["amount_limit"]) else
                               "partially_paid" if total > 0 else "open")
            if link["status"] != expected_status:
                raise PaymentLinkError("Durable payment-link status does not match its events.")

    @property
    def links(self):
        return tuple(MappingProxyType({key: value for key, value in link.items() if key != "token_hash"})
                     for link in sorted(self._links.values(), key=lambda item: item["link_id"]))

    @property
    def receipts(self):
        return tuple(self._receipts[key] for key in sorted(self._receipts))

    def create_link(self, link_id, document_id, provider, expires_at, *, currency="USD", now=None):
        if not isinstance(link_id, str) or not link_id.strip() or not isinstance(document_id, str) or not document_id.strip():
            raise PaymentLinkError("Link and invoice IDs are required.")
        link_id, document_id = link_id.strip(), document_id.strip()
        if link_id in self._links:
            raise PaymentLinkError("Payment link ID already exists.")
        if provider not in self._PROVIDERS or provider not in self._adapters:
            raise PaymentLinkError("The requested payment provider is not configured.")
        if currency != "USD":
            raise PaymentLinkError("Only USD payment links are currently supported.")
        timestamp = _instant(now if now is not None else datetime.now(timezone.utc))
        expiry = _instant(expires_at)
        if expiry <= timestamp:
            raise PaymentLinkError("Payment link expiry must be in the future.")
        try:
            document = self._ar.document_snapshot(document_id)
        except DocumentError as error:
            raise PaymentLinkError("Invoice was not found.") from error
        if document.kind != "invoice" or not document.posting_required or Decimal(document.balance) <= 0:
            raise PaymentLinkError("Payment links require an open, posting invoice.")
        amount = _money(document.balance, positive=True)
        token = secrets.token_urlsafe(32)
        try:
            url = self._adapters[provider].create_checkout(
                token=token, link_id=link_id, document_id=document_id,
                amount=format(amount, ".2f"), currency=currency, expires_at=expiry)
        except Exception as error:
            raise PaymentLinkError("Provider checkout creation failed.") from error
        parsed = urlparse(url) if isinstance(url, str) else None
        if parsed is None or parsed.scheme != "https" or not parsed.hostname:
            raise PaymentLinkError("Provider checkout must return a valid HTTPS URL.")
        if token in url:
            raise PaymentLinkError("Provider checkout URL must not expose the Aera payment token.")
        link = {"link_id": link_id, "document_id": document_id, "provider": provider,
                "amount_limit": format(amount, ".2f"), "currency": currency,
                "expires_at": expiry.isoformat(), "url": url, "status": "open",
                "collected": Decimal("0"), "token_hash": hashlib.sha256(token.encode()).hexdigest()}
        if self._link_store is not None:
            self._link_store.create_link(link)
        self._links[link_id] = link
        return MappingProxyType({"link_id": link_id, "url": url, "token": token,
                                 "amount_limit": link["amount_limit"], "currency": currency,
                                 "expires_at": link["expires_at"]})

    def record_webhook(self, provider, payload, signature, *, now=None):
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise PaymentLinkError("Provider is not configured.")
        try:
            event = adapter.verify_webhook(payload, signature)
        except Exception as error:
            raise PaymentLinkError("Provider webhook signature verification failed.") from error
        if type(event) is not VerifiedPaymentEvent:
            raise PaymentLinkError("Adapter must return a verified payment event.")
        if any(not isinstance(getattr(event, field), str) or not getattr(event, field).strip()
               for field in ("event_id", "token", "document_id", "currency", "status", "provider_reference")):
            raise PaymentLinkError("Verified provider event is missing required identity fields.")
        amount = _money(event.amount, positive=True)
        fee = _money(event.fee, positive=False)
        if fee >= amount and fee != 0:
            raise PaymentLinkError("Processor fee must be less than the successful payment amount.")
        if event.status != "succeeded" or event.currency != "USD":
            raise PaymentLinkError("Only successful USD payments can settle an invoice.")
        event_key = (provider, event.event_id)
        normalized = {"event_id": event.event_id, "token": event.token,
                      "document_id": event.document_id, "amount": event.amount,
                      "currency": event.currency, "fee": event.fee,
                      "status": event.status, "provider_reference": event.provider_reference}
        digest = content_hash(normalized)
        if event_key in self._events:
            prior_digest, receipt = self._events[event_key]
            if not hmac.compare_digest(prior_digest, digest):
                raise PaymentLinkError("Provider event identity was replayed with changed details.")
            return receipt
        token_hash = hashlib.sha256(event.token.encode()).hexdigest()
        link = next((item for item in self._links.values()
                     if item["document_id"] == event.document_id and item["provider"] == provider and
                     hmac.compare_digest(item["token_hash"], token_hash)), None)
        if link is None:
            raise PaymentLinkError("Payment event does not match an issued invoice link.")
        timestamp = _instant(now if now is not None else datetime.now(timezone.utc))
        if timestamp >= datetime.fromisoformat(link["expires_at"]):
            raise PaymentLinkError("Payment link has expired.")
        if link["collected"] + amount > Decimal(link["amount_limit"]):
            raise PaymentLinkError("Payment exceeds the amount authorized by the link.")
        try:
            source_id = f"payment-link:{provider}:{event.event_id}"
            existing = next((item for item in self._ar.settlements if item["source_id"] == source_id), None)
            if existing is not None:
                if (existing["document_id"] != event.document_id
                        or Decimal(existing["amount"]) != amount
                        or Decimal(existing["fee"]) != fee):
                    raise PaymentLinkError("Existing AR settlement conflicts with verified payment details.")
            else:
                self._ar.receive_payment(event.document_id, event.amount, source_id, fee=event.fee)
        except DocumentError as error:
            raise PaymentLinkError("Payment cannot be applied to the current invoice balance.") from error
        link["collected"] += amount
        link["status"] = "paid" if link["collected"] == Decimal(link["amount_limit"]) else "partially_paid"
        receipt = MappingProxyType({"provider": provider, "event_id": event.event_id,
                                    "document_id": event.document_id, "amount": format(amount, ".2f"),
                                    "fee": format(fee, ".2f"), "provider_reference": event.provider_reference,
                                    "status": "pending_posting", "posting_status": "not_posted"})
        if self._link_store is not None:
            durable_event = {"provider": provider, "event_id": event.event_id,
                             "event_digest": digest, "link_id": link["link_id"],
                             "token_hash": token_hash, "document_id": event.document_id,
                             "amount": format(amount, ".2f"), "currency": event.currency,
                             "fee": format(fee, ".2f"), "status": event.status,
                             "provider_reference": event.provider_reference,
                             "receipt": _plain(receipt)}
            try:
                self._link_store.commit_event(link, durable_event)
            except Exception:
                link["collected"] -= amount
                link["status"] = "open" if link["collected"] == 0 else "partially_paid"
                raise
        self._receipts[event_key] = receipt
        self._events[event_key] = (digest, receipt)
        return receipt

    @staticmethod
    def _posting_id(provider, event_id, company_id, currency, clearing_account_id,
                    receivable_account_id, fee_account_id):
        identity = "|".join((provider, event_id, company_id, currency,
                             clearing_account_id, receivable_account_id, fee_account_id or ""))
        return str(uuid5(NAMESPACE_URL, "aera-payment-link-posting:" + identity))

    def posting_command(self, provider, event_id, *, company_id, currency,
                        posted_on, clearing_account_id, receivable_account_id,
                        fee_account_id=None):
        """Build the balanced, deterministic ledger command for a verified payment.

        Account mappings are explicit. Publication still goes through
        CompanyService and its authorization/approval boundary.
        """
        key = (provider, event_id)
        receipt = self._receipts.get(key)
        if receipt is None:
            raise PaymentLinkError("A verified payment receipt is required before ledger posting.")
        required = (provider, event_id, company_id, currency, clearing_account_id,
                    receivable_account_id)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise PaymentLinkError("Payment, company, currency, and ledger account IDs are required.")
        if fee_account_id is not None and (not isinstance(fee_account_id, str) or not fee_account_id.strip()):
            raise PaymentLinkError("Processor fee account mapping must be nonempty when supplied.")
        if not isinstance(posted_on, date) or currency.strip().upper() != "USD":
            raise PaymentLinkError("Posting date is required and only USD is supported.")
        fee = Decimal(receipt["fee"])
        if fee and fee_account_id is None:
            raise PaymentLinkError("A processor fee account mapping is required when a fee was charged.")
        clearing_id = clearing_account_id.strip()
        receivable_id = receivable_account_id.strip()
        fee_id = fee_account_id.strip() if fee_account_id else None
        if clearing_id == receivable_id or (fee_id is not None and fee_id in {clearing_id, receivable_id}):
            raise PaymentLinkError("Clearing, receivable, and fee accounts must be distinct.")
        amount = Decimal(receipt["amount"])
        splits = [SplitInput(clearing_id, format(amount - fee, ".2f"))]
        if fee:
            splits.append(SplitInput(fee_id, format(fee, ".2f")))
        splits.append(SplitInput(receivable_id, format(-amount, ".2f")))
        command_id = self._posting_id(provider, event_id, company_id.strip(),
                                      currency.strip().upper(), clearing_id,
                                      receivable_id, fee_id)
        memo = f"Verified {provider} payment {receipt['provider_reference']}; invoice {receipt['document_id']}"
        splits = tuple(SplitInput(split.account_id, split.value, memo) for split in splits)
        return PostingCommand(command_id, company_id.strip(), posted_on.isoformat(),
                              currency.strip().upper(), "Invoice payment processor settlement", splits)

    def mark_posted(self, provider, event_id, *, command, native_receipt,
                    permissions=None, company_id=None):
        """Retain native ledger receipt matching the deterministic payment command."""
        key = (provider, event_id)
        record = self._receipts.get(key)
        if record is None:
            raise PaymentLinkError("Verified payment receipt was not found.")
        if permissions is not None:
            permissions.authorize("post_journal", company_id=company_id)
        if not isinstance(command, PostingCommand) or not isinstance(native_receipt, Receipt):
            raise PaymentLinkError("Posting command and native receipt are required.")
        if not isinstance(company_id, str) or not company_id.strip() or command.company_id != company_id.strip():
            raise PaymentLinkError("Posting receipt company scope is required and must match the command.")
        if type(native_receipt.generation) is not int or native_receipt.generation < 1:
            raise PaymentLinkError("A successful native posting receipt is required.")
        if not isinstance(native_receipt.payload_hash, str) or len(native_receipt.payload_hash) != 64 or any(
                char not in "0123456789abcdef" for char in native_receipt.payload_hash):
            raise PaymentLinkError("Native posting receipt payload hash is invalid.")
        try:
            if UUID(native_receipt.native_transaction_id).int == 0:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as error:
            raise PaymentLinkError("Native transaction ID must be a nonzero UUID.") from error
        expected_command = self.posting_command(
            provider, event_id, company_id=company_id.strip(), currency=command.currency,
            posted_on=date.fromisoformat(command.posted_on),
            clearing_account_id=command.splits[0].account_id,
            receivable_account_id=command.splits[-1].account_id,
            fee_account_id=command.splits[1].account_id if len(command.splits) == 3 else None)
        expected = expected_command.command_id
        if native_receipt.command_id != expected or command != expected_command:
            raise PaymentLinkError("Native receipt does not match the verified payment posting command.")
        if record["posting_status"] == "posted":
            if record["posting_receipt_id"] == native_receipt.command_id and record["native_transaction_id"] == native_receipt.native_transaction_id:
                return record
            raise PaymentLinkError("Payment already has a different native posting receipt.")
        updated = dict(record)
        updated.update(status="posted", posting_status="posted",
                       posting_receipt_id=native_receipt.command_id,
                       native_transaction_id=native_receipt.native_transaction_id,
                       posting_generation=native_receipt.generation,
                       posting_payload_hash=native_receipt.payload_hash)
        frozen = MappingProxyType(updated)
        if self._link_store is not None:
            self._link_store.save_receipt(provider, event_id, frozen)
        self._receipts[key] = frozen
        self._events[key] = (self._events[key][0], frozen)
        return frozen
