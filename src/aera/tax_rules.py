"""DRAFT federal payroll-tax table keyed by tax year.

Purpose: show how management cost and tax treatment differ. This is not verified for
filing. Each value carries a source key; values that were not sourced are MISSING,
never guessed. State withholding is not in this module (only the user-supplied base
sales-tax table is a rate source elsewhere).
"""
from dataclasses import dataclass, field
from decimal import Decimal

DRAFT_STATUS = "draft, not verified for filing"


class TaxRulesError(ValueError):
    pass


class _Missing:
    def __repr__(self):
        return "MISSING"


MISSING = _Missing()

SOURCES = {
    "irs_topic_751": {
        "url": "https://www.irs.gov/taxtopics/tc751",
        "read_on": "2026-12-17",
        "note": "Search excerpt: Social Security and Medicare rates, 2026",
    },
    "ssa_cola_2026": {
        "url": "https://www.ssa.gov/oact/COLA/cbb.html",
        "read_on": "2026-12-18",
        "note": "Read on 2026-12-18 (SSA Office of the Chief Actuary page text): the Contribution and Benefit Base table lists 2026 = $184,500 (and 2027 = $192,300). Confirms the 2026 Social Security wage base from the primary SSA source; agrees with IRS Pub 15 (irs_pub15_2026_full)",
    },
    "ak_dor_personal_income": {
        "url": "https://tax.alaska.gov/programs/programs/index.aspx?10001",
        "read_on": "2026-12-18",
        "note": "Read on 2026-12-18 (Alaska Department of Revenue, Tax Division, Personal Income page): 'The State of Alaska currently does not have an individual income tax, therefore no employee withholding for state income tax is required.'",
    },
    "nh_dra_w2_wages": {
        "url": "https://www.revenue.nh.gov/taxes-glance/interest-dividends-tax",
        "read_on": "2026-12-18",
        "note": "Read on 2026-12-18 (New Hampshire Department of Revenue Administration): 'The State of New Hampshire does not have an income tax on an individual's reported W-2 wages.' Interest and Dividends Tax repealed for periods beginning after 2024-12-31",
    },
    "tn_revenue_gen34": {
        "url": "https://revenue.support.tn.gov/hc/en-us/articles/360057595051-GEN-34-Income-Tax-Withholding",
        "read_on": "2026-12-18",
        "note": "Read on 2026-12-18 (Tennessee Department of Revenue, GEN-34 Income Tax Withholding): 'Tennessee has no state income tax on earned income and therefore has no withholding requirements.'",
    },
    "wa_dor_income_tax": {
        "url": "https://dor.wa.gov/taxes-rates/income-tax",
        "read_on": "2026-12-18",
        "note": "Read on 2026-12-18 (Washington Department of Revenue, Income tax): 'Washington does not currently have an individual income tax.' The page states a new 9.9% income tax on adjusted gross income above $1 million starts 2028-01-01; it does not tax wages for 2026",
    },
    "wy_lso_tax_structure_2025": {
        "url": "https://wyoleg.gov/InterimCommittee/2025/03-202506032-01WyomingtaxstructureratesandcollectionsJune32025.pdf",
        "read_on": "2026-12-18",
        "note": "Read on 2026-12-18 (Wyoming Legislature, Legislative Service Office, 'Wyoming Statutory Tax Structure: Title 39', June 3, 2025, slide 9): 'Individual Income Tax 0% (Note Art. 15, Sec. 18) $0'; the rates table lists no Wyoming individual income tax",
    },
    "tx_comptroller_small_biz_2025": {
        "url": "https://comptroller.texas.gov/economy/fiscal-notes/industry/2025/small-biz-info/",
        "read_on": "2026-12-18",
        "note": "Read in full (curl, text extracted from HTML): 'Texas has no state income tax.' Comptroller's current 2025 small-business page. Replaces the 1996 Field Guide as the Texas no-income-tax source",
    },
    "fl_dor_faq_1466": {
        "url": "https://floridarevenue.com/faq/Pages/FAQDetails.aspx?FAQID=1466",
        "read_on": "2026-12-18",
        "note": "Read in full (curl, text extracted): 'Florida does not impose a personal income tax, so there are no filing requirements.' Florida Department of Revenue FAQ",
    },
    "fl_dor_gt800025": {
        "url": "https://floridarevenue.com/Forms_library/current/brochure/gt800025.pdf",
        "read_on": "2026-12-18",
        "note": "Read in full (pdftotext -layout, GT-800025 Tax Information for New Residents): 'Florida does not impose personal income tax, inheritance tax, gift taxes...'",
    },
    "nv_tax_income_in_nevada": {
        "url": "https://tax.nv.gov/about-nevada-department-of-taxation/income-tax-in-nevada/",
        "read_on": "2026-12-18",
        "note": "Read in full (curl, text extracted): 'Nevada residents do not pay state tax on income earned from salaries, wages, or similar compensation.' Nevada Department of Taxation",
    },
    "sd_dor_taxes": {
        "url": "https://dor.sd.gov/individuals/taxes/",
        "read_on": "2026-12-18",
        "note": "Read in full (curl, text extracted): 'South Dakota is one of seven states that does not impose a state income tax.' South Dakota Department of Revenue. General statement; no separate wage-specific sentence on this page",
    },
    "ak_dor_annual_report_2023": {
        "url": "https://www.tax.alaska.gov/programs/programs/reports/AnnualReport.aspx?Year=2023",
        "read_on": "2026-12-18",
        "note": "Read (curl, text extracted): history line '1980 - The Legislature repealed the parts of AS 43.20 that impose the individual income tax'. Historical only; no current statement on wages. NOT used to confirm Alaska",
    },
    "irs_p15_2026_ss_wage_base_recheck": {
        "url": "https://www.irs.gov/pub/irs-prior/p15--2026.pdf",
        "read_on": "2026-12-18",
        "note": "Re-read (pdftotext -layout, 2026-12-18): 'The social security wage base limit is $184,500' (three places). Confirms the value from IRS Pub 15 only",
    },
    "irs_p15t_2026_w4_steps_full": {
        "url": "https://www.irs.gov/pub/irs-prior/p15t--2026.pdf",
        "read_on": "2026-12-18",
        "note": "Read in full (pdftotext -layout, 2026-12-18): Worksheet 1A annual lines 1d-1i (Step 4(a) added, Step 4(b) and standard withholding subtracted), 2a-2h tentative, 3a-3c Step 3 credit divided by periods, 4a-4b Step 4(c) added. Step 3 and Step 4 amounts are entered per employee; the publication gives no table values for them",
    },
    "paychex_futa_2026": {
        "url": "https://www.paychex.com/sites/default/files/2026-11/2026%20FUTA%20Credit%20Reductions_%28YE26%29.pdf",
        "read_on": "2026-12-17",
        "note": "Search excerpt: standard FUTA 6.0% on first $7,000; 2026 credit reduction (California only)",
    },
    "irs_topic_751_full": {
        "url": "https://www.irs.gov/taxtopics/tc751",
        "read_on": "2026-12-17",
        "note": "Read in full (text fetched): employer and employee Social Security 6.2%, Medicare 1.45%, Additional Medicare 0.9% over $200,000. The page states the 2027 base ($192,300) and no 2026 base",
    },
    "irs_i940_2026_full": {
        "url": "https://www.irs.gov/pub/irs-prior/i940--2026.pdf",
        "read_on": "2026-12-17",
        "note": "Read in full: PDF text extracted with pdftotext; FUTA 6.0%, credit up to 5.4%, net 0.6% on first $7,000",
    },
    "irs_p15t_2026_full": {
        "url": "https://www.irs.gov/pub/irs-prior/p15t--2026.pdf",
        "read_on": "2026-12-17",
        "note": "Read in full: PDF text extracted with pdftotext; 2026 annual percentage-method bracket rows (Married and Single). Standard withholding and Form W-4 adjustments NOT read into the table",
    },
    "irs_pub15_2026_full": {
        "url": "https://www.irs.gov/pub/irs-prior/p15--2026.pdf",
        "read_on": "2026-12-17",
        "note": "Read in full (59 pages, pdftotext): Social security wage base limit $184,500; Medicare 1.45% each, no wage base. Catalog 10000W, dated Dec 15, 2025",
    },
    "irs_p15t_2026_worksheet_1a": {
        "url": "https://www.irs.gov/pub/irs-prior/p15t--2026.pdf",
        "read_on": "2026-12-17",
        "note": "Read in full: Worksheet 1A (2020-or-later W-4 steps) and the standard withholding amounts: $12,900 married filing jointly, $8,600 otherwise, zero when the Step 2 box is checked",
    },
    "irs_f940sa_2026_full": {
        "url": "https://www.irs.gov/pub/irs-prior/f940sa--2026.pdf",
        "read_on": "2026-12-17",
        "note": "Read in full (pdftotext, 2 pages, Schedule A (Form 940) 2026 and its instructions, Cat. No. 16997C): 'The credit reduction rate for California is 0.015 (1.5%).' Also: California is the only 2026 credit reduction state (Form 940 instructions)",
    },
    "irs_p15t_2026_annual_tables_full": {
        "url": "https://www.irs.gov/pub/irs-prior/p15t--2026.pdf",
        "read_on": "2026-12-17",
        "note": "Read in full (pdftotext -layout, Pub 15-T 2026, Annual Percentage Method tables, both STANDARD and Form W-4 Step 2 checkbox schedules, for Married Filing Jointly, Single or Married Filing Separately, and Head of Household). Head of Household rows added from this read",
    },
    "irs_p15t_2027_listing": {
        "url": "https://www.irs.gov/pub/irs-prior/p15t--2027.pdf",
        "read_on": "2026-12-17",
        "note": "Read in full, but it is the 2027 edition; used only to confirm it is not the 2026 source",
    },
}

