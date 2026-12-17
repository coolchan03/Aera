"""Deterministic payroll calculation records; statutory rules are explicit inputs."""
from dataclasses import dataclass, replace
from collections.abc import Mapping
from collections import Counter
from copy import deepcopy
import calendar
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from types import MappingProxyType
from uuid import UUID, NAMESPACE_URL, uuid5


class PayrollError(ValueError):
    pass


class SQLitePayrollRunStore:
    """Revision-checked storage for payroll run audit records."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS payroll_run_state "
                    "(book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                    "payload TEXT NOT NULL, digest TEXT NOT NULL)")

    def load(self, book_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute(
                "SELECT revision,payload,digest FROM payroll_run_state WHERE book_id=?",
                (book_id,)).fetchone()
        if row is None:
            return None
        revision, payload, digest = row
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise PayrollError("Stored payroll run records failed integrity verification.")
        try:
            return revision, json.loads(payload)
        except (json.JSONDecodeError, TypeError) as error:
            raise PayrollError("Stored payroll run records are invalid.") from error

    def save(self, book_id, expected_revision, payload):
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM payroll_run_state WHERE book_id=?",
                        (book_id,)).fetchone()
                    actual = row[0] if row else 0
                    if actual != expected_revision:
                        raise PayrollError("Payroll run records changed; reload before writing.")
                    revision = actual + 1
                    connection.execute(
                        "INSERT INTO payroll_run_state VALUES (?,?,?,?) "
                        "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision,"
                        "payload=excluded.payload,digest=excluded.digest",
                        (book_id, revision, encoded, digest))
            return revision
        except sqlite3.Error as error:
            raise PayrollError("Payroll run records could not be saved.") from error


class SQLiteEmployeeStore(SQLitePayrollRunStore):
    """Revision-checked, integrity-protected storage for employee records."""


class SQLitePayrollRuleStore:
    """Revision-checked storage for sourced payroll calculation rules."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS payroll_rule_state "
                    "(book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                    "payload TEXT NOT NULL, digest TEXT NOT NULL)")

    def load(self, book_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute(
                "SELECT revision,payload,digest FROM payroll_rule_state WHERE book_id=?",
                (book_id,)).fetchone()
        if row is None:
            return None
        revision, payload, digest = row
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise PayrollError("Stored payroll rules failed integrity verification.")
        try:
            return revision, json.loads(payload)
        except (json.JSONDecodeError, TypeError) as error:
            raise PayrollError("Stored payroll rules are invalid.") from error

    def save(self, book_id, expected_revision, payload):
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM payroll_rule_state WHERE book_id=?",
                        (book_id,)).fetchone()
                    actual = row[0] if row else 0
                    if actual != expected_revision:
                        raise PayrollError("Payroll rules changed; reload before writing.")
                    revision = actual + 1
                    connection.execute(
                        "INSERT INTO payroll_rule_state VALUES (?,?,?,?) "
                        "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision,"
                        "payload=excluded.payload,digest=excluded.digest",
                        (book_id, revision, encoded, digest))
            return revision
        except sqlite3.Error as error:
            raise PayrollError("Payroll rules could not be saved.") from error


class SQLitePayrollFilingStore(SQLitePayrollRuleStore):
    """Revision-checked persistence for payroll filing and correction history."""


class SQLiteDirectDepositStore:
    """Company-scoped authenticated encryption for direct-deposit instructions."""

    def __init__(self, path, *, company_id, encryption_password):
        if not isinstance(company_id, str) or not company_id.strip():
            raise PayrollError("Direct-deposit storage requires a company ID.")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._company_id = company_id.strip()
        self._password = encryption_password
        try:
            from aera.backup_security import encrypt_company_file
            encrypt_company_file(b"direct-deposit-key-check", self._password,
                                 self._context("key-check"))
        except Exception as error:
            raise PayrollError("A valid direct-deposit encryption password is required.") from error
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS payroll_direct_deposit_state "
                    "(book_id TEXT PRIMARY KEY, envelope BLOB NOT NULL)")

    def _context(self, book_id):
        context = ("aera-direct-deposit-v1:" + self._company_id + ":" + book_id).encode("utf-8")
        if len(context) > 255:
            raise PayrollError("Direct-deposit company or book ID is too large.")
        return context

    def _decode(self, envelope, book_id):
        from aera.backup_security import BackupError, decrypt_company_file
        try:
            decoded = decrypt_company_file(bytes(envelope), self._password, self._context(book_id))
            state = json.loads(decoded.decode("utf-8"))
            if (not isinstance(state, dict) or set(state) != {"revision", "payload"} or
                    type(state["revision"]) is not int or state["revision"] < 1 or
                    not isinstance(state["payload"], dict)):
                raise ValueError
            return state["revision"], state["payload"]
        except (BackupError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
            raise PayrollError("Stored direct-deposit instructions failed authentication or validation.") from error

    def load(self, book_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute(
                "SELECT envelope FROM payroll_direct_deposit_state WHERE book_id=?",
                (book_id,)).fetchone()
        return None if row is None else self._decode(row[0], book_id)

    def save(self, book_id, expected_revision, payload):
        from aera.backup_security import encrypt_company_file
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT envelope FROM payroll_direct_deposit_state WHERE book_id=?",
                        (book_id,)).fetchone()
                    actual = self._decode(row[0], book_id)[0] if row else 0
                    if actual != expected_revision:
                        raise PayrollError("Direct-deposit instructions changed; reload before writing.")
                    revision = actual + 1
                    raw = json.dumps({"revision": revision, "payload": payload}, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")
                    envelope = encrypt_company_file(raw, self._password, self._context(book_id))
                    connection.execute(
                        "INSERT INTO payroll_direct_deposit_state VALUES (?,?) "
                        "ON CONFLICT(book_id) DO UPDATE SET envelope=excluded.envelope",
                        (book_id, envelope))
            return revision
        except sqlite3.Error as error:
            raise PayrollError("Direct-deposit instructions could not be saved.") from error

    def rotate_password(self, new_password):
        from aera.backup_security import decrypt_company_file, encrypt_company_file
        try:
            encrypt_company_file(b"direct-deposit-key-check", new_password,
                                 self._context("key-check"))
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    rows = connection.execute(
                        "SELECT book_id,envelope FROM payroll_direct_deposit_state ORDER BY book_id").fetchall()
                    replacements = []
                    for book_id, envelope in rows:
                        raw = decrypt_company_file(bytes(envelope), self._password,
                                                   self._context(book_id))
                        replacements.append((encrypt_company_file(raw, new_password,
                                                self._context(book_id)), book_id))
                    connection.executemany(
                        "UPDATE payroll_direct_deposit_state SET envelope=? WHERE book_id=?",
                        replacements)
            self._password = new_password
        except Exception as error:
            raise PayrollError("Direct-deposit encryption key rotation failed.") from error


def _payroll_json_value(value):
    if isinstance(value, Mapping):
        return {str(key): _payroll_json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_payroll_json_value(item) for item in value]
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise PayrollError("Payroll report snapshots must contain JSON-compatible values.")


class PayrollReportBook:
    """Immutable, integrity-checked snapshots of reconciled statutory workpapers."""

    _KINDS = {"withholding", "unemployment"}

    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLitePayrollFilingStore):
            raise PayrollError("Payroll report snapshots require a supported durable store.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Payroll report book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._snapshots = {}
        if store is not None:
            self._storage_key = "reports:" + self._book_id
            loaded = store.load(self._storage_key)
            if loaded is None:
                if not create:
                    raise PayrollError("Payroll report book was not found.")
                self._revision = self._save()
            else:
                self._revision, payload = loaded
                try:
                    if not isinstance(payload, dict) or set(payload) != {"snapshots"}:
                        raise ValueError
                    for row in payload["snapshots"]:
                        self._restore(row)
                except (TypeError, ValueError, KeyError, PayrollError) as error:
                    raise PayrollError("Stored payroll report snapshots failed semantic validation.") from error

    @classmethod
    def open(cls, store, book_id="default", *, create=False):
        return cls(store=store, book_id=book_id, create=create)

    @property
    def book_id(self):
        return self._book_id

    def _save(self):
        if self._store is None:
            return self._revision
        return self._store.save(self._storage_key, self._revision,
                                {"snapshots": [self._snapshots[key]
                                               for key in sorted(self._snapshots)]})

    def _restore(self, record):
        required = {"snapshot_id", "kind", "company_id", "company_generation",
                    "period_start", "period_end", "native_transaction_ids",
                    "payroll_source_ids", "report", "reconciliation_sha256",
                    "snapshot_sha256"}
        if not isinstance(record, dict) or set(record) != required:
            raise ValueError("Payroll report snapshot fields are invalid.")
        content = {key: value for key, value in record.items() if key != "snapshot_sha256"}
        digest = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":"),
                                  ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
        report = record["report"]
        try:
            start = date.fromisoformat(record["period_start"])
            end = date.fromisoformat(record["period_end"])
        except (TypeError, ValueError) as error:
            raise ValueError("Payroll report period is invalid.") from error
        native_ids = record["native_transaction_ids"]
        payroll_sources = record["payroll_source_ids"]
        report_sources = report.get("source_ids") if isinstance(report, dict) else None
        if (not isinstance(record["kind"], str) or record["kind"] not in self._KINDS or
                not isinstance(record["snapshot_id"], str) or not record["snapshot_id"] or
                not isinstance(record["company_id"], str) or not record["company_id"] or
                type(record["company_generation"]) is not int or
                record["company_generation"] < 0 or
                start.isoformat() != record["period_start"] or
                end.isoformat() != record["period_end"] or end < start or
                not isinstance(native_ids, list) or not native_ids or
                any(not isinstance(value, str) or not value for value in native_ids) or
                len(native_ids) != len(set(native_ids)) or
                not isinstance(payroll_sources, list) or not payroll_sources or
                any(not isinstance(value, str) or not value for value in payroll_sources) or
                not isinstance(report_sources, list) or not report_sources or
                any(not isinstance(value, str) or not value for value in report_sources) or
                not isinstance(report, dict) or not isinstance(report.get("sha256"), str) or
                not re.fullmatch(r"[0-9a-f]{64}", report["sha256"]) or
                report.get("form_family") != (
                    "payroll_withholding_workpaper.v1" if record["kind"] == "withholding"
                    else "unemployment_contribution_workpaper.v1") or
                not isinstance(record["reconciliation_sha256"], str) or
                not re.fullmatch(r"[0-9a-f]{64}", record["reconciliation_sha256"]) or
                not isinstance(record["snapshot_sha256"], str) or
                digest != record["snapshot_sha256"] or record["snapshot_id"] in self._snapshots):
            raise ValueError("Payroll report snapshot identity or digest is invalid.")
        identity = "|".join(str(record[key]) for key in (
            "kind", "company_id", "period_start", "period_end")) + "|" + str(
                report["sha256"]) + "|" + record["reconciliation_sha256"]
        expected_id = str(uuid5(NAMESPACE_URL, "aera-payroll-report:" + identity))
        if record["snapshot_id"] != expected_id:
            raise ValueError("Payroll report snapshot ID does not match its content.")
        self._snapshots[record["snapshot_id"]] = record

    @property
    def snapshots(self):
        return tuple(MappingProxyType(deepcopy(self._snapshots[key]))
                     for key in sorted(self._snapshots))

    def record_reconciled(self, kind, payload):
        if not isinstance(kind, str) or kind not in self._KINDS or not isinstance(payload, Mapping):
            raise PayrollError("A supported reconciled payroll report is required.")
        if self._store is None:
            raise PayrollError("Payroll report snapshots require durable SQLite storage.")
        if payload.get("reconciled") is not True:
            raise PayrollError("Only reconciled payroll reports can be snapshotted.")
        if payload.get("company_id") != self._book_id:
            raise PayrollError("Payroll report snapshot company does not match its book.")
        report = _payroll_json_value(payload.get("report"))
        record = {
            "kind": kind, "company_id": payload.get("company_id"),
            "company_generation": payload.get("company_generation"),
            "period_start": payload.get("period_start"),
            "period_end": payload.get("period_end"),
            "native_transaction_ids": _payroll_json_value(payload.get("native_transaction_ids")),
            "payroll_source_ids": _payroll_json_value(payload.get("payroll_source_ids")),
            "report": report, "reconciliation_sha256": payload.get("reconciliation_sha256"),
        }
        identity = "|".join(str(record[key]) for key in (
            "kind", "company_id", "period_start", "period_end")) + "|" + str(
                report.get("sha256") if isinstance(report, dict) else "") + "|" + str(
                    record["reconciliation_sha256"])
        record["snapshot_id"] = str(uuid5(NAMESPACE_URL, "aera-payroll-report:" + identity))
        record["snapshot_sha256"] = hashlib.sha256(json.dumps(
            record, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False).encode("utf-8")).hexdigest()
        existing = self._snapshots.get(record["snapshot_id"])
        if existing is not None:
            if existing != record:
                raise PayrollError("Payroll report snapshot identity conflicts with saved content.")
            return MappingProxyType(deepcopy(existing))
        self._restore(record)
        try:
            self._revision = self._save()
        except Exception:
            del self._snapshots[record["snapshot_id"]]
            raise
        return MappingProxyType(deepcopy(record))


@dataclass(frozen=True)
class Employee:
    employee_id: str
    name: str
    status: str
    source_id: str


@dataclass(frozen=True)
class Compensation:
    employee_id: str
    pay_type: str
    amount: str
    effective_on: date
    source_id: str


@dataclass(frozen=True)
class BenefitElection:
    employee_id: str
    benefit_id: str
    deduction: str
    employer_contribution: str
    effective_on: date
    source_id: str


@dataclass(frozen=True)
class OvertimeRule:
    jurisdiction: str
    version: str
    period_hours: str
    multiplier: str
    effective_on: date
    source_id: str


class EmployeeBook:
    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLiteEmployeeStore):
            raise PayrollError("Employee records require a supported durable store.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Employee book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._employees = {}
        self._sources = set()
        self._history = {}
        self._compensation = {}
        self._benefits = {}
        if store is not None:
            loaded = store.load(self._book_id)
            if loaded is None:
                if not create:
                    raise PayrollError("Employee book was not found.")
                self._save()
            else:
                self._revision, payload = loaded
                self._restore(payload)

    def _payload(self):
        return {
            "employees": {key: [[item.employee_id, item.name, item.status, item.source_id]
                                for item in history]
                          for key, history in self._history.items()},
            "sources": sorted(self._sources),
            "compensation": {key: [[item.employee_id, item.pay_type, item.amount,
                item.effective_on.isoformat(), item.source_id] for item in values]
                for key, values in self._compensation.items()},
            "benefits": {key: [[item.employee_id, item.benefit_id, item.deduction,
                item.employer_contribution, item.effective_on.isoformat(), item.source_id]
                for item in values] for key, values in self._benefits.items()},
        }

    def _restore(self, payload):
        try:
            if not isinstance(payload, dict) or set(payload) != {
                    "employees", "sources", "compensation", "benefits"}:
                raise ValueError
            history = {key: tuple(Employee(*row) for row in rows)
                       for key, rows in payload["employees"].items()}
            employees = {key: rows[-1] for key, rows in history.items() if rows}
            compensation = {key: tuple(Compensation(
                row[0], row[1], row[2], date.fromisoformat(row[3]), row[4]) for row in rows)
                for key, rows in payload["compensation"].items()}
            benefits = {key: tuple(BenefitElection(
                row[0], row[1], row[2], row[3], date.fromisoformat(row[4]), row[5])
                for row in rows) for key, rows in payload["benefits"].items()}
            sources = set(payload["sources"])
            if (len(employees) != len(history) or set(compensation) - set(employees) or
                    any(key != employee.employee_id or employee.status not in {"active", "inactive"} or
                        not employee.name or not employee.source_id or
                        any(item.employee_id != key for item in rows)
                        for key, employee in employees.items() for rows in (history[key],)) or
                    any(item.employee_id != key or item.pay_type not in {"hourly", "salary"} or
                        _money(item.amount, "Compensation amount") <= 0 or not item.source_id
                        for key, rows in compensation.items() for item in rows) or
                    len({item.source_id for rows in history.values() for item in rows}) +
                    sum(len(rows) for rows in compensation.values()) +
                    sum(len(rows) for rows in benefits.values()) != len(sources) or
                    ({item.source_id for rows in history.values() for item in rows} |
                     {item.source_id for rows in compensation.values() for item in rows} |
                     {item.source_id for rows in benefits.values() for item in rows}) != sources or
                    any(item.employee_id != key or not item.benefit_id or
                        _money(item.deduction, "Benefit deduction") < 0 or
                        _money(item.employer_contribution, "Employer benefit contribution") < 0 or
                        not item.source_id for key, rows in benefits.items() for item in rows)):
                raise ValueError
            self._employees, self._history = employees, history
            self._compensation, self._sources = compensation, sources
            self._benefits = benefits
        except (TypeError, ValueError, KeyError, IndexError) as error:
            raise PayrollError("Stored employee records failed semantic validation.") from error

    def _save(self):
        if self._store is not None:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())

    @classmethod
    def open(cls, store, book_id="default", *, create=False):
        return cls(store=store, book_id=book_id, create=create)

    @property
    def employees(self):
        return tuple(self._employees[key] for key in sorted(self._employees))

    def add(self, employee_id, name, source_id):
        if not all(isinstance(value, str) and value.strip() for value in (employee_id, name, source_id)):
            raise PayrollError("Employee ID, name, and source ID are required.")
        key = employee_id.strip()
        if key in self._employees:
            raise PayrollError("Employee ID already exists.")
        source = source_id.strip()
        if source in self._sources:
            raise PayrollError("Employee source ID was already recorded.")
        employee = Employee(key, name.strip(), "active", source)
        self._employees[key] = employee
        self._history[key] = (employee,)
        self._sources.add(source)
        self._save()
        return employee

    def deactivate(self, employee_id):
        key = employee_id.strip() if isinstance(employee_id, str) else employee_id
        employee = self._employees.get(key)
        if employee is None:
            raise PayrollError("Employee was not found.")
        if employee.status != "active":
            raise PayrollError("Employee is already inactive.")
        updated = Employee(employee.employee_id, employee.name, "inactive", employee.source_id)
        self._employees[employee.employee_id] = updated
        self._history[employee.employee_id] = self._history[employee.employee_id] + (updated,)
        self._save()
        return updated

    def get(self, employee_id):
        if not isinstance(employee_id, str) or not employee_id.strip():
            raise PayrollError("Employee ID is required.")
        employee = self._employees.get(employee_id.strip())
        if employee is None:
            raise PayrollError("Employee was not found.")
        return employee

    def history(self, employee_id):
        employee = self.get(employee_id)
        return tuple(self._history[employee.employee_id])

    @property
    def compensation_records(self):
        return tuple(item for key in sorted(self._compensation)
                     for item in self._compensation[key])

    def set_compensation(self, employee_id, pay_type, amount, effective_on, source_id):
        employee = self.get(employee_id)
        if employee.status != "active":
            raise PayrollError("Inactive employees cannot receive a new compensation rate.")
        if pay_type not in {"hourly", "salary"} or not isinstance(effective_on, date):
            raise PayrollError("Compensation type and effective date are required.")
        value = _money(amount, "Compensation amount")
        if value <= 0:
            raise PayrollError("Compensation amount must be positive.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise PayrollError("Compensation source ID is required.")
        source = source_id.strip()
        if source in self._sources:
            raise PayrollError("Compensation source ID was already recorded.")
        history = self._compensation.get(employee.employee_id, ())
        if any(item.effective_on == effective_on for item in history):
            raise PayrollError("Compensation effective dates must be unique.")
        record = Compensation(employee.employee_id, pay_type, _format(value), effective_on, source)
        self._compensation[employee.employee_id] = tuple(sorted(
            (*history, record), key=lambda item: item.effective_on))
        self._sources.add(source)
        self._save()
        return record

    def compensation_on(self, employee_id, on):
        employee = self.get(employee_id)
        if not isinstance(on, date):
            raise PayrollError("Compensation lookup requires a calendar date.")
        records = [item for item in self._compensation.get(employee.employee_id, ())
                   if item.effective_on <= on]
        if not records:
            raise PayrollError("No evidenced compensation is effective for this date.")
        return max(records, key=lambda item: item.effective_on)

    @property
    def benefit_elections(self):
        return tuple(item for key in sorted(self._benefits) for item in self._benefits[key])

    def elect_benefit(self, employee_id, benefit_id, deduction, employer_contribution,
                      effective_on, source_id):
        employee = self.get(employee_id)
        if employee.status != "active":
            raise PayrollError("Inactive employees cannot change benefit elections.")
        if (not isinstance(benefit_id, str) or not benefit_id.strip() or
                not isinstance(effective_on, date) or
                not isinstance(source_id, str) or not source_id.strip()):
            raise PayrollError("Benefit, effective date, and source are required.")
        deduction_value = _money(deduction, "Benefit deduction")
        employer_value = _money(employer_contribution, "Employer benefit contribution")
        if deduction_value < 0 or employer_value < 0:
            raise PayrollError("Benefit amounts cannot be negative.")
        source = source_id.strip()
        if source in self._sources:
            raise PayrollError("Benefit election source ID was already recorded.")
        key = employee.employee_id
        history = self._benefits.get(key, ())
        benefit_key = benefit_id.strip()
        if any(item.benefit_id == benefit_key and item.effective_on == effective_on
               for item in history):
            raise PayrollError("Benefit election effective dates must be unique.")
        election = BenefitElection(key, benefit_key, _format(deduction_value),
                                   _format(employer_value), effective_on, source)
        self._benefits[key] = tuple(sorted((*history, election),
            key=lambda item: (item.effective_on, item.benefit_id)))
        self._sources.add(source)
        self._save()
        return election

    def benefits_on(self, employee_id, on):
        employee = self.get(employee_id)
        if not isinstance(on, date):
            raise PayrollError("Benefit lookup requires a calendar date.")
        latest = {}
        for item in self._benefits.get(employee.employee_id, ()):
            if item.effective_on <= on:
                latest[item.benefit_id] = item
        return tuple(latest[key] for key in sorted(latest))


@dataclass(frozen=True)
class DirectDeposit:
    employee_id: str
    destination_token: str
    source_id: str
    status: str
    status_source_id: str | None = None


class DirectDepositBook:
    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLiteDirectDepositStore):
            raise PayrollError("Direct-deposit instructions require encrypted supported storage.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Direct-deposit book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._deposits = {}
        self._sources = set()
        self._history = {}
        if store is not None:
            loaded = store.load(self._book_id)
            if loaded is None:
                if not create:
                    raise PayrollError("Direct-deposit book was not found.")
                self._save()
            else:
                self._revision, payload = loaded
                self._restore(payload)

    def _payload(self):
        return {"deposits": {key: [[item.employee_id, item.destination_token,
                                    item.source_id, item.status, item.status_source_id]
                                   for item in history]
                             for key, history in sorted(self._history.items())},
                "sources": sorted(self._sources)}

    def _restore(self, payload):
        if not isinstance(payload, dict) or set(payload) != {"deposits", "sources"}:
            raise PayrollError("Stored direct-deposit instructions are invalid.")
        try:
            deposits, sources = {}, set()
            if not isinstance(payload["deposits"], dict) or not isinstance(payload["sources"], list):
                raise ValueError
            for employee_id, rows in payload["deposits"].items():
                if not isinstance(rows, list) or not rows:
                    raise ValueError
                history = tuple(DirectDeposit(*row) for row in rows
                                if isinstance(row, list) and len(row) == 5)
                if (len(history) != len(rows) or any(
                        item.employee_id != employee_id or not item.destination_token or
                        item.status not in {"consented", "deactivated"} or
                        not item.source_id for item in history)):
                    raise ValueError
                if history[0].source_id in sources:
                    raise ValueError
                sources.add(history[0].source_id)
                if any(item.source_id != history[0].source_id or
                       item.destination_token != history[0].destination_token
                       for item in history):
                    raise ValueError
                for item in history[1:]:
                    if (not isinstance(item.status_source_id, str) or
                            not item.status_source_id.strip() or item.status_source_id in sources):
                        raise ValueError
                    sources.add(item.status_source_id)
                if (len(history) > 2 or history[0].status != "consented" or
                        (len(history) == 2 and history[1].status != "deactivated")):
                    raise ValueError
                deposits[employee_id] = history[-1]
            if (any(not isinstance(source, str) or not source.strip() for source in payload["sources"])
                    or set(payload["sources"]) != sources or len(payload["sources"]) != len(sources)):
                raise ValueError
            self._deposits, self._history, self._sources = deposits, {
                key: tuple(DirectDeposit(*row) for row in rows)
                for key, rows in payload["deposits"].items()}, sources
        except (TypeError, ValueError) as error:
            raise PayrollError("Stored direct-deposit instructions failed semantic validation.") from error

    def _save(self):
        if self._store is not None:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())
        return self._revision

    @property
    def deposits(self):
        return tuple(self._deposits[key] for key in sorted(self._deposits))

    def add(self, employee_id, destination_token, source_id, *, consented):
        if not all(isinstance(value, str) and value.strip()
                   for value in (employee_id, destination_token, source_id)):
            raise PayrollError("Employee, destination token, and source ID are required.")
        if consented is not True:
            raise PayrollError("Direct-deposit consent is required.")
        key = employee_id.strip()
        if key in self._deposits:
            raise PayrollError("Direct-deposit destination already exists.")
        source = source_id.strip()
        if source in self._sources:
            raise PayrollError("Direct-deposit source ID was already recorded.")
        deposit = DirectDeposit(key, destination_token.strip(), source, "consented")
        self._deposits[key] = deposit
        self._history[key] = (deposit,)
        self._sources.add(source)
        try:
            self._save()
        except Exception:
            del self._deposits[key]
            del self._history[key]
            self._sources.remove(source)
            raise
        return deposit

    def deactivate(self, employee_id, source_id=None):
        if not isinstance(employee_id, str) or not employee_id.strip():
            raise PayrollError("Employee ID is required.")
        key = employee_id.strip()
        deposit = self._deposits.get(key)
        if deposit is None:
            raise PayrollError("Direct-deposit destination was not found.")
        if deposit.status != "consented":
            raise PayrollError("Direct-deposit destination is already deactivated.")
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if source_id is not None and (not isinstance(source_id, str) or not source_key):
            raise PayrollError("Direct-deposit deactivation source ID must be nonempty when supplied.")
        if source_key is not None and source_key in self._sources:
            raise PayrollError("Direct-deposit source ID was already recorded.")
        updated = DirectDeposit(deposit.employee_id, deposit.destination_token,
                                deposit.source_id, "deactivated", source_key)
        self._deposits[deposit.employee_id] = updated
        self._history[deposit.employee_id] = self._history[deposit.employee_id] + (updated,)
        if source_key is not None:
            self._sources.add(source_key)
        try:
            self._save()
        except Exception:
            self._deposits[deposit.employee_id] = deposit
            self._history[deposit.employee_id] = self._history[deposit.employee_id][:-1]
            if source_key is not None:
                self._sources.remove(source_key)
            raise
        return updated

    def get(self, employee_id):
        if not isinstance(employee_id, str) or not employee_id.strip():
            raise PayrollError("Employee ID is required.")
        deposit = self._deposits.get(employee_id.strip())
        if deposit is None:
            raise PayrollError("Direct-deposit destination was not found.")
        return deposit

    def history(self, employee_id):
        deposit = self.get(employee_id)
        return tuple(self._history[deposit.employee_id])


