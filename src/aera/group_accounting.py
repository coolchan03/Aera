"""Strict intercompany and consolidation records without mutating entity books."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class GroupAccountingError(ValueError):
    pass


def _money(value, label):
    if not isinstance(value, str):
        raise GroupAccountingError(f"{label} must be an exact decimal string.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise GroupAccountingError(f"{label} is invalid.") from error
    if not number.is_finite():
        raise GroupAccountingError(f"{label} must be finite.")
    return number


def _nonnegative(value, label):
    number = _money(value, label)
    if number < 0:
        raise GroupAccountingError(f"{label} must be nonnegative and finite.")
    return number


@dataclass(frozen=True)
class IntercompanyEntry:
    entry_id: str
    source_entity: str
    target_entity: str
    amount: str
    currency: str
    entry_date: date
    source_id: str


class GroupAccountingBook:
    def __init__(self):
        self._entries = {}
        self._sources = set()
        self._elimination_sources = set()
        self._reconciled_entries = set()
        self._reconciliations = []
        self._eliminations = []
        self._elimination_reversals = {}

    @property
    def entries(self):
        return tuple(self._entries[key] for key in sorted(self._entries))

    @property
    def reconciliation_history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._reconciliations)

    @property
    def elimination_history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._eliminations)

    @property
    def elimination_reversals(self):
        return tuple(MappingProxyType(dict(self._elimination_reversals[key]))
                     for key in sorted(self._elimination_reversals))

    @staticmethod
    def _entry_key(entry_id):
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise GroupAccountingError("Intercompany entry ID is required.")
        return entry_id.strip()

    def record(self, entry_id, source_entity, target_entity, amount, currency, entry_date, source_id):
        values = (entry_id, source_entity, target_entity, currency, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise GroupAccountingError("Intercompany identities and currency are required.")
        entry_key = self._entry_key(entry_id)
        source_key = source_id.strip()
        if entry_key in self._entries or source_key in self._sources:
            raise GroupAccountingError("Intercompany entry ID already exists.")
        source_entity_key, target_entity_key = source_entity.strip(), target_entity.strip()
        if source_entity_key == target_entity_key or not isinstance(entry_date, date):
            raise GroupAccountingError("Intercompany entity or date is invalid.")
        if not isinstance(currency, str) or len(currency.strip()) != 3 or not currency.strip().isupper():
            raise GroupAccountingError("Intercompany currency must be an uppercase ISO code.")
        entry = IntercompanyEntry(entry_key, source_entity_key, target_entity_key,
                                  format(_nonnegative(amount, "Amount"), "f"),
                                  currency.strip(), entry_date, source_key)
        self._entries[entry_key] = entry
        self._sources.add(source_key)
        return entry

    def record_batch(self, entries):
        """Record multiple intercompany entries atomically."""
        if not isinstance(entries, (tuple, list)) or not entries:
            raise GroupAccountingError("A nonempty intercompany entry batch is required.")
        allowed = {"entry_id", "source_entity", "target_entity", "amount", "currency",
                   "entry_date", "source_id"}
        original_entries = dict(self._entries)
        original_sources = set(self._sources)
        try:
            recorded = []
            for values in entries:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise GroupAccountingError("Intercompany batch fields are invalid.")
                recorded.append(self.record(values["entry_id"], values["source_entity"],
                                            values["target_entity"], values["amount"],
                                            values["currency"], values["entry_date"],
                                            values["source_id"]))
        except Exception:
            self._entries = original_entries
            self._sources = original_sources
            raise
        return tuple(recorded)

    def reconcile(self, entry_id, reciprocal_entry_id):
        first_key = self._entry_key(entry_id)
        second_key = self._entry_key(reciprocal_entry_id)
        first, second = self._entries.get(first_key), self._entries.get(second_key)
        if first is None or second is None or first.entry_id == second.entry_id:
            raise GroupAccountingError("Intercompany entries were not found or are identical.")
        if first.entry_id in self._reconciled_entries or second.entry_id in self._reconciled_entries:
            raise GroupAccountingError("Intercompany entry was already reconciled.")
        if (first.source_entity, first.target_entity) != (second.target_entity, second.source_entity):
            raise GroupAccountingError("Intercompany entities are not reciprocal.")
        if first.amount != second.amount or first.currency != second.currency:
            raise GroupAccountingError("Intercompany amounts or currencies do not reconcile.")
        self._reconciled_entries.update((first.entry_id, second.entry_id))
        result = {"status": "reconciled", "entry_ids": (first.entry_id, second.entry_id),
                  "source_ids": (first.source_id, second.source_id), "currency": first.currency,
                  "amount": first.amount}
        self._reconciliations.append(dict(result))
        return MappingProxyType(result)

    def unmatched(self):
        """Return intercompany entries that still lack a reciprocal match."""
        return tuple(self._entries[key] for key in sorted(self._entries)
                     if key not in self._reconciled_entries)

    def consolidate(self, entity_accounts, eliminations=()):
        if not isinstance(entity_accounts, dict) or not entity_accounts:
            raise GroupAccountingError("Consolidation requires entity account mappings.")
        totals = {}
        account_spellings = {}
        entity_spellings = {}
        for entity, accounts in entity_accounts.items():
            if not isinstance(entity, str) or not entity.strip() or not isinstance(accounts, dict):
                raise GroupAccountingError("Constituent entity data is invalid.")
            entity_key = entity.strip()
            if entity_key in entity_spellings and entity_spellings[entity_key] != entity:
                raise GroupAccountingError("Constituent entity IDs collide after normalization.")
            entity_spellings[entity_key] = entity
            for account, amount in accounts.items():
                if not isinstance(account, str) or not account.strip():
                    raise GroupAccountingError("Consolidated account ID is required.")
                value = _money(amount, "Constituent amount")
                account_key = account.strip()
                if account_key in account_spellings and account_spellings[account_key] != account:
                    raise GroupAccountingError("Constituent account IDs collide after normalization.")
                account_spellings[account_key] = account
                totals[account_key] = totals.get(account_key, Decimal("0")) + value
        normalized_eliminations = []
        elimination_sources = set()
        for item in eliminations:
            if (not isinstance(item, dict) or set(item) != {"account", "amount", "source_id", "approved"} or
                    item["approved"] is not True or not isinstance(item["account"], str) or
                    not item["account"].strip() or not isinstance(item["source_id"], str) or
                    not item["source_id"].strip()):
                raise GroupAccountingError("Eliminations require approved source-backed records.")
            value = _nonnegative(item["amount"], "Elimination amount")
            account = item["account"].strip()
            if account not in totals:
                raise GroupAccountingError("Elimination account is absent from constituent books.")
            source_key = item["source_id"].strip()
            if (source_key in elimination_sources or source_key in self._elimination_sources or
                    source_key in self._sources):
                raise GroupAccountingError("Elimination source ID was already recorded.")
            elimination_sources.add(source_key)
            totals[account] = totals.get(account, Decimal("0")) - value
            normalized_eliminations.append(MappingProxyType({"account": account, "amount": format(value, "f"),
                                                             "source_id": source_key, "approved": True}))
        self._elimination_sources.update(elimination_sources)
        self._sources.update(elimination_sources)
        self._eliminations.extend(normalized_eliminations)
        return MappingProxyType({
            "accounts": MappingProxyType({account: format(value, "f") for account, value in totals.items()}),
            "eliminations": tuple(normalized_eliminations),
            "entities": tuple(sorted(entity_spellings)),
        })

    def reverse_elimination(self, source_id, reversal_source_id):
        if (not isinstance(source_id, str) or not source_id.strip() or
                not isinstance(reversal_source_id, str) or not reversal_source_id.strip()):
            raise GroupAccountingError("Elimination and reversal source IDs are required.")
        source_key, reversal_key = source_id.strip(), reversal_source_id.strip()
        if source_key in self._elimination_reversals:
            raise GroupAccountingError("Elimination was already reversed.")
        if source_key not in {item["source_id"] for item in self._eliminations}:
            raise GroupAccountingError("Elimination was not found.")
        if reversal_key in self._elimination_sources or reversal_key in self._sources:
            raise GroupAccountingError("Elimination reversal source ID was already recorded.")
        original = next(item for item in self._eliminations if item["source_id"] == source_key)
        reversal = {"account": original["account"], "amount": original["amount"],
                    "source_id": source_key, "reversal_source_id": reversal_key,
                    "approved": True}
        self._elimination_reversals[source_key] = reversal
        self._elimination_sources.add(reversal_key)
        self._sources.add(reversal_key)
        return MappingProxyType(dict(reversal))
