"""Report period generators: months, quarters (calendar or fiscal) and validated custom periods."""
import calendar
from dataclasses import dataclass
from datetime import date


class PeriodError(ValueError):
    pass


@dataclass(frozen=True)
class Period:
    label: str
    start: str  # ISO date
    end: str    # ISO date

    def __post_init__(self):
        if not isinstance(self.label, str) or not self.label.strip():
            raise PeriodError("a period needs a label")
        if not isinstance(self.start, str) or not isinstance(self.end, str):
            raise PeriodError(f"period {self.label!r} needs ISO dates")
        try:
            start = date.fromisoformat(self.start)
            end = date.fromisoformat(self.end)
        except ValueError:
            raise PeriodError(f"period {self.label!r} needs ISO dates (YYYY-MM-DD)") from None
        if self.start != start.isoformat() or self.end != end.isoformat():
            raise PeriodError(f"period {self.label!r} needs ISO dates (YYYY-MM-DD)")
        if start > end:
            raise PeriodError(f"period {self.label!r} starts after it ends")


def _check(year, fiscal_start_month):
    if not isinstance(year, int) or isinstance(year, bool) or not 1900 <= year <= 2200:
        raise PeriodError("year must be an integer between 1900 and 2200")
    if not isinstance(fiscal_start_month, int) or isinstance(fiscal_start_month, bool) or not 1 <= fiscal_start_month <= 12:
        raise PeriodError("fiscal_start_month must be 1..12")


def _month_period(year, month, label):
    last = calendar.monthrange(year, month)[1]
    return Period(label, f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last:02d}")


def monthly_periods(year, fiscal_start_month=1):
    """Twelve months of the fiscal year named by `year` (the calendar year in which it starts)."""
    _check(year, fiscal_start_month)
    out = []
    for offset in range(12):
        index = fiscal_start_month - 1 + offset
        y, m = year + index // 12, index % 12 + 1
        out.append(_month_period(y, m, f"{y:04d}-{m:02d}"))
    return out


def quarterly_periods(year, fiscal_start_month=1):
    _check(year, fiscal_start_month)
    months = monthly_periods(year, fiscal_start_month)
    prefix = "" if fiscal_start_month == 1 else "FY"
    out = []
    for q in range(4):
        first, last = months[q * 3], months[q * 3 + 2]
        label = f"Q{q + 1} {year}" if fiscal_start_month == 1 else f"{prefix}{year} Q{q + 1}"
        out.append(Period(label, first.start, last.end))
    return out
