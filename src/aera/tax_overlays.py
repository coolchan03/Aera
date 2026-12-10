"""Durable, approved tax-only journal overlays kept outside the financial ledger."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
import sqlite3

from .permissions import UserPermissions
from .taxora import TaxoraContractError, validate_adjustment_proposal


class TaxOverlayStoreError(ValueError):
    pass


class SQLiteTaxOverlayStore:
    """Integrity-checked, revisioned SQLite snapshots for tax overlay approvals."""

    @staticmethod
    def _canonical(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":"))

    def __init__(self, path):
        self.path = str(path)
        if not self.path.strip():
            raise TaxOverlayStoreError("Tax overlay storage path is required.")
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS tax_overlay_state ("
                        "company_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS tax_overlay_revisions ("
                        "company_id TEXT NOT NULL, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL, "
                        "PRIMARY KEY(company_id, revision))")
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise TaxOverlayStoreError("Tax overlay storage could not be initialized.") from error

    @classmethod
    def _digest(cls, value):
        return sha256(cls._canonical(value).encode("utf-8")).hexdigest()

    def load(self, company_id):
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM tax_overlay_state WHERE company_id=?",
                    (company_id,)).fetchone()
            if row is None:
                return None
            revision, digest, encoded = row
            value = json.loads(encoded)
            if (not isinstance(value, dict) or type(revision) is not int or revision < 1 or
                    self._digest(value) != digest or value.get("company_id") != company_id):
                raise TaxOverlayStoreError("Tax overlay snapshot failed its integrity check.")
            return revision, value
        except TaxOverlayStoreError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise TaxOverlayStoreError("Tax overlay snapshot could not be read.") from error

    def history(self, company_id):
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                records = connection.execute(
                    "SELECT revision,payload_hash,payload FROM tax_overlay_revisions "
                    "WHERE company_id=? ORDER BY revision", (company_id,)).fetchall()
            result = []
            for revision, digest, encoded in records:
                value = json.loads(encoded)
                if self._digest(value) != digest:
                    raise TaxOverlayStoreError("Tax overlay revision failed its integrity check.")
                result.append((revision, value))
            return tuple(result)
        except TaxOverlayStoreError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise TaxOverlayStoreError("Tax overlay history could not be read.") from error

    def save(self, company_id, expected_revision, value):
        encoded = self._canonical(value)
        digest = self._digest(value)
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT revision FROM tax_overlay_state WHERE company_id=?",
                    (company_id,)).fetchone()
                current = row[0] if row else 0
                if current != expected_revision:
                    raise TaxOverlayStoreError("Tax overlay book changed; reload before saving.")
                revision = current + 1
                connection.execute(
                    "INSERT INTO tax_overlay_state VALUES(?,?,?,?) "
                    "ON CONFLICT(company_id) DO UPDATE SET revision=excluded.revision, "
                    "payload_hash=excluded.payload_hash,payload=excluded.payload",
                    (company_id, revision, digest, encoded))
                connection.execute("INSERT INTO tax_overlay_revisions VALUES(?,?,?,?)",
                                   (company_id, revision, digest, encoded))
                connection.commit()
                return revision
        except TaxOverlayStoreError:
            raise
        except (sqlite3.Error, TypeError, ValueError) as error:
            raise TaxOverlayStoreError("Tax overlay snapshot could not be saved.") from error


class TaxOverlayBook:
    """Company-scoped approvals for tax-only adjustments outside the GnuCash ledger."""

    def __init__(self, company_id, *, store, create=False):
        if not isinstance(company_id, str) or not company_id.strip():
            raise TaxOverlayStoreError("Tax overlay company identity is required.")
        if not isinstance(store, SQLiteTaxOverlayStore):
            raise TaxOverlayStoreError("Tax overlay storage must use SQLiteTaxOverlayStore.")
        self.company_id = company_id.strip()
        self.store = store
        self._revision = 0
        self._approvals = {}
        self._history = []
        saved = store.load(self.company_id)
        if saved is None:
            if create is not True:
                raise TaxOverlayStoreError("Tax overlay book was not found.")
            self._revision = store.save(self.company_id, 0, self._payload())
        else:
            self._revision, payload = saved
            if set(payload) != {"company_id", "approvals", "history"}:
                raise TaxOverlayStoreError("Tax overlay snapshot schema is invalid.")
            if payload["company_id"] != self.company_id:
                raise TaxOverlayStoreError("Tax overlay snapshot belongs to another company.")
            if not isinstance(payload["approvals"], dict) or not isinstance(payload["history"], list):
                raise TaxOverlayStoreError("Tax overlay snapshot records are invalid.")
            self._approvals = deepcopy(payload["approvals"])
            self._history = deepcopy(payload["history"])
            if len(self._history) != len(self._approvals):
                raise TaxOverlayStoreError("Tax overlay approval history does not reconcile to approvals.")
            for proposal_id, record in self._approvals.items():
                if (not isinstance(record, dict) or set(record) !=
                        {"proposal", "proposal_hash", "actor_id"} or
                        not isinstance(record["actor_id"], str) or not record["actor_id"].strip()):
                    raise TaxOverlayStoreError("Tax overlay approval record is invalid.")
                checked = validate_adjustment_proposal(record["proposal"])
                canonical = SQLiteTaxOverlayStore._canonical(checked)
                if (checked["proposal_id"] != proposal_id or checked["company_id"] != self.company_id or
                        checked["scope"] != "tax_only" or
                        sha256(canonical.encode("utf-8")).hexdigest() != record["proposal_hash"]):
                    raise TaxOverlayStoreError("Tax overlay approval record failed validation.")
            for index, event in enumerate(self._history):
                if (not isinstance(event, dict) or set(event) !=
                        {"action", "proposal_id", "proposal_hash", "actor_id"} or
                        event["action"] != "approved" or event["proposal_id"] not in self._approvals or
                        event["proposal_hash"] != self._approvals[event["proposal_id"]]["proposal_hash"] or
                        event["actor_id"] != self._approvals[event["proposal_id"]]["actor_id"] or
                        sum(1 for prior in self._history[:index]
                            if prior.get("proposal_id") == event["proposal_id"]) > 0):
                    raise TaxOverlayStoreError("Tax overlay approval history failed validation.")

    @property
    def is_durable(self):
        return True

    @property
    def approvals(self):
        return tuple(deepcopy(self._approvals[key]) for key in sorted(self._approvals))

    @property
    def approval_history(self):
        return tuple(deepcopy(self._history))

    def _payload(self):
        return {"company_id": self.company_id, "approvals": deepcopy(self._approvals),
                "history": deepcopy(self._history)}

    def approve(self, proposal, actor, *, current_generation, current_book_hash):
        checked = validate_adjustment_proposal(proposal)
        if checked["scope"] != "tax_only":
            raise TaxoraContractError("Only tax-only proposals can be approved as overlays.")
        if checked["company_id"] != self.company_id:
            raise TaxoraContractError("Tax overlay proposal company does not match its bound company.")
        if (type(current_generation) is not int or current_generation < 0 or
                checked["source_company_generation"] != current_generation or
                checked["source_book_sha256"] != current_book_hash):
            raise TaxoraContractError("Tax overlay proposal is stale for the current source book.")
        if not isinstance(actor, UserPermissions):
            raise TaxoraContractError("An authorized tax overlay reviewer is required.")
        actor.authorize("approve_taxora", company_id=self.company_id)
        proposal_hash = sha256(SQLiteTaxOverlayStore._canonical(checked).encode("utf-8")).hexdigest()
        existing = self._approvals.get(checked["proposal_id"])
        if existing is not None:
            if existing["proposal_hash"] != proposal_hash:
                raise TaxoraContractError("Tax overlay proposal ID was reused with changed content.")
            return deepcopy(existing)
        record = {"proposal": deepcopy(checked), "proposal_hash": proposal_hash,
                  "actor_id": actor.user_id}
        self._approvals[checked["proposal_id"]] = record
        self._history.append({"action": "approved", "proposal_id": checked["proposal_id"],
                              "proposal_hash": proposal_hash, "actor_id": actor.user_id})
        try:
            self._revision = self.store.save(self.company_id, self._revision, self._payload())
        except Exception:
            del self._approvals[checked["proposal_id"]]
            self._history.pop()
            raise
        return deepcopy(record)
