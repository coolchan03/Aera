"""State income tax withholding for pay dates in 2026, only for states implemented from the state's
own publication. Every other state with a wage income tax is refused; nothing is assumed.

IL: Illinois Department of Revenue, Booklet IL-700-T "Illinois Withholding Tax Tables", effective
January 1, 2026 (R-12/25), automated payroll method and example, read 2026-12-22.
https://tax.illinois.gov/content/dam/soi/en/web/tax/forms/withholding/documents/2026/il-700-t.pdf

KY: Department of Revenue, 42A003 (TCF)(10-2025) "2026 Kentucky Withholding Tax Formula": 3.5% after the
$3,360 standard deduction. https://revenue.ky.gov/Forms/2026%20Withholding%20Formula.pdf
PA: 3.07% of compensation; Commonwealth payroll memo 26-01 confirms the rate for 2026 (REV-415).
AZ: Form A-4 (2026): the elected percentage (0.5 to 3.5, or zero) of gross taxable wages; 2.0% when no form
is given. https://azdor.gov/sites/default/files/document/FORMS_WITHHOLDING_2026_A-4_f.pdf
MI: Form 446 (Rev. 02-26): 4.25% after the personal and dependency exemption allowance of $5,900 each;
zero exemptions without a certificate.
https://www.michigan.gov/taxes/-/media/Project/Websites/taxes/Forms/SUW/TY2026/446_Withholding-Guide_2026.pdf

LA: R-1306 (1/26): 3.09% after the standard deduction chosen in block A of Form L-4 (0 none, 1 $12,875,
2 $25,750). https://dam.ldr.la.gov/taxforms/1306-1-26.pdf
GA: 2026 Employer's Withholding Tax Guide, percentage method: 4.99% after the standard deduction and
$5,000 per dependent, from May 11, 2026. Earlier 2026 pay dates use 5.19 percent, $12,000 or $24,000 and
$4,000 per dependent (2025 employer's tax guide, updated June 2025).
https://dor.georgia.gov/document/document/2026-employers-tax-guide-updated-september-2026/download
UT: Publication 14 (revised April 2026), schedules effective June 1, 2026, whole dollars; earlier 2026
pay dates use the April 2025 revision (4.5 percent, https://files.tax.utah.gov/tax/forms/2025/pub-14.pdf). https://files.tax.utah.gov/tax/forms/pubs/pub-14.pdf

DE: Division of Revenue, Employer's page (Withholding, section 24), annualized-wage method and the tax
computation table "effective January 1, 2025 (no changes from January 1, 2014)": standard deduction $3,250
($6,500 married filing jointly), $110 credit per exemption. Delaware has published no change for 2026; read
2026-12-24. https://revenue.delaware.gov/employers/

MA: Circular M effective January 1, 2026, pages 12-13, regular pay only (no supplemental wages).
https://www.mass.gov/doc/massachusetts-circular-m-income-tax-withholding-tables-at-50-effective-january-1-2026/download
NM: FYI-104 (2026) percentage tables for weekly, biweekly, semimonthly and monthly pay.
The MA, NM and Indiana figures came from the implementation manual in docs/reference and were checked on
2026-12-29 against Circular M, the USDA National Finance Center's New Mexico bulletin (NFC-26-1776874663) and
Indiana Departmental Notice #1. The manual's semimonthly single New Mexico table had one wrong amount.

Local taxes (Kentucky occupational, Pennsylvania earned income, Michigan city) are not looked up here; a pay run
takes the locality's name and rate from the employer, see aera.payroll_v1.
"""
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

YEAR = 2026
from aera import state_withholding_tables as tables

SUPPORTED = ("AL", "AR", "AZ", "CA", "CO", "CT", "GA", "HI", "IA", "ID", "IL", "IN", "KS", "KY", "LA", "ME", "MI",
             "MD", "MN", "MO", "MS", "MT", "NC", "ND", "NE", "NJ", "NY", "OH", "OK", "OR", "PA", "RI", "SC", "UT", "VA", "VT",
             "WI", "WV", "DE", "MA", "NM", "DC")


def _rows(text):
    """"over base rate, ..." as Decimal rows, for annual bracket tables."""
    return tuple(tuple(Decimal(v) for v in row.split()) for row in text.split(","))


_DE_TABLE = _rows("2000 0 .022, 5000 66 .039, 10000 261 .048, 20000 741 .052, 25000 1001 .0555, 60000 2943.50 .066")
# Annual tables: (over, tax on that amount, rate on the excess). (single or head of household, married)
# KS: KW-100 (Rev. 10-24), table 7. NE: 2026 Circular EN, table 7. OK: 2026 OW-2, table 7.
_TABLES = {
    "KS": (_rows("3605 0 .052, 26605 1196 .0558"), _rows("8240 0 .052, 54240 2392 .0558")),
    "NE": (_rows("3430 0 .0226, 6710 74.13 .0322, 21810 560.35 .0421, 31610 972.93 .0435, "
                 "40130 1343.55 .0448, 75370 2922.30 .046"),
           _rows("8190 0 .0226, 13010 108.93 .0322, 32400 733.29 .0421, 50400 1491.09 .0435, "
                 "62530 2018.75 .0448, 82920 2932.22 .046")),
    "OK": (_rows("10100 0 .025, 11250 28.75 .035, 13550 109.25 .045"),
           _rows("20200 0 .025, 22500 57.50 .035, 27100 218.50 .045")),
}
# RI: 2026 withholding booklet. VT: 2026 GB-1210 annual tables. MN: 2026 booklet computer formula.
# NY: NYS-50-T-NYS (1/26) annual schedules. CA: 2026 Method B tables 5-7.
_TABLES.update({
    "RI": (_rows("0 0 .0375, 82050 3076.88 .0475, 186450 8035.88 .0599"),) * 2,
    "VT": (_rows("3925 0 .0335, 54675 1700.13 .066, 126775 6458.73 .076, 260225 16600.93 .0875"),
           _rows("11775 0 .0335, 96475 2837.45 .066, 216525 10760.75 .076, 323825 18915.55 .0875")),
    "MN": (_rows("4700 0 .0535, 38010 1782.09 .068, 114130 6958.25 .0785, 207850 14315.27 .0985"),
           _rows("14700 0 .0535, 63400 2605.45 .068, 208180 12450.49 .0785, 352630 23789.82 .0985")),
    "NY": (_rows("0 0 .039, 8500 332 .044, 11700 472 .0515, 13900 586 .054, 80650 4190 .059, "
                 "96800 5143 .0703, 107650 5906 .0753, 157650 9673 .064, 215400 13369 .1144, 265400 19091 .0735"),
           _rows("0 0 .039, 8500 332 .044, 11700 472 .0515, 13900 586 .054, 80650 4190 .059, "
                 "96800 5143 .0657, 107650 5855 .0707, 157650 9388 .0801, 211550 13708 .064, "
                 "323200 20854 .1349, 373200 27600 .0735, 1077550 79369 .0765")),
})
_NY_TOP = (Decimal("1077550"), Decimal("2155350"))  # above these Method III applies, which is not included
_CA_SINGLE = _rows("0 0 .011, 11079 121.87 .022, 26264 455.94 .044, 41452 1124.21 .066, 57542 2186.15 .088, "
                   "72724 3522.17 .1023, 371479 34084.81 .1133, 445771 42502.09 .1243, 742953 79441.81 .1353, "
                   "1000000 114220.27 .1463")
