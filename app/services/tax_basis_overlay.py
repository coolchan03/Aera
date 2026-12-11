# ============================================================================
# Tax-basis overlay (M10.05): federal MACRS depreciation kept separate from the
# book ledger. Nothing here posts a journal entry; the overlay only reconciles
# tax depreciation to book depreciation year by year.
#
# Source: IRS Publication 946 (2025), Appendix A, Table A-1, "3-, 5-, 7-, 10-,
# 15-, and 20-Year Property, Half-Year Convention" (the 200% declining-balance
# rows for 3, 5, 7 and 10 years). Only the half-year convention and the
# 3/5/7/10-year classes are implemented. Mid-quarter convention, other classes
# and other methods are refused, not approximated.
#
# Rules carried from docs/aera/fixed-asset-tax-evidence.md: the basis passed in is
# already business-use adjusted (the percentage is not applied again here), and
# amounts are exact decimals with at most two fractional digits.
# ============================================================================

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

# Table A-1 rates in percent, year 1 onward, per recovery period.
MACRS_HY_200DB = {
    3: ("33.33", "44.45", "14.81", "7.41"),
    5: ("20.00", "32.00", "19.20", "11.52", "11.52", "5.76"),
    7: ("14.29", "24.49", "17.49", "12.49", "8.93", "8.92", "8.93", "4.46"),
    10: ("10.00", "18.00", "14.40", "11.52", "9.22", "7.37", "6.55", "6.55", "6.56", "6.55", "3.28"),
}

MAX_AMOUNT = Decimal("9999999999999.99")
CENT = Decimal("0.01")


def _money(value, label: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{label} must be a decimal amount") from exc
    if amount != amount.quantize(CENT):
        raise ValueError(f"{label} may have at most two fractional digits")
    if amount < 0 or amount > MAX_AMOUNT:
        raise ValueError(f"{label} must be between 0 and {MAX_AMOUNT}")
    return amount


def macrs_schedule(basis, recovery_years: int, convention: str = "half-year") -> list[Decimal]:
    """Annual MACRS deductions for a basis, each rounded to the cent (ROUND_HALF_UP)
    from its Table A-1 rate. The rounded rows are returned as they are; the
    schedule is not forced to sum to the basis."""
    if convention != "half-year":
        raise ValueError("only the half-year convention is supported; mid-quarter is refused")
    if recovery_years not in MACRS_HY_200DB:
        raise ValueError(f"recovery period {recovery_years} is not supported (3, 5, 7 or 10 years)")
    amount = _money(basis, "basis")
    return [
        (amount * Decimal(rate) / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        for rate in MACRS_HY_200DB[recovery_years]
    ]


def overlay(assets: list[dict]) -> dict:
    """Tax-only reconciliation to book depreciation.

    Each asset: {"id", "basis", "recovery_years", "placed_in_service_year",
    "book_by_year": {year: amount}}. Returns per-asset rows of tax, book and
    difference by calendar year, and totals. The difference is tax minus book.
    """
    rows = []
    totals: dict[int, dict[str, Decimal]] = {}
    for asset in assets:
        schedule = macrs_schedule(asset["basis"], asset["recovery_years"])
        start = int(asset["placed_in_service_year"])
        book = {int(y): _money(v, "book depreciation") for y, v in asset.get("book_by_year", {}).items()}
        years = {}
        for i, tax in enumerate(schedule):
            year = start + i
            b = book.get(year, Decimal("0.00"))
            years[year] = {"tax": tax, "book": b, "difference": tax - b}
            t = totals.setdefault(year, {"tax": Decimal("0.00"), "book": Decimal("0.00")})
            t["tax"] += tax
            t["book"] += b
        for year in book:
            if year not in years:
                years[year] = {"tax": Decimal("0.00"), "book": book[year], "difference": -book[year]}
                t = totals.setdefault(year, {"tax": Decimal("0.00"), "book": Decimal("0.00")})
                t["book"] += book[year]
        rows.append({"id": asset["id"], "years": dict(sorted(years.items()))})
    by_year = {
        y: {"tax": t["tax"], "book": t["book"], "difference": t["tax"] - t["book"]}
        for y, t in sorted(totals.items())
    }
    return {"assets": rows, "totals": by_year}
