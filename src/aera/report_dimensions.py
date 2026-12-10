"""Durable, effective-dated metadata assigned to individual native splits."""
from contextlib import closing
from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
import re
import sqlite3
from types import MappingProxyType

from .permissions import UserPermissions


class ReportDimensionError(ValueError):
    pass


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


class SQLiteReportDimensionStore:
    @staticmethod
    def _canonical(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":"))

    def __init__(self, path):
        self.path = str(path)
        if not self.path.strip():
            raise ReportDimensionError("Report dimension storage path is required.")
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS report_dimension_state ("
                        "company_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS report_dimension_revisions ("
                        "company_id TEXT NOT NULL, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL, "
                        "PRIMARY KEY(company_id, revision))")
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise ReportDimensionError("Report dimension storage could not be initialized.") from error

    @classmethod
    def _digest(cls, value):
        return sha256(cls._canonical(value).encode("utf-8")).hexdigest()

    def load(self, company_id):
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM report_dimension_state WHERE company_id=?",
                    (company_id,)).fetchone()
            if row is None:
                return None
            revision, digest, encoded = row
            value = json.loads(encoded)
            if (not isinstance(value, dict) or type(revision) is not int or revision < 1 or
                    self._digest(value) != digest or value.get("company_id") != company_id):
                raise ReportDimensionError("Report dimension snapshot failed its integrity check.")
            return revision, value
        except ReportDimensionError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise ReportDimensionError("Report dimension snapshot could not be read.") from error

    def history(self, company_id):
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                rows = connection.execute(
                    "SELECT revision,payload_hash,payload FROM report_dimension_revisions "
                    "WHERE company_id=? ORDER BY revision", (company_id,)).fetchall()
            history = []
            for revision, digest, encoded in rows:
                value = json.loads(encoded)
                if self._digest(value) != digest:
                    raise ReportDimensionError("Report dimension revision failed its integrity check.")
                history.append((revision, value))
            return tuple(history)
        except ReportDimensionError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise ReportDimensionError("Report dimension history could not be read.") from error

    def save(self, company_id, expected_revision, payload):
        encoded = self._canonical(payload)
        digest = self._digest(payload)
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT revision FROM report_dimension_state WHERE company_id=?",
                    (company_id,)).fetchone()
                current = row[0] if row else 0
                if current != expected_revision:
                    raise ReportDimensionError("Report dimensions changed; reload before saving.")
                revision = current + 1
                connection.execute(
                    "INSERT INTO report_dimension_state VALUES(?,?,?,?) "
                    "ON CONFLICT(company_id) DO UPDATE SET revision=excluded.revision, "
                    "payload_hash=excluded.payload_hash,payload=excluded.payload",
                    (company_id, revision, digest, encoded))
                connection.execute("INSERT INTO report_dimension_revisions VALUES(?,?,?,?)",
                                   (company_id, revision, digest, encoded))
                connection.commit()
                return revision
        except ReportDimensionError:
            raise
        except (sqlite3.Error, TypeError, ValueError) as error:
            raise ReportDimensionError("Report dimensions could not be saved.") from error


