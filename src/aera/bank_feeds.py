"""Consent-scoped, review-only bank-feed synchronization records."""
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import sqlite3
import threading
import time
from types import MappingProxyType
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from .models import PostingCommand, SplitInput
from .provenance import content_hash
from .storage import Receipt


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


class SQLiteBankFeedSyncStore:
    """Persist immutable provider sync batches without storing bank credentials."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS feed_syncs ("
                        "provider TEXT NOT NULL, account_id TEXT NOT NULL, sync_id TEXT NOT NULL, "
                        "transaction_hash TEXT NOT NULL, payload TEXT NOT NULL, "
                        "PRIMARY KEY (provider, account_id, sync_id))"
                    )
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS classification_events ("
                        "event_id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, "
                        "account_id TEXT NOT NULL, transaction_id TEXT NOT NULL, source_hash TEXT NOT NULL, "
                        "review_id TEXT NOT NULL, event_hash TEXT NOT NULL, payload TEXT NOT NULL, "
                        "UNIQUE (provider, account_id, transaction_id, source_hash, review_id, event_hash))"
                    )
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS reconciliation_statements ("
                        "event_hash TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)"
                    )
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS feed_comparisons ("
                        "event_hash TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, payload TEXT NOT NULL)"
                    )
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise BankFeedError("Durable bank-feed transaction storage could not be opened.") from error

    @staticmethod
    def _payload(transactions):
        return json.dumps(_plain(transactions), ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":"))

    def load(self):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                rows = connection.execute(
                    "SELECT provider, account_id, sync_id, transaction_hash, payload "
                    "FROM feed_syncs ORDER BY provider, account_id, sync_id").fetchall()
            records = []
            for provider, account_id, sync_id, digest, payload in rows:
                transactions = json.loads(payload)
                if content_hash(transactions) != digest:
                    raise BankFeedError("Durable bank-feed transaction content failed its integrity check.")
                records.append(FeedSync(provider, account_id, sync_id, digest,
                                        tuple(_freeze(item) for item in transactions)))
            return tuple(records)
        except BankFeedError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise BankFeedError("Durable bank-feed transaction records could not be read.") from error

    def save(self, record):
        payload = self._payload(record.transactions)
        key = (record.provider, record.account_id, record.sync_id)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    existing = connection.execute(
                        "SELECT transaction_hash, payload FROM feed_syncs "
                        "WHERE provider = ? AND account_id = ? AND sync_id = ?", key).fetchone()
                    if existing is None:
                        connection.execute(
                            "INSERT INTO feed_syncs(provider, account_id, sync_id, transaction_hash, payload) "
                            "VALUES (?, ?, ?, ?, ?)", (*key, record.transaction_hash, payload))
                    elif existing != (record.transaction_hash, payload):
                        raise BankFeedError("Sync ID was reused with changed transaction content.")
        except BankFeedError:
            raise
        except sqlite3.Error as error:
            raise BankFeedError("Bank-feed transaction batch could not be saved.") from error

    def load_classifications(self):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                rows = connection.execute(
                    "SELECT event_hash, payload FROM classification_events ORDER BY event_id").fetchall()
            events = []
            for digest, payload in rows:
                record = json.loads(payload)
                if content_hash(record) != digest:
                    raise BankFeedError("Durable bank-feed review history failed its integrity check.")
                events.append(record)
            return tuple(events)
        except BankFeedError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise BankFeedError("Durable bank-feed review history could not be read.") from error

    def save_classification(self, record):
        plain = _plain(record)
        payload = json.dumps(plain, ensure_ascii=False, allow_nan=False,
                             sort_keys=True, separators=(",", ":"))
        digest = content_hash(plain)
        decision = plain["record"]
        key = (decision["provider"], decision["account_id"], decision["transaction_id"],
               decision["source_hash"], plain["review_id"], digest)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    prior = connection.execute(
                        "SELECT payload FROM classification_events WHERE provider = ? AND account_id = ? "
                        "AND transaction_id = ? AND source_hash = ? AND review_id = ? "
                        "ORDER BY event_id DESC LIMIT 1", key[:5]).fetchone()
                    if prior is not None:
                        prior_event = json.loads(prior[0])
                        if prior_event.get("decision_hash") != plain.get("decision_hash"):
                            raise BankFeedError("Review ID was reused with changed classification details.")
                    connection.execute(
                        "INSERT OR IGNORE INTO classification_events "
                        "(provider, account_id, transaction_id, source_hash, review_id, event_hash, payload) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (*key, payload))
        except BankFeedError:
            raise
        except sqlite3.Error as error:
            raise BankFeedError("Bank-feed review history could not be saved.") from error

    def _save_event(self, table, event_key, value, error_message):
        plain = _plain(value)
        event_hash = content_hash(event_key)
        payload_hash = content_hash(plain)
        payload = json.dumps(plain, ensure_ascii=False, allow_nan=False,
                             sort_keys=True, separators=(",", ":"))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    prior = connection.execute(
                        f"SELECT payload_hash, payload FROM {table} WHERE event_hash = ?",
                        (event_hash,)).fetchone()
                    if prior is not None:
                        if prior != (payload_hash, payload):
                            raise BankFeedError(error_message)
                        return
                    connection.execute(
                        f"INSERT INTO {table}(event_hash, payload_hash, payload) VALUES (?, ?, ?)",
                        (event_hash, payload_hash, payload))
        except BankFeedError:
            raise
        except sqlite3.Error as error:
            raise BankFeedError(error_message) from error

    def _load_events(self, table, error_message):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                rows = connection.execute(
                    f"SELECT payload_hash, payload FROM {table} ORDER BY rowid").fetchall()
            values = []
            for digest, payload in rows:
                value = json.loads(payload)
                if content_hash(value) != digest:
                    raise BankFeedError("Durable bank-feed history failed its integrity check.")
                values.append(value)
            return tuple(values)
        except BankFeedError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise BankFeedError(error_message) from error

    def save_statement(self, key, statement):
        self._save_event("reconciliation_statements", key, statement,
                         "Reconciliation statement could not be saved.")

    def load_statements(self):
        return self._load_events("reconciliation_statements",
                                 "Durable reconciliation statements could not be read.")

    def save_comparison(self, key, comparison):
        self._save_event("feed_comparisons", key, comparison,
                         "Bank-feed discrepancy could not be saved.")

    def load_comparisons(self):
        return self._load_events("feed_comparisons",
                                 "Durable bank-feed discrepancies could not be read.")


class SQLiteBankFeedScheduleStore:
    """Durably retain server sync schedules without persisting consent values."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS schedules ("
                        "schedule_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
                    )
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS run_history ("
                        "schedule_id TEXT NOT NULL, attempted_at TEXT NOT NULL, payload TEXT NOT NULL, "
                        "PRIMARY KEY (schedule_id, attempted_at))"
                    )
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS schedule_claims ("
                        "schedule_id TEXT PRIMARY KEY, owner_token TEXT NOT NULL, lease_until TEXT NOT NULL)"
                    )
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise BankFeedError("Durable bank-feed schedule storage could not be opened.") from error

    @staticmethod
    def _encode(record):
        return json.dumps(record, sort_keys=True, separators=(",", ":"),
                          default=lambda value: value.isoformat()
                          if isinstance(value, datetime) else str(value))

    @staticmethod
    def _schedule_payload(schedule):
        return {key: value for key, value in schedule.items() if key != "consent_id"}

    def load(self):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                schedules = [json.loads(payload) for (payload,) in connection.execute(
                    "SELECT payload FROM schedules ORDER BY schedule_id")]
                history = [json.loads(payload) for (payload,) in connection.execute(
                    "SELECT payload FROM run_history ORDER BY attempted_at, schedule_id")]
        except (sqlite3.Error, json.JSONDecodeError) as error:
            raise BankFeedError("Durable bank-feed schedule records could not be read.") from error
        for schedule in schedules:
            schedule["next_run_at"] = datetime.fromisoformat(schedule["next_run_at"])
        for run in history:
            run["attempted_at"] = datetime.fromisoformat(run["attempted_at"])
            if isinstance(run.get("retry_at"), str):
                run["retry_at"] = datetime.fromisoformat(run["retry_at"])
        return tuple(schedules), tuple(history)

    def create_schedule(self, schedule):
        payload = self._encode(self._schedule_payload(schedule))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("INSERT INTO schedules(schedule_id, payload) VALUES (?, ?)",
                                       (schedule["schedule_id"], payload))
        except sqlite3.IntegrityError as error:
            raise BankFeedError("Bank-feed schedule ID already exists in durable storage.") from error
        except sqlite3.Error as error:
            raise BankFeedError("Bank-feed schedule could not be saved.") from error

    def update_schedule(self, schedule):
        payload = self._encode(self._schedule_payload(schedule))
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    result = connection.execute("UPDATE schedules SET payload = ? WHERE schedule_id = ?",
                                                (payload, schedule["schedule_id"]))
                    if result.rowcount != 1:
                        raise BankFeedError("Bank-feed schedule was not found in durable storage.")
        except sqlite3.Error as error:
            raise BankFeedError("Bank-feed schedule update failed.") from error

    def claim_due(self, schedule_id, timestamp, *, lease_seconds=900):
        if (not isinstance(schedule_id, str) or not schedule_id.strip()
                or not isinstance(timestamp, datetime) or timestamp.tzinfo is None
                or type(lease_seconds) is not int or lease_seconds < 60):
            raise BankFeedError("A due schedule ID, aware time, and valid claim lease are required.")
        now = timestamp.astimezone(timezone.utc)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute("SELECT payload FROM schedules WHERE schedule_id = ?",
                                             (schedule_id.strip(),)).fetchone()
                    if row is None:
                        return None
                    schedule = json.loads(row[0])
                    if (not schedule.get("enabled")
                            or datetime.fromisoformat(schedule["next_run_at"]).astimezone(timezone.utc) > now):
                        return None
                    claim = connection.execute(
                        "SELECT lease_until FROM schedule_claims WHERE schedule_id = ?",
                        (schedule_id.strip(),)).fetchone()
                    if claim is not None and datetime.fromisoformat(claim[0]) > now:
                        return None
                    token = uuid4().hex
                    lease_until = (now + timedelta(seconds=lease_seconds)).isoformat()
                    connection.execute(
                        "INSERT INTO schedule_claims(schedule_id, owner_token, lease_until) VALUES (?, ?, ?) "
                        "ON CONFLICT(schedule_id) DO UPDATE SET owner_token = excluded.owner_token, "
                        "lease_until = excluded.lease_until",
                        (schedule_id.strip(), token, lease_until))
                    return token
        except (sqlite3.Error, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise BankFeedError("Bank-feed schedule could not be claimed safely.") from error

    def renew_claim(self, schedule_id, claim_token, timestamp, *, lease_seconds=900):
        """Extend a live worker lease without allowing an expired claim to revive."""
        if (not isinstance(schedule_id, str) or not schedule_id.strip()
                or not isinstance(claim_token, str) or not claim_token.strip()
                or not isinstance(timestamp, datetime) or timestamp.tzinfo is None
                or timestamp.utcoffset() is None or type(lease_seconds) is not int
                or lease_seconds < 60):
            raise BankFeedError("Schedule lease renewal requires an identity, aware time and valid duration.")
        now = timestamp.astimezone(timezone.utc)
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    result = connection.execute(
                        "UPDATE schedule_claims SET lease_until = ? "
                        "WHERE schedule_id = ? AND owner_token = ? AND lease_until > ?",
                        ((now + timedelta(seconds=lease_seconds)).isoformat(),
                         schedule_id.strip(), claim_token.strip(), now.isoformat()))
                    if result.rowcount != 1:
                        raise BankFeedError("Schedule lease expired or belongs to another worker.")
        except BankFeedError:
            raise
        except sqlite3.Error as error:
            raise BankFeedError("Bank-feed schedule lease could not be renewed.") from error

    def record_run(self, schedule, run, *, claim_token):
        if not isinstance(claim_token, str) or not claim_token:
            raise BankFeedError("A valid bank-feed schedule claim is required to record a run.")
        schedule_payload = self._encode(self._schedule_payload(schedule))
        run_payload = self._encode(run)
        attempt_key = run["attempted_at"].isoformat()
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    result = connection.execute(
                        "UPDATE schedules SET payload = ? WHERE schedule_id = ?",
                        (schedule_payload, schedule["schedule_id"]))
                    if result.rowcount != 1:
                        raise BankFeedError("Bank-feed schedule was not found in durable storage.")
                    claim = connection.execute(
                        "DELETE FROM schedule_claims WHERE schedule_id = ? AND owner_token = ?",
                        (schedule["schedule_id"], claim_token))
                    if claim.rowcount != 1:
                        raise BankFeedError("Bank-feed schedule claim expired or was replaced before completion.")
                    connection.execute(
                        "INSERT INTO run_history(schedule_id, attempted_at, payload) VALUES (?, ?, ?)",
                        (schedule["schedule_id"], attempt_key, run_payload))
        except sqlite3.IntegrityError as error:
            raise BankFeedError("Bank-feed run already exists for this schedule and time.") from error
        except sqlite3.Error as error:
            raise BankFeedError("Bank-feed run history could not be recorded.") from error


class BankFeedScheduler:
    """Due-run coordinator for a server/OS worker; secrets stay in its resolver."""

    def __init__(self, book, adapters, credential_resolver, *, schedule_store=None):
        if not isinstance(book, BankFeedBook) or not isinstance(adapters, dict) or not callable(credential_resolver):
            raise BankFeedError("A feed book, adapter mapping, and credential resolver are required.")
        if schedule_store is not None and not isinstance(schedule_store, SQLiteBankFeedScheduleStore):
            raise BankFeedError("Schedule storage must use SQLiteBankFeedScheduleStore.")
        self._book = book
        self._adapters = dict(adapters)
        self._credential_resolver = credential_resolver
        self._schedule_store = schedule_store
        self._schedules = {}
        self._history = []
        if schedule_store is not None:
            schedules, history = schedule_store.load()
            for schedule in schedules:
                consent_id = book._consents.get((schedule["provider"], schedule["account_id"]))
                if (consent_id is None or BankFeedBook._consent_fingerprint(consent_id)
                        != schedule["consent_fingerprint"]):
                    consent_id = None
                schedule["consent_id"] = consent_id
                self._schedules[schedule["schedule_id"]] = schedule
            self._history = [MappingProxyType(run) for run in history]

    @property
    def schedules(self):
        return tuple(MappingProxyType({name: value for name, value in self._schedules[key].items()
                                       if name != "consent_id"} | {
                                           "consent_fingerprint": self._schedules[key]["consent_fingerprint"]})
                     for key in sorted(self._schedules))

    @property
    def history(self):
        return tuple(self._history)

    @staticmethod
    def _aware(value, label):
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise BankFeedError(f"{label} must be timezone-aware.")
        return value.astimezone(timezone.utc)

    def create_schedule(self, schedule_id, *, provider, account_id, consent_id,
                        credential_ref, interval_seconds, next_run_at,
                        permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        required = (schedule_id, provider, account_id, consent_id, credential_ref)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise BankFeedError("Schedule, provider, account, consent, and external credential reference are required.")
        key = schedule_id.strip()
        provider_key, account_key = provider.strip(), account_id.strip()
        if key in self._schedules:
            raise BankFeedError("Bank-feed schedule ID already exists.")
        adapter = self._adapters.get(provider_key)
        if adapter is None or getattr(adapter, "provider", None) != provider_key:
            raise BankFeedError("A matching provider adapter must be configured.")
        if type(interval_seconds) is not int or not 60 <= interval_seconds <= 30 * 24 * 60 * 60:
            raise BankFeedError("Sync interval must be from one minute through 30 days.")
        next_run = self._aware(next_run_at, "Next run time")
        consent_key = self._book._consents.get((provider_key, account_key))
        if consent_key != self._book._consent(consent_id):
            raise BankFeedError("A matching active bank-feed consent is required.")
        record = {"schedule_id": key, "provider": provider_key, "account_id": account_key,
                  "consent_id": consent_key, "credential_ref": credential_ref.strip(),
                  "consent_fingerprint": BankFeedBook._consent_fingerprint(consent_key),
                  "interval_seconds": interval_seconds, "next_run_at": next_run,
                  "enabled": True, "status": "scheduled", "last_sync_id": None,
                  "last_error_type": None, "failure_count": 0}
        if self._schedule_store is not None:
            self._schedule_store.create_schedule(record)
        self._schedules[key] = record
        return next(item for item in self.schedules if item["schedule_id"] == key)

    def cancel_schedule(self, schedule_id, *, permissions=None, company_id=None):
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        if not isinstance(schedule_id, str) or schedule_id.strip() not in self._schedules:
            raise BankFeedError("Bank-feed schedule was not found.")
        schedule = self._schedules[schedule_id.strip()]
        updated = {**schedule, "enabled": False, "status": "cancelled"}
        if self._schedule_store is not None:
            self._schedule_store.update_schedule(updated)
        schedule.update(updated)
        return next(item for item in self.schedules if item["schedule_id"] == schedule_id.strip())

    def run_due(self, *, now=None, permissions=None, company_id=None):
        """Execute due schedules once. A service/OS worker must call this method."""
        if permissions is not None:
            permissions.authorize("manage_bank_feed", company_id=company_id)
        timestamp = self._aware(now if now is not None else datetime.now(timezone.utc), "Run time")
        outcomes = []
        for schedule_id in sorted(self._schedules):
            schedule = self._schedules[schedule_id]
            if not schedule["enabled"] or schedule["next_run_at"] > timestamp:
                continue
            claim_token = None
            if self._schedule_store is not None:
                claim_token = self._schedule_store.claim_due(schedule_id, timestamp)
                if claim_token is None:
                    continue
            lease_stop, lease_thread = None, None
            run = {"schedule_id": schedule_id, "provider": schedule["provider"],
                   "account_id": schedule["account_id"], "attempted_at": timestamp}
            active = self._book._consents.get((schedule["provider"], schedule["account_id"]))
            if schedule["consent_id"] is None or active != schedule["consent_id"]:
                run.update(status="consent_revoked")
                schedule.update(status="consent_revoked", enabled=False)
            else:
                if claim_token is not None:
                    lease_stop = threading.Event()
                    started = time.monotonic()

                    def renew_lease():
                        while not lease_stop.wait(300):
                            elapsed = max(0, int(time.monotonic() - started))
                            try:
                                self._schedule_store.renew_claim(
                                    schedule_id, claim_token,
                                    timestamp + timedelta(seconds=elapsed))
                            except BankFeedError:
                                return

                    lease_thread = threading.Thread(
                        target=renew_lease, name=f"aera-feed-lease-{schedule_id}", daemon=True)
                    lease_thread.start()
                try:
                    credential = self._credential_resolver(schedule["credential_ref"])
                    if not isinstance(credential, str) or not credential.strip():
                        raise BankFeedError("Credential resolver returned no usable credential.")
                    sync = self._book.sync_adapter(
                        self._adapters[schedule["provider"]], account_id=schedule["account_id"],
                        consent_id=schedule["consent_id"], credential=credential,
                        permissions=permissions, company_id=company_id)
                    run.update(status="succeeded", sync_id=sync.sync_id,
                               transaction_count=len(sync.transactions))
                    schedule.update(status="succeeded", next_run_at=timestamp +
                                    timedelta(seconds=schedule["interval_seconds"]),
                                    last_sync_id=sync.sync_id, last_error_type=None,
                                    failure_count=0)
                except Exception as error:
                    failure_count = schedule["failure_count"] + 1
                    retry_seconds = min(
                        schedule["interval_seconds"],
                        60 * (2 ** min(failure_count - 1, 20)))
                    retry_at = timestamp + timedelta(seconds=retry_seconds)
                    run.update(status="failed", error_type=type(error).__name__, retry_at=retry_at)
                    schedule.update(status="failed", last_error_type=type(error).__name__,
                                    failure_count=failure_count, next_run_at=retry_at)
                finally:
                    if lease_stop is not None:
                        lease_stop.set()
                    if lease_thread is not None:
                        lease_thread.join()
            frozen = MappingProxyType(run)
            if self._schedule_store is not None:
                self._schedule_store.record_run(schedule, run, claim_token=claim_token)
            self._history.append(frozen)
            outcomes.append(frozen)
        return tuple(outcomes)


class BankFeedBook:
    def __init__(self, *, sync_store=None):
        if sync_store is not None and not isinstance(sync_store, SQLiteBankFeedSyncStore):
            raise BankFeedError("Sync storage must use SQLiteBankFeedSyncStore.")
        self._sync_store = sync_store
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
        if sync_store is not None:
            for record in sync_store.load():
                if not all(isinstance(value, str) and value.strip()
                           for value in (record.provider, record.account_id, record.sync_id)):
                    raise BankFeedError("Durable bank-feed sync identity is invalid.")
                normalized = self._transactions(_plain(record.transactions), "stored sync")
                if content_hash(normalized) != record.transaction_hash:
                    raise BankFeedError("Durable bank-feed transaction content failed its integrity check.")
                key = (record.provider, record.account_id, record.sync_id)
                self._syncs[key] = FeedSync(*key, record.transaction_hash,
                                            tuple(_freeze(item) for item in normalized))
            for event in sync_store.load_classifications():
                if (not isinstance(event, dict) or not isinstance(event.get("record"), dict)
                        or not isinstance(event.get("decision_hash"), str)
                        or not isinstance(event.get("review_id"), str)):
                    raise BankFeedError("Durable bank-feed review event is invalid.")
                decision = event["record"]
                required = ("provider", "account_id", "sync_id", "transaction_id", "source_hash",
                            "review_id", "status")
                if (not isinstance(decision, dict)
                        or any(not isinstance(decision.get(field), str) or not decision[field].strip()
                               for field in required)
                        or not isinstance(decision.get("source_transaction"), Mapping)
                        or decision["status"] != "reviewed"
                        or decision["review_id"] != event["review_id"]):
                    raise BankFeedError("Durable bank-feed review record is invalid.")
                identity = (decision["provider"], decision["account_id"], decision["sync_id"])
                source_sync = self._syncs.get(identity)
                source = next((row for row in source_sync.transactions
                               if row["id"] == decision["transaction_id"]), None) if source_sync else None
                reviewed_content = {key: value for key, value in decision.items()
                                    if key != "decision_hash" and not key.startswith("posting_")
                                    and key != "native_transaction_id"}
                reviewed_content["posting_status"] = "not_posted"
                if (source is None or content_hash(_plain(source)) != decision["source_hash"]
                        or content_hash(_plain(decision["source_transaction"])) != decision["source_hash"]
                        or content_hash(_plain(reviewed_content)) != event["decision_hash"]):
                    raise BankFeedError("Durable bank-feed review record does not match its source.")
                frozen = _freeze(decision)
                source_key = (identity[0], identity[1], decision["transaction_id"], decision["source_hash"])
                history = self._classification_decisions.setdefault(source_key, [])
                existing = next((item for item in history if item["review_id"] == decision["review_id"]), None)
                event = {"review_id": decision["review_id"],
                         "decision_hash": event["decision_hash"], "record": frozen}
                if existing is None:
                    history.append(event)
                else:
                    history[history.index(existing)] = event
                self._classification_history.append(frozen)
            for statement in sync_store.load_statements():
                required = ("provider", "account_id", "sync_id", "beginning_balance",
                            "ending_balance", "transaction_total")
                if (not isinstance(statement, dict)
                        or any(not isinstance(statement.get(field), str) or not statement[field].strip()
                               for field in required)
                        or statement.get("tied") is not True):
                    raise BankFeedError("Durable bank-feed reconciliation is invalid.")
                identity = (statement["provider"], statement["account_id"], statement["sync_id"])
                sync = self._syncs.get(identity)
                if sync is None:
                    raise BankFeedError("Durable bank-feed reconciliation refers to a missing sync.")
                try:
                    start = Decimal(statement["beginning_balance"])
                    end = Decimal(statement["ending_balance"])
                    total = sum((Decimal(row["amount"]) for row in sync.transactions), start)
                except (InvalidOperation, TypeError, KeyError) as error:
                    raise BankFeedError("Durable bank-feed reconciliation has invalid amounts.") from error
                if (not start.is_finite() or not end.is_finite() or total != end
                        or format(total - start, "f") != statement["transaction_total"]):
                    raise BankFeedError("Durable bank-feed reconciliation does not tie to its sync.")
                source = statement.get("statement_source_id")
                if source is not None:
                    if not isinstance(source, str) or not source.strip() or source in self._statement_sources:
                        raise BankFeedError("Durable bank statement source identity is invalid or duplicated.")
                    self._statement_sources.add(source)
                key = (identity[0], identity[1], identity[2], format(start.normalize(), "f"),
                       format(end.normalize(), "f"), source)
                frozen = _freeze(statement)
                self._statements.append(frozen)
                self._statement_results[key] = frozen
            for comparison in sync_store.load_comparisons():
                if (not isinstance(comparison, dict)
                        or not isinstance(comparison.get("comparison_key"), list)
                        or len(comparison["comparison_key"]) != 2
                        or not isinstance(comparison.get("history"), dict)
                        or not isinstance(comparison.get("result"), dict)):
                    raise BankFeedError("Durable bank-feed discrepancy record is invalid.")
                prior_key, digest = comparison["comparison_key"]
                if (not isinstance(prior_key, list) or len(prior_key) != 3
                        or not all(isinstance(value, str) and value.strip() for value in prior_key)
                        or not isinstance(digest, str) or len(digest) != 64
                        or any(char not in "0123456789abcdef" for char in digest)):
                    raise BankFeedError("Durable bank-feed discrepancy identity is invalid.")
                key = tuple(prior_key)
                prior = self._syncs.get(key)
                history = comparison["history"]
                values = comparison["result"]
                if (prior is None or history.get("provider") != prior.provider
                        or history.get("account_id") != prior.account_id
                        or history.get("previous_sync_id") != prior.sync_id
                        or any(not isinstance(values.get(name), list)
                               for name in ("added", "deleted", "changed"))
                        or any(history.get(name) != values.get(name)
                               for name in ("added", "deleted", "changed"))):
                    raise BankFeedError("Durable bank-feed discrepancy is not tied to its previous sync.")
                frozen_history = _freeze(history)
                frozen_result = MappingProxyType({name: tuple(values[name])
                                                  for name in ("added", "deleted", "changed")})
                comparison_key = (key, digest)
                self._comparisons.append(frozen_history)
                self._comparison_results[comparison_key] = frozen_result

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
        if self._sync_store is not None:
            self._sync_store.save(record)
        self._syncs[key] = record
        return record

    def review_queue(self, *, provider, account_id, sync_id, permissions=None, company_id=None,
                     rules=()):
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
        rules = tuple(rules)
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
                suggestions = {}
                if rules:
                    from .rules import apply_rules, bank_line_from_dict
                    try:
                        line = bank_line_from_dict({
                            "line_id": transaction_id, "account_id": sync.account_id,
                            "description": transaction.get("description") or transaction.get("payee"),
                            "vendor": transaction.get("payee") or "",
                            "memo": transaction.get("memo") or "",
                            "on": transaction.get("date"), "amount": transaction.get("amount"),
                        })
                    except ValueError:
                        suggestions["rule_explanation"] = "Incomplete bank data. Review manually."
                    else:
                        result = apply_rules(rules, line)
                        suggestions.update(proposal=result.proposal,
                                           matched_rule_ids=result.matched_rule_ids,
                                           rule_explanation=result.explanation)
                rows.append(_freeze({
                    **suggestions,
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
        prior_posting = any(
            old_provider == provider_key and old_account == account_key and old_transaction == transaction_key
            and any(item["record"].get("posting_status") == "posted" for item in records)
            for (old_provider, old_account, old_transaction, _old_digest), records
            in self._classification_decisions.items())
        if prior_posting:
            raise BankFeedError("A posted bank transaction requires a journal reversal before reclassification.")
        prior_review = next((row for row in prior if row["review_id"] == review_id.strip()), None)
        if prior_review is not None:
            if prior_review["decision_hash"] != digest:
                raise BankFeedError("Review ID was reused with changed classification details.")
            return prior_review["record"]
        frozen = _freeze(decision)
        record = {"review_id": review_id.strip(), "decision_hash": digest, "record": frozen}
        if self._sync_store is not None:
            self._sync_store.save_classification(record)
        self._classification_decisions.setdefault(source_key, []).append(record)
        self._classification_history.append(frozen)
        return frozen

    @staticmethod
    def _posting_command_id(*, provider, account_id, transaction_id, source_hash,
                            review_id, bank_ledger_account_id, company_id, currency):
        identity = "|".join((provider, account_id, transaction_id, source_hash, review_id,
                             bank_ledger_account_id, company_id, currency))
        return str(uuid5(NAMESPACE_URL, "aera-bank-feed-posting:" + identity))

    def posting_command(self, *, provider, account_id, sync_id, transaction_id,
                        company_id, currency, bank_ledger_account_id,
                        permissions=None):
        """Build a deterministic journal command from a reviewed bank row.

        `bank_ledger_account_id` is an explicit local account mapping; provider
        account IDs are never assumed to be local ledger identities.
        """
        required = (provider, account_id, sync_id, transaction_id,
                    company_id, currency, bank_ledger_account_id)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise BankFeedError("Bank row, company, currency, and local ledger account IDs are required.")
        row = next((item for item in self.review_queue(provider=provider, account_id=account_id,
                                                       sync_id=sync_id, permissions=permissions,
                                                       company_id=company_id)
                    if item["transaction_id"] == transaction_id.strip()), None)
        if row is None or row["status"] != "reviewed":
            raise BankFeedError("Only a reviewed bank transaction can be prepared for posting.")
        source = row["source_transaction"]
        raw_date = source.get("date")
        if not isinstance(raw_date, str) or len(raw_date) != 10:
            raise BankFeedError("Bank transaction must have an ISO calendar date before posting.")
        try:
            posted_on = date.fromisoformat(raw_date)
        except ValueError as error:
            raise BankFeedError("Bank transaction date is invalid.") from error
        if posted_on.isoformat() != raw_date:
            raise BankFeedError("Bank transaction date must use YYYY-MM-DD format.")
        amount_text = source.get("amount")
        try:
            amount = Decimal(amount_text)
        except (InvalidOperation, TypeError) as error:
            raise BankFeedError("Bank transaction amount is invalid.") from error
        if not amount.is_finite() or amount == 0:
            raise BankFeedError("Zero or non-finite bank transactions cannot be posted.")
        amount_string = format(amount, "f")
        counter_amount = format(-amount, "f")
        command_id = self._posting_command_id(
            provider=row["provider"], account_id=row["account_id"],
            transaction_id=row["transaction_id"], source_hash=row["source_hash"],
            review_id=row["review_id"], bank_ledger_account_id=bank_ledger_account_id.strip(),
            company_id=company_id.strip(), currency=currency.strip().upper())
        payee = source.get("payee")
        description = (payee.strip() if isinstance(payee, str) and payee.strip()
                       else "Bank feed transaction")
        memo = (f"Bank feed {row['provider']} transaction {row['transaction_id']}; "
                f"vendor {row['vendor_id']}; category {row['category_id']}; "
                f"source {row['source_hash']}")
        return PostingCommand(
            command_id, company_id.strip(), posted_on.isoformat(), currency.strip().upper(),
            description,
            (SplitInput(bank_ledger_account_id.strip(), amount_string, memo),
             SplitInput(row["ledger_account_id"], counter_amount, memo)))

    def mark_posted(self, *, provider, account_id, sync_id, transaction_id, source_hash,
                    review_id, receipt, company_id, currency, bank_ledger_account_id,
                    permissions=None):
        """Record the native receipt after successful journal publication."""
        if permissions is not None:
            permissions.authorize("post_journal", company_id=company_id)
        values = (provider, account_id, sync_id, transaction_id, source_hash, review_id,
                  company_id, currency, bank_ledger_account_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise BankFeedError("Posting receipt, reviewed source, and account mapping are required.")
        if not isinstance(receipt, Receipt) or type(receipt.generation) is not int or receipt.generation < 1:
            raise BankFeedError("A successful native posting receipt is required.")
        if not isinstance(receipt.payload_hash, str) or len(receipt.payload_hash) != 64 or any(
                character not in "0123456789abcdef" for character in receipt.payload_hash):
            raise BankFeedError("Native posting receipt payload hash is invalid.")
        try:
            if UUID(receipt.native_transaction_id).int == 0:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as error:
            raise BankFeedError("Native posting transaction ID must be a nonzero UUID.") from error
        provider_key, account_key = provider.strip(), account_id.strip()
        transaction_key, digest = transaction_id.strip(), source_hash.strip()
        sync = self._syncs.get((provider_key, account_key, sync_id.strip()))
        if sync is None:
            raise BankFeedError("Sync was not found.")
        source_row = next((item for item in sync.transactions if item["id"] == transaction_key), None)
        if source_row is None or content_hash(_plain(source_row)) != digest:
            raise BankFeedError("Posting receipt does not match the current bank source row.")
        key = (provider_key, account_key, transaction_key, digest)
        decisions = self._classification_decisions.get(key)
        decision = next((item for item in decisions or () if item["review_id"] == review_id.strip()), None)
        if decision is None:
            raise BankFeedError("Reviewed bank classification was not found.")
        record = decision["record"]
        expected = self._posting_command_id(
            provider=provider_key, account_id=account_key, transaction_id=transaction_key,
            source_hash=digest, review_id=review_id.strip(),
            bank_ledger_account_id=bank_ledger_account_id.strip(),
            company_id=company_id.strip(), currency=currency.strip().upper())
        if receipt.command_id != expected:
            raise BankFeedError("Native posting receipt command does not match the reviewed row.")
        if record["posting_status"] == "posted":
            if (record.get("posting_command_id"), record.get("posting_receipt_id"),
                    record.get("native_transaction_id")) == (
                    expected, receipt.command_id, receipt.native_transaction_id):
                return record
            raise BankFeedError("Bank transaction already has a different posting receipt.")
        updated = _plain(record)
        updated.update(posting_status="posted", posting_command_id=expected,
                       posting_receipt_id=receipt.command_id,
                       native_transaction_id=receipt.native_transaction_id,
                       posting_generation=receipt.generation,
                       posting_payload_hash=receipt.payload_hash)
        frozen = _freeze(updated)
        if self._sync_store is not None:
            self._sync_store.save_classification({"review_id": review_id.strip(),
                                                  "decision_hash": decision["decision_hash"],
                                                  "record": frozen})
        replacement = {**decision, "record": frozen}
        revised = list(decisions)
        revised[revised.index(decision)] = replacement
        self._classification_decisions[key] = revised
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
        affected_ids = set(result["deleted"]) | set(result["changed"])
        posted_ids = []
        for transaction_id in sorted(affected_ids):
            transaction = old[transaction_id]
            source_hash = content_hash(_plain(transaction))
            decisions = self._classification_decisions.get(
                (prior.provider, prior.account_id, transaction_id, source_hash), ())
            if any(item["record"].get("posting_status") == "posted" for item in decisions):
                posted_ids.append(transaction_id)
        stale_statements = tuple(
            statement for statement in self._statements
            if statement.get("provider") == prior.provider
            and statement.get("account_id") == prior.account_id
            and statement.get("sync_id") == prior.sync_id
            and statement.get("tied") is True
            and any(result.values())
        )
        reconciled = tuple(sorted(
            statement["statement_source_id"] for statement in stale_statements
            if isinstance(statement.get("statement_source_id"), str)
        ))
        history = {"provider": prior.provider, "account_id": prior.account_id,
                   "previous_sync_id": prior.sync_id, **result,
                   "posted_transaction_ids": tuple(posted_ids),
                   "reconciled_statement_ids": reconciled,
                   "reconciled_statement_count": len(stale_statements)}
        frozen_result = MappingProxyType(result)
        if self._sync_store is not None:
            self._sync_store.save_comparison(
                comparison_key, {"comparison_key": [list(key), comparison_hash],
                                 "history": history, "result": result})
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
        frozen = MappingProxyType(result)
        if self._sync_store is not None:
            self._sync_store.save_statement(statement_key, result)
        if source is not None:
            self._statement_sources.add(source)
        self._statements.append(frozen)
        self._statement_results[statement_key] = frozen
        return frozen
