"""Federal MACRS percentage tables and the year-by-year tax depreciation they give.

Only the GDS half-year convention table (IRS Publication 946, Table A-1) is
supported. Other conventions, ADS, and listed property at 50% business use or
less are refused rather than guessed.
"""
from decimal import Decimal, ROUND_HALF_UP
from types import MappingProxyType


class DepreciationError(ValueError):
    pass


_CENT = Decimal("0.01")

PUB_946_TABLE_A1 = MappingProxyType({
    "source_id": "irs-pub-946-2025-table-a-1",
    "url": "https://www.irs.gov/pub/irs-pdf/p946.pdf",
    "title": "Publication 946 (2025), Table A-1, 3-, 5-, 7-, 10-, 15-, and 20-Year Property, Half-Year Convention",
    "retrieved": "2026-12-17",
    "system": "GDS",
    "convention": "half_year",
    "rates": MappingProxyType({
        3: ("33.33", "44.45", "14.81", "7.41"),
        5: ("20.00", "32.00", "19.20", "11.52", "11.52", "5.76"),
        7: ("14.29", "24.49", "17.49", "12.49", "8.93", "8.92", "8.93", "4.46"),
        10: ("10.00", "18.00", "14.40", "11.52", "9.22", "7.37", "6.55", "6.55", "6.56",
             "6.55", "3.28"),
        15: ("5.00", "9.50", "8.55", "7.70", "6.93", "6.23", "5.90", "5.90", "5.91", "5.90",
             "5.91", "5.90", "5.91", "5.90", "5.91", "2.95"),
        20: ("3.750", "7.219", "6.677", "6.177", "5.713", "5.285", "4.888", "4.522", "4.462",
             "4.461", "4.462", "4.461", "4.462", "4.461", "4.462", "4.461", "4.462", "4.461",
             "4.462", "4.461", "2.231"),
    }),
})


def _amount(value, label, *, maximum=None):
    if not isinstance(value, str):
        raise DepreciationError(f"{label} must be an exact decimal string.")
    try:
        result = Decimal(value)
    except ArithmeticError as error:
        raise DepreciationError(f"{label} is not a decimal.") from error
    if not result.is_finite() or result < 0 or (maximum is not None and result > maximum):
        raise DepreciationError(f"{label} is outside its supported range.")
    return result


def _cents(value):
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def macrs_schedule(*, basis, recovery_years, placed_in_service_year, convention="half_year",
                   business_use_percent="100", section_179="0", bonus_percent="0",
                   listed_property=False, table=PUB_946_TABLE_A1):
    """Federal MACRS deductions by tax year, following the MACRS worksheet.

    Business basis = basis x business use; less any section 179 amount; the
    special allowance is the bonus percent of what is left; the rest is
    multiplied by each year's table rate. Each year is rounded to cents and
    the last year takes the rounding so the deductions add up to the basis.
    """
    if convention != table["convention"]:
        raise DepreciationError("Only the half-year convention table is supported; "
                                "mid-quarter and mid-month need their own tables.")
    if type(recovery_years) is not int or recovery_years not in table["rates"]:
        raise DepreciationError("That recovery period isn't in the half-year table.")
    if type(placed_in_service_year) is not int or placed_in_service_year < 1987:
        raise DepreciationError("MACRS applies to property placed in service after 1986.")
    if type(listed_property) is not bool:
        raise DepreciationError("Listed property must be true or false.")
    use = _amount(business_use_percent, "Business use", maximum=Decimal("100"))
    if listed_property and use <= 50:
        raise DepreciationError("Listed property used 50% or less for business must use ADS, "
                                "which Aera doesn't compute yet.")
    cost = _amount(basis, "Basis")
    business_basis = _cents(cost * use / 100)
    expensed = _amount(section_179, "Section 179")
    if expensed > business_basis:
        raise DepreciationError("Section 179 can't exceed the business basis.")
    bonus_rate = _amount(bonus_percent, "Bonus percent", maximum=Decimal("100"))
    remaining = business_basis - expensed
    bonus = _cents(remaining * bonus_rate / 100)
    depreciable = remaining - bonus
    rates = table["rates"][recovery_years]
    rows, taken = [], Decimal("0")
    for index, rate in enumerate(rates):
        amount = _cents(depreciable * Decimal(rate) / 100)
        if index == len(rates) - 1:
            amount = depreciable - taken
        taken += amount
        rows.append(MappingProxyType({"tax_year": placed_in_service_year + index,
                                      "recovery_year": index + 1, "rate_percent": rate,
                                      "depreciation": format(amount, "f")}))
    return MappingProxyType({
        "business_basis": format(business_basis, "f"), "section_179": format(expensed, "f"),
        "special_allowance": format(bonus, "f"), "depreciable_basis": format(depreciable, "f"),
        "first_year_total": format(expensed + bonus + Decimal(rows[0]["depreciation"]), "f"),
        "years": tuple(rows), "source_id": table["source_id"]})
