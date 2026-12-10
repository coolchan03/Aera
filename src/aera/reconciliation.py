"""Bank statement reconciliation evidence and matching records."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from uuid import UUID, uuid4


class ReconciliationError(ValueError):
    pass


def _money(value):
    if not isinstance(value, str):
        raise ReconciliationError("Amounts must be exact decimal strings.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ReconciliationError("Amount is invalid.") from error
    if not result.is_finite():
        raise ReconciliationError("Amount must be finite.")
    return result


def _fmt(value):
    return format(value, "f")


@dataclass(frozen=True)
class Statement:
    statement_id: str
    account_id: str
    statement_date: date
    beginning: str
    expected_end: str
    source_id: str | None = None


@dataclass(frozen=True)
class ReconciliationResult:
    statement_id: str
    status: str
    calculated_end: str
    expected_end: str
    difference: str
    missing_source_ids: tuple = ()


class ReconciliationBook:
    def __init__(self):
        self._statements = {}
        self._matches = {}
        self._sources = set()
        self._history = []
        self._finished = {}

    @staticmethod
    def _statement_key(statement_id):
        try:
            identity = UUID(statement_id)
            if not identity.int:
                raise ReconciliationError("Statement ID cannot be the zero UUID.")
            return str(identity)
        except (TypeError, ValueError, AttributeError) as error:
            raise ReconciliationError("Statement ID is invalid.") from error

    @property
    def statements(self):
        return tuple(self._statements[key] for key in sorted(self._statements))

    @property
    def history(self):
        return tuple(self._history)

    def start(self, account_id, statement_date, beginning, expected_end, source_id=None):
        if not isinstance(account_id, str) or not account_id.strip() or type(statement_date) is not date:
            raise ReconciliationError("Account and statement date are required.")
        account_key = account_id.strip()
        if any(item.account_id == account_key and item.statement_date == statement_date
               for item in self._statements.values()):
            raise ReconciliationError("A statement already exists for this account and date.")
        beginning_value = _money(beginning)
        expected_value = _money(expected_end)
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if source_id is not None and (not isinstance(source_id, str) or not source_key):
            raise ReconciliationError("Statement source ID must be nonempty when supplied.")
        if source_key is not None and source_key in self._sources:
            raise ReconciliationError("Statement source ID was already recorded.")
        statement = Statement(str(uuid4()), account_key, statement_date, _fmt(beginning_value),
                              _fmt(expected_value),
                              source_key)
        self._statements[statement.statement_id] = statement
        self._matches[statement.statement_id] = []
        if source_key is not None:
            self._sources.add(source_key)
        return statement

    def match(self, statement_id, transaction_id, amount, source_id):
        statement_id = self._statement_key(statement_id)
        if statement_id not in self._statements:
            raise ReconciliationError("Statement was not found.")
        if statement_id in self._finished:
            raise ReconciliationError("Finished statements cannot be modified.")
        if not isinstance(transaction_id, str) or not transaction_id.strip() or not isinstance(source_id, str) or not source_id.strip():
            raise ReconciliationError("Transaction and source IDs are required.")
        transaction_key = transaction_id.strip()
        if any(transaction == transaction_key for transaction, _, _ in self._matches[statement_id]):
            raise ReconciliationError("Transaction was already matched in this statement.")
        if source_id.strip() in self._sources:
            raise ReconciliationError("Bank source row was already matched.")
        value = _money(amount)
        self._matches[statement_id].append((transaction_key, value, source_id.strip()))
        self._sources.add(source_id.strip())

    def match_batch(self, statement_id, matches):
        """Match multiple bank rows atomically within one statement."""
        if not isinstance(matches, (tuple, list)) or not matches:
            raise ReconciliationError("A nonempty match batch is required.")
        allowed = {"transaction_id", "amount", "source_id"}
        key = self._statement_key(statement_id)
        if key not in self._statements:
            raise ReconciliationError("Statement was not found.")
        original_matches = list(self._matches[key])
        original_sources = set(self._sources)
        try:
            for values in matches:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise ReconciliationError("Match batch fields are invalid.")
                self.match(key, values["transaction_id"], values["amount"], values["source_id"])
        except Exception:
            self._matches[key] = original_matches
            self._sources = original_sources
            raise
        return self.matches(key)[-len(matches):]

    def finish(self, statement_id, expected_source_ids=None):
        statement_id = self._statement_key(statement_id)
        statement = self._statements.get(statement_id)
        if statement is None:
            raise ReconciliationError("Statement was not found.")
        if statement_id in self._finished:
            return self._finished[statement_id]
        missing = self._missing_sources(statement_id, expected_source_ids)
        calculated = _money(statement.beginning) + sum((amount for _, amount, _ in self._matches[statement_id]), Decimal("0"))
        expected = _money(statement.expected_end)
        difference = calculated - expected
        status = "reconciled" if difference == 0 else "unreconciled"
        if missing:
            status = "incomplete"
        result = ReconciliationResult(statement_id, status, _fmt(calculated),
                                      statement.expected_end, _fmt(difference), missing)
        self._history.append(result)
        self._finished[statement_id] = result
        return result

    def check_completeness(self, statement_id, expected_source_ids):
        statement_id = self._statement_key(statement_id)
        if statement_id not in self._statements:
            raise ReconciliationError("Statement was not found.")
        if not isinstance(expected_source_ids, (tuple, list)):
            raise ReconciliationError("Expected source IDs must be a list or tuple.")
        missing = self._missing_sources(statement_id, expected_source_ids)
        matched = {source_id for _, _, source_id in self._matches[statement_id]}
        expected = tuple(dict.fromkeys(source_id.strip() for source_id in expected_source_ids))
        return MappingProxyType({"statement_id": statement_id, "complete": not missing,
                                 "expected_count": len(expected),
                                 "matched_count": len(matched & set(expected)),
                                 "missing_source_ids": missing})

    def matches(self, statement_id):
        statement_id = self._statement_key(statement_id)
        if statement_id not in self._statements:
            raise ReconciliationError("Statement was not found.")
        return tuple(MappingProxyType({"transaction_id": transaction_id, "amount": _fmt(amount),
                                       "source_id": source_id})
                     for transaction_id, amount, source_id in self._matches[statement_id])

    def transaction_change_impact(self, transaction_id):
        """Disclose every statement whose matched ledger transaction would change."""
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise ReconciliationError("Transaction identity is required for impact review.")
        target = transaction_id.strip()
        impacts = []
        for statement_id in sorted(
                self._statements,
                key=lambda identity: (self._statements[identity].statement_date, identity)):
            statement = self._statements[statement_id]
            for matched_id, amount, _ in self._matches[statement_id]:
                if matched_id != target:
                    continue
                result = self._finished.get(statement_id)
                impacts.append(MappingProxyType({
                    "statement_id": statement_id,
                    "account_id": statement.account_id,
                    "statement_date": statement.statement_date.isoformat(),
                    "status": result.status if result is not None else "in_progress",
                    "matched_amount": _fmt(amount),
                    "requires_review": True,
                }))
        return tuple(impacts)

    def _missing_sources(self, statement_id, expected_source_ids):
        if expected_source_ids is None:
            return ()
        if not isinstance(expected_source_ids, (tuple, list)) or any(
                not isinstance(source_id, str) or not source_id.strip()
                for source_id in expected_source_ids):
            raise ReconciliationError("Expected source IDs must be nonempty strings.")
        matched = {source_id for _, _, source_id in self._matches[statement_id]}
        expected = tuple(dict.fromkeys(source_id.strip() for source_id in expected_source_ids))
        return tuple(source_id for source_id in expected if source_id not in matched)
