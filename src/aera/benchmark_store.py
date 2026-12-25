"""Saved external benchmarks (records group "benchmarks"). Values come only from the caller."""
from decimal import Decimal, InvalidOperation

from aera import security
from aera.benchmarks import BenchmarkError, BenchmarkRecord, compare_to_benchmark
from aera.company_records import load_state, update_group

GROUP = "benchmarks"


def _record_to_dict(record):
    return {"metric": record.metric, "value": str(record.value), "unit": record.unit,
            "source": record.source, "as_of": record.as_of, "limits": record.limits}


def _record_from_dict(data):
    try:
        return BenchmarkRecord(data["metric"], Decimal(data["value"]), data["unit"],
                               data["source"], data["as_of"], data["limits"])
    except (KeyError, InvalidOperation, TypeError):
        raise BenchmarkError("saved benchmark record is damaged") from None


def list_benchmarks(store):
    rows = load_state(store).get(GROUP) or []
    return [_record_from_dict(r) for r in rows]


def save_benchmark(store, record):
    security.permit(store.path, "records")
    if not isinstance(record, BenchmarkRecord):
        raise BenchmarkError("a BenchmarkRecord is required")

    def mutate(current):
        rows = [r for r in (current if isinstance(current, list) else [])
                if not (r.get("metric") == record.metric and r.get("as_of") == record.as_of)]
        rows.append(_record_to_dict(record))
        rows.sort(key=lambda r: (r["metric"], r["as_of"]))
        return rows, record

    return update_group(store, GROUP, list, mutate)


def delete_benchmark(store, metric, as_of):
    security.permit(store.path, "records")

    def mutate(current):
        rows = list(current) if isinstance(current, list) else []
        kept = [r for r in rows if not (r.get("metric") == metric and r.get("as_of") == as_of)]
        if len(kept) == len(rows):
            raise BenchmarkError(f"no saved benchmark for {metric!r} as of {as_of!r}")
        return kept, None

    return update_group(store, GROUP, list, mutate)


def compare_metric(store, metric, company_value):
    """Compare one company value with every saved benchmark for that metric."""
    if type(company_value) is not Decimal:
        raise BenchmarkError("company value must be Decimal")
    matches = [r for r in list_benchmarks(store) if r.metric == metric]
    if not matches:
        raise BenchmarkError(f"no saved benchmark for {metric!r}")
    return [compare_to_benchmark(r, company_value) for r in matches]