_CA_MARRIED = _rows("0 0 .011, 22158 243.74 .022, 52528 911.88 .044, 82904 2248.42 .066, 115084 4372.30 .088, "
                    "145448 7044.33 .1023, 742958 68169.60 .1133, 891542 85004.17 .1243, "
                    "1000000 98485.50 .1353, 1485906 164228.58 .1463")
_CA_HEAD = _rows("0 0 .011, 22173 243.90 .022, 52530 911.75 .044, 67716 1579.93 .066, 83805 2641.80 .088, "
                 "98990 3978.08 .1023, 505208 45534.18 .1133, 606251 56982.35 .1243, 1000000 105925.35 .1353, "
                 "1010417 107334.77 .1463")
# AR: 2026 formula method. (from, rate, minus adjustment)
_AR = [(Decimal(a), Decimal(b), Decimal(c)) for a, b, c in (
    ("5600", ".02", "111.98"), ("11200", ".03", "223.97"), ("16000", ".034", "287.97"),
    ("26400", ".039", "419.96"))]
# ND: 2026 rates booklet, annual tables for Forms W-4 from 2020 on.
_ND = {"single": _rows("57625 0 .0195, 258450 3916.09 .025"), "mfj": _rows("57500 0 .0195, 168525 2164.99 .025"),
       "hoh": _rows("78475 0 .0195, 289675 4118.40 .025")}
# AL: Revenue Department withholding booklet (01/2026), pages 6-7.
# (maximum, minimum, step, per GI step, income where the reduction starts)
_AL_DEDUCTION = {"0": (3000, 2500, 500, 25, 25999), "S": (3000, 2500, 500, 25, 25999),
                 "MS": (4250, 2500, 250, 88, 12999), "M": (8500, 5000, 500, 175, 25999),
                 "H": (5200, 2500, 500, 135, 25999)}
_AL_PERSONAL = {"0": 0, "S": 1500, "MS": 1500, "M": 3000, "H": 3000}
# CO: DR 1098 withholding calculator, November 2025 revision for 2026.
_CO_RATE = Decimal("0.044")
# MO: 2026 Withholding Tax Formula.
_MO_DEDUCTION = {"single": 16100, "spouse_works": 16100, "mfs": 16100, "spouse_not_working": 32200, "hoh": 24150}
_MO_WIDTH = Decimal("1348")
_MO_RATES = tuple(Decimal(r) for r in ("0", "0.02", "0.025", "0.03", "0.035", "0.04", "0.045"))
_MO_TOP = Decimal("0.047")
_LA_RATE, _LA_DEDUCTIONS = Decimal("0.0309"), (Decimal("0"), Decimal("12875"), Decimal("25750"))
_GA_RATE, _GA_FROM, _GA_DEPENDENT = Decimal("0.0499"), date(2026, 5, 11), Decimal("5000")
# Before HB 463 took effect (2025 employer's guide, June 2025): rate, deduction single, joint, per dependent.
_GA_OLD_FROM = date(2025, 7, 1)
_GA_OLD = (Decimal("0.0519"), Decimal("12000"), Decimal("24000"), Decimal("4000"))
_UT_RATE, _UT_PHASEOUT, _UT_FROM = Decimal("0.0445"), Decimal("0.013"), date(2026, 6, 1)
# pay periods a year -> (single base, single threshold, married base, married threshold)
_UT = {52: (9, 180, 19, 360), 26: (19, 360, 37, 719), 24: (20, 390, 40, 779), 12: (40, 779, 81, 1558),
       4: (121, 2337, 243, 4674), 2: (243, 4674, 485, 9348), 1: (485, 9348, 970, 18696)}
# Publication 14 revised April 2025, in force until the 2026 revision: 4.5 percent.
_UT_OLD_RATE, _UT_OLD_FROM = Decimal("0.045"), date(2025, 6, 1)
_UT_OLD = {52: (9, 175, 17, 350), 26: (17, 350, 35, 701), 24: (19, 379, 38, 759), 12: (38, 759, 75, 1518),
           4: (113, 2277, 225, 4553), 2: (225, 4554, 450, 9107), 1: (450, 9107, 900, 18213)}
_AZ_PERCENTS = tuple(Decimal(p) for p in ("0", "0.5", "1.0", "1.5", "2.0", "2.5", "3.0", "3.5"))
_KY_RATE, _KY_DEDUCTION = Decimal("0.035"), Decimal("3360")
_PA_RATE = Decimal("0.0307")
_MI_RATE, _MI_EXEMPTION = Decimal("0.0425"), Decimal("5900")
_IL_RATE, _IL_LINE1, _IL_LINE2 = Decimal("0.0495"), Decimal("2925"), Decimal("1000")


