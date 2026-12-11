"""DRAFT M17.03 / M17.05 (not done). Hand-computed fixture:
Locations: L1 Ohio city in state OH, rates state 5.75%, county 1.25%, city 1.00% = 8.00%.
L2 Texas, state 6.25%, no nexus registration for TX.
Sales (all period 2026-Q3):
 s1 1000.00 at L1, no exemption       -> tax 80.00, clean
 s2 500.00 at L1, receipt r-9 unapproved -> held (exemption_receipt_not_approved), tax 0
 s3 250.00 with no location            -> held (missing_location)
 s4 400.00 at L2                       -> held (no_nexus_registration), tax 0
 s5 600.00 at L1, approved receipt r-7 -> exempt, tax 0, clean
Expected: one package OH|2026-Q3 with taxable 1600.00 and tax 80.00, 2 sales;
total_tax 80.00; 3 held rows with the flags above."""

from decimal import Decimal

from app.services.sales_tax_jurisdiction import filing_packages, tax_for_sale

OH = {"jurisdiction": "OH-city", "state": "OH",
      "rate_table": {"state": "0.0575", "county": "0.0125", "city": "0.0100"}}
TX = {"jurisdiction": "TX-city", "state": "TX", "rate_table": {"state": "0.0625"}}
LOCS = {"L1": OH, "L2": TX}
REG = {"OH"}
APPROVED = {"r-7"}
SALES = [
    {"id": "s1", "taxable_amount": "1000.00", "location_id": "L1"},
    {"id": "s2", "taxable_amount": "500.00", "location_id": "L1", "exemption_receipt_id": "r-9"},
    {"id": "s3", "taxable_amount": "250.00", "location_id": None},
    {"id": "s4", "taxable_amount": "400.00", "location_id": "L2"},
    {"id": "s5", "taxable_amount": "600.00", "location_id": "L1", "exemption_receipt_id": "r-7"},
]


def _rows():
    out = []
    for s in SALES:
        r = tax_for_sale(s, LOCS, REG, APPROVED)
        r["period"] = "2026-Q3"
        out.append(r)
    return out


def test_each_sale_has_the_hand_computed_tax_and_flags():
    by = {r["sale_id"]: r for r in _rows()}
    assert by["s1"]["tax"] == Decimal("80.00") and by["s1"]["flags"] == []
    assert by["s2"]["flags"] == ["exemption_receipt_not_approved"] and by["s2"]["tax"] == Decimal("40.00")  # unapproved exemption is taxed and held
    assert by["s3"]["flags"] == ["missing_location"]
    assert by["s4"]["flags"] == ["no_nexus_registration"] and by["s4"]["tax"] == Decimal("25.00")  # taxed in the row, held from totals
    assert by["s5"]["flags"] == [] and by["s5"]["tax"] == Decimal("0")


def test_filing_package_totals_reconcile_to_clean_rows_only():
    pk = filing_packages(_rows())
    pkg = pk["packages"]["OH-city|2026-Q3"]
    assert pkg["taxable"] == "1600.00"
    assert pkg["tax"] == "80.00"
    assert pkg["sales"] == 2
    assert pk["total_tax"] == "80.00"
    assert sorted(h["sale_id"] for h in pk["held"]) == ["s2", "s3", "s4"]
