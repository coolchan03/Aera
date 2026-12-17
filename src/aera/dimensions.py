"""Versioned dimension assignments. Changes add a version; prior versions are never overwritten."""
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class DimensionVersion:
    account_id: str
    dimension: str
    value: str
    effective_on: str


@dataclass
class DimensionVersions:
    _versions: dict = field(default_factory=dict)

    def set(self, account_id, dimension, value, effective_on):
        date.fromisoformat(effective_on)
        key = (account_id, dimension)
        versions = self._versions.setdefault(key, [])
        if any(v.effective_on == effective_on for v in versions):
            raise ValueError(f"A version already takes effect on {effective_on}")
        version = DimensionVersion(account_id, dimension, value, effective_on)
        versions.append(version)
        versions.sort(key=lambda v: v.effective_on)
        return version

    def history(self, account_id, dimension):
        return tuple(self._versions.get((account_id, dimension), ()))

    def value_on(self, account_id, dimension, on):
        on_date = date.fromisoformat(on)
        chosen = None
        for version in self._versions.get((account_id, dimension), ()):
            if date.fromisoformat(version.effective_on) <= on_date:
                chosen = version.value
        return chosen
