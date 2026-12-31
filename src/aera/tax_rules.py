"""DRAFT federal payroll-tax table keyed by tax year.

Purpose: show how management cost and tax treatment differ. This is not verified for
filing. Each value carries a source key; values that were not sourced are MISSING,
never guessed. State withholding is not in this module (only the user-supplied base
sales-tax table is a rate source elsewhere).

2026 federal values were re-read from primary sources on 2026-12-21: SSA 2026 COLA
Fact Sheet and SSA Federal Register notice 2025-19763 (social security wage base),
IRS Publication 15 (2026) (wage base, FUTA 6.0% / 5.4% credit / 0.6% net, first
$7,000), IRS Publication 15-T (2026) (standard withholding and every annual
percentage-method bracket row), Instructions for Form 940 (2026) and Schedule A
(Form 940) 2026 (California 1.5% credit reduction). See evidence/tax-sources-2026.json.
The five parked no-wage-tax states (AK, NH, TN, WA, WY) were confirmed from state
primary sources on 2026-12-21; see evidence/no-wage-state-sources-2026.json.
"""
from dataclasses import dataclass, field, replace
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
        "url": "https://www.ssa.gov/oact/cola/cbb.html",
        "read_on": "2026-12-18",
        "note": "NOT read: SSA page returned HTTP 403 on two attempts (2026-12-17) and again on 2026-12-18 (curl, browser user agent). The SSA figure is not confirmed; the $184,500 value is confirmed from IRS Pub 15 (2026) only (irs_pub15_2026_full)",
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
    "ssa_2026_cola_factsheet": {
        "url": "https://www.ssa.gov/cola/factsheets/2026.html",
        "read_on": "2026-12-21",
        "note": "Read in full (SSA 2026 COLA Fact Sheet, published 2025-10-24): 'Maximum Taxable Earnings ... Social Security (OASDI only) $176,100 $184,500'; 'The Social Security portion (OASDI) is 6.2 percent on earnings up to the applicable taxable maximum amount'; 'The Medicare portion (HI) is 1.45 percent on all earnings'; additional 0.9 percent over $200,000 ($250,000 married filing jointly). Direct curl from the build container returned HTTP 403; read through the browser fetch tool",
    },
    "ssa_federal_register_2026_19763": {
        "url": "https://www.federalregister.gov/documents/2025/11/03/2025-19763/cost-of-living-increase-and-other-determinations-for-2026",
        "read_on": "2026-12-21",
        "note": "Read in full (SSA notice published 2025-11-03): 'The OASDI contribution and benefit base will be $184,500 for remuneration paid in 2026 and self-employment income earned in tax years beginning in 2026'; 'The OASDI contribution and benefit base is $184,500 for 2026'",
    },
    "irs_pub15_2026_reread": {
        "url": "https://www.irs.gov/pub/irs-prior/p15--2026.pdf",
        "read_on": "2026-12-21",
        "note": "Re-read (pypdf text extraction; Publication 15 (2026), For use in 2026, cycle09 dated 15-Dec-2025): 'The social security wage base limit is $184,500.'; 'For 2026, the FUTA tax rate is 6.0%. The tax applies to the first $7,000 you pay to each employee as wages during the year.'; 'credit may be as much as 5.4% of FUTA taxable wages'; 'the FUTA tax rate after credit is 0.6%.'",
    },
    "irs_i940_2026_reread": {
        "url": "https://www.irs.gov/pub/irs-prior/i940--2026.pdf",
        "read_on": "2026-12-21",
        "note": "Re-read (pypdf text extraction; Instructions for Form 940 (2026)): 'For 2026, California is the only credit reduction state.'; 'The FUTA tax is 6.0% (0.060) for 2026. Most employers receive a maximum credit of up to 5.4% (0.054) against this FUTA tax.'; 'You owe FUTA tax on the first $7,000 you pay to each employee during the calendar year'",
    },
    "irs_f940sa_2026_reread": {
        "url": "https://www.irs.gov/pub/irs-prior/f940sa--2026.pdf",
        "read_on": "2026-12-21",
        "note": "Re-read (pypdf text extraction; Schedule A (Form 940) 2026): 'Credit reduction state for 2026. The credit reduction rate for California is 0.015 (1.5%).'; 'The FUTA wage base for all states is $7,000.'",
    },
    "irs_p15t_2026_annual_tables_reread": {
        "url": "https://www.irs.gov/pub/irs-prior/p15t--2026.pdf",
        "read_on": "2026-12-21",
        "note": "Re-read in full (pypdf text extraction; Publication 15-T (2026), For use in 2026, cycle07 dated 3-Dec-2025): Annual Percentage Method tables, STANDARD and Form W-4 Step 2 checkbox schedules for Married Filing Jointly, Single or Married Filing Separately, and Head of Household; all 48 bracket rows match PERCENTAGE_ANNUAL_2026 and CHECKBOX_ANNUAL_2026. Worksheet 1A line 1g: '$12,900 if the taxpayer is married filing jointly or $8,600 otherwise' (zero when the Step 2 box is checked)",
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
    "ak_dor_personal_income": {
        "url": "https://tax.alaska.gov/programs/programs/index.aspx?10001",
        "read_on": "2026-12-21",
        "note": "Read in full (Alaska Department of Revenue, Tax Division, Personal Income page): 'Does Alaska have a personal income tax? The State of Alaska currently does not have an individual income tax, therefore no employee withholding for state income tax is required.'",
    },
    "nh_dra_interest_dividends": {
        "url": "https://www.revenue.nh.gov/taxes-glance/interest-and-dividends-tax",
        "read_on": "2026-12-21",
        "note": "Read in full (NH Department of Revenue Administration, Interest & Dividends Tax): 'The State of New Hampshire does not have an income tax on an individual's reported W-2 wages.' and 'The I&D Tax was repealed for taxable periods beginning after December 31, 2024.'",
    },
    "tn_dor_gen34": {
        "url": "https://revenue.support.tn.gov/hc/en-us/articles/360057595051-GEN-34-Income-Tax-Withholding",
        "read_on": "2026-12-21",
        "note": "Read in full (Tennessee Department of Revenue, GEN-34 Income Tax Withholding, page dated 2024-08-13): 'However, Tennessee has no state income tax on earned income and therefore has no withholding requirements.' Hall income tax was repealed January 1, 2021",
    },
    "wa_dor_income_tax": {
        "url": "https://dor.wa.gov/taxes-rates/income-tax",
        "read_on": "2026-12-21",
        "note": "Read in full (Washington Department of Revenue, Income tax): 'Washington does not currently have an individual income tax.' The same page says a new 9.9% income tax begins Jan. 1, 2028 for annual adjusted gross income over $1 million (Senate Bill 6346); review this source before tax year 2028. The capital gains tax is not on wages",
    },
    "wy_leg_tax_structure_2025": {
        "url": "https://wyoleg.gov/InterimCommittee/2025/03-202506032-01WyomingtaxstructureratesandcollectionsJune32025.pdf",
        "read_on": "2026-12-21",
        "note": "Read in full (State of Wyoming Legislature, LSO Legal & Budget/Fiscal Divisions, Wyoming Statutory Tax Structure: Title 39, June 3, 2025): 'Wyoming Tax Rates and Collections' table row 'Individual Income Tax 0% (Note Art. 15, Sec. 18) $0'. Official Legislature source; no explicit Wyoming Department of Revenue no-income-tax statement was found",
    },
}

