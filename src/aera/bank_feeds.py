"""Consent-scoped, review-only bank-feed synchronization records."""
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hashlib
from types import MappingProxyType
from .provenance import content_hash


class BankFeedError(ValueError):
    pass


class _TransportAdapter:
    provider = None

    def __init__(self, transport):
        if not callable(transport):
            raise BankFeedError("A provider transport must be callable.")
        self._transport = transport

    def fetch(self, *, account_id, credential):
        if not isinstance(account_id, str) or not account_id.strip():
            raise BankFeedError("A provider account ID is required.")
        if not isinstance(credential, str) or not credential.strip():
            raise BankFeedError("A provider credential is required.")
        result = self._transport(account_id=account_id.strip(), credential=credential)
        if not isinstance(result, dict) or set(result) != {"sync_id", "transactions"}:
            raise BankFeedError("Provider transport returned an invalid sync result.")
        return result


class SimpleFinAdapter(_TransportAdapter):
    provider = "simplefin"


class PlaidAdapter(_TransportAdapter):
    provider = "plaid"


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    return value


def _plain(value):
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


@dataclass(frozen=True)
class FeedSync:
    provider: str
    account_id: str
    sync_id: str
    transaction_hash: str
    transactions: tuple


class BankFeedBook:
    def __init__(self):
        self._syncs = {}
        self._consents = {}
        self._comparisons = []
        self._comparison_results = {}
        self._statements = []
        self._statement_results = {}
        self._statement_sources = set()
        self._consent_history = []
        self._classification_decisions = {}
        self._classification_history = []

    @property
    def discrepancy_history(self):
        return tuple(self._comparisons)

    @property
    def syncs(self):
        return tuple(self._syncs[key] for key in sorted(self._syncs))

    @property
    def statement_history(self):
        return tuple(self._statements)

    @property
    def consent_history(self):
        return tuple(self._consent_history)

    @property
    def classification_history(self):
        return tuple(self._classification_history)

    @staticmethod
    def _consent_fingerprint(consent_id):
        return hashlib.sha256(consent_id.encode("utf-8")).hexdigest()

    def grant_consent(self, *, provider, account_id, consent_id, permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        if not all(isinstance(value, str) and value.strip()
                   for value in (provider, account_id, consent_id)):
            raise BankFeedError("Provider, account, and consent IDs are required.")
        key = (provider.strip(), account_id.strip())
        consent_key = consent_id.strip()
        prior = self._consents.get(key)
        if prior is not None and prior != consent_key:
            raise BankFeedError("Revoke the existing feed consent before replacing it.")
        if prior is None:
            self._consents[key] = consent_key
            self._consent_history.append(MappingProxyType({
                "provider": key[0], "account_id": key[1],
                "consent_fingerprint": self._consent_fingerprint(consent_key),
                "status": "granted",
            }))
        return consent_key

    def revoke_consent(self, *, provider, account_id, consent_id, permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        if not all(isinstance(value, str) and value.strip()
                   for value in (provider, account_id, consent_id)):
            raise BankFeedError("Provider, account, and consent IDs are required.")
        key = (provider.strip(), account_id.strip())
        if self._consents.get(key) != consent_id.strip():
            raise BankFeedError("A matching feed consent is required.")
        del self._consents[key]
        self._consent_history.append(MappingProxyType({
            "provider": key[0], "account_id": key[1],
            "consent_fingerprint": self._consent_fingerprint(consent_id.strip()),
            "status": "revoked",
        }))
        return True

    @staticmethod
    def _consent(value):
        if not isinstance(value, str) or not value.strip():
            raise BankFeedError("Consent ID is required.")
        return value.strip()

    @staticmethod
    def _transactions(values, label):
        if not isinstance(values, (tuple, list)):
            raise BankFeedError("Transactions must be a sequence.")
        normalized = []
        seen_ids = set()
        for transaction in values:
            if not isinstance(transaction, dict) or not isinstance(transaction.get("id"), str) or not transaction["id"].strip():
                raise BankFeedError(f"Each transaction in {label} requires a stable ID.")
            if not isinstance(transaction.get("amount"), str):
                raise BankFeedError(f"Each transaction in {label} requires an exact decimal amount.")
            try:
                amount = Decimal(transaction["amount"])
            except InvalidOperation as error:
                raise BankFeedError(f"Each transaction in {label} requires an exact decimal amount.") from error
            if not amount.is_finite():
                raise BankFeedError(f"Each transaction in {label} requires a finite decimal amount.")
            canonical_amount = format(amount.normalize(), "f")
            if canonical_amount == "-0":
                canonical_amount = "0"
            transaction_id = transaction["id"].strip()
            if transaction_id in seen_ids:
                raise BankFeedError(f"A {label} contains duplicate transaction IDs.")
            seen_ids.add(transaction_id)
            normalized_transaction = dict(transaction)
            normalized_transaction["id"] = transaction_id
            normalized_transaction["amount"] = canonical_amount
            normalized.append(normalized_transaction)
        return normalized

    def sync(self, *, provider, account_id, consent_id, sync_id, transactions,
             permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        if not all(isinstance(value, str) and value.strip()
                   for value in (provider, account_id, sync_id)):
            raise BankFeedError("Provider, account, and sync IDs are required.")
        consent_key = (provider.strip(), account_id.strip())
        if self._consents.get(consent_key) != self._consent(consent_id):
            raise BankFeedError("A matching feed consent is required.")
        normalized = self._transactions(transactions, "sync")
        digest = content_hash(normalized)
        key = (provider.strip(), account_id.strip(), sync_id.strip())
        prior = self._syncs.get(key)
        if prior is not None:
            if prior.transaction_hash != digest:
                raise BankFeedError("Sync ID was reused with changed transaction content.")
            return prior
        frozen = tuple(_freeze(transaction) for transaction in normalized)
        record = FeedSync(key[0], key[1], key[2], digest, frozen)
        self._syncs[key] = record
        return record

    def review_queue(self, *, provider, account_id, sync_id, permissions=None, company_id=None):
        """List immutable bank rows with user classification kept separate from bank data."""
        if permissions is not None:
            permissions.authorize("view_bank_feed", company_id=company_id)
        if not all(isinstance(value, str) and value.strip()
                   for value in (provider, account_id, sync_id)):
            raise BankFeedError("Provider, account, and sync IDs are required.")
        key = (provider.strip(), account_id.strip(), sync_id.strip())
        sync = self._syncs.get(key)
        if sync is None:
            raise BankFeedError("Sync was not found.")
        rows = []
        for transaction in sync.transactions:
            transaction_id = transaction["id"]
            source_digest = content_hash(_plain(transaction))
            source_key = (sync.provider, sync.account_id, transaction_id, source_digest)
            decisions = self._classification_decisions.get(source_key, ())
            if decisions:
                latest = decisions[-1]["record"]
                if latest["sync_id"] == sync.sync_id:
                    rows.append(latest)
                else:
                    reused = _plain(latest)
                    reused["classification_sync_id"] = latest["sync_id"]
                    reused["sync_id"] = sync.sync_id
                    rows.append(_freeze(reused))
            else:
                rows.append(_freeze({
                    "provider": sync.provider, "account_id": sync.account_id,
                    "sync_id": sync.sync_id, "transaction_id": transaction_id,
                    "source_hash": source_digest, "source_transaction": transaction,
                    "status": "needs_review", "vendor_id": None,
                    "category_id": None, "ledger_account_id": None,
                    "reviewer_id": None, "review_id": None,
                }))
        return tuple(sorted(rows, key=lambda row: row["transaction_id"]))

    def review_transaction(self, *, provider, account_id, sync_id,
                           transaction_id, vendor_id, category_id, ledger_account_id,
                           reviewer_id, review_id, permissions=None, company_id=None):
        """Record an attributed classification decision without posting a journal."""
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        required = (provider, account_id, sync_id, transaction_id, vendor_id,
                    category_id, ledger_account_id, reviewer_id, review_id)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise BankFeedError("Feed identity, vendor, category, ledger account, reviewer and review IDs are required.")
        provider_key, account_key, sync_key = provider.strip(), account_id.strip(), sync_id.strip()
        sync = self._syncs.get((provider_key, account_key, sync_key))
        if sync is None:
            raise BankFeedError("Sync was not found.")
        transaction_key = transaction_id.strip()
        transaction = next((row for row in sync.transactions if row["id"] == transaction_key), None)
        if transaction is None:
            raise BankFeedError("Transaction was not found in the selected sync.")
        source_digest = content_hash(_plain(transaction))
        source_key = (provider_key, account_key, transaction_key, source_digest)
        decision = {
            "provider": provider_key, "account_id": account_key,
            "sync_id": sync_key, "transaction_id": transaction_key,
            "source_hash": source_digest, "source_transaction": transaction,
            "status": "reviewed", "vendor_id": vendor_id.strip(),
            "category_id": category_id.strip(),
            "ledger_account_id": ledger_account_id.strip(),
            "reviewer_id": reviewer_id.strip(), "review_id": review_id.strip(),
            "posting_status": "not_posted",
        }
        digest = content_hash(_plain(decision))
        prior = self._classification_decisions.get(source_key, ())
        prior_review = next((row for row in prior if row["review_id"] == review_id.strip()), None)
        if prior_review is not None:
            if prior_review["decision_hash"] != digest:
                raise BankFeedError("Review ID was reused with changed classification details.")
            return prior_review["record"]
        frozen = _freeze(decision)
        record = {"review_id": review_id.strip(), "decision_hash": digest, "record": frozen}
        self._classification_decisions.setdefault(source_key, []).append(record)
        self._classification_history.append(frozen)
        return frozen

    def sync_adapter(self, adapter, *, account_id, consent_id, credential,
                     permissions=None, company_id=None):
        """Fetch through an external adapter without retaining its credential."""
        provider = getattr(adapter, "provider", None)
        if not isinstance(provider, str) or not provider.strip():
            raise BankFeedError("A feed adapter must declare a provider.")
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        if not isinstance(account_id, str) or not account_id.strip():
            raise BankFeedError("A provider account ID is required.")
        provider_key, account_key = provider.strip(), account_id.strip()
        if self._consents.get((provider_key, account_key)) != self._consent(consent_id):
            raise BankFeedError("A matching feed consent is required.")
        if not isinstance(credential, str) or not credential.strip():
            raise BankFeedError("An adapter credential is required.")
        fetch = getattr(adapter, "fetch", None)
        if not callable(fetch):
            raise BankFeedError("A feed adapter must provide fetch().")
        result = fetch(account_id=account_key, credential=credential)
        if not isinstance(result, dict) or set(result) != {"sync_id", "transactions"}:
            raise BankFeedError("An adapter must return sync_id and transactions.")
        return self.sync(provider=provider_key, account_id=account_key, consent_id=consent_id,
                         sync_id=result["sync_id"], transactions=result["transactions"],
                         permissions=permissions, company_id=company_id)

    def compare(self, *, provider, account_id, consent_id, previous_sync_id, transactions,
                permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("view_bank_feed", company_id=company_id)
        if not all(isinstance(value, str) and value.strip()
                   for value in (provider, account_id, previous_sync_id)):
            raise BankFeedError("Provider, account, and previous sync IDs are required.")
        key = (provider.strip(), account_id.strip(), previous_sync_id.strip())
        if self._consents.get((provider.strip(), account_id.strip())) != self._consent(consent_id):
            raise BankFeedError("A matching feed consent is required.")
        prior = self._syncs.get(key)
        if prior is None:
            raise BankFeedError("Previous sync was not found.")
        current = {}
        normalized = self._transactions(transactions, "comparison")
        comparison_hash = content_hash(normalized)
        comparison_key = (key, comparison_hash)
        prior_result = self._comparison_results.get(comparison_key)
        if prior_result is not None:
            return prior_result
        for transaction in normalized:
            current[transaction["id"]] = transaction
        old = {transaction["id"].strip(): transaction for transaction in prior.transactions}
        result = {"added": tuple(sorted(set(current) - set(old))),
                  "deleted": tuple(sorted(set(old) - set(current))),
                  "changed": tuple(sorted(key for key in set(current) & set(old)
                                          if current[key] != old[key]))}
        history = {"provider": prior.provider, "account_id": prior.account_id,
                   "previous_sync_id": prior.sync_id, **result}
        frozen_result = MappingProxyType(result)
        self._comparisons.append(MappingProxyType(history))
        self._comparison_results[comparison_key] = frozen_result
        return frozen_result

    def reconcile_statement(self, *, provider, account_id, consent_id, sync_id,
                            beginning_balance, ending_balance, statement_source_id=None,
                            permissions=None, company_id=None):
        """Verify a synced transaction set ties beginning and ending balances."""
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        if not all(isinstance(value, str) and value.strip()
                   for value in (provider, account_id, sync_id)):
            raise BankFeedError("Provider, account, and sync IDs are required.")
        if self._consents.get((provider.strip(), account_id.strip())) != self._consent(consent_id):
            raise BankFeedError("A matching feed consent is required.")
        sync = self._syncs.get((provider.strip(), account_id.strip(), sync_id.strip()))
        if sync is None:
            raise BankFeedError("Sync was not found.")
        source = None
        if statement_source_id is not None:
            if not isinstance(statement_source_id, str) or not statement_source_id.strip():
                raise BankFeedError("Statement source ID must be a nonempty string.")
            source = statement_source_id.strip()
        if not isinstance(beginning_balance, str) or not isinstance(ending_balance, str):
            raise BankFeedError("Statement balances must be decimal strings.")
        try:
            start = Decimal(beginning_balance)
            end = Decimal(ending_balance)
        except (InvalidOperation, TypeError) as error:
            raise BankFeedError("Statement balances must be decimal strings.") from error
        if not start.is_finite() or not end.is_finite():
            raise BankFeedError("Statement balances must be finite.")
        statement_key = (sync.provider, sync.account_id, sync.sync_id,
                         format(start.normalize(), "f"), format(end.normalize(), "f"), source)
        prior_result = self._statement_results.get(statement_key)
        if prior_result is not None:
            return prior_result
        if source is not None and source in self._statement_sources:
            raise BankFeedError("Statement source ID has already been used.")
        total = start
        try:
            for transaction in sync.transactions:
                total += Decimal(transaction["amount"])
        except (KeyError, InvalidOperation, TypeError) as error:
            raise BankFeedError("Each synced transaction requires a decimal amount.") from error
        if total != end:
            raise BankFeedError("Statement ending balance does not tie to the synced transactions.")
        result = {"provider": sync.provider, "account_id": sync.account_id,
                  "sync_id": sync.sync_id, "beginning_balance": format(start, "f"),
                  "ending_balance": format(end, "f"),
                  "transaction_total": format(total - start, "f"), "tied": True}
        if source is not None:
            result["statement_source_id"] = source
            self._statement_sources.add(source)
        frozen = MappingProxyType(result)
        self._statements.append(frozen)
        self._statement_results[statement_key] = frozen
        return frozen
