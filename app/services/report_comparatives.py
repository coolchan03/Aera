"""Comparative dates for the Balance Sheet (Section 17), rough draft.

Default choice: the comparative Balance Sheet is the same date one year
earlier, with 29 February mapped to 28 February in non-leap years. Matches the
P&L's prior_year rule (financial.py _year_earlier).
"""

import calendar
from datetime import date


def prior_year_as_of(d: date) -> date:
    year = d.year - 1
    last = calendar.monthrange(year, d.month)[1]
    if d.month == 2 and d.day == 29 or d.day > last:
        return date(year, d.month, last)
    return date(year, d.month, d.day)
