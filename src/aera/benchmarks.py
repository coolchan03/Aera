"""External benchmark records supplied by the caller. Values are never invented here.

Every record must carry its source, as-of date, unit and comparability limits.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


class BenchmarkError(ValueError):
    pass


@dataclass(frozen=True)
class BenchmarkRecord:
    metric: str
    value: Decimal
    unit: str
    source: str
    as_of: str
    limits: str

    def __post_init__(self):
        for name in ("metric", "unit", "source", "as_of", "limits"):
            text = getattr(self, name)
            if not isinstance(text, str) or not text.strip():
                raise BenchmarkError(f"benchmark {name} is required")
        if type(self.value) is not Decimal or not self.value.is_finite():
            raise BenchmarkError("benchmark value must be a finite Decimal supplied by the caller")
        try:
            date.fromisoformat(self.as_of)
        except ValueError:
            raise BenchmarkError(f"benchmark as_of {self.as_of!r} is not an ISO date") from None


def compare_to_benchmark(record, company_value):
    if type(company_value) is not Decimal:
        raise BenchmarkError("company value must be Decimal")
    return {"metric": record.metric, "company_value": company_value,
            "benchmark_value": record.value, "difference": company_value - record.value,
            "unit": record.unit, "source": record.source, "as_of": record.as_of,
            "limits": record.limits}
