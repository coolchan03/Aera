"""Base state sales-tax rates from the user-supplied table.

Source: user-supplied table, NOT verified against an official authority.
Footnotes (a), (b), (c) are not represented and not applied.
Columns: base state rate, local range low/high, combined low/high (percent).
"""
from decimal import Decimal as D

ROWS = """Alabama 4.00 0.00 8.00 4.00 12.00
Alaska 0.00 0.00 7.85 0.00 7.85
Arizona 5.60 0.00 5.30 5.60 10.90
Arkansas 6.50 0.00 6.125 6.50 12.625
California 6.00 1.25 5.75 7.25 11.75
Colorado 2.90 0.00 9.10 2.90 12.00
Connecticut 6.35 0 0 6.35 6.35
Delaware 0 0 0 0 0
District_of_Columbia 6.00 0 0 6.00 6.00
Florida 6.00 0.00 2.00 6.00 8.00
Georgia 4.00 2.00 5.00 6.00 9.00
Hawaii 4.00 0.50 0.50 4.50 4.50
Idaho 6.00 0.00 3.00 6.00 9.00
Illinois 6.25 0.00 4.75 6.25 11.00
Indiana 7.00 0 0 7.00 7.00
Iowa 6.00 0.00 1.00 6.00 7.00
Kansas 6.50 0.00 4.25 6.50 10.75
Kentucky 6.00 0 0 6.00 6.00
Louisiana 5.00 0.00 7.00 5.00 12.00
Maine 5.50 0 0 5.50 5.50
Maryland 6.00 0 0 6.00 6.00
Massachusetts 6.25 0 0 6.25 6.25
Michigan 6.00 0 0 6.00 6.00
Minnesota 6.875 0.00 3.00 6.875 9.875
Mississippi 7.00 0.00 1.00 7.00 8.00
Missouri 4.225 0.50 6.25 4.725 10.475
Montana 0 0 0 0 0
Nebraska 5.50 0.00 2.00 5.50 7.50
Nevada 2.00 4.85 6.375 6.85 8.375
New_Hampshire 0 0 0 0 0
New_Jersey 6.625 0 0 6.625 6.625
New_Mexico 4.875 0.375 4.5625 5.25 9.4375
New_York 4.00 3.00 4.875 7.00 8.875
North_Carolina 4.75 2.00 3.50 6.75 8.25
North_Dakota 5.00 0.00 3.75 5.00 8.75
Ohio 5.75 0.00 2.25 5.75 8.00
Oklahoma 4.50 0.00 7.00 4.50 11.50
Oregon 0 0 0 0 0
Pennsylvania 6.00 0.00 2.00 6.00 8.00
Rhode_Island 7.00 0 0 7.00 7.00
South_Carolina 6.00 0.00 3.00 6.00 9.00
South_Dakota 4.20 0.00 4.50 4.20 8.70
Tennessee 7.00 1.50 2.75 8.50 9.75
Texas 6.25 0.00 2.00 6.25 8.25
Utah 4.85 1.50 4.70 6.35 9.55
Vermont 6.00 0.00 1.00 6.00 7.00
Virginia 4.30 1.00 2.70 5.30 7.00
Washington 6.50 0.50 4.20 7.00 10.70
West_Virginia 6.00 0.00 1.00 6.00 7.00
Wisconsin 5.00 0.00 2.90 5.00 7.90
Wyoming 4.00 0.00 3.00 4.00 7.00"""


class StateRateError(ValueError):
    pass


def _load():
    table = {}
    for line in ROWS.splitlines():
        name, base, lo, hi, cl, ch = line.split()
        table[name.replace("_", " ")] = {
            "base": D(base), "local_low": D(lo), "local_high": D(hi),
            "combined_low": D(cl), "combined_high": D(ch),
        }
    return table


STATE_RATES = _load()


def base_state_rate(jurisdiction):
    """Return the base state rate (percent, Decimal) for a jurisdiction name."""
    try:
        return STATE_RATES[jurisdiction]["base"]
    except KeyError:
        raise StateRateError(f"no base rate for jurisdiction: {jurisdiction!r}") from None
