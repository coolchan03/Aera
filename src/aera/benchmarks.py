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


# --- CSV and package helpers ---------------------------------------------------------------------

import csv as _csv
import io as _io

BENCHMARK_COLUMNS = ("metric", "value", "unit", "source", "as_of", "limits")


def benchmark_csv(records):
    """CSV with header metric,value,unit,source,as_of,limits. Standard CSV quoting; source text kept."""
    out = _io.StringIO()
    writer = _csv.writer(out, lineterminator="\n")
    writer.writerow(BENCHMARK_COLUMNS)
    for record in records:
        if not isinstance(record, BenchmarkRecord):
            raise BenchmarkError("benchmark CSV needs BenchmarkRecord entries")
        writer.writerow([record.metric, format(record.value, "f"), record.unit, record.source,
                         record.as_of, record.limits])
    return out.getvalue()


def benchmark_from_csv(text):
    """Read benchmark rows from CSV text. Every row is validated; any bad row refuses the whole import."""
    if not isinstance(text, str):
        raise BenchmarkError("benchmark CSV must be text")
    reader = _csv.reader(_io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise BenchmarkError("benchmark CSV is empty") from None
    if [cell.strip() for cell in header] != list(BENCHMARK_COLUMNS):
        raise BenchmarkError("benchmark CSV header must be: " + ",".join(BENCHMARK_COLUMNS))
    records = []
    for line, row in enumerate(reader, start=2):
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) != len(BENCHMARK_COLUMNS):
            raise BenchmarkError(f"benchmark CSV line {line} needs {len(BENCHMARK_COLUMNS)} columns")
        cells = [cell.strip() for cell in row]
        try:
            value = Decimal(cells[1])
        except Exception:
            raise BenchmarkError(f"benchmark CSV line {line}: value is not a decimal") from None
        try:
            records.append(BenchmarkRecord(cells[0], value, cells[2], cells[3], cells[4], cells[5]))
        except BenchmarkError as error:
            raise BenchmarkError(f"benchmark CSV line {line}: {error}") from None
    if not records:
        raise BenchmarkError("benchmark CSV has no data rows")
    return records


def benchmark_package_rows(records, company_values):
    """Rows for a benchmark table in a financial package: header plus one row per record.

    `company_values` maps metric -> Decimal. A missing company value refuses the table rather than
    inventing zero. Every row repeats source, as-of date, unit and comparability limits.
    """
    header = ["Metric", "Company value", "Benchmark value", "Difference", "Unit", "Source",
              "As of", "Limits"]
    rows = [header]
    for record in records:
        if not isinstance(record, BenchmarkRecord):
            raise BenchmarkError("benchmark table needs BenchmarkRecord entries")
        if record.metric not in company_values:
            raise BenchmarkError(f"no company value supplied for benchmark metric {record.metric!r}")
        compared = compare_to_benchmark(record, company_values[record.metric])
        rows.append([compared["metric"], format(compared["company_value"], "f"),
                     format(compared["benchmark_value"], "f"), format(compared["difference"], "f"),
                     compared["unit"], compared["source"], compared["as_of"], compared["limits"]])
    return rows
