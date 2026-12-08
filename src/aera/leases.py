"""Explicit lease-policy records; unsupported treatments fail closed."""
from dataclasses import dataclass
from datetime import date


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


class LeaseBook:
    def __init__(self):
        self._leases = {}

    def record(self, *, lease_id, commencement, source_id, supported=False, policy_id=None, reason=None):
        if not all(isinstance(value, str) and value.strip() for value in (lease_id, source_id)):
            raise LeaseError("Lease and source IDs are required.")
        if not isinstance(commencement, date):
            raise LeaseError("Lease commencement is required.")
        key = lease_id.strip()
        if key in self._leases:
            raise LeaseError("Lease ID already exists.")
        if supported:
            if not isinstance(policy_id, str) or not policy_id.strip():
                raise LeaseError("Supported lease treatments require a policy ID.")
            status, effective_policy, effective_reason = "supported", policy_id.strip(), None
        else:
            if not isinstance(reason, str) or not reason.strip():
                raise LeaseError("Unsupported lease treatments require a reason.")
            status, effective_policy, effective_reason = "unavailable", None, reason.strip()
        record = LeasePolicyRecord(key, commencement, status, effective_policy,
                                   effective_reason, source_id.strip())
        self._leases[key] = record
        return record
