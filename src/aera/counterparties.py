"""Customer/vendor master records and source-backed 1099 eligibility."""
from dataclasses import dataclass
from datetime import date


class CounterpartyError(ValueError):
    pass


@dataclass(frozen=True)
class Counterparty:
    counterparty_id: str
    name: str
    kind: str
    w9_status: str
    w9_source_id: str | None = None
    w9_received_on: date | None = None


class CounterpartyBook:
    def __init__(self):
        self._records = {}
        self._w9_sources = set()
        self._w9_history = {}

    def add(self, counterparty_id, name, kind):
        if not isinstance(counterparty_id, str) or not counterparty_id.strip() or not isinstance(name, str) or not name.strip():
            raise CounterpartyError("Counterparty ID and name are required.")
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind_key not in {"customer", "vendor"}:
            raise CounterpartyError("Counterparty kind must be customer or vendor.")
        counterparty_key = counterparty_id.strip()
        if counterparty_key in self._records:
            raise CounterpartyError("Counterparty ID already exists.")
        record = Counterparty(counterparty_key, name.strip(), kind_key, "missing")
        self._records[record.counterparty_id] = record
        self._w9_history[record.counterparty_id] = ()
        return record

    def record_w9(self, counterparty_id, source_id, received_on):
        counterparty_key = counterparty_id.strip() if isinstance(counterparty_id, str) else counterparty_id
        record = self._records.get(counterparty_key)
        if record is None or record.kind != "vendor":
            raise CounterpartyError("W-9 evidence requires an existing vendor.")
        if record.w9_status == "available":
            raise CounterpartyError("W-9 evidence already exists for this vendor.")
        if not isinstance(source_id, str) or not source_id.strip() or not isinstance(received_on, str):
            raise CounterpartyError("W-9 source and date are required.")
        try:
            received = date.fromisoformat(received_on)
        except ValueError as error:
            raise CounterpartyError("W-9 date is invalid.") from error
        source_key = source_id.strip()
        if source_key in self._w9_sources:
            raise CounterpartyError("W-9 source ID was already recorded.")
        updated = Counterparty(record.counterparty_id, record.name, record.kind, "available",
                               source_key, received)
        self._records[counterparty_key] = updated
        self._w9_sources.add(source_key)
        self._w9_history[counterparty_key] = self._w9_history[counterparty_key] + (updated,)
        return updated

    def record_w9_batch(self, records):
        """Record multiple initial vendor W-9 records atomically."""
        if not isinstance(records, (tuple, list)) or not records:
            raise CounterpartyError("A nonempty W-9 batch is required.")
        allowed = {"counterparty_id", "source_id", "received_on"}
        original_records = dict(self._records)
        original_sources = set(self._w9_sources)
        original_history = dict(self._w9_history)
        try:
            recorded = []
            for values in records:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise CounterpartyError("W-9 batch fields are invalid.")
                recorded.append(self.record_w9(values["counterparty_id"], values["source_id"],
                                               values["received_on"]))
        except Exception:
            self._records = original_records
            self._w9_sources = original_sources
            self._w9_history = original_history
            raise
        return tuple(recorded)

    def amend_w9(self, counterparty_id, source_id, received_on):
        counterparty_key = counterparty_id.strip() if isinstance(counterparty_id, str) else counterparty_id
        record = self._records.get(counterparty_key)
        if record is None or record.kind != "vendor" or record.w9_status != "available":
            raise CounterpartyError("An existing vendor W-9 is required for amendment.")
        if not isinstance(source_id, str) or not source_id.strip() or not isinstance(received_on, str):
            raise CounterpartyError("W-9 source and date are required.")
        try:
            received = date.fromisoformat(received_on)
        except ValueError as error:
            raise CounterpartyError("W-9 date is invalid.") from error
        if record.w9_received_on is not None and received < record.w9_received_on:
            raise CounterpartyError("W-9 amendments must be chronological.")
        source_key = source_id.strip()
        if source_key in self._w9_sources:
            raise CounterpartyError("W-9 source ID was already recorded.")
        updated = Counterparty(record.counterparty_id, record.name, record.kind, "available",
                               source_key, received)
        self._records[counterparty_key] = updated
        self._w9_sources.add(source_key)
        self._w9_history[counterparty_key] = self._w9_history[counterparty_key] + (updated,)
        return updated

    def w9_history(self, counterparty_id):
        key = counterparty_id.strip() if isinstance(counterparty_id, str) else counterparty_id
        if key not in self._records:
            raise CounterpartyError("Counterparty was not found.")
        return tuple(self._w9_history[key])

    def is_1099_eligible(self, counterparty_id):
        key = counterparty_id.strip() if isinstance(counterparty_id, str) else counterparty_id
        record = self._records.get(key)
        if record is None:
            raise CounterpartyError("Counterparty was not found.")
        return record.kind == "vendor" and record.w9_status == "available"

    def list(self, *, kind=None):
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind is not None and kind_key not in {"customer", "vendor"}:
            raise CounterpartyError("Counterparty kind must be customer or vendor.")
        records = (record for record in self._records.values()
                   if kind_key is None or record.kind == kind_key)
        return tuple(sorted(records, key=lambda record: (record.name.casefold(), record.counterparty_id)))

    def eligible_1099_vendors(self):
        return tuple(record for record in self.list(kind="vendor")
                     if record.w9_status == "available")