def _money(value, label):
    if not isinstance(value, str):
        raise PayrollError(f"{label} must be an exact decimal string.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise PayrollError(f"{label} is invalid.") from error
    if not number.is_finite() or number < 0:
        raise PayrollError(f"{label} must be nonnegative and finite.")
    return number


def _format(number):
    return format(number, "f")


def _format_money(number):
    return format(number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f")


def _signed_money(value, label):
    if not isinstance(value, str):
        raise PayrollError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise PayrollError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount.quantize(Decimal("0.01")) != amount:
        raise PayrollError(f"{label} must be finite and use cent precision.")
    return amount


def prepare_form_941_2026(period_summary, *, employee_count, social_security_wages,
                          social_security_tips, medicare_wages,
                          additional_medicare_wages, taxable_wage_source_ids,
                          deposits, section_3121q_tax="0.00",
                          cents_adjustment="0.00", sick_pay_adjustment="0.00",
                          tips_life_adjustment="0.00", research_credit="0.00"):
    """Prepare a source-linked 2026 Form 941 Part 1 draft from reconciled payroll.

    This generates an auditable line workpaper only. The employer's wage-base
    exports and deposit schedule remain explicit inputs and a human must
    complete entity, deposit-schedule, declaration, and signature sections.
    """
    quarter_bounds = {
        (date(2026, 1, 1), date(2026, 3, 31)): 1,
        (date(2026, 4, 1), date(2026, 6, 30)): 2,
        (date(2026, 7, 1), date(2026, 9, 30)): 3,
        (date(2026, 10, 1), date(2026, 12, 31)): 4,
    }
    if not isinstance(period_summary, Mapping):
        raise PayrollError("A reconciled payroll period summary is required.")
    try:
        period = (date.fromisoformat(period_summary["period_start"]),
                  date.fromisoformat(period_summary["period_end"]))
    except (KeyError, TypeError, ValueError) as error:
        raise PayrollError("Payroll summary must have ISO period boundaries.") from error
    quarter = quarter_bounds.get(period)
    if quarter is None:
        raise PayrollError("This draft supports only exact 2026 calendar quarters.")
    if any(period_summary.get(key) is not True for key in
           ("source_coverage_complete", "breakdown_complete", "liabilities_reconciled")):
        raise PayrollError("Payroll runs, earning breakdowns, and liabilities must reconcile before filing.")
    if type(employee_count) is not int or employee_count < 0:
        raise PayrollError("Quarter-specific employee count must be a nonnegative integer.")
    summary_employee_count = period_summary.get("employee_count")
    if type(summary_employee_count) is int and employee_count > summary_employee_count:
        raise PayrollError("Form employee count cannot exceed the employees represented in the payroll summary.")
    def cents_amount(value, label):
        amount = _money(value, label)
        if amount.quantize(Decimal("0.01")) != amount:
            raise PayrollError(f"{label} must use cent precision.")
        return amount

    gross = cents_amount(period_summary.get("gross_wages"), "Payroll gross wages")
    withholding = period_summary.get("employee_withholdings")
    if not isinstance(withholding, Mapping) or "federal_income_tax" not in withholding:
        raise PayrollError("A separate federal income-tax withholding total is required in the payroll summary.")
    fit = cents_amount(withholding["federal_income_tax"], "Federal income-tax withholding")
    bases = {
        "social_security_wages": cents_amount(social_security_wages, "Social Security wages"),
        "social_security_tips": cents_amount(social_security_tips, "Social Security tips"),
        "medicare_wages": cents_amount(medicare_wages, "Medicare wages and tips"),
        "additional_medicare_wages": cents_amount(additional_medicare_wages, "Additional Medicare wages"),
    }
    if (bases["social_security_wages"] + bases["social_security_tips"] > gross or
            bases["medicare_wages"] > gross or
            bases["additional_medicare_wages"] > bases["medicare_wages"]):
        raise PayrollError("Taxable payroll wage bases exceed the reconciled gross or Medicare wages.")
    required_bases = set(bases)
    if not isinstance(taxable_wage_source_ids, Mapping) or set(taxable_wage_source_ids) != required_bases:
        raise PayrollError("Each taxable wage base requires its own source IDs.")
    wage_sources = {}
    for name, values in taxable_wage_source_ids.items():
        if not isinstance(values, (tuple, list)) or not values or any(
                not isinstance(value, str) or not value.strip() for value in values):
            raise PayrollError(f"Taxable wage base {name} requires nonempty source IDs.")
        wage_sources[name] = tuple(sorted({value.strip() for value in values}))
    section_3121q = cents_amount(section_3121q_tax, "Section 3121(q) tax")
    cents = _signed_money(cents_adjustment, "Fractions-of-cents adjustment")
    sick_pay = _signed_money(sick_pay_adjustment, "Sick-pay adjustment")
    tips_life = _signed_money(tips_life_adjustment, "Tips and group-term-life adjustment")
    credit = cents_amount(research_credit, "Research tax credit")
    deposit_amount = cents_amount(deposits, "Quarter deposits")
    line5a = (bases["social_security_wages"] * Decimal("0.124")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    line5b = (bases["social_security_tips"] * Decimal("0.124")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    line5c = (bases["medicare_wages"] * Decimal("0.029")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    line5d = (bases["additional_medicare_wages"] * Decimal("0.009")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    line5e = line5a + line5b + line5c + line5d
    line6 = fit + line5e + section_3121q
    line10 = line6 + cents + sick_pay + tips_life
    if line10 < 0 or credit > line10:
        raise PayrollError("Adjustments or credit produce an invalid negative Form 941 tax total.")
    line12 = line10 - credit
    line14 = max(Decimal("0"), line12 - deposit_amount)
    line15 = max(Decimal("0"), deposit_amount - line12)
    lines = {
        "1": str(employee_count), "2": _format_money(gross), "3": _format_money(fit),
        "5a_wages": _format_money(bases["social_security_wages"]), "5a_tax": _format_money(line5a),
        "5b_tips": _format_money(bases["social_security_tips"]), "5b_tax": _format_money(line5b),
        "5c_wages": _format_money(bases["medicare_wages"]), "5c_tax": _format_money(line5c),
        "5d_wages": _format_money(bases["additional_medicare_wages"]), "5d_tax": _format_money(line5d),
        "5e": _format_money(line5e), "5f": _format_money(section_3121q),
        "6": _format_money(line6), "7": _format_money(cents), "8": _format_money(sick_pay),
        "9": _format_money(tips_life), "10": _format_money(line10),
        "11": _format_money(credit), "12": _format_money(line12),
        "13": _format_money(deposit_amount), "14": _format_money(line14),
        "15a": _format_money(line15),
    }
    summary_sources = period_summary.get("source_ids", ())
    if not isinstance(summary_sources, (tuple, list)) or any(
            not isinstance(value, str) or not value.strip() for value in summary_sources):
        raise PayrollError("Payroll summary source IDs are invalid.")
    source_ids = tuple(sorted({value.strip() for value in summary_sources} |
                              {value for values in wage_sources.values() for value in values}))
    payload = {"form": "941", "revision": "03/2026", "tax_year": 2026,
               "quarter": quarter, "period_start": period[0].isoformat(),
               "period_end": period[1].isoformat(), "lines": lines,
               "taxable_wage_source_ids": wage_sources, "source_ids": source_ids,
               "complete_form": False,
               "remaining_required_review": (
                   "Employer identity and EIN", "Part 2 deposit schedule",
                   "Part 3 business questions", "Part 4 third-party designee",
                   "Part 5 declaration and signature", "Reconcile source wage bases and tax deposits")}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload["lines"] = MappingProxyType(lines)
    payload["taxable_wage_source_ids"] = MappingProxyType(wage_sources)
    return MappingProxyType(payload)


FORM_941_LINE16_SOURCE = "irs-i941-2026-03-line16+irs-i941sb-2025-06"


def prepare_form_941_tax_liability_2026(form_941, *, lookback_taxes, lookback_source_ids,
                                        liabilities, prior_quarter_line12=None,
                                        semiweekly_from_earlier_period=False):
    """Prepare Form 941 line 16 and, for semiweekly depositors, Schedule B.

    Sources: Instructions for Form 941 (Rev. March 2026), line 16, and
    Instructions for Schedule B (Form 941) (Rev. June 2025).

    - Each liability is the tax for one date wages were paid, after the line 11
      credit and the employer's own netting of adjustments, never below zero.
      ``before_credits`` is that day's liability before nonrefundable credits,
      which decides the $100,000 next-day rule; it defaults to ``amount``.
    - More than $50,000 of taxes in the lookback period, or a $100,000 day in
      the current or prior calendar year (``semiweekly_from_earlier_period``),
      makes the employer a semiweekly depositor. A monthly depositor who
      accumulates $100,000 in a month becomes semiweekly the next day and
      completes Schedule B for the entire quarter.
    - The quarter total must equal Form 941 line 12.
    - Line 12 under $2,500, or a prior-quarter line 12 under $2,500, with no
      $100,000 next-day obligation, is the de minimis box. A de minimis
      return based on the prior quarter with line 12 of $100,000 or more must
      still carry the record of liability.
    """
    _verify_form_sha(form_941, "Form 941")
    if form_941.get("form") != "941":
        raise PayrollError("A prepared Form 941 is required for line 16.")
    quarter = form_941["quarter"]
    start = date.fromisoformat(form_941["period_start"])
    end = date.fromisoformat(form_941["period_end"])
    months = tuple(start.month + offset for offset in range(3))
    line12 = Decimal(form_941["lines"]["12"])
    if type(semiweekly_from_earlier_period) is not bool:
        raise PayrollError("Whether a $100,000 day already made you semiweekly must be explicit.")

    def cents(value, label):
        amount = _money(value, label)
        if amount.quantize(Decimal("0.01")) != amount:
            raise PayrollError(f"{label} must use cent precision.")
        return amount

    lookback = cents(lookback_taxes, "Lookback-period taxes")
    if not isinstance(lookback_source_ids, (tuple, list)) or not lookback_source_ids or any(
            not isinstance(value, str) or not value.strip() for value in lookback_source_ids):
        raise PayrollError("Lookback-period taxes need the returns they came from.")
    prior = None if prior_quarter_line12 is None else cents(
        prior_quarter_line12, "Prior-quarter line 12")
    if isinstance(liabilities, (str, bytes)) or not isinstance(liabilities, (tuple, list)):
        raise PayrollError("Daily liabilities must be a list.")
    days = {}
    seen_sources = set()
    for item in liabilities:
        if not isinstance(item, Mapping) or not {"paid_on", "amount", "source_id"} <= set(item) or \
                set(item) - {"paid_on", "amount", "source_id", "before_credits"}:
            raise PayrollError("Each liability needs paid_on, amount and source_id only.")
        try:
            paid_on = date.fromisoformat(item["paid_on"])
        except (TypeError, ValueError) as error:
            raise PayrollError("Liability dates must be ISO dates.") from error
        if not start <= paid_on <= end:
            raise PayrollError("A liability falls outside the Form 941 quarter.")
        source = item["source_id"]
        if not isinstance(source, str) or not source.strip() or source.strip() in seen_sources:
            raise PayrollError("Each liability needs its own source ID.")
        seen_sources.add(source.strip())
        amount = cents(item["amount"], "Daily liability")
        before = cents(item.get("before_credits", item["amount"]), "Liability before credits")
        if before < amount:
            raise PayrollError("A liability before credits cannot be smaller than after them.")
        day = days.setdefault(paid_on, [Decimal("0"), Decimal("0"), []])
        day[0] += amount
        day[1] += before
        day[2].append(source.strip())
    total = sum((value[0] for value in days.values()), Decimal("0"))
    if total != line12:
        raise PayrollError(
            f"Daily liabilities total {_format_money(total)}, but Form 941 line 12 is "
            f"{_format_money(line12)}; they must be equal.")

    before_total = sum((value[1] for value in days.values()), Decimal("0"))
    if before_total - total != Decimal(form_941["lines"]["11"]):
        raise PayrollError("Liabilities before credits must differ from the reported ones by "
                           "exactly the line 11 credit.")

    def accumulated_100k(period_key):
        running = {}
        for paid_on in sorted(days):
            key = period_key(paid_on)
            running[key] = running.get(key, Decimal("0")) + days[paid_on][1]
            if running[key] >= Decimal("100000"):
                return paid_on
        return None

    def semiweekly_period(paid_on):
        # Wednesday to Friday wages are one deposit period; Saturday to Tuesday the other.
        weekday = paid_on.weekday()
        if weekday in (2, 3, 4):
            return ("wed-fri", paid_on - timedelta(days=weekday - 2))
        back = (weekday - 5) % 7
        return ("sat-tue", paid_on - timedelta(days=back))

    if lookback > Decimal("50000") or semiweekly_from_earlier_period:
        depositor = "semiweekly"
        trigger = accumulated_100k(semiweekly_period)
        became = None
    else:
        trigger = accumulated_100k(lambda paid_on: (paid_on.year, paid_on.month))
        depositor = "monthly" if trigger is None else "semiweekly"
        became = None if trigger is None else (trigger + timedelta(days=1)).isoformat()
    de_minimis = trigger is None and (line12 < Decimal("2500") or
                                      (prior is not None and prior < Decimal("2500")))
    month_totals = {month: Decimal("0") for month in months}
    for paid_on, value in days.items():
        month_totals[paid_on.month] += value[0]
    monthly_lines = {f"month_{index + 1}": _format_money(month_totals[month])
                     for index, month in enumerate(months)}
    schedule_b = {}
    for paid_on in sorted(days):
        index = months.index(paid_on.month) + 1
        schedule_b.setdefault(f"month_{index}", {})[str(paid_on.day)] = _format_money(days[paid_on][0])
    record_required = not de_minimis or line12 >= Decimal("100000")
    if de_minimis:
        box = "de_minimis"
    else:
        box = depositor
    payload = {
        "form": "941-line16", "tax_year": 2026, "quarter": quarter,
        "form_941_sha256": form_941["sha256"], "source": FORM_941_LINE16_SOURCE,
        "line16_box": box, "depositor": depositor,
        "became_semiweekly_on": became,
        "lookback_taxes": _format_money(lookback),
        "lookback_source_ids": tuple(sorted({value.strip() for value in lookback_source_ids})),
        "record_required": record_required,
        "line16_months": None, "schedule_b": None,
        "total_liability": _format_money(total),
        "liability_source_ids": tuple(sorted(seen_sources)),
        "complete_form": False,
    }
    if record_required:
        if depositor == "monthly":
            payload["line16_months"] = monthly_lines
        else:
            payload["schedule_b"] = {
                "months": {key: dict(value) for key, value in schedule_b.items()},
                "month_totals": monthly_lines,
                "total_liability": _format_money(total)}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if payload["line16_months"] is not None:
        payload["line16_months"] = MappingProxyType(payload["line16_months"])
    if payload["schedule_b"] is not None:
        sched = payload["schedule_b"]
        payload["schedule_b"] = MappingProxyType({
            "months": MappingProxyType({key: MappingProxyType(value)
                                        for key, value in sched["months"].items()}),
            "month_totals": MappingProxyType(sched["month_totals"]),
            "total_liability": sched["total_liability"]})
    return MappingProxyType(payload)


def prepare_form_944_2026(annual_summary, *, filing_requirement_confirmed,
                          social_security_wages, social_security_tips, medicare_wages,
                          additional_medicare_wages, taxable_wage_source_ids,
                          adjustments, adjustment_source_ids, research_credit,
                          research_credit_source_ids, deposits, deposit_source_ids,
                          monthly_liabilities=None, semiweekly_depositor=False):
    """Prepare a source-linked 2026 Form 944 calculation draft, never a filed return."""
    if filing_requirement_confirmed is not True:
        raise PayrollError("Written IRS assignment to file Form 944 must be confirmed.")
    if type(semiweekly_depositor) is not bool:
        raise PayrollError("Semiweekly depositor status must be explicit.")
    if not isinstance(annual_summary, Mapping):
        raise PayrollError("A reconciled annual payroll summary is required.")
    try:
        period = (date.fromisoformat(annual_summary["period_start"]),
                  date.fromisoformat(annual_summary["period_end"]))
    except (KeyError, TypeError, ValueError) as error:
        raise PayrollError("Payroll summary must have ISO annual period boundaries.") from error
    if period != (date(2026, 1, 1), date(2026, 12, 31)):
        raise PayrollError("This draft supports only the exact 2026 calendar year.")
    if any(annual_summary.get(key) is not True for key in
           ("source_coverage_complete", "breakdown_complete", "liabilities_reconciled")):
        raise PayrollError("Annual payroll coverage, breakdowns, and liabilities must reconcile.")

    def cents_amount(value, label):
        amount = _money(value, label)
        if amount.quantize(Decimal("0.01")) != amount:
            raise PayrollError(f"{label} must use cent precision.")
        return amount

    gross = cents_amount(annual_summary.get("gross_wages"), "Annual gross wages")
    withholding = annual_summary.get("employee_withholdings")
    if not isinstance(withholding, Mapping) or "federal_income_tax" not in withholding:
        raise PayrollError("A separate federal income-tax withholding total is required.")
    fit = cents_amount(withholding["federal_income_tax"], "Federal income-tax withholding")
    bases = {
        "social_security_wages": cents_amount(social_security_wages, "Social Security wages"),
        "social_security_tips": cents_amount(social_security_tips, "Social Security tips"),
        "medicare_wages": cents_amount(medicare_wages, "Medicare wages and tips"),
        "additional_medicare_wages": cents_amount(
            additional_medicare_wages, "Additional Medicare taxable wages and tips"),
    }
    if (bases["social_security_wages"] + bases["social_security_tips"] > gross or
            bases["medicare_wages"] > gross or
            bases["additional_medicare_wages"] > bases["medicare_wages"]):
        raise PayrollError("Taxable payroll wage bases exceed reconciled gross or Medicare wages.")
    required_bases = set(bases)
    if not isinstance(taxable_wage_source_ids, Mapping) or set(taxable_wage_source_ids) != required_bases:
        raise PayrollError("Each taxable wage base requires its own source IDs.")
    wage_sources = {}
    for name, values in taxable_wage_source_ids.items():
        if not isinstance(values, (tuple, list)) or not values or any(
                not isinstance(value, str) or not value.strip() for value in values):
            raise PayrollError(f"Taxable wage base {name} requires nonempty source IDs.")
        wage_sources[name] = tuple(sorted({value.strip() for value in values}))

    adjustment = _signed_money(adjustments, "Current-year adjustments")
    credit = cents_amount(research_credit, "Research payroll tax credit")
    paid = cents_amount(deposits, "Annual deposits")

    def source_tuple(values, label):
        if not isinstance(values, (tuple, list)) or not values or any(
                not isinstance(value, str) or not value.strip() for value in values):
            raise PayrollError(f"{label} requires nonempty source IDs.")
        return tuple(sorted({value.strip() for value in values}))

    adjustment_sources = source_tuple(adjustment_source_ids, "Current-year adjustments")
    credit_sources = source_tuple(research_credit_source_ids, "Research payroll tax credit")
    deposit_sources = source_tuple(deposit_source_ids, "Annual deposits")
    line4a = (bases["social_security_wages"] * Decimal("0.124")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)
    line4b = (bases["social_security_tips"] * Decimal("0.124")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)
    line4c = (bases["medicare_wages"] * Decimal("0.029")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)
    line4d = (bases["additional_medicare_wages"] * Decimal("0.009")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)
    line4e = line4a + line4b + line4c + line4d
    line5 = fit + line4e
    line7 = line5 + adjustment
    if line7 < 0 or credit > line7:
        raise PayrollError("Adjustments or credit produce an invalid Form 944 tax total.")
    line9 = line7 - credit
    line11 = max(Decimal("0"), line9 - paid)
    overpayment = max(Decimal("0"), paid - line9)

    monthly = None
    if monthly_liabilities is not None:
        if semiweekly_depositor:
            raise PayrollError("Semiweekly depositors report monthly liabilities on Form 945-A.")
        if not isinstance(monthly_liabilities, (tuple, list)) or len(monthly_liabilities) != 12:
            raise PayrollError("Form 944 requires 12 monthly liability amounts when supplied.")
        monthly_amounts = tuple(cents_amount(value, "Monthly tax liability")
                                for value in monthly_liabilities)
        if sum(monthly_amounts, Decimal("0.00")) != line9:
            raise PayrollError("Monthly liabilities must sum exactly to Form 944 line 9.")
        monthly = {f"13{chr(ord('a') + index)}": _format_money(value)
                   for index, value in enumerate(monthly_amounts)}
        monthly["13m"] = _format_money(line9)
    elif line9 >= Decimal("2500.00") and not semiweekly_depositor:
        raise PayrollError("Monthly liability detail is required when line 9 is $2,500 or more.")

    lines = {
        "1": _format_money(gross), "2": _format_money(fit),
        "4a_wages": _format_money(bases["social_security_wages"]),
        "4a_tax": _format_money(line4a),
        "4b_tips": _format_money(bases["social_security_tips"]),
        "4b_tax": _format_money(line4b),
        "4c_wages": _format_money(bases["medicare_wages"]),
        "4c_tax": _format_money(line4c),
        "4d_wages": _format_money(bases["additional_medicare_wages"]),
        "4d_tax": _format_money(line4d), "4e": _format_money(line4e),
        "5": _format_money(line5), "6": _format_money(adjustment),
        "7": _format_money(line7), "8": _format_money(credit),
        "9": _format_money(line9), "10": _format_money(paid),
        "11": _format_money(line11), "12a": _format_money(overpayment),
        "13_threshold_under_2500": line9 < Decimal("2500.00"),
    }
    if monthly is not None:
        lines.update(monthly)
    summary_sources = annual_summary.get("source_ids", ())
    if not isinstance(summary_sources, (tuple, list)) or not summary_sources or any(
            not isinstance(value, str) or not value.strip() for value in summary_sources):
        raise PayrollError("Annual payroll summary requires nonempty source IDs.")
    source_ids = tuple(sorted({value.strip() for value in summary_sources} |
                              {source for values in wage_sources.values() for source in values} |
                              set(adjustment_sources) | set(credit_sources) | set(deposit_sources)))
    payload = {
        "form": "944", "revision": "2026", "tax_year": 2026,
        "period_start": period[0].isoformat(), "period_end": period[1].isoformat(),
        "lines": lines, "monthly_liabilities": monthly,
        "taxable_wage_source_ids": wage_sources,
        "adjustment_source_ids": adjustment_sources,
        "research_credit_source_ids": credit_sources,
        "deposit_source_ids": deposit_sources, "source_ids": source_ids,
        "filing_requirement_confirmed": True, "semiweekly_depositor": semiweekly_depositor,
        "complete_form": False,
        "remaining_required_review": (
            "Employer identity, EIN, and IRS filing notice", "Part 3 business questions",
            "Part 4 designee choice", "Part 5 declaration and signature",
            "Reconcile Form W-2/W-3 totals and tax deposits",
            "Form 945-A daily liability detail when semiweekly depositor",
            "Employer deposits, payment choice, and filing receipt"),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload["lines"] = MappingProxyType(lines)
    payload["monthly_liabilities"] = (MappingProxyType(monthly) if monthly is not None else None)
    payload["taxable_wage_source_ids"] = MappingProxyType(wage_sources)
    return MappingProxyType(payload)


FORM_941X_2026_04 = MappingProxyType({
    "form": "941-X", "revision": "Rev. April 2026",
    "source_id": "irs-f941x-i941x-2026-04",
    "rates": MappingProxyType({"8": Decimal("0.124"), "11": Decimal("0.124"), "12": Decimal("0.029"),
                               "13": Decimal("0.009")}),
    "employer_share_rates": MappingProxyType({"8": Decimal("0.062"), "11": Decimal("0.062"),
                                              "12": Decimal("0.0145")}),
})
_941X_COPY_LINES = ("7", "15")
FORM_944X_2025_04 = MappingProxyType({
    "form": "944-X", "revision": "Rev. April 2025",
    "source_id": "irs-f944x-i944x-2025-04",
    "rates": MappingProxyType({"8": Decimal("0.124"), "11": Decimal("0.124"), "12": Decimal("0.029"),
                               "13": Decimal("0.009")}),
    "employer_share_rates": MappingProxyType({"8": Decimal("0.062"), "11": Decimal("0.062"),
                                              "12": Decimal("0.0145")}),
})
_944X_COPY_LINES = ("7", "14")
_944X_SUPPORTED = ("6", "7", "8", "11", "12", "13", "14")
_941X_SUPPORTED = ("6", "7", "8", "11", "12", "13", "15")


def _nth_weekday(year, month, weekday, n):
    first = date(year, month, 1)
    day = first + timedelta(days=(weekday - first.weekday()) % 7)
    if n > 0:
        return day + timedelta(weeks=n - 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _federal_legal_holidays(year):
    """Legal holidays in the District of Columbia that move an IRS due date
    (Pub. 15, section 11): the federal holidays and DC Emancipation Day, each
    observed on the Friday before a Saturday or the Monday after a Sunday.
    Inauguration Day, a DC holiday every fourth year, is not included."""
    fixed = [date(year, 1, 1), date(year, 4, 16), date(year, 6, 19), date(year, 7, 4),
             date(year, 11, 11), date(year, 12, 25)]
    observed = set()
    for day in fixed:
        if day.weekday() == 5:
            observed.add(day - timedelta(days=1))
        elif day.weekday() == 6:
            observed.add(day + timedelta(days=1))
        else:
            observed.add(day)
    observed.update({_nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3), _nth_weekday(year, 5, 0, -1),
                     _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 10, 0, 2), _nth_weekday(year, 11, 3, 4)})
    # New Year's Day on a Saturday is observed on December 31 of the year before.
    if date(year + 1, 1, 1).weekday() == 5:
        observed.add(date(year, 12, 31))
    return observed


def _next_business_day(day):
    """A due date on a Saturday, Sunday or legal holiday moves to the next business day."""
    while day.weekday() >= 5 or day in _federal_legal_holidays(day.year):
        day += timedelta(days=1)
    return day


def _quarter_end(year, quarter):
    month = quarter * 3
    return date(year, month, calendar.monthrange(year, month)[1])


def prepare_form_941x(*, correcting_year, correcting_quarter, discovered_on, filed_on, process,
                      lines, explanation, source_ids, certifications=(),
                      employer_share_only=(), prior_year_administrative_error=False,
                      line13_administrative_wages=None, form=FORM_941X_2026_04):
    """Work out a Form 941-X correction (Rev. April 2026), never a filed return.

    Each line takes the total corrected amount (column 1) and the amount
    originally reported or as previously corrected (column 2). Column 3 is
    their difference and column 4 the tax correction, at the rates printed on
    the form. Lines for the COVID-era credits, section 3121(q) and section
    3509 are not supported and are refused.
    """
    if type(correcting_year) is not int or correcting_year < 2021:
        raise PayrollError("Form 941-X corrections are supported for 2021 and later quarters.")
    if correcting_quarter not in (1, 2, 3, 4) or type(correcting_quarter) is not int:
        raise PayrollError("Correcting quarter must be 1, 2, 3 or 4.")
    if type(discovered_on) is not date or type(filed_on) is not date or filed_on < discovered_on:
        raise PayrollError("Discovery and filing dates are required, and filing can't come first.")
    if discovered_on <= _quarter_end(correcting_year, correcting_quarter):
        raise PayrollError("A quarter can be corrected only after it ends; fix errors in the "
                           "current quarter on Form 941 itself.")
    # Underreported tax is due by the due date of the return for the quarter the error was found.
    found_end = _quarter_end(discovered_on.year, (discovered_on.month - 1) // 3 + 1)
    due_month = found_end.month % 12 + 1
    due_year = found_end.year + (1 if found_end.month == 12 else 0)
    due_date = _next_business_day(date(due_year, due_month, calendar.monthrange(due_year, due_month)[1]))
    return _employment_tax_correction(
        form=form, period={"correcting_year": correcting_year,
                           "correcting_quarter": correcting_quarter},
        correcting_year=correcting_year, discovered_on=discovered_on, filed_on=filed_on,
        process=process, lines=lines, explanation=explanation, source_ids=source_ids,
        certifications=certifications, employer_share_only=employer_share_only,
        prior_year_administrative_error=prior_year_administrative_error,
        line13_administrative_wages=line13_administrative_wages, supported=_941X_SUPPORTED,
        copy_lines=_941X_COPY_LINES, subtotal_line="23",
        due_date=due_date, remaining_required_review=(
            "Employer identity, EIN and return you're correcting", "Line 3 when also filing Forms W-2c",
            "Part 2 certifications, with the employee statements they rely on",
            "Lines 41 to 43 explanations", "Part 5 signature", "Payment or credit timing"))


def prepare_form_944x(*, correcting_year, discovered_on, filed_on, process, lines, explanation,
                      source_ids, certifications=(), employer_share_only=(),
                      prior_year_administrative_error=False, line13_administrative_wages=None,
                      form=FORM_944X_2025_04):
    """Work out a Form 944-X correction (Rev. April 2025), never a filed return.

    Columns work as on Form 941-X. Supported lines are 6 (wages), 7 (federal
    income tax, copied), 8, 11, 12 and 13 (taxed at the printed rates) and
    14 (tax adjustments, copied); line 22 is the subtotal and line 27 the total.
    Underreported tax is due by January 31 after the year the error was found.
    """
    if type(correcting_year) is not int or correcting_year < 2021:
        raise PayrollError("Form 944-X corrections are supported for 2021 and later years.")
    if type(discovered_on) is not date or type(filed_on) is not date or filed_on < discovered_on:
        raise PayrollError("Discovery and filing dates are required, and filing can't come first.")
    if discovered_on <= date(correcting_year, 12, 31):
        raise PayrollError("A year can be corrected only after it ends; fix errors in the "
                           "current year on Form 944 itself.")
    return _employment_tax_correction(
        form=form, period={"correcting_year": correcting_year},
        correcting_year=correcting_year, discovered_on=discovered_on, filed_on=filed_on,
        process=process, lines=lines, explanation=explanation, source_ids=source_ids,
        certifications=certifications, employer_share_only=employer_share_only,
        prior_year_administrative_error=prior_year_administrative_error,
        line13_administrative_wages=line13_administrative_wages, supported=_944X_SUPPORTED,
        copy_lines=_944X_COPY_LINES, subtotal_line="22",
        due_date=_next_business_day(date(discovered_on.year + 1, 1, 31)), remaining_required_review=(
            "Employer identity, EIN and year you're correcting", "Line 3 when also filing Forms W-2c",
            "Part 2 certifications, with the employee statements they rely on",
            "Lines 41 to 43 explanations", "Part 5 signature", "Payment or credit timing"))


def _employment_tax_correction(*, form, period, correcting_year, discovered_on, filed_on, process,
                               lines, explanation, source_ids, certifications, employer_share_only,
                               prior_year_administrative_error, supported, copy_lines,
                               line13_administrative_wages,
                               subtotal_line, due_date, remaining_required_review):
    name = form["form"]
    if process not in ("adjusted", "claim"):
        raise PayrollError("Choose the adjusted-return process (line 1) or the claim process (line 2).")
    if not isinstance(lines, Mapping) or not lines:
        raise PayrollError("At least one line correction is required.")
    if any(not isinstance(key, str) for key in lines):
        raise PayrollError("Line numbers must be given as text, such as \"8\".")
    unsupported = sorted(set(lines) - set(supported))
    if unsupported:
        raise PayrollError(f"Form {name} line(s) {', '.join(unsupported)} aren't supported by Aera yet.")
    if not isinstance(explanation, str) or not explanation.strip():
        raise PayrollError("Line 43 needs an explanation of each correction.")
    sources = tuple(sorted({value.strip() for value in source_ids})) if isinstance(
        source_ids, (tuple, list)) and source_ids and all(
        isinstance(value, str) and value.strip() for value in source_ids) else None
    if sources is None:
        raise PayrollError(f"Form {name} corrections require nonempty source IDs.")
    allowed_certifications = {"adjusted": {"4a", "4b", "4c"}, "claim": {"5a", "5b", "5c", "5d"}}[process]
    checked = set(certifications) if isinstance(certifications, (tuple, list, set, frozenset)) else None
    if checked is None or not checked <= allowed_certifications:
        raise PayrollError(f"For the {process} process the certification boxes are "
                           f"{', '.join(sorted(allowed_certifications))}.")
    employer_only = set(employer_share_only) if isinstance(
        employer_share_only, (tuple, list, set, frozenset)) else None
    if employer_only is None or not employer_only <= set(form["employer_share_rates"]):
        raise PayrollError("Only lines 8, 11 and 12 can correct the employer share alone.")
    if employer_only and not checked & {"4b", "5c"}:
        raise PayrollError("Correcting only the employer share needs certification box 4b or 5c.")
    if type(prior_year_administrative_error) is not bool:
        raise PayrollError("Say whether a prior-year withholding error is administrative.")

    rows, column4 = {}, {}
    for key in supported:
        if key not in lines:
            continue
        values = lines[key]
        if not isinstance(values, Mapping) or set(values) != {"corrected", "original"}:
            raise PayrollError(f"Line {key} needs exactly the corrected and original amounts.")
        def reader(value, label, signed=(key in copy_lines and key != "7")):
            if signed:
                return _signed_money(value, label)
            amount = _money(value, label)
            if amount.quantize(Decimal("0.01")) != amount:
                raise PayrollError(f"{label} must use cent precision.")
            return amount
        corrected = reader(values["corrected"], f"Line {key} column 1")
        original = reader(values["original"], f"Line {key} column 2")
        difference = corrected - original
        row = {"column_1": _format_money(corrected), "column_2": _format_money(original),
               "column_3": _format_money(difference)}
        prior_year = correcting_year < discovered_on.year
        if key == "7" and difference and prior_year and not prior_year_administrative_error:
            raise PayrollError("Line 7: withholding for a prior year can be corrected only for an "
                               "administrative error, where the amount reported isn't what was withheld.")
        taxed = difference
        if key == "13" and prior_year and difference:
            # Only wages tied to an administrative error take the 0.9% tax; a nonadministrative
            # prior-year error corrects the wages and leaves column 4 blank.
            if line13_administrative_wages is None:
                taxed = difference if prior_year_administrative_error else Decimal("0")
            else:
                taxed = _signed_money(line13_administrative_wages, "Line 13 administrative wages")
                if taxed.quantize(Decimal("0.01")) != taxed or abs(taxed) > abs(difference) or (
                        taxed and (taxed > 0) != (difference > 0)):
                    raise PayrollError("Line 13 administrative wages must be part of the column 3 "
                                       "difference, with the same sign, in cents.")
            row["administrative_wages"] = _format_money(taxed)
        if key in employer_only and difference >= 0:
            raise PayrollError(f"Line {key}: the employer-share-only rate applies only to a decrease.")
        if key in copy_lines:
            tax = difference
        elif key in form["rates"]:
            rate = form["employer_share_rates"][key] if key in employer_only else form["rates"][key]
            row["rate"] = format(rate, "f")
            tax = (taxed * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if key == "13" and prior_year and not taxed:
                tax = None
        else:
            tax = None
        if tax is not None:
            row["column_4"] = _format_money(tax)
            column4[key] = tax
        rows[key] = MappingProxyType(row)
    if employer_only - set(rows):
        raise PayrollError("An employer-share-only line has no correction.")
    if not any(Decimal(row["column_3"]) for row in rows.values()):
        raise PayrollError("Every line matches what was reported; there is nothing to correct.")
    line23 = sum(column4.values(), Decimal("0"))
    line27 = line23
    increases = any(value > 0 for value in column4.values())
    decreases = any(value < 0 for value in column4.values())
    if process == "claim" and increases:
        raise PayrollError("The claim process is only for overreported tax; correct underreported "
                           "amounts on an adjusted return (line 1).")
    if decreases and not checked:
        raise PayrollError("Overreported tax needs the matching certification on line 4 or line 5.")
    # Overreported tax: a return filed on time is treated as filed April 15 of the next
    # year, and the period of limitations runs 3 years from then.
    statutory_limitation = date(correcting_year + 4, 4, 15)
    # The last day to file moves past a weekend or legal holiday (section 7503); the 90-day
    # window for the claim process is counted from the statutory date.
    limitation_date = _next_business_day(statutory_limitation)
    if decreases and filed_on > limitation_date:
        raise PayrollError(f"The period of limitations for {correcting_year} closed on "
                           f"{limitation_date.isoformat()}, so overreported tax can't be corrected.")
    if decreases and process == "adjusted" and filed_on > statutory_limitation - timedelta(days=90):
        raise PayrollError("Overreported tax in the last 90 days of the period of limitations must "
                           "use the claim process (line 2), not the adjusted return.")
    payload = {
        "form": form["form"], "revision": form["revision"], "source_id": form["source_id"],
        **period,
        "discovered_on": discovered_on.isoformat(), "filed_on": filed_on.isoformat(),
        "process_line": "1" if process == "adjusted" else "2",
        "certifications": tuple(sorted(checked)), "employer_share_only": tuple(sorted(employer_only)),
        "lines": MappingProxyType(rows), subtotal_line: _format_money(line23),
        "27": _format_money(line27),
        "amount_owed": _format_money(max(line27, Decimal("0"))),
        "credit_or_refund": _format_money(max(-line27, Decimal("0"))),
        "underreported_due_date": due_date.isoformat() if increases else None,
        "limitation_date": limitation_date.isoformat(),
        "explanation": explanation.strip(), "source_ids": sources, "complete_form": False,
        "remaining_required_review": tuple(remaining_required_review),
    }
    canonical = json.dumps({**payload, "lines": {key: dict(value) for key, value in rows.items()}},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return MappingProxyType(payload)


def prepare_form_940_2026(annual_summary, *, employee_wages, line9_adjustment,
                          line10_adjustment, line11_credit_reduction, deposits,
                          adjustment_source_ids, quarterly_liabilities=None):
    """Prepare a source-linked 2026 Form 940 FUTA workpaper draft.

    Computes per-employee $7,000 wage-base treatment and the 0.6% base tax.
    Schedule A/state credit calculations remain explicit source-backed inputs;
    this method does not infer state coverage, rates, or credit eligibility.
    """
    if not isinstance(annual_summary, Mapping):
        raise PayrollError("A reconciled annual payroll summary is required.")
    try:
        period = (date.fromisoformat(annual_summary["period_start"]),
                  date.fromisoformat(annual_summary["period_end"]))
    except (KeyError, TypeError, ValueError) as error:
        raise PayrollError("Annual payroll summary must have ISO period boundaries.") from error
    if period != (date(2026, 1, 1), date(2026, 12, 31)):
        raise PayrollError("Form 940 draft requires the exact 2026 calendar year.")
    if any(annual_summary.get(key) is not True for key in
           ("source_coverage_complete", "breakdown_complete", "liabilities_reconciled")):
        raise PayrollError("Annual payroll source and liability reconciliations must be complete.")

    def cents_amount(value, label):
        amount = _money(value, label)
        if amount.quantize(Decimal("0.01")) != amount:
            raise PayrollError(f"{label} must use cent precision.")
        return amount

    if not isinstance(employee_wages, Mapping) or not employee_wages:
        raise PayrollError("Employee-level annual FUTA wage records are required.")
    normalized = []
    for employee_id, record in employee_wages.items():
        if not isinstance(employee_id, str) or not employee_id.strip() or not isinstance(record, Mapping) or set(record) != {
                "payments", "exempt_payments", "source_ids"}:
            raise PayrollError("Each FUTA employee record requires payments, exempt payments, and sources.")
        payments = cents_amount(record["payments"], "Employee payments")
        exempt = cents_amount(record["exempt_payments"], "FUTA-exempt employee payments")
        sources = record["source_ids"]
        if exempt > payments or not isinstance(sources, (tuple, list)) or not sources or any(
                not isinstance(source, str) or not source.strip() for source in sources):
            raise PayrollError("Employee FUTA wages or evidence are invalid.")
        normalized.append({"employee_id": employee_id.strip(), "payments": payments,
                           "exempt": exempt, "source_ids": tuple(sorted({item.strip() for item in sources}))})
    if len({item["employee_id"] for item in normalized}) != len(normalized):
        raise PayrollError("Employee wage record IDs collide after normalization.")
    normalized.sort(key=lambda item: item["employee_id"])
    total_payments = sum((item["payments"] for item in normalized), Decimal("0"))
    total_exempt = sum((item["exempt"] for item in normalized), Decimal("0"))
    expected_gross = cents_amount(annual_summary.get("gross_wages"), "Annual gross wages")
    if total_payments != expected_gross:
        raise PayrollError("Employee FUTA payment records do not reconcile to annual payroll gross.")
    excess_payments = sum((max(Decimal("0"), item["payments"] - item["exempt"] - Decimal("7000"))
                           for item in normalized), Decimal("0"))
    subtotal = total_exempt + excess_payments
    taxable_wages = total_payments - subtotal
    if taxable_wages < 0:
        raise PayrollError("FUTA taxable wages cannot be negative.")
    line8 = (taxable_wages * Decimal("0.006")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    line9 = cents_amount(line9_adjustment, "Form 940 line 9 adjustment")
    line10 = cents_amount(line10_adjustment, "Form 940 line 10 adjustment")
    line11 = cents_amount(line11_credit_reduction, "Form 940 line 11 credit reduction")
    if line9 and (line10 or line11):
        raise PayrollError("When Form 940 line 9 applies, lines 10 and 11 must be zero.")
    if not isinstance(adjustment_source_ids, Mapping) or set(adjustment_source_ids) != {"line9", "line10", "line11"}:
        raise PayrollError("Each state unemployment adjustment requires explicit source evidence.")
    adjustment_sources = {}
    for line, sources in adjustment_source_ids.items():
        if not isinstance(sources, (tuple, list)) or not sources or any(
                not isinstance(source, str) or not source.strip() for source in sources):
            raise PayrollError(f"Form 940 line {line} requires source IDs, including support for zero.")
        adjustment_sources[line] = tuple(sorted({source.strip() for source in sources}))
    line12 = line8 + line9 + line10 + line11
    if line12 < 0:
        raise PayrollError("Total FUTA tax after adjustments cannot be negative.")
    paid = cents_amount(deposits, "FUTA tax deposits")
    line14, line15 = max(Decimal("0"), line12 - paid), max(Decimal("0"), paid - line12)
    quarter_lines = None
    if line12 > Decimal("500"):
        if not isinstance(quarterly_liabilities, (tuple, list)) or len(quarterly_liabilities) != 4:
            raise PayrollError("Form 940 Part 5 requires four quarterly liabilities when annual tax exceeds $500.")
        quarter_values = tuple(cents_amount(value, "Quarterly FUTA liability") for value in quarterly_liabilities)
        if sum(quarter_values, Decimal("0")) != line12:
            raise PayrollError("Quarterly FUTA liabilities must sum exactly to annual Form 940 line 12.")
        quarter_lines = tuple(_format_money(value) for value in quarter_values)
    elif quarterly_liabilities is not None:
        raise PayrollError("Form 940 Part 5 is not completed when annual tax is $500 or less.")
    summary_sources = annual_summary.get("source_ids", ())
    if not isinstance(summary_sources, (tuple, list)) or any(
            not isinstance(source, str) or not source.strip() for source in summary_sources):
        raise PayrollError("Annual payroll source IDs are invalid.")
    all_sources = {source.strip() for source in summary_sources}
    all_sources.update(source for item in normalized for source in item["source_ids"])
    all_sources.update(source for values in adjustment_sources.values() for source in values)
    lines = {"3": _format_money(total_payments), "4": _format_money(total_exempt),
             "5": _format_money(excess_payments), "6": _format_money(subtotal),
             "7": _format_money(taxable_wages), "8": _format_money(line8),
             "9": _format_money(line9), "10": _format_money(line10),
             "11": _format_money(line11), "12": _format_money(line12),
             "13": _format_money(paid), "14": _format_money(line14),
             "15a": _format_money(line15)}
    payload = {"form": "940", "revision": "2026", "tax_year": 2026,
               "lines": lines, "quarterly_liabilities": quarter_lines,
               "quarterly_liability_reconciled": line12 <= Decimal("500") or quarter_lines is not None,
               "adjustment_source_ids": adjustment_sources,
               "source_ids": tuple(sorted(all_sources)), "complete_form": False,
               "remaining_required_review": (
                   "Employer identity, EIN and return type", "State allocations and Schedule A",
                   "FUTA wage exemptions and predecessor/successor treatment",
                   "State-credit eligibility and credit-reduction calculations",
                   "Deposit timing and filing/payment receipts", "Parts 1, 6 and 7; declaration and signature")}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload["lines"] = MappingProxyType(lines)
    payload["adjustment_source_ids"] = MappingProxyType(adjustment_sources)
    return MappingProxyType(payload)



_FORM_SHAPES = {
    "940": ("revision", "tax_year", "lines", "quarterly_liabilities", "adjustment_source_ids",
            "source_ids", "complete_form", "remaining_required_review"),
    "941": ("revision", "tax_year", "quarter", "period_start", "period_end", "lines",
            "taxable_wage_source_ids", "source_ids", "complete_form", "remaining_required_review"),
    "944": ("revision", "tax_year", "lines", "source_ids", "complete_form", "remaining_required_review"),
}
_FORM_REVISIONS = {"940": "2026", "941": "03/2026", "944": "2026"}
_FORM_LINES = {"940": ("3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15a"),
               "941": ("1", "2", "3", "5a_wages", "5a_tax", "5b_tips", "5b_tax", "5c_wages", "5c_tax",
                       "5d_wages", "5d_tax", "5e", "6", "7", "8", "9", "10", "12", "13", "14", "15a"),
               "944": ("1", "2", "4a_wages", "4a_tax", "4b_tips", "4b_tax", "4c_wages", "4c_tax",
                       "4d_wages", "4d_tax", "4e", "5", "6", "7", "9", "10", "11")}


def _verify_form_sha(form, label):
    """A prepared form must have the shape Aera gives it, with sources and
    cent amounts, and its hash must still match its contents.

    The hash is not a signature: it shows the form was not changed after it
    was hashed, not who prepared it. Keep the prepared forms in Aera's filing
    store, which records who filed what, for that.
    """
    if not isinstance(form, Mapping) or not isinstance(form.get("sha256"), str):
        raise PayrollError(f"{label} must be a prepared form.")
    kind = form.get("form")
    if kind not in _FORM_SHAPES or any(key not in form for key in _FORM_SHAPES[kind]) or \
            form.get("revision") != _FORM_REVISIONS[kind] or form.get("complete_form") is not False:
        raise PayrollError(f"{label} must be a prepared Form 940, 941 or 944.")
    sources = form.get("source_ids")
    if not isinstance(sources, (tuple, list)) or not sources or any(
            not isinstance(item, str) or not item.strip() for item in sources):
        raise PayrollError(f"{label} has no source IDs.")
    lines = form.get("lines")
    if not isinstance(lines, Mapping) or any(line not in lines for line in _FORM_LINES[kind]):
        raise PayrollError(f"{label} is missing lines.")
    for line in _FORM_LINES[kind]:
        value = lines[line]
        if line == "1" and kind == "941":
            if not isinstance(value, str) or not value.isdigit():
                raise PayrollError(f"{label} line 1 must be an employee count.")
            continue
        amount = _signed_money(value, f"{label} line {line}")
        if amount.quantize(Decimal("0.01")) != amount:
            raise PayrollError(f"{label} line {line} must use cent precision.")
    def plain(value):
        if isinstance(value, Mapping):
            return {key: plain(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [plain(item) for item in value]
        return value
    body = {key: plain(value) for key, value in form.items() if key != "sha256"}
    try:
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError) as error:
        raise PayrollError(f"{label} must be a prepared form.") from error
    if hashlib.sha256(canonical.encode("utf-8")).hexdigest() != form["sha256"]:
        raise PayrollError(f"{label} was changed after it was prepared.")


def prepare_amended_form_940_2026(original, annual_summary, *, explanation, explanation_source_ids,
                                  **corrected_inputs):
    """Work out an amended 2026 Form 940, never a filed return.

    The IRS instructions say to check box a, fill in every amount that should
    have been on the original return and attach an explanation. Aera prepares
    the whole corrected return from the corrected inputs, then lists each line
    that differs from the original. Line 13 is the total deposited for the
    year, so line 14 or 15a is measured against everything already paid.
    """
    _verify_form_sha(original, "The original Form 940")
    if original.get("form") != "940" or original.get("tax_year") != 2026:
        raise PayrollError("Amend a 2026 Form 940 draft, original or as last amended.")
    if not isinstance(explanation, str) or not explanation.strip():
        raise PayrollError("An amended Form 940 needs an explanation of why it is amended.")
    if not isinstance(explanation_source_ids, (tuple, list)) or not explanation_source_ids or any(
            not isinstance(item, str) or not item.strip() for item in explanation_source_ids):
        raise PayrollError("The explanation for an amended Form 940 needs source IDs.")
    required = {"employee_wages", "line9_adjustment", "line10_adjustment", "line11_credit_reduction",
                "deposits", "adjustment_source_ids"}
    allowed = required | {"quarterly_liabilities"}
    if not required <= set(corrected_inputs) or not set(corrected_inputs) <= allowed:
        raise PayrollError("The corrected Form 940 needs every amount that should have been on "
                           "the return: " + ", ".join(sorted(required)) + ".")
    corrected = prepare_form_940_2026(annual_summary, **corrected_inputs)
    changes = {}
    for line, value in corrected["lines"].items():
        before = Decimal(original["lines"][line])
        after = Decimal(value)
        if before != after:
            changes[line] = MappingProxyType({"original": _format_money(before),
                                              "corrected": _format_money(after),
                                              "difference": _format_money(after - before)})
    if corrected["quarterly_liabilities"] != original["quarterly_liabilities"]:
        changes["part_5"] = MappingProxyType({
            "original": original["quarterly_liabilities"],
            "corrected": corrected["quarterly_liabilities"]})
    if not changes:
        raise PayrollError("The corrected return matches the original; there is nothing to amend.")
    sources = set(corrected["source_ids"]) | {item.strip() for item in explanation_source_ids}
    payload = {key: corrected[key] for key in ("form", "revision", "tax_year", "quarterly_liabilities",
                                               "quarterly_liability_reconciled")}
    payload.update({
        "amended": True, "type_of_return_boxes": ("a",), "amends_sha256": original["sha256"],
        "lines": dict(corrected["lines"]), "adjustment_source_ids": dict(corrected["adjustment_source_ids"]),
        "changes": {key: dict(value) for key, value in changes.items()},
        "explanation": explanation.strip(), "source_ids": tuple(sorted(sources)),
        "complete_form": False,
        "remaining_required_review": tuple(corrected["remaining_required_review"]) + (
            "Attached explanation of the amendment", "Schedule R for an aggregate return",
            "File at the without-a-payment address unless filing electronically")})
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload["lines"] = MappingProxyType(payload["lines"])
    payload["adjustment_source_ids"] = MappingProxyType(payload["adjustment_source_ids"])
    payload["changes"] = MappingProxyType(changes)
    return MappingProxyType(payload)


FORMS_W2_W3_2026 = MappingProxyType({
    "form": "W-2/W-3", "revision": "2026", "source_id": "irs-iw2w3-2026",
    "social_security_wage_base": Decimal("184500.00"), "social_security_rate": Decimal("0.062"),
    "medicare_rate": Decimal("0.0145"), "additional_medicare_rate": Decimal("0.009"),
    "additional_medicare_threshold": Decimal("200000.00"),
})
_W2_BOXES = ("1", "2", "3", "4", "5", "6", "7")


def prepare_forms_w2_w3_2026(employees, *, kind_of_payer, employer_returns=(),
                             rules=FORMS_W2_W3_2026):
    """Work out 2026 Forms W-2 and the Form W-3 totals, never filed forms.

    Each employee gives boxes 1 to 7 as the payroll records show them, with
    sources. The IRS limits in the 2026 W-2/W-3 instructions are enforced:
    boxes 3 and 7 together stay within the $184,500 wage base, box 4 within
    $11,439, box 5 is at least boxes 3 and 7, and boxes 4 and 6 are zero when
    their wages are. Withholding that differs by more than a cent from the
    rates is flagged for review, because per-pay rounding can differ.

    With the year's Forms 941 (all four quarters) or its Form 944, the W-3 is
    reconciled as the instructions ask: boxes 2, 3, 5 and 7 against the return
    totals, and the return's social security and Medicare tax against about
    twice boxes 4 and 6 (Additional Medicare Tax is the employee's alone).
    """
    if kind_of_payer not in ("941", "944"):
        raise PayrollError("Kind of payer must be 941 or 944 for these forms.")
    if not isinstance(employees, Mapping) or not employees:
        raise PayrollError("At least one employee's Form W-2 amounts are required.")
    base = rules["social_security_wage_base"]
    max_ss_tax = (base * rules["social_security_rate"]).quantize(Decimal("0.01"))
    forms, warnings = {}, []
    totals = {box: Decimal("0") for box in _W2_BOXES}
    for employee_id in sorted(employees, key=lambda value: str(value)):
        record = employees[employee_id]
        if not isinstance(employee_id, str) or not employee_id.strip() or not isinstance(record, Mapping) \
                or set(record) != set(_W2_BOXES) | {"source_ids"}:
            raise PayrollError("Each Form W-2 needs boxes 1 to 7 and source IDs.")
        values = {}
        for box in _W2_BOXES:
            amount = _money(record[box], f"Form W-2 box {box}")
            if amount.quantize(Decimal("0.01")) != amount:
                raise PayrollError(f"Form W-2 box {box} must use cent precision.")
            values[box] = amount
        sources = record["source_ids"]
        if not isinstance(sources, (tuple, list)) or not sources or any(
                not isinstance(item, str) or not item.strip() for item in sources):
            raise PayrollError("Each Form W-2 needs source IDs.")
        name = employee_id.strip()
        if name in forms:
            raise PayrollError("Employee IDs collide after normalization.")
        ss_wages = values["3"] + values["7"]
        if ss_wages > base:
            raise PayrollError(f"{name}: boxes 3 and 7 together can't exceed the "
                               f"{_format_money(base)} social security wage base.")
        if values["4"] > max_ss_tax:
            raise PayrollError(f"{name}: box 4 can't exceed {_format_money(max_ss_tax)}.")
        if values["4"] and not ss_wages:
            raise PayrollError(f"{name}: box 4 must be zero when boxes 3 and 7 are both zero.")
        if values["6"] and not values["5"]:
            raise PayrollError(f"{name}: box 6 must be zero when box 5 is zero.")
        if values["5"] < ss_wages:
            raise PayrollError(f"{name}: box 5 can't be less than boxes 3 and 7 together.")
        expected_4 = (ss_wages * rules["social_security_rate"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        additional = max(Decimal("0"), values["5"] - rules["additional_medicare_threshold"])
        expected_6 = (values["5"] * rules["medicare_rate"] + additional *
                      rules["additional_medicare_rate"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if abs(values["4"] - expected_4) > Decimal("0.01"):
            warnings.append(f"{name}: box 4 is {_format_money(values['4'])}; 6.2% of boxes 3 and 7 "
                            f"is {_format_money(expected_4)}.")
        if abs(values["6"] - expected_6) > Decimal("0.01"):
            warnings.append(f"{name}: box 6 is {_format_money(values['6'])}; the Medicare rates "
                            f"give {_format_money(expected_6)}.")
        for box in _W2_BOXES:
            totals[box] += values[box]
        forms[name] = {**{box: _format_money(values[box]) for box in _W2_BOXES},
                       "additional_medicare_wages": _format_money(additional),
                       "source_ids": tuple(sorted({item.strip() for item in sources}))}
    w3 = {"c": len(forms), "b_kind_of_payer": kind_of_payer,
          **{box: _format_money(totals[box]) for box in _W2_BOXES}}
    reconciliation = None
    if employer_returns:
        reconciliation = _reconcile_w3(totals, employer_returns, kind_of_payer)
    payload = {"form": rules["form"], "revision": rules["revision"], "tax_year": 2026,
               "source_id": rules["source_id"], "forms_w2": forms, "form_w3": w3,
               "warnings": tuple(warnings), "reconciliation": reconciliation,
               "source_ids": tuple(sorted({item for form in forms.values() for item in form["source_ids"]})),
               "complete_form": False,
               "remaining_required_review": (
                   "Employer and employee names, addresses, EIN and SSNs", "Box 12 codes and box 13 checkboxes",
                   "State and local boxes 15 to 20", "Explain any return reconciliation differences",
                   "File with the SSA by the due date and give employees their copies")}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload["forms_w2"] = MappingProxyType({key: MappingProxyType(value) for key, value in forms.items()})
    payload["form_w3"] = MappingProxyType(w3)
    if reconciliation is not None:
        payload["reconciliation"] = MappingProxyType({
            key: MappingProxyType(value) if isinstance(value, dict) else value
            for key, value in reconciliation.items()})
    return MappingProxyType(payload)


def _prepared_sha_matches(form):
    def plain(value):
        if isinstance(value, Mapping):
            return {key: plain(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [plain(item) for item in value]
        return value
    try:
        body = {key: plain(value) for key, value in form.items() if key != "sha256"}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (AttributeError, TypeError, ValueError):
        return False
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest() == form.get("sha256")


def prepare_forms_w2c_w3c_2026(previous, corrections, *, explanation_source_ids,
                               administrative_error=False, rules=FORMS_W2_W3_2026):
    """Work out 2026 Forms W-2c and their Form W-3c, never filed forms.

    previous is the prepared 2026 Forms W-2/W-3, or an earlier W-2c/W-3c
    prepared from them. Each correction names an employee and the boxes 1 to
    7 that change, with sources. The 2026 W-2/W-3 instructions are followed:
    a W-2c shows only the boxes that change, "previously reported" is what the
    last form showed, box 2 (and Additional Medicare Tax in box 6) change only
    for an administrative error, decreases need an explanation, and the
    W-3c totals each box and column of the W-2cs sent. The corrected forms are
    checked against the same limits as an original W-2.
    """
    if not isinstance(previous, Mapping) or previous.get("revision") != "2026" or \
            previous.get("tax_year") != 2026 or previous.get("complete_form") is not False:
        raise PayrollError("Corrections need the prepared 2026 Forms W-2/W-3 or W-2c/W-3c.")
    if previous.get("form") == "W-2/W-3":
        current, kind_of_payer = previous.get("forms_w2"), (previous.get("form_w3") or {}).get(
            "b_kind_of_payer")
    elif previous.get("form") == "W-2c/W-3c":
        current, kind_of_payer = previous.get("corrected_forms_w2"), previous.get("kind_of_payer")
    else:
        raise PayrollError("Corrections need the prepared 2026 Forms W-2/W-3 or W-2c/W-3c.")
    if not isinstance(current, Mapping) or not current or not _prepared_sha_matches(previous):
        raise PayrollError("The earlier forms were changed after they were prepared.")
    if not isinstance(corrections, Mapping) or not corrections:
        raise PayrollError("At least one employee's correction is required.")
    if (not isinstance(explanation_source_ids, (tuple, list)) or not explanation_source_ids or
            any(not isinstance(item, str) or not item.strip() for item in explanation_source_ids)):
        raise PayrollError("Corrections need the source that shows the error.")
    if not isinstance(administrative_error, bool):
        raise PayrollError("Administrative error must be true or false.")
    updated = {}
    for employee_id, change in corrections.items():
        if not isinstance(employee_id, str) or employee_id.strip() not in current:
            raise PayrollError("A correction names an employee with no earlier Form W-2.")
        name = employee_id.strip()
        if name in updated:
            raise PayrollError("Employee IDs collide after normalization.")
        if (not isinstance(change, Mapping) or "source_ids" not in change or
                not set(change) - {"source_ids"} or not set(change) <= set(_W2_BOXES) | {"source_ids"}):
            raise PayrollError(f"{name}: a correction gives source IDs and at least one of boxes 1 to 7.")
        sources = change["source_ids"]
        if not isinstance(sources, (tuple, list)) or not sources or any(
                not isinstance(item, str) or not item.strip() for item in sources):
            raise PayrollError(f"{name}: a correction needs source IDs.")
        earlier = current[name]
        boxes = {box: earlier[box] for box in _W2_BOXES}
        for box in set(change) - {"source_ids"}:
            amount = _money(change[box], f"{name} box {box}")
            if amount.quantize(Decimal("0.01")) != amount:
                raise PayrollError(f"{name}: box {box} must use cent precision.")
            boxes[box] = _format_money(amount)
        if "2" in change and boxes["2"] != earlier["2"] and not administrative_error:
            raise PayrollError("Box 2 changes on a Form W-2c only for an administrative error, "
                               "where the earlier form did not show what was actually withheld.")
        threshold = rules["additional_medicare_threshold"]
        if (Decimal(boxes["6"]) != Decimal(earlier["6"]) and Decimal(boxes["5"]) == Decimal(earlier["5"])
                and Decimal(boxes["5"]) > threshold and not administrative_error):
            raise PayrollError("Box 6 changes with no change to Medicare wages above "
                               f"{_format_money(threshold)} only to fix Additional Medicare Tax, which a "
                               "Form W-2c corrects only for an administrative error.")
        updated[name] = {**boxes, "source_ids": tuple(sorted(
            set(earlier["source_ids"]) | {item.strip() for item in sources}))}
    checked = prepare_forms_w2_w3_2026(updated, kind_of_payer=kind_of_payer, rules=rules)
    forms_w2c, columns = {}, {box: [Decimal("0"), Decimal("0")] for box in _W2_BOXES}
    for name in sorted(updated):
        earlier, corrected = current[name], checked["forms_w2"][name]
        changed = {box: MappingProxyType({"previously_reported": earlier[box],
                                          "correct_information": corrected[box]})
                   for box in _W2_BOXES if Decimal(earlier[box]) != Decimal(corrected[box])}
        if not changed:
            raise PayrollError(f"{name}: the correction matches the earlier form; there is nothing to correct.")
        for box, pair in changed.items():
            columns[box][0] += Decimal(pair["previously_reported"])
            columns[box][1] += Decimal(pair["correct_information"])
        forms_w2c[name] = {"boxes": {box: dict(pair) for box, pair in changed.items()},
                           "source_ids": corrected["source_ids"]}
    corrected_forms = {key: dict(value) for key, value in current.items()}
    for name in updated:
        corrected_forms[name] = dict(checked["forms_w2"][name])
    corrected_totals = {box: _format_money(sum((Decimal(form[box]) for form in corrected_forms.values()),
                                              Decimal("0"))) for box in _W2_BOXES}
    w3c = {"d": len(forms_w2c), "c_kind_of_payer": kind_of_payer,
           **{box: {"previously_reported": _format_money(pair[0]),
                    "correct_information": _format_money(pair[1])}
              for box, pair in columns.items() if any(box in form["boxes"] for form in forms_w2c.values())}}
    review = ["Employee names, SSNs and addresses on each Form W-2c",
              "File Form W-3c with the Forms W-2c, and give employees their copies"]
    if any(Decimal(pair["correct_information"]) < Decimal(pair["previously_reported"])
           for form in forms_w2c.values() for pair in form["boxes"].values()):
        review.append("Explain each decrease to amounts previously reported on Form W-3c")
    if any(box in form["boxes"] for form in forms_w2c.values() for box in ("3", "4", "5", "6", "7")):
        review.append("Social security or Medicare amounts changed: correct the Forms 941 or 944 "
                      "with Form 941-X or 944-X")
    sources = {item.strip() for item in explanation_source_ids} | {
        item for form in forms_w2c.values() for item in form["source_ids"]}
    payload = {"form": "W-2c/W-3c", "revision": "2026", "tax_year": 2026,
               "source_id": rules["source_id"], "kind_of_payer": kind_of_payer,
               "corrects_sha256": previous["sha256"], "forms_w2c": forms_w2c, "form_w3c": w3c,
               "corrected_forms_w2": corrected_forms, "corrected_w3_totals": corrected_totals,
               "warnings": tuple(checked["warnings"]), "source_ids": tuple(sorted(sources)),
               "administrative_error": administrative_error,
               "complete_form": False, "remaining_required_review": tuple(review)}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def freeze(value):
        if isinstance(value, dict):
            return MappingProxyType({key: freeze(item) for key, item in value.items()})
        return value
    return MappingProxyType({key: freeze(value) for key, value in payload.items()})


def _reconcile_w3(totals, employer_returns, kind_of_payer):
    if not isinstance(employer_returns, (tuple, list)):
        raise PayrollError("Employer returns must be a list of prepared Forms 941 or 944.")
    for item in employer_returns:
        _verify_form_sha(item, "An employer return")
        if item.get("tax_year") != 2026 or item.get("amended"):
            raise PayrollError("Reconcile with the original 2026 employer returns.")
    keys = {"941": ("3", "5a_wages", "5b_tips", "5c_wages", ("5a_tax", "5b_tax"), "5c_tax", "5d_tax",
                    ("7", "8", "9")),
            "944": ("2", "4a_wages", "4b_tips", "4c_wages", ("4a_tax", "4b_tax"), "4c_tax", "4d_tax",
                    ("6",))}
    if kind_of_payer == "941":
        quarters = sorted(item.get("quarter") for item in employer_returns
                          if item.get("form") == "941")
        if quarters != [1, 2, 3, 4] or len(employer_returns) != 4:
            raise PayrollError("Reconcile with all four 2026 quarterly Forms 941, once each.")
    elif len(employer_returns) != 1 or employer_returns[0].get("form") != "944":
        raise PayrollError("Reconcile with the one 2026 Form 944.")
    fit, ss_wages, ss_tips, medicare_wages, ss_tax_lines, medicare_tax, additional_tax, adjustment_lines = \
        keys[kind_of_payer]

    def total(line):
        return sum((Decimal(item["lines"][line]) for item in employer_returns), Decimal("0"))
    returns = {"2": total(fit), "3": total(ss_wages), "5": total(medicare_wages), "7": total(ss_tips),
               "social_security_tax": sum((total(line) for line in ss_tax_lines), Decimal("0")),
               "medicare_tax": total(medicare_tax), "additional_medicare_tax": total(additional_tax),
               "current_year_adjustments": sum((total(line) for line in adjustment_lines), Decimal("0"))}
    differences = {box: returns[box] - totals[box] for box in ("2", "3", "5", "7")}
    # The return carries both halves of social security and Medicare tax; the W-2s carry the
    # employee half, plus all of any Additional Medicare Tax.
    differences["social_security_tax"] = returns["social_security_tax"] - 2 * totals["4"]
    differences["medicare_tax"] = (returns["medicare_tax"] + returns["additional_medicare_tax"]) - (
        2 * totals["6"] - returns["additional_medicare_tax"])
    # The instructions compare the returns' taxes including current-year adjustments
    # (fractions of cents, sick pay, uncollected tip and group-term life tax) with about
    # twice boxes 4 and 6.
    differences["total_tax_with_adjustments"] = (
        returns["social_security_tax"] + returns["medicare_tax"] + returns["additional_medicare_tax"] +
        returns["current_year_adjustments"]) - (2 * totals["4"] + 2 * totals["6"] -
                                                returns["additional_medicare_tax"])
    exact = all(not differences[box] for box in ("2", "3", "5", "7"))
    # Anything still more than a dollar apart needs a reason the employer can explain.
    taxes_close = abs(differences["total_tax_with_adjustments"]) <= Decimal("1.00")
    return {"returns": {key: _format_money(value) for key, value in returns.items()},
            "differences": {key: _format_money(value) for key, value in differences.items()},
            "reconciled": exact and taxes_close,
            "return_sha256": tuple(item["sha256"] for item in employer_returns)}

def _line_items(values, label):
    normalized = {}
    for name, value in values.items():
        if not isinstance(name, str) or not name.strip():
            raise PayrollError(f"{label} names must be nonempty strings.")
        key = name.strip()
        if key in normalized:
            raise PayrollError(f"{label} names collide after normalization.")
        normalized[key] = _money(value, f"{label} {key}")
    return normalized


@dataclass(frozen=True)
class PayrollTaxRule:
    kind: str
    jurisdiction: str
    version: str
    rate_percent: str
    effective_on: date
    source_id: str


@dataclass(frozen=True)
class PayrollTaxResult:
    kind: str
    jurisdiction: str
    version: str
    base: str
    rate_percent: str
    amount: str
    source_id: str


class OvertimeRuleBook:
    """Sourced overtime thresholds and multipliers, effective by pay date."""

    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLitePayrollRuleStore):
            raise PayrollError("Overtime rules require a supported durable store.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Overtime rule book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._rules = {}
        self._sources = set()
        if store is not None:
            loaded = store.load(self._book_id)
            if loaded is None:
                if not create:
                    raise PayrollError("Overtime rule book was not found.")
                self._revision = self._save()
            else:
                self._revision, payload = loaded
                try:
                    if not isinstance(payload, dict) or set(payload) != {"rules"}:
                        raise ValueError
                    for row in payload["rules"]:
                        if not isinstance(row, list) or len(row) != 6:
                            raise ValueError
                        self._insert(*row, persist=False)
                except (TypeError, ValueError, IndexError, PayrollError) as error:
                    raise PayrollError("Stored overtime rules failed semantic validation.") from error

    def _save(self):
        if self._store is not None:
            return self._store.save(self._book_id, self._revision,
                                    {"rules": [[rule.jurisdiction, rule.version,
                                        rule.period_hours, rule.multiplier,
                                        rule.effective_on.isoformat(), rule.source_id]
                                        for rule in self.rules]})
        return self._revision

    @property
    def rules(self):
        return tuple(self._rules[key] for key in sorted(self._rules))

    def _insert(self, jurisdiction, version, period_hours, multiplier,
                effective_on, source_id, *, persist=True):
        if not all(isinstance(value, str) and value.strip()
                   for value in (jurisdiction, version, source_id)):
            raise PayrollError("Overtime jurisdiction, version, and source are required.")
        if isinstance(effective_on, str):
            effective_on = date.fromisoformat(effective_on)
        if not isinstance(effective_on, date):
            raise PayrollError("Overtime effective date is required.")
        try:
            hours = Decimal(period_hours)
            factor = Decimal(multiplier)
        except (TypeError, InvalidOperation) as error:
            raise PayrollError("Overtime threshold and multiplier must be exact decimals.") from error
        if (not hours.is_finite() or hours <= 0 or not factor.is_finite() or factor < 1):
            raise PayrollError("Overtime threshold must be positive and multiplier at least one.")
        key = (jurisdiction.strip(), version.strip())
        source = source_id.strip()
        if key in self._rules or source in self._sources:
            raise PayrollError("Overtime rule version or source was already recorded.")
        if any(rule.jurisdiction == key[0] and rule.effective_on == effective_on
               for rule in self._rules.values()):
            raise PayrollError("Overtime rule effective dates must be unique.")
        rule = OvertimeRule(key[0], key[1], format(hours, "f"), format(factor, "f"),
                            effective_on, source)
        self._rules[key] = rule
        self._sources.add(source)
        if persist:
            try:
                self._revision = self._save()
            except Exception:
                del self._rules[key]
                self._sources.remove(source)
                raise
        return rule

    def register(self, *, jurisdiction, version, period_hours, multiplier,
                 effective_on, source_id):
        return self._insert(jurisdiction, version, period_hours, multiplier,
                            effective_on, source_id)

    def resolve(self, *, jurisdiction, on):
        if not isinstance(jurisdiction, str) or not jurisdiction.strip() or not isinstance(on, date):
            raise PayrollError("Overtime jurisdiction and pay date are required.")
        matches = [rule for rule in self._rules.values()
                   if rule.jurisdiction == jurisdiction.strip() and rule.effective_on <= on]
        if not matches:
            raise PayrollError("No evidenced overtime rule is effective for this pay date.")
        return max(matches, key=lambda rule: rule.effective_on)


class PayrollTaxRuleBook:
    """Explicit sourced payroll rates; no jurisdiction defaults are assumed."""

    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLitePayrollRuleStore):
            raise PayrollError("Payroll tax rules require a supported durable store.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Payroll tax rule book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._rules = {}
        self._sources = set()
        if store is not None:
            loaded = store.load(self._book_id)
            if loaded is None:
                if not create:
                    raise PayrollError("Payroll tax rule book was not found.")
                self._revision = self._save()
            else:
                self._revision, payload = loaded
                try:
                    if not isinstance(payload, dict) or set(payload) != {"rules"}:
                        raise ValueError
                    for row in payload["rules"]:
                        if not isinstance(row, list) or len(row) != 6:
                            raise ValueError
                        self._insert(*row, persist=False)
                except (TypeError, ValueError, IndexError, PayrollError) as error:
                    raise PayrollError("Stored payroll tax rules failed semantic validation.") from error

    def _save(self):
        if self._store is not None:
            return self._store.save(self._book_id, self._revision,
                                    {"rules": [[rule.kind, rule.jurisdiction,
                                        rule.version, rule.rate_percent,
                                        rule.effective_on.isoformat(), rule.source_id]
                                        for rule in self.rules]})
        return self._revision

    @property
    def rules(self):
        return tuple(self._rules[key] for key in sorted(self._rules))

    def _insert(self, kind, jurisdiction, version, rate_percent, effective_on, source_id,
                *, persist=True):
        values = (kind, jurisdiction, version, source_id)
        if not all(isinstance(value, str) and value.strip() for value in values):
            raise PayrollError("Tax kind, jurisdiction, version, and source ID are required.")
        rate = _money(rate_percent, "Payroll tax rate")
        if rate > 100:
            raise PayrollError("Payroll tax rate cannot exceed 100 percent.")
        if isinstance(effective_on, str):
            effective_on = date.fromisoformat(effective_on)
        if not isinstance(effective_on, date):
            raise PayrollError("Payroll tax effective date is required.")
        key = (kind.strip(), jurisdiction.strip(), version.strip())
        if key in self._rules:
            raise PayrollError("Payroll tax rule version already exists.")
        if any(rule.kind == key[0] and rule.jurisdiction == key[1]
               and rule.effective_on == effective_on for rule in self._rules.values()):
            raise PayrollError("Payroll tax effective dates must be unique.")
        source = source_id.strip()
        if source in self._sources:
            raise PayrollError("Payroll tax source ID was already recorded.")
        rule = PayrollTaxRule(*key, format(rate, "f"), effective_on, source)
        self._rules[key] = rule
        self._sources.add(source)
        if persist:
            try:
                self._revision = self._save()
            except Exception:
                del self._rules[key]
                self._sources.remove(source)
                raise
        return rule

    def register(self, *, kind, jurisdiction, version, rate_percent, effective_on, source_id):
        return self._insert(kind, jurisdiction, version, rate_percent,
                            effective_on, source_id)

    def calculate(self, *, kind, jurisdiction, base, on):
        if not all(isinstance(value, str) and value.strip() for value in (kind, jurisdiction)):
            raise PayrollError("Tax kind and jurisdiction are required.")
        if not isinstance(on, date):
            raise PayrollError("Payroll tax date is required.")
        amount_base = _money(base, "Payroll tax base")
        matches = [rule for rule in self._rules.values()
                   if rule.kind == kind.strip() and rule.jurisdiction == jurisdiction.strip()
                   and rule.effective_on <= on]
        if not matches:
            raise PayrollError("No evidenced payroll tax rule is effective for this date.")
        rule = max(matches, key=lambda item: (item.effective_on, item.version))
        amount = (amount_base * Decimal(rule.rate_percent) / Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        return PayrollTaxResult(rule.kind, rule.jurisdiction, rule.version,
                                format(amount_base, "f"), rule.rate_percent,
                                format(amount, "f"), rule.source_id)


@dataclass(frozen=True)
class TaxableWageBaseRule:
    jurisdiction: str
    version: str
    annual_wage_cap: object
    excluded_earnings: tuple
    excluded_deductions: tuple
    effective_on: date
    source_id: str


class TaxableWageBaseRuleBook:
    """Sourced annual taxable-wage caps and wage exclusions by jurisdiction.

    A rule says which earning and deduction labels are not taxable wages for
    a jurisdiction (for example a cafeteria-plan premium) and the most wages
    per employee per calendar year that count (None when the source sets no
    cap). Nothing is assumed: a jurisdiction without a rule fails closed.
    """

    def __init__(self, *, store=None, book_id="wage-bases", create=False):
        if store is not None and not isinstance(store, SQLitePayrollRuleStore):
            raise PayrollError("Taxable wage base rules require a supported durable store.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Taxable wage base rule book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._rules, self._sources = {}, set()
        if store is not None:
            loaded = store.load(self._book_id)
            if loaded is None:
                if not create:
                    raise PayrollError("Taxable wage base rule book was not found.")
                self._revision = self._save()
            else:
                self._revision, payload = loaded
                try:
                    if not isinstance(payload, dict) or set(payload) != {"wage_base_rules"}:
                        raise ValueError
                    for row in payload["wage_base_rules"]:
                        if not isinstance(row, dict):
                            raise ValueError
                        self._insert(persist=False, **row)
                except (TypeError, ValueError, PayrollError) as error:
                    raise PayrollError("Stored taxable wage base rules failed semantic validation.") from error

    @classmethod
    def open(cls, store, book_id="wage-bases", *, create=False):
        return cls(store=store, book_id=book_id, create=create)

    def _save(self):
        if self._store is None:
            return self._revision
        return self._store.save(self._book_id, self._revision, {"wage_base_rules": [{
            "jurisdiction": rule.jurisdiction, "version": rule.version,
            "annual_wage_cap": rule.annual_wage_cap,
            "excluded_earnings": list(rule.excluded_earnings),
            "excluded_deductions": list(rule.excluded_deductions),
            "effective_on": rule.effective_on.isoformat(), "source_id": rule.source_id}
            for rule in self.rules]})

    @property
    def rules(self):
        return tuple(self._rules[key] for key in sorted(self._rules))

    @staticmethod
    def _labels(values, label):
        if not isinstance(values, (tuple, list)) or any(
                not isinstance(value, str) or not value.strip() for value in values):
            raise PayrollError(f"{label} must be a list of payroll labels.")
        cleaned = tuple(sorted({value.strip() for value in values}))
        if len(cleaned) != len(values):
            raise PayrollError(f"{label} must not repeat a label.")
        return cleaned

    def _insert(self, *, jurisdiction, version, annual_wage_cap, effective_on, source_id,
                excluded_earnings=(), excluded_deductions=(), persist=True):
        if not all(isinstance(value, str) and value.strip()
                   for value in (jurisdiction, version, source_id)):
            raise PayrollError("Wage base jurisdiction, version, and source ID are required.")
        cap = None
        if annual_wage_cap is not None:
            cap = _money(annual_wage_cap, "Annual taxable wage cap")
            if cap <= 0 or cap.quantize(Decimal("0.01")) != cap:
                raise PayrollError("Annual taxable wage cap must be a positive cent amount.")
        if isinstance(effective_on, str):
            try:
                effective_on = date.fromisoformat(effective_on)
            except ValueError as error:
                raise PayrollError("Wage base effective date must use YYYY-MM-DD.") from error
        if type(effective_on) is not date:
            raise PayrollError("Wage base effective date is required.")
        earnings = self._labels(excluded_earnings, "Excluded earnings")
        deductions = self._labels(excluded_deductions, "Excluded deductions")
        key = (jurisdiction.strip(), version.strip())
        if key in self._rules:
            raise PayrollError("Wage base rule version already exists.")
        if any(rule.jurisdiction == key[0] and rule.effective_on == effective_on
               for rule in self._rules.values()):
            raise PayrollError("Wage base effective dates must be unique per jurisdiction.")
        source = source_id.strip()
        if source in self._sources:
            raise PayrollError("Wage base source ID was already recorded.")
        rule = TaxableWageBaseRule(key[0], key[1], None if cap is None else _format(cap),
                                   earnings, deductions, effective_on, source)
        self._rules[key] = rule
        self._sources.add(source)
        if persist:
            try:
                self._revision = self._save()
            except Exception:
                del self._rules[key]
                self._sources.discard(source)
                raise
        return rule

    def register(self, *, jurisdiction, version, annual_wage_cap, effective_on, source_id,
                 excluded_earnings=(), excluded_deductions=()):
        return self._insert(jurisdiction=jurisdiction, version=version,
                            annual_wage_cap=annual_wage_cap, effective_on=effective_on,
                            source_id=source_id, excluded_earnings=excluded_earnings,
                            excluded_deductions=excluded_deductions)

    def resolve(self, *, jurisdiction, on):
        matches = [rule for rule in self._rules.values()
                   if rule.jurisdiction == jurisdiction and rule.effective_on <= on]
        if not matches:
            raise PayrollError(f"No effective sourced taxable wage base rule for {jurisdiction}.")
        return max(matches, key=lambda rule: (rule.effective_on, rule.version))


def reconcile_taxable_wage_bases(run_book, wage_rules, *, period_start, period_end):
    """Recompute each run's capped taxable wages and compare them with the run.

    Year-to-date wages count from January 1 of the period's calendar year,
    per employee and jurisdiction, in pay-date order, using only approved runs
    and each approved correction in place of the run it replaces. Every run
    that records a jurisdiction is checked, including earlier runs in the year,
    because an earlier error moves every later cap. A run that leaves out a
    jurisdiction the same employee has elsewhere in the year is listed in
    missing_jurisdiction_entries and the result does not reconcile, since its
    wages would otherwise drop out of the year-to-date total unseen.
    """
    if not isinstance(run_book, PayrollRunBook) or not isinstance(wage_rules, TaxableWageBaseRuleBook):
        raise PayrollError("A payroll run book and sourced wage base rules are required.")
    if type(period_start) is not date or type(period_end) is not date or period_start > period_end:
        raise PayrollError("Wage base period must be a valid inclusive calendar-date range.")
    if period_start.year != period_end.year:
        raise PayrollError("Taxable wage caps are annual; the period must stay within one calendar year.")
    year_start = date(period_start.year, 1, 1)
    runs = run_book.runs
    by_id = {run.run_id: run for run in runs}
    undated = sorted(run.run_id for run in runs if run.pay_date is None)
    # A correction replaces its original only once it is approved and paid
    # within the checked span; until then the original's wages still count.
    # A draft correction of a run in the year is unfinished work and blocks
    # the check, as it does for the statutory summary.
    superseded, pending = set(), []
    for run in runs:
        original = by_id.get(run.corrects_run_id) if run.corrects_run_id is not None else None
        if original is None or original.pay_date is None or not (
                year_start <= original.pay_date <= period_end):
            continue
        if run.status != "approved":
            pending.append(run.run_id)
        elif run.pay_date is not None and run.pay_date <= period_end:
            superseded.add(original.run_id)
    in_year = [run for run in runs if run.pay_date is not None
               and year_start <= run.pay_date <= period_end]
    incomplete = sorted(run.run_id for run in in_year
                        if run.status != "approved" and run.run_id not in pending)
    blocked = sorted(set(incomplete + undated + pending))
    if blocked:
        raise PayrollError("Every payroll run and correction this year must be dated and approved "
                           f"before wage caps can be checked: {', '.join(blocked)}.")
    selected = sorted((run for run in in_year if run.run_id not in superseded),
                      key=lambda run: (run.pay_date, run.run_id))
    # Once an employee has wages recorded for a jurisdiction this year, every
    # later and earlier run for that employee must say what it recorded there,
    # because a missing entry silently moves the cap for every run after it.
    employee_jurisdictions = {}
    for run in selected:
        employee_jurisdictions.setdefault(run.employee_id, set()).update(run.jurisdictional_wages)
    missing = tuple(sorted(f"{run.run_id}:{jurisdiction}" for run in selected
                           for jurisdiction in employee_jurisdictions[run.employee_id]
                           if jurisdiction not in run.jurisdictional_wages))
    year_to_date, rows, used_rules = {}, [], {}
    for run in selected:
        for jurisdiction in sorted(run.jurisdictional_wages):
            rule = wage_rules.resolve(jurisdiction=jurisdiction, on=run.pay_date)
            used_rules[(rule.jurisdiction, rule.version)] = rule
            if rule.excluded_earnings and not run.earnings:
                raise PayrollError(f"Run {run.run_id} has no earnings breakdown, so the {jurisdiction} "
                                   "wage exclusions cannot be checked.")
            if rule.excluded_deductions and not run.deductions and run.gross != run.net:
                raise PayrollError(f"Run {run.run_id} has no deductions breakdown, so the {jurisdiction} "
                                   "wage exclusions cannot be checked.")
            gross = Decimal(run.gross)
            excluded = sum((Decimal(run.earnings.get(label, "0")) for label in rule.excluded_earnings),
                           Decimal("0"))
            excluded += sum((Decimal(run.deductions.get(label, "0"))
                             for label in rule.excluded_deductions), Decimal("0"))
            subject = max(gross - excluded, Decimal("0"))
            key = (run.employee_id, jurisdiction)
            before = year_to_date.get(key, Decimal("0"))
            expected = subject
            if rule.annual_wage_cap is not None:
                expected = min(subject, max(Decimal(rule.annual_wage_cap) - before, Decimal("0")))
            year_to_date[key] = before + expected
            recorded = Decimal(run.jurisdictional_wages[jurisdiction]["taxable_wages"])
            rows.append({"run_id": run.run_id, "employee_id": run.employee_id,
                         "pay_date": run.pay_date.isoformat(), "jurisdiction": jurisdiction,
                         "gross_wages": _format_money(gross), "excluded_wages": _format_money(excluded),
                         "subject_wages": _format_money(subject),
                         "year_to_date_before": _format_money(before),
                         "annual_wage_cap": rule.annual_wage_cap,
                         "expected_taxable_wages": _format_money(expected),
                         "recorded_taxable_wages": _format_money(recorded),
                         "matches": expected == recorded,
                         "in_period": period_start <= run.pay_date <= period_end,
                         "rule_version": rule.version, "rule_source_id": rule.source_id,
                         "wage_source_ids": tuple(run.jurisdictional_wages[jurisdiction]["source_ids"])})
    totals = {}
    for row in rows:
        if not row["in_period"]:
            continue
        entry = totals.setdefault(row["jurisdiction"], {
            "taxable_wages": Decimal("0"), "rule_source_ids": set(), "wage_source_ids": set()})
        entry["taxable_wages"] += Decimal(row["expected_taxable_wages"])
        entry["rule_source_ids"].add(row["rule_source_id"])
        entry["wage_source_ids"].update(row["wage_source_ids"])
    mismatches = tuple(row["run_id"] + ":" + row["jurisdiction"] for row in rows if not row["matches"])
    return MappingProxyType({
        "period_start": period_start.isoformat(), "period_end": period_end.isoformat(),
        "year_start": year_start.isoformat(),
        "runs": tuple(MappingProxyType(row) for row in rows),
        "jurisdictions": MappingProxyType({name: MappingProxyType({
            "taxable_wages": _format_money(entry["taxable_wages"]),
            "rule_source_ids": tuple(sorted(entry["rule_source_ids"])),
            "wage_source_ids": tuple(sorted(entry["wage_source_ids"]))})
            for name, entry in sorted(totals.items())}),
        "mismatched_runs": mismatches, "missing_jurisdiction_entries": missing,
        "reconciled": not mismatches and not missing,
    })


@dataclass(frozen=True)
class PayrollResult:
    employee_id: str
    pay_date: date
    gross: str
    earnings: MappingProxyType
    deductions: MappingProxyType
    employer_liabilities: MappingProxyType
    net: str
    rule_id: str
    tax_source_ids: MappingProxyType = MappingProxyType({})


@dataclass(frozen=True)
class PayrollRun:
    run_id: str
    employee_id: str
    gross: str
    net: str
    rule_id: str
    corrects_run_id: str | None = None
    source_id: str | None = None
    status: str = "draft"
    approved_by: str | None = None
    tax_source_ids: tuple = ()
    pay_date: date | None = None
    earnings: MappingProxyType = MappingProxyType({})
    deductions: MappingProxyType = MappingProxyType({})
    employer_liabilities: MappingProxyType = MappingProxyType({})
    jurisdictional_wages: MappingProxyType = MappingProxyType({})


@dataclass(frozen=True)
class PayrollPayment:
    run_id: str
    amount: str
    source_id: str


@dataclass(frozen=True)
class PayrollLiability:
    run_id: str
    kind: str
    amount: str
    source_id: str


@dataclass(frozen=True)
class PayrollFiling:
    filing_id: str
    form: str
    jurisdiction: str
    period_start: date
    period_end: date
    rule_id: str | None
    status: str
    reason: str | None = None
    source_id: str | None = None
    corrects_filing_id: str | None = None
    coverage_source_id: str | None = None


@dataclass(frozen=True)
class StatutoryCoverage:
    form: str
    jurisdiction: str
    version: str
    effective_on: date
    source_id: str


class StatutoryCoverageBook:
    """Evidence-backed form coverage; registration does not invent tax rules."""

    _FORMS = {"W-2", "W-3", "W-4", "W-9", "1099", "1096", "940", "941", "944"}

    def __init__(self):
        self._records = {}
        self._sources = set()

    @property
    def coverages(self):
        return tuple(self._records[key] for key in sorted(self._records))

    def register(self, *, form, jurisdiction, version, effective_on, source_id):
        values = (form, jurisdiction, version, source_id)
        if not all(isinstance(value, str) and value.strip() for value in values):
            raise PayrollError("Form, jurisdiction, version, and source ID are required.")
        if form.strip() not in self._FORMS:
            raise PayrollError("Unsupported payroll form.")
        if not isinstance(effective_on, date):
            raise PayrollError("Coverage effective date is required.")
        key = (form.strip(), jurisdiction.strip(), version.strip())
        if key in self._records:
            raise PayrollError("Statutory coverage version already exists.")
        if any(record.form == key[0] and record.jurisdiction == key[1]
               and record.effective_on == effective_on for record in self._records.values()):
            raise PayrollError("Statutory coverage effective dates must be unique.")
        source = source_id.strip()
        if source in self._sources:
            raise PayrollError("Statutory coverage source ID was already recorded.")
        record = StatutoryCoverage(*key, effective_on, source)
        self._records[key] = record
        self._sources.add(source)
        return record

    def resolve(self, *, form, jurisdiction, on):
        if not isinstance(form, str) or not isinstance(jurisdiction, str) or not isinstance(on, date):
            raise PayrollError("A form, jurisdiction, and calendar date are required.")
        key = (form.strip(), jurisdiction.strip())
        matches = [record for record in self._records.values()
                   if (record.form, record.jurisdiction) == key and record.effective_on <= on]
        if not matches:
            raise PayrollError("No evidenced statutory coverage is effective for this filing.")
        return max(matches, key=lambda record: (record.effective_on, record.version))


class PayrollFilingBook:
    _FORMS = {"W-2", "W-3", "W-4", "W-9", "1099", "1096", "940", "941", "944"}

    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLitePayrollFilingStore):
            raise PayrollError("Payroll filing history requires a supported durable store.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Payroll filing book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._filings = {}
        self._filing_keys = set()
        self._sources = set()
        if store is not None:
            storage_key = "filings:" + self._book_id
            loaded = store.load(storage_key)
            if loaded is None:
                if not create:
                    raise PayrollError("Payroll filing book was not found.")
                self._revision = self._save()
            else:
                self._revision, payload = loaded
                try:
                    if not isinstance(payload, dict) or set(payload) != {"filings"}:
                        raise ValueError
                    for row in payload["filings"]:
                        if not isinstance(row, list) or len(row) != 11:
                            raise ValueError
                        values = list(row)
                        values[3] = date.fromisoformat(values[3])
                        values[4] = date.fromisoformat(values[4])
                        filing = PayrollFiling(*values)
                        self._restore_filing(filing)
                except (TypeError, ValueError, IndexError, PayrollError) as error:
                    raise PayrollError("Stored payroll filing history failed semantic validation.") from error

    def _save(self):
        if self._store is not None:
            payload = {"filings": [[item.filing_id, item.form, item.jurisdiction,
                item.period_start.isoformat(), item.period_end.isoformat(), item.rule_id,
                item.status, item.reason, item.source_id, item.corrects_filing_id,
                item.coverage_source_id] for item in self._filings.values()]}
            return self._store.save("filings:" + self._book_id, self._revision, payload)
        return self._revision

    def _restore_filing(self, filing):
        identity = (filing.form, filing.jurisdiction,
                    filing.period_start, filing.period_end)
        if (not filing.filing_id or filing.filing_id in self._filings or
                filing.form not in self._FORMS or not filing.jurisdiction or
                type(filing.period_start) is not date or type(filing.period_end) is not date or
                filing.period_end < filing.period_start or
                filing.status not in {"prepared", "unavailable"}):
            raise ValueError("Filing identity or status is invalid.")
        if filing.status == "prepared":
            if (not filing.rule_id or not filing.coverage_source_id or filing.reason is not None):
                raise ValueError("Prepared filing is missing evidenced rule coverage.")
        elif (filing.rule_id is not None or filing.coverage_source_id is not None or
              not filing.reason):
            raise ValueError("Unavailable filing must retain its reason and omit rule coverage.")
        if filing.source_id is not None:
            if filing.source_id in self._sources:
                raise ValueError("Filing source ID is duplicated.")
            self._sources.add(filing.source_id)
        if filing.corrects_filing_id is not None:
            original = self._filings.get(filing.corrects_filing_id)
            if original is None or (original.form, original.jurisdiction,
                    original.period_start, original.period_end) != identity or any(
                    item.corrects_filing_id == original.filing_id
                    for item in self._filings.values()):
                raise ValueError("Filing correction lineage is invalid.")
        elif identity in self._filing_keys:
            raise ValueError("Duplicate original filing period.")
        self._filings[filing.filing_id] = filing
        self._filing_keys.add(identity)

    @property
    def filings(self):
        return tuple(self._filings[key] for key in sorted(self._filings))

    @classmethod
    def open(cls, store, book_id="default", *, create=False):
        return cls(store=store, book_id=book_id, create=create)

    def history(self, filing_id):
        if not isinstance(filing_id, str) or not filing_id.strip():
            raise PayrollError("Filing ID is required.")
        current = self._filings.get(filing_id.strip())
        if current is None:
            raise PayrollError("Filing was not found.")
        while current.corrects_filing_id is not None:
            current = self._filings[current.corrects_filing_id]
        chain = [current]
        while True:
            replacement = next((item for item in self._filings.values()
                                if item.corrects_filing_id == chain[-1].filing_id), None)
            if replacement is None:
                return tuple(chain)
            chain.append(replacement)

    def prepare(self, *, filing_id, form, jurisdiction, period_start, period_end,
                rule_id, supported, reason=None, source_id=None,
                corrects_filing_id=None, coverage_book=None):
        if supported is not True and supported is not False:
            raise PayrollError("Filing support status must be an explicit boolean.")
        if not all(isinstance(value, str) and value.strip()
                   for value in (filing_id, form, jurisdiction)):
            raise PayrollError("Filing ID, form, and jurisdiction are required.")
        if form.strip() not in self._FORMS:
            raise PayrollError("Unsupported payroll form.")
        if not isinstance(period_start, date) or not isinstance(period_end, date) or period_end < period_start:
            raise PayrollError("A valid filing period is required.")
        filing_key = filing_id.strip()
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if source_id is not None and (not isinstance(source_id, str) or not source_key):
            raise PayrollError("Payroll filing source ID must be nonempty when supplied.")
        correction_key = (corrects_filing_id.strip()
                          if isinstance(corrects_filing_id, str)
                          else corrects_filing_id)
        if corrects_filing_id is not None and (
                not isinstance(corrects_filing_id, str) or not correction_key):
            raise PayrollError("Corrected filing ID must be nonempty when supplied.")
        if filing_key in self._filings:
            raise PayrollError("Filing ID already exists.")
        if source_key is not None and source_key in self._sources:
            raise PayrollError("Payroll filing source ID was already recorded.")
        filing_identity = (form.strip(), jurisdiction.strip(), period_start, period_end)
        if correction_key is not None:
            original = self._filings.get(correction_key)
            if original is None:
                raise PayrollError("Corrected filing was not found.")
            original_identity = (original.form, original.jurisdiction,
                                 original.period_start, original.period_end)
            if filing_identity != original_identity:
                raise PayrollError("A correction must retain the original filing period.")
            if any(item.corrects_filing_id == correction_key
                   for item in self._filings.values()):
                raise PayrollError("A correction already exists for this filing.")
        elif filing_identity in self._filing_keys:
            raise PayrollError("A filing already exists for this form, jurisdiction, and period.")
        coverage_source = None
        if supported:
            if not isinstance(rule_id, str) or not rule_id.strip():
                raise PayrollError("Supported filings require an effective rule ID.")
            if not isinstance(coverage_book, StatutoryCoverageBook):
                raise PayrollError("Supported filings require an evidence-backed statutory coverage book.")
            coverage = coverage_book.resolve(form=form.strip(), jurisdiction=jurisdiction.strip(),
                                              on=period_start)
            ending_coverage = coverage_book.resolve(form=form.strip(), jurisdiction=jurisdiction.strip(),
                                                    on=period_end)
            if coverage != ending_coverage:
                raise PayrollError("A statutory coverage change inside the filing period requires separate handling.")
            if rule_id.strip() != coverage.version:
                raise PayrollError("Filing rule ID does not match evidenced statutory coverage.")
            coverage_source = coverage.source_id
            status, filing_reason = "prepared", None
            effective_rule = rule_id.strip()
        else:
            if not isinstance(reason, str) or not reason.strip():
                raise PayrollError("Unavailable filings require a reason.")
            status, filing_reason = "unavailable", reason.strip()
            effective_rule = None
        filing = PayrollFiling(filing_key, form.strip(), jurisdiction.strip(),
                               period_start, period_end, effective_rule, status,
                               filing_reason, source_key, correction_key, coverage_source)
        self._filings[filing.filing_id] = filing
        self._filing_keys.add(filing_identity)
        if source_key is not None:
            self._sources.add(source_key)
        try:
            self._revision = self._save()
        except Exception:
            del self._filings[filing.filing_id]
            if corrects_filing_id is None:
                self._filing_keys.discard(filing_identity)
            if source_key is not None:
                self._sources.discard(source_key)
            raise
        return filing


class PayrollRunBook:
    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLitePayrollRunStore):
            raise PayrollError("Payroll runs require a supported durable store.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PayrollError("Payroll run book ID is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._runs = {}
        self._sources = set()
        self._source_ids = set()
        self._history = {}
        self._payments = {}
        self._payment_sources = set()
        self._payment_reversals = {}
        self._liabilities = {}
        self._liability_sources = set()
        self._liability_reversals = {}
        self._ledger_receipts = {}
        if store is not None:
            loaded = store.load(self._book_id)
            if loaded is None:
                if not create:
                    raise PayrollError("Payroll run book was not found.")
                self._save()
            else:
                self._revision, payload = loaded
                self._restore(payload)

    def _payload(self):
        return {
            "runs": {key: [run.run_id, run.employee_id, run.gross, run.net, run.rule_id,
                run.corrects_run_id, run.source_id, run.status, run.approved_by,
                list(run.tax_source_ids), run.pay_date.isoformat() if run.pay_date else None,
                dict(run.earnings), dict(run.deductions), dict(run.employer_liabilities),
                {jurisdiction: {"taxable_wages": value["taxable_wages"],
                                "source_ids": list(value["source_ids"])}
                 for jurisdiction, value in run.jurisdictional_wages.items()}]
                for key, run in self._runs.items()},
            "history": {key: [[run.run_id, run.employee_id, run.gross, run.net, run.rule_id,
                run.corrects_run_id, run.source_id, run.status, run.approved_by,
                list(run.tax_source_ids), run.pay_date.isoformat() if run.pay_date else None,
                dict(run.earnings), dict(run.deductions), dict(run.employer_liabilities),
                {jurisdiction: {"taxable_wages": value["taxable_wages"],
                                "source_ids": list(value["source_ids"])}
                 for jurisdiction, value in run.jurisdictional_wages.items()}]
                for run in values] for key, values in self._history.items()},
            "payments": {key: [value.run_id, value.amount, value.source_id]
                         for key, value in self._payments.items()},
            "payment_reversals": self._payment_reversals,
            "liabilities": {f"{key[0]}\u0000{key[1]}":
                [value.run_id, value.kind, value.amount, value.source_id]
                for key, value in self._liabilities.items()},
            "liability_reversals": {f"{key[0]}\u0000{key[1]}": value
                                    for key, value in self._liability_reversals.items()},
            "sources": sorted(self._sources), "source_ids": sorted(self._source_ids),
            "payment_sources": sorted(self._payment_sources),
            "liability_sources": sorted(self._liability_sources),
            "ledger_receipts": self._ledger_receipts,
        }

    @staticmethod
    def _run_from(values):
        values = list(values)
        if len(values) == 14:
            values.append({})
        if len(values) != 15 or not isinstance(values[14], dict):
            raise ValueError
        values[9] = tuple(values[9])
        values[10] = date.fromisoformat(values[10]) if values[10] else None
        values[11:14] = [MappingProxyType(dict(item)) for item in values[11:14]]
        jurisdictional_wages = {}
        for jurisdiction, record in values[14].items():
            if (not isinstance(jurisdiction, str) or not jurisdiction.strip() or
                    not isinstance(record, dict) or set(record) != {"taxable_wages", "source_ids"} or
                    not isinstance(record["source_ids"], list)):
                raise ValueError
            amount = _money(record["taxable_wages"], "Jurisdiction taxable wages")
            source_ids = tuple(record["source_ids"])
            if (amount > Decimal(values[2]) or not source_ids or
                    len(source_ids) != len(set(source_ids)) or
                    source_ids != tuple(sorted(source_ids)) or
                    jurisdiction != jurisdiction.strip() or
                    any(not isinstance(source, str) or not source.strip() for source in source_ids)):
                raise ValueError
            jurisdictional_wages[jurisdiction] = MappingProxyType({
                "taxable_wages": _format(amount), "source_ids": tuple(source_ids)})
        values[14] = MappingProxyType(jurisdictional_wages)
        return PayrollRun(*values)

    def _restore(self, payload):
        expected = {"runs", "history", "payments", "payment_reversals", "liabilities",
                    "liability_reversals", "sources", "source_ids", "payment_sources",
                    "liability_sources", "ledger_receipts"}
        legacy_expected = expected - {"ledger_receipts"}
        try:
            if not isinstance(payload, dict) or frozenset(payload) not in {
                    frozenset(expected), frozenset(legacy_expected)}:
                raise ValueError
            runs = {key: self._run_from(value) for key, value in payload["runs"].items()}
            history = {key: tuple(self._run_from(item) for item in values)
                       for key, values in payload["history"].items()}
            payments = {key: PayrollPayment(*value) for key, value in payload["payments"].items()}
            liabilities = {tuple(key.split("\u0000", 1)): PayrollLiability(*value)
                           for key, value in payload["liabilities"].items()}
            payment_reversals = {key: dict(value)
                                 for key, value in payload["payment_reversals"].items()}
            liability_reversals = {tuple(key.split("\u0000", 1)): dict(value)
                                   for key, value in payload["liability_reversals"].items()}
            ledger_receipts = {key: dict(value)
                               for key, value in payload.get("ledger_receipts", {}).items()}
            if (any(key != run.run_id or key not in history or history[key][-1] != run
                    for key, run in runs.items()) or set(history) != set(runs) or
                    any(key != payment.run_id or key not in runs or
                        runs[key].status != "approved" or payment.amount != runs[key].net
                        for key, payment in payments.items()) or
                    any(key != (item.run_id, item.kind) or item.run_id not in runs
                        for key, item in liabilities.items()) or
                    set(payment_reversals) - set(payments) or
                    set(liability_reversals) - set(liabilities) or
                    set(ledger_receipts) - set(runs)):
                raise ValueError
            sources, source_ids = set(payload["sources"]), set(payload["source_ids"])
            payment_sources, liability_sources = (set(payload["payment_sources"]),
                                                    set(payload["liability_sources"]))
            wage_sources = [source for run in runs.values()
                            for entry in run.jurisdictional_wages.values()
                            for source in entry["source_ids"]]
            if (payment_sources != {p.source_id for p in payments.values()} or
                    liability_sources != {item.source_id for item in liabilities.values()} or
                    len(wage_sources) != len(set(wage_sources)) or
                    not (payment_sources | liability_sources | sources | set(wage_sources)) <= source_ids):
                raise ValueError
            self._runs, self._history, self._payments, self._liabilities = runs, history, payments, liabilities
            self._payment_reversals, self._liability_reversals = payment_reversals, liability_reversals
            self._ledger_receipts = ledger_receipts
            self._sources, self._source_ids = sources, source_ids
            self._payment_sources, self._liability_sources = payment_sources, liability_sources
            for run_id, value in ledger_receipts.items():
                self.record_ledger_receipt(run_id, value.get("command"),
                                           value.get("native_receipt"))
            for run_id, value in payment_reversals.items():
                self.reverse_payment(run_id, value.get("reversal_id"),
                                     value.get("source_id"),
                                     ledger_receipt=value.get("ledger_receipt"))
        except (TypeError, ValueError, KeyError, IndexError) as error:
            raise PayrollError("Stored payroll run records failed semantic validation.") from error

    def _save(self):
        if self._store is not None:
            try:
                self._revision = self._store.save(self._book_id, self._revision, self._payload())
            except Exception:
                loaded = self._store.load(self._book_id)
                if loaded is not None:
                    self._revision, payload = loaded
                    self._restore(payload)
                raise

    @classmethod
    def open(cls, store, book_id="default", *, create=False):
        return cls(store=store, book_id=book_id, create=create)

    @property
    def runs(self):
        return tuple(self._runs[key] for key in sorted(self._runs))

    @property
    def is_durable(self):
        return self._store is not None

    @property
    def book_id(self):
        return self._book_id

    @property
    def payments(self):
        return tuple(self._payments[key] for key in sorted(self._payments))

    @property
    def liabilities(self):
        return tuple(self._liabilities[key] for key in sorted(self._liabilities))

    @property
    def ledger_receipts(self):
        return tuple(MappingProxyType(deepcopy(self._ledger_receipts[key]))
                     for key in sorted(self._ledger_receipts))

    def record_ledger_receipt(self, run_id, command, native_receipt):
        """Bind a posted native journal receipt and its exact split payload to a paid run."""
        run_key = run_id.strip() if isinstance(run_id, str) else run_id
        run = self._runs.get(run_key)
        if run is None or run.status != "approved" or run_key not in self._payments:
            raise PayrollError("A paid, approved payroll run is required before binding its ledger receipt.")
        if run.pay_date is None or self._payments[run_key].amount != run.net:
            raise PayrollError("Payroll payment must match a dated run before receipt binding.")
        if not isinstance(command, Mapping) or set(command) != {
                "command_id", "company_id", "posted_on", "currency", "fraction",
                "description", "kind", "splits"}:
            raise PayrollError("Payroll ledger command payload is invalid.")
        expected_command_id = str(uuid5(NAMESPACE_URL,
                                        f"aera:payroll:{self._book_id}:{run_key}"))
        if (command["command_id"] != expected_command_id or
                command["company_id"] != self._book_id or
                command["posted_on"] != run.pay_date.isoformat() or
                command["currency"] != "USD" or command["fraction"] != 100 or
                command["kind"] != "journal" or
                command["description"] != f"Payroll run {run_key}"):
            raise PayrollError("Payroll ledger command does not match the saved run identity and date.")
        if not isinstance(command["splits"], list):
            raise PayrollError("Payroll ledger command splits are invalid.")
        split_values = []
        for split in command["splits"]:
            if not isinstance(split, dict) or set(split) != {"account_id", "value_minor", "memo"}:
                raise PayrollError("Payroll ledger command split is invalid.")
            if (not isinstance(split["account_id"], str) or not split["account_id"] or
                    type(split["value_minor"]) is not int or
                    not isinstance(split["memo"], str)):
                raise PayrollError("Payroll ledger command split fields are invalid.")
            split_values.append((split["value_minor"], split["memo"]))
        expected_splits = []
        memo = f"Payroll run {run_key}"
        for key, value in sorted(run.earnings.items()):
            expected_splits.append((int(_money(value, "Payroll earning") * 100),
                                    f"{memo} earnings: {key}"))
        for key, value in sorted(run.deductions.items()):
            expected_splits.append((-int(_money(value, "Payroll deduction") * 100),
                                    f"{memo} deduction: {key}"))
        for key, value in sorted(run.employer_liabilities.items()):
            cents = int(_money(value, "Employer payroll cost") * 100)
            expected_splits.extend(((cents, f"{memo} employer cost: {key}"),
                                    (-cents, f"{memo} employer liability: {key}")))
        expected_splits.append((-int(_money(run.net, "Net pay") * 100),
                                f"{memo} net pay"))
        if split_values != expected_splits or sum(value for value, _ in split_values) != 0:
            raise PayrollError("Payroll ledger splits do not exactly reconcile to the saved run.")
        request_hash = hashlib.sha256(json.dumps(
            dict(command), ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        if not isinstance(native_receipt, Mapping) or set(native_receipt) != {
                "command_id", "generation", "payload_hash", "native_transaction_id",
                "request_hash"}:
            raise PayrollError("Native payroll posting receipt fields are invalid.")
        try:
            transaction_id = str(UUID(native_receipt["native_transaction_id"]))
        except (TypeError, ValueError, AttributeError) as error:
            raise PayrollError("Native payroll transaction identity is invalid.") from error
        digest = native_receipt["payload_hash"]
        if (native_receipt["command_id"] != expected_command_id or
                type(native_receipt["generation"]) is not int or native_receipt["generation"] < 1 or
                native_receipt["request_hash"] != request_hash or
                not isinstance(digest, str) or len(digest) != 64 or
                any(character not in "0123456789abcdef" for character in digest) or
                not transaction_id.strip("0-") or
                native_receipt["native_transaction_id"] != transaction_id):
            raise PayrollError("Native payroll posting receipt failed validation.")
        entry = {"run_id": run_key, "command": deepcopy(dict(command)),
                 "native_receipt": deepcopy(dict(native_receipt))}
        existing = self._ledger_receipts.get(run_key)
        for key, amount in run.deductions.items():
            if Decimal(amount) > 0:
                liability = self._liabilities.get((run_key, f"employee withholding: {key}"))
                if liability is None or Decimal(liability.amount) != Decimal(amount):
                    raise PayrollError("Employee withholding liability must reconcile before receipt binding.")
        for key, amount in run.employer_liabilities.items():
            liability = self._liabilities.get((run_key, key))
            if liability is None or Decimal(liability.amount) != Decimal(amount):
                raise PayrollError("Employer liability must reconcile before receipt binding.")
        if existing is not None:
            if existing != entry:
                raise PayrollError("Payroll run already has a different native ledger receipt.")
            return MappingProxyType(deepcopy(existing))
        self._ledger_receipts[run_key] = entry
        try:
            self._save()
        except Exception:
            del self._ledger_receipts[run_key]
            raise
        return MappingProxyType(deepcopy(entry))

    @property
    def payment_reversals(self):
        return tuple(MappingProxyType(deepcopy(self._payment_reversals[key]))
                     for key in sorted(self._payment_reversals))

    @property
    def liability_reversals(self):
        return tuple(MappingProxyType(dict(self._liability_reversals[key]))
                     for key in sorted(self._liability_reversals))

    def record(self, run_id, employee_id, gross, net, rule_id, corrects_run_id=None,
               source_id=None, tax_source_ids=(), *, pay_date=None, earnings=None,
               deductions=None, employer_liabilities=None, jurisdictional_wages=None):
        if not all(isinstance(value, str) and value.strip() for value in (run_id, employee_id, rule_id)):
            raise PayrollError("Payroll run identifiers and rule ID are required.")
        run_key, employee_key, rule_key = run_id.strip(), employee_id.strip(), rule_id.strip()
        correction_key = corrects_run_id.strip() if isinstance(corrects_run_id, str) else corrects_run_id
        if corrects_run_id is not None and (
                not isinstance(corrects_run_id, str) or not correction_key):
            raise PayrollError("Corrected payroll run ID must be nonempty when supplied.")
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if source_id is not None and (not isinstance(source_id, str) or not source_key):
            raise PayrollError("Payroll source ID must be nonempty when supplied.")
        if not isinstance(tax_source_ids, (tuple, list)) or any(
                not isinstance(value, str) or not value.strip() for value in tax_source_ids):
            raise PayrollError("Payroll tax source IDs must be nonempty strings.")
        tax_sources = tuple(dict.fromkeys(value.strip() for value in tax_source_ids))
        if jurisdictional_wages is None:
            jurisdictional_wages = {}
        if not isinstance(jurisdictional_wages, Mapping):
            raise PayrollError("Jurisdictional wage bases must be supplied as a mapping.")
        normalized_jurisdictional_wages = {}
        for jurisdiction, values in jurisdictional_wages.items():
            if (not isinstance(jurisdiction, str) or not jurisdiction.strip() or
                    not isinstance(values, Mapping) or set(values) != {"taxable_wages", "source_ids"}):
                raise PayrollError("Each jurisdictional wage base needs taxable wages and source IDs.")
            jurisdiction_key = jurisdiction.strip()
            if jurisdiction_key in normalized_jurisdictional_wages:
                raise PayrollError("Jurisdictional wage names collide after normalization.")
            taxable = _money(values["taxable_wages"], f"{jurisdiction_key} taxable wages")
            sources = values["source_ids"]
            if (taxable > _money(gross, "Gross pay") or taxable.quantize(Decimal("0.01")) != taxable or
                    not isinstance(sources, (tuple, list)) or not sources or
                    any(not isinstance(value, str) or not value.strip() for value in sources)):
                raise PayrollError("Jurisdictional wage bases require cent amounts and wage source IDs.")
            normalized_sources = tuple(sorted(set(value.strip() for value in sources)))
            if len(normalized_sources) != len(sources):
                raise PayrollError("Jurisdictional wage source IDs collide after normalization.")
            normalized_jurisdictional_wages[jurisdiction_key] = MappingProxyType({
                "taxable_wages": _format(taxable),
                "source_ids": normalized_sources})
        if pay_date is not None and type(pay_date) is not date:
            raise PayrollError("Payroll run pay date must be a calendar date.")
        breakdowns = []
        for values, label in ((earnings, "Earning"), (deductions, "Deduction"),
                              (employer_liabilities, "Employer liability")):
            if values is None:
                breakdowns.append(None)
            elif not isinstance(values, dict):
                raise PayrollError(f"{label} breakdown must be a mapping.")
            else:
                breakdowns.append(_line_items(values, label))
        gross_value = _money(gross, "Gross pay")
        net_value = _money(net, "Net pay")
        if net_value > gross_value:
            raise PayrollError("Net pay cannot exceed gross pay.")
        earnings_values, deduction_values, liability_values = breakdowns
        if earnings_values is not None and earnings_values and sum(earnings_values.values(), Decimal("0")) != gross_value:
            raise PayrollError("Payroll run earning breakdown must equal gross pay.")
        if deduction_values is not None and sum(deduction_values.values(), Decimal("0")) != gross_value - net_value:
            raise PayrollError("Payroll run deductions must reconcile gross to net pay.")
        if run_key in self._runs:
            raise PayrollError("Payroll run ID already exists.")
        if source_key is not None and source_key in self._source_ids:
            raise PayrollError("Payroll source ID was already recorded.")
        if correction_key is not None:
            original = self._runs.get(correction_key)
            if original is None:
                raise PayrollError("Corrected payroll run was not found.")
            if original.employee_id != employee_key:
                raise PayrollError("Payroll corrections must retain the original employee.")
            if any(item.corrects_run_id == correction_key for item in self._runs.values()):
                raise PayrollError("A correction already exists for this payroll run.")
            if correction_key in self._payments and correction_key not in self._payment_reversals:
                raise PayrollError("Reverse the original payroll payment before recording a correction.")
            unreversed_liabilities = [key for key in self._liabilities
                                      if key[0] == correction_key and
                                      key not in self._liability_reversals]
            if unreversed_liabilities:
                raise PayrollError("Reverse original payroll liabilities before recording a correction.")
        run = PayrollRun(run_key, employee_key, _format(gross_value), _format(net_value), rule_key,
                         correction_key, source_key, "draft", None, tax_sources, pay_date,
                         MappingProxyType({key: _format(value) for key, value in (earnings_values or {}).items()}),
                         MappingProxyType({key: _format(value) for key, value in (deduction_values or {}).items()}),
                         MappingProxyType({key: _format(value) for key, value in (liability_values or {}).items()}),
                         MappingProxyType(normalized_jurisdictional_wages))
        wage_source_ids = {source for value in normalized_jurisdictional_wages.values()
                           for source in value["source_ids"]}
        if wage_source_ids & self._source_ids or (source_key is not None and
                                                  source_key in self._source_ids | wage_source_ids):
            raise PayrollError("Jurisdictional wage source ID was already recorded.")
        if source_key is not None:
            self._sources.add(source_key)
            self._source_ids.add(source_key)
        self._source_ids.update(wage_source_ids)
        self._sources.update(wage_source_ids)
        self._runs[run.run_id] = run
        self._history[run.run_id] = (run,)
        try:
            self._save()
        except Exception:
            if source_key is not None:
                self._sources.discard(source_key)
                self._source_ids.discard(source_key)
            self._source_ids.difference_update(wage_source_ids)
            self._sources.difference_update(wage_source_ids)
            self._runs.pop(run.run_id, None)
            self._history.pop(run.run_id, None)
            raise
        return run

    def get(self, run_id):
        key = run_id.strip() if isinstance(run_id, str) else run_id
        if not isinstance(key, str) or not key:
            raise PayrollError("Payroll run ID is required.")
        if key not in self._runs:
            raise PayrollError("Payroll run was not found.")
        return self._runs[key]

    def history(self, run_id):
        run = self.get(run_id)
        return tuple(self._history[run.run_id])

    def approve(self, run_id, approver_id):
        run = self.get(run_id)
        if not isinstance(approver_id, str) or not approver_id.strip():
            raise PayrollError("A payroll approver ID is required.")
        if run.status != "draft":
            raise PayrollError("Payroll run is already approved.")
        approved = PayrollRun(run.run_id, run.employee_id, run.gross, run.net,
                              run.rule_id, run.corrects_run_id, run.source_id,
                              "approved", approver_id.strip(), run.tax_source_ids,
                              run.pay_date, run.earnings, run.deductions, run.employer_liabilities,
                              run.jurisdictional_wages)
        self._runs[run.run_id] = approved
        self._history[run.run_id] = self._history[run.run_id] + (approved,)
        try:
            self._save()
        except Exception:
            self._runs[run.run_id] = run
            self._history[run.run_id] = self._history[run.run_id][:-1]
            raise
        return approved

    def record_payment(self, run_id, amount, source_id):
        run_key = run_id.strip() if isinstance(run_id, str) else run_id
        run = self.get(run_key)
        if run.status != "approved":
            raise PayrollError("Only approved payroll runs can be paid.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise PayrollError("A payroll payment source ID is required.")
        source_key = source_id.strip()
        payment_value = _money(amount, "Payroll payment")
        if payment_value != _money(run.net, "Net pay"):
            raise PayrollError("Payroll payment must equal the approved net pay.")
        existing = self._payments.get(run_key)
        if existing is not None:
            if existing.amount == _format(payment_value) and existing.source_id == source_key:
                return existing
            raise PayrollError("Payroll run payment was already recorded with different details.")
        if source_key in self._source_ids:
            raise PayrollError("Payroll payment source ID was already recorded.")
        payment = PayrollPayment(run_key, _format(payment_value), source_key)
        self._payments[run_key] = payment
        self._payment_sources.add(source_key)
        self._source_ids.add(source_key)
        self._save()
        return payment

    def record_payment_batch(self, payments):
        """Record payments for multiple approved payroll runs atomically."""
        if not isinstance(payments, (tuple, list)) or not payments:
            raise PayrollError("A nonempty payroll payment batch is required.")
        allowed = {"run_id", "amount", "source_id"}
        original_payments = dict(self._payments)
        original_payment_sources = set(self._payment_sources)
        original_source_ids = set(self._source_ids)
        try:
            recorded = []
            for values in payments:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise PayrollError("Payroll payment batch fields are invalid.")
                recorded.append(self.record_payment(values["run_id"], values["amount"],
                                                    values["source_id"]))
            self._save()
        except Exception:
            self._payments = original_payments
            self._payment_sources = original_payment_sources
            self._source_ids = original_source_ids
            if self._store is not None and self._revision > 0:
                loaded = self._store.load(self._book_id)
                self._revision = loaded[0]
            raise
        return tuple(recorded)

    def record_liability(self, run_id, kind, amount, source_id):
        run_key = run_id.strip() if isinstance(run_id, str) else run_id
        run = self.get(run_key)
        if run.status != "approved":
            raise PayrollError("Only approved payroll runs can record liabilities.")
        if not isinstance(kind, str) or not kind.strip():
            raise PayrollError("A payroll liability kind is required.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise PayrollError("A payroll liability source ID is required.")
        liability_key = (run_key, kind.strip())
        source_key = source_id.strip()
        liability_amount = _format(_money(amount, "Payroll liability"))
        existing = self._liabilities.get(liability_key)
        if existing is not None:
            if existing.amount == liability_amount and existing.source_id == source_key:
                return existing
            raise PayrollError("Payroll liability was already recorded with different details.")
        if source_key in self._source_ids:
            raise PayrollError("Payroll liability source ID was already recorded.")
        liability = PayrollLiability(run_key, kind.strip(),
                                     liability_amount, source_key)
        self._liabilities[liability_key] = liability
        self._liability_sources.add(source_key)
        self._source_ids.add(source_key)
        self._save()
        return liability

    def record_liability_batch(self, liabilities):
        """Record liabilities for multiple approved payroll runs atomically."""
        if not isinstance(liabilities, (tuple, list)) or not liabilities:
            raise PayrollError("A nonempty payroll liability batch is required.")
        allowed = {"run_id", "kind", "amount", "source_id"}
        original_liabilities = dict(self._liabilities)
        original_liability_sources = set(self._liability_sources)
        original_source_ids = set(self._source_ids)
        try:
            recorded = []
            for values in liabilities:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise PayrollError("Payroll liability batch fields are invalid.")
                recorded.append(self.record_liability(values["run_id"], values["kind"],
                                                      values["amount"], values["source_id"]))
            self._save()
        except Exception:
            self._liabilities = original_liabilities
            self._liability_sources = original_liability_sources
            self._source_ids = original_source_ids
            if self._store is not None and self._revision > 0:
                loaded = self._store.load(self._book_id)
                self._revision = loaded[0]
            raise
        return tuple(recorded)

    def reverse_payment(self, run_id, reversal_id, source_id, *, ledger_receipt=None):
        run_key = run_id.strip() if isinstance(run_id, str) else run_id
        reversal_key = reversal_id.strip() if isinstance(reversal_id, str) else reversal_id
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if run_key not in self._payments:
            raise PayrollError("Payroll payment was not found.")
        if not all(isinstance(value, str) and value.strip() for value in (reversal_key, source_key)):
            raise PayrollError("Payroll payment reversal IDs are required.")
        reversal_key, source_key = reversal_key.strip(), source_key.strip()
        run_receipt = self._ledger_receipts.get(run_key)
        if ledger_receipt is not None:
            if (run_receipt is None or not isinstance(ledger_receipt, Mapping) or
                    set(ledger_receipt) != {"command", "native_receipt"}):
                raise PayrollError("A validated original and reversal ledger receipt are required.")
            original_command = run_receipt["command"]
            reversal_command = ledger_receipt["command"]
            native_receipt = ledger_receipt["native_receipt"]
            try:
                original_transaction = run_receipt["native_receipt"]["native_transaction_id"]
                expected_reversal_id = str(uuid5(
                    NAMESPACE_URL, f"aera:payroll-reversal:{self._book_id}:{run_key}"))
                date.fromisoformat(reversal_command["posted_on"])
                original_date = date.fromisoformat(original_command["posted_on"])
                transaction_id = str(UUID(original_transaction))
                actual_transaction_id = str(UUID(native_receipt["native_transaction_id"]))
                expected_splits = Counter((split["account_id"], -split["value_minor"], split["memo"])
                                          for split in original_command["splits"])
                actual_splits = Counter((split["account_id"], split["value_minor"], split["memo"])
                                        for split in reversal_command["splits"])
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                raise PayrollError("Payroll reversal ledger receipt is invalid.") from error
            request_hash = hashlib.sha256(json.dumps(
                dict(reversal_command), ensure_ascii=False, sort_keys=True,
                separators=(",", ":")).encode("utf-8")).hexdigest()
            digest = native_receipt.get("payload_hash") if isinstance(native_receipt, Mapping) else None
            if (reversal_command.get("command_id") != expected_reversal_id or
                    reversal_command.get("company_id") != self._book_id or
                    reversal_command.get("currency") != "USD" or
                    reversal_command.get("fraction") != 100 or
                    reversal_command.get("kind") != "journal" or
                    reversal_command.get("description") !=
                    f"Reversal of {transaction_id}: {original_command['description']}" or
                    date.fromisoformat(reversal_command["posted_on"]) < original_date or
                    expected_splits != actual_splits or
                    sum(amount for _, amount, _ in actual_splits.elements()) != 0 or
                    native_receipt.get("command_id") != expected_reversal_id or
                    native_receipt.get("request_hash") != request_hash or
                    type(native_receipt.get("generation")) is not int or
                    native_receipt["generation"] < 1 or
                    not isinstance(digest, str) or len(digest) != 64 or
                    any(character not in "0123456789abcdef" for character in digest) or
                    transaction_id == actual_transaction_id):
                raise PayrollError("Payroll reversal journal does not exactly reverse its posted run.")
            ledger_entry = {"command": deepcopy(dict(reversal_command)),
                            "native_receipt": deepcopy(dict(native_receipt))}
        else:
            ledger_entry = None
        existing = self._payment_reversals.get(run_key)
        if existing is not None:
            if (existing["reversal_id"] != reversal_key or existing["source_id"] != source_key or
                    existing.get("ledger_receipt") != ledger_entry):
                raise PayrollError("Payroll payment was already reversed with different details.")
            return deepcopy(existing)
        if (reversal_key in {item["reversal_id"] for item in self._payment_reversals.values()}
                or source_key in self._source_ids):
            raise PayrollError("Payroll payment reversal identity was already recorded.")
        payment = self._payments[run_key]
        reversal = {"run_id": run_key, "payment_source_id": payment.source_id,
                    "amount": payment.amount, "reversal_id": reversal_key,
                    "source_id": source_key}
        if ledger_entry is not None:
            reversal["ledger_receipt"] = ledger_entry
        self._payment_reversals[run_key] = reversal
        self._source_ids.add(source_key)
        try:
            self._save()
        except Exception:
            del self._payment_reversals[run_key]
            self._source_ids.discard(source_key)
            if self._store is not None:
                loaded = self._store.load(self._book_id)
                if loaded is not None:
                    self._revision = loaded[0]
            raise
        return dict(reversal)

    def statutory_summary(self, period_start, period_end):
        """Aggregate approved, dated payroll runs and reconcile liability records."""
        if (type(period_start) is not date or type(period_end) is not date or
                period_start > period_end):
            raise PayrollError("Payroll summary period must be a valid inclusive calendar-date range.")
        undated = tuple(sorted(run.run_id for run in self._runs.values() if run.pay_date is None))
        superseded = {run.corrects_run_id for run in self._runs.values()
                      if run.corrects_run_id is not None}
        unapproved = tuple(sorted(run.run_id for run in self._runs.values()
                                  if run.status != "approved" and run.pay_date is not None
                                  and period_start <= run.pay_date <= period_end))
        pending_corrections = tuple(sorted(run.run_id for run in self._runs.values()
                                           if run.corrects_run_id is not None and run.status != "approved"
                                           and (self._runs[run.corrects_run_id].pay_date is None or
                                                period_start <= self._runs[run.corrects_run_id].pay_date <= period_end)))
        selected = [run for run in self._runs.values()
                    if run.status == "approved" and run.pay_date is not None
                    and period_start <= run.pay_date <= period_end
                    and run.run_id not in superseded]
        selected_ids = {run.run_id for run in selected}
        earnings, deductions, calculated_liabilities = {}, {}, {}
        expected_by_run, expected_withholdings_by_run = {}, {}
        sources = set()
        gross, net = Decimal("0"), Decimal("0")
        jurisdictional_wages = {}
        for run in selected:
            gross += Decimal(run.gross)
            net += Decimal(run.net)
            for values, target in ((run.earnings, earnings), (run.deductions, deductions),
                                   (run.employer_liabilities, calculated_liabilities)):
                for label, amount in values.items():
                    target[label] = target.get(label, Decimal("0")) + Decimal(amount)
            expected_by_run[run.run_id] = {kind: Decimal(amount)
                                           for kind, amount in run.employer_liabilities.items()}
            expected_withholdings_by_run[run.run_id] = {
                f"employee withholding: {kind}": Decimal(amount)
                for kind, amount in run.deductions.items() if Decimal(amount) > 0}
            if run.source_id:
                sources.add(run.source_id)
            sources.update(run.tax_source_ids)
            for jurisdiction, record in run.jurisdictional_wages.items():
                entry = jurisdictional_wages.setdefault(jurisdiction, {
                    "taxable_wages": Decimal("0"), "source_ids": set()})
                entry["taxable_wages"] += Decimal(record["taxable_wages"])
                entry["source_ids"].update(record["source_ids"])
                sources.update(record["source_ids"])
            if run.corrects_run_id is not None:
                original = self._runs[run.corrects_run_id]
                if original.source_id:
                    sources.add(original.source_id)
                payment_reversal = self._payment_reversals.get(original.run_id)
                if payment_reversal is not None:
                    sources.add(payment_reversal["source_id"])
                sources.update(reversal["source_id"] for key, reversal in self._liability_reversals.items()
                               if key[0] == original.run_id)
        for payment in self._payments.values():
            if payment.run_id in selected_ids:
                sources.add(payment.source_id)
        recorded_liabilities, recorded_withholdings = {}, {}
        actual_by_run = {run_id: {} for run_id in selected_ids}
        actual_withholdings_by_run = {run_id: {} for run_id in selected_ids}
        for (run_id, kind), liability in self._liabilities.items():
            if run_id not in selected_ids:
                continue
            if kind.startswith("employee withholding: "):
                recorded_withholdings[kind] = recorded_withholdings.get(kind, Decimal("0")) + Decimal(liability.amount)
                actual_withholdings_by_run[run_id][kind] = Decimal(liability.amount)
            else:
                recorded_liabilities[kind] = recorded_liabilities.get(kind, Decimal("0")) + Decimal(liability.amount)
                actual_by_run[run_id][kind] = Decimal(liability.amount)
            sources.add(liability.source_id)
        reconciled = all(expected_by_run[run_id] == actual_by_run[run_id]
                         for run_id in selected_ids)
        withholdings_reconciled = all(
            expected_withholdings_by_run[run_id] == actual_withholdings_by_run[run_id]
            for run_id in selected_ids)
        breakdown_complete = bool(selected) and all(
            sum((Decimal(value) for value in run.earnings.values()), Decimal("0")) == Decimal(run.gross)
            and sum((Decimal(value) for value in run.deductions.values()), Decimal("0")) ==
            Decimal(run.gross) - Decimal(run.net) for run in selected)
        return MappingProxyType({
            "period_start": period_start.isoformat(), "period_end": period_end.isoformat(),
            "run_count": len(selected), "employee_count": len({run.employee_id for run in selected}),
            "undated_run_ids": undated, "unapproved_run_ids": unapproved,
            "pending_correction_ids": pending_corrections,
            "source_coverage_complete": not undated and not unapproved and not pending_corrections,
            "breakdown_complete": breakdown_complete,
            "gross_wages": _format_money(gross), "net_pay": _format_money(net),
            "earnings": MappingProxyType({key: _format_money(value) for key, value in sorted(earnings.items())}),
            "employee_withholdings": MappingProxyType({key: _format_money(value) for key, value in sorted(deductions.items())}),
            "calculated_employer_liabilities": MappingProxyType({
                key: _format_money(value) for key, value in sorted(calculated_liabilities.items())}),
            "recorded_liabilities": MappingProxyType({
                key: _format_money(value) for key, value in sorted(recorded_liabilities.items())}),
            "liabilities_reconciled": reconciled, "source_ids": tuple(sorted(sources)),
            "recorded_employee_withholdings": MappingProxyType({
                key: _format_money(value) for key, value in sorted(recorded_withholdings.items())}),
            "employee_withholdings_reconciled": withholdings_reconciled,
            "jurisdictional_wages": MappingProxyType({key: MappingProxyType({
                "taxable_wages": _format_money(value["taxable_wages"]),
                "source_ids": tuple(sorted(value["source_ids"]))})
                for key, value in sorted(jurisdictional_wages.items())}),
        })

    def reverse_liability(self, run_id, kind, reversal_id, source_id):
        run_key = run_id.strip() if isinstance(run_id, str) else run_id
        kind_key = kind.strip() if isinstance(kind, str) else kind
        reversal_key = reversal_id.strip() if isinstance(reversal_id, str) else reversal_id
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        liability_key = (run_key, kind_key)
        if liability_key not in self._liabilities:
            raise PayrollError("Payroll liability was not found.")
        if not all(isinstance(value, str) and value.strip()
                   for value in (kind_key, reversal_key, source_key)):
            raise PayrollError("Payroll liability reversal IDs are required.")
        kind_key, reversal_key, source_key = (kind_key.strip(), reversal_key.strip(), source_key.strip())
        existing = self._liability_reversals.get(liability_key)
        if existing is not None:
            if (existing["reversal_id"] != reversal_key or existing["source_id"] != source_key):
                raise PayrollError("Payroll liability was already reversed with different details.")
            return dict(existing)
        if reversal_key in {item["reversal_id"] for item in self._liability_reversals.values()} or source_key in self._source_ids:
            raise PayrollError("Payroll liability reversal identity was already recorded.")
        liability = self._liabilities[liability_key]
        reversal = {"run_id": run_key, "kind": kind_key,
                    "liability_source_id": liability.source_id,
                    "amount": liability.amount, "reversal_id": reversal_key,
                    "source_id": source_key}
        self._liability_reversals[liability_key] = reversal
        self._source_ids.add(source_key)
        try:
            self._save()
        except Exception:
            del self._liability_reversals[liability_key]
            self._source_ids.discard(source_key)
            if self._store is not None:
                loaded = self._store.load(self._book_id)
                if loaded is not None:
                    self._revision = loaded[0]
            raise
        return dict(reversal)

    def corrections(self, run_id):
        original = self.get(run_id)
        return tuple(run for run in self.runs if run.corrects_run_id == original.run_id)

    def correct(self, original_run_id, run_id, gross, net, rule_id, *, tax_source_ids=None,
                pay_date=None, earnings=None, deductions=None, employer_liabilities=None,
                jurisdictional_wages=None):
        original = self.get(original_run_id)
        if tax_source_ids is None:
            if rule_id.strip() != original.rule_id:
                raise PayrollError("A changed payroll rule requires new tax source IDs.")
            tax_source_ids = original.tax_source_ids
        pay_date = original.pay_date if pay_date is None else pay_date
        amount_changed = (_money(gross, "Gross pay") != Decimal(original.gross) or
                          _money(net, "Net pay") != Decimal(original.net))
        has_breakdown = bool(original.earnings or original.deductions or original.employer_liabilities)
        if amount_changed and has_breakdown and any(value is None for value in
                (earnings, deductions, employer_liabilities)):
            raise PayrollError("Changed payroll corrections require fresh earning, deduction, and liability breakdowns.")
        if not amount_changed:
            earnings = dict(original.earnings) if earnings is None else earnings
            deductions = dict(original.deductions) if deductions is None else deductions
            employer_liabilities = (dict(original.employer_liabilities)
                                    if employer_liabilities is None else employer_liabilities)
        if jurisdictional_wages is None and not amount_changed:
            jurisdictional_wages = {key: {"taxable_wages": value["taxable_wages"],
                                          "source_ids": value["source_ids"]}
                                    for key, value in original.jurisdictional_wages.items()}
        if jurisdictional_wages is None and original.jurisdictional_wages:
            raise PayrollError("Changed payroll corrections require fresh jurisdictional wage bases and sources.")
        return self.record(run_id, original.employee_id, gross, net, rule_id,
                           original_run_id, tax_source_ids=tax_source_ids, pay_date=pay_date,
                           earnings=earnings, deductions=deductions,
                           employer_liabilities=employer_liabilities,
                           jurisdictional_wages=jurisdictional_wages)


class PayrollCalculator:
    def runs(self):
        return PayrollRunBook()

    def build_nacha_for_approved_runs(self, *, run_book, direct_deposit_book,
                                      run_ids, deposits, origin,
                                      ledger_reconciliation, created_on,
                                      effective_on, creation_time="0000",
                                      file_id_modifier="A", batch_number=1):
        """Export only selected, approved runs with matched native ledger receipts."""
        from .nacha import build_payroll_nacha_file
        if (not isinstance(run_book, PayrollRunBook) or not run_book.is_durable or
                not isinstance(direct_deposit_book, DirectDepositBook)):
            raise PayrollError("Durable payroll runs and consented direct-deposit records are required.")
        if not isinstance(run_ids, (tuple, list)) or not run_ids:
            raise PayrollError("At least one approved payroll run ID is required.")
        if (not isinstance(ledger_reconciliation, Mapping) or
                ledger_reconciliation.get("reconciled") is not True or
                ledger_reconciliation.get("company_id") != run_book.book_id):
            raise PayrollError("A reconciled ledger report for this payroll company is required.")
        try:
            period_start = date.fromisoformat(ledger_reconciliation["period_start"])
            period_end = date.fromisoformat(ledger_reconciliation["period_end"])
        except (KeyError, TypeError, ValueError) as error:
            raise PayrollError("Payroll ledger reconciliation must include valid period dates.") from error
        if period_end < period_start:
            raise PayrollError("Payroll ledger reconciliation period is invalid.")
        raw_transaction_ids = ledger_reconciliation.get("source_transaction_ids")
        if (not isinstance(raw_transaction_ids, (tuple, list)) or
                any(not isinstance(value, str) or not value for value in raw_transaction_ids) or
                len(raw_transaction_ids) != len(set(raw_transaction_ids))):
            raise PayrollError("Payroll ledger reconciliation transaction IDs are invalid.")
        reconciled_transaction_ids = set(raw_transaction_ids)
        selected_rows = {}
        for row in ledger_reconciliation.get("transactions", ()):
            if (isinstance(row, Mapping) and row.get("kind") == "payroll" and
                    row.get("selected_for_period") is True):
                selected_rows.setdefault(row.get("run_id"), []).append(row)
        expected = {}
        deposits_by_employee = {}
        for deposit in deposits if isinstance(deposits, (tuple, list)) else ():
            if not hasattr(deposit, "employee_id") or deposit.employee_id in deposits_by_employee:
                raise PayrollError("Each payroll employee must have one unique ACH destination.")
            deposits_by_employee[deposit.employee_id] = deposit
        pay_dates = set()
        for run_id in run_ids:
            run = run_book.get(run_id)
            if run.status != "approved":
                raise PayrollError("Only approved payroll runs can be exported for direct deposit.")
            if run_book.corrections(run.run_id):
                raise PayrollError("A superseded payroll run cannot be exported for direct deposit.")
            if run.pay_date is None or not period_start <= run.pay_date <= period_end:
                raise PayrollError("Payroll run pay date must fall in the reconciled ledger period.")
            rows = selected_rows.get(run.run_id, ())
            if (len(rows) != 1 or rows[0].get("matched") is not True or
                    not rows[0].get("transaction_id") or
                    rows[0]["transaction_id"] not in reconciled_transaction_ids):
                raise PayrollError("Each exported payroll run requires one matched native ledger transaction.")
            if run.employee_id in expected:
                raise PayrollError("An employee may have only one selected run in this ACH batch.")
            consent = direct_deposit_book.get(run.employee_id)
            if consent.status != "consented":
                raise PayrollError("Each employee must have an active direct-deposit consent record.")
            destination = deposits_by_employee.get(run.employee_id)
            if destination is None or destination.destination_id != consent.destination_token:
                raise PayrollError("ACH destination must match the employee's consented destination reference.")
            net_cents = Decimal(run.net) * Decimal("100")
            if net_cents != net_cents.to_integral_value() or net_cents <= 0:
                raise PayrollError("Approved net pay must convert to positive whole cents.")
            expected[run.employee_id] = int(net_cents)
            pay_dates.add(run.pay_date)
        if len(pay_dates) != 1:
            raise PayrollError("All payroll runs in an ACH batch must share one pay date.")
        return build_payroll_nacha_file(
            origin, deposits, created_on=created_on, effective_on=effective_on,
            creation_time=creation_time, file_id_modifier=file_id_modifier,
            batch_number=batch_number, expected_net_pay_by_employee=expected)

    def record_calculation(self, run_book, run_id, result, *, source_id=None,
                           jurisdictional_wages=None):
        if not isinstance(run_book, PayrollRunBook) or not isinstance(result, PayrollResult):
            raise PayrollError("A payroll run book and payroll result are required.")
        return run_book.record(run_id, result.employee_id, result.gross, result.net,
                               result.rule_id, source_id=source_id,
                               tax_source_ids=tuple(result.tax_source_ids.values()),
                               pay_date=result.pay_date, earnings=dict(result.earnings),
                               deductions=dict(result.deductions),
                               employer_liabilities=dict(result.employer_liabilities),
                               jurisdictional_wages=jurisdictional_wages)

    def calculate_with_tax_rules(self, *, employee_id, pay_date, gross, rule_id,
                                 tax_rules, withholding=(), employer=(), earnings=None,
                                 federal_income_tax=None, state_income_tax=()):
        """Calculate a run from explicit sourced withholding/liability rules.

        federal_income_tax, when given, is a mapping with label, w4 (a
        FormW4), pay_frequency and taxable_wages; the amount comes from the
        Pub. 15-T percentage method and its source is kept with the run.
        state_income_tax is a sequence of mappings with label, table (a
        StateWithholdingTable), certificate, pay_frequency and taxable_wages;
        each amount and its table's source are kept with the run.
        """
        if not isinstance(tax_rules, PayrollTaxRuleBook):
            raise PayrollError("An evidence-backed payroll tax rule book is required.")
        if not isinstance(withholding, (tuple, list)) or not isinstance(employer, (tuple, list)):
            raise PayrollError("Payroll tax rule selections must be sequences.")
        deductions = {}
        liabilities = {}
        source_ids = {}
        for target, selections in ((deductions, withholding), (liabilities, employer)):
            for selection in selections:
                if not isinstance(selection, (tuple, list)) or len(selection) != 3:
                    raise PayrollError("Each payroll tax selection requires label, kind, and jurisdiction.")
                label, kind, jurisdiction = selection
                if not isinstance(label, str) or not label.strip():
                    raise PayrollError("Payroll tax selection labels are required.")
                if label.strip() in target:
                    raise PayrollError("Payroll tax selection labels must be unique.")
                result = tax_rules.calculate(kind=kind, jurisdiction=jurisdiction,
                                             base=gross, on=pay_date)
                target[label.strip()] = result.amount
                source_ids[label.strip()] = result.source_id
        if federal_income_tax is not None:
            from .federal_withholding import WithholdingError, federal_income_tax_withholding
            if (not isinstance(federal_income_tax, Mapping) or
                    set(federal_income_tax) != {"label", "w4", "pay_frequency", "taxable_wages"}):
                raise PayrollError("Federal income tax needs a label, Form W-4, pay frequency and taxable wages.")
            label = federal_income_tax["label"]
            if (not isinstance(label, str) or not label.strip() or label.strip() in deductions
                    or label.strip() in liabilities):
                raise PayrollError("Federal income tax needs its own unique deduction label.")
            taxable = _money(federal_income_tax["taxable_wages"], "Federal taxable wages")
            if taxable > _money(gross, "Gross pay"):
                raise PayrollError("Federal taxable wages cannot exceed gross pay.")
            try:
                withheld = federal_income_tax_withholding(
                    taxable_wages=_format(taxable), pay_frequency=federal_income_tax["pay_frequency"],
                    w4=federal_income_tax["w4"], pay_date=pay_date)
            except WithholdingError as error:
                raise PayrollError(str(error)) from error
            deductions[label.strip()] = withheld["withholding"]
            source_ids[label.strip()] = withheld["source_id"]
        if not isinstance(state_income_tax, (tuple, list)):
            raise PayrollError("State income tax must be a sequence of state selections.")
        if state_income_tax:
            from .state_withholding import StateWithholdingError, state_income_tax_withholding
        seen_states = set()
        for selection in state_income_tax:
            if (not isinstance(selection, Mapping) or set(selection) !=
                    {"label", "table", "certificate", "pay_frequency", "taxable_wages"}):
                raise PayrollError("State income tax needs a label, table, certificate, "
                                   "pay frequency and taxable wages.")
            label = selection["label"]
            if (not isinstance(label, str) or not label.strip() or label.strip() in deductions
                    or label.strip() in liabilities):
                raise PayrollError("State income tax needs its own unique deduction label.")
            jurisdiction = getattr(selection["table"], "jurisdiction", None)
            if jurisdiction in seen_states:
                raise PayrollError("Each state may be withheld once per run.")
            seen_states.add(jurisdiction)
            taxable = _money(selection["taxable_wages"], "State taxable wages")
            if taxable > _money(gross, "Gross pay"):
                raise PayrollError("State taxable wages cannot exceed gross pay.")
            try:
                withheld = state_income_tax_withholding(
                    taxable_wages=_format(taxable), pay_frequency=selection["pay_frequency"],
                    certificate=selection["certificate"], pay_date=pay_date,
                    table=selection["table"])
            except StateWithholdingError as error:
                raise PayrollError(str(error)) from error
            deductions[label.strip()] = withheld["withholding"]
            source_ids[label.strip()] = withheld["source_id"]
        payroll = self.calculate(employee_id=employee_id, pay_date=pay_date, gross=gross,
                                 deductions=deductions, employer_liabilities=liabilities,
                                 rule_id=rule_id, earnings=earnings)
        return replace(payroll, tax_source_ids=MappingProxyType(source_ids))

    def calculate_hourly(self, *, employee_book, employee_id, pay_date,
                         hours_worked, deductions, employer_liabilities,
                         rule_id, overtime_rules, jurisdiction, earnings=None,
                         benefits=True):
        if not isinstance(employee_book, EmployeeBook) or not isinstance(overtime_rules, OvertimeRuleBook):
            raise PayrollError("Employee and sourced overtime rule books are required.")
        if (not isinstance(deductions, Mapping) or
                not isinstance(employer_liabilities, Mapping) or
                not isinstance(rule_id, str) or not rule_id.strip()):
            raise PayrollError("Payroll deductions, liabilities, and rule ID are required.")
        employee = employee_book.get(employee_id)
        if employee.status != "active":
            raise PayrollError("Inactive employees cannot receive a payroll calculation.")
        compensation = employee_book.compensation_on(employee.employee_id, pay_date)
        if compensation.pay_type != "hourly":
            raise PayrollError("Hourly payroll requires an effective hourly compensation record.")
        try:
            hours = Decimal(hours_worked)
        except (TypeError, InvalidOperation) as error:
            raise PayrollError("Hours worked must be an exact decimal value.") from error
        if not hours.is_finite() or hours < 0:
            raise PayrollError("Hours worked must be nonnegative and finite.")
        rule = overtime_rules.resolve(jurisdiction=jurisdiction, on=pay_date)
        if benefits is True:
            elections = employee_book.benefits_on(employee.employee_id, pay_date)
        elif benefits is False:
            elections = ()
        else:
            raise PayrollError("Benefit application must be explicitly enabled or disabled.")
        threshold, factor = Decimal(rule.period_hours), Decimal(rule.multiplier)
        regular_hours = min(hours, threshold)
        overtime_hours = max(Decimal("0"), hours - threshold)
        rate = Decimal(compensation.amount)
        regular_pay = (regular_hours * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        overtime_pay = (overtime_hours * rate * factor).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        calculated_earnings = {"regular": _format(regular_pay),
                               "overtime": _format(overtime_pay)}
        calculated_deductions = dict(deductions)
        calculated_liabilities = dict(employer_liabilities)
        benefit_sources = {}
        for election in elections:
            if election.benefit_id in calculated_deductions or election.benefit_id in calculated_liabilities:
                raise PayrollError("Benefit election collides with a payroll deduction or liability label.")
            calculated_deductions[election.benefit_id] = election.deduction
            calculated_liabilities[election.benefit_id] = election.employer_contribution
            benefit_sources[election.benefit_id] = election.source_id
        if earnings is not None and earnings != calculated_earnings:
            raise PayrollError("Supplied hourly earnings do not match the sourced rate and overtime rule.")
        result = self.calculate(
            employee_id=employee.employee_id, pay_date=pay_date,
            gross=_format(regular_pay + overtime_pay), deductions=calculated_deductions,
            employer_liabilities=calculated_liabilities,
            rule_id=f"{rule_id.strip()}|overtime:{rule.version}:{rule.source_id}",
            earnings=calculated_earnings)
        return replace(result, tax_source_ids=MappingProxyType({
            "compensation": compensation.source_id, "overtime": rule.source_id,
            **{f"benefit:{key}": value for key, value in benefit_sources.items()}}))

    def calculate_salary(self, *, employee_book, employee_id, pay_date,
                         periods_per_year, deductions, employer_liabilities,
                         rule_id, earnings=None, benefits=True):
        """Calculate one salary period from an annual sourced compensation amount.

        Pay frequency is explicit per calculation because it is a payroll schedule
        choice, not something inferred from the annual salary record.
        """
        if not isinstance(employee_book, EmployeeBook):
            raise PayrollError("An employee record book is required.")
        if (not isinstance(deductions, Mapping) or
                not isinstance(employer_liabilities, Mapping) or
                not isinstance(rule_id, str) or not rule_id.strip()):
            raise PayrollError("Payroll deductions, liabilities, and rule ID are required.")
        employee = employee_book.get(employee_id)
        if employee.status != "active":
            raise PayrollError("Inactive employees cannot receive a payroll calculation.")
        compensation = employee_book.compensation_on(employee.employee_id, pay_date)
        if compensation.pay_type != "salary":
            raise PayrollError("Salary payroll requires an effective salary compensation record.")
        if (isinstance(periods_per_year, bool) or not isinstance(periods_per_year, int) or
                periods_per_year < 1 or periods_per_year > 366):
            raise PayrollError("Salary pay frequency must be an explicit positive periods-per-year integer.")
        salary = Decimal(compensation.amount)
        gross = (salary / Decimal(periods_per_year)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        calculated_earnings = {"salary": _format(gross)}
        calculated_deductions = dict(deductions)
        calculated_liabilities = dict(employer_liabilities)
        if benefits is True:
            elections = employee_book.benefits_on(employee.employee_id, pay_date)
        elif benefits is False:
            elections = ()
        else:
            raise PayrollError("Benefit application must be explicitly enabled or disabled.")
        benefit_sources = {}
        for election in elections:
            if election.benefit_id in calculated_deductions or election.benefit_id in calculated_liabilities:
                raise PayrollError("Benefit election collides with a payroll deduction or liability label.")
            calculated_deductions[election.benefit_id] = election.deduction
            calculated_liabilities[election.benefit_id] = election.employer_contribution
            benefit_sources[election.benefit_id] = election.source_id
        if earnings is not None and earnings != calculated_earnings:
            raise PayrollError("Supplied salary earnings do not match the sourced annual salary and pay frequency.")
        result = self.calculate(
            employee_id=employee.employee_id, pay_date=pay_date, gross=_format(gross),
            deductions=calculated_deductions, employer_liabilities=calculated_liabilities,
            rule_id=f"{rule_id.strip()}|salary-periods:{periods_per_year}",
            earnings=calculated_earnings)
        return replace(result, tax_source_ids=MappingProxyType({
            "compensation": compensation.source_id,
            **{f"benefit:{key}": value for key, value in benefit_sources.items()}}))

    def calculate(self, *, employee_id, pay_date, gross, deductions,
                  employer_liabilities, rule_id, earnings=None):
        if not isinstance(employee_id, str) or not employee_id.strip():
            raise PayrollError("Employee ID is required.")
        if not isinstance(pay_date, date):
            raise PayrollError("Pay date is required.")
        if not isinstance(rule_id, str) or not rule_id.strip():
            raise PayrollError("An effective payroll rule ID is required.")
        if not isinstance(deductions, dict) or not isinstance(employer_liabilities, dict):
            raise PayrollError("Payroll deductions and liabilities must be mappings.")
        gross_value = _money(gross, "Gross pay")
        if earnings is None:
            earning_values = {}
        else:
            if not isinstance(earnings, dict):
                raise PayrollError("Payroll earnings must be a mapping.")
            earning_values = _line_items(earnings, "Earning")
            if sum(earning_values.values(), Decimal("0")) != gross_value:
                raise PayrollError("Earnings must equal gross pay.")
        deduction_values = _line_items(deductions, "Deduction")
        liability_values = _line_items(employer_liabilities, "Liability")
        total_deductions = sum(deduction_values.values(), Decimal("0"))
        if total_deductions > gross_value:
            raise PayrollError("Deductions cannot exceed gross pay.")
        return PayrollResult(employee_id.strip(), pay_date, _format(gross_value),
                             MappingProxyType({k: _format(v) for k, v in earning_values.items()}),
                             MappingProxyType({k: _format(v) for k, v in deduction_values.items()}),
                             MappingProxyType({k: _format(v) for k, v in liability_values.items()}),
                             _format(gross_value - total_deductions), rule_id.strip())


def issue_payroll_checks(run_book, check_book, checks):
    """Issue approved payroll checks and record their payments as one operation.

    Each input contains only run/check identity and actor fields; payee and amount
    are derived from the approved payroll run so they cannot be overridden here.
    """
    from .checks import CheckBook, CheckError

    if not isinstance(run_book, PayrollRunBook) or not isinstance(check_book, CheckBook):
        raise PayrollError("Payroll and check books are required.")
    if not isinstance(checks, (tuple, list)) or not checks:
        raise PayrollError("A nonempty payroll check batch is required.")
    allowed = {"run_id", "number", "source_id", "actor_id"}
    prepared = []
    payments = []
    seen_runs = set()
    existing_payments = {payment.run_id for payment in run_book.payments}
    for item in checks:
        if not isinstance(item, dict) or set(item) != allowed:
            raise PayrollError("Payroll check fields are invalid.")
        run_id, number, source_id, actor_id = (item[key] for key in
                                                ("run_id", "number", "source_id", "actor_id"))
        if any(not isinstance(value, str) or not value.strip()
               for value in (run_id, number, source_id, actor_id)):
            raise PayrollError("Payroll run, check number, source, and actor are required.")
        run = run_book.get(run_id)
        if run.status != "approved":
            raise PayrollError("Only approved payroll runs can issue checks.")
        if run.run_id in seen_runs or run.run_id in existing_payments:
            raise PayrollError("Each unpaid payroll run may appear once in a check batch.")
        seen_runs.add(run.run_id)
        prepared.append({"number": number.strip(), "payee_id": run.employee_id,
                         "amount": run.net, "source_id": source_id.strip(),
                         "actor_id": actor_id.strip()})
        payments.append({"run_id": run.run_id, "amount": run.net,
                         "source_id": source_id.strip()})
    recorded_payments = []

    def record_linked_payments(_issued_checks):
        recorded_payments.extend(run_book.record_payment_batch(payments))

    try:
        issued = check_book.issue_batch(prepared, on_issued=record_linked_payments)
    except CheckError as error:
        raise PayrollError(str(error)) from error
    return issued, tuple(recorded_payments)


def prepare_payroll_check_vouchers(run_book, check_book, employee_book, numbers):
    """Build the check and pay stub for each issued payroll check.

    Each check is tied to its run through the payment recorded with the same
    source when the check was issued, so the payee, amount and stub lines all
    come from the approved run and cannot be supplied here. Year-to-date
    figures add every approved run for the employee in the same calendar year
    up to this pay date, leaving out runs that a later approved correction
    replaced.
    """
    from .checks import CheckBook
    from .check_printing import CheckPrintError, amount_in_words

    if (not isinstance(run_book, PayrollRunBook) or not isinstance(check_book, CheckBook)
            or not isinstance(employee_book, EmployeeBook)):
        raise PayrollError("Payroll run, check and employee books are required.")
    if (not isinstance(numbers, (tuple, list)) or not numbers or
            any(not isinstance(number, str) or not number.strip() for number in numbers)):
        raise PayrollError("At least one payroll check number is required.")
    wanted = [number.strip() for number in numbers]
    if len(set(wanted)) != len(wanted):
        raise PayrollError("Each payroll check may be printed once per batch.")
    checks = {record["number"]: record for record in check_book.checks()}
    payments_by_source = {}
    for payment in run_book.payments:
        payments_by_source.setdefault(payment.source_id, []).append(payment)
    runs = run_book.runs
    corrections = {run.corrects_run_id: run for run in runs
                   if run.corrects_run_id is not None and run.status == "approved"}
    superseded = set(corrections)
    reversed_runs = {item["run_id"] for item in run_book.payment_reversals}

    def stub_parts(item):
        """A run's earnings (all gross pay as wages when none were broken out),
        checked to explain its gross and net pay."""
        earnings = dict(item.earnings) or {"wages": item.gross}
        gross, net = Decimal(item.gross), Decimal(item.net)
        if (sum((Decimal(value) for value in earnings.values()), Decimal("0")) != gross or
                gross - sum((Decimal(value) for value in item.deductions.values()),
                            Decimal("0")) != net):
            raise PayrollError(f"Payroll run {item.run_id} has earnings or deductions that don't "
                               "explain its gross and net pay, so no pay stub can show it.")
        return {"earnings": earnings, "deductions": dict(item.deductions)}

    def standing_on(item, run):
        """Whether a run counts in the year to date of a check for ``run``,
        as things stood on that check's pay date."""
        if (item.employee_id != run.employee_id or item.status != "approved"
                or item.pay_date is None or item.pay_date.year != run.pay_date.year):
            return False
        if (item.pay_date, item.run_id) > (run.pay_date, run.run_id):
            return False
        correction = corrections.get(item.run_id)
        if correction is not None and correction.pay_date is not None and \
                (correction.pay_date, correction.run_id) <= (run.pay_date, run.run_id):
            return False
        if correction is None and item.run_id in reversed_runs:
            return False
        return True
    vouchers = []
    for number in wanted:
        check = checks.get(number)
        if check is None:
            raise PayrollError(f"Check {number} was not found.")
        if check["status"] != "issued":
            raise PayrollError(f"Check {number} is {check['status']} and cannot be printed.")
        linked = payments_by_source.get(check["source_id"], [])
        if len(linked) != 1:
            raise PayrollError(f"Check {number} is not tied to exactly one payroll payment.")
        payment = linked[0]
        run = run_book.get(payment.run_id)
        if run.status != "approved" or run.pay_date is None:
            raise PayrollError(f"Check {number} must come from an approved, dated payroll run.")
        if run.run_id in superseded or run.run_id in reversed_runs:
            raise PayrollError(f"Check {number} pays a run that was corrected or reversed.")
        if (run.employee_id != check["payee_id"] or
                len({Decimal(payment.amount), Decimal(check["amount"]), Decimal(run.net)}) != 1):
            raise PayrollError(f"Check {number} does not match its payroll run's payee and net pay.")
        employee = employee_book.get(run.employee_id)
        year_runs = [item for item in runs if standing_on(item, run)]
        parts = {item.run_id: stub_parts(item) for item in year_runs}

        def lines(field):
            labels = sorted({label for item in year_runs for label in parts[item.run_id][field]})
            current = parts[run.run_id][field]
            return tuple(MappingProxyType({
                "label": label,
                "current": _format_money(Decimal(current.get(label, "0"))),
                "year_to_date": _format_money(sum((Decimal(parts[item.run_id][field].get(label, "0"))
                                                   for item in year_runs), Decimal("0")))})
                for label in labels)

        amount = _format_money(Decimal(run.net))
        try:
            words = amount_in_words(amount)
        except CheckPrintError as error:
            raise PayrollError(f"Check {number} amount cannot be printed: {error}") from error
        vouchers.append(MappingProxyType({
            "number": number, "payee_name": employee.name, "employee_id": employee.employee_id,
            "run_id": run.run_id, "pay_date": run.pay_date.isoformat(), "amount": amount,
            "amount_words": words, "earnings": lines("earnings"),
            "deductions": lines("deductions"),
            "gross": MappingProxyType({"current": _format_money(Decimal(run.gross)),
                                       "year_to_date": _format_money(sum(
                                           (Decimal(item.gross) for item in year_runs),
                                           Decimal("0")))}),
            "net": MappingProxyType({"current": _format_money(Decimal(run.net)),
                                     "year_to_date": _format_money(sum(
                                         (Decimal(item.net) for item in year_runs),
                                         Decimal("0")))}),
            "year_to_date_runs": tuple(sorted(item.run_id for item in year_runs)),
        }))
    return tuple(vouchers)


def prepare_unemployment_period_report(period_summary, tax_rules, *, jurisdictions,
                                       wage_base_reconciliation=None):
    """Build a sourced jurisdiction report reconciled to payroll liabilities.

    This is an exportable filing workpaper; state-specific forms, experience
    rating and submission remain governed by each agency. When a wage base
    reconciliation from ``reconcile_taxable_wage_bases`` is given, each
    jurisdiction's taxable wages must equal the capped, exclusion-adjusted
    wages it recomputed for the same period.
    """
    if not isinstance(period_summary, Mapping) or not isinstance(tax_rules, PayrollTaxRuleBook):
        raise PayrollError("A payroll summary and sourced payroll tax rules are required.")
    try:
        period_start = date.fromisoformat(period_summary["period_start"])
        period_end = date.fromisoformat(period_summary["period_end"])
    except (KeyError, TypeError, ValueError) as error:
        raise PayrollError("Payroll summary must have ISO period boundaries.") from error
    if period_start > period_end:
        raise PayrollError("Unemployment report period is invalid.")
    if any(period_summary.get(key) is not True for key in
           ("source_coverage_complete", "breakdown_complete", "liabilities_reconciled")):
        raise PayrollError("Approved payroll runs and recorded liabilities must reconcile.")
    if not isinstance(jurisdictions, (tuple, list)) or not jurisdictions:
        raise PayrollError("At least one jurisdiction wage record is required.")
    calculated = period_summary.get("calculated_employer_liabilities")
    recorded = period_summary.get("recorded_liabilities")
    if not isinstance(calculated, Mapping) or not isinstance(recorded, Mapping):
        raise PayrollError("Payroll summary must include calculated and recorded liabilities.")
    if wage_base_reconciliation is not None:
        if (not isinstance(wage_base_reconciliation, Mapping) or
                wage_base_reconciliation.get("reconciled") is not True or
                wage_base_reconciliation.get("period_start") != period_start.isoformat() or
                wage_base_reconciliation.get("period_end") != period_end.isoformat() or
                not isinstance(wage_base_reconciliation.get("jurisdictions"), Mapping)):
            raise PayrollError("Taxable wage caps and exclusions must reconcile for the same period.")
    rows, seen_jurisdictions, seen_labels = [], set(), set()
    actual_wage_bases = period_summary.get("jurisdictional_wages")
    if not isinstance(actual_wage_bases, Mapping) or not actual_wage_bases:
        raise PayrollError("Payroll summary must include source-backed jurisdictional wage bases.")
    requested_jurisdictions = [values.get("jurisdiction") for values in jurisdictions
                               if isinstance(values, Mapping)]
    if (len(requested_jurisdictions) != len(jurisdictions) or
            any(not isinstance(value, str) or not value.strip() for value in requested_jurisdictions) or
            len(set(requested_jurisdictions)) != len(requested_jurisdictions) or
            set(actual_wage_bases) != set(requested_jurisdictions)):
        raise PayrollError("Unemployment report must include every payroll jurisdictional wage base exactly once.")
    for values in jurisdictions:
        if not isinstance(values, Mapping) or set(values) != {
                "jurisdiction", "liability_label", "taxable_wages", "source_ids"}:
            raise PayrollError("Each jurisdiction row requires jurisdiction, liability label, taxable wages, and sources.")
        jurisdiction = values["jurisdiction"].strip() if isinstance(values["jurisdiction"], str) else ""
        label = values["liability_label"].strip() if isinstance(values["liability_label"], str) else ""
        if not jurisdiction or not label or jurisdiction in seen_jurisdictions or label in seen_labels:
            raise PayrollError("Unemployment jurisdiction and liability labels must be unique.")
        seen_jurisdictions.add(jurisdiction)
        seen_labels.add(label)
        sources = values["source_ids"]
        if not isinstance(sources, (tuple, list)) or not sources or any(
                not isinstance(source, str) or not source.strip() for source in sources):
            raise PayrollError("Jurisdiction taxable wages require source IDs.")
        source_ids = tuple(sorted({source.strip() for source in sources}))
        if not set(source_ids).issubset(set(actual_wage_bases[jurisdiction].get("source_ids", ()))):
            raise PayrollError(f"Unemployment wage sources do not match payroll runs for {jurisdiction}.")
        base = _money(values["taxable_wages"], "Jurisdiction taxable wages")
        if base.quantize(Decimal("0.01")) != base:
            raise PayrollError("Jurisdiction taxable wages must use cent precision.")
        actual = actual_wage_bases.get(jurisdiction)
        if (not isinstance(actual, Mapping) or
                _money(actual.get("taxable_wages"), "Recorded jurisdictional wages") != base or
                not set(source_ids).issubset(set(actual.get("source_ids", ())))):
            raise PayrollError(f"Unemployment taxable wages do not match payroll run records for {jurisdiction}.")
        wage_base_sources = ()
        if wage_base_reconciliation is not None:
            capped = wage_base_reconciliation["jurisdictions"].get(jurisdiction)
            if (not isinstance(capped, Mapping) or
                    _money(capped.get("taxable_wages"), "Capped taxable wages") != base):
                raise PayrollError(f"Unemployment taxable wages do not match the wage cap and exclusions for {jurisdiction}.")
            if set(capped.get("wage_source_ids", ())) != set(actual.get("source_ids", ())):
                raise PayrollError(f"The wage cap check for {jurisdiction} was run on different payroll runs; run it again.")
            wage_base_sources = tuple(capped.get("rule_source_ids", ()))
        active_rules = [rule for rule in tax_rules.rules
                        if rule.kind == "unemployment" and
                        rule.jurisdiction == jurisdiction and
                        rule.effective_on <= period_end]
        starting_rules = [rule for rule in active_rules
                          if rule.effective_on <= period_start]
        if not starting_rules:
            raise PayrollError(f"No effective sourced unemployment rule for {jurisdiction}.")
        start_rule = max(starting_rules,
                         key=lambda rule: (rule.effective_on, rule.version))
        end_rule = max(active_rules,
                       key=lambda rule: (rule.effective_on, rule.version))
        if start_rule != end_rule:
            raise PayrollError(
                f"Unemployment rule changed during the {jurisdiction} reporting period.")
        try:
            result = tax_rules.calculate(kind="unemployment", jurisdiction=jurisdiction,
                                         base=format(base, ".2f"), on=period_end)
        except PayrollError as error:
            raise PayrollError(f"No effective sourced unemployment rule for {jurisdiction}.") from error
        if label not in calculated or label not in recorded:
            raise PayrollError(f"Payroll summary is missing unemployment liability {label}.")
        expected = _money(result.amount, f"Calculated unemployment contribution {jurisdiction}")
        if (_money(calculated[label], f"Calculated payroll liability {label}") != expected or
                _money(recorded[label], f"Recorded payroll liability {label}") != expected):
            raise PayrollError(f"Unemployment contribution does not reconcile for {jurisdiction}.")
        rows.append({"jurisdiction": jurisdiction, "liability_label": label,
                     "taxable_wages": _format_money(base), "rate_percent": result.rate_percent,
                     "contribution": _format_money(expected), "rule_version": result.version,
                     "rule_source_id": result.source_id,
                     "wage_base_rule_source_ids": wage_base_sources,
                     "source_ids": tuple(sorted({source.strip() for source in sources}))})
    summary_sources = period_summary.get("source_ids", ())
    if not isinstance(summary_sources, (tuple, list)) or any(
            not isinstance(source, str) or not source.strip() for source in summary_sources):
        raise PayrollError("Payroll summary source IDs are invalid.")
    total = sum((Decimal(row["contribution"]) for row in rows), Decimal("0"))
    all_sources = {source.strip() for source in summary_sources}
    all_sources.update(source for row in rows
                       for source in (*row["source_ids"], row["rule_source_id"],
                                      *row["wage_base_rule_source_ids"])
                       if source is not None)
    report_rows = tuple(MappingProxyType(row) for row in sorted(rows, key=lambda row: row["jurisdiction"]))
    payload = {"form_family": "unemployment_contribution_workpaper.v1",
               "period_start": period_start.isoformat(), "period_end": period_end.isoformat(),
               "jurisdictions": report_rows, "total_contribution": _format_money(total),
               "status": "reconciled_draft", "source_ids": tuple(sorted(all_sources)),
               "remaining_required_review": (
                   *(() if wage_base_reconciliation is not None else
                     ("State-specific taxable wage caps and exclusions",)),
                   "Experience-rate and local agency adjustments",
                   "Official return lines, filing, and payment receipt")}
    canonical = json.dumps({**payload, "jurisdictions": [dict(row) for row in report_rows]},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return MappingProxyType(payload)


def prepare_withholding_period_report(period_summary, tax_rules, *, jurisdictions):
    """Build a jurisdictional withholding workpaper from reconciled payroll totals.

    Withholding is reported from recorded payroll, not recomputed from the
    rule book's flat-rate helper; progressive and agency-specific methods need
    authoritative calculations outside this generic reporting boundary.
    """
    if not isinstance(period_summary, Mapping) or not isinstance(tax_rules, PayrollTaxRuleBook):
        raise PayrollError("A payroll summary and sourced payroll tax rules are required.")
    try:
        period_start = date.fromisoformat(period_summary["period_start"])
        period_end = date.fromisoformat(period_summary["period_end"])
    except (KeyError, TypeError, ValueError) as error:
        raise PayrollError("Payroll summary must have ISO period boundaries.") from error
    if period_start > period_end:
        raise PayrollError("Withholding report period is invalid.")
    if any(period_summary.get(key) is not True for key in
           ("source_coverage_complete", "breakdown_complete", "liabilities_reconciled")):
        raise PayrollError("Approved payroll runs and withholding breakdowns must reconcile.")
    if not isinstance(jurisdictions, (tuple, list)) or not jurisdictions:
        raise PayrollError("At least one jurisdiction withholding record is required.")
    payroll_withholdings = period_summary.get("employee_withholdings")
    if not isinstance(payroll_withholdings, Mapping):
        raise PayrollError("Payroll summary must include employee withholding totals.")
    actual_wage_bases = period_summary.get("jurisdictional_wages")
    if not isinstance(actual_wage_bases, Mapping) or not actual_wage_bases:
        raise PayrollError("Payroll summary must include source-backed jurisdictional wage bases.")
    gross = _money(period_summary.get("gross_wages"), "Payroll gross wages")
    summary_sources = period_summary.get("source_ids", ())
    if not isinstance(summary_sources, (tuple, list)) or not summary_sources or any(
            not isinstance(source, str) or not source.strip() for source in summary_sources):
        raise PayrollError("Payroll summary requires source IDs.")
    source_set = {source.strip() for source in summary_sources}

    def active_rule(jurisdiction, when):
        candidates = [rule for rule in tax_rules.rules
                     if rule.kind == "withholding" and rule.jurisdiction == jurisdiction
                     and rule.effective_on <= when]
        if not candidates:
            raise PayrollError(f"No effective sourced withholding rule for {jurisdiction}.")
        return max(candidates, key=lambda rule: (rule.effective_on, rule.version))

    rows, seen_jurisdictions, seen_labels, all_sources = [], set(), set(), set(source_set)
    total = Decimal("0")
    requested_jurisdictions = [values.get("jurisdiction") for values in jurisdictions
                               if isinstance(values, Mapping)]
    if (len(requested_jurisdictions) != len(jurisdictions) or
            len(set(requested_jurisdictions)) != len(requested_jurisdictions) or
            set(actual_wage_bases) != set(requested_jurisdictions)):
        raise PayrollError("Withholding report must include every payroll jurisdictional wage base exactly once.")
    for values in jurisdictions:
        if not isinstance(values, Mapping) or set(values) != {
                "jurisdiction", "withholding_label", "taxable_wages", "withheld_amount", "source_ids"}:
            raise PayrollError("Each jurisdiction row requires a label, taxable wages, withheld amount, and sources.")
        jurisdiction = values["jurisdiction"].strip() if isinstance(values["jurisdiction"], str) else ""
        label = values["withholding_label"].strip() if isinstance(values["withholding_label"], str) else ""
        if not jurisdiction or not label or jurisdiction in seen_jurisdictions or label in seen_labels:
            raise PayrollError("Withholding jurisdictions and payroll labels must be unique.")
        seen_jurisdictions.add(jurisdiction)
        seen_labels.add(label)
        sources = values["source_ids"]
        if not isinstance(sources, (tuple, list)) or not sources or any(
                not isinstance(source, str) or not source.strip() for source in sources):
            raise PayrollError("Jurisdiction withholding requires nonempty source IDs.")
        source_ids = tuple(sorted({source.strip() for source in sources}))
        if not set(source_ids).issubset(source_set):
            raise PayrollError("Jurisdiction withholding sources must belong to the payroll summary.")
        base = _money(values["taxable_wages"], "Jurisdiction taxable wages")
        withheld = _money(values["withheld_amount"], "Jurisdiction withholding")
        if base.quantize(Decimal("0.01")) != base or withheld.quantize(Decimal("0.01")) != withheld:
            raise PayrollError("Jurisdiction wages and withholding must use cent precision.")
        if base > gross:
            raise PayrollError("Jurisdiction taxable wages cannot exceed total payroll gross wages.")
        actual = actual_wage_bases.get(jurisdiction)
        if (not isinstance(actual, Mapping) or
                _money(actual.get("taxable_wages"), "Recorded jurisdictional wages") != base or
                not set(source_ids).issubset(set(actual.get("source_ids", ())))):
            raise PayrollError(f"Withholding taxable wages do not match payroll run records for {jurisdiction}.")
        if label not in payroll_withholdings:
            raise PayrollError(f"Payroll summary is missing withholding category {label}.")
        recorded = _money(payroll_withholdings[label], f"Payroll withholding {label}")
        if recorded != withheld:
            raise PayrollError(f"Jurisdiction withholding does not reconcile for {jurisdiction}.")
        start_rule, end_rule = active_rule(jurisdiction, period_start), active_rule(jurisdiction, period_end)
        if start_rule != end_rule:
            raise PayrollError(f"Withholding rule changed during the {jurisdiction} reporting period.")
        if start_rule.source_id not in source_set:
            raise PayrollError(f"Payroll summary is missing the withholding rule source for {jurisdiction}.")
        total += withheld
        all_sources.update(source_ids)
        all_sources.add(start_rule.source_id)
        rows.append({"jurisdiction": jurisdiction, "withholding_label": label,
                     "taxable_wages": _format_money(base), "withheld_amount": _format_money(withheld),
                     "rule_version": start_rule.version, "rule_source_id": start_rule.source_id,
                     "source_ids": source_ids})
    report_rows = tuple(MappingProxyType(row) for row in sorted(rows, key=lambda row: row["jurisdiction"]))
    payload = {"form_family": "payroll_withholding_workpaper.v1",
               "period_start": period_start.isoformat(), "period_end": period_end.isoformat(),
               "jurisdictions": report_rows, "total_withheld": _format_money(total),
               "status": "reconciled_draft", "source_ids": tuple(sorted(all_sources)),
               "remaining_required_review": (
                   "State and local taxable-wage definitions and adjustments",
                   "Official jurisdiction return lines and agency-specific calculations",
                   "Filing, remittance, and agency receipt")}
    canonical = json.dumps({**payload, "jurisdictions": [dict(row) for row in report_rows]},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return MappingProxyType(payload)
