"""2026 formulas for CT, IA, ME, MS, NJ, OH and WV, from each state's own publication.

CT: TPG-211 (Rev. 12/25). IA: 2026 withholding formula (W-4 from 2024 or later). ME: 2026 booklet
(August 2026). MS: 2026 computer payroll flowchart. NJ: percentage method tables. OH: optional computer
formulas effective October 2025 and August 2026. WV: IT-100.2A (March 2026). Figures are yearly.
"""
import math
from decimal import ROUND_HALF_UP, Decimal

D = Decimal


def rows(text):
    return tuple(tuple(D(v) for v in part.split()) for part in text.split(","))


def bracket(table, taxable):
    tax = D("0")
    for over, base, rate in table:
        if taxable > over:
            tax = D(base) + (taxable - over) * rate
    return tax


def _steps(salary, start, width, amount, most):
    """The amount added for each started step above `start`, up to `most`."""
    if salary <= start:
        return D("0")
    return min(D(most), D(amount) * math.ceil((salary - start) / width))


def _whole(value):
    return value.quantize(D("1"), ROUND_HALF_UP)


_CT_A = rows("0 0 .02, 10000 200 .045, 50000 2000 .055, 100000 4750 .06, 200000 10750 .065, "
             "250000 14000 .069, 500000 31250 .0699")
_CT = {  # code: (exemption, exemption starts falling at, initial tax, add-back)
    "A": (12000, 24000, _CT_A, (50250, 2500, 25, 250)),
    "B": (19000, 38000, rows("0 0 .02, 16000 320 .045, 80000 3200 .055, 160000 7600 .06, 320000 17200 .065, "
                             "400000 22400 .069, 800000 50000 .0699"), (78500, 4000, 40, 400)),
    "C": (24000, 48000, rows("0 0 .02, 20000 400 .045, 100000 4000 .055, 200000 9500 .06, 400000 21500 .065, "
                             "500000 28000 .069, 1000000 62500 .0699"), (100500, 5000, 50, 500)),
    "D": (0, 0, _CT_A, (50250, 2500, 25, 250)),
    "F": (15000, 30000, _CT_A, (56500, 5000, 25, 250)),
}
_CT_CREDITS = {  # upper limit of each salary band and its decimal
    "A": "12000 0, 15000 .75, 15500 .70, 16000 .65, 16500 .60, 17000 .55, 17500 .50, 18000 .45, 18500 .40, "
         "20000 .35, 20500 .30, 21000 .25, 21500 .20, 25000 .15, 25500 .14, 26000 .13, 26500 .12, 27000 .11, "
         "48000 .10, 48500 .09, 49000 .08, 49500 .07, 50000 .06, 50500 .05, 51000 .04, 51500 .03, 52000 .02, "
         "52500 .01",
    "B": "19000 0, 24000 .75, 24500 .70, 25000 .65, 25500 .60, 26000 .55, 26500 .50, 27000 .45, 27500 .40, "
         "34000 .35, 34500 .30, 35000 .25, 35500 .20, 44000 .15, 44500 .14, 45000 .13, 45500 .12, 46000 .11, "
         "74000 .10, 74500 .09, 75000 .08, 75500 .07, 76000 .06, 76500 .05, 77000 .04, 77500 .03, 78000 .02, "
         "78500 .01",
    "C": "24000 0, 30000 .75, 30500 .70, 31000 .65, 31500 .60, 32000 .55, 32500 .50, 33000 .45, 33500 .40, "
         "40000 .35, 40500 .30, 41000 .25, 41500 .20, 50000 .15, 50500 .14, 51000 .13, 51500 .12, 52000 .11, "
         "96000 .10, 96500 .09, 97000 .08, 97500 .07, 98000 .06, 98500 .05, 99000 .04, 99500 .03, 100000 .02, "
         "100500 .01",
    "F": "15000 0, 18800 .75, 19300 .70, 19800 .65, 20300 .60, 20800 .55, 21300 .50, 21800 .45, 22300 .40, "
         "25000 .35, 25500 .30, 26000 .25, 26500 .20, 31300 .15, 31800 .14, 32300 .13, 32800 .12, 33300 .11, "
         "60000 .10, 60500 .09, 61000 .08, 61500 .07, 62000 .06, 62500 .05, 63000 .04, 63500 .03, 64000 .02, "
         "64500 .01",
}


def _ct_recapture(code, salary):
    if code == "B":
        parts = ((168000, 8000, 40, 400), (320000, 8000, 140, 4200), (800000, 8000, 80, 720))
    elif code == "C":
        parts = ((210000, 10000, 50, 500), (400000, 10000, 180, 5400), (1000000, 10000, 100, 900))
    else:
        parts = ((105000, 5000, 25, 250), (200000, 5000, 90, 2700), (500000, 5000, 50, 450))
    return sum((_steps(salary, *part) for part in parts), D("0"))


def connecticut(salary, code):
    exemption, falls_at, table, add_back = _CT[code]
    exemption = max(D("0"), exemption - _steps(salary, falls_at, 1000, 1000, exemption))
    taxable = salary - exemption
    if taxable <= 0:
        return D("0")
    tax = bracket(table, taxable) + _steps(salary, *add_back) + _ct_recapture(code, salary)
    credit = D("0")
    if code != "D":
        for part in _CT_CREDITS[code].split(","):
            top, value = part.split()
            if salary <= D(top):
                credit = D(value)
                break
    return tax * (1 - credit)