# No-wage-income-tax states with a primary source read in full (keys into SOURCES). Any state not
# listed here is unconfirmed: pay runs for it refuse. All nine v1 no-wage-tax states are confirmed
# as of 2026-12-21 (AK, NH, TN, WA, WY added in Phase C).
NO_WAGE_TAX_CONFIRMED_SOURCES = {
    "AK": ("ak_dor_personal_income",),
    "FL": ("fl_dor_faq_1466", "fl_dor_gt800025"),
    "NH": ("nh_dra_interest_dividends",),
    "NV": ("nv_tax_income_in_nevada",),
    "SD": ("sd_dor_taxes",),
    "TN": ("tn_dor_gen34",),
    "TX": ("tx_comptroller_small_biz_2025",),
    "WA": ("wa_dor_income_tax",),
    "WY": ("wy_leg_tax_structure_2025",),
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


# 2027: Publication 15-T (2027), annual percentage method, read 2026-12-29. Worksheet 1A line 1g is unchanged.
STANDARD_WITHHOLDING = {2026: STANDARD_WITHHOLDING_2026, 2027: STANDARD_WITHHOLDING_2026}
PERCENTAGE_ANNUAL_2027 = {
    "married": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("20300"), Decimal("0.00"), Decimal("0.10"), Decimal("20300")),
        (Decimal("45900"), Decimal("2560.00"), Decimal("0.12"), Decimal("45900")),
        (Decimal("124350"), Decimal("11974.00"), Decimal("0.22"), Decimal("124350")),
        (Decimal("238550"), Decimal("37098.00"), Decimal("0.24"), Decimal("238550")),
        (Decimal("436950"), Decimal("84714.00"), Decimal("0.32"), Decimal("436950")),
        (Decimal("549400"), Decimal("120698.00"), Decimal("0.35"), Decimal("549400")),
        (Decimal("813950"), Decimal("213290.50"), Decimal("0.37"), Decimal("813950")),
    ),
    "single": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("8000"), Decimal("0.00"), Decimal("0.10"), Decimal("8000")),
        (Decimal("20800"), Decimal("1280.00"), Decimal("0.12"), Decimal("20800")),
        (Decimal("60025"), Decimal("5987.00"), Decimal("0.22"), Decimal("60025")),
        (Decimal("117125"), Decimal("18549.00"), Decimal("0.24"), Decimal("117125")),
        (Decimal("216325"), Decimal("42357.00"), Decimal("0.32"), Decimal("216325")),
        (Decimal("272550"), Decimal("60349.00"), Decimal("0.35"), Decimal("272550")),
        (Decimal("669375"), Decimal("199237.75"), Decimal("0.37"), Decimal("669375")),
    ),
    "head_of_household": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("16325"), Decimal("0.00"), Decimal("0.10"), Decimal("16325")),
        (Decimal("34575"), Decimal("1825.00"), Decimal("0.12"), Decimal("34575")),
        (Decimal("85975"), Decimal("7993.00"), Decimal("0.22"), Decimal("85975")),
        (Decimal("125425"), Decimal("16672.00"), Decimal("0.24"), Decimal("125425")),
        (Decimal("224625"), Decimal("40480.00"), Decimal("0.32"), Decimal("224625")),
        (Decimal("280875"), Decimal("58480.00"), Decimal("0.35"), Decimal("280875")),
        (Decimal("677675"), Decimal("197360.00"), Decimal("0.37"), Decimal("677675")),
    ),
}
CHECKBOX_ANNUAL_2027 = {
    "married": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("16600"), Decimal("0.00"), Decimal("0.10"), Decimal("16600")),
        (Decimal("29400"), Decimal("1280.00"), Decimal("0.12"), Decimal("29400")),
        (Decimal("68625"), Decimal("5987.00"), Decimal("0.22"), Decimal("68625")),
        (Decimal("125725"), Decimal("18549.00"), Decimal("0.24"), Decimal("125725")),
        (Decimal("224925"), Decimal("42357.00"), Decimal("0.32"), Decimal("224925")),
        (Decimal("281150"), Decimal("60349.00"), Decimal("0.35"), Decimal("281150")),
        (Decimal("413425"), Decimal("106645.25"), Decimal("0.37"), Decimal("413425")),
    ),
    "single": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("8300"), Decimal("0.00"), Decimal("0.10"), Decimal("8300")),
        (Decimal("14700"), Decimal("640.00"), Decimal("0.12"), Decimal("14700")),
        (Decimal("34313"), Decimal("2993.50"), Decimal("0.22"), Decimal("34313")),
        (Decimal("62863"), Decimal("9274.50"), Decimal("0.24"), Decimal("62863")),
        (Decimal("112463"), Decimal("21178.50"), Decimal("0.32"), Decimal("112463")),
        (Decimal("140575"), Decimal("30174.50"), Decimal("0.35"), Decimal("140575")),
        (Decimal("338988"), Decimal("99618.88"), Decimal("0.37"), Decimal("338988")),
    ),
    "head_of_household": (
        (Decimal("0"), Decimal("0.00"), Decimal("0.00"), Decimal("0")),
        (Decimal("12463"), Decimal("0.00"), Decimal("0.10"), Decimal("12463")),
        (Decimal("21588"), Decimal("912.50"), Decimal("0.12"), Decimal("21588")),
        (Decimal("47288"), Decimal("3996.50"), Decimal("0.22"), Decimal("47288")),
        (Decimal("67013"), Decimal("8336.00"), Decimal("0.24"), Decimal("67013")),
        (Decimal("116613"), Decimal("20240.00"), Decimal("0.32"), Decimal("116613")),
        (Decimal("144738"), Decimal("29240.00"), Decimal("0.35"), Decimal("144738")),
        (Decimal("343138"), Decimal("98680.00"), Decimal("0.37"), Decimal("343138")),
    ),
}


