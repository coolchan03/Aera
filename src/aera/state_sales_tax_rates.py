"""Researched state-level sales tax reference rates from official state tax agency pages.

Each row records the state-level general sales tax rate (not a combined state-and-local rate),
the official agency name and page, and whether local sales taxes apply. Values were read from the
official agency pages on 2026-12-19. A rate is a reference only: it is NOT applied to invoices,
it is not a tax rule for any company, and it can change when a state changes its law. Local
sales tax rates (city, county or other locality) are typed by the user in the company file with
a source and saved in the "state_sales_tax" record group.

Special cases are kept in the rate_kind and note fields:
- Hawaii's 4.00% is a general excise tax, not a conventional sales tax.
- California's 7.25% is the statewide base rate, which includes a 1.25% local allocation.
- New Mexico's 4.875% is the state portion of the gross receipts tax.
- Utah's 4.85% and Virginia's 4.30% are the state portions only.
- States with no general statewide sales tax carry rate_percent = None.
"""
from dataclasses import dataclass
from decimal import Decimal

CHECKED = "2026-12-19"
_LOCAL = ("yes", "limited", "no", "unverified")
LOCAL_LABELS = {"yes": "Local sales taxes apply in some areas",
                "limited": "Limited local taxes apply",
                "no": "No local sales tax",
                "unverified": "Local tax status not confirmed"}


class StateSalesTaxRateError(ValueError):
    """Refused with a reason."""


@dataclass(frozen=True)
class JurisdictionRate:
    code: str
    name: str
    rate_percent: object  # Decimal or None when there is no general statewide sales tax
    rate_kind: str
    local_tax: str
    agency: str
    url: str
    checked: str
    note: str = ""


def _row(code, name, rate, rate_kind, local_tax, agency, url, note=""):
    if local_tax not in _LOCAL:
        raise StateSalesTaxRateError(f"unknown local tax status {local_tax!r} for {code}")
    percent = None if rate is None else Decimal(rate)
    if percent is not None and not (Decimal("0") <= percent <= Decimal("100")):
        raise StateSalesTaxRateError(f"rate for {code} is out of range")
    if not url.startswith("https://"):
        raise StateSalesTaxRateError(f"source URL for {code} must start with https://")
    return JurisdictionRate(code, name, percent, rate_kind, local_tax, agency, url, CHECKED, note)


