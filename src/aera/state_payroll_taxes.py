"""Researched 2026 state payroll tax reference and employer-cost calculator.

Every row comes from an official state agency or state legislature page read on 2026-12-20 (see
the source URLs in each row). The table is a reference for the 2026 calendar year. It does not
replace an employer's own rate notice, and some rates depend on industry, payroll size, location
or the employer's experience record.

What each row carries:
- SUTA (state unemployment) taxable wage base for 2026.
- The published new-employer SUTA rate where the state publishes one rate. Where the state has
  no single new-employer rate (industry-rated, payroll-size or mid-year change), the rate is None
  and the note explains what to check. The construction rate is kept separately where published.
- The state employee withholding certificate (form name and official URL), or "Federal W-4".
- State disability / paid family leave programs active in 2026 with employee and employer rates,
  wage caps and the published small-employer rules. "none" means no statewide payroll program
  was found in the reviewed official sources; "unconfirmed" means the absence could not be
  confirmed from a primary source; "not_yet" means the program starts after 2026.
- Workers' compensation agency, official page and whether coverage is required (yes, conditional
  or no). Workers' compensation premium rates are set by insurers or state funds per employer, so
  the calculator takes the rate per $100 of payroll from the user. No rate is built in.

States with an income tax still refuse pay runs in aera.payroll_v1 unless they are confirmed
no-wage-tax states. This module does not calculate state income tax withholding; it calculates
SUTA, disability/PFML contributions and workers' compensation from a typed rate.
"""
import csv
import io
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CHECKED = "2026-12-20"
CENT = Decimal("0.01")
LEAVE_STATUSES = ("program", "none", "unconfirmed", "not_yet")
LEAVE_LABELS = {"program": "State program active in 2026",
                "none": "No statewide payroll program identified",
                "unconfirmed": "Not confirmed from a primary source",
                "not_yet": "Starts after 2026"}
WC_STATUSES = ("yes", "conditional", "no")
WC_LABELS = {"yes": "Required for covered employers",
             "conditional": "Required with employee-count or industry conditions",
             "no": "Not required for most private employers"}
EMPLOYER_SIZES = ("standard", "small", "exempt")


class StatePayrollError(ValueError):
    """Refused with a reason. Nothing was calculated."""


@dataclass(frozen=True)
class LeaveProgram:
    name: str
    employee_rate: object  # percent of wages, Decimal or None
    employer_rate: object  # percent of wages for a standard employer, Decimal or None
    wage_cap: object  # annual wage cap in USD, or None when there is no cap
    employee_rate_small: object = None  # None means the same as employee_rate
    employer_rate_small: object = None  # None means the same as employer_rate
    employee_cap_annual: object = None  # maximum employee contribution per year, if published
    employer_wage_cap: object = None  # separate employer cap, if published
    note: str = ""
    url: str = ""


@dataclass(frozen=True)
class StatePayrollRule:
    code: str
    name: str
    suta_wage_base: object
    suta_new_rate: object  # Decimal percent, or None when the state has no single rate
    suta_construction_rate: object
    suta_range: str
    suta_note: str
    suta_agency: str
    suta_url: str
    w4_form: str
    w4_url: str
    leave_status: str
    leave_note: str
    leave_url: str
    programs: tuple
    wc_required: str
    wc_note: str
    wc_agency: str
    wc_url: str