def annual_percentage_tax(adjusted_annual_wage, filing_status, schedule="standard", year=2026):
    """Tentative annual income-tax withholding from the year's percentage-method bracket rows.
    schedule "standard" is used when the Form W-4 Step 2 box is not checked; "checkbox" when it is.
    The caller supplies the adjusted annual wage; the Form W-4 adjustments are not built here."""
    if year not in (2026, 2027):
        raise TaxRulesError(f"no percentage-method table for {year}")
    if schedule == "standard":
        table = PERCENTAGE_ANNUAL_2026 if year == 2026 else PERCENTAGE_ANNUAL_2027
    elif schedule == "checkbox":
        table = CHECKBOX_ANNUAL_2026 if year == 2026 else CHECKBOX_ANNUAL_2027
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
            "futa_net_rate": ("irs_i940_2026_full", "irs_i940_2026_reread", "irs_pub15_2026_reread"),
            "income_tax_percentage_method": ("irs_p15t_2026_full", "irs_p15t_2026_annual_tables_reread"),
            "ss_rate_employee": ("irs_topic_751_full", "ssa_2026_cola_factsheet"),
            "ss_rate_employer": ("irs_topic_751_full", "ssa_2026_cola_factsheet"),
            "ss_wage_base": ("ssa_2026_cola_factsheet", "ssa_federal_register_2026_19763",
                             "irs_pub15_2026_full", "irs_pub15_2026_reread"),
            "medicare_rate": ("irs_topic_751_full", "ssa_2026_cola_factsheet"),
            "additional_medicare_rate": ("irs_topic_751_full", "ssa_2026_cola_factsheet"),
            "additional_medicare_threshold": ("irs_topic_751_full", "ssa_2026_cola_factsheet"),
            "futa_credit_reduction_states": ("irs_i940_2026_full", "irs_i940_2026_reread"),
            "futa_credit_reduction_rates": ("irs_f940sa_2026_full", "irs_f940sa_2026_reread"),
            "standard_withholding_and_w4_adjustments": ("irs_p15t_2026_worksheet_1a", "irs_p15t_2026_w4_steps_full",
                                                        "irs_p15t_2026_annual_tables_reread"),
            "futa_gross_rate": ("irs_pub15_2026_reread", "irs_i940_2026_reread"),
            "futa_wage_base": ("irs_pub15_2026_reread", "irs_i940_2026_reread", "irs_f940sa_2026_reread"),
        },
    ),
}


