"""State unemployment insurance: taxable wage bases and published rate ranges.

Source: U.S. Department of Labor, ETA, Office of Unemployment Insurance, "Significant Provisions of
State Unemployment Insurance Laws, Effective July 2026", read 2026-12-22 (all six pages, visually).
The DOL calls the report a summary, not an official interpretation of state law. Each employer's own
rate is assigned by the state, so a contribution is only worked out from a rate the user supplies.
Rates exclude surtaxes and non-UI charges. Some wage bases change on January 1: figures are those in
effect July 2026 and are not confirmed for 2027.

Correction: the report's Nevada base of $45,400 is the 2027 amount. DETR (https://detr.nv.gov/Page/UI_Tax) gives
$43,700 for 2026.
"""
from decimal import ROUND_HALF_UP, Decimal

SOURCE_URL = "https://oui.doleta.gov/unemploy/content/sigpros/2020-2029/July2026.pdf"
READ_ON = "2026-12-22"
EFFECTIVE = "2026-07-01"
YEAR = 2026

# state: (wage base, minimum %, maximum %, new-employer base %) ; None = industry average, not published
_TABLE = """
AL 8000 0.20 5.40 2.70
AK 54200 1.00 5.40 1.00
AZ 8000 0.03 8.36 2.00
AR 7000 0.10 6.00 1.8
CA 7000 1.50 6.20 3.40
CO 30600 0.56 7.34 1.53
CT 27000 0.1 10.0 1.9
DE 14500 0.40 5.40 1.0
DC 9000 1.90 7.40 2.70
FL 7000 0.10 5.40 2.70
GA 9500 0.04 8.10 2.64
HI 64500 0.00 5.60 2.40
ID 58300 0.208 5.4 1.00
IL 14250 0.20 6.50 2.80
IN 9500 0.50 7.40 2.50
IA 20400 0.00 5.40 1.00
KS 15100 0.00 6.95 1.75
KY 12000 0.30 9.00 2.70
LA 7000 0.09 6.00 -
ME 12000 0.00 6.29 2.23
MD 8500 0.30 7.50 2.60
MA 15000 0.94 14.37 2.42
MI 9000 0.06 12.2 2.70
MN 44000 0.40 9.30 -
MS 14000 0.00 5.40 1.00
MO 9000 0.00 6.00 2.376
MT 47300 0.00 6.12 -
NE 9000 0.00 5.40 1.25
NV 43700 0.25 5.40 2.95
NH 14000 0.10 7.00 2.7
NJ 44800 0.5 5.8 2.8
NM 34800 0.33 5.40 -
NY 17600 2.025 9.825 4.025
NC 34200 0.06 5.76 1.00
ND 46600 0.07 9.67 1.00
OH 9000 0.40 10.1 2.70
OK 25000 0.2 5.8 1.50
OR 56700 0.90 5.40 2.4
PA 10000 0.75 8.95 3.8220
PR 7000 1.2 5.40 2.80
RI 30800 0.69 9.19 1.00
SC 14000 0.00 5.40 1.00
SD 15000 0.00 8.52 1.20
TN 7000 0.01 10.00 2.70
TX 9000 0.00 6.00 2.70
UT 50700 0.20 7.20 -
VT 15400 0.4 5.4 1.00
VA 8000 0.10 6.20 2.50
VI 32100 2.43 5.40 4.04
WA 78200 0.00 5.40 -
WV 9500 1.40 7.00 2.50
WI 14000 0.00 10.7 2.50
WY 33800 0.10 8.50 -
"""
# Higher bases that apply only to some employers, as printed in the same report.
ALTERNATE_WAGE_BASES = {"MI": (Decimal("9500"), "delinquent employers"),
                        "NE": (Decimal("24000"), "high tax group employers"),
                        "RI": (Decimal("32300"), "high tax group employers")}


class UnemploymentError(ValueError):
    pass


