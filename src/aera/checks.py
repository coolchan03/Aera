"""Durable non-posting check register and positive-pay reconciliation."""
from contextlib import closing
from datetime import date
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


def _iso_day(value):
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise CheckError("Check dates must be ISO calendar dates.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise CheckError("Check dates must be ISO calendar dates.") from error


def _issue_detail(issued_on, account_id):
    """Issue date and bank account together, or neither for older callers."""
    if issued_on is None and account_id is None:
        return None
    if issued_on is None or not isinstance(account_id, str) or not account_id.strip():
        raise CheckError("A check's issue date and bank account are given together.")
    return {"issued_on": _iso_day(issued_on), "account_id": account_id.strip()}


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
        self._issue_details = {}
        self._print_log = []
        self._layouts = {}
        self._replacements = {}
        self._positive_pay_exports = {}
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
                "bank_reconciliations": self._bank_reconciliations,
                "issue_details": self._issue_details,
                "print_log": self._print_log,
                "layouts": self._layouts,
                "replacements": self._replacements,
                "positive_pay_exports": self._positive_pay_exports}

    def _restore(self, payload):
        try:
            base = {"checks", "reprints", "status_history", "sources"}
            optional = {"bank_reconciliations", "issue_details", "print_log", "layouts",
                        "replacements", "positive_pay_exports"}
            if not isinstance(payload, dict) or not base <= set(payload) <= base | optional:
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
            details = {key: dict(value) for key, value in payload.get("issue_details", {}).items()}
            for number, detail in details.items():
                if (number not in checks or set(detail) != {"issued_on", "account_id"} or
                        not isinstance(detail["account_id"], str) or not detail["account_id"] or
                        _iso_day(detail["issued_on"]) != detail["issued_on"]):
                    raise ValueError
            print_log = [dict(entry) for entry in payload.get("print_log", [])]
            printed, print_ids = set(), set()
            layouts = {key: [dict(revision) for revision in revisions]
                       for key, revisions in payload.get("layouts", {}).items()}
            from .check_printing import layout_from_dict
            for key, revisions in layouts.items():
                if not isinstance(key, str) or not key or not revisions:
                    raise ValueError
                for index, revision in enumerate(revisions, 1):
                    if (set(revision) != {"revision", "layout", "actor_id", "reason"} or
                            revision["revision"] != index or
                            not isinstance(revision["actor_id"], str) or not revision["actor_id"] or
                            not isinstance(revision["reason"], str) or not revision["reason"]):
                        raise ValueError
                    layout_from_dict(revision["layout"])
            for entry in print_log:
                if (set(entry) != {"print_id", "numbers", "pdf_sha256", "layout_id", "actor_id"} or
                        entry["print_id"] in print_ids or not isinstance(entry["numbers"], list) or
                        not entry["numbers"] or set(entry["numbers"]) - set(checks) or
                        printed.intersection(entry["numbers"]) or
                        len(set(entry["numbers"])) != len(entry["numbers"]) or
                        not isinstance(entry["pdf_sha256"], str) or len(entry["pdf_sha256"]) != 64 or
                        (entry["layout_id"] is not None and entry["layout_id"] not in layouts) or
                        not isinstance(entry["actor_id"], str) or not entry["actor_id"]):
                    raise ValueError
                print_ids.add(entry["print_id"])
                printed.update(entry["numbers"])
            replacements = dict(payload.get("replacements", {}))
            for new, old in replacements.items():
                if (new not in checks or old not in checks or new == old or
                        checks[old]["status"] != "void" or
                        list(replacements.values()).count(old) != 1):
                    raise ValueError
            exports = {key: dict(value) for key, value in
                       payload.get("positive_pay_exports", {}).items()}
            exported_issues, exported_voids = set(), set()
            for key, receipt in exports.items():
                if (set(receipt) != {"export_id", "account_id", "exported_on", "actor_id", "content",
                                     "sha256", "issue_numbers", "void_numbers", "issue_total",
                                     "void_total"} or receipt["export_id"] != key or
                        hashlib.sha256(receipt["content"].encode("utf-8")).hexdigest() != receipt["sha256"] or
                        _iso_day(receipt["exported_on"]) != receipt["exported_on"] or
                        exported_issues.intersection(receipt["issue_numbers"]) or
                        exported_voids.intersection(receipt["void_numbers"]) or
                        set(receipt["issue_numbers"]) - set(checks) or
                        set(receipt["void_numbers"]) - set(checks)):
                    raise ValueError
                exported_issues.update(receipt["issue_numbers"])
                exported_voids.update(receipt["void_numbers"])
            if exported_voids - exported_issues:
                raise ValueError
            self._checks, self._reprints, self._status_history = checks, reprints, history
            self._sources, self._bank_reconciliations = sources, reconciliations
            self._issue_details, self._print_log, self._layouts = details, print_log, layouts
            self._replacements, self._positive_pay_exports = replacements, exports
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

    def issue(self, number, payee_id, amount, source_id, actor_id, *, issued_on=None,
              account_id=None):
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
        detail = _issue_detail(issued_on, account_id)
        if detail is not None:
            self._issue_details[key] = detail
        self._checks[key] = record
        self._status_history[key] = [{"status": "issued", "actor_id": actor_id.strip(),
                                      "reason": "issued", "source_id": source}]
        self._sources.add(source)
        try:
            self._save()
        except Exception:
            self._checks.pop(key, None)
            self._status_history.pop(key, None)
            self._issue_details.pop(key, None)
            self._sources.discard(source)
            raise
        return MappingProxyType(dict(record))

    def issue_batch(self, checks, *, on_issued=None):
        if not isinstance(checks, (tuple, list)) or not checks:
            raise CheckError("A nonempty check batch is required.")
        if on_issued is not None and not callable(on_issued):
            raise CheckError("Check batch commit callback must be callable.")
        allowed = {"number", "payee_id", "amount", "source_id", "actor_id"}
        optional = {"issued_on", "account_id"}
        original = json.loads(json.dumps(self._payload()))
        try:
            issued = []
            for values in checks:
                if not isinstance(values, dict) or not allowed <= set(values) <= allowed | optional:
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
                detail = _issue_detail(values.get("issued_on"), values.get("account_id"))
                if detail is not None:
                    self._issue_details[key] = detail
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

    # ---- Numbering, printing, designed layouts and positive-pay issue files ----

    def _snapshot(self):
        return json.loads(json.dumps(self._payload()))

    def _commit(self, original):
        try:
            self._save()
        except Exception:
            self._restore(original)
            raise

    @staticmethod
    def _text(value, label):
        if not isinstance(value, str) or not value.strip():
            raise CheckError(f"{label} is required.")
        return value.strip()

    def issue_details(self, number):
        """The issue date and bank account recorded for a check, if any."""
        key = self._number(number)
        if key not in self._checks:
            raise CheckError("Check was not found.")
        detail = self._issue_details.get(key)
        return MappingProxyType(dict(detail)) if detail is not None else None

    def set_issue_details(self, number, *, issued_on, account_id, actor_id):
        """Add the issue date and bank account to an older check that lacks them.

        Once set they never change, because positive-pay files already sent to
        the bank rely on them.
        """
        key = self._number(number)
        self._text(actor_id, "Actor")
        if key not in self._checks:
            raise CheckError("Check was not found.")
        if key in self._issue_details:
            raise CheckError("Check issue details are already recorded and cannot change.")
        detail = _issue_detail(issued_on, account_id)
        if detail is None:
            raise CheckError("A check's issue date and bank account are required.")
        original = self._snapshot()
        self._issue_details[key] = detail
        self._commit(original)
        return MappingProxyType(dict(detail))

    def _numbers_for(self, account_id):
        if account_id is None:
            return list(self._checks)
        account = self._text(account_id, "Bank account")
        return [number for number, detail in self._issue_details.items()
                if detail["account_id"] == account]

    def next_number(self, *, start, account_id=None):
        """Suggest the next check number after the highest numeric one used.

        Zero-padding is kept (``000123`` is followed by ``000124``). ``start``
        is the first number of a new check stock when none have been used.
        """
        first = self._text(start, "Starting check number")
        if not first.isdigit():
            raise CheckError("Check numbers must be digits to be numbered in sequence.")
        used = [number for number in self._numbers_for(account_id) if number.isdigit()]
        if not used:
            return first
        highest = max(used, key=int)
        return str(int(highest) + 1).zfill(len(highest))

    def number_gaps(self, first, last, *, account_id=None):
        """Check numbers in an inclusive range that were never issued or voided.

        Every number used in the range must be accounted for, so a missing one
        points to a lost, destroyed or unrecorded check.
        """
        low, high = self._text(first, "First check number"), self._text(last, "Last check number")
        if not low.isdigit() or not high.isdigit() or int(low) > int(high):
            raise CheckError("Check number range must be digits in ascending order.")
        if int(high) - int(low) > 100_000:
            raise CheckError("Check number range is too large to review at once.")
        used = {int(number) for number in self._numbers_for(account_id) if number.isdigit()}
        width = len(low)
        return tuple(str(value).zfill(width) for value in range(int(low), int(high) + 1)
                     if value not in used)

    def save_layout(self, layout_id, layout, *, actor_id, reason):
        """Save a new revision of a designed check layout; older revisions stay."""
        from .check_printing import CheckPrintError, layout_to_dict
        key = self._text(layout_id, "Layout ID")
        actor, why = self._text(actor_id, "Actor"), self._text(reason, "Layout change reason")
        try:
            values = layout_to_dict(layout)
        except CheckPrintError as error:
            raise CheckError(str(error)) from error
        original = self._snapshot()
        revisions = self._layouts.setdefault(key, [])
        revision = {"revision": len(revisions) + 1, "layout": values,
                    "actor_id": actor, "reason": why}
        revisions.append(revision)
        self._commit(original)
        return MappingProxyType({"layout_id": key, "revision": revision["revision"]})

    def layout(self, layout_id, *, revision=None):
        """Return a saved layout (the latest revision unless one is named)."""
        from .check_printing import layout_from_dict
        key = self._text(layout_id, "Layout ID")
        revisions = self._layouts.get(key)
        if not revisions:
            raise CheckError("Check layout was not found.")
        if revision is None:
            return layout_from_dict(revisions[-1]["layout"])
        if type(revision) is not int or not 1 <= revision <= len(revisions):
            raise CheckError("Check layout revision was not found.")
        return layout_from_dict(revisions[revision - 1]["layout"])

    def layout_history(self, layout_id):
        key = self._text(layout_id, "Layout ID")
        if key not in self._layouts:
            raise CheckError("Check layout was not found.")
        return tuple(MappingProxyType({name: value for name, value in item.items() if name != "layout"})
                     for item in self._layouts[key])

    def record_print(self, numbers, *, print_id, actor_id, pdf, layout_id=None):
        """Record the first printing of issued checks with the printed file's hash.

        A check prints once; printing it again is a reprint and must go through
        ``reprint`` with a reason, or ``reissue`` when the paper was spoiled.
        Repeating the same print ID with the same file returns the same record.
        """
        key = self._text(print_id, "Print ID")
        actor = self._text(actor_id, "Actor")
        if not isinstance(pdf, bytes) or not pdf.startswith(b"%PDF-"):
            raise CheckError("The printed check file must be PDF bytes.")
        digest = hashlib.sha256(pdf).hexdigest()
        if not isinstance(numbers, (tuple, list)) or not numbers:
            raise CheckError("At least one printed check number is required.")
        wanted = [self._number(number) for number in numbers]
        if len(set(wanted)) != len(wanted):
            raise CheckError("A check can appear once in a print run.")
        layout = None if layout_id is None else self._text(layout_id, "Layout ID")
        if layout is not None and layout not in self._layouts:
            raise CheckError("Check layout was not found.")
        candidate = {"print_id": key, "numbers": wanted, "pdf_sha256": digest,
                     "layout_id": layout, "actor_id": actor}
        prior = next((entry for entry in self._print_log if entry["print_id"] == key), None)
        if prior is not None:
            if {**prior, "actor_id": actor} != candidate:
                raise CheckError("Print ID was reused for a different print run.")
            return MappingProxyType(dict(prior))
        printed = {number for entry in self._print_log for number in entry["numbers"]}
        for number in wanted:
            check = self._checks.get(number)
            if check is None:
                raise CheckError(f"Check {number} was not found.")
            if check["status"] != "issued":
                raise CheckError(f"Check {number} is {check['status']} and cannot be printed.")
            if number in printed:
                raise CheckError(f"Check {number} was already printed; record a reprint with a reason.")
        original = self._snapshot()
        self._print_log.append(candidate)
        self._commit(original)
        return MappingProxyType(dict(candidate))

    def print_history(self, number):
        """First print and every reprint of one check, in order."""
        key = self._number(number)
        if key not in self._checks:
            raise CheckError("Check was not found.")
        rows = [MappingProxyType({"event": "print", "print_id": entry["print_id"],
                                  "pdf_sha256": entry["pdf_sha256"], "layout_id": entry["layout_id"],
                                  "actor_id": entry["actor_id"]})
                for entry in self._print_log if key in entry["numbers"]]
        rows.extend(MappingProxyType({"event": "reprint", **item})
                    for item in self._reprints.get(key, ()))
        return tuple(rows)

    def reissue(self, old_number, new_number, *, actor_id, reason, source_id, issued_on=None):
        """Void a spoiled or lost check and issue the same payment on a new number.

        The payee, amount and bank account carry over; both numbers stay in the
        register, linked, so the numbering never has an unexplained gap.
        """
        old, new = self._number(old_number), self._number(new_number)
        actor, why = self._text(actor_id, "Actor"), self._text(reason, "Reissue reason")
        source = self._text(source_id, "Reissue source")
        check = self._checks.get(old)
        if check is None:
            raise CheckError("Check was not found.")
        if check["status"] != "issued":
            raise CheckError("Only an issued, unpaid check can be reissued.")
        if new in self._checks:
            raise CheckError("Check number has already been issued.")
        if source in self._sources:
            raise CheckError("Source record has already been used for a check.")
        prior_detail = self._issue_details.get(old)
        detail = None
        if prior_detail is not None:
            detail = _issue_detail(issued_on if issued_on is not None else prior_detail["issued_on"],
                                   prior_detail["account_id"])
        elif issued_on is not None:
            raise CheckError("Record the original check's issue details before reissuing with a date.")
        original = self._snapshot()
        void_reason = f"Reissued as check {new}: {why}"
        check.update(status="void", status_actor=actor, status_reason=void_reason)
        self._status_history[old].append({"status": "void", "actor_id": actor, "reason": void_reason})
        record = {"number": new, "payee_id": check["payee_id"], "amount": check["amount"],
                  "source_id": source, "issued_by": actor, "status": "issued"}
        self._checks[new] = record
        self._status_history[new] = [{"status": "issued", "actor_id": actor,
                                      "reason": "issued", "source_id": source}]
        self._sources.add(source)
        if detail is not None:
            self._issue_details[new] = detail
        self._replacements[new] = old
        self._commit(original)
        return MappingProxyType(dict(record))

    def replaced_by(self, number):
        """The new check number that reissued this one, if any."""
        key = self._number(number)
        return next((new for new, old in self._replacements.items() if old == key), None)

    @property
    def positive_pay_exports(self):
        return tuple(MappingProxyType({name: value for name, value in receipt.items()
                                       if name != "content"})
                     for _, receipt in sorted(self._positive_pay_exports.items()))

    def positive_pay_export(self, export_id, *, account_id, exported_on, actor_id):
        """Build the next positive-pay issue file for one bank account.

        Lists every check issued on the account that no earlier file sent, and
        a void record for each sent check that has since been voided, so the
        bank refuses it. Checks voided before they were ever sent are left out.
        The file is plain CSV (record_type I or V); the bank's own layout and
        the upload stay outside Aera. Repeating an export ID returns the same
        file.
        """
        key = self._text(export_id, "Export ID")
        account = self._text(account_id, "Bank account")
        actor = self._text(actor_id, "Actor")
        day = _iso_day(exported_on)
        prior = self._positive_pay_exports.get(key)
        if prior is not None:
            if (prior["account_id"], prior["exported_on"]) != (account, day):
                raise CheckError("Export ID was reused for a different positive-pay file.")
            return MappingProxyType(dict(prior))
        unscoped = sorted(number for number, check in self._checks.items()
                          if number not in self._issue_details and check["status"] != "void")
        if unscoped:
            raise CheckError("Record the issue date and bank account for checks "
                             f"{', '.join(unscoped)} before sending positive pay.")
        sent = {number for receipt in self._positive_pay_exports.values()
                for number in receipt["issue_numbers"]}
        voided = {number for receipt in self._positive_pay_exports.values()
                  for number in receipt["void_numbers"]}
        numbers = sorted(self._numbers_for(account))
        issues = [number for number in numbers
                  if number not in sent and self._checks[number]["status"] != "void"
                  and self._issue_details[number]["issued_on"] <= day]
        voids = [number for number in numbers
                 if number in sent and number not in voided and self._checks[number]["status"] == "void"]
        if not issues and not voids:
            raise CheckError("No new issued or voided checks for this account since the last file.")
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(("record_type", "account_id", "check_number", "issued_on", "amount", "payee_id"))
        for record_type, group in (("I", issues), ("V", voids)):
            for number in group:
                check = self._checks[number]
                writer.writerow((record_type, account, number, self._issue_details[number]["issued_on"],
                                 check["amount"], check["payee_id"]))
        content = output.getvalue()

        def total(group):
            return format(sum((Decimal(self._checks[number]["amount"]) for number in group),
                              Decimal("0")), ".2f")
        receipt = {"export_id": key, "account_id": account, "exported_on": day, "actor_id": actor,
                   "content": content, "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                   "issue_numbers": issues, "void_numbers": voids,
                   "issue_total": total(issues), "void_total": total(voids)}
        original = self._snapshot()
        self._positive_pay_exports[key] = receipt
        self._commit(original)
        return MappingProxyType(dict(receipt))
