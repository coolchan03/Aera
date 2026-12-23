"""Find recurring bank and card lines, such as subscriptions, rent and payroll.

Lines are grouped by cleaned vendor (or description) and money direction, then
checked for a regular cadence with a few days' tolerance and steady amounts.
Nothing here posts to the ledger: each series is a proposal with its reason,
and a person approves any label or posting before it goes through the normal
journal boundary.
"""
from bisect import bisect_left, bisect_right
from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date, timedelta
from fractions import Fraction
import hashlib

from .money_text import money
from .rules import BankLine, normalize_description


@dataclass(frozen=True)
class Cadence:
    name: str
    min_gap: int      # days between neighbouring lines
    max_gap: int
    months: int       # 0 for day-based cadences
    day_slack: int    # allowed drift from the usual day of the month
    grace: int        # days after the expected date before a series counts as missed


# Order is the preference when two cadences explain the same number of lines.
CADENCES = (
    Cadence("weekly", 6, 8, 0, 0, 2),
    Cadence("biweekly", 13, 15, 0, 0, 3),
    Cadence("semimonthly", 12, 19, 0, 2, 3),
    Cadence("monthly", 25, 35, 1, 3, 4),
    Cadence("quarterly", 84, 98, 3, 5, 7),
    Cadence("annual", 358, 373, 12, 7, 10),
)
BY_NAME = {c.name: c for c in CADENCES}


@dataclass(frozen=True)
class RecurringSeries:
    """A proposed recurring series. A person approves any label before it is used."""
    series_id: str
    label: str
    cadence: str
    line_ids: tuple
    typical_amount: Fraction
    amount_varies: bool
    next_expected: date
    last_seen: date
    key: str = ""
    direction: str = ""
    missed: bool = False

    def as_dict(self):
        return {"series_id": self.series_id, "label": self.label, "cadence": self.cadence,
                "line_ids": list(self.line_ids), "typical_amount": money(self.typical_amount),
                "amount_varies": self.amount_varies, "next_expected": self.next_expected.isoformat(),
                "last_seen": self.last_seen.isoformat(), "key": self.key, "direction": self.direction,
                "missed": self.missed}


def _group_key(line):
    text = normalize_description(line.vendor) if line.vendor.strip() else ""
    text = text or normalize_description(line.description)
    words = text.split()
    # Reference codes such as "k3lm0" change each time; drop them if words remain.
    plain = [w for w in words if not any(ch.isdigit() for ch in w)]
    return " ".join(plain or words)


def _clamped(year, month, day):
    return date(year, month, min(day, monthrange(year, month)[1]))


