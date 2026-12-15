"""Durable non-posting check register and positive-pay reconciliation."""
from contextlib import closing
from decimal import Decimal, InvalidOperation
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from types import MappingProxyType


class CheckError(ValueError):
    pass


class SQLiteCheckStore:
    """Revision-checked, integrity-protected check register storage."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection:
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS check_register_state "
                    "(book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                    "payload TEXT NOT NULL, digest TEXT NOT NULL)")

    def load(self, book_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute(
                "SELECT revision,payload,digest FROM check_register_state WHERE book_id=?",
                (book_id,)).fetchone()
        if row is None:
            return None
        revision, payload, digest = row
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise CheckError("Stored check register failed integrity verification.")
        try:
            return revision, json.loads(payload)
        except (json.JSONDecodeError, TypeError) as error:
            raise CheckError("Stored check register is invalid.") from error

    def save(self, book_id, expected_revision, payload):
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM check_register_state WHERE book_id=?",
                        (book_id,)).fetchone()
                    actual = row[0] if row else 0
                    if actual != expected_revision:
                        raise CheckError("Check register changed; reload before writing.")
                    revision = actual + 1
                    connection.execute(
                        "INSERT INTO check_register_state VALUES (?,?,?,?) "
                        "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision, "
                        "payload=excluded.payload,digest=excluded.digest",
                        (book_id, revision, encoded, digest))
            return revision
        except sqlite3.Error as error:
            raise CheckError("Check register could not be saved.") from error


def _amount(value):
    if not isinstance(value, str):
        raise CheckError("Check amount must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise CheckError("Check amount is invalid.") from error
    if not amount.is_finite() or amount <= 0 or amount.quantize(Decimal("0.01")) != amount:
        raise CheckError("Check amount must be positive and use cent precision.")
    return format(amount, ".2f")


class CheckBook:
    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLiteCheckStore):
            raise CheckError("Check records require SQLiteCheckStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise CheckError("Check book identity is required.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        self._checks = {}
        self._reprints = {}
        self._status_history = {}
        self._sources = set()
        self._bank_reconciliations = {}
        if store is not None:
            saved = store.load(self._book_id)
            if saved is None:
                if not create:
                    raise CheckError("Check register was not found.")
                self._save()
            else:
                self._revision, payload = saved
                self._restore(payload)

    @classmethod
    def open(cls, store, book_id="default", *, create=False):
        return cls(store=store, book_id=book_id, create=create)

    @property
    def is_durable(self):
        return self._store is not None

    @property
    def book_id(self):
        return self._book_id

    def _payload(self):
        return {"checks": self._checks,
                "reprints": self._reprints,
                "status_history": self._status_history,
                "sources": sorted(self._sources),
                "bank_reconciliations": self._bank_reconciliations}

    def _restore(self, payload):
        try:
            if not isinstance(payload, dict) or set(payload) not in (
                    {"checks", "reprints", "status_history", "sources"},
                    {"checks", "reprints", "status_history", "sources", "bank_reconciliations"}):
                raise ValueError
            checks = {key: dict(value) for key, value in payload["checks"].items()}
            reprints = {key: [dict(value) for value in rows]
                        for key, rows in payload["reprints"].items()}
            history = {key: [dict(value) for value in rows]
                       for key, rows in payload["status_history"].items()}
            sources = set(payload["sources"])
            reconciliations = {key: dict(value) for key, value in
                               payload.get("bank_reconciliations", {}).items()}
            if set(checks) != set(history) or set(reprints) - set(checks):
                raise ValueError
            owners = []
            for number, check in checks.items():
                if (set(check) - {"number", "payee_id", "amount", "source_id", "issued_by",
                                  "status", "status_actor", "status_reason"} or
                        check.get("number") != number or check.get("status") not in
                        {"issued", "cleared", "void", "returned"} or
                        check.get("amount") != _amount(check.get("amount")) or
                        history[number][0] != {"status": "issued", "actor_id": check["issued_by"],
                                               "reason": "issued", "source_id": check["source_id"]}):
                    raise ValueError
                owners.append(check["source_id"])
                prior_status = "issued"
                for entry in history[number][1:]:
                    if not isinstance(entry, dict) or entry.get("status") not in {
                            "cleared", "void", "returned"}:
                        raise ValueError
                    if prior_status not in {"issued", "cleared", "returned"} or entry["status"] not in {
                            "cleared", "void", "returned"}:
                        raise ValueError
                    prior_status = entry["status"]
                    if entry.get("source_id") is not None:
                        owners.append(entry["source_id"])
                if prior_status != check["status"]:
                    raise ValueError
            for number, rows in reprints.items():
                for entry in rows:
                    if entry.get("number") != number:
                        raise ValueError
                    if entry.get("source_id") is not None:
                        owners.append(entry["source_id"])
            for receipt in reconciliations.values():
                owners.append(receipt["statement_source_id"])
                outcome_source_ids = receipt.get("outcome_source_ids", ())
                if (not isinstance(outcome_source_ids, list) or
                        len(outcome_source_ids) != len(set(outcome_source_ids))):
                    raise ValueError
            for source_id in owners:
                if not isinstance(source_id, str) or not source_id:
                    raise ValueError
            if len(owners) != len(set(owners)) or set(owners) != sources:
                raise ValueError
            for key, receipt in reconciliations.items():
                if (key != receipt.get("reconciliation_id") or
                        receipt.get("status") not in {"reconciled", "discrepancy"} or
                        not isinstance(receipt.get("statement_sha256"), str) or
                        len(receipt["statement_sha256"]) != 64):
                    raise ValueError
            self._checks, self._reprints, self._status_history = checks, reprints, history
            self._sources, self._bank_reconciliations = sources, reconciliations
        except (TypeError, ValueError, KeyError, AttributeError) as error:
            raise CheckError("Stored check register failed semantic validation.") from error

    def _save(self):
        if self._store is not None:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())

    @staticmethod
    def _number(value):
        if not isinstance(value, str) or not value.strip():
            raise CheckError("Check number is required.")
        return value.strip()

    def issue(self, number, payee_id, amount, source_id, actor_id):
        values = (number, payee_id, source_id, actor_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise CheckError("Check number, payee, source, and actor are required.")
        key, source = number.strip(), source_id.strip()
        if key in self._checks:
            raise CheckError("Check number has already been issued.")
        if source in self._sources:
            raise CheckError("Source record has already been used for a check.")
        record = {"number": key, "payee_id": payee_id.strip(), "amount": _amount(amount),
                  "source_id": source, "issued_by": actor_id.strip(), "status": "issued"}
        self._checks[key] = record
        self._status_history[key] = [{"status": "issued", "actor_id": actor_id.strip(),
                                      "reason": "issued", "source_id": source}]
        self._sources.add(source)
        try:
            self._save()
        except Exception:
            self._checks.pop(key, None)
            self._status_history.pop(key, None)
            self._sources.discard(source)
            raise
        return MappingProxyType(dict(record))

    def issue_batch(self, checks, *, on_issued=None):
        if not isinstance(checks, (tuple, list)) or not checks:
            raise CheckError("A nonempty check batch is required.")
        if on_issued is not None and not callable(on_issued):
            raise CheckError("Check batch commit callback must be callable.")
        allowed = {"number", "payee_id", "amount", "source_id", "actor_id"}
        original = json.loads(json.dumps(self._payload()))
        try:
            issued = []
            for values in checks:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise CheckError("Check batch fields are invalid.")
                number, payee, source, actor = (values[name] for name in
                                                ("number", "payee_id", "source_id", "actor_id"))
                if any(not isinstance(value, str) or not value.strip()
                       for value in (number, payee, source, actor)):
                    raise CheckError("Check number, payee, source, and actor are required.")
                key, source = number.strip(), source.strip()
                if key in self._checks or source in self._sources:
                    raise CheckError("Check number or source record has already been used.")
                record = {"number": key, "payee_id": payee.strip(), "amount": _amount(values["amount"]),
                          "source_id": source, "issued_by": actor.strip(), "status": "issued"}
                self._checks[key] = record
                self._status_history[key] = [{"status": "issued", "actor_id": actor.strip(),
                                              "reason": "issued", "source_id": source}]
                self._sources.add(source)
                issued.append(MappingProxyType(dict(record)))
            self._save()
            if on_issued is not None:
                on_issued(tuple(issued))
        except Exception:
            self._restore(original)
            raise
        return tuple(issued)

    def mark(self, number, status, actor_id, reason, source_id=None):
        key = self._number(number)
        if key not in self._checks:
            raise CheckError("Check was not found.")
        status_key = status.strip() if isinstance(status, str) else status
        if status_key not in {"cleared", "void"}:
            raise CheckError("Check status is invalid.")
        if not isinstance(actor_id, str) or not actor_id.strip() or not isinstance(reason, str) or not reason.strip():
            raise CheckError("Status actor and reason are required.")
        source = None
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise CheckError("Status source must be a nonempty string.")
            source = source_id.strip()
            if source in self._sources:
                raise CheckError("Source record has already been used for a check.")
        check = self._checks[key]
        if check["status"] != "issued":
            raise CheckError("Only issued checks can change status.")
        before = dict(check)
        check.update(status=status_key, status_actor=actor_id.strip(), status_reason=reason.strip())
        transition = {"status": status_key, "actor_id": actor_id.strip(), "reason": reason.strip()}
        if source is not None:
            transition["source_id"] = source
            self._sources.add(source)
        self._status_history[key].append(transition)
        try:
            self._save()
        except Exception:
            self._checks[key] = before
            self._status_history[key].pop()
            if source is not None:
                self._sources.discard(source)
            raise
        return MappingProxyType(dict(check))

    def reprint(self, number, actor_id, reason, source_id=None):
        key = self._number(number)
        if key not in self._checks:
            raise CheckError("Check was not found.")
        if not isinstance(actor_id, str) or not actor_id.strip() or not isinstance(reason, str) or not reason.strip():
            raise CheckError("Reprint actor and reason are required.")
        record = {"number": key, "actor_id": actor_id.strip(), "reason": reason.strip()}
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise CheckError("Reprint source must be a nonempty string.")
            source = source_id.strip()
            if source in self._sources:
                raise CheckError("Source record has already been used for a check.")
            record["source_id"] = source
            self._sources.add(source)
        self._reprints.setdefault(key, []).append(record)
        try:
            self._save()
        except Exception:
            self._reprints[key].pop()
            if not self._reprints[key]:
                del self._reprints[key]
            if source_id is not None:
                self._sources.discard(source)
            raise
        return MappingProxyType(dict(record))

    def history(self, number):
        key = self._number(number)
        if key not in self._checks:
            raise CheckError("Check was not found.")
        return tuple(MappingProxyType(dict(item)) for item in self._reprints.get(key, ()))

    def positive_pay(self):
        return tuple(MappingProxyType(dict(self._checks[number]))
                     for number in sorted(self._checks)
                     if self._checks[number]["status"] != "void")

    def checks(self):
        return tuple(MappingProxyType(dict(self._checks[number])) for number in sorted(self._checks))

    def status_history(self, number):
        key = self._number(number)
        if key not in self._checks:
            raise CheckError("Check was not found.")
        return tuple(MappingProxyType(dict(item)) for item in self._status_history[key])

    @property
    def bank_reconciliations(self):
        return tuple(MappingProxyType(dict(self._bank_reconciliations[key]))
                     for key in sorted(self._bank_reconciliations))

    def positive_pay_csv(self):
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(("check_number", "payee_id", "amount", "status", "source_id"))
        for check in self.positive_pay():
            writer.writerow((check["number"], check["payee_id"], check["amount"],
                             check["status"], check["source_id"]))
        return output.getvalue()

    def reconcile_bank_file(self, content, *, reconciliation_id, statement_source_id,
                            actor_id, format="csv"):
        """Match bank paid/returned records to issued checks; retain all discrepancies."""
        if not isinstance(content, (str, bytes)) or not content:
            raise CheckError("A nonempty bank check statement is required.")
        if not all(isinstance(value, str) and value.strip()
                   for value in (reconciliation_id, statement_source_id, actor_id)):
            raise CheckError("Reconciliation, statement source, and actor are required.")
        key, source = reconciliation_id.strip(), statement_source_id.strip()
        if key in self._bank_reconciliations:
            prior = self._bank_reconciliations[key]
            if prior["statement_source_id"] == source and prior["statement_sha256"] == hashlib.sha256(
                    content.encode("utf-8") if isinstance(content, str) else content).hexdigest():
                return MappingProxyType(dict(prior))
            raise CheckError("Reconciliation ID was reused with different bank evidence.")
        if source in self._sources:
            raise CheckError("Bank statement source ID was already recorded.")
        raw = content.encode("utf-8") if isinstance(content, str) else content
        try:
            decoded = raw.decode("utf-8-sig")
            if format != "csv":
                raise CheckError("Only explicit CSV bank statement files are supported.")
            rows = list(csv.DictReader(io.StringIO(decoded, newline="")))
        except (UnicodeDecodeError, csv.Error) as error:
            raise CheckError("Bank check statement CSV is invalid.") from error
        required = {"check_number", "payee_id", "amount", "status", "bank_reference"}
        if not rows or any(not isinstance(row, dict) or set(row) != required for row in rows):
            raise CheckError("Bank statement requires check_number, payee_id, amount, status, bank_reference columns.")
        seen, matches, discrepancies = set(), [], []
        if len({row["bank_reference"].strip() for row in rows
                if isinstance(row.get("bank_reference"), str) and row["bank_reference"].strip()}) != len(rows):
            raise CheckError("Bank reference IDs must be present and unique within a statement.")
        for row in rows:
            number = row["check_number"].strip()
            if not number or number in seen:
                discrepancies.append({"check_number": number, "reason": "duplicate or empty bank check number"})
                continue
            seen.add(number)
            check = self._checks.get(number)
            status = row["status"].strip().lower()
            if check is None:
                discrepancies.append({"check_number": number, "reason": "unknown check number"})
                continue
            if check["status"] == "void":
                discrepancies.append({"check_number": number, "reason": "void check was presented"})
                continue
            if check["status"] == "returned":
                discrepancies.append({"check_number": number, "reason": "check is already returned"})
                continue
            if check["status"] == "cleared" and status == "paid":
                discrepancies.append({"check_number": number, "reason": "check is already cleared"})
                continue
            if status not in {"paid", "returned"}:
                discrepancies.append({"check_number": number, "reason": "unsupported bank check status"})
                continue
            try:
                bank_amount = _amount(row["amount"])
            except CheckError:
                discrepancies.append({"check_number": number, "reason": "invalid bank check amount"})
                continue
            if row["payee_id"].strip() != check["payee_id"] or bank_amount != check["amount"]:
                discrepancies.append({"check_number": number, "reason": "payee or amount does not match issued check"})
                continue
            if not row["bank_reference"].strip():
                discrepancies.append({"check_number": number, "reason": "bank reference is required"})
                continue
            prior_matches = [match for receipt in self._bank_reconciliations.values()
                             for match in receipt["matched_checks"]
                             if match["check_number"] == number]
            if any(match["status"] == status and match["bank_reference"] == row["bank_reference"].strip()
                   for match in prior_matches):
                discrepancies.append({"check_number": number, "reason": "bank check outcome was already recorded"})
                continue
            matches.append({"check_number": number, "status": status,
                            "amount": bank_amount, "bank_reference": row["bank_reference"].strip()})
        record = {"reconciliation_id": key, "statement_source_id": source,
                  "statement_sha256": hashlib.sha256(raw).hexdigest(),
                  "actor_id": actor_id.strip(), "format": "csv",
                  "matched_checks": matches, "discrepancies": discrepancies,
                  "status": "reconciled" if not discrepancies else "discrepancy"}
        original_checks = {number: dict(value) for number, value in self._checks.items()}
        original_history = {number: [dict(item) for item in values]
                            for number, values in self._status_history.items()}
        original_sources = set(self._sources)
        outcome_source_ids = []
        try:
            for match in matches:
                check_number = match["check_number"]
                check = self._checks[check_number]
                new_status = "cleared" if match["status"] == "paid" else "returned"
                if new_status == "cleared" and check["status"] == "issued":
                    transition_source = f"{source}:paid:{check_number}"
                    self._sources.add(transition_source)
                    outcome_source_ids.append(transition_source)
                    check.update(status="cleared", status_actor=actor_id.strip(),
                                 status_reason=f"Bank confirmed payment: {match['bank_reference']}")
                    self._status_history[check_number].append({
                        "status": "cleared", "actor_id": actor_id.strip(),
                        "reason": check["status_reason"], "source_id": transition_source})
                elif new_status == "returned" and check["status"] == "issued":
                    transition_source = f"{source}:returned:{check_number}"
                    self._sources.add(transition_source)
                    reason = f"Bank returned check: {match['bank_reference']}"
                    outcome_source_ids.append(transition_source)
                    check.update(status="returned", status_actor=actor_id.strip(), status_reason=reason)
                    self._status_history[check_number].append({
                        "status": "returned", "actor_id": actor_id.strip(),
                        "reason": reason, "source_id": transition_source})
            self._bank_reconciliations[key] = record
            self._sources.add(source)
            record["outcome_source_ids"] = outcome_source_ids
            self._save()
        except Exception:
            self._bank_reconciliations.pop(key, None)
            self._checks, self._status_history = original_checks, original_history
            self._sources = original_sources
            raise
        return MappingProxyType(dict(record))