# IN: 2.95% for 2026 (DOR Rates, Fees & Penalties page). Exemption amounts and method from Departmental
# Notice #1; only its January 2027 edition could be obtained, so no 2026 worked example was checked.
_IN_RATE = Decimal("0.0295")
# NC: 3.99% for 2026 (NCDOR Tax Rate Schedules) plus the 0.1% that NC-30 adds for withholding. Deductions,
# allowance and method from NC-30, of which only the 2027 edition could be obtained (its rate is 3.59%).
_NC_RATE = Decimal("0.0409")


class StateWithholdingError(ValueError):
    pass


# 2027 pay dates: only states whose 2027 document was read on 2026-12-29. Every other state with a wage income
# tax is refused for 2027.
# NY: NYS-50-T-NYS (1/27). CA: 2027 Method B. CO: DR 1098 (11/17/26), now graduated. SC: WH-1603F (Rev. 10/28/26).
# IL: IL-700-T effective January 1, 2027. AZ: Form A-4 2027 (same percentages).
# IN: Departmental Notice #1 (R48 / 01-27), 2.90%. NC: NC-30 for 2027, 3.59%. MN: 2027 booklet, computer formula.
# IA: withholding formula effective 1/1/2027. MO: 2027 formula. NE: 2027 Circular EN. OR: 150-206-436 (Rev. 12-28-26).
# RI: 2027 withholding tables booklet. MA: Circular M draft of December 11, 2026 (not final).
# Read 2027-01-01: KY: 2027 formula 42A003 (TCF) (10-2026), with its example. MI: Treasury's 2027 withholding page
# (4.25%, exemption $6,100). MS: Computer Payroll Flowchart revised 11/17/2026 and House Bill 1 of 2025, 3.75%.
# The Mississippi monthly table posted for 2027 still works out to the 2026 rate of 4%, against the law and the
# flowchart, so it is not followed.
# Read later on 2027-01-01: MT: Employer and Information Agent Guide, V5 November 2026 (5.40%; its biweekly joint
# amount is printed once as 2,352 and as 235 in the worked example, and the arithmetic gives 235;
# whole dollars to the nearest, as eight of its nine examples do; the other repeats the 2026 answer). VA: withholding
# tables for January 2027 and later: $9,200 standard deduction.
# https://revenuefiles.mt.gov/files/Forms/Montana_Employer_and_Information_Agent_Guide_2027.pdf
# https://www.tax.virginia.gov/sites/default/files/taxforms/withholding/any/employer-withholding-tables-january-2027-and-later-any.pdf
SUPPORTED_2027 = ("AZ", "CA", "CO", "IA", "IL", "IN", "KY", "MA", "MI", "MN", "MO", "MS", "MT", "NC", "NE", "NY",
                  "OR", "RI", "SC", "VA", "VT")
# Figured on the same rules as 2026 because those are the state's rules for 2027: CT says so (TPG-211, Rev.
# 12/26); DE, KS, PA, UT and WI had no 2027 edition on 2026-12-29 and their publications name no end date. The
# same held on 2027-01-01 for NJ (tables of October 2020), OH (August 2026) and WV (IT-100.2A of 2026).
# OK: the 2027 Packet OW-2 (Revised 11-2026) has the same amounts as 2026. ID: the table of July 23, 2026 is current.
SAME_IN_2027 = ("CT", "DC", "DE", "ID", "KS", "NJ", "OH", "OK", "PA", "UT", "WI", "WV")
# DC: USDA National Finance Center bulletin TAXES-22-28 (the formula it uses for federal payroll, effective 2022,
# no later bulletin found on 2026-12-29). $4,300 comes off annual wages for each D-4 allowance.
_DC = _rows("0 0 .04, 10000 400 .06, 40000 2200 .065, 60000 3500 .085, 250000 19650 .0925, 500000 42775 .0975, "
            "1000000 91525 .1075")
_NE_2027 = (_rows("3530 0 .0226, 6910 76.39 .0322, 22450 576.78 .0369, 32540 949.10 .0381, 41310 1283.24 .0393, "
                  "77590 2709.04 .0403"),
            _rows("8430 0 .0226, 13390 112.10 .0322, 33360 755.13 .0369, 51890 1438.89 .0381, "
                  "64370 1914.38 .0393, 85370 2739.68 .0403"))
_RI_2027 = _rows("0 0 .0375, 84700 3176.25 .0475, 192550 8299.13 .0599, 1000000 56665.39 .0699")
# Oregon's formulas: (over, tax on that amount, rate), before the allowance credit.
_OR_LOW = (_rows("0 272 .0475, 4700 495 .0675, 11750 971 .0875"), _rows("0 272 .0475, 9400 719 .0675, 23500 1671 .0875"))
_MN_2027 = (_rows("4800 0 .0535, 39190 1839.87 .068, 117780 7183.99 .0785, 214540 14779.65 .0985"),
            _rows("15100 0 .0535, 65380 2689.98 .068, 214850 12853.94 .0785, 363990 24561.43 .0985"))
_NY_2027 = (_rows("0 0 .0380, 8500 323 .0430, 11700 461 .0505, 13900 572 .0530, 80650 4109 .0580, 96800 5046 .0694, 107650 5799 .0744, 157650 9517 .0630, 215400 13155 .1187, 265400 19091 .0735"),
            _rows("0 0 .0380, 8500 323 .0430, 11700 461 .0505, 13900 572 .0530, 80650 4109 .0580, 96800 5046 .0647, 107650 5748 .0697, 157650 9231 .0792, 211550 13497 .0630, 323200 20531 .1414, 373200 27599 .0735, 1077550 79369 .0765"))