_ROWS = (
    ("AL", "Alabama", "4.00", "Statewide sales tax", "yes", "Alabama Department of Revenue",
     "https://www.revenue.alabama.gov/sales-use/state-sales-use-tax-rates/", ""),
    ("AK", "Alaska", None, "No statewide sales tax", "yes", "Alaska Department of Revenue, Tax Division",
     "https://tax.alaska.gov/programs/programs/index.aspx?10002",
     "Some local jurisdictions impose local sales taxes."),
    ("AZ", "Arizona", "5.60", "Statewide transaction privilege tax rate", "yes", "Arizona Department of Revenue",
     "https://azdor.gov/business/transaction-privilege-tax/tax-rate-table",
     "Transaction privilege tax; state rate 5.6%."),
    ("AR", "Arkansas", "6.50", "Statewide sales tax", "yes", "Arkansas Department of Finance and Administration",
     "https://www.dfa.arkansas.gov/office/taxes/excise-tax-administration/sales-use-tax/sales-use-tax-rates/state-sales-use-tax-rates",
     ""),
    ("CA", "California", "7.25", "Statewide base rate", "yes", "California Department of Tax and Fee Administration",
     "https://cdtfa.ca.gov/taxes-and-fees/sales-use-tax-rates.htm",
     "Statewide base rate includes a 1.25% local allocation; state component is 6%."),
    ("CO", "Colorado", "2.90", "Statewide sales tax", "yes", "Colorado Department of Revenue",
     "https://tax.colorado.gov/sales-tax-guide", ""),
    ("CT", "Connecticut", "6.35", "Statewide sales tax", "no", "Connecticut Department of Revenue Services",
     "https://portal.ct.gov/DRS/Sales-Tax/Tax-Information", ""),
    ("DE", "Delaware", None, "No state or local sales tax", "no", "Delaware Division of Revenue",
     "https://revenue.delaware.gov/business-tax-forms/doing-business-in-delaware/step-4-gross-receipts-taxes/",
     "Delaware has a seller-paid gross receipts tax instead of a sales tax."),
    ("DC", "District of Columbia", "6.00", "Districtwide sales tax", "no", "District of Columbia Office of Tax and Revenue",
     "https://otr.cfo.dc.gov/page/sales-use-tax", "One districtwide taxing jurisdiction."),
    ("FL", "Florida", "6.00", "Statewide sales tax", "yes", "Florida Department of Revenue",
     "https://floridarevenue.com/taxes/taxesfees/Pages/sales_tax.aspx", ""),
    ("GA", "Georgia", "4.00", "Statewide sales tax", "yes", "Georgia Department of Revenue",
     "https://dor.georgia.gov/taxes/sales-use-tax/sales-tax-rates-current-historical-and-upcoming", ""),
    ("HI", "Hawaii", "4.00", "General excise tax", "yes", "Hawaii Department of Taxation",
     "https://tax.hawaii.gov/get/",
     "General excise tax, not a conventional sales tax; a county surcharge may add 0.5%."),
    ("ID", "Idaho", "6.00", "Statewide sales tax", "limited", "Idaho State Tax Commission",
     "https://tax.idaho.gov/taxes/sales-use/online-guide/", "Some resort cities levy local sales tax."),
    ("IL", "Illinois", "6.25", "Statewide general merchandise rate", "yes", "Illinois Department of Revenue",
     "https://tax.illinois.gov/research/taxinformation/sales/rot/pio-101.html", ""),
    ("IN", "Indiana", "7.00", "Statewide sales tax", "no", "Indiana Department of Revenue",
     "https://www.in.gov/dor/i-am-a/business-corp/sales-tax", ""),
    ("IA", "Iowa", "6.00", "Statewide sales tax", "yes", "Iowa Department of Revenue",
     "https://revenue.iowa.gov/taxes/tax-guidance/sales-use-excise-tax/sales-use-tax-guide", ""),
    ("KS", "Kansas", "6.50", "Statewide sales tax", "yes", "Kansas Department of Revenue",
     "https://www.ksrevenue.gov/pub1510.html", ""),
    ("KY", "Kentucky", "6.00", "Statewide sales tax", "no", "Kentucky Department of Revenue",
     "https://revenue.ky.gov/Business/Sales-Use-Tax", ""),
    ("LA", "Louisiana", "5.00", "Statewide sales tax", "yes", "Louisiana Department of Revenue",
     "https://revenue.la.gov/businesses/sales-taxes/general-sales-use-tax", ""),
    ("ME", "Maine", "5.50", "Statewide sales tax", "unverified", "Maine Revenue Services",
     "https://www.maine.gov/revenue/taxes/sales-use-service-provider-tax/rates-due-dates",
     "Local-tax status not confirmed from an official source."),
    ("MD", "Maryland", "6.00", "Statewide sales tax", "limited", "Comptroller of Maryland",
     "https://www.marylandtaxes.gov/business/sales-use",
     "Limited local special taxes, for example the Ocean City food and beverage tax."),
    ("MA", "Massachusetts", "6.25", "Statewide sales tax", "limited", "Massachusetts Department of Revenue",
     "https://www.mass.gov/guides/sales-and-use-tax",
     "A city or town may add a 0.75% local option meals excise."),
    ("MI", "Michigan", "6.00", "Statewide sales tax", "no", "Michigan Department of Treasury",
     "https://www.michigan.gov/taxes/business-taxes/sales-use-tax", ""),
    ("MN", "Minnesota", "6.875", "Statewide sales tax", "yes", "Minnesota Department of Revenue",
     "https://www.revenue.state.mn.us/guide/taxes-and-rates", ""),
    ("MS", "Mississippi", "7.00", "Statewide sales tax", "limited", "Mississippi Department of Revenue",
     "https://www.dor.ms.gov/business/sales-use-tax/sales-tax-rates",
     "Local levies apply in Tupelo and Jackson."),
    ("MO", "Missouri", "4.225", "Statewide sales tax", "yes", "Missouri Department of Revenue",
     "https://dor.mo.gov/taxation/business/tax-types/sales-use", ""),
    ("MT", "Montana", None, "No general statewide sales tax", "limited", "Montana Department of Revenue",
     "https://revenue.mt.gov/taxes/general-sales-tax",
     "Resort-community sales taxes apply in some places."),
    ("NE", "Nebraska", "5.50", "Statewide sales tax", "yes", "Nebraska Department of Revenue",
     "https://revenue.nebraska.gov/businesses/sales-and-use-tax", ""),
    ("NV", "Nevada", "6.85", "Base state sales tax", "yes", "Nevada Department of Taxation",
     "https://tax.nv.gov/tax-types/sales-tax-use-tax/",
     "Base state sales tax rate 6.85%; local jurisdictions add more."),
    ("NH", "New Hampshire", None, "No general statewide sales tax", "no", "New Hampshire Department of Revenue Administration",
     "https://www.revenue.nh.gov/faq/does-new-hampshire-have-sales-tax",
     "No general sales tax on goods."),
    ("NJ", "New Jersey", "6.625", "Statewide sales tax", "limited", "New Jersey Division of Taxation",
     "https://www.nj.gov/treasury/taxation/businesses/salestax",
     "Limited special local taxes apply in Atlantic City and Cape May County."),
    ("NM", "New Mexico", "4.875", "State gross receipts tax portion", "yes", "New Mexico Taxation and Revenue Department",
     "https://www.tax.newmexico.gov/businesses/gross-receipts-tax",
     "State portion of gross receipts tax; county and municipal components vary."),
    ("NY", "New York", "4.00", "Statewide sales tax", "yes", "New York State Department of Taxation and Finance",
     "https://www.tax.ny.gov/bus/st/rates.htm", ""),
    ("NC", "North Carolina", "4.75", "Statewide sales tax", "yes", "North Carolina Department of Revenue",
     "https://www.ncdor.gov/taxes-forms/sales-and-use-tax/sales-and-use-tax-rates/current-sales-and-use-tax-rates",
     ""),
    ("ND", "North Dakota", "5.00", "Statewide sales tax", "yes", "North Dakota Office of State Tax Commissioner",
     "https://www.tax.nd.gov/business/sales-and-use-tax", ""),
    ("OH", "Ohio", "5.75", "Statewide sales tax", "yes", "Ohio Department of Taxation",
     "https://tax.ohio.gov/business/ohio-business-taxes/sales-and-use/sales-use-tax", ""),
    ("OK", "Oklahoma", "4.50", "Statewide sales tax", "yes", "Oklahoma Tax Commission",
     "https://oklahoma.gov/tax/businesses/sales-use-tax.html", ""),
    ("OR", "Oregon", None, "No general statewide sales tax", "limited", "Oregon Department of Revenue",
     "https://www.oregon.gov/dor/programs/businesses/Pages/Sales-Tax.aspx",
     "Special local taxes exist and are separate from a general sales tax."),
    ("PA", "Pennsylvania", "6.00", "Statewide sales tax", "yes", "Pennsylvania Department of Revenue",
     "https://www.revenue.pa.gov/TaxTypes/SUT/Pages/default.aspx",
     "Local rates apply in Allegheny County (1%) and Philadelphia (2%)."),
    ("RI", "Rhode Island", "7.00", "Statewide sales tax", "limited", "Rhode Island Division of Taxation",
     "https://tax.ri.gov/tax-sections/sales-excise-taxes/sales-use-tax",
     "A 1% local meals-and-beverage tax is not a general local sales tax."),
    ("SC", "South Carolina", "6.00", "Statewide sales tax", "yes", "South Carolina Department of Revenue",
     "https://dor.sc.gov/sales-use-tax-index/sales-tax", ""),
    ("SD", "South Dakota", "4.20", "Statewide sales tax", "yes", "South Dakota Department of Revenue",
     "https://dor.sd.gov/individuals/taxes/sales-use-tax", ""),
    ("TN", "Tennessee", "7.00", "General state sales tax rate", "yes", "Tennessee Department of Revenue",
     "https://www.tn.gov/revenue/taxes/sales-and-use-tax/due-dates-and-tax-rates.html",
     "All local jurisdictions have a local sales and use tax rate."),
    ("TX", "Texas", "6.25", "Statewide sales tax", "yes", "Texas Comptroller of Public Accounts",
     "https://comptroller.texas.gov/taxes/sales/", "Local jurisdictions may add up to 2%."),
    ("UT", "Utah", "4.85", "State portion of sales tax", "yes", "Utah State Tax Commission",
     "https://tax.utah.gov/business/sales-tax/sales/rates",
     "State portion only; local and county components vary."),
    ("VT", "Vermont", "6.00", "Statewide sales tax", "yes", "Vermont Department of Taxes",
     "https://tax.vermont.gov/business/sales-and-use-tax",
     "Municipalities may add a 1% local option sales tax."),
    ("VA", "Virginia", "4.30", "State portion of sales tax", "yes", "Virginia Department of Taxation",
     "https://www.tax.virginia.gov/retail-sales-and-use-tax",
     "State portion; local and regional additions make the general rate at least 5.3%."),
    ("WA", "Washington", "6.50", "Statewide sales tax", "yes", "Washington State Department of Revenue",
     "https://dor.wa.gov/taxes-rates/retail-sales-tax", ""),
    ("WV", "West Virginia", "6.00", "Statewide sales tax", "yes", "West Virginia Tax Division",
     "https://tax.wv.gov/business/salesandusetax/pages/salesandusetax.aspx",
     "Municipal taxes up to 1%."),
    ("WI", "Wisconsin", "5.00", "Statewide sales tax", "yes", "Wisconsin Department of Revenue",
     "https://www.revenue.wi.gov/Pages/FAQS/pcs-taxrates.aspx",
     "County taxes and a Milwaukee city tax apply."),
    ("WY", "Wyoming", "4.00", "Mandatory statewide sales tax", "yes", "Wyoming Department of Revenue, Excise Tax Division",
     "https://excise-tax-div.wyo.gov/general-administrative/excise-tax-faqs",
     "Voter-approved local taxes add to the mandatory 4% statewide rate."),
)

JURISDICTIONS = tuple(_row(*row) for row in _ROWS)
BY_CODE = {row.code: row for row in JURISDICTIONS}
if len(JURISDICTIONS) != 51 or len(BY_CODE) != 51:
    raise StateSalesTaxRateError("the state sales tax reference table must have 51 unique entries")


def reference(code):
    """Reference row for a two-letter code as a plain dict, or None."""
    if not isinstance(code, str):
        return None
    row = BY_CODE.get(code.strip().upper())
    if row is None:
        return None
    return {"code": row.code, "name": row.name, "rate_percent": row.rate_percent,
            "rate_kind": row.rate_kind, "local_tax": row.local_tax, "local_label": LOCAL_LABELS[row.local_tax],
            "agency": row.agency, "url": row.url, "checked": row.checked, "note": row.note}


def references():
    """All 51 reference rows as plain dicts, in table order."""
    return [reference(row.code) for row in JURISDICTIONS]