def _add_months(on, months, day):
    index = on.year * 12 + on.month - 1 + months
    return _clamped(index // 12, index % 12 + 1, day)


def _usual_day(dates):
    """Most common day of the month; a month-end date counts as day 31."""
    days = sorted(31 if d.day == monthrange(d.year, d.month)[1] else d.day for d in dates)
    return days[(len(days) - 1) // 2]


def _near_day(on, day, slack):
    """Is the date within slack days of the given day in its own or a neighbouring month?"""
    for shift in (-1, 0, 1):
        target = _add_months(on.replace(day=1), shift, day)
        if abs((on - target).days) <= slack:
            return True
    return False


def _fits_days(cadence, dates):
    if cadence.name == "semimonthly":
        firsts, seconds = dates[0::2], dates[1::2]
        day_a, day_b = _usual_day(firsts), _usual_day(seconds)
        return all(_near_day(d, day_a, cadence.day_slack) for d in firsts) and \
            all(_near_day(d, day_b, cadence.day_slack) for d in seconds)
    if cadence.months:
        day = _usual_day(dates)
        return all(_near_day(d, day, cadence.day_slack) for d in dates)
    return True


def _median_low(values):
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 2]


def _within(amount, typical, tolerance):
    return abs(amount - typical) <= tolerance * abs(typical)


def _chain(lines, cadence, tolerance):
    """Longest run of lines whose neighbouring gaps fit the cadence and amounts agree."""
    best = [(1, 0, None)] * len(lines)  # (length, -amount difference, previous index)
    for i, line in enumerate(lines):
        for j in range(i - 1, -1, -1):  # lines are in date order, so gaps only grow
            gap = (line.on - lines[j].on).days
            if gap > cadence.max_gap:
                break
            # Two amounts each within tolerance of the median can differ by twice it.
            if gap < cadence.min_gap or abs(line.amount - lines[j].amount) > \
                    2 * tolerance * max(abs(line.amount), abs(lines[j].amount)):
                continue
            option = (best[j][0] + 1, -abs(line.amount - lines[j].amount), j)
            if option[:2] > best[i][:2]:
                best[i] = option
    end = max(range(len(lines)), key=lambda i: (best[i][0], i))
    chain = []
    while end is not None:
        chain.append(lines[end])
        end = best[end][2]
    return chain[::-1]


def _best_series(lines, min_occurrences, tolerance):
    """The longest acceptable chain in one group, as (cadence, lines), or None.

    A chain must keep to its usual day of the month where that applies, stay
    within the amount tolerance of its median, and make up at least two thirds of
    the group's lines over its span, so a busy merchant's everyday purchases
    are not mistaken for a schedule.
    """
    dates = [line.on for line in lines]
    found = None
    for rank, cadence in enumerate(CADENCES):
        chain = _chain(lines, cadence, tolerance)
        # Two pay days a month need two lines on each day before the pattern means anything.
        needed = max(min_occurrences, 4) if cadence.name == "semimonthly" else min_occurrences
        if len(chain) < needed or not _fits_days(cadence, [l.on for l in chain]):
            continue
        typical = _median_low(l.amount for l in chain)
        if not all(_within(l.amount, typical, tolerance) for l in chain):
            continue
        in_span = bisect_right(dates, chain[-1].on) - bisect_left(dates, chain[0].on)
        if 2 * in_span > 3 * len(chain):
            continue
        score = (len(chain), -rank)
        if found is None or score > found[0]:
            found = (score, cadence, chain)
    return None if found is None else (found[1], found[2])


def _next_expected(cadence, chain):
    last = chain[-1].on
    if cadence.name in ("weekly", "biweekly"):
        return last + timedelta(days=7 if cadence.name == "weekly" else 14)
    if cadence.name == "semimonthly":
        days = {_usual_day([l.on for l in chain[0::2]]), _usual_day([l.on for l in chain[1::2]])}
        candidates = [_add_months(last.replace(day=1), shift, day) for shift in (0, 1, 2) for day in days]
        return min(d for d in candidates if (d - last).days >= cadence.min_gap - cadence.day_slack)
    return _add_months(last, cadence.months, _usual_day([l.on for l in chain]))


def is_missed(series, today):
    """True when today is past the expected date by more than the cadence's grace days."""
    if type(today) is not date:
        raise ValueError("Today must be a date.")
    return today > series.next_expected + timedelta(days=BY_NAME[series.cadence].grace)


def find_recurring(lines, *, min_occurrences=3, amount_tolerance=Fraction(5, 100), today=None):
    """Proposed recurring series. Each line belongs to at most one series.

    ``amount_tolerance`` is the allowed difference from the typical (median)
    amount, as a fraction of it. When ``today`` is given, each series is marked
    missed if its next line is overdue.
    """
    if type(min_occurrences) is not int or min_occurrences < 2:
        raise ValueError("A recurring series needs at least two occurrences.")
    if isinstance(amount_tolerance, (bool, float)) or not isinstance(amount_tolerance, (Fraction, int)) \
            or not 0 <= amount_tolerance < 1:
        raise ValueError("The amount tolerance must be an exact fraction from 0 up to 1.")
    if today is not None and type(today) is not date:
        raise ValueError("Today must be a date.")
    groups, seen = {}, set()
    for line in lines:
        if not isinstance(line, BankLine):
            raise ValueError("Recurring detection needs BankLine values.")
        if line.line_id in seen:
            raise ValueError(f"The line ID {line.line_id!r} appears twice.")
        seen.add(line.line_id)
        key = _group_key(line)
        if line.amount == 0 or not key:
            continue
        groups.setdefault((key, line.direction), []).append(line)
    found = []
    for (key, direction), members in sorted(groups.items()):
        remaining = sorted(members, key=lambda l: (l.on, l.line_id))
        while len(remaining) >= min_occurrences:
            result = _best_series(remaining, min_occurrences, Fraction(amount_tolerance))
            if result is None:
                break
            cadence, chain = result
            used = {l.line_id for l in chain}
            remaining = [l for l in remaining if l.line_id not in used]
            digest = hashlib.sha256(f"{key}|{direction}|{cadence.name}|{chain[0].line_id}".encode())
            series = RecurringSeries(
                digest.hexdigest()[:16], f"Recurring {cadence.name}", cadence.name,
                tuple(l.line_id for l in chain), _median_low(l.amount for l in chain),
                len({l.amount for l in chain}) > 1, _next_expected(cadence, chain), chain[-1].on,
                key, direction)
            if today is not None:
                series = replace(series, missed=is_missed(series, today))
            found.append(series)
    found.sort(key=lambda s: (s.key, s.direction, s.line_ids[0] if s.line_ids else ""))
    return found


def label_lines(lines, series):
    """{line_id: label} for every line that belongs to one of the series."""
    wanted = {line.line_id for line in lines}
    labels = {}
    for item in series:
        for line_id in item.line_ids:
            if line_id in wanted:
                labels[line_id] = item.label
    return labels