_CA_2027 = {
    "single": _rows("0 0 .011, 11456 126.02 .022, 27157 471.44 .044, 42861 1162.42 .066, 59498 2260.46 .088, "
                    "75197 3641.97 .1023, 384109 35243.67 .1133, 460927 43947.15 .1243, 768213 82142.80 .1353, "
                    "1000000 113503.58 .1463"),
    "married": _rows("0 0 .011, 22912 252.03 .022, 54314 942.87 .044, 85722 2324.82 .066, 118996 4520.90 .088, "
                     "150394 7283.92 .1023, 768218 70487.32 .1133, 921854 87894.28 .1243, "
                     "1000000 97607.83 .1353, 1536426 170186.27 .1463"),
    "head": _rows("0 0 .011, 22927 252.20 .022, 54316 942.76 .044, 70018 1633.65 .066, 86654 2731.63 .088, "
                  "102356 4113.41 .1023, 522385 47082.38 .1133, 626864 58919.85 .1243, "
                  "1000000 105300.65 .1353, 1034000 109900.85 .1463"),
}
# VT: "Vermont Percentage Method Withholding Tables (for wages paid in 2027)", effective January 1, 2027, annual
# payroll table; one allowance is $5,600 a year. Read 2027-01-02.
# https://tax.vermont.gov/sites/tax/files/documents/TaxTables-2027.pdf
_VT_2027 = (_rows("4050 0 .0335, 56450 1755.40 .066, 130950 6672.40 .076, 268750 17145.20 .0875"),
            _rows("12188 0 .0335, 99638 2929.58 .066, 223638 11113.58 .076, 334438 19534.38 .0875"))
_CO_2027 = _rows("0 0 .037, 25000 925 .042, 100000 4075 .044, 500000 21675 .074, 750000 40175 .079, "
                 "1000000 59925 .084")


def _bracket(rows, amount):
    for over, base, rate in reversed(rows):
        if amount > over:
            return base + (amount - over) * rate
    return Decimal("0")


def _montana(wages, periods, answers, filing_status, year):
    tax = tables.montana(wages, int(periods), filing_status, bool(_number(answers, "both_work", "0")), year)
    if tax is None:
        raise StateWithholdingError("Montana has no withholding table for this pay frequency")
    return tax


def _virginia(annual, periods, answers, deduction):
    """Virginia's formula: the year's tax in whole dollars, spread over the payments."""
    net = max(Decimal("0"), annual - deduction - _whole(answers, "exemptions") * 930
              - _whole(answers, "age_blind") * 800)
    year = _bracket(_rows("0 0 .02, 3000 60 .03, 5000 120 .05, 17000 720 .0575"), net)
    return year.quantize(Decimal("1"), ROUND_HALF_UP) / periods


def _mississippi(annual, periods, answers, filing_status, rate):
    """One payment's tax in whole dollars: the rate on what is over $10,000 after deduction and exemptions."""
    deduction = {"mfj": 2300 if _number(answers, "both_work", "0") else 4600, "hoh": 3400}.get(filing_status, 2300)
    income = annual - deduction - _number(answers, "exemption_amount", "0")
    return (max(Decimal("0"), income - 10000) * rate / periods).quantize(Decimal("1"), ROUND_HALF_UP)


def _tax_2027(state, wages, periods, answers, filing_status, federal):
    """Tax before the employee's extra amount, for one 2027 payment."""
    married, annual, cent = filing_status == "mfj", wages * periods, Decimal("0.01")
    if state == "AZ":
        percent = _number(answers, "percent", "2.0")
        if percent not in _AZ_PERCENTS:
            raise StateWithholdingError("the Arizona percentage must be 0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0 or 3.5")
        return wages * percent / 100
    if state == "VT":
        return _bracket(_VT_2027[married], annual - _whole(answers, "allowances") * 5600) / periods
    if state == "IL":
        exempt = _whole(answers, "line1") * 3025 + _whole(answers, "line2") * _IL_LINE2
        return max(Decimal("0"), wages - (exempt / periods).quantize(cent, ROUND_HALF_UP)) * _IL_RATE
    if state == "IN":
        return _indiana(wages, periods, answers, Decimal("0.029"))
    if state == "MT":
        return _montana(wages, periods, answers, filing_status, year=2027)
    if state == "VA":
        return _virginia(annual, periods, answers, 9200)
    if state == "NC":
        exempt = Decimal("19125") if filing_status == "hoh" else Decimal("12750")
        net = wages - ((exempt + _whole(answers, "allowances") * 2500) / periods).quantize(cent, ROUND_HALF_UP)
        return (max(Decimal("0"), net) * Decimal(".0359")).quantize(Decimal("1"), ROUND_HALF_UP)
    if state == "MN":
        return _bracket(_MN_2027[married], annual - _whole(answers, "allowances") * 5500) / periods
    if state == "IA":
        column = 26800 if married and _number(answers, "spouse_no_income", "0") else (
            20125 if filing_status == "hoh" else 13400)
        per_period = max(Decimal("0"), wages - (Decimal(column) / periods).quantize(cent, ROUND_HALF_UP))
        return max(Decimal("0"), per_period * Decimal(".038") - _number(answers, "allowance_amount", "0") / periods)
    if state == "MA":
        if periods not in tables.MA_PERIODS:
            raise StateWithholdingError("Massachusetts has no formula here for that pay frequency")
        if "fica_now" not in answers or "fica_used" not in answers:
            raise StateWithholdingError("Massachusetts needs this pay's FICA and the deduction already used this year")
        blind = _whole(answers, "blind")
        if blind > 1:
            raise StateWithholdingError("the Massachusetts blindness credit is 0 or 1")
        deduction = min(_number(answers, "fica_now", "0"),
                        max(Decimal("0"), 2000 - _number(answers, "fica_used", "0")))
        return tables.massachusetts(wages, int(periods), _whole(answers, "exemptions"), deduction,
                                    filing_status == "hoh", bool(blind), surtax_over=1143700)
    if state == "MO":
        status = str(answers.get("status", "")).strip().lower()
        if not status:
            if married:
                raise StateWithholdingError("the MO W-4 status (spouse_works or spouse_not_working) is required")
            status = "hoh" if filing_status == "hoh" else "single"
        deductions = {"single": 16600, "spouse_works": 16600, "mfs": 16600, "spouse_not_working": 33200, "hoh": 24925}
        if status not in deductions:
            raise StateWithholdingError("the MO status must be one of " + ", ".join(deductions))
        rest = max(Decimal("0"), annual - deductions[status])
        year_tax = Decimal("0")
        for rate in _MO_RATES:
            year_tax += min(rest, Decimal("1392")) * rate
            rest = max(Decimal("0"), rest - 1392)
        return ((year_tax + rest * _MO_TOP) / periods).quantize(Decimal("1"), ROUND_HALF_UP)
    if state == "KY":
        return max(Decimal("0"), annual - 3470) * _KY_RATE / periods
    if state == "MI":
        exempt = (_whole(answers, "exemptions") * Decimal("6100") / periods).quantize(cent, ROUND_HALF_UP)
        return max(Decimal("0"), wages - exempt) * _MI_RATE
    if state == "MS":
        return _mississippi(annual, periods, answers, filing_status, Decimal(".0375"))
    if state == "NE":
        def nebraska(count):
            return _bracket(_NE_2027[married], annual - count * 2510) / periods

        tax = nebraska(_whole(answers, "allowances"))
        if tax < wages * Decimal("0.015"):
            tax = max(tax, nebraska(2 if married else 1) / 2)
        return tax
    if state == "OR":
        return _oregon_2027(annual, _whole(answers, "allowances"), married, federal, periods)
    if state == "RI":
        exempt = 0 if annual > 300350 else _whole(answers, "exemptions") * 1000
        return _bracket(_RI_2027, annual - exempt) / periods
    if state == "NY":
        net = max(Decimal("0"), annual - (7950 if married else 7400) - _whole(answers, "exemptions") * 1000)
        if net >= _NY_TOP[married]:
            raise StateWithholdingError("New York's top income method is not included")
        return _bracket(_NY_2027[married], net) / periods
    if state == "CO":
        allowance = _number(answers, "allowance", {"mfj": "11000", "hoh": "8500"}.get(filing_status, "5500"))
        return _bracket(_CO_2027, max(Decimal("0"), annual - allowance)) / periods
    if state == "SC":
        count = _whole(answers, "allowances")
        deduction = min(annual / 10, Decimal("3750")) if count else Decimal("0")
        net = max(Decimal("0"), annual - count * 2250 - deduction)
        year_tax = net * Decimal(".0521") - Decimal("611.80") if net >= 19000 else net * Decimal(".0199")
        return year_tax / periods
    count = _whole(answers, "allowances")  # California
    head = filing_status == "hoh"
    larger = head or (married and count >= 2)
    if annual <= (39056 if larger else 19528):
        return Decimal("0")
    taxable = max(Decimal("0"), annual - _whole(answers, "estimated") * 1000 - (11800 if larger else 5900))
    table = _CA_2027["head" if head else "married" if married else "single"]
    year_tax = _bracket(table, taxable).quantize(cent, ROUND_HALF_UP) - count * Decimal("173.80")
    return max(Decimal("0"), year_tax) / periods