# No-wage-income-tax states with a primary source read (keys into SOURCES). Any state not listed
# here is unconfirmed: pay runs for it refuse. All nine v1 no-wage-tax states are now confirmed.
NO_WAGE_TAX_CONFIRMED_SOURCES = {
    "AK": ("ak_dor_personal_income",),
    "FL": ("fl_dor_faq_1466", "fl_dor_gt800025"),
    "NV": ("nv_tax_income_in_nevada",),
    "NH": ("nh_dra_w2_wages",),
    "SD": ("sd_dor_taxes",),
    "TN": ("tn_revenue_gen34",),
    "TX": ("tx_comptroller_small_biz_2025",),
    "WA": ("wa_dor_income_tax",),
    "WY": ("wy_lso_tax_structure_2025",),
}
NO_WAGE_TAX_UNCONFIRMED = ()


def no_wage_tax_confirmations():
    """State code -> (primary source URL, read date) for states confirmed to have no tax on wages."""
    out = {}
    for code, keys in NO_WAGE_TAX_CONFIRMED_SOURCES.items():
        first = SOURCES[keys[0]]
        out[code] = (first["url"], first["read_on"])
    return out


# Pub 15-T 2026 Worksheet 1A standard withholding amounts (Step 2 box not checked).
STANDARD_WITHHOLDING_2026 = {"married": Decimal("12900"), "single": Decimal("8600"),
                             "head_of_household": Decimal("8600")}

