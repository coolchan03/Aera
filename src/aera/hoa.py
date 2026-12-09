"""Scoped source-backed HOA assessments, owner balances, and reserves."""
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class HoaError(ValueError):
    pass


def _money(value, label):
    if not isinstance(value, str):
        raise HoaError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise HoaError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise HoaError(f"{label} must be positive and finite.")
    return amount


class HoaBook:
    def __init__(self):
        self._owners = {}
        self._assessments = {}
        self._payments = []
        self._payment_reversals = {}
        self._reserve_transfers = []
        self._payment_sources = set()
        self._sources = set()
        self._transfer_ids = set()
        self._reserve_balance = Decimal("0")
        self._reserve_sources = set()

    @property
    def owners(self):
        return tuple(MappingProxyType({"owner_id": key, "unit": self._owners[key]})
                     for key in sorted(self._owners))

    @property
    def assessments(self):
        return tuple(MappingProxyType(dict(self._assessments[key]))
                     for key in sorted(self._assessments))

    @property
    def payments(self):
        return tuple(MappingProxyType(dict(item)) for item in self._payments)

    @property
    def payment_reversals(self):
        return tuple(MappingProxyType(dict(self._payment_reversals[key]))
                     for key in sorted(self._payment_reversals))

    @property
    def reserve_transfers(self):
        return tuple(MappingProxyType(dict(item)) for item in self._reserve_transfers)

    def add_owner(self, owner_id, unit):
        if not all(isinstance(value, str) and value.strip() for value in (owner_id, unit)):
            raise HoaError("Owner ID and unit are required.")
        key = owner_id.strip()
        if key in self._owners:
            raise HoaError("Owner ID already exists.")
        self._owners[key] = unit.strip()
        return MappingProxyType({"owner_id": key, "unit": self._owners[key]})

    def assess(self, assessment_id, owner_id, amount, source_id):
        values = (assessment_id, owner_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise HoaError("Assessment, owner, and source IDs are required.")
        assessment_key, owner_key = assessment_id.strip(), owner_id.strip()
        if owner_key not in self._owners or assessment_key in self._assessments:
            raise HoaError("Owner was not found or assessment ID already exists.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise HoaError("HOA source ID was already recorded.")
        value = _money(amount, "Assessment amount")
        record = {"assessment_id": assessment_key, "owner_id": owner_key, "amount": format(value, "f"),
                  "balance": format(value, "f"), "source_id": source_key}
        self._assessments[assessment_key] = record
        self._sources.add(source_key)
        return MappingProxyType(dict(record))

    def record_payment(self, assessment_id, amount, source_id):
        key = assessment_id.strip() if isinstance(assessment_id, str) else assessment_id
        record = self._assessments.get(key)
        if record is None:
            raise HoaError("Assessment was not found.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise HoaError("Payment source ID is required.")
        source_key = source_id.strip()
        if source_key in self._payment_sources or source_key in self._sources:
            raise HoaError("Payment source ID was already recorded.")
        value = _money(amount, "Payment amount")
        balance = Decimal(record["balance"])
        if value > balance:
            raise HoaError("Payment exceeds assessment balance.")
        record["balance"] = format(balance - value, "f")
        self._payment_sources.add(source_key)
        self._sources.add(source_key)
        payment = {"assessment_id": key, "owner_id": record["owner_id"],
                   "amount": format(value, "f"), "balance": record["balance"],
                   "source_id": source_key}
        self._payments.append(payment)
        return MappingProxyType(dict(payment))

    def record_payment_batch(self, payments):
        """Record multiple assessment payments atomically."""
        if not isinstance(payments, (tuple, list)) or not payments:
            raise HoaError("A nonempty payment batch is required.")
        allowed = {"assessment_id", "amount", "source_id"}
        original_assessments = {key: dict(value) for key, value in self._assessments.items()}
        original_payments = list(self._payments)
        original_payment_sources = set(self._payment_sources)
        original_sources = set(self._sources)
        try:
            recorded = []
            for values in payments:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise HoaError("HOA payment batch fields are invalid.")
                recorded.append(self.record_payment(values["assessment_id"], values["amount"],
                                                    values["source_id"]))
        except Exception:
            self._assessments = original_assessments
            self._payments = original_payments
            self._payment_sources = original_payment_sources
            self._sources = original_sources
            raise
        return tuple(recorded)

    def transfer_to_reserve(self, transfer_id, amount, source_id):
        if not isinstance(transfer_id, str) or not transfer_id.strip() or not isinstance(source_id, str) or not source_id.strip():
            raise HoaError("Reserve transfer and source IDs are required.")
        source_key = source_id.strip()
        transfer_key = transfer_id.strip()
        if transfer_key in self._transfer_ids or source_key in self._reserve_sources or source_key in self._sources:
            raise HoaError("Reserve source ID was already recorded.")
        value = _money(amount, "Reserve transfer amount")
        self._reserve_balance += value
        self._reserve_sources.add(source_key)
        self._sources.add(source_key)
        self._transfer_ids.add(transfer_key)
        transfer = {"transfer_id": transfer_key, "amount": format(value, "f"),
                    "reserve_balance": format(self._reserve_balance, "f"), "source_id": source_key}
        self._reserve_transfers.append(transfer)
        return MappingProxyType(dict(transfer))

    def reverse_payment(self, source_id, reversal_source_id):
        if not isinstance(source_id, str) or not source_id.strip():
            raise HoaError("Payment source ID is required.")
        if not isinstance(reversal_source_id, str) or not reversal_source_id.strip():
            raise HoaError("Payment reversal source ID is required.")
        source_key, reversal_key = source_id.strip(), reversal_source_id.strip()
        if source_key in self._payment_reversals:
            raise HoaError("Payment was already reversed.")
        if any(item["source_id"] == reversal_key for item in self._payments) or reversal_key in self._sources:
            raise HoaError("Payment reversal source ID was already recorded.")
        payment = next((item for item in self._payments if item["source_id"] == source_key), None)
        if payment is None:
            raise HoaError("Payment was not found.")
        assessment = self._assessments[payment["assessment_id"]]
        restored = Decimal(assessment["balance"]) + Decimal(payment["amount"])
        if restored > Decimal(assessment["amount"]):
            raise HoaError("Payment reversal exceeds the original assessment amount.")
        assessment["balance"] = format(restored, "f")
        reversal = {"assessment_id": payment["assessment_id"], "owner_id": payment["owner_id"],
                    "source_id": source_key, "reversal_source_id": reversal_key,
                    "amount": payment["amount"], "balance": assessment["balance"]}
        self._payment_reversals[source_key] = reversal
        self._sources.add(reversal_key)
        return MappingProxyType(dict(reversal))

    def owner_balances(self, owner_id=None):
        if owner_id is not None and (not isinstance(owner_id, str) or not owner_id.strip()):
            raise HoaError("Owner ID filter is invalid.")
        selected = owner_id.strip() if isinstance(owner_id, str) else None
        if selected is not None and selected not in self._owners:
            raise HoaError("Owner was not found.")
        totals = {key: {"balance": Decimal("0"), "source_ids": []}
                  for key in self._owners if selected is None or key == selected}
        for record in self._assessments.values():
            if record["owner_id"] in totals:
                row = totals[record["owner_id"]]
                row["balance"] += Decimal(record["balance"])
                row["source_ids"].append(record["source_id"])
                row["source_ids"].extend(payment["source_id"] for payment in self._payments
                                         if payment["assessment_id"] == record["assessment_id"])
                row["source_ids"].extend(reversal["reversal_source_id"] for reversal in self._payment_reversals.values()
                                         if reversal["assessment_id"] == record["assessment_id"])
        return MappingProxyType({key: MappingProxyType({
            "balance": format(row["balance"], "f"),
            "source_ids": tuple(sorted(set(row["source_ids"])))})
            for key, row in sorted(totals.items())})

    def reserve_summary(self):
        return MappingProxyType({"reserve_balance": format(self._reserve_balance, "f"),
                                 "transfer_count": len(self._transfer_ids),
                                 "source_ids": tuple(item["source_id"] for item in self._reserve_transfers)})
