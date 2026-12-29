"""2026 state payroll programs other than income tax and ordinary unemployment insurance: employee
unemployment, disability and paid leave contributions, and the employer share of paid leave.

Rates are those in section 4 of docs/reference/Aera_Implementation_Manual.md. The main rate of each program was
looked up again in agency search results on 2026-12-29 and agreed; bases, shares and thresholds were not all
re-read. A District budget analysis mentions 0.72% for DC paid leave while the DC paid leave office lists 0.75%,
which is used. Colorado FAMLI (0.88% for 2026) is from famli.colorado.gov. All are 2026 rates: several states
have already published different 2027 rates. Rates are percentage points.

Assumed: the employer deducts the largest share the program allows, and an employee is covered unless the
program is named as exempt (approved private plan or an exemption certificate). The employer share that
depends on headcount is left unresolved (None) until a headcount is given; it is never taken as zero.
New York disability (DBL) is 0.5 percent up to $0.60 a week (https://www.wcb.ny.gov, employer disability
benefits); Hawaii TDI is half a percent up to $7.50 a week for 2026 (Department of Labor and Industrial
Relations notice of 2025-12-10). Both are figured only when the pay frequency is given.
Not figured here: the employer's own premium for those two. New Jersey employer disability and the Rhode Island
Job Development Fund are figured from the second employer rate on the pay run, see aera.payroll_v1.
"""
from decimal import ROUND_HALF_UP, Decimal

D = Decimal
YEAR = 2026
SS_BASE = D("184500")
NY_PFL_MAX = D("411.91")

LABELS = {
    "AK-UI": "Alaska employee unemployment", "CA-SDI": "California disability (SDI)",
    "CO-FAMLI": "Colorado paid leave", "CT-PL": "Connecticut paid leave", "DC-PFL": "DC paid leave",
    "DE-PL": "Delaware paid leave", "HI-TDI": "Hawaii TDI", "NY-DBL": "New York disability (DBL)", "MA-PFML": "Massachusetts paid leave", "ME-PFML": "Maine paid leave",
    "MN-PL": "Minnesota paid leave", "NJ-UI": "New Jersey employee unemployment",
    "NJ-WF": "New Jersey workforce", "NJ-DI": "New Jersey disability", "NJ-FLI": "New Jersey family leave",
    "NY-PFL": "New York paid family leave", "OR-PFML": "Paid Leave Oregon", "PA-UC": "Pennsylvania employee UC",
    "RI-TDI": "Rhode Island TDI", "WA-PFML": "Washington paid leave", "WA-CARES": "WA Cares",
}

# Worker's share of a disability premium: state -> (code, percent of wages, most a week)
_WEEKLY = {"HI": ("HI-TDI", "0.5", "7.50"), "NY": ("NY-DBL", "0.5", "0.60")}

# Programs paid by the worker alone: code -> (rate, annual wage limit or None)
_WORKER_ONLY = {
    "AK": (("AK-UI", "0.50", "54200"),),
    "CA": (("CA-SDI", "1.3", None),),
    "CT": (("CT-PL", "0.5", "184500"),),
    "NJ": (("NJ-UI", "0.3825", "44800"), ("NJ-WF", "0.0425", "44800"), ("NJ-DI", "0.19", "171100"),
           ("NJ-FLI", "0.23", "171100")),
    "PA": (("PA-UC", "0.07", None),),
    "RI": (("RI-TDI", "1.1", "100000"),),
}


class StateProgramError(ValueError):
    pass


def _part(wages, rate):
    return (wages * D(rate) / 100).quantize(D("0.01"), ROUND_HALF_UP)


def _room(wages, prior, limit):
    return wages if limit is None else max(D("0"), min(wages, D(limit) - prior))