# 2026 annual payroll period percentage-method brackets (Pub 15-T 2026). Columns: lower bound,
# tentative tax at lower bound, rate, excess-over. Adjusted annual wage must be computed by the caller.
PERCENTAGE_ANNUAL_2026 = {
    "married": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("19300"), Decimal("0.00"), Decimal("0.10"), Decimal("19300")),
        (Decimal("44100"), Decimal("2480.00"), Decimal("0.12"), Decimal("44100")),
        (Decimal("120100"), Decimal("11600.00"), Decimal("0.22"), Decimal("120100")),
        (Decimal("230700"), Decimal("35932.00"), Decimal("0.24"), Decimal("230700")),
        (Decimal("422850"), Decimal("82048.00"), Decimal("0.32"), Decimal("422850")),
        (Decimal("531750"), Decimal("116896.00"), Decimal("0.35"), Decimal("531750")),
        (Decimal("788000"), Decimal("206583.50"), Decimal("0.37"), Decimal("788000")),
    ),
    "single": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("7500"), Decimal("0.00"), Decimal("0.10"), Decimal("7500")),
        (Decimal("19900"), Decimal("1240.00"), Decimal("0.12"), Decimal("19900")),
        (Decimal("57900"), Decimal("5800.00"), Decimal("0.22"), Decimal("57900")),
        (Decimal("113200"), Decimal("17966.00"), Decimal("0.24"), Decimal("113200")),
        (Decimal("209275"), Decimal("41024.00"), Decimal("0.32"), Decimal("209275")),
        (Decimal("263725"), Decimal("58448.00"), Decimal("0.35"), Decimal("263725")),
        (Decimal("648100"), Decimal("192979.25"), Decimal("0.37"), Decimal("648100")),
    ),
}


