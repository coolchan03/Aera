"""Provider-neutral, token-scoped invoice payment links and verified callbacks.

Provider adapters own checkout creation and provider-native webhook signature
verification. This module never treats an unverified callback as a payment.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import secrets
from types import MappingProxyType
from urllib.parse import urlparse

from .ar_ap import ArApBook, DocumentError
from .provenance import content_hash


class PaymentLinkError(ValueError):
    """Invalid link request or untrusted/mismatched provider event."""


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

    def __init__(self, ar_book, adapters):
        if not isinstance(ar_book, ArApBook) or not isinstance(adapters, dict):
            raise PaymentLinkError("An AR/AP book and provider adapter mapping are required.")
        self._ar = ar_book
        self._adapters = dict(adapters)
        if any(provider not in self._PROVIDERS or
               getattr(adapter, "provider", None) != provider or
               not callable(getattr(adapter, "create_checkout", None)) or
               not callable(getattr(adapter, "verify_webhook", None))
               for provider, adapter in self._adapters.items()):
            raise PaymentLinkError("Provider adapters must implement supported checkout and verification methods.")
        self._links = {}
        self._receipts = {}
        self._events = {}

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
        link = {"link_id": link_id, "document_id": document_id, "provider": provider,
                "amount_limit": format(amount, ".2f"), "currency": currency,
                "expires_at": expiry.isoformat(), "url": url, "status": "open",
                "collected": Decimal("0"), "token_hash": hashlib.sha256(token.encode()).hexdigest()}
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
            self._ar.apply_payment(event.document_id, event.amount,
                                   f"payment-link:{provider}:{event.event_id}", fee=event.fee)
        except DocumentError as error:
            raise PaymentLinkError("Payment cannot be applied to the current invoice balance.") from error
        link["collected"] += amount
        link["status"] = "paid" if link["collected"] == Decimal(link["amount_limit"]) else "partially_paid"
        receipt = MappingProxyType({"provider": provider, "event_id": event.event_id,
                                    "document_id": event.document_id, "amount": format(amount, ".2f"),
                                    "fee": format(fee, ".2f"), "provider_reference": event.provider_reference,
                                    "status": "applied"})
        self._receipts[event_key] = receipt
        self._events[event_key] = (digest, receipt)
        return receipt
