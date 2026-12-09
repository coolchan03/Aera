"""Non-posting check register, reprint history, and positive-pay records."""
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class CheckError(ValueError):
    pass


def _amount(value):
    if not isinstance(value, str):
        raise CheckError("Check amount must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise CheckError("Check amount is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise CheckError("Check amount must be positive and finite.")
    return format(amount, "f")


class CheckBook:
    def __init__(self):
        self._checks = {}
        self._reprints = {}
        self._status_history = {}
        self._sources = set()

    def issue(self, number, payee_id, amount, source_id, actor_id):
        values = (number, payee_id, source_id, actor_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise CheckError("Check number, payee, source, and actor are required.")
        key = number.strip()
        if key in self._checks:
            raise CheckError("Check number has already been issued.")
        source = source_id.strip()
        if source in self._sources:
            raise CheckError("Source record has already been used for a check.")
        record = {"number": key, "payee_id": payee_id.strip(), "amount": _amount(amount),
                  "source_id": source, "issued_by": actor_id.strip(),
                  "status": "issued"}
        self._checks[key] = record
        self._status_history[key] = [{"status": "issued", "actor_id": actor_id.strip(),
                                     "reason": "issued", "source_id": source}]
        self._sources.add(source)
        return MappingProxyType(dict(record))

    def issue_batch(self, checks, *, on_issued=None):
        """Issue a check batch, optionally committing a linked record atomically."""
        if not isinstance(checks, (tuple, list)) or not checks:
            raise CheckError("A nonempty check batch is required.")
        if on_issued is not None and not callable(on_issued):
            raise CheckError("Check batch commit callback must be callable.")
        allowed = {"number", "payee_id", "amount", "source_id", "actor_id"}
        original_checks = dict(self._checks)
        original_reprints = dict(self._reprints)
        original_history = {key: list(value) for key, value in self._status_history.items()}
        original_sources = set(self._sources)
        try:
            issued = []
            for values in checks:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise CheckError("Check batch fields are invalid.")
                issued.append(self.issue(values["number"], values["payee_id"], values["amount"],
                                         values["source_id"], values["actor_id"]))
            if on_issued is not None:
                on_issued(tuple(issued))
        except Exception:
            self._checks = original_checks
            self._reprints = original_reprints
            self._status_history = original_history
            self._sources = original_sources
            raise
        return tuple(issued)

    @staticmethod
    def _number(value):
        if not isinstance(value, str) or not value.strip():
            raise CheckError("Check number is required.")
        return value.strip()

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
        check.update(status=status_key, status_actor=actor_id.strip(), status_reason=reason.strip())
        transition = {"status": status_key, "actor_id": actor_id.strip(), "reason": reason.strip()}
        if source is not None:
            transition["source_id"] = source
            self._sources.add(source)
        self._status_history[key].append(transition)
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
        return tuple(MappingProxyType(dict(self._checks[number]))
                     for number in sorted(self._checks))

    def status_history(self, number):
        key = self._number(number)
        if key not in self._checks:
            raise CheckError("Check was not found.")
        return tuple(MappingProxyType(dict(item)) for item in self._status_history[key])