# Head of Household, STANDARD schedule (Pub 15-T 2026, annual percentage method, left block).
_HOH_STANDARD = (
    (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
    (Decimal("15550"), Decimal("0.00"), Decimal("0.10"), Decimal("15550")),
    (Decimal("33250"), Decimal("1770.00"), Decimal("0.12"), Decimal("33250")),
    (Decimal("83000"), Decimal("7740.00"), Decimal("0.22"), Decimal("83000")),
    (Decimal("121250"), Decimal("16155.00"), Decimal("0.24"), Decimal("121250")),
    (Decimal("217300"), Decimal("39207.00"), Decimal("0.32"), Decimal("217300")),
    (Decimal("271750"), Decimal("56631.00"), Decimal("0.35"), Decimal("271750")),
    (Decimal("656150"), Decimal("191171.00"), Decimal("0.37"), Decimal("656150")),
)
PERCENTAGE_ANNUAL_2026["head_of_household"] = _HOH_STANDARD

# Form W-4 Step 2 checkbox schedules (Pub 15-T 2026, annual, right-hand block), used when the Step 2
# box is checked. Married Filing Jointly, Single or Married Filing Separately, and Head of Household.
CHECKBOX_ANNUAL_2026 = {
    "married": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("16100"), Decimal("0.00"), Decimal("0.10"), Decimal("16100")),
        (Decimal("28500"), Decimal("1240.00"), Decimal("0.12"), Decimal("28500")),
        (Decimal("66500"), Decimal("5800.00"), Decimal("0.22"), Decimal("66500")),
        (Decimal("121800"), Decimal("17966.00"), Decimal("0.24"), Decimal("121800")),
        (Decimal("217875"), Decimal("41024.00"), Decimal("0.32"), Decimal("217875")),
        (Decimal("272325"), Decimal("58448.00"), Decimal("0.35"), Decimal("272325")),
        (Decimal("400450"), Decimal("103291.75"), Decimal("0.37"), Decimal("400450")),
    ),
    "single": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("8050"), Decimal("0.00"), Decimal("0.10"), Decimal("8050")),
        (Decimal("14250"), Decimal("620.00"), Decimal("0.12"), Decimal("14250")),
        (Decimal("33250"), Decimal("2900.00"), Decimal("0.22"), Decimal("33250")),
        (Decimal("60900"), Decimal("8983.00"), Decimal("0.24"), Decimal("60900")),
        (Decimal("108938"), Decimal("20512.00"), Decimal("0.32"), Decimal("108938")),
        (Decimal("136163"), Decimal("29224.00"), Decimal("0.35"), Decimal("136163")),
        (Decimal("328350"), Decimal("96489.63"), Decimal("0.37"), Decimal("328350")),
    ),
    "head_of_household": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("12075"), Decimal("0.00"), Decimal("0.10"), Decimal("12075")),
        (Decimal("20925"), Decimal("885.00"), Decimal("0.12"), Decimal("20925")),
        (Decimal("45800"), Decimal("3870.00"), Decimal("0.22"), Decimal("45800")),
        (Decimal("64925"), Decimal("8077.50"), Decimal("0.24"), Decimal("64925")),
        (Decimal("112950"), Decimal("19603.50"), Decimal("0.32"), Decimal("112950")),
        (Decimal("140175"), Decimal("28315.50"), Decimal("0.35"), Decimal("140175")),
        (Decimal("332375"), Decimal("95585.50"), Decimal("0.37"), Decimal("332375")),
    ),
}