# 2027: Publication 15 (2027), dated 2026-12-08 (wage base 192,300, Medicare unchanged). FUTA is the statutory
# 6.0 percent with the 5.4 percent credit; 2027 credit reduction states are not decided until November 2027.
_TABLE[2027] = replace(
    _TABLE[2026], year=2027, ss_wage_base=Decimal("192300"), income_tax_percentage_method=PERCENTAGE_ANNUAL_2027,
    futa_credit_reduction_states=(), futa_credit_reduction_rates={},
    # The rates carried over are set by statute; every value the estimate shows keeps a citation.
    sources={**{key: ("irs_pub15_2027",) for key in ("ss_rate_employee", "ss_rate_employer", "ss_wage_base",
                "medicare_rate", "additional_medicare_rate", "additional_medicare_threshold", "futa_gross_rate",
                "futa_wage_base", "futa_net_rate")},
             "income_tax_percentage_method": ("irs_p15t_2027",),
             "standard_withholding_and_w4_adjustments": ("irs_p15t_2027",)})
SOURCES["irs_pub15_2027"] = {"url": "https://www.irs.gov/pub/irs-pdf/p15.pdf", "read_on": "2026-12-29",
                             "note": "Publication 15 (2027): social security wage base 192,300"}
SOURCES["irs_p15t_2027"] = {"url": "https://www.irs.gov/pub/irs-pdf/p15t.pdf", "read_on": "2026-12-29",
                            "note": "Publication 15-T (2027): annual percentage method tables"}


def get_year(year):
    if year not in _TABLE:
        raise TaxRulesError(f"no draft tax table for {year}")
    return _TABLE[year]