# 2027, read 2026-12-29. Agency pages: California SDI 1.4% (edd.ca.gov), New York PFL 0.452% up to $451.81 (DFS),
# Washington 1.2% with 70.7% from the worker (ESD), New Jersey wage bases $46,400 and $177,100 (NJDOL), Alaska base
# $56,900 (DOL), Massachusetts split unchanged for workers (mass.gov), Pennsylvania 0.07% (DLI). From search results
# only: Colorado 0.86% (CDLE), New Jersey disability and family leave 0.24% each, Rhode Island TDI 1.2% (DLT release),
# Oregon 1% and Hawaii's $7.82 weekly cap (insurer summary). Connecticut, DC, Delaware and Maine are unchanged.
_WORKER_ONLY_2027 = {
    "AK": (("AK-UI", "0.50", "56900"),),
    "CA": (("CA-SDI", "1.4", None),),
    "CT": (("CT-PL", "0.5", "192300"),),
    "NJ": (("NJ-UI", "0.3825", "46400"), ("NJ-WF", "0.0425", "46400"), ("NJ-DI", "0.24", "177100"),
           ("NJ-FLI", "0.24", "177100")),
    "PA": (("PA-UC", "0.07", None),),
    "RI": (("RI-TDI", "1.2", "100000"),),
}


def contributions(state, wages, prior, *, size=None, exempt=(), reduced_small_rate=False, periods=None,
                  year=2026):
    """((code, employee amount, employer amount or None), ...) for one payment. prior is the wages already
    paid this year, size the employer's headcount as the program counts it, exempt the program codes that
    do not apply. reduced_small_rate applies Minnesota's approved small-employer rate."""
    wages, prior = D(wages), D(prior)
    if wages < 0 or prior < 0:
        raise StateProgramError("wages cannot be negative")
    if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 1):
        raise StateProgramError("the employer headcount must be a whole number of one or more")
    unknown = sorted(set(exempt) - set(LABELS))
    if unknown:
        raise StateProgramError(f"unknown program code {unknown[0]!r}; use one of {', '.join(sorted(LABELS))}")
    zero = D("0.00")
    out = []

    def shared(code, limit, worker_rate, employer_rate, threshold):
        """A program whose employer share starts at a headcount."""
        base = _room(wages, prior, limit)
        employer = None if size is None else _part(base, employer_rate) if size >= threshold else zero
        out.append((code, _part(base, worker_rate), employer))

    ss_base = SS_BASE if year == 2026 else D("192300")
    worker_only = _WORKER_ONLY if year == 2026 else _WORKER_ONLY_2027
    pfl_rate, pfl_max = ("0.432", NY_PFL_MAX) if year == 2026 else ("0.452", D("451.81"))
    for code, rate, limit in worker_only.get(state, ()):
        out.append((code, _part(_room(wages, prior, limit), rate), zero))
    if state == "CO":
        shared("CO-FAMLI", ss_base, *(("0.44", "0.44") if year == 2026 else ("0.43", "0.43")), 10)
    elif state == "DC":
        out.append(("DC-PFL", zero, _part(wages, "0.75")))
    elif state == "DE" and not (size is not None and size < 10):  # under 10 the program is voluntary
        if size is None:
            out.append(("DE-PL", zero, None))
        else:
            total = _part(_room(wages, prior, ss_base), "0.32" if size < 25 else "0.80")
            worker = (total / 2).quantize(D("0.01"), "ROUND_DOWN")
            out.append(("DE-PL", worker, total - worker))
    elif state == "MA":
        shared("MA-PFML", ss_base, "0.46", "0.42", 25)
    elif state == "ME":
        shared("ME-PFML", ss_base, "0.5", "0.5", 15)
    elif state == "MN":
        base = _room(wages, prior, ss_base)
        out.append(("MN-PL", _part(base, "0.44"), _part(base, "0.22" if reduced_small_rate else "0.44")))
    elif state == "NY":
        already = min(pfl_max, _part(prior, pfl_rate))
        out.append(("NY-PFL", min(_part(wages, pfl_rate), pfl_max - already), zero))
    elif state == "OR":
        shared("OR-PFML", ss_base, "0.6", "0.4", 25)
    elif state == "WA":
        base = _room(wages, prior, ss_base)
        total = _part(base, "1.13" if year == 2026 else "1.2")
        worker = _part(total, "71.43" if year == 2026 else "70.7")
        employer = None if size is None else total - worker if size >= 50 else zero
        out.append(("WA-PFML", worker, employer))
        out.append(("WA-CARES", _part(wages, "0.58"), zero))
    if state in _WEEKLY and periods:
        code, rate, weekly = _WEEKLY[state]
        weekly = "7.82" if year == 2027 and state == "HI" else weekly
        most = (D(weekly) * 52 / periods).quantize(D("0.01"), ROUND_HALF_UP)
        out.append((code, min(_part(wages, rate), most), zero))
    return tuple(row for row in out if row[0] not in exempt)
