"""Provider-neutral, token-scoped invoice payment links and verified callbacks.

Provider adapters own checkout creation and provider-native webhook signature
verification. This module never treats an unverified callback as a payment.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import secrets
from types import MappingProxyType
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, UUID, uuid5

from .ar_ap import ArApBook, DocumentError
from .models import PostingCommand, SplitInput
from .provenance import content_hash
from .storage import Receipt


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
            self._ar.apply_payment(event.document_id, event.amount,
                                   f"payment-link:{provider}:{event.event_id}", fee=event.fee)
        except DocumentError as error:
            raise PaymentLinkError("Payment cannot be applied to the current invoice balance.") from error
        link["collected"] += amount
        link["status"] = "paid" if link["collected"] == Decimal(link["amount_limit"]) else "partially_paid"
        receipt = MappingProxyType({"provider": provider, "event_id": event.event_id,
                                    "document_id": event.document_id, "amount": format(amount, ".2f"),
                                    "fee": format(fee, ".2f"), "provider_reference": event.provider_reference,
                                    "status": "pending_posting", "posting_status": "not_posted"})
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
        self._receipts[key] = frozen
        self._events[key] = (self._events[key][0], frozen)
        return frozen