def _dec(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise StatePayrollError("value cannot be a boolean")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise StatePayrollError(f"{value!r} is not a number") from None
    if not number.is_finite():
        raise StatePayrollError(f"{value!r} is not a finite number")
    return number


def _p(name, employee_rate, employer_rate, wage_cap=None, *, employee_rate_small=None,
       employer_rate_small=None, employee_cap_annual=None, employer_wage_cap=None, note="", url=""):
    values = [_dec(employee_rate), _dec(employer_rate)]
    for value in values:
        if value is None or value < 0 or value > 100:
            raise StatePayrollError(f"leave rate out of range for {name}")
    for optional in (wage_cap, employee_rate_small, employer_rate_small, employee_cap_annual,
                     employer_wage_cap):
        number = _dec(optional)
        if number is not None and number < 0:
            raise StatePayrollError(f"negative value for {name}")
    return LeaveProgram(name, values[0], values[1], _dec(wage_cap), _dec(employee_rate_small),
                        _dec(employer_rate_small), _dec(employee_cap_annual),
                        _dec(employer_wage_cap), note, url)


def _row(**kw):
    for key in ("suta_wage_base", "suta_new_rate", "suta_construction_rate"):
        kw[key] = _dec(kw[key])
    if kw["suta_wage_base"] is None or kw["suta_wage_base"] <= 0:
        raise StatePayrollError(f"SUTA wage base missing for {kw['code']}")
    for key in ("suta_new_rate", "suta_construction_rate"):
        if kw[key] is not None and not (0 <= kw[key] <= 100):
            raise StatePayrollError(f"SUTA rate out of range for {kw['code']}")
    if kw["leave_status"] not in LEAVE_STATUSES:
        raise StatePayrollError(f"bad leave status for {kw['code']}")
    if kw["wc_required"] not in WC_STATUSES:
        raise StatePayrollError(f"bad workers comp status for {kw['code']}")
    if not kw["suta_url"].startswith(("https://", "http://")) or not kw["wc_url"].startswith(("https://", "http://")):
        raise StatePayrollError(f"source URL must start with http:// or https:// for {kw['code']}")
    programs = tuple(kw.pop("programs", ()))
    if kw["leave_status"] == "program" and not programs:
        raise StatePayrollError(f"program state {kw['code']} has no leave program rows")
    return StatePayrollRule(programs=programs, **kw)


_ROWS = (
    _row(code="AL", name="Alabama", suta_wage_base="8000", suta_new_rate="2.7",
         suta_construction_rate=None, suta_range="0.20%-6.80%",
         suta_note="New-employer rate 2.70%. Rate range includes the Employment Security Enhancement Assessment and possible shared cost.",
         suta_agency="Alabama Department of Workforce", suta_url="https://workforce.alabama.gov/employers/faq",
         w4_form="Form A-4", w4_url="https://www.revenue.alabama.gov/wp-content/uploads/2025/04/A4_0425.pdf",
         leave_status="unconfirmed", leave_note="No statewide payroll-funded disability or paid-family-leave program confirmed from official sources.", leave_url="",
         programs=(), wc_required="conditional",
         wc_note="Generally required at 5 or more employees; special rule for new single-family home construction; domestic, farm and casual employment exceptions.",
         wc_agency="Alabama Department of Labor", wc_url="https://adol.alabama.gov/insurance-requirement-information"),

    _row(code="AK", name="Alaska", suta_wage_base="54200", suta_new_rate="1.0",
         suta_construction_rate=None, suta_range="1.00%-5.40%",
         suta_note="New-employer employer rate is the listed industry rate (1.00% in the 2026 table). Employees also pay a 0.50% UI contribution.",
         suta_agency="Alaska Department of Labor and Workforce Development, Employment Security Tax",
         suta_url="https://labor.alaska.gov/estax/2026-industry-rates.html",
         w4_form="Federal W-4", w4_url="https://tax.alaska.gov/programs/programs/index.aspx?10001",
         leave_status="program", leave_note="Employee UI contribution is deducted from wages; no state disability or paid-family-leave payroll program was confirmed.",
         leave_url="https://labor.alaska.gov/estax/2026-industry-rates.html",
         programs=(_p("Employee UI contribution", "0.50", "0", "54200",
                     note="0.50% deducted from employee wages up to the taxable wage base. Employer UI is in the SUTA column.",
                     url="https://labor.alaska.gov/estax/2026-industry-rates.html"),),
         wc_required="yes", wc_note="Required unless approved as a self-insurer; some business owners may be exempt from insuring themselves.",
         wc_agency="Alaska Department of Labor and Workforce Development, Workers' Compensation Division",
         wc_url="https://labor.alaska.gov/wc/er-profit.html"),

    _row(code="AZ", name="Arizona", suta_wage_base="8000", suta_new_rate="2.0",
         suta_construction_rate=None, suta_range="0.03%-8.36%",
         suta_note="New-employer rate 2.00%; 2026 chart range for adjusted experienced rates.",
         suta_agency="Arizona Department of Economic Security", suta_url="https://des.az.gov/sites/default/files/dl/UIT-0603A_FY26.pdf",
         w4_form="Form A-4", w4_url="https://azdor.gov/forms/withholding-forms/arizona-withholding-percentage-election",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Employers generally must cover employees through an authorized carrier or approved self-insurance.",
         wc_agency="Industrial Commission of Arizona", wc_url="https://www.azica.gov/obtaining-workers-compensation-coverage-information"),

    _row(code="AR", name="Arkansas", suta_wage_base="7000", suta_new_rate="2.0",
         suta_construction_rate=None, suta_range="0.20%-5.10% (deficit levels 6.1%, 8.1%, 10.1%)",
         suta_note="Listed new-employer rate 2.00%. The agency page also lists a 0.20% stabilization rate separately; check whether it is added to your rate.",
         suta_agency="Arkansas Department of Commerce, Division of Reemployment",
         suta_url="https://dws.arkansas.gov/workforce-services/employers/employer-ui-information",
         w4_form="AR4EC", w4_url="https://www.dfa.arkansas.gov/wp-content/uploads/AR4EC2026.pdf",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="conditional",
         wc_note="Generally required at 3 or more employees, with lower thresholds for some building and contract work.",
         wc_agency="Arkansas Workers' Compensation Commission", wc_url="https://labor.arkansas.gov/workers-comp/awcc-about-us/basic-facts/"),

    _row(code="CA", name="California", suta_wage_base="7000", suta_new_rate="3.4",
         suta_construction_rate=None, suta_range="1.50%-6.20%",
         suta_note="New-employer UI rate 3.40%; FUTA credit reduction state in 2026 (see Form 940).",
         suta_agency="California Employment Development Department (EDD)",
         suta_url="https://edd.ca.gov/en/payroll_taxes/rates_and_withholding/",
         w4_form="DE 4", w4_url="https://edd.ca.gov/en/payroll_taxes/rates_and_withholding/",
         leave_status="program", leave_note="State Disability Insurance (SDI) includes Paid Family Leave. Employee-funded with no wage cap in 2026.",
         leave_url="https://edd.ca.gov/siteassets/files/pdf_pub_ctr/de201.pdf",
         programs=(_p("State Disability Insurance (SDI), including Paid Family Leave", "1.3", "0", None,
                     note="Employee-only; no wage cap in 2026.", url="https://edd.ca.gov/siteassets/files/pdf_pub_ctr/de201.pdf"),),
         wc_required="yes", wc_note="Employers with one or more employees generally must provide coverage.",
         wc_agency="California Department of Industrial Relations, Division of Workers' Compensation",
         wc_url="https://www.dir.ca.gov/DWC/Employer.htm"),

    _row(code="CO", name="Colorado", suta_wage_base="30600", suta_new_rate="3.05",
         suta_construction_rate="6.285", suta_range="",
         suta_note="Combined introductory rate 3.05% for non-construction, general construction and trades; 6.285% for heavy construction.",
         suta_agency="Colorado Department of Labor and Employment, Unemployment Insurance Division",
         suta_url="https://cdle.colorado.gov/ui/employers/requirements/premiums/introductory-rates",
         w4_form="DR 0004 (optional; Federal W-4 if not submitted)", w4_url="https://tax.colorado.gov/DR0004",
         leave_status="program", leave_note="Colorado FAMLI. Total premium 0.88% up to the Social Security wage cap; employers under 10 employees pay no employer share.",
         leave_url="https://famli.colorado.gov/employers",
         programs=(_p("Colorado FAMLI", "0.44", "0.44", "184500", employer_rate_small="0",
                     note="Employee share up to 0.44%; standard employer share 0.44%; employers with fewer than 10 employees owe no employer share.",
                     url="https://famli.colorado.gov/employers"),),
         wc_required="yes", wc_note="Generally required for covered workers, with statutory exceptions; insurance or approved self-insurance.",
         wc_agency="CDLE Division of Workers' Compensation", wc_url="https://cdle.colorado.gov/dwc/employers/coverage-requirements"),

    _row(code="CT", name="Connecticut", suta_wage_base="27000", suta_new_rate="1.9",
         suta_construction_rate=None, suta_range="1.10%-9.90%",
         suta_note="New-employer rate 1.90%; range includes the 1.0% fund-solvency rate and charged-rate adjustments.",
         suta_agency="Connecticut Department of Labor, UI Tax Division",
         suta_url="https://portal.ct.gov/dol/divisions/unemployment-insurance-tax/information-on-unemployment-tax-rate-for-calendar-year-2026?language=en_US",
         w4_form="CT-W4", w4_url="https://portal.ct.gov/drs/drs-forms/current-year-forms/withholding-forms",
         leave_status="program", leave_note="CT Paid Leave; employee-funded 0.50% of wages up to the Social Security wage cap. No employer rate.",
         leave_url="https://www.ctpaidleave.org/remit-contributions",
         programs=(_p("CT Paid Leave", "0.5", "0", "184500",
                     note="Employee-funded; no employer match.", url="https://www.ctpaidleave.org/remit-contributions"),),
         wc_required="yes", wc_note="Coverage is generally required for employees, with few exceptions.",
         wc_agency="Connecticut Workers' Compensation Commission", wc_url="http://portal.ct.gov/wcc/knowledge-base/articles/employers/workers-compensation-insurance"),

    _row(code="DE", name="Delaware", suta_wage_base="14500", suta_new_rate="1.0",
         suta_construction_rate=None, suta_range="0.30%-5.40% (delinquent 6.30%)",
         suta_note="New-employer rate 1.00% (including new construction).",
         suta_agency="Delaware Department of Labor, Division of Unemployment Insurance",
         suta_url="http://labor.delaware.gov/divisions/unemployment-insurance/employer-services",
         w4_form="DE-W4 (or Federal W-4)", w4_url="https://revenuefiles.delaware.gov/2021/DE-W4.pdf",
         leave_status="program", leave_note="Delaware Paid Leave. 25+ employees: 0.80% total, up to 0.40% employee; 10-24 employees: parental leave only 0.32% total, up to 0.16% employee; under 10 exempt.",
         leave_url="https://labor.delaware.gov/delaware-paid-leave/",
         programs=(_p("Delaware Paid Leave", "0.40", "0.40", "184500", employee_rate_small="0.16",
                     employer_rate_small="0.16",
                     note="25+ employees: 0.80% total, may deduct up to half (0.40%) from employees. 10-24 employees: parental leave only, 0.32% total, up to 0.16% employee. Under 10 employees exempt. The standard rates apply to employers with 25 or more employees; the small rates apply to employers with 10-24 employees.",
                     url="https://labor.delaware.gov/delaware-paid-leave/"),),
         wc_required="yes", wc_note="Generally required for one or more employees; insurance or approved self-insurance, with exceptions.",
         wc_agency="Delaware Department of Labor, Office of Workers' Compensation",
         wc_url="https://industrialaffairs.delaware.gov/-workers-compensation-enforcement"),

    _row(code="DC", name="District of Columbia", suta_wage_base="9000", suta_new_rate="2.9",
         suta_construction_rate=None, suta_range="1.90%-7.40%",
         suta_note="New-employer rate 2.70% plus 0.20% administrative assessment = 2.90% combined.",
         suta_agency="DC Department of Employment Services, Unemployment Compensation",
         suta_url="https://does.dc.gov/service/employer-tax-information-unemployment-insurance",
         w4_form="Form D-4", w4_url="https://otr.cfo.dc.gov/page/withholding-tax-forms",
         leave_status="program", leave_note="DC Universal Paid Leave; employer-funded 0.75% of covered wages. Employee withholding is 0% in 2026.",
         leave_url="https://dcpaidfamilyleave.dc.gov/employer-information",
         programs=(_p("DC Universal Paid Leave", "0", "0.75", None,
                     note="Employer-funded; employee withholding 0% in 2026.",
                     url="https://dcpaidfamilyleave.dc.gov/employer-information"),),
         wc_required="yes", wc_note="Required for private employers with exceptions, for example independent contractors and unpaid volunteers; self-insurance permitted.",
         wc_agency="DC Department of Employment Services, Office of Workers' Compensation",
         wc_url="https://does.dc.gov/page/workers-compensation-does"),

    _row(code="FL", name="Florida", suta_wage_base="7000", suta_new_rate="2.7",
         suta_construction_rate=None, suta_range="0.10%-5.40%",
         suta_note="New-employer rate 2.70%; the Short-Time Compensation exception may apply.",
         suta_agency="Florida Department of Revenue", suta_url="https://floridarevenue.com/taxes/taxesfees/Pages/rt_rate.aspx",
         w4_form="Federal W-4", w4_url="https://floridarevenue.com/faq/Pages/FAQDetails.aspx?FAQID=1466",
         leave_status="none", leave_note="Florida has no personal income tax. No statewide payroll-funded disability or paid-family-leave program identified in the reviewed sources.", leave_url="",
         programs=(), wc_required="conditional",
         wc_note="Generally one employee in construction, four in non-construction; agricultural thresholds apply.",
         wc_agency="Florida Department of Financial Services, Division of Workers' Compensation",
         wc_url="https://myfloridacfo.com/division/wc/employer/coverage-requirements"),

    _row(code="GA", name="Georgia", suta_wage_base="9500", suta_new_rate="2.70",
         suta_construction_rate=None, suta_range="Not published as a public table",
         suta_note="New-employer total 2.70% = 2.64% contribution + 0.06% administrative assessment. Individual 2026 rates are on the employer notice (DOL-626).",
         suta_agency="Georgia Department of Labor", suta_url="https://dol.georgia.gov/blog-post/2025-12-23/2026-employer-tax-rates-available-now",
         w4_form="G-4", w4_url="https://dor.georgia.gov/document/form/tsdemployeeswithholdingallowancecertificateg-4pdf/download",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in the reviewed sources.", leave_url="",
         programs=(), wc_required="conditional", wc_note="Generally required at 3 or more regularly employed workers, with exceptions.",
         wc_agency="Georgia State Board of Workers' Compensation", wc_url="http://sbwc.georgia.gov/employer-information"),

    _row(code="HI", name="Hawaii", suta_wage_base="64500", suta_new_rate="2.4",
         suta_construction_rate=None, suta_range="0.00%-5.60%",
         suta_note="New-employer rate 2.40%.",
         suta_agency="Hawaii Department of Labor and Industrial Relations, Unemployment Insurance",
         suta_url="https://labor.hawaii.gov/ui/tax-rate-schedule-and-weekly-benefit-amount",
         w4_form="Form HW-4", w4_url="https://tax.hawaii.gov/forms/a1_b1_5whhold/",
         leave_status="program", leave_note="Temporary Disability Insurance (TDI): employee deduction up to 0.5% of weekly wages, capped at $7.50 per week. Employer pays at least half of the plan premium (no fixed state rate).",
         leave_url="https://labor.hawaii.gov/dcd/tdi/",
         programs=(_p("Temporary Disability Insurance (TDI)", "0.5", "0", None, employee_cap_annual="390.00",
                     note="Up to 0.5% of weekly wages, capped at $7.50 per week ($390.00 per year). Employer pays at least half the approved plan premium; no fixed state employer rate.",
                     url="https://labor.hawaii.gov/dcd/files/2025/12/2026-Maximum-Weekly-Wage-Base.pdf"),),
         wc_required="yes", wc_note="Generally required for one or more employees, with statutory exclusions; insured or approved self-insurance.",
         wc_agency="Hawaii DLIR Disability Compensation Division", wc_url="https://labor.hawaii.gov/dcd/HOME/ABOUTWC"),

    _row(code="ID", name="Idaho", suta_wage_base="58300", suta_new_rate="1.0",
         suta_construction_rate=None, suta_range="",
         suta_note="Standard new-employer total 1.000% = 0.970% UI + 0.030% workforce development.",
         suta_agency="Idaho Department of Labor", suta_url="https://labor.idaho.gov/wp-content/uploads/2024/12/Tax-rate_Class-array_2026.pdf",
         w4_form="Form ID W-4", w4_url="https://tax.idaho.gov/document-mngr/forms_EFO00307",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Required with statutory exceptions, for example some household, family-member and owner/officer situations.",
         wc_agency="Idaho Industrial Commission", wc_url="https://iic.idaho.gov/employer-compliance-division/employer-information/employers-faqs/"),

    _row(code="IL", name="Illinois", suta_wage_base="14250", suta_new_rate="3.35",
         suta_construction_rate=None, suta_range="0.75%-7.05%",
         suta_note="New-employer rate 3.350% (includes 0.550% Fund Building Rate); 3.450% for new employers in NAICS sector 56.",
         suta_agency="Illinois Department of Employment Security",
         suta_url="https://ides.illinois.gov/content/dam/soi/en/web/ides/ides_forms_and_publications/EA-50_2026.pdf",
         w4_form="IL-W-4", w4_url="https://tax.illinois.gov/content/dam/soi/en/web/tax/forms/withholding/documents/currentyear/il-w-4.pdf",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in the reviewed sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Generally required even with one employee, with exemptions and exclusions.",
         wc_agency="Illinois Workers' Compensation Commission", wc_url="https://iwcc.illinois.gov/about/insurance.html"),

    _row(code="IN", name="Indiana", suta_wage_base="9500", suta_new_rate="2.5",
         suta_construction_rate=None, suta_range="",
         suta_note="Typical new-employer rate 2.50%; construction gets 2.50% or the lesser of 4.0% or the construction average; government 1.6%.",
         suta_agency="Indiana Department of Workforce Development",
         suta_url="https://www.in.gov/dwd/indiana-unemployment/employers/employer-guide/rate-computation/new-employer-premium-rate",
         w4_form="WH-4", w4_url="https://www.in.gov/dor/tax-forms/withholding-tax-forms",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Employers generally must insure or obtain authority to self-insure, subject to statutory exemptions.",
         wc_agency="Workers' Compensation Board of Indiana", wc_url="https://www.in.gov/wcb/compliance"),

    _row(code="IA", name="Iowa", suta_wage_base="20400", suta_new_rate="1.0",
         suta_construction_rate="5.4", suta_range="0.00%-5.40%",
         suta_note="New-employer rate 1.0% non-construction, 5.4% construction, 0.1% government.",
         suta_agency="Iowa Workforce Development",
         suta_url="https://workforce.iowa.gov/employers/unemployment-insurance/ui-tax-and-audit/unemployment-insurance-taxes",
         w4_form="IA W-4", w4_url="https://revenue.iowa.gov/media/4324/download?inline",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Most employers must insure or qualify as self-insured; statutory exceptions apply.",
         wc_agency="Iowa Department of Inspections, Appeals, and Licensing, Workers' Compensation Division",
         wc_url="http://dial.iowa.gov/hearings/workers-comp/compliance"),

    _row(code="KS", name="Kansas", suta_wage_base="15100", suta_new_rate="1.75",
         suta_construction_rate="5.55", suta_range="0.00%-6.95%",
         suta_note="New-employer rate 1.75%; 5.55% for new construction employers.",
         suta_agency="Kansas Department of Labor", suta_url="https://www.dol.ks.gov/employers",
         w4_form="K-4", w4_url="https://ksrevenue.gov/k4info.html",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Required with exceptions for certain agricultural employment and employers with gross annual payroll of $20,000 or less.",
         wc_agency="Kansas Department of Labor, Workers Compensation Division", wc_url="https://www.dol.ks.gov/employers/workers-compensation"),

    _row(code="KY", name="Kentucky", suta_wage_base="12000", suta_new_rate="2.7",
         suta_construction_rate="9.0", suta_range="",
         suta_note="New employers with fewer than three years of experience are assigned at least 2.70%; new construction gets the highest applicable schedule rate, 9.00% in 2026.",
         suta_agency="Kentucky Office of Unemployment Insurance",
         suta_url="https://ui.ky.gov/Documents/KY-OUI_Employer%20Guide_2026.pdf",
         w4_form="K-4", w4_url="https://revenue.ky.gov/Forms/42A804%20%28K-4%29%20%282026%29.pdf",
         leave_status="unconfirmed", leave_note="No statewide payroll-funded disability or paid-family-leave program confirmed from official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Generally required for one or more covered employees, with statutory exceptions.",
         wc_agency="Kentucky Department of Workers' Claims", wc_url="https://elc.ky.gov/Workers-Compensation/Pages/Employer-Responsibilities.aspx"),

    _row(code="LA", name="Louisiana", suta_wage_base="7000", suta_new_rate=None,
         suta_construction_rate=None, suta_range="Maximum 6.20%; new employers at least 1.00% for the first three years",
         suta_note="New-employer rate is the weighted average for the employer's two-digit NAICS industry; the 2026 table maximum is 6.20%.",
         suta_agency="Louisiana Workforce Commission, Unemployment Insurance",
         suta_url="https://www.laworks.net/UnemploymentInsurance/UI_LAInsuranceTaxRates.asp",
         w4_form="R-1300 (L-4)", w4_url="https://revenue.la.gov/tax-forms/businesses/r-1300-tf-01-02-2025",
         leave_status="unconfirmed", leave_note="No statewide mandatory payroll-funded disability or paid-family-leave program confirmed from official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Generally required for covered employees, including one-employee employers, with statutory exclusions.",
         wc_agency="Louisiana Workforce Commission, Office of Workers' Compensation Administration",
         wc_url="https://www.laworks.net/FAQs/FAQ_WorkComp_EmployerCoverage.asp"),

    _row(code="ME", name="Maine", suta_wage_base="12000", suta_new_rate="2.54",
         suta_construction_rate=None, suta_range="",
         suta_note="New-employer combined rate 2.54% = 2.23% UI + 0.14% CSSF + 0.17% UPAF.",
         suta_agency="Maine Department of Labor, Bureau of Unemployment Compensation",
         suta_url="https://www.maine.gov/unemployment/docs/2026/employers/uitaxrates2026.pdf",
         w4_form="Form W-4ME", w4_url="https://www.maine.gov/revenue/sites/maine.gov.revenue/files/inline-files/26_form_w-4me_fillable.pdf",
         leave_status="program", leave_note="Maine Paid Family and Medical Leave. Employers with 15+ employees: 1.0% total, up to 0.5% employee; under 15 employees: 0.5% program rate, up to 0.5% employee deduction.",
         leave_url="https://www.maine.gov/paidleave/docs/2026/employers/faq/employerFAQenglish.pdf",
         programs=(_p("Maine Paid Family and Medical Leave", "0.50", "0.50", "184500", employer_rate_small="0",
                     note="15+ employees: 1.0% total with up to 0.5% deducted from employees. Under 15 employees: 0.5% program rate; the agency FAQ allows up to 0.5% employee deduction. Check the statute for the exact small-employer split.",
                     url="https://www.maine.gov/paidleave/docs/2026/employers/faq/employerFAQenglish.pdf"),),
         wc_required="yes", wc_note="Required with limited exceptions; private employers must secure compensation by insurance or self-insurance.",
         wc_agency="Maine Workers' Compensation Board", wc_url="https://www.maine.gov/wcb/Departments/coverage/verification.html"),

    _row(code="MD", name="Maryland", suta_wage_base="8500", suta_new_rate=None,
         suta_construction_rate=None, suta_range="New-account rate 1.0%-2.6%",
         suta_note="New-account rate range 1.0%-2.6%. Out-of-state-headquartered construction employers use the construction-industry average rate.",
         suta_agency="Maryland Department of Labor, Division of Unemployment Insurance",
         suta_url="https://labor.maryland.gov/unemployment-insurance/employer-agent/tax-rate.shtml",
         w4_form="MW507", w4_url="https://www.marylandcomptroller.gov/content/dam/mdcomp/tax/forms/2026/mw507.pdf",
         leave_status="not_yet", leave_note="FAMLI payroll contributions begin January 1, 2027. The announced 2027 rate is 0.9% of wages up to the Social Security wage cap. No 2026 contribution rate.",
         leave_url="https://paidleave.maryland.gov/about-the-program/frequently-asked-questions/contributions",
         programs=(), wc_required="yes", wc_note="Generally required with few exceptions for employers with one or more employees; approved self-insurance allowed.",
         wc_agency="Maryland Workers' Compensation Commission", wc_url="https://newweb.wcc.state.md.us/employers.html"),

    _row(code="MA", name="Massachusetts", suta_wage_base="15000", suta_new_rate="2.42",
         suta_construction_rate="6.08", suta_range="0.94%-14.37%",
         suta_note="New-employer rate 2.42%; construction 6.08%. A separate COVID Recovery Assessment may increase the effective rate.",
         suta_agency="Massachusetts Department of Unemployment Assistance",
         suta_url="https://www.mass.gov/info-details/employer-contributions-to-unemployment",
         w4_form="M-4 (plus Federal W-4)", w4_url="https://mass.gov/doc/form-m-4-massachusetts-employees-withholding-exemption-certificate/download",
         leave_status="program", leave_note="Massachusetts PFML. Total 0.88% up to the Social Security wage cap; employees may be charged up to 0.46%; employers with 25 or more covered individuals contribute at least 0.42%; under 25 no employer share.",
         leave_url="https://www.mass.gov/info-details/pfml-workplace-poster-notices-and-rate-sheets-for-massachusetts-employers",
         programs=(_p("Massachusetts PFML", "0.46", "0.42", "184500", employer_rate_small="0",
                     note="Employees may be charged up to 0.46% (medical 0.28% + family 0.18%). Employers with 25 or more covered individuals contribute at least 0.42%; under 25 no employer share.",
                     url="https://www.mass.gov/info-details/pfml-workplace-poster-notices-and-rate-sheets-for-massachusetts-employers"),),
         wc_required="yes", wc_note="Generally required for employees; domestic employees have a 16-hour-per-week threshold; specified owners and partners may be exempt for themselves.",
         wc_agency="Massachusetts Department of Industrial Accidents", wc_url="https://www.mass.gov/info-details/workers-compensation-insurance-requirements"),

    _row(code="MI", name="Michigan", suta_wage_base="9000", suta_new_rate="2.7",
         suta_construction_rate="5.0", suta_range="0.06%-12.2% (up to 15.2% with penalty)",
         suta_note="New-employer rate 2.7% for the first two years; construction 5.0%. Wage base is $9,000 ($9,500 for delinquent employers).",
         suta_agency="Michigan Unemployment Insurance Agency (UIA), LEO",
         suta_url="https://www.michigan.gov/leo/bureaus-agencies/uia/employers/about-taxes-and-ui/unemployment-insurance-taxes",
         w4_form="MI-W4", w4_url="https://www.michigan.gov/taxes/biz-forms/withholding/2026-withholding-tax-forms",
         leave_status="none", leave_note="No mandatory statewide payroll-funded disability or paid-family-leave contribution confirmed for 2026.", leave_url="",
         programs=(), wc_required="conditional",
         wc_note="Required when covered by the Act, for example 3 or more regular employees, or 1 or more employees working 35+ hours per week for 13 weeks; exemptions apply.",
         wc_agency="Workers' Disability Compensation Agency (WDCA), Michigan LEO",
         wc_url="https://www.michigan.gov/leo/bureaus-agencies/wdca/insurance-requirements/pages/workers-disability-compensation-insurance-requirements"),

    _row(code="MN", name="Minnesota", suta_wage_base="44000", suta_new_rate=None,
         suta_construction_rate=None, suta_range="New-employer industry rates 1.00%-8.90% (before other rate factors)",
         suta_note="New-employer rate is assigned by industry; the 2026 table ranges from 1.00% to 8.90%. The state also lists a 0.40% base tax rate and a 14.00% additional assessment among 2026 rate factors.",
         suta_agency="Minnesota Department of Employment and Economic Development, Unemployment Insurance",
         suta_url="https://mn.gov/uimn/employers/wages-taxes/tax-rates/new-employer-rates.jsp",
         w4_form="W-4MN", w4_url="https://www.revenue.state.mn.us/sites/default/files/2026-04/w-4mn.pdf",
         leave_status="program", leave_note="Minnesota Paid Leave. Total 0.88%; employees may be charged up to 0.44%; standard employer share 0.44%. Premium wages capped at $185,000. Qualifying small employers have a 0.66% total rate.",
         leave_url="https://mn.gov/deed/paidleave/employers/premiums/index.jsp",
         programs=(_p("Minnesota Paid Leave", "0.44", "0.44", "185000",
                     note="Employees may be charged up to 0.44%; standard employer share 0.44%. Qualifying small employers have a 0.66% total rate; check DEED for the small-employer tier.",
                     url="https://mn.gov/deed/paidleave/employers/premiums/index.jsp"),),
         wc_required="yes", wc_note="Generally required even with one part-time employee, subject to statutory exceptions; insure or get approval to self-insure.",
         wc_agency="Minnesota Department of Labor and Industry", wc_url="https://dli.mn.gov/business/workers-compensation/work-comp-who-needs-workers-compensation-coverage"),

    _row(code="MS", name="Mississippi", suta_wage_base="14000", suta_new_rate="1.0",
         suta_construction_rate=None, suta_range="0.00%-5.40%",
         suta_note="New-employer rate 1.0% for year 1, 1.1% year 2, 1.2% year 3 and later until eligible for experience rating. A Workforce Investment and Training contribution may apply.",
         suta_agency="Mississippi Department of Employment Security",
         suta_url="https://mdes.ms.gov/employers/unemployment-tax/reporting-and-filing/unemployment-tax-rates",
         w4_form="Form 89-350", w4_url="https://www.dor.ms.gov/business/withholding-tax-faqs",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave contribution identified in official sources.", leave_url="",
         programs=(), wc_required="conditional", wc_note="Required when 5 or more employees are regularly employed, subject to statutory exceptions.",
         wc_agency="Mississippi Workers' Compensation Commission", wc_url="https://mwcc.ms.gov/acs_service/PageContent/getByPage?pageName=workerCompensationFacts&sectionName=sections"),

    _row(code="MO", name="Missouri", suta_wage_base="9000", suta_new_rate="2.376",
         suta_construction_rate=None, suta_range="0.00%-6.00% before adjustments",
         suta_note="New-employer rate 2.376% for mining, construction and all other employers; 1.00% for qualifying nonprofits and government employers.",
         suta_agency="Missouri Department of Labor and Industrial Relations, Division of Employment Security",
         suta_url="https://labor.mo.gov/des/employers/tax-rates",
         w4_form="MO W-4", w4_url="https://dor.mo.gov/forms/4282_2026.pdf",
         leave_status="none", leave_note="No mandatory statewide payroll-funded disability or paid-family-leave contribution confirmed for 2026.", leave_url="",
         programs=(), wc_required="conditional",
         wc_note="Generally required with 5 or more employees, or 1 or more in covered construction; statutory employee exceptions apply.",
         wc_agency="Missouri Division of Workers' Compensation", wc_url="https://labor.mo.gov/dwc/employers/insurance"),

    _row(code="MT", name="Montana", suta_wage_base="47300", suta_new_rate=None,
         suta_construction_rate=None, suta_range="1.00%-2.00% plus 0.18% Administrative Fund Tax",
         suta_note="New-employer rate depends on industry: 1.00%-2.00% plus 0.18% Administrative Fund Tax = 1.18%-2.18% combined.",
         suta_agency="Montana Department of Labor & Industry, Unemployment Insurance Division",
         suta_url="https://uid.dli.mt.gov/_docs/contributions-bureau/rate-insert.pdf",
         w4_form="Form MW-4", w4_url="https://revenue.mt.gov/publications/montana-employees-withholding-allowance-and-exemption-certificate-form-mw-4",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Required unless the employer is authorized to self-insure.",
         wc_agency="Montana Department of Labor & Industry, Employment Relations Division",
         wc_url="https://erd.dli.mt.gov/work-comp-regulations/insurance-compliance"),

    _row(code="NE", name="Nebraska", suta_wage_base="9000", suta_new_rate="1.25",
         suta_construction_rate="5.40", suta_range="0.00%-5.40% (Category 20 base $24,000)",
         suta_note="New-employer rate 1.25% non-construction, 5.40% construction. Wage base is $9,000; $24,000 for UI Tax Category 20 employers.",
         suta_agency="Nebraska Department of Labor",
         suta_url="https://dol.nebraska.gov/UITax/UnemploymentInsuranceTax/CombinedTaxRates",
         w4_form="Form W-4N", w4_url="https://revenue.nebraska.gov/sites/default/files/doc/tax-forms/w4n.pdf",
         leave_status="none", leave_note="No separate mandatory state disability or paid-family-leave payroll program identified.", leave_url="",
         programs=(), wc_required="yes", wc_note="Required with exceptions, including certain domestic and agricultural employment; insure or qualify to self-insure.",
         wc_agency="Nebraska Workers' Compensation Court", wc_url="https://newcc.gov/employers/employer-frequently-asked-questions"),

    _row(code="NV", name="Nevada", suta_wage_base="43700", suta_new_rate="3.0",
         suta_construction_rate=None, suta_range="0.25%-5.40%",
         suta_note="New-employer total 3.00% = 2.95% UI + 0.05% Career Enhancement Program tax.",
         suta_agency="Nevada Department of Employment, Training and Rehabilitation",
         suta_url="https://detr.nv.gov/Page/UI_Information_for_Employers",
         w4_form="Federal W-4", w4_url="https://tax.nv.gov/about-nevada-department-of-taxation/income-tax-in-nevada/",
         leave_status="none", leave_note="Nevada has no individual income tax. No statewide payroll-funded disability or paid-family-leave contribution identified.", leave_url="",
         programs=(), wc_required="yes", wc_note="Generally required for one or more employees, subject to statutory exclusions; private insurance or approved self-insurance.",
         wc_agency="Nevada Division of Industrial Relations, Workers' Compensation Section",
         wc_url="https://www.dir.nv.gov/siteassets/wcs/employersdocs/EmployerBrochure.7.2026.pdf"),

    _row(code="NH", name="New Hampshire", suta_wage_base="14000", suta_new_rate="2.7",
         suta_construction_rate=None, suta_range="As low as 0.10% for eligible positive-rated employers",
         suta_note="New-employer rate 2.70% less any applicable quarterly trust-fund reduction, or plus surcharge.",
         suta_agency="New Hampshire Employment Security",
         suta_url="https://nhes.nh.gov/employers/employer-claims-taxes/tax-rate-chart",
         w4_form="Federal W-4", w4_url="https://www.revenue.nh.gov/taxes-glance/interest-dividends-tax",
         leave_status="none", leave_note="New Hampshire does not tax wage income. No statewide payroll-funded disability or paid-family-leave program identified.", leave_url="",
         programs=(), wc_required="yes", wc_note="Generally required when an employer has any employees, with limited exceptions.",
         wc_agency="New Hampshire Department of Labor", wc_url="https://www.dol.nh.gov/workers-compensation/employer-information"),

    _row(code="NJ", name="New Jersey", suta_wage_base="44800", suta_new_rate="2.8",
         suta_construction_rate=None, suta_range="0.50%-5.80% combined",
         suta_note="New-employer total 2.80% = 2.6825% UI + 0.1175% Workforce Development/Supplemental Workforce Funds for FY July 2025-June 2027. New-employer rates apply for the first three calendar years. Fiscal-year rates.",
         suta_agency="New Jersey Department of Labor and Workforce Development, Division of Employer Accounts",
         suta_url="https://nj.gov/labor/ea/employer-services/rate-info",
         w4_form="NJ-W4", w4_url="https://nj.gov/treasury/taxation/pdf/current/njw4.pdf",
         leave_status="program", leave_note="Temporary Disability Insurance (TDI) and Family Leave Insurance (FLI). Employee TDI 0.19% and FLI 0.23% on wages up to $171,100. New-employer employer TDI 0.50% on wages up to $44,800.",
         leave_url="https://nj.gov/labor/ea/employer-services/rate-info",
         programs=(_p("Temporary Disability Insurance (TDI)", "0.19", "0.50", "171100", employer_wage_cap="44800",
                     note="Employee TDI 0.19% on wages up to $171,100. New-employer employer TDI 0.50% on wages up to $44,800.",
                     url="https://nj.gov/labor/ea/employer-services/rate-info"),
                   _p("Family Leave Insurance (FLI)", "0.23", "0", "171100",
                     note="Employee-funded; no employer FLI rate shown for new employers.",
                     url="https://nj.gov/labor/ea/employer-services/rate-info")),
         wc_required="yes", wc_note="Private employers generally must have coverage or be approved to self-insure; specified entity and worker exceptions apply.",
         wc_agency="New Jersey Department of Labor and Workforce Development, Division of Workers' Compensation",
         wc_url="https://www.nj.gov/labor/workerscompensation/employer-requirements"),

    _row(code="NM", name="New Mexico", suta_wage_base="34800", suta_new_rate=None,
         suta_construction_rate=None, suta_range="0.33%-5.40% experienced; new-employer industry rates 1.00%-1.28%",
         suta_note="New-employer rate is industry-specific, 1.00%-1.28% in the 2026 table (at least 1%). Experienced rates 0.33%-5.40% with a possible excess-claims premium.",
         suta_agency="New Mexico Department of Workforce Solutions",
         suta_url="https://www.dws.nm.gov/Unemployment/Unemployment-for-a-Business/Unemployment-Insurance-Tax-Information/How-UI-Tax-Rates-Are-Calculated",
         w4_form="Federal W-4 (marked for New Mexico state withholding only)", w4_url="https://realfile.tax.newmexico.gov/FYI-104%202026.pdf",
         leave_status="none", leave_note="No active statewide payroll-funded paid-family-leave contribution program identified; the state PFML page describes a task force.", leave_url="",
         programs=(), wc_required="conditional", wc_note="Required for employers with 3 or more workers, and for covered construction-licensed activity regardless of employee count.",
         wc_agency="New Mexico Workers' Compensation Administration", wc_url="https://www.workerscomp.nm.gov/faqs"),

    _row(code="NY", name="New York", suta_wage_base="17600", suta_new_rate="4.1",
         suta_construction_rate=None, suta_range="1.70%-9.50% total",
         suta_note="New-employer total 4.10% = 3.4% normal UI + 0.625% subsidiary + 0.075% Re-employment Services Fund.",
         suta_agency="New York State Department of Labor",
         suta_url="https://dol.ny.gov/unemployment-insurance-rate-information",
         w4_form="IT-2104", w4_url="http://tax.ny.gov/pdf/current_forms/it/it2104_fill_in.pdf",
         leave_status="program", leave_note="Disability Benefits (DBL) employee deduction up to 0.5% of wages, capped at $0.60 per week. Paid Family Leave (PFL) employee 0.432%, annual cap $411.91. Employer pays the rest of the DBL premium (no fixed rate).",
         leave_url="https://paidfamilyleave.ny.gov/2026",
         programs=(_p("Disability Benefits (DBL)", "0.5", "0", None, employee_cap_annual="31.20",
                     note="Employee deduction up to 0.5% of wages, capped at $0.60 per week ($31.20 per year). Employer pays the remaining insurance premium; NYSIF standard premium is not a payroll tax rate.",
                     url="https://www.wcb.ny.gov/content/main/DisabilityBenefits/employer-disability-benefits.jsp"),
                   _p("Paid Family Leave (PFL)", "0.432", "0", None, employee_cap_annual="411.91",
                     note="Employee-funded; annual contribution cap $411.91.",
                     url="https://paidfamilyleave.ny.gov/2026")),
         wc_required="yes", wc_note="Virtually all employers, subject to statutory exceptions.",
         wc_agency="New York State Workers' Compensation Board", wc_url="https://www.wcb.ny.gov/content/main/coverage-requirements.jsp"),

    _row(code="NC", name="North Carolina", suta_wage_base="34200", suta_new_rate="1.0",
         suta_construction_rate=None, suta_range="Not published as a public table",
         suta_note="Standard beginning rate 1.00%. The agency table is the official source for the current range.",
         suta_agency="North Carolina Division of Employment Security",
         suta_url="https://www.des.nc.gov/employers/tax-rate-information",
         w4_form="NC-4", w4_url="https://www.ncdor.gov/employees-withholding-allowance-certificate-0/open",
         leave_status="none", leave_note="No enacted statewide paid-family-leave contribution program; the 2025 bill did not advance beyond committee referral.", leave_url="",
         programs=(), wc_required="conditional", wc_note="Generally required at 3 or more employees, and at 1 or more for radiation-related work, subject to exceptions.",
         wc_agency="North Carolina Industrial Commission", wc_url="https://www.ic.nc.gov/workers-compensation-claims/employers"),

    _row(code="ND", name="North Dakota", suta_wage_base="46600", suta_new_rate="1.0",
         suta_construction_rate="9.67", suta_range="Positive schedule 0.07%-1.10%; negative schedule 6.07%-9.67%",
         suta_note="New-employer rate 1.00% on the positive-balance schedule or 6.07% on the negative-balance schedule; construction 9.67%.",
         suta_agency="Job Service North Dakota",
         suta_url="https://www.jobsnd.com/sites/default/files/documents/jsnd-documents/uitaxrateschedules2026.pdf",
         w4_form="Federal W-4", w4_url="https://www.tax.nd.gov/sites/www/files/documents/forms/individual/2026-iit/2026-income-tax-withholding-rates-booklet.pdf",
         leave_status="unconfirmed", leave_note="No statewide payroll-funded disability or paid-family-leave program confirmed from official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Required with limited exceptions; Workforce Safety & Insurance is the exclusive state provider.",
         wc_agency="North Dakota Workforce Safety & Insurance", wc_url="https://workforcesafety.com/employers/insurance-coverage-information/coverage-requirements"),

    _row(code="OH", name="Ohio", suta_wage_base="9000", suta_new_rate="2.85",
         suta_construction_rate="5.85", suta_range="0.40%-10.10%",
         suta_note="New-employer rate 2.85% generally; construction 5.85%.",
         suta_agency="Ohio Department of Job and Family Services",
         suta_url="https://jfs.ohio.gov/unemployment-services/for-employers/file-unemployment-taxes/tax-resources/contribution-rates",
         w4_form="IT 4", w4_url="https://tax.ohio.gov/business/employer-withholding",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Employers with one or more employees must have coverage.",
         wc_agency="Ohio Bureau of Workers' Compensation", wc_url="http://info.bwc.ohio.gov/for-employers/workers-compensation-coverage/getting-coverage"),

    _row(code="OK", name="Oklahoma", suta_wage_base="25000", suta_new_rate="1.5",
         suta_construction_rate=None, suta_range="0.20%-5.80%",
         suta_note="New-employer rate 1.50%.",
         suta_agency="Oklahoma Employment Security Commission",
         suta_url="https://oklahoma.gov/content/dam/ok/en/oesc/images/misc/Employer-Improtant-Numbers-2026.pdf",
         w4_form="OK-W-4", w4_url="https://oklahoma.gov/content/dam/ok/en/tax/documents/forms/businesses/general/OK-W-4.pdf",
         leave_status="none", leave_note="No state payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Most businesses must cover employees, with exceptions.",
         wc_agency="Oklahoma Workers' Compensation Commission", wc_url="https://ok.gov/wcc/"),

    _row(code="OR", name="Oregon", suta_wage_base="56700", suta_new_rate="2.4",
         suta_construction_rate=None, suta_range="0.90%-5.40%",
         suta_note="New-employer base rate 2.40%.",
         suta_agency="Oregon Employment Department",
         suta_url="https://www.oregon.gov/employ/Businesses/Pages/Current-Tax-Rate.aspx",
         w4_form="OR-W-4", w4_url="https://www.oregon.gov/dor/forms/FormsPubs/form-or-w-4_101-402_2026.pdf",
         leave_status="program", leave_note="Paid Leave Oregon. Total 1.0%: employees pay 0.60%; employers with 25 or more employees pay 0.40%; small employers pay no employer share. Wage cap $176,100 in Q1 2026 and $184,500 from Q2 2026.",
         leave_url="https://paidleave.oregon.gov/employers/what-employers-need-to-do.html",
         programs=(_p("Paid Leave Oregon", "0.60", "0.40", "184500", employer_rate_small="0",
                     note="Employees pay 0.60%; employers with 25 or more employees pay 0.40%; small employers pay no employer share. The wage cap is $176,100 in Q1 2026 and $184,500 from Q2 2026; this calculator uses $184,500 for the year.",
                     url="https://paidleave.oregon.gov/employers/contributions-calculator.html"),),
         wc_required="yes", wc_note="Generally required for employers with one or more subject workers, with statutory exclusions.",
         wc_agency="Oregon Workers' Compensation Division, DCBS", wc_url="https://wcd.oregon.gov/employer/pages/compensation-insurance-overview.aspx"),

    _row(code="PA", name="Pennsylvania", suta_wage_base="10000", suta_new_rate="3.8220",
         suta_construction_rate="10.5924", suta_range="",
         suta_note="Newly liable 2026 rate 3.8220% non-construction, 10.5924% construction; includes the 9.2% surcharge. Newly liable employers generally do not owe the separate 0.60% Additional Contributions tax.",
         suta_agency="Pennsylvania Department of Labor & Industry, UC Tax Services",
         suta_url="https://www.pa.gov/content/dam/copapwp-pagov/en/dli/documents/uc/employer/uc-tax-rates/uc-749%20rev%2010-26.pdf",
         w4_form="Federal W-4 (flat rate; REV-419 is a limited nonwithholding form)", w4_url="https://www.pa.gov/agencies/revenue/resources/tax-types-and-information/employer-withholding",
         leave_status="none", leave_note="No statewide payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Generally required when at least one covered employee is employed, subject to statutory exclusions.",
         wc_agency="Pennsylvania Department of Labor & Industry, Bureau of Workers' Compensation",
         wc_url="https://pa.gov/agencies/dli/resources/for-employers-and-educators/workers--compensation-for-employers/workers--compensation-compliance"),

    _row(code="RI", name="Rhode Island", suta_wage_base="30800", suta_new_rate="1.21",
         suta_construction_rate=None, suta_range="0.90%-9.40% before the assessment adjustment",
         suta_note="New-employer total 1.21% = 1.00% UI + 0.21% Job Development Assessment. Wage base $30,800 ($32,300 at the highest tax rate).",
         suta_agency="Rhode Island Department of Labor and Training",
         suta_url="https://dlt.ri.gov/press-releases/2026-tax-rates-unemployment-insurance-and-temporary-disability-insurance",
         w4_form="RI W-4", w4_url="https://tax.ri.gov/forms/business-tax-forms/withholding-tax-forms",
         leave_status="program", leave_note="Temporary Disability Insurance (TDI), including Temporary Caregiver Insurance. Employee 1.1% on wages up to $100,000; no employer contribution.",
         leave_url="https://dlt.ri.gov/press-releases/2026-tax-rates-unemployment-insurance-and-temporary-disability-insurance",
         programs=(_p("Temporary Disability Insurance (TDI), including Temporary Caregiver Insurance", "1.1", "0", "100000",
                     note="Employee-funded; no employer contribution.", url="https://dlt.ri.gov/employers/employer-tax-unit"),),
         wc_required="yes", wc_note="Generally required for one or more employees, with limited exceptions; individual owners and partners are exempt.",
         wc_agency="Rhode Island Department of Labor and Training", wc_url="https://dlt.ri.gov/workers-compensation/employers"),

    _row(code="SC", name="South Carolina", suta_wage_base="14000", suta_new_rate="1.0",
         suta_construction_rate=None, suta_range="0.06%-5.46%",
         suta_note="New-employer rate 1.00%.",
         suta_agency="South Carolina Department of Employment and Workforce",
         suta_url="https://dew.sc.gov/news/2025-11/2026-tax-rate-cuts-press-release",
         w4_form="SC W-4", w4_url="https://dor.sc.gov/sites/dor/files/forms/SCW4_2026.pdf",
         leave_status="unconfirmed", leave_note="No statewide payroll-funded disability or paid-family-leave program confirmed from official sources.", leave_url="",
         programs=(), wc_required="conditional", wc_note="Generally required for businesses regularly employing 4 or more workers, with exceptions including some agricultural and casual workers and annual payroll under $3,000.",
         wc_agency="South Carolina Workers' Compensation Commission", wc_url="https://wcc.sc.gov/employer-faqs"),

    _row(code="SD", name="South Dakota", suta_wage_base="15000", suta_new_rate="1.75",
         suta_construction_rate="6.55", suta_range="0.00%-9.50%",
         suta_note="New non-construction rate 1.75% = 1.20% RA tax + 0.55% investment fee; construction 6.55% = 6.00% + 0.55%. Years 2-3 are 1.55% non-construction or 3.55% construction with a positive account balance.",
         suta_agency="South Dakota Department of Labor and Regulation, Reemployment Assistance Tax Unit",
         suta_url="https://dlr.sd.gov/ra/businesses/default.aspx",
         w4_form="Federal W-4", w4_url="https://dlr.sd.gov/workforce_services/businesses/publications/employer_connection/oct-2023.html",
         leave_status="unconfirmed", leave_note="No statewide payroll-funded disability or paid-family-leave program confirmed from official sources.", leave_url="",
         programs=(), wc_required="no", wc_note="South Dakota has no law that requires employers to carry workers' compensation coverage.",
         wc_agency="South Dakota Department of Labor and Regulation, Workers' Compensation", wc_url="https://dlr.sd.gov/workers_compensation/default.aspx"),

    _row(code="TN", name="Tennessee", suta_wage_base="7000", suta_new_rate="2.7",
         suta_construction_rate=None, suta_range="",
         suta_note="New-employer rate 2.70%; all industries have had a 2.70% new-employer rate since July 2021.",
         suta_agency="Tennessee Department of Labor and Workforce Development, Division of Employment Security",
         suta_url="https://www.tn.gov/workforce/employers/tax-and-insurance-redirect/unemployment-insurance-tax/ui-tax-rates",
         w4_form="Federal W-4", w4_url="https://revenue.support.tn.gov/hc/en-us/articles/360057595051-GEN-34-Income-Tax-Withholding",
         leave_status="none", leave_note="Tennessee has no tax on earned income and no wage withholding. No statewide payroll-funded disability or paid-family-leave program identified.", leave_url="",
         programs=(), wc_required="conditional",
         wc_note="Generally required for non-construction employers with 5 or more employees; construction, trades and coal mining generally have a 1-employee threshold.",
         wc_agency="Tennessee Bureau of Workers' Compensation", wc_url="https://www.tn.gov/workforce/injuries-at-work/employers/employers/who-must-carry-insurance.html"),

    _row(code="TX", name="Texas", suta_wage_base="9000", suta_new_rate="2.7",
         suta_construction_rate=None, suta_range="0.32%-6.32%",
         suta_note="Entry-level new-employer rate 2.70% for all industry groups in 2026.",
         suta_agency="Texas Workforce Commission",
         suta_url="https://www.twc.texas.gov/programs/unemployment-tax/tax-rates",
         w4_form="Federal W-4", w4_url="https://www.texas.gov/business-taxes/taxes",
         leave_status="none", leave_note="Texas has no state income tax. No state disability or paid-family-leave payroll program identified in official sources.", leave_url="",
         programs=(), wc_required="no",
         wc_note="Most private employers may opt out of workers' compensation, with exceptions including certain government-contract work.",
         wc_agency="Texas Department of Insurance, Division of Workers' Compensation",
         wc_url="https://www.tdi.texas.gov/WC/employer/coverage.html"),

    _row(code="UT", name="Utah", suta_wage_base="50700", suta_new_rate=None,
         suta_construction_rate=None, suta_range="0.10%-7.10%",
         suta_note="New-employer rate is assigned by industry. Certain out-of-state contractors get the maximum 7.10%.",
         suta_agency="Utah Department of Workforce Services",
         suta_url="https://jobs.utah.gov/ui/employer/Public/Questions/TaxRates.aspx",
         w4_form="Federal W-4", w4_url="https://tax.utah.gov/business/withholding-overview/employers",
         leave_status="none", leave_note="No state payroll-funded disability or paid-family-leave program identified in official sources.", leave_url="",
         programs=(), wc_required="yes", wc_note="Required with a few exceptions.",
         wc_agency="Utah Labor Commission, Industrial Accidents Division",
         wc_url="https://laborcommission.utah.gov/divisions/industrial-accidents/employers/employers-guide-to-workers-compensation"),

    _row(code="VT", name="Vermont", suta_wage_base="15400", suta_new_rate=None,
         suta_construction_rate=None, suta_range="",
         suta_note="Standard new-employer rate is 1.00% beginning July 1, 2026. Out-of-state construction corporations (NAICS 236/237/238) get industry rates of 1.9%, 4.0% and 2.7%. The rate changed mid-year; use the rate on your notice.",
         suta_agency="Vermont Department of Labor",
         suta_url="https://labor.vermont.gov/unemployment-insurance/ui-employers/unemployment-tax-rates",
         w4_form="Form W-4VT", w4_url="https://tax.vermont.gov/content/form-w-4vt",
         leave_status="program", leave_note="Vermont Child Care Contribution (CCC): 0.44% of wages, employer may withhold up to 0.11% and pays at least 0.33%. The Family and Medical Leave Insurance program is voluntary and has no uniform state payroll rate.",
         leave_url="https://tax.vermont.gov/business/child-care-contribution",
         programs=(_p("Vermont Child Care Contribution", "0.11", "0.33", None,
                     note="Total 0.44% of wages with no cap; employer may withhold up to 0.11% from employees and pays at least 0.33%.",
                     url="https://tax.vermont.gov/business/child-care-contribution"),),
         wc_required="yes", wc_note="Generally required; exceptions and approved exclusions apply.",
         wc_agency="Vermont Department of Labor, Workers' Compensation Division", wc_url="https://labor.vermont.gov/workers-compensation"),

    _row(code="VA", name="Virginia", suta_wage_base="8000", suta_new_rate="2.5",
         suta_construction_rate=None, suta_range="0.10%-6.20% base rates",
         suta_note="New-employer base rate 2.50% plus applicable add-ons; there is no single confirmed all-in new-employer rate. Base rates normally run 0.10%-6.20% with additional charges possible.",
         suta_agency="Virginia Employment Commission", suta_url="https://www.vec.virginia.gov/employers",
         w4_form="VA-4", w4_url="https://www.tax.virginia.gov/sites/default/files/taxforms/withholding/any/va-4-any.pdf",
         leave_status="not_yet", leave_note="Virginia PFML contributions begin April 1, 2028 and benefits December 1, 2028. The rate was not established for 2026.",
         leave_url="https://vec.virginia.gov/pfml",
         programs=(), wc_required="conditional", wc_note="Mandatory for employers regularly employing more than two part- or full-time employees; subcontractor employees count toward the threshold.",
         wc_agency="Virginia Workers' Compensation Commission", wc_url="https://workcomp.virginia.gov/employers"),

    _row(code="WA", name="Washington", suta_wage_base="78200", suta_new_rate=None,
         suta_construction_rate=None, suta_range="115% of the industry average, with a 1% federal minimum",
         suta_note="No universal new-employer percentage: the 2026 rate is 115% of the average for the employer's industry, with a 1% federal minimum.",
         suta_agency="Washington Employment Security Department",
         suta_url="https://esd.wa.gov/employer-requirements/unemployment-taxes/how-we-determine-tax-rates",
         w4_form="Federal W-4", w4_url="https://dor.wa.gov/taxes-rates/income-tax",
         leave_status="program", leave_note="Paid Family and Medical Leave (PFML): total 1.13% on wages up to $184,500, split 71.43% employee / 28.57% employer; employers with fewer than 50 employees pay no employer share. WA Cares Fund: employee 0.58%, no wage cap, no employer contribution.",
         leave_url="https://esd.wa.gov/about-us/news-release/2025/paid-family-medical-leave-premium-rate-increases-113-2026",
         programs=(_p("Paid Family and Medical Leave (PFML)", "0.8072", "0.3228", "184500", employer_rate_small="0",
                     note="Total 1.13% split 71.43% employee (about 0.8072%) and 28.57% employer (about 0.3228%); employers with fewer than 50 employees pay no employer share.",
                     url="https://esd.wa.gov/about-us/news-release/2025/paid-family-medical-leave-premium-rate-increases-113-2026"),
                   _p("WA Cares Fund", "0.58", "0", None,
                     note="Employee-only long-term-care contribution; no wage cap, no employer contribution.",
                     url="https://wacaresfund.wa.gov/employers")),
         wc_required="yes", wc_note="Employers generally must provide industrial insurance coverage for workers, subject to statutory exclusions; state fund or approved self-insurance.",
         wc_agency="Washington Department of Labor & Industries, Industrial Insurance",
         wc_url="https://dor.wa.gov/manage-business/state-endorsements/industrial-insurance"),

    _row(code="WV", name="West Virginia", suta_wage_base="9500", suta_new_rate=None,
         suta_construction_rate=None, suta_range="",
         suta_note="Ordinary new-employer rate 2.7% before July 1, 2026; a statute reduces applicable rates by 7% from July 1, 2026 (2.511% arithmetic). Out-of-state construction businesses have a special 8.5% initial rate. No 2026 agency rate table was found; check your notice.",
         suta_agency="WorkForce West Virginia", suta_url="https://workforcewv.org/businesses/unemployment-tax-information/",
         w4_form="Form IT-104", w4_url="https://tax.wv.gov/Documents/Withholding/it104.pdf",
         leave_status="none", leave_note="No separate mandatory state disability or paid-family-leave payroll program identified.", leave_url="",
         programs=(), wc_required="yes", wc_note="Generally required with statutory exceptions.",
         wc_agency="West Virginia Offices of the Insurance Commissioner, Employer Coverage Unit",
         wc_url="https://www.wvinsurance.gov/Employer-Coverage"),

    _row(code="WI", name="Wisconsin", suta_wage_base="14000", suta_new_rate="3.05",
         suta_construction_rate="2.50", suta_range="",
         suta_note="New-employer rate depends on payroll and construction status: under $500,000 payroll, 3.05% non-construction and 2.50% construction; $500,000 or more, 3.25% non-construction and 2.70% construction. The default uses the under-$500,000 rates.",
         suta_agency="Wisconsin Department of Workforce Development, Unemployment Insurance",
         suta_url="https://acc.dwd.wisconsin.gov/ui/employers/taxrates.htm",
         w4_form="WT-4", w4_url="https://www.revenue.wi.gov/TaxForms2017through2019/w-204f.pdf",
         leave_status="unconfirmed", leave_note="Wisconsin has an unpaid state family and medical leave law; no separate mandatory state payroll-funded disability or paid-family-leave contribution confirmed from official sources.", leave_url="",
         programs=(), wc_required="conditional", wc_note="Required when thresholds are met: generally 3 or more employees, or $500 or more in quarterly gross wages with at least one employee; farm-worker threshold applies.",
         wc_agency="Wisconsin Department of Workforce Development, Workers' Compensation",
         wc_url="https://dwd.wisconsin.gov/wc/employers"),

    _row(code="WY", name="Wyoming", suta_wage_base="33800", suta_new_rate=None,
         suta_construction_rate=None, suta_range="",
         suta_note="New-employer base rate depends on industry, with four additional rate factors. An employer that fails to register before filing gets the highest possible base rate of 8.5%.",
         suta_agency="Wyoming Department of Workforce Services, Unemployment Insurance",
         suta_url="https://dws.wyo.gov/dws-division/unemployment-insurance/employers/unemployment-tax-rates",
         w4_form="Federal W-4", w4_url="https://wyoleg.gov/statutes/compress/title39.pdf",
         leave_status="unconfirmed", leave_note="No statewide payroll-funded disability or paid-family-leave program confirmed from official sources.", leave_url="",
         programs=(), wc_required="conditional", wc_note="Required for employers in extra-hazardous industries; other employers may be optional or non-liable as determined by DWS. State-fund system.",
         wc_agency="Wyoming Department of Workforce Services, Workers' Compensation Division",
         wc_url="https://dws.wyo.gov/dws-division/workers-compensation/employers"),
)

BY_CODE = {rule.code: rule for rule in _ROWS}
if len(_ROWS) != 51 or len(BY_CODE) != 51:
    raise StatePayrollError("the state payroll tax reference table must have 51 unique entries")


def _rule(code):
    if not isinstance(code, str):
        raise StatePayrollError("State must be a two-letter code, for example TX.")
    rule = BY_CODE.get(code.strip().upper())
    if rule is None:
        raise StatePayrollError(f"State {code!r} is not a supported two-letter code.")
    return rule


def _program_dict(program):
    return {"name": program.name, "employee_rate": program.employee_rate,
            "employer_rate": program.employer_rate, "wage_cap": program.wage_cap,
            "employee_rate_small": program.employee_rate_small,
            "employer_rate_small": program.employer_rate_small,
            "employee_cap_annual": program.employee_cap_annual,
            "employer_wage_cap": program.employer_wage_cap, "note": program.note, "url": program.url}


def reference(code):
    """Reference row for a two-letter code as a plain dict, or None for an unknown code."""
    if not isinstance(code, str):
        return None
    rule = BY_CODE.get(code.strip().upper())
    if rule is None:
        return None
    return {"code": rule.code, "name": rule.name, "suta_wage_base": rule.suta_wage_base,
            "suta_new_rate": rule.suta_new_rate, "suta_construction_rate": rule.suta_construction_rate,
            "suta_range": rule.suta_range, "suta_note": rule.suta_note, "suta_agency": rule.suta_agency,
            "suta_url": rule.suta_url, "w4_form": rule.w4_form, "w4_url": rule.w4_url,
            "leave_status": rule.leave_status, "leave_label": LEAVE_LABELS[rule.leave_status],
            "leave_note": rule.leave_note, "leave_url": rule.leave_url,
            "programs": [_program_dict(program) for program in rule.programs],
            "wc_required": rule.wc_required, "wc_label": WC_LABELS[rule.wc_required],
            "wc_note": rule.wc_note, "wc_agency": rule.wc_agency, "wc_url": rule.wc_url,
            "checked": CHECKED}


def references():
    """All 51 reference rows as plain dicts, in table order."""
    return [reference(rule.code) for rule in _ROWS]


def own_form_states():
    """Two-letter codes of jurisdictions with their own employee withholding form."""
    return [rule.code for rule in _ROWS if not rule.w4_form.startswith("Federal W-4")]


def federal_w4_states():
    """Two-letter codes of jurisdictions that use the federal Form W-4 (no separate state form)."""
    return [rule.code for rule in _ROWS if rule.w4_form.startswith("Federal W-4")]


def _money(value, label):
    if isinstance(value, bool):
        raise StatePayrollError(f"{label} must be a zero or positive number.")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, str)):
        text = str(value).strip()
        if not text:
            raise StatePayrollError(f"{label} is required.")
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise StatePayrollError(f"{label} must be a zero or positive number.") from None
    else:
        raise StatePayrollError(f"{label} must be a zero or positive number.")
    if not number.is_finite():
        raise StatePayrollError(f"{label} must be a finite number.")
    if number < 0:
        raise StatePayrollError(f"{label} must be zero or positive.")
    if number > Decimal("1000000000"):
        raise StatePayrollError(f"{label} is too large.")
    return number


