"""M10.05: tax-basis overlay. MACRS schedules from IRS Pub 946 (2025) Table A-1
(half-year convention), with hand-computed expected values.

Each schedule is basis x rate (Table A-1, percent), rounded to the cent.
The 3/5/7/10-year schedules on these bases sum to the basis.
"""

from decimal import Decimal

import pytest

from app.services.tax_basis_overlay import macrs_schedule, overlay


def D(*values):
    return [Decimal(v) for v in values]


@pytest.mark.parametrize("years,basis,expected", [
    # 7-year, 1,000.00: 14.29, 24.49, 17.49, 12.49, 8.93, 8.92, 8.93, 4.46 percent
    (7, "1000.00", D("142.90", "244.90", "174.90", "124.90", "89.30", "89.20", "89.30", "44.60")),
    # 5-year, 5,000.00: 20.00, 32.00, 19.20, 11.52, 11.52, 5.76 percent
    (5, "5000.00", D("1000.00", "1600.00", "960.00", "576.00", "576.00", "288.00")),
    # 3-year, 3,000.00: 33.33, 44.45, 14.81, 7.41 percent
    (3, "3000.00", D("999.90", "1333.50", "444.30", "222.30")),
    # 10-year, 1,000.00: 10.00, 18.00, 14.40, 11.52, 9.22, 7.37, 6.55, 6.55, 6.56, 6.55, 3.28
    (10, "1000.00", D("100.00", "180.00", "144.00", "115.20", "92.20", "73.70",
                      "65.50", "65.50", "65.60", "65.50", "32.80")),
])
def test_schedule_matches_hand_computed_table_a1(years, basis, expected):
    schedule = macrs_schedule(basis, years)
    assert schedule == expected
    assert sum(schedule) == Decimal(basis)


def test_rounding_is_to_the_cent_half_up():
    # 0.05 x 14.29% = 0.007145 -> 0.01; 0.05 x 24.49% = 0.012245 -> 0.01
    assert macrs_schedule("0.05", 7)[:2] == D("0.01", "0.01")


def test_unsupported_recovery_period_is_refused():
    with pytest.raises(ValueError):
        macrs_schedule("1000.00", 15)


def test_mid_quarter_convention_is_refused():
    with pytest.raises(ValueError):
        macrs_schedule("1000.00", 7, convention="mid-quarter")


@pytest.mark.parametrize("basis", ["-1.00", "1.001", "10000000000000.00", "abc"])
def test_invalid_basis_is_refused(basis):
    with pytest.raises(ValueError):
        macrs_schedule(basis, 7)


def test_overlay_reconciles_tax_to_book_by_year():
    # Asset 1: 7-year, 1,000.00 placed in service 2026; book 125.00 in 2026 and 2027.
    # Asset 2: 5-year, 5,000.00 placed in service 2026; book 1,000.00 in 2026 only.
    result = overlay([
        {"id": 1, "basis": "1000.00", "recovery_years": 7, "placed_in_service_year": 2026,
         "book_by_year": {2026: "125.00", 2027: "125.00"}},
        {"id": 2, "basis": "5000.00", "recovery_years": 5, "placed_in_service_year": 2026,
         "book_by_year": {2026: "1000.00"}},
    ])
    a1 = {y: v["difference"] for y, v in next(r for r in result["assets"] if r["id"] == 1)["years"].items()}
    assert a1 == {
        2026: Decimal("17.90"), 2027: Decimal("119.90"), 2028: Decimal("174.90"),
        2029: Decimal("124.90"), 2030: Decimal("89.30"), 2031: Decimal("89.20"),
        2032: Decimal("89.30"), 2033: Decimal("44.60"),
    }
    assert sum(a1.values()) == Decimal("750.00")  # 1,000.00 basis less 250.00 book

    a2 = {y: v["difference"] for y, v in next(r for r in result["assets"] if r["id"] == 2)["years"].items()}
    assert a2 == {
        2026: Decimal("0.00"), 2027: Decimal("1600.00"), 2028: Decimal("960.00"),
        2029: Decimal("576.00"), 2030: Decimal("576.00"), 2031: Decimal("288.00"),
    }

    # Totals by year: 2026 tax 142.90 + 1,000.00 against book 125.00 + 1,000.00.
    assert result["totals"][2026] == {"tax": Decimal("1142.90"), "book": Decimal("1125.00"),
                                      "difference": Decimal("17.90")}
    assert result["totals"][2027]["difference"] == Decimal("1719.90")


def test_book_depreciation_with_no_tax_schedule_year_is_kept_as_a_difference():
    result = overlay([
        {"id": 3, "basis": "1000.00", "recovery_years": 3, "placed_in_service_year": 2026,
         "book_by_year": {2030: "50.00"}},
    ])
    years = next(r for r in result["assets"] if r["id"] == 3)["years"]
    assert years[2030] == {"tax": Decimal("0.00"), "book": Decimal("50.00"), "difference": Decimal("-50.00")}
