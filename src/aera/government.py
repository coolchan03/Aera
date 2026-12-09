"""Scoped governmental-fund and government-wide reconciliation records."""
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class GovernmentError(ValueError):
    pass


def _money(value):
    if not isinstance(value, str):
        raise GovernmentError("Government amounts must be exact decimal strings.")
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise GovernmentError("Government amount is invalid.") from error
    if not number.is_finite():
        raise GovernmentError("Government amount must be finite.")
    return number


class GovernmentBook:
    def __init__(self):
        self._funds = {}
        self._activities = {}
        self._sources = set()
        self._conversion_sources = set()
        self._reconciliations = []
        self._reconciled_funds = set()

    @property
    def reconciliation_history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._reconciliations)

    @property
    def funds(self):
        return tuple(self._funds[key] for key in sorted(self._funds))

    @property
    def activities(self):
        return tuple(MappingProxyType(dict(self._activities[key]))
                     for key in sorted(self._activities))

    def add_fund(self, fund_id, name, fund_type):
        if not all(isinstance(value, str) and value.strip() for value in (fund_id, name)):
            raise GovernmentError("Fund ID and name are required.")
        fund_type_key = fund_type.strip() if isinstance(fund_type, str) else fund_type
        if fund_type_key not in {"governmental", "proprietary", "fiduciary"}:
            raise GovernmentError("Government fund type is unsupported.")
        key = fund_id.strip()
        if key in self._funds:
            raise GovernmentError("Fund ID already exists.")
        self._funds[key] = MappingProxyType({"fund_id": key, "name": name.strip(),
                                             "fund_type": fund_type_key, "basis": "modified_accrual" if fund_type_key == "governmental" else "accrual"})
        return self._funds[key]

    def record_activity(self, activity_id, fund_id, account, amount, source_id):
        values = (activity_id, fund_id, account, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise GovernmentError("Activity, fund, account, and source IDs are required.")
        activity_key, fund_key = activity_id.strip(), fund_id.strip()
        source_key = source_id.strip()
        if (fund_key not in self._funds or activity_key in self._activities or
                source_key in self._sources):
            raise GovernmentError("Fund was not found or activity ID already exists.")
        value = _money(amount)
        record = {"activity_id": activity_key, "fund_id": fund_key, "account": account.strip(),
                  "amount": format(value, "f"), "source_id": source_key}
        self._activities[activity_key] = record
        self._sources.add(source_key)
        return MappingProxyType(dict(record))

    def record_activity_batch(self, activities):
        """Record multiple governmental activities atomically."""
        if not isinstance(activities, (tuple, list)) or not activities:
            raise GovernmentError("A nonempty activity batch is required.")
        allowed = {"activity_id", "fund_id", "account", "amount", "source_id"}
        original_activities = dict(self._activities)
        original_sources = set(self._sources)
        try:
            recorded = []
            for values in activities:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise GovernmentError("Government activity batch fields are invalid.")
                recorded.append(self.record_activity(values["activity_id"], values["fund_id"],
                                                     values["account"], values["amount"],
                                                     values["source_id"]))
        except Exception:
            self._activities = original_activities
            self._sources = original_sources
            raise
        return tuple(recorded)

    def reconcile_government_wide(self, fund_id, government_wide_accounts, conversion_source_id):
        fund_key = fund_id.strip() if isinstance(fund_id, str) else fund_id
        if fund_key not in self._funds:
            raise GovernmentError("Fund was not found.")
        if fund_key in self._reconciled_funds:
            raise GovernmentError("Fund activity was already reconciled.")
        if not isinstance(conversion_source_id, str) or not conversion_source_id.strip() or not isinstance(government_wide_accounts, dict):
            raise GovernmentError("Government-wide conversion evidence is required.")
        fund_totals = {}
        source_ids = []
        for activity in self._activities.values():
            if activity["fund_id"] != fund_key:
                continue
            fund_totals[activity["account"]] = fund_totals.get(activity["account"], Decimal("0")) + Decimal(activity["amount"])
            source_ids.append(activity["source_id"])
        converted = {}
        for account, amount in government_wide_accounts.items():
            if not isinstance(account, str) or not account.strip():
                raise GovernmentError("Government-wide account IDs are required.")
            account_key = account.strip()
            if account_key in converted:
                raise GovernmentError("Government-wide account IDs collide after normalization.")
            converted[account_key] = _money(amount)
        if set(converted) != set(fund_totals) or any(converted[key] != fund_totals[key] for key in fund_totals):
            raise GovernmentError("Government-wide conversion does not reconcile to fund activity.")
        conversion_source = conversion_source_id.strip()
        if conversion_source in self._sources or conversion_source in self._conversion_sources:
            raise GovernmentError("Conversion source ID was already recorded.")
        self._conversion_sources.add(conversion_source)
        self._reconciled_funds.add(fund_key)
        source_ids.append(conversion_source)
        result = {"status": "reconciled", "fund_id": fund_key,
                  "source_ids": tuple(source_ids), "basis": self._funds[fund_key]["basis"]}
        self._reconciliations.append(dict(result))
        return MappingProxyType(result)