def _oregon_2027(income, count, married, federal, periods):
    if federal is None:
        raise StateWithholdingError("Oregon needs the federal income tax withheld")
    wide = married or count >= 3
    if income > (200000 if married else 100000):
        count = 0
    low, step = (250000, 10000) if married else (125000, 5000)
    limit = Decimal("9000")
    if income >= low:
        limit = max(Decimal("0"), Decimal("7200") - 1800 * ((income - low) // step))
    base = max(Decimal("0"), income - min(Decimal(federal) * periods, limit) - (6000 if wide else 3000))
    if income < 50000:
        annual = _bracket(_OR_LOW[wide], base) if base > 0 else Decimal("272")
    elif wide:
        annual = (21218 + (base - 250000) * Decimal(".099") if base >= 250000
                  else 1399 + (base - 23500) * Decimal(".0875"))
    else:
        annual = (10608 + (base - 125000) * Decimal(".099") if base >= 125000
                  else 699 + (base - 11750) * Decimal(".0875"))
    return (max(Decimal("0"), annual - count * 272) / periods).quantize(Decimal("1"), ROUND_HALF_UP)


def _indiana(wages, periods, answers, state_rate):
    """State and county tax on pay after the exemptions, Departmental Notice #1."""
    cent = Decimal("0.01")
    if not str(answers.get("local_rate", "")).strip():
        raise StateWithholdingError("Indiana needs the employee's county income tax rate, for example 2.02")
    rate = _number(answers, "local_rate", "0")
    if rate > Decimal("3.75"):
        raise StateWithholdingError("Indiana county rates are at most 3.75 percent")
    exempt = sum(((_whole(answers, key) * amount / periods).quantize(cent, ROUND_HALF_UP)
                  for key, amount in (("exemptions", 1000), ("dependents", 1500), ("first_time_dependents", 1500),
                                      ("adopted", 3000))), Decimal("0"))
    base = max(Decimal("0"), wages - exempt)
    return (base * state_rate).quantize(cent, ROUND_HALF_UP) + (base * rate / 100).quantize(cent, ROUND_HALF_UP)


def _whole(answers, key):
    value = answers.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise StateWithholdingError(f"{key} must be a whole number of allowances, zero or more")
    return value


def _number(answers, key, default):
    try:
        value = Decimal(str(answers.get(key, "") or default))
    except InvalidOperation:
        raise StateWithholdingError(f"{key} is not a number") from None
    if not value.is_finite() or value < 0:
        raise StateWithholdingError(f"{key} cannot be negative")
    return value


def withholding(state, wages, pay_periods, answers, filing_status="single", pay_date=None, federal=None):
    """Tax for one payment. filing_status may be single, married or mfj, mfs, head_of_household or hoh.
    MA {"exemptions", "blind", "fica_now", "fica_used"}; NM needs nothing. answers is the employee's state certificate, as a dictionary:
    IL {"line1", "line2"} allowances; AZ {"percent"}; MI {"exemptions"}; any state may add
    {"additional": extra amount}. LA {"block_a": 0, 1 or 2}; GA {"dependents"}. IL and LA require one;
    GA and UT also use the filing status and need the pay date.
    AL {"exemption": "0", "S", "MS", "M" or "H", "dependents"} is required, and federal is the federal
    income tax withheld from the same payment. CO {"allowance"} (DR 0004 line 2) is optional.
    IN {"exemptions", "dependents", "adopted", "local_rate"}; the county rate is required. NC {"allowances"}.
    MO {"status"} is needed when married. KS {"personal": 0, 1 or 2, "dependents"} is required.
    NE and OK {"allowances"}; VA {"exemptions", "age_blind"}; WI {"exemptions"}.
    AR, NY, OR (as "allowances"), RI {"exemptions"}; CA {"allowances", "estimated"}; MN, SC, VT {"allowances"};
    ID {"child_allowance"} (yearly dollars). OR also needs federal."""
    if state not in SUPPORTED:
        raise StateWithholdingError(f"state income tax withholding for {state} is not implemented")
    year = int(str(pay_date)[:4]) if pay_date else YEAR
    if year not in (YEAR, 2027):
        raise StateWithholdingError(f"the {year} withholding rules for {state} are not included")
    if year == 2027 and state not in SUPPORTED_2027 + SAME_IN_2027 and not (answers or {}).get("use_2026_rules"):
        raise StateWithholdingError(f"the 2027 withholding rules for {state} are not included; to withhold on the "
                                    "2026 figures instead, answer yes under Use 2026 state rules")
    if state == "IL" and answers is None:
        raise StateWithholdingError("the IL withholding certificate answers are required")
    if state == "LA" and (answers or {}).get("block_a") is None:
        raise StateWithholdingError("the block A entry of the LA Form L-4 (0, 1 or 2) is required")
    answers = answers or {}
    filing_status = {"married": "mfj", "head_of_household": "hoh"}.get(filing_status, filing_status)
    if pay_periods <= 0:
        raise StateWithholdingError("pay periods must be more than zero")
    extra, wages, periods = _number(answers, "additional", "0"), Decimal(wages), Decimal(pay_periods)
    cent = Decimal("0.01")

    if state == "DC":
        annual = Decimal(wages) * Decimal(pay_periods)
        tax = _bracket(_DC, annual - _whole(answers or {}, "allowances") * 4300) / Decimal(pay_periods)
        tax = max(Decimal("0"), tax) + _number(answers or {}, "additional", "0")
        return tax.quantize(Decimal("0.01"), ROUND_HALF_UP)
    if year == 2027 and state in SUPPORTED_2027:
        tax = _tax_2027(state, wages, periods, answers, filing_status, federal)
        return (tax + extra).quantize(cent, ROUND_HALF_UP)

    def taxable(exempt):
        return max(Decimal("0"), wages - exempt.quantize(cent, ROUND_HALF_UP))

    if state in ("GA", "UT"):
        start = _GA_OLD_FROM if state == "GA" else _UT_OLD_FROM
        if pay_date is None or pay_date < start:
            raise StateWithholdingError(f"{state} is only figured for pay dates from {start.isoformat()}; "
                                        "the earlier 2026 rules are not included")
    def bracket(rows, amount):
        for over, base, rate in reversed(rows):
            if amount > over:
                return base + (amount - over) * rate
        return Decimal("0")

    def whole(value):
        return value.quantize(Decimal("1"), ROUND_HALF_UP)

    married = 1 if filing_status == "mfj" else 0
    if state == "MT":
        tax = _montana(wages, periods, answers, filing_status, year=2026)
    elif state == "HI":
        tax = tables.hawaii(wages * periods, _whole(answers, "allowances"), married) / periods
    elif state == "IN":
        tax = _indiana(wages, periods, answers, _IN_RATE)
    elif state == "NC":
        exempt = Decimal("19125") if filing_status == "hoh" else Decimal("12750")
        tax = whole(taxable((exempt + _whole(answers, "allowances") * 2500) / periods) * _NC_RATE)
    elif state == "MD":
        if not str((answers or {}).get("local_rate", "")).strip():
            raise StateWithholdingError("Maryland needs the employee's county income tax rate, for example 3.20")
        rate = _number(answers, "local_rate", "0")
        if not Decimal("2.25") <= rate <= Decimal("3.30"):
            raise StateWithholdingError("Maryland county rates are between 2.25 and 3.30 percent")
        tax = tables.maryland(wages * periods, _whole(answers, "exemptions"), rate,
                              filing_status in ("mfj", "hoh")) / periods
    elif state == "CT":
        code = str((answers or {}).get("code", "")).strip().upper() or {"mfj": "C", "hoh": "B"}.get(filing_status, "A")
        if code not in ("A", "B", "C", "D", "F"):
            raise StateWithholdingError("Connecticut's withholding code is A, B, C, D or F")
        tax = tables.connecticut(wages * periods, code) / periods
    elif state == "NJ":
        rate = str((answers or {}).get("rate", "")).strip().upper() or (
            "B" if filing_status in ("mfj", "hoh") else "A")
        if rate not in ("A", "B", "C", "D", "E"):
            raise StateWithholdingError("New Jersey's rate table is A, B, C, D or E")
        income = max(Decimal("0"), wages * periods - _whole(answers, "exemptions") * 1000)
        tax = tables.new_jersey(income, rate) / periods
    elif state == "ME":
        annual = tables.maine(wages * periods, _whole(answers, "allowances"), married)
        tax = whole(annual / periods)
    elif state == "MS":
        tax = _mississippi(wages * periods, periods, answers, filing_status, Decimal(".04"))
    elif state == "IA":
        column = 26000 if married and _number(answers, "spouse_no_income", "0") else (
            19500 if filing_status == "hoh" else 13000)
        annual = max(Decimal("0"), wages * periods - column) * Decimal(".038") - _number(answers, "allowance_amount", "0")
        tax = max(Decimal("0"), annual) / periods
    elif state == "OH":
        if not pay_date:
            raise StateWithholdingError("Ohio needs the pay date: the formula changed on August 1, 2026")
        tax = tables.ohio(wages * periods, _whole(answers, "exemptions"), str(pay_date) >= "2026-08-01") / periods
    elif state == "WV":
        if not pay_date or str(pay_date) < "2026-06-12":
            raise StateWithholdingError("West Virginia's 2026 tables are used here only for pay dates from June 12, 2026")
        annual = tables.west_virginia(wages * periods, _whole(answers, "exemptions"),
                                      bool(_number(answers, "one_earner", "0")))
        tax = whole(annual / periods)
    elif state == "AR":
        income = max(Decimal("0"), wages * periods - 2470)
        if income < 97801:
            income = (income // 100) * 100 + 50  # middle of the $100 range
        rate, adjustment = Decimal("0"), Decimal("0")
        for start, r, minus in _AR:
            if income >= start:
                rate, adjustment = r, minus
        if income > 94700:  # the adjustment steps down by $10 for each $100, ending at $89.30
            steps = ((income - Decimal("94701")) // 100)
            adjustment = max(Decimal("89.30"), Decimal("399.30") - 10 * steps)
        annual = whole(income * rate - adjustment) - _whole(answers, "exemptions") * 29
        tax = max(Decimal("0"), annual) / periods
    elif state == "CA":
        count = _whole(answers, "allowances")
        income = wages * periods
        head = filing_status == "hoh"
        larger = head or (married and count >= 2)
        if income <= (37791 if larger else 18896):
            tax = Decimal("0")
        else:
            taxable_income = max(Decimal("0"), income - _whole(answers, "estimated") * 1000
                                 - (11412 if larger else 5706))
            table = _CA_HEAD if head else _CA_MARRIED if married else _CA_SINGLE
            annual = bracket(table, taxable_income).quantize(cent, ROUND_HALF_UP) - count * Decimal("168.30")
            tax = max(Decimal("0"), annual) / periods
    elif state == "NY":
        base = (7950 if married else 7400) + _whole(answers, "exemptions") * 1000
        net = max(Decimal("0"), wages * periods - base)
        if net >= _NY_TOP[married]:
            raise StateWithholdingError("New York's top income method is not included")
        tax = bracket(_TABLES["NY"][married], net) / periods
    elif state == "OR":
        if federal is None:
            raise StateWithholdingError("Oregon needs the federal income tax withheld")
        income, count = wages * periods, _whole(answers, "allowances")
        wide = married or count >= 3
        if income > (200000 if married else 100000):
            count = 0
        low, step = (250000, 10000) if married else (125000, 5000)
        limit = Decimal("8750")
        if income >= low:
            limit = max(Decimal("0"), Decimal("7000") - 1750 * ((income - low) // step))
        base = max(Decimal("0"), income - min(Decimal(federal) * periods, limit) - (5820 if wide else 2910))
        if income < 50000:
            rows = (_rows("0 263 .0475, 9100 695 .0675, 22800 1620 .0875") if wide
                    else _rows("0 263 .0475, 4550 479 .0675, 11400 941 .0875"))
            annual = bracket(rows, base) if base > 0 else Decimal("263")
        elif wide:
            annual = (21237 + (base - 250000) * Decimal(".099") if base >= 250000
                      else 1357 + (base - 22800) * Decimal(".0875"))
        else:
            annual = (10618 + (base - 125000) * Decimal(".099") if base >= 125000
                      else 678 + (base - 11400) * Decimal(".0875"))
        tax = whole(max(Decimal("0"), annual - count * 263) / periods)
    elif state == "RI":
        income = wages * periods
        exempt = 0 if income > 290800 else _whole(answers, "exemptions") * 1000
        tax = bracket(_TABLES["RI"][0], income - exempt) / periods
    elif state == "VT":
        tax = bracket(_TABLES["VT"][married], wages * periods - _whole(answers, "allowances") * 5400) / periods
    elif state == "MN":
        tax = bracket(_TABLES["MN"][married], wages * periods - _whole(answers, "allowances") * 5300) / periods
    elif state == "SC":
        count, income = _whole(answers, "allowances"), wages * periods
        deduction = min(income / 10, Decimal("7500")) if count else Decimal("0")
        net = max(Decimal("0"), income - count * 5000 - deduction)
        annual = (net * Decimal(".06") - Decimal("656.10") if net >= 18230
                  else net * Decimal(".03") - Decimal("109.20") if net >= 3640 else Decimal("0"))
        tax = annual / periods
    elif state == "ID":
        over = 32200 if married else 16100
        net = wages * periods - _number(answers, "child_allowance", "0")
        tax = max(Decimal("0"), net - over) * Decimal(".053") / periods
    elif state == "KS":
        if answers.get("personal") is None:
            raise StateWithholdingError("the Kansas K-4 personal allowances (0, 1 or 2) are required")
        personal = _whole(answers, "personal")
        if personal > 2:
            raise StateWithholdingError("Kansas personal allowances must be 0, 1 or 2")
        head = 2320 if filing_status == "hoh" and personal else 0
        exempt = personal * 9160 + head + _whole(answers, "dependents") * 2320
        tax = whole(bracket(_TABLES["KS"][married], wages * periods - exempt) / periods)  # KW-100 allows this
    elif state == "OK":
        exempt = _whole(answers, "allowances") * 1000
        tax = whole(bracket(_TABLES["OK"][married], wages * periods - exempt) / periods)
    elif state == "NE":
        def nebraska(count):
            return bracket(_TABLES["NE"][married], wages * periods - count * 2440) / periods

        tax = nebraska(_whole(answers, "allowances"))
        if tax < wages * Decimal("0.015"):
            # special minimum: at least half of a single person with 1 allowance (married with 2)
            tax = max(tax, nebraska(2 if married else 1) / 2)
    elif state == "ND":
        tax = whole(bracket(_ND.get(filing_status, _ND["single"]), wages * periods) / periods)
    elif state == "VA":
        tax = _virginia(wages * periods, periods, answers, 8750)  # formula for wages paid after July 1, 2025
    elif state == "WI":
        gross = wages * periods
        low, high, full, rate = (25727, 73032, 9461, Decimal(".20")) if married else (17780, 73630, 6702, Decimal(".12"))
        deduction = Decimal("0") if gross >= high else full - max(Decimal("0"), gross - low) * rate
        net = max(Decimal("0"), gross - deduction - _whole(answers, "exemptions") * 400)
        rows = _rows("0 0 .0354, 12760 451.70 .0465, 25520 1045.04 .053, 280950 14582.83 .0765")
        tax = bracket(rows, net) / periods
    elif state == "AL":
        claim = str(answers.get("exemption", "")).strip().upper()
        if claim not in _AL_PERSONAL:
            raise StateWithholdingError("the Alabama Form A-4 exemption (0, S, MS, M or H) is required")
        if federal is None:
            raise StateWithholdingError("Alabama needs the federal income tax withheld")
        income = wages * periods
        top, floor, step, cut, start = _AL_DEDUCTION[claim]
        steps = max(Decimal("0"), income - start) / step
        deduction = max(Decimal(floor), top - cut * steps.to_integral_value(ROUND_CEILING))
        per_dependent = 1000 if income <= 50000 else 500 if income <= 100000 else 300
        net = max(Decimal("0"), income - deduction - Decimal(federal) * periods - _AL_PERSONAL[claim]
                  - _whole(answers, "dependents") * per_dependent)
        first, second = (Decimal("1000"), Decimal("5000")) if claim == "M" else (Decimal("500"), Decimal("2500"))
        annual = (min(net, first) * Decimal("0.02") + min(max(net - first, 0), second) * Decimal("0.04")
                  + max(net - first - second, 0) * Decimal("0.05"))
        tax = annual / periods
    elif state == "CO":
        allowance = _number(answers, "allowance", "11000" if filing_status == "mfj" else "5500")
        tax = max(Decimal("0"), wages * periods - allowance) * _CO_RATE / periods
    elif state == "MO":
        status = str(answers.get("status", "")).strip().lower()
        if not status:
            if filing_status == "mfj":
                raise StateWithholdingError("the MO W-4 status (spouse_works or spouse_not_working) is required")
            status = "hoh" if filing_status == "hoh" else "single"
        if status not in _MO_DEDUCTION:
            raise StateWithholdingError("the MO status must be one of " + ", ".join(_MO_DEDUCTION))
        rest = max(Decimal("0"), wages * periods - _MO_DEDUCTION[status])
        annual = Decimal("0")
        for rate in _MO_RATES:
            annual += min(rest, _MO_WIDTH) * rate
            rest = max(Decimal("0"), rest - _MO_WIDTH)
        tax = ((annual + rest * _MO_TOP) / periods).quantize(Decimal("1"), ROUND_HALF_UP)
    elif state == "LA":
        block = _whole(answers, "block_a")
        if block > 2:
            raise StateWithholdingError("block A must be 0, 1 or 2")
        tax = taxable(_LA_DEDUCTIONS[block] / periods) * _LA_RATE
    elif state == "GA":
        rate, single, joint, each = ((_GA_RATE, Decimal("15000"), Decimal("30000"), _GA_DEPENDENT)
                                     if pay_date >= _GA_FROM else _GA_OLD)
        base = taxable((joint if filing_status == "mfj" else single) / periods)
        dependents = (_whole(answers, "dependents") * each / periods).quantize(cent, ROUND_HALF_UP)
        tax = max(Decimal("0"), base - dependents) * rate
    elif state == "UT":
        if pay_periods not in _UT:
            raise StateWithholdingError("Utah has no schedule here for that pay frequency")
        schedules, rate = (_UT, _UT_RATE) if pay_date >= _UT_FROM else (_UT_OLD, _UT_OLD_RATE)
        single_base, single_over, married_base, married_over = schedules[pay_periods]
        allowance, over = ((married_base, married_over) if filing_status == "mfj"
                           else (single_base, single_over))

        def dollars(value):
            return value.quantize(Decimal("1"), ROUND_HALF_UP)

        reduced = max(Decimal("0"), allowance - dollars(max(Decimal("0"), wages - over) * _UT_PHASEOUT))
        tax = max(Decimal("0"), dollars(wages * rate) - reduced)
    elif state == "IL":
        exempt = _whole(answers, "line1") * _IL_LINE1 + _whole(answers, "line2") * _IL_LINE2
        tax = taxable(exempt / periods) * _IL_RATE
    elif state == "MI":
        tax = taxable(_whole(answers, "exemptions") * _MI_EXEMPTION / periods) * _MI_RATE
    elif state == "PA":
        tax = wages * _PA_RATE
    elif state == "KY":
        tax = max(Decimal("0"), wages * periods - _KY_DEDUCTION) * _KY_RATE / periods
    elif state == "DE":
        income = max(Decimal("0"), wages * periods - (6500 if filing_status == "mfj" else 3250))
        tax = max(Decimal("0"), bracket(_DE_TABLE, income) - 110 * _whole(answers, "exemptions")) / periods
    elif state == "NM":
        frequency = {52: 1, 26: 2, 24: 3, 12: 4}.get(pay_periods)
        if frequency is None:
            raise StateWithholdingError("New Mexico is only figured for weekly, biweekly, semimonthly or monthly pay")
        tax = tables.new_mexico(wages, frequency, filing_status)
    elif state == "MA":
        if pay_periods not in tables.MA_PERIODS:
            raise StateWithholdingError("Massachusetts has no formula here for that pay frequency")
        if "fica_now" not in answers or "fica_used" not in answers:
            raise StateWithholdingError("Massachusetts needs this pay's FICA and the deduction already used this year")
        blind = _whole(answers, "blind")
        if blind > 1:
            raise StateWithholdingError("the Massachusetts blindness credit is 0 or 1")
        deduction = min(_number(answers, "fica_now", "0"),
                        max(Decimal("0"), 2000 - _number(answers, "fica_used", "0")))
        tax = tables.massachusetts(wages, pay_periods, _whole(answers, "exemptions"), deduction,
                                   filing_status == "hoh", bool(blind))
    elif state == "AZ":
        percent = _number(answers, "percent", "2.0")
        if percent not in _AZ_PERCENTS:
            raise StateWithholdingError("the Arizona percentage must be 0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0 or 3.5")
        tax = wages * percent / 100
    else:
        raise StateWithholdingError(f"no withholding rule is written for {state}")
    return (tax + extra).quantize(cent, ROUND_HALF_UP)