_NJ = {
    "A": rows("0 0 .015, 20000 300 .02, 35000 600 .039, 40000 795 .061, 75000 2930 .07, 500000 32680 .099, "
              "1000000 82180 .118"),
    "B": rows("0 0 .015, 20000 300 .02, 50000 900 .027, 70000 1440 .039, 80000 1830 .061, 150000 6100 .07, "
              "500000 30600 .099, 1000000 80100 .118"),
    "C": rows("0 0 .015, 20000 300 .023, 40000 760 .028, 50000 1040 .035, 60000 1390 .056, 150000 6430 .066, "
              "500000 29530 .099, 1000000 79030 .118"),
    "D": rows("0 0 .015, 20000 300 .027, 40000 840 .034, 50000 1180 .043, 60000 1610 .056, 150000 6650 .065, "
              "500000 29400 .099, 1000000 78900 .118"),
    "E": rows("0 0 .015, 20000 300 .02, 35000 600 .058, 100000 4370 .065, 500000 30370 .099, "
              "1000000 79870 .118"),
}


def new_jersey(income, rate):
    return bracket(_NJ[rate], income)


def maine(income, allowances, married):
    start, width, full = (D("204550"), D("150000"), D("28550")) if married else (
        D("102250"), D("75000"), D("12850"))
    if income <= start:
        deduction = full
    else:
        share = (max(D("0"), start + width - income) / width).quantize(D(".0001"), ROUND_HALF_UP)
        deduction = _whole(full * share)
    taxable = max(D("0"), income - allowances * 5300 - deduction)
    table = rows("0 0 .058, 54850 3181 .0675, 129750 8237 .0715" if married
                 else "0 0 .058, 27400 1589 .0675, 64850 4117 .0715")
    surcharge = max(D("0"), taxable - (1500000 if married else 1000000)) * D(".02")
    return _whole(bracket(table, taxable) + surcharge)


def ohio(income, exemptions, from_august):
    taxable = max(D("0"), income - exemptions * 650)
    table = (rows("0 0 .016, 26050 416.80 .0299, 100000 2627.91 .034") if from_august
             else rows("0 0 .01775, 26050 462.39 .0299, 100000 2673.50 .0364"))
    return bracket(table, taxable)


def west_virginia(income, exemptions, one_earner):
    table = (rows("0 0 .0211, 10000 211 .0281, 25000 632.50 .0316, 40000 1106.50 .0422, 60000 1950.50 .0458")
             if one_earner else
             rows("0 0 .0211, 7500 158.25 .0281, 18750 474.38 .0316, 30000 829.88 .0422, 45000 1462.88 .0458"))
    return bracket(table, max(D("0"), income - exemptions * 2000))


# Montana prints a table for each pay period: (starts at, 5.65% starts at, amount at that point)
_MT = {  # periods a year: single or both working, married filing jointly, head of household
    12: ((1342, 5300, 187), (2683, 10600, 372), (2013, 7950, 280)),
    24: ((671, 2650, 94), (1342, 5300, 187), (1006, 3975, 140)),
    26: ((619, 2446, 86), (1238, 4892, 172), (929, 3669, 129)),
    52: ((310, 1223, 43), (619, 2446, 86), (464, 1835, 65)),
    260: ((62, 245, 9), (124, 489, 18), (93, 367, 13)),
    1: ((16100, 63600, 2233), (32200, 127200, 4465), (24150, 95400, 3349)),
}


def montana(wages, periods, status, both_work):
    """Withholding for one pay period, or None if the guide has no table for that frequency."""
    if periods not in _MT:
        return None
    column = 1 if status == "mfj" and not both_work else 2 if status == "hoh" else 0
    start, upper, amount = _MT[periods][column]
    if wages >= upper:
        return _whole(amount + (wages - upper) * D(".0565"))
    return _whole(max(D("0"), wages - start) * D(".047"))


def hawaii(income, allowances, married):
    taxable = max(D("0"), income - allowances * 1144 - 4350)
    table = rows("0 0 .014, 19200 269 .032, 28800 576 .055, 38400 1104 .064, 48000 1718 .068, 72000 3350 .072, "
                 "96000 5078 .076, 250000 16782 .079" if married else
                 "0 0 .014, 9600 134 .032, 14400 288 .055, 19200 552 .064, 24000 859 .068, 36000 1675 .072, "
                 "48000 2539 .076, 125000 8391 .079")
    return bracket(table, taxable)


def maryland(income, exemptions, local_rate, joint):
    """State brackets plus the county's flat rate, after the $3,400 deduction and $3,200 exemptions."""
    taxable = max(D("0"), income - 3400 - exemptions * 3200)
    bounds = (150000, 175000, 225000, 300000, 600000, 1200000) if joint else (
        100000, 125000, 150000, 250000, 500000, 1000000)
    rates = (".0475", ".05", ".0525", ".055", ".0575", ".0625", ".065")
    tax, low = D("0"), D("0")
    for top, rate in zip(bounds + (None,), rates):
        upper = taxable if top is None else min(taxable, D(top))
        if upper > low:
            tax += (upper - low) * D(rate)
        low = D(top) if top else low
    return tax + taxable * local_rate / 100