def annual_percentage_tax(adjusted_annual_wage, filing_status, schedule="standard"):
    """Tentative annual income-tax withholding from the 2026 percentage-method bracket rows.
    schedule "standard" is used when the Form W-4 Step 2 box is not checked; "checkbox" when it is.
    The caller supplies the adjusted annual wage; the Form W-4 adjustments are not built here."""
    if schedule == "standard":
        table = PERCENTAGE_ANNUAL_2026
    elif schedule == "checkbox":
        table = CHECKBOX_ANNUAL_2026
    else:
        raise TaxRulesError("schedule must be 'standard' or 'checkbox'")
    if filing_status not in table:
        raise TaxRulesError(f"filing status must be one of {sorted(table)}")
    if not isinstance(adjusted_annual_wage, Decimal) or not adjusted_annual_wage.is_finite():
        raise TaxRulesError("adjusted_annual_wage must be a finite Decimal")
    if adjusted_annual_wage < 0:
        return Decimal("0.00")
    rows = table[filing_status]
    chosen = rows[0]
    for row in rows:
        if adjusted_annual_wage >= row[0]:
            chosen = row
    lower, base, rate, excess_over = chosen
    tax = base + (adjusted_annual_wage - excess_over) * rate
    return tax.quantize(Decimal("0.01"))


@dataclass(frozen=True)
class TaxYearDraft:
    year: int
    status: str
    ss_rate_employee: object
    ss_rate_employer: object
    ss_wage_base: object
    medicare_rate: object
    additional_medicare_rate: object
    additional_medicare_threshold: object
    futa_gross_rate: object
    futa_wage_base: object
    futa_net_rate: object
    income_tax_percentage_method: object
    futa_credit_reduction_states: object
    futa_credit_reduction_rates: object
    standard_withholding_and_w4_adjustments: object
    sources: dict = field(default_factory=dict)
    unconfirmed: tuple = ()

    def missing_keys(self):
        return tuple(name for name in self.__dataclass_fields__
                     if getattr(self, name) is MISSING)


_TABLE = {
    2026: TaxYearDraft(
        year=2026,
        status=DRAFT_STATUS,
        ss_rate_employee=Decimal("0.062"),
        ss_rate_employer=Decimal("0.062"),
        ss_wage_base=Decimal("184500"),
        medicare_rate=Decimal("0.0145"),
        additional_medicare_rate=Decimal("0.009"),
        additional_medicare_threshold=Decimal("200000"),
        futa_gross_rate=Decimal("0.060"),
        futa_wage_base=Decimal("7000"),
        futa_net_rate=Decimal("0.006"),
        income_tax_percentage_method=PERCENTAGE_ANNUAL_2026,
        futa_credit_reduction_states=("CA",),
        futa_credit_reduction_rates={"CA": Decimal("0.015")},
        standard_withholding_and_w4_adjustments=STANDARD_WITHHOLDING_2026,
        unconfirmed=(),
        sources={
            "futa_net_rate": ("irs_i940_2026_full",),
            "income_tax_percentage_method": ("irs_p15t_2026_full",),
            "ss_rate_employee": ("irs_topic_751_full",),
            "ss_rate_employer": ("irs_topic_751_full",),
            "ss_wage_base": ("irs_pub15_2026_full", "irs_p15_2026_ss_wage_base_recheck", "ssa_cola_2026"),
            "medicare_rate": ("irs_topic_751_full",),
            "additional_medicare_rate": ("irs_topic_751_full",),
            "additional_medicare_threshold": ("irs_topic_751_full",),
            "futa_credit_reduction_states": ("irs_i940_2026_full",),
            "futa_credit_reduction_rates": ("irs_f940sa_2026_full",),
            "standard_withholding_and_w4_adjustments": ("irs_p15t_2026_worksheet_1a", "irs_p15t_2026_w4_steps_full"),
            "futa_gross_rate": ("paychex_futa_2026",),
            "futa_wage_base": ("paychex_futa_2026",),
        },
    ),
}


def get_year(year):
    if year not in _TABLE:
        raise TaxRulesError(f"no draft tax table for {year}")
    return _TABLE[year]