def _percent(value, label, maximum=Decimal("20")):
    if isinstance(value, bool):
        raise StatePayrollError(f"{label} must be a percent number, for example 2.7.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise StatePayrollError(f"{label} must be a percent number, for example 2.7.") from None
    if not number.is_finite() or number < 0 or number > maximum:
        raise StatePayrollError(f"{label} must be from 0 to {maximum} percent.")
    return number


def _round(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _percent_rate(rate):
    return rate / Decimal("100")


def suta_tax(state, wages, rate=None, construction=False):
    """Employer SUTA tax for one employee's annual wages.

    When rate is None, the researched new-employer rate is used (the construction rate when
    construction is True). Where the state publishes no single new-employer rate, rate is
    required and the error says why. The result says which basis was used.
    """
    rule = _rule(state)
    annual = _money(wages, "Annual wages")
    if not isinstance(construction, bool):
        raise StatePayrollError("construction must be True or False.")
    build = False
    if rate is None:
        chosen = rule.suta_construction_rate if construction else rule.suta_new_rate
        if chosen is None:
            raise StatePayrollError(
                f"{rule.code} has no single published new-employer SUTA rate. {rule.suta_note} "
                "Type the rate from your state rate notice.")
        basis = "researched new construction employer rate" if construction else "researched new employer rate"
    else:
        chosen = _percent(rate, "SUTA rate")
        basis = "typed rate"
        build = bool(construction)
    taxable = min(annual, rule.suta_wage_base)
    tax = _round(taxable * _percent_rate(chosen))
    return {"state": rule.code, "annual_wages": _round(annual), "suta_wage_base": rule.suta_wage_base,
            "taxable_wages": _round(taxable), "rate_percent": chosen, "rate_basis": basis,
            "used_researched_new_employer_rate": rate is None, "tax": tax,
            "note": rule.suta_note, "suta_url": rule.suta_url, "checked": CHECKED}


def leave_taxes(state, wages, employer_size="standard"):
    """Disability / paid-family-leave contributions for one employee's annual wages.

    employer_size: "standard" (published standard employer rate), "small" (small-employer rate
    where the state publishes one) or "exempt" (no employer contribution). Returns one dict per
    program. States with no active program return an empty list.
    """
    rule = _rule(state)
    annual = _money(wages, "Annual wages")
    if employer_size not in EMPLOYER_SIZES:
        raise StatePayrollError("employer_size must be standard, small or exempt.")
    rows = []
    for program in rule.programs:
        employee_rate = program.employee_rate
        if employer_size in ("small", "exempt") and program.employee_rate_small is not None:
            employee_rate = program.employee_rate_small
        employee_taxable = annual if program.wage_cap is None else min(annual, program.wage_cap)
        employee_tax = _round(employee_taxable * _percent_rate(employee_rate))
        if program.employee_cap_annual is not None:
            employee_tax = min(employee_tax, program.employee_cap_annual)
        if employer_size == "exempt":
            employer_rate = Decimal("0")
        elif employer_size == "small" and program.employer_rate_small is not None:
            employer_rate = program.employer_rate_small
        else:
            employer_rate = program.employer_rate
        cap = program.employer_wage_cap if program.employer_wage_cap is not None else program.wage_cap
        employer_taxable = annual if cap is None else min(annual, cap)
        employer_tax = _round(employer_taxable * _percent_rate(employer_rate))
        rows.append({"state": rule.code, "program": program.name, "annual_wages": _round(annual),
                     "employer_size": employer_size, "employee_rate_percent": employee_rate,
                     "employer_rate_percent": employer_rate,
                     "employee_taxable_wages": _round(employee_taxable),
                     "employer_taxable_wages": _round(employer_taxable),
                     "employee_tax": _round(employee_tax), "employer_tax": _round(employer_tax),
                     "wage_cap": program.wage_cap, "employee_cap_annual": program.employee_cap_annual,
                     "note": program.note, "url": program.url})
    return rows


def workers_comp_premium(wages, rate_per_100):
    """Workers' compensation premium estimate from a rate the user types from their policy.

    rate_per_100 is the insurer's or state fund's rate in dollars per $100 of payroll (for
    example 1.50). No rate is built in because it depends on classification and experience.
    """
    annual = _money(wages, "Annual wages")
    rate = _percent(rate_per_100, "Workers' compensation rate per $100", maximum=Decimal("1000"))
    premium = _round(annual * rate / Decimal("100"))
    return {"annual_wages": _round(annual), "rate_per_100": rate, "premium": premium}


def estimate_costs(state, employees, *, suta_rate=None, construction=False,
                   workers_comp_rate_per_100=None, employer_size="standard"):
    """Employer cost estimate by employee for one state.

    employees is a list of mappings with "employee_id" and "wages" (annual wages for 2026).
    suta_rate and workers_comp_rate_per_100 are optional typed rates. When workers_comp_rate_per_100
    is None, workers' compensation is not calculated (0.00) and the result says so. Nothing is
    saved and nothing is posted.
    """
    rule = _rule(state)
    if not isinstance(employees, (list, tuple)) or not employees:
        raise StatePayrollError("Enter at least one employee with annual wages.")
    if workers_comp_rate_per_100 is not None:
        wc_rate = _percent(workers_comp_rate_per_100, "Workers' compensation rate per $100",
                           maximum=Decimal("1000"))
    else:
        wc_rate = None
    rows = []
    totals = {"wages": Decimal("0.00"), "suta_taxable_wages": Decimal("0.00"),
              "suta_tax": Decimal("0.00"), "leave_employee": Decimal("0.00"),
              "leave_employer": Decimal("0.00"), "workers_comp": Decimal("0.00"),
              "employer_total": Decimal("0.00")}
    seen = set()
    for item in employees:
        if not isinstance(item, dict):
            raise StatePayrollError("Each employee must be a mapping with employee_id and wages.")
        identifier = item.get("employee_id")
        if not isinstance(identifier, str) or not identifier.strip():
            raise StatePayrollError("Each employee needs an employee_id.")
        identifier = identifier.strip()
        if identifier in seen:
            raise StatePayrollError(f"Duplicate employee_id {identifier!r}.")
        seen.add(identifier)
        annual = _money(item.get("wages"), f"Annual wages for {identifier}")
        suta = suta_tax(rule.code, annual, suta_rate, construction)
        leave = leave_taxes(rule.code, annual, employer_size)
        leave_employee = sum((row["employee_tax"] for row in leave), Decimal("0.00"))
        leave_employer = sum((row["employer_tax"] for row in leave), Decimal("0.00"))
        wc = Decimal("0.00") if wc_rate is None else _round(annual * wc_rate / Decimal("100"))
        employer_total = suta["tax"] + leave_employer + wc
        row = {"employee_id": identifier, "wages": _round(annual),
               "suta_taxable_wages": suta["taxable_wages"], "suta_rate_percent": suta["rate_percent"],
               "suta_rate_basis": suta["rate_basis"], "suta_tax": suta["tax"], "leave": leave,
               "leave_employee": _round(leave_employee), "leave_employer": _round(leave_employer),
               "workers_comp": _round(wc), "employer_total": _round(employer_total)}
        rows.append(row)
        totals["wages"] += row["wages"]
        totals["suta_taxable_wages"] += row["suta_taxable_wages"]
        totals["suta_tax"] += row["suta_tax"]
        totals["leave_employee"] += row["leave_employee"]
        totals["leave_employer"] += row["leave_employer"]
        totals["workers_comp"] += row["workers_comp"]
        totals["employer_total"] += row["employer_total"]
    totals = {key: _round(value) for key, value in totals.items()}
    warnings = []
    if rule.leave_status in ("unconfirmed", "not_yet"):
        warnings.append(f"{rule.code}: {LEAVE_LABELS[rule.leave_status]}. {rule.leave_note}")
    if rule.leave_status == "none":
        warnings.append(f"{rule.code}: no statewide payroll disability/paid-leave program identified in the reviewed official sources.")
    if wc_rate is None:
        warnings.append("Workers' compensation is not included (0.00) because no rate per $100 was typed. Get the rate from your policy or state fund.")
    if rule.wc_required == "no":
        warnings.append(f"{rule.code}: workers' compensation coverage is not required for most private employers. {rule.wc_note}")
    elif rule.wc_required == "conditional":
        warnings.append(f"{rule.code}: workers' compensation coverage depends on conditions. {rule.wc_note}")
    if rule.suta_note:
        warnings.append(f"SUTA note: {rule.suta_note}")
    return {"state": rule.code, "name": rule.name, "checked": CHECKED, "construction": construction,
            "employer_size": employer_size, "workers_comp_rate_per_100": wc_rate,
            "rows": rows, "totals": totals, "warnings": warnings,
            "suta_url": rule.suta_url, "w4_form": rule.w4_form,
            "limits": ("Estimated employer costs for 2026 from the researched reference and the rates you typed. "
                       "It does not calculate state income tax withholding, does not save or post anything, and is not a tax filing. "
                       "Check your state rate notice and insurance policy.")}


_REFERENCE_COLUMNS = ("State", "Name", "SUTA wage base 2026", "New employer SUTA rate %",
                      "Construction new rate %", "SUTA rate range", "SUTA notes", "SUTA agency",
                      "SUTA source", "State W-4 form", "W-4 or state tax page", "Leave/PFML status",
                      "Leave/PFML programs", "Leave source", "Workers comp coverage", "Workers comp notes",
                      "Workers comp agency", "Workers comp source", "Checked")


def _leave_summary(row):
    parts = []
    for program in row["programs"]:
        er = "none" if program["employer_rate"] == 0 else f"{program['employer_rate']}%"
        cap = "no cap" if program["wage_cap"] is None else f"cap ${program['wage_cap']:,}"
        if program["employee_cap_annual"] is not None:
            cap = f"annual employee max ${program['employee_cap_annual']:,}"
        parts.append(f"{program['name']}: employee {program['employee_rate']}%, employer {er}, {cap}")
    return "; ".join(parts) if parts else row["leave_note"]


def reference_csv():
    """CSV text of all 51 researched rows."""
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(_REFERENCE_COLUMNS)
    for row in references():
        base = row["suta_wage_base"]
        writer.writerow([
            row["code"], row["name"], format(base, "f"),
            "" if row["suta_new_rate"] is None else format(row["suta_new_rate"], "f"),
            "" if row["suta_construction_rate"] is None else format(row["suta_construction_rate"], "f"),
            row["suta_range"], row["suta_note"], row["suta_agency"], row["suta_url"],
            row["w4_form"], row["w4_url"], row["leave_label"], _leave_summary(row),
            row["leave_url"], row["wc_label"], row["wc_note"], row["wc_agency"], row["wc_url"],
            row["checked"]])
    return output.getvalue()


def estimate_csv(estimate):
    """CSV text of an estimate_costs result (per-employee rows, leave detail and totals)."""
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["State", estimate["state"], estimate["name"], "Checked", estimate["checked"]])
    writer.writerow(["Employee", "Annual wages", "SUTA taxable wages", "SUTA rate %", "SUTA rate basis",
                     "SUTA tax", "Leave/PFML employee", "Leave/PFML employer", "Workers comp",
                     "Employer total"])
    for row in estimate["rows"]:
        writer.writerow([row["employee_id"], format(row["wages"], "f"),
                         format(row["suta_taxable_wages"], "f"), format(row["suta_rate_percent"], "f"),
                         row["suta_rate_basis"], format(row["suta_tax"], "f"),
                         format(row["leave_employee"], "f"), format(row["leave_employer"], "f"),
                         format(row["workers_comp"], "f"), format(row["employer_total"], "f")])
    totals = estimate["totals"]
    writer.writerow(["TOTAL", format(totals["wages"], "f"), format(totals["suta_taxable_wages"], "f"),
                     "", "", format(totals["suta_tax"], "f"), format(totals["leave_employee"], "f"),
                     format(totals["leave_employer"], "f"), format(totals["workers_comp"], "f"),
                     format(totals["employer_total"], "f")])
    writer.writerow([])
    writer.writerow(["Leave/PFML detail"])
    writer.writerow(["Employee", "Program", "Employee rate %", "Employer rate %", "Employee tax",
                     "Employer tax", "Note"])
    for row in estimate["rows"]:
        for leave in row["leave"]:
            writer.writerow([row["employee_id"], leave["program"],
                             format(leave["employee_rate_percent"], "f"),
                             format(leave["employer_rate_percent"], "f"),
                             format(leave["employee_tax"], "f"), format(leave["employer_tax"], "f"),
                             leave["note"]])
    writer.writerow([])
    writer.writerow(["Notes"])
    writer.writerow([estimate["limits"]])
    for warning in estimate["warnings"]:
        writer.writerow([warning])
    return output.getvalue()
