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


# NM: FYI-104 (2026) tables 1-4. Table number is the pay frequency; a single, b married, c head of household.
# Rows are (over, not over (0: no limit), fixed dollars, percent of the excess).
_NM = {
    "1a": [["155","261","0","1.5"],["261","395","1.59","3.2"],["395","472","5.89","3.2"],["472","645","8.36","4.3"],["645","799","15.80","4.3"],["799","1126","22.41","4.7"],["1126","1434","37.78","4.7"],["1434","4193","52.24","4.9"],["4193","0","187.46","5.9"]],
    "1b": [["310","463","0","1.5"],["463","617","2.31","3.2"],["617","790","7.23","3.2"],["790","1098","12.77","4.3"],["1098","1271","26.00","4.3"],["1271","1963","33.44","4.7"],["1963","2233","65.98","4.7"],["2233","6367","78.63","4.9"],["6367","0","281.23","5.9"]],
    "1c": [["232","386","0","1.5"],["386","540","2.31","3.2"],["540","713","7.23","3.2"],["713","1021","12.77","4.3"],["1021","1194","26.00","4.3"],["1194","1886","33.44","4.7"],["1886","2155","65.98","4.7"],["2155","6290","78.63","4.9"],["6290","0","281.23","5.9"]],
    "2a": [["310","521","0","1.5"],["521","790","3.17","3.2"],["790","944","11.79","3.2"],["944","1290","16.71","4.3"],["1290","1598","31.60","4.3"],["1598","2252","44.83","4.7"],["2252","2867","75.56","4.7"],["2867","8387","104.48","4.9"],["8387","0","374.92","5.9"]],
    "2b": [["619","927","0","1.5"],["927","1235","4.62","3.2"],["1235","1581","14.46","3.2"],["1581","2196","25.54","4.3"],["2196","2542","52.00","4.3"],["2542","3927","66.88","4.7"],["3927","4465","131.96","4.7"],["4465","12735","157.27","4.9"],["12735","0","562.46","5.9"]],
    "2c": [["464","772","0","1.5"],["772","1080","4.62","3.2"],["1080","1426","14.46","3.2"],["1426","2041","25.54","4.3"],["2041","2388","52.00","4.3"],["2388","3772","66.88","4.7"],["3772","4311","131.96","4.7"],["4311","12580","157.27","4.9"],["12580","0","562.46","5.9"]],
    "3a": [["335","565","0","1.5"],["565","856","3.44","3.2"],["856","1023","12.77","3.2"],["1023","1398","18.10","4.3"],["1398","1731","34.23","4.3"],["1731","2440","48.56","4.7"],["2440","3106","81.85","4.7"],["3106","9085","113.19","4.9"],["9085","0","406.17","5.9"]],
    "3b": [["671","1004","0","1.5"],["1004","1338","5.00","3.2"],["1338","1713","15.67","3.2"],["1713","2379","27.67","4.3"],["2379","2754","56.33","4.3"],["2754","4254","72.46","4.7"],["4254","4838","142.96","4.7"],["4838","13796","170.38","4.9"],["13796","0","609.33","5.9"]],
    "3c": [["503","836","0","1.5"],["836","1170","5.00","3.2"],["1170","1545","15.67","3.2"],["1545","2211","27.67","4.3"],["2211","2586","56.33","4.3"],["2586","4086","72.46","4.7"],["4086","4670","142.96","4.7"],["4670","13628","170.38","4.9"],["13628","0","609.33","5.9"]],
    "4a": [["671","1129","0","1.5"],["1129","1713","6.88","3.2"],["1713","2046","25.54","3.2"],["2046","2796","36.21","4.3"],["2796","3463","68.46","4.3"],["3463","4879","97.13","4.7"],["4879","6213","163.71","4.7"],["6213","18171","226.38","4.9"],["18171","0","812.33","5.9"]],
    "4b": [["1342","2008","0","1.5"],["2008","2675","10.00","3.2"],["2675","3425","31.33","3.2"],["3425","4758","55.33","4.3"],["4758","5508","112.67","4.3"],["5508","8508","144.92","4.7"],["8508","9675","285.92","4.7"],["9675","27592","340.75","4.9"],["27592","0","1218.67","5.9"]],
    "4c": [["1006","1673","0","1.5"],["1673","2340","10.00","3.2"],["2340","3090","31.33","3.2"],["3090","4423","55.33","4.3"],["4423","5173","112.67","4.3"],["5173","8173","144.92","4.7"],["8173","9340","285.92","4.7"],["9340","27256","340.75","4.9"],["27256","0","1218.67","5.9"]],
}


def new_mexico(wages, frequency, filing_status):
    column = {"mfj": "b", "hoh": "c"}.get(filing_status, "a")
    for low, high, base, rate in reversed(_NM[f"{frequency}{column}"]):
        if wages > D(low):
            return D(base) + (wages - D(low)) * D(rate) / 100
    return D("0")


# MA: Circular M (2026). periods -> (low-pay cutoff, one exemption, per exemption, plus, head credit, blind credit)
MA_PERIODS = {52: ("154", "85", "19", "66", "2.31", "2.12"), 26: ("308", "169", "38", "131", "4.62", "4.23"),
              27: ("308", "169", "38", "131", "4.62", "4.23"), 24: ("333", "183", "42", "141", "5.00", "4.58"),
              12: ("667", "367", "83", "284", "10.00", "9.17")}


def massachusetts(wages, periods, exemptions, fica_deduction, head, blind, surtax_over=1107750):
    cutoff, one, each, plus, head_credit, blind_credit = (D(v) for v in MA_PERIODS[periods])
    if exemptions and wages < cutoff:
        return D("0")
    factor = D("0") if not exemptions else one if exemptions == 1 else each * exemptions + plus
    annual = max(D("0"), wages - fica_deduction - factor) * periods
    tax = annual * D(".05") + max(D("0"), annual - surtax_over) * D(".04")
    return max(D("0"), tax / periods - (head_credit if head else 0) - (blind_credit if blind else 0))