def _build():
    table = {}
    for line in _TABLE.split("\n"):
        if line:
            state, base, low, high, new = line.split()
            table[state] = (Decimal(base), Decimal(low), Decimal(high), None if new == "-" else Decimal(new))
    return table


TABLE = _build()


def info(state):
    """(wage base, minimum %, maximum %, new-employer %) for one jurisdiction."""
    if state not in TABLE:
        raise UnemploymentError(f"no unemployment data for {state!r}")
    return TABLE[state]


# 2027 wage bases, each read on the state's own page or statute (2026-12-29 and 2027-01-01; stored copies read as text).
# Any state not listed is refused until the user enters the base from the employer's rate notice. Left out on purpose:
# RI ($32,000, or $33,500 for the highest-rate employers: the notice decides) and UT, VT, CO and KS, whose 2027
# figures were only found quoted elsewhere because the official page could not be read.
_BASES_2027 = """
AK 56900 https://labor.alaska.gov/estax/2027-industry-rates.html
CA 7000 EDD 2027 rates page; fixed by statute
CT 27900 https://portal.ct.gov/dol/divisions/unemployment-insurance-tax/important-information-regarding-unemployment-insurance-tax-and-benefits-for-2027
DE 16500 19 Del. C. 3302(28)(A)(ix), https://delcode.delaware.gov/title19/c033/sc01/index.html
FL 7000 fixed by statute
IA 21100 https://workforce.iowa.gov/announcement/2026-06-30/iowans-unemployment-benefits-increase-starting-july-5
HI 67200 https://labor.hawaii.gov/ui/tax-rate-schedule-and-weekly-benefit-amount/
ID 61500 https://www.labor.idaho.gov/businesses/unemployment-tax-rates/
IL 14592 820 ILCS 405/235, https://ilga.gov/legislation/ilcs/documents/082004050K235.htm
MN 46000 https://www.uimn.org/employers/employer-account/news-updates/overview-tax-rates.jsp
MO 8500 https://labor.mo.gov/des/employers/tax-rates
MS 14000 Miss. Code 71-5-351(4)
MT 49600 https://uid.dli.mt.gov/employers/
NC 35600 https://www.des.nc.gov/employers/tax-rate-information
ND 47800 https://www.jobsnd.com/sites/default/files/documents/jsnd-documents/UI/V3A_2027%20Experience%20Rate%20Schedule.pdf
NJ 46400 New Jersey DOL 2027 rate notice
NV 45400 https://nevadaworkforce.com/_docs/EDS_Wage-Benefit/MWB-Statewide-2026.pdf
NY 18600 https://dol.ny.gov/bizserve/ui/prg/rate/wbarchive
OK 24400 https://oklahoma.gov/content/dam/ok/en/oesc/images/misc/Employer-Improtant-Numbers-2027.pdf
OR 58600 https://www.oregon.gov/employ/businesses/pages/current-tax-rate.aspx
TX 9000 Texas Labor Code 201.082(1)
WA 82000 ESD release on 2027 wage estimates
WY 34900 https://dws.wyo.gov/dws-division/unemployment-insurance/wyui/unemployment-taxable-wage-base/
"""
_ROWS_2027 = [line.split(" ", 2) for line in _BASES_2027.split("\n") if line]
BASES_2027 = {state: Decimal(base) for state, base, _source in _ROWS_2027}
SOURCES_2027 = {state: source for state, _base, source in _ROWS_2027}


def contribution(state, wages, prior_wages, rate_percent, *, wage_base=None):
    """(taxable wages, contribution) for one employee's payment, given wages already paid this year."""
    base = info(state)[0] if wage_base is None else Decimal(wage_base)
    wages, prior, rate = Decimal(wages), Decimal(prior_wages), Decimal(rate_percent)
    if wages < 0 or prior < 0 or not 0 <= rate <= 20:
        raise UnemploymentError("wages cannot be negative and the rate must be between 0 and 20 percent")
    taxable = max(Decimal("0"), min(wages, base - prior))
    return taxable, (taxable * rate / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