class ReportDimensionBook:
    """Company-scoped split dimensions with source-linked revision history."""

    _STANDARD = frozenset({"customer", "vendor", "project", "location", "department", "class", "fund"})

    def __init__(self, company_id, *, store, create=False):
        if not isinstance(company_id, str) or not company_id.strip():
            raise ReportDimensionError("Report dimension company identity is required.")
        if not isinstance(store, SQLiteReportDimensionStore):
            raise ReportDimensionError("Report dimension storage must use SQLiteReportDimensionStore.")
        self.company_id = company_id.strip()
        self.store = store
        self._revision, self._assignments = 0, []
        saved = store.load(self.company_id)
        if saved is None:
            if create is not True:
                raise ReportDimensionError("Report dimension book was not found.")
            self._revision = store.save(self.company_id, 0, self._payload())
        else:
            self._revision, payload = saved
            if (set(payload) != {"company_id", "assignments"} or
                    payload["company_id"] != self.company_id or
                    not isinstance(payload["assignments"], list)):
                raise ReportDimensionError("Report dimension snapshot is invalid.")
            self._assignments = deepcopy(payload["assignments"])
            seen_sources = set()
            for row in self._assignments:
                self._validate_record(row)
                if row["source_id"] in seen_sources:
                    raise ReportDimensionError("Report dimension source identity is duplicated.")
                seen_sources.add(row["source_id"])

    @property
    def is_durable(self):
        return True

    @property
    def assignments(self):
        return tuple(_freeze(deepcopy(row)) for row in self._assignments)

    def _payload(self):
        return {"company_id": self.company_id, "assignments": deepcopy(self._assignments)}

    @classmethod
    def _check_dimensions(cls, dimensions):
        if not isinstance(dimensions, dict) or not dimensions:
            raise ReportDimensionError("At least one split dimension is required.")
        result = {}
        for raw_key, raw_value in dimensions.items():
            key = raw_key.strip().lower() if isinstance(raw_key, str) else ""
            if not (key in cls._STANDARD or re.fullmatch(r"custom:[a-z][a-z0-9_]{0,63}", key)):
                raise ReportDimensionError("Dimension name must be standard or use custom:<name>.")
            if key in result or not isinstance(raw_value, str) or not raw_value.strip():
                raise ReportDimensionError("Dimension values must be nonempty unique text fields.")
            result[key] = raw_value.strip()
        return result

    @classmethod
    def _validate_record(cls, row):
        if (not isinstance(row, dict) or set(row) !=
                {"split_id", "dimensions", "effective_on", "source_id", "actor_id"} or
                not isinstance(row["split_id"], str) or not row["split_id"].strip() or
                not isinstance(row["source_id"], str) or not row["source_id"].strip() or
                not isinstance(row["actor_id"], str) or not row["actor_id"].strip() or
                not isinstance(row["effective_on"], str)):
            raise ReportDimensionError("Split dimension assignment is invalid.")
        try:
            effective_on = date.fromisoformat(row["effective_on"])
        except ValueError as error:
            raise ReportDimensionError("Dimension effective date must use YYYY-MM-DD.") from error
        if effective_on.isoformat() != row["effective_on"]:
            raise ReportDimensionError("Dimension effective date must use YYYY-MM-DD.")
        if cls._check_dimensions(row["dimensions"]) != row["dimensions"]:
            raise ReportDimensionError("Split dimension assignment is not canonical.")

    def assign_split(self, split_id, dimensions, effective_on, *, source_id, actor):
        if (not isinstance(split_id, str) or not split_id.strip() or
                not isinstance(source_id, str) or not source_id.strip() or
                not isinstance(actor, UserPermissions) or not isinstance(effective_on, date)):
            raise ReportDimensionError("Split dimension assignment fields are required.")
        actor.authorize("manage_company", company_id=self.company_id)
        normalized = self._check_dimensions(dimensions)
        if any(row["source_id"] == source_id.strip() for row in self._assignments):
            raise ReportDimensionError("Dimension source ID was already recorded.")
        row = {"split_id": split_id.strip(), "dimensions": normalized,
               "effective_on": effective_on.isoformat(), "source_id": source_id.strip(),
               "actor_id": actor.user_id}
        self._assignments.append(row)
        try:
            self._revision = self.store.save(self.company_id, self._revision, self._payload())
        except Exception:
            self._assignments.pop()
            raise
        return _freeze(deepcopy(row))

    def dimensions_for_split(self, split_id, on_date):
        if not isinstance(split_id, str) or not split_id.strip() or not isinstance(on_date, date):
            raise ReportDimensionError("Split dimension lookup identity and date are required.")
        result = {}
        records = [(index, row) for index, row in enumerate(self._assignments)
                   if row["split_id"] == split_id.strip() and
                   date.fromisoformat(row["effective_on"]) <= on_date]
        for _, row in sorted(records, key=lambda item: (item[1]["effective_on"], item[0])):
            result.update(row["dimensions"])
        return result
