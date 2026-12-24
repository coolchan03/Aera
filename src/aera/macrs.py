"""Federal MACRS (Modified Accelerated Cost Recovery System) percentage tables and the year-by-year tax depreciation they give.

Supported: GDS half-year (IRS Publication 946, Table A-1), mid-quarter
(Tables A-2 to A-5) and the mid-month tables for residential rental property
(Table A-6, 27.5 years) and nonresidential real property (Table A-7a, 39 years).
The table values were copied from Publication 946 (2025), retrieved from
https://www.irs.gov/pub/irs-pdf/p946.pdf on 2026-12-17; each column adds to 100%.
ADS, the 150% election, short tax years and listed property at 50% business use
or less are refused rather than guessed.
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


PUB_946_MID_QUARTER = MappingProxyType({
    1: MappingProxyType({
        "source_id": "irs-pub-946-2025-table-a-2",
        "title": "Publication 946 (2025), Table A-2, Mid-Quarter Convention, Placed in Service in First Quarter",
        "rates": MappingProxyType({
            3: ("58.33", "27.78", "12.35", "1.54"),
            5: ("35.00", "26.00", "15.60", "11.01", "11.01", "1.38"),
            7: ("25.00", "21.43", "15.31", "10.93", "8.75", "8.74", "8.75", "1.09"),
            10: ("17.50", "16.50", "13.20", "10.56", "8.45", "6.76", "6.55", "6.55", "6.56", "6.55", "0.82"),
            15: ("8.75", "9.13", "8.21", "7.39", "6.65", "5.99", "5.90", "5.91", "5.90", "5.91", "5.90", "5.91", "5.90", "5.91", "5.90", "0.74"),
            20: ("6.563", "7.000", "6.482", "5.996", "5.546", "5.130", "4.746", "4.459", "4.459", "4.459", "4.459", "4.460", "4.459", "4.460", "4.459", "4.460", "4.459", "4.460", "4.459", "4.460", "0.565"),
        }),
    }),
    2: MappingProxyType({
        "source_id": "irs-pub-946-2025-table-a-3",
        "title": "Publication 946 (2025), Table A-3, Mid-Quarter Convention, Placed in Service in Second Quarter",
        "rates": MappingProxyType({
            3: ("41.67", "38.89", "14.14", "5.30"),
            5: ("25.00", "30.00", "18.00", "11.37", "11.37", "4.26"),
            7: ("17.85", "23.47", "16.76", "11.97", "8.87", "8.87", "8.87", "3.34"),
            10: ("12.50", "17.50", "14.00", "11.20", "8.96", "7.17", "6.55", "6.55", "6.56", "6.55", "2.46"),
            15: ("6.25", "9.38", "8.44", "7.59", "6.83", "6.15", "5.91", "5.90", "5.91", "5.90", "5.91", "5.90", "5.91", "5.90", "5.91", "2.21"),
            20: ("4.688", "7.148", "6.612", "6.116", "5.658", "5.233", "4.841", "4.478", "4.463", "4.463", "4.463", "4.463", "4.463", "4.463", "4.462", "4.463", "4.462", "4.463", "4.462", "4.463", "1.673"),
        }),
    }),
    3: MappingProxyType({
        "source_id": "irs-pub-946-2025-table-a-4",
        "title": "Publication 946 (2025), Table A-4, Mid-Quarter Convention, Placed in Service in Third Quarter",
        "rates": MappingProxyType({
            3: ("25.00", "50.00", "16.67", "8.33"),
            5: ("15.00", "34.00", "20.40", "12.24", "11.30", "7.06"),
            7: ("10.71", "25.51", "18.22", "13.02", "9.30", "8.85", "8.86", "5.53"),
            10: ("7.50", "18.50", "14.80", "11.84", "9.47", "7.58", "6.55", "6.55", "6.56", "6.55", "4.10"),
            15: ("3.75", "9.63", "8.66", "7.80", "7.02", "6.31", "5.90", "5.90", "5.91", "5.90", "5.91", "5.90", "5.91", "5.90", "5.91", "3.69"),
            20: ("2.813", "7.289", "6.742", "6.237", "5.769", "5.336", "4.936", "4.566", "4.460", "4.460", "4.460", "4.460", "4.461", "4.460", "4.461", "4.460", "4.461", "4.460", "4.461", "4.460", "2.788"),
        }),
    }),
    4: MappingProxyType({
        "source_id": "irs-pub-946-2025-table-a-5",
        "title": "Publication 946 (2025), Table A-5, Mid-Quarter Convention, Placed in Service in Fourth Quarter",
        "rates": MappingProxyType({
            3: ("8.33", "61.11", "20.37", "10.19"),
            5: ("5.00", "38.00", "22.80", "13.68", "10.94", "9.58"),
            7: ("3.57", "27.55", "19.68", "14.06", "10.04", "8.73", "8.73", "7.64"),
            10: ("2.50", "19.50", "15.60", "12.48", "9.98", "7.99", "6.55", "6.55", "6.56", "6.55", "5.74"),
            15: ("1.25", "9.88", "8.89", "8.00", "7.20", "6.48", "5.90", "5.90", "5.90", "5.91", "5.90", "5.91", "5.90", "5.91", "5.90", "5.17"),
            20: ("0.938", "7.430", "6.872", "6.357", "5.880", "5.439", "5.031", "4.654", "4.458", "4.458", "4.458", "4.458", "4.458", "4.458", "4.458", "4.458", "4.458", "4.459", "4.458", "4.459", "3.901"),
        }),
    }),
})

_A6_ROWS = (
    (1, 1, ("3.485", "3.182", "2.879", "2.576", "2.273", "1.970", "1.667", "1.364", "1.061", "0.758", "0.455", "0.152")),
    (2, 9, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (10, 10, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (11, 11, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (12, 12, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (13, 13, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (14, 14, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (15, 15, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (16, 16, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (17, 17, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (18, 18, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (19, 19, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (20, 20, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (21, 21, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (22, 22, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (23, 23, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (24, 24, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (25, 25, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (26, 26, ("3.637", "3.637", "3.637", "3.637", "3.637", "3.637", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (27, 27, ("3.636", "3.636", "3.636", "3.636", "3.636", "3.636", "3.637", "3.637", "3.637", "3.637", "3.637", "3.637")),
    (28, 28, ("1.97", "2.273", "2.576", "2.879", "3.182", "3.485", "3.636", "3.636", "3.636", "3.636", "3.636", "3.636")),
    (29, 29, ("0.152", "0.455", "0.758", "1.061", "1.364", "1.667")),
)
_A7A_ROWS = (
    (1, 1, ("2.461", "2.247", "2.033", "1.819", "1.605", "1.391", "1.177", "0.963", "0.749", "0.535", "0.321", "0.107")),
    (2, 39, ("2.564", "2.564", "2.564", "2.564", "2.564", "2.564", "2.564", "2.564", "2.564", "2.564", "2.564", "2.564")),
    (40, 40, ("0.107", "0.321", "0.535", "0.749", "0.963", "1.177", "1.391", "1.605", "1.819", "2.033", "2.247", "2.461")),
)


def _mid_month_rates(rows, month):
    rates = []
    for first, last, values in rows:
        if len(values) == 6:  # the last row only has the months 7 to 12
            if month < 7:
                continue
            rate = values[month - 7]
        else:
            rate = values[month - 1]
        rates.extend([rate] * (last - first + 1))
    return tuple(rates)


PUB_946_MID_MONTH = MappingProxyType({
    "27.5": MappingProxyType({
        "source_id": "irs-pub-946-2025-table-a-6",
        "title": "Publication 946 (2025), Table A-6, Residential Rental Property, Mid-Month "
                 "Convention, Straight Line 27.5 Years",
        "rates": MappingProxyType({month: _mid_month_rates(_A6_ROWS, month) for month in range(1, 13)}),
    }),
    "39": MappingProxyType({
        "source_id": "irs-pub-946-2025-table-a-7a",
        "title": "Publication 946 (2025), Table A-7a, Nonresidential Real Property, Mid-Month "
                 "Convention, Straight Line 39 Years",
        "rates": MappingProxyType({month: _mid_month_rates(_A7A_ROWS, month) for month in range(1, 13)}),
    }),
})

REAL_PROPERTY_PERIODS = frozenset(PUB_946_MID_MONTH)


def recovery_key(recovery_years):
    """27.5 and 39 for real property, 3 to 20 for other property, as a lookup key."""
    if type(recovery_years) is int and recovery_years > 0:
        return str(recovery_years)
    if recovery_years == "27.5":
        return "27.5"
    raise DepreciationError("Recovery period must be whole years or 27.5.")


def disposal_fraction(convention, disposal_month):
    """Part of a full year's deduction allowed in the year of disposal (Publication
    946, Sale or Other Disposition Before the Recovery Period Ends)."""
    if type(disposal_month) is not int or not 1 <= disposal_month <= 12:
        raise DepreciationError("Disposal month must be 1 to 12.")
    if convention == "half_year":
        return Decimal("0.5")
    if convention == "mid_quarter":  # 12.5%, 37.5%, 62.5% or 87.5%
        quarter = (disposal_month - 1) // 3 + 1
        return Decimal(2 * quarter - 1) / 8
    if convention == "mid_month":  # the month of disposal counts as half a month
        return (Decimal(disposal_month) - Decimal("0.5")) / 12
    raise DepreciationError("Unknown convention.")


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
                   listed_property=False, table=PUB_946_TABLE_A1, placed_in_service_month=None):
    """Federal MACRS deductions by tax year, following the MACRS worksheet.

    Business basis = basis x business use; less any section 179 amount; the
    special allowance is the bonus percent of what is left; the rest is
    multiplied by each year's table rate. Each year is rounded to cents and
    the last year takes the rounding so the deductions add up to the basis.
    Mid-quarter and mid-month need the month placed in service (calendar tax
    year); real property (27.5 or 39 years) takes only the mid-month tables.
    """
    key = recovery_key(recovery_years)
    if type(placed_in_service_year) is not int or placed_in_service_year < 1987:
        raise DepreciationError("MACRS applies to property placed in service after 1986.")
    if type(listed_property) is not bool:
        raise DepreciationError("Listed property must be true or false.")
    if placed_in_service_month is not None and (type(placed_in_service_month) is not int
                                                or not 1 <= placed_in_service_month <= 12):
        raise DepreciationError("Month placed in service must be 1 to 12.")
    if key in REAL_PROPERTY_PERIODS:
        if convention != "mid_month":
            raise DepreciationError("Residential rental and nonresidential real property use the "
                                    "mid-month convention.")
        if placed_in_service_month is None:
            raise DepreciationError("The mid-month tables need the month placed in service.")
        if _amount(section_179, "Section 179") or _amount(bonus_percent, "Bonus percent"):
            raise DepreciationError("Aera doesn't compute section 179 or a special allowance for "
                                    "real property; review it by hand.")
        source = PUB_946_MID_MONTH[key]
        rates = source["rates"][placed_in_service_month]
    elif convention == "half_year":
        source = table
        if table.get("convention") != "half_year" or int(key) not in table["rates"]:
            raise DepreciationError("That recovery period isn't in the half-year table.")
        rates = table["rates"][int(key)]
    elif convention == "mid_quarter":
        if placed_in_service_month is None:
            raise DepreciationError("The mid-quarter tables need the month placed in service.")
        source = PUB_946_MID_QUARTER[(placed_in_service_month - 1) // 3 + 1]
        if int(key) not in source["rates"]:
            raise DepreciationError("That recovery period isn't in the mid-quarter tables.")
        rates = source["rates"][int(key)]
    elif convention == "mid_month":
        raise DepreciationError("The mid-month convention applies only to 27.5- and 39-year "
                                "real property.")
    else:
        raise DepreciationError("Convention must be half_year, mid_quarter or mid_month.")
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
        "years": tuple(rows), "source_id": source["source_id"], "convention": convention})


def mid_quarter_test(items):
    """Publication 946's 40% test for one tax year.

    items are (asset_id, basis, month placed in service) for the year's MACRS
    property, with basis already the business-use basis less section 179 (the
    special allowance is not taken off). Leave out real property and property
    placed in service and disposed of in the same year. When more than 40% of the
    total went into service in October to December, mid-quarter applies to all.
    """
    total = last = Decimal("0")
    for asset_id, basis, month in items:
        if not isinstance(basis, Decimal) or not basis.is_finite() or basis < 0:
            raise DepreciationError(f"Basis for {asset_id} must be a non-negative Decimal.")
        if type(month) is not int or not 1 <= month <= 12:
            raise DepreciationError(f"Month placed in service for {asset_id} must be 1 to 12.")
        total += basis
        if month >= 10:
            last += basis
    percent = _cents(last * 100 / total) if total else Decimal("0.00")
    return MappingProxyType({
        "total_basis": format(total, "f"), "last_quarter_basis": format(last, "f"),
        "last_quarter_percent": format(percent, "f"),
        "convention": "mid_quarter" if total and last * 10 > total * 4 else "half_year",
        "source_id": "irs-pub-946-2025-mid-quarter-convention"})


def deduction_for_year(schedule, tax_year, *, disposal_year=None, disposal_month=None):
    """The deduction a schedule gives for one tax year, cut for a disposal.

    Publication 946: in the year of disposal (before the recovery period ends) the
    deduction is a full year's amount times the part of the year the property is
    treated as in service. The half-year table's last-year rate already is a half
    year. A disposal in the year placed in service gets no MACRS deduction, and a
    mid-quarter or mid-month disposal in the last recovery year is left for review.
    Returns (amount as Decimal, fraction or None); amount is None when Aera can't say.
    """
    rows = {row["tax_year"]: row for row in schedule["years"]}
    first = schedule["years"][0]["tax_year"]
    if disposal_year is not None:
        if tax_year > disposal_year:
            return Decimal("0.00"), None
        if disposal_year == first:
            return None, None
    row = rows.get(tax_year)
    if row is None:
        return Decimal("0.00"), None
    amount = Decimal(row["depreciation"])
    if disposal_year is None or tax_year < disposal_year:
        return amount, None
    convention = schedule["convention"]
    if row is schedule["years"][-1]:
        if convention == "half_year":
            return amount, None
        return None, None
    fraction = disposal_fraction(convention, disposal_month)
    return _cents(amount * fraction), fraction
