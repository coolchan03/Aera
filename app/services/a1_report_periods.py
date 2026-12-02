"""Selected calendar years for Aera's existing P&L report engine.

No ledger writes. SlowBooks supplies period results; this module only
validates requested periods and combines their already recognized amounts.
"""
from datetime import date
from decimal import Decimal
import re

MAX_SELECTED_YEARS = 60


def selected_year_columns(value: str) -> list[dict]:
    """Parse comma-separated whole calendar years in requested display order."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Enter at least one calendar year, e.g. 2022,2024,2025")
    parts = [part.strip() for part in value.split(',')]
    if len(parts) > MAX_SELECTED_YEARS:
        raise ValueError(f"Select at most {MAX_SELECTED_YEARS} calendar years")
    if any(not re.fullmatch(r'[0-9]{4}', part) or int(part) == 0 for part in parts):
        raise ValueError("Each calendar year must be four digits from 0001 to 9999")
    if len(parts) != len(set(parts)):
        raise ValueError("Calendar years must be unique")
    result = []
    for part in parts:
        year = int(part)
        start = date(year, 1, 1).isoformat()
        end = date(year, 12, 31).isoformat()
        result.append(dict(key=f'{start}_{end}', name=part, start_date=start, end_date=end))
    return result


def selected_period_summary(columns, runs, sections, total_keys):
    """Combine disjoint periods; do not query the enclosing date interval.

    The existing report returns JSON-compatible floats at its presentation
    boundary. Convert via decimal strings before addition. Return floats only
    at that same boundary. No new monetary or recognition engine is introduced.
    """
    if not columns or len(columns) != len(runs):
        raise ValueError('Selected periods and report runs must correspond')
    for column, run in zip(columns, runs):
        if (run['start_date'], run['end_date']) != (column['start_date'], column['end_date']):
            raise ValueError('Selected period does not match report result')
    latest = max(runs, key=lambda run: run['end_date'])
    result = dict(latest)
    result['start_date'] = min(run['start_date'] for run in runs)
    result['end_date'] = max(run['end_date'] for run in runs)
    for section in sections:
        rows = {}
        for run in runs:
            for row in run[section]:
                aid = row['account_id']
                if aid not in rows:
                    rows[aid] = {**row, 'amount': Decimal(0)}
                rows[aid]['amount'] += Decimal(str(row['amount']))
        result[section] = [{**row, 'amount': float(row['amount'])} for row in rows.values()]
    for key in total_keys:
        result[key] = float(sum((Decimal(str(run[key])) for run in runs), Decimal(0)))
    return result


def selected_period_label(columns):
    return 'Selected calendar years: ' + ', '.join(c['name'] for c in columns)
