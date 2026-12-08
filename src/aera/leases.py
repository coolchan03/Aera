"""Explicit lease-policy records; unsupported treatments fail closed."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


class LeaseError(ValueError):
    pass


@dataclass(frozen=True)
class LeasePolicyRecord:
    lease_id: str
    commencement: date
    status: str
    policy_id: str | None
    reason: str | None
    source_id: str


def _money(value):
    if not isinstance(value, str):
        raise LeaseError("Lease payment must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise LeaseError("Lease payment is invalid.") from error
    if not amount.is_finite() or amount <= 0:
        raise LeaseError("Lease payment must be positive and finite.")
    return format(amount, "f")


class LeaseBook:
    def __init__(self):
        self._leases = {}
        self._payments = {}
        self._modifications = {}
        self._terminations = {}
        self._sources = set()

    @staticmethod
    def _lease_key(lease_id):
        if not isinstance(lease_id, str) or not lease_id.strip():
            raise LeaseError("Lease ID is required.")
        return lease_id.strip()

    @property
    def leases(self):
        return tuple(self._leases[key] for key in sorted(self._leases))

    def _source_in_use(self, lease_id, source_id):
        if self._leases[lease_id].source_id == source_id:
            return True
        if any(row["source_id"] == source_id for row in self._payments.get(lease_id, ())):
            return True
        if any(row["source_id"] == source_id for row in self._modifications.get(lease_id, ())):
            return True
        return self._terminations.get(lease_id, {}).get("source_id") == source_id

    def record(self, *, lease_id, commencement, source_id, supported=False, policy_id=None, reason=None):
        if not all(isinstance(value, str) and value.strip() for value in (lease_id, source_id)):
            raise LeaseError("Lease and source IDs are required.")
        if not isinstance(supported, bool):
            raise LeaseError("Lease support status must be a boolean.")
        if not isinstance(commencement, date):
            raise LeaseError("Lease commencement is required.")
        key = lease_id.strip()
        if key in self._leases:
            raise LeaseError("Lease ID already exists.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if supported:
            if not isinstance(policy_id, str) or not policy_id.strip():
                raise LeaseError("Supported lease treatments require a policy ID.")
            status, effective_policy, effective_reason = "supported", policy_id.strip(), None
        else:
            if not isinstance(reason, str) or not reason.strip():
                raise LeaseError("Unsupported lease treatments require a reason.")
            status, effective_policy, effective_reason = "unavailable", None, reason.strip()
        record = LeasePolicyRecord(key, commencement, status, effective_policy,
                                   effective_reason, source)
        self._leases[key] = record
        self._sources.add(source)
        return record

    def add_payment(self, lease_id, payment_date, amount, source_id):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        if lease_id in self._terminations:
            raise LeaseError("Terminated leases cannot receive payments.")
        if not isinstance(payment_date, date) or payment_date < lease.commencement:
            raise LeaseError("Lease payment date is invalid.")
        if self._payments.get(lease_id) and payment_date < self._payments[lease_id][-1]["payment_date"]:
            raise LeaseError("Lease payments must be chronological.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise LeaseError("Lease payment source ID is required.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if any(row["source_id"] == source for row in self._payments.get(lease_id, ())):
            raise LeaseError("Lease payment source ID already exists.")
        row = MappingProxyType({"lease_id": lease_id, "payment_date": payment_date,
                                "amount": _money(amount), "source_id": source})
        self._payments.setdefault(lease_id, []).append(row)
        self._sources.add(source)
        return row

    def modify(self, lease_id, effective_on, source_id, reason):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        if lease_id in self._terminations:
            raise LeaseError("Terminated leases cannot be modified.")
        if not isinstance(effective_on, date) or effective_on < lease.commencement:
            raise LeaseError("Lease modification date is invalid.")
        if any(row["payment_date"] > effective_on for row in self._payments.get(lease_id, ())):
            raise LeaseError("Lease modification must follow all recorded payments.")
        if not all(isinstance(value, str) and value.strip() for value in (source_id, reason)):
            raise LeaseError("Lease modification source and reason are required.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if self._source_in_use(lease_id, source):
            raise LeaseError("Lease source ID already exists.")
        if any(row["effective_on"] > effective_on for row in self._modifications.get(lease_id, ())):
            raise LeaseError("Lease modifications must be chronological.")
        if any(row["effective_on"] == effective_on for row in self._modifications.get(lease_id, ())):
            raise LeaseError("Lease modification date already exists.")
        row = MappingProxyType({"lease_id": lease_id, "effective_on": effective_on,
                                "source_id": source, "reason": reason.strip()})
        self._modifications.setdefault(lease_id, []).append(row)
        self._sources.add(source)
        return row

    def terminate(self, lease_id, terminated_on, source_id, reason):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        if lease_id in self._terminations:
            raise LeaseError("Lease has already been terminated.")
        if not isinstance(terminated_on, date) or terminated_on < lease.commencement:
            raise LeaseError("Lease termination date is invalid.")
        if (any(row["effective_on"] > terminated_on for row in self._modifications.get(lease_id, ())) or
                any(row["payment_date"] > terminated_on for row in self._payments.get(lease_id, ()) )):
            raise LeaseError("Lease termination must follow all recorded lifecycle events.")
        if not all(isinstance(value, str) and value.strip() for value in (source_id, reason)):
            raise LeaseError("Lease termination source and reason are required.")
        source = source_id.strip()
        if source in self._sources:
            raise LeaseError("Lease source ID already exists.")
        if self._source_in_use(lease_id, source):
            raise LeaseError("Lease source ID already exists.")
        row = MappingProxyType({"lease_id": lease_id, "terminated_on": terminated_on,
                                "source_id": source, "reason": reason.strip()})
        self._terminations[lease_id] = row
        self._sources.add(source)
        return row

    def payments(self, lease_id):
        lease_id = self._lease_key(lease_id)
        if lease_id not in self._leases:
            raise LeaseError("Lease was not found.")
        return tuple(self._payments.get(lease_id, ()))

    def modifications(self, lease_id):
        lease_id = self._lease_key(lease_id)
        if lease_id not in self._leases:
            raise LeaseError("Lease was not found.")
        return tuple(self._modifications.get(lease_id, ()))

    def termination(self, lease_id):
        lease_id = self._lease_key(lease_id)
        if lease_id not in self._leases:
            raise LeaseError("Lease was not found.")
        return self._terminations.get(lease_id)

    def payment_summary(self, lease_id):
        lease_id = self._lease_key(lease_id)
        rows = self.payments(lease_id)
        return MappingProxyType({"lease_id": lease_id, "payment_count": len(rows),
                                 "total_paid": format(sum((Decimal(row["amount"]) for row in rows), Decimal("0")), "f"),
                                 "source_ids": tuple(row["source_id"] for row in rows)})

    def lifecycle(self, lease_id):
        lease_id = self._lease_key(lease_id)
        lease = self._leases.get(lease_id)
        if lease is None:
            raise LeaseError("Lease was not found.")
        return MappingProxyType({"lease": lease, "payments": self.payments(lease_id),
                                 "modifications": self.modifications(lease_id),
                                 "termination": self.termination(lease_id)})
