"""Aera calendar-year reporting; literal expected amounts from source documents."""

from datetime import date

import pytest

from app.routes.reports.financial import _period_columns
from app.services.ledger_exports import rows_of
from tests.test_cash_basis import _invoice, _payment
from tests.test_cash_basis_reports import pdf_sections_fixture  # noqa: F401

PL = "/api/reports/profit-loss"
DRILL = "/api/reports/account-transactions"
WINDOW = {"start_date": "2022-01-01", "end_date": "2025-12-31"}
YEARS = ["2022", "2023", "2024", "2025"]


def _get(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response


def _annual(client, **params):
    return _get(client, PL, **{**WINDOW, "columns": "year", **params}).json()


def _sales(report):
    return next(
        row for row in report["accounts"]["income"] if row["account_number"] == "4000"
    )


@pytest.fixture
def annual_books(client, seed_accounts, seed_customer):
    customer = seed_customer.id
    paid = _invoice(client, customer, "2022-12-31", [{"rate": 600}])
    unpaid = _invoice(client, customer, "2023-12-31", [{"rate": 1000}])
    payments = []
    for paid_on, amount in [
        ("2023-01-02", 200),
        ("2024-02-29", 125),
        ("2025-01-01", 275),
    ]:
        payment = _payment(client, customer, paid_on, amount, [(paid["id"], amount)])
        payments.append(payment["id"])
    return {
        "sales_id": seed_accounts["4000"].id,
        "paid_invoice": paid["id"],
        "unpaid_invoice": unpaid["id"],
        "payments": payments,
    }


def test_calendar_years_recognize_invoices_on_their_dates(client, annual_books):
    settings = client.put("/api/settings", json={"fiscal_year_start_month": "2"})
    assert settings.status_code == 200, settings.text
    report = _annual(client, basis="accrual")
    assert report["columns_by"] == "year"
    assert report["basis"] == "accrual"
    assert [(c["name"], c["start_date"], c["end_date"]) for c in report["columns"]] == [
        (year, f"{year}-01-01", f"{year}-12-31") for year in YEARS
    ]
    sales = _sales(report)
    assert sales["account_id"] == annual_books["sales_id"]
    assert sales["amounts"] == [600, 1000, 0, 0]
    assert sales["total"] == 1600
    assert [c["net_income"] for c in report["columns"]] == [600, 1000, 0, 0]
    assert report["total_net_income"] == 1600


def test_cash_years_follow_allocations_and_the_company_basis(client, annual_books):
    settings = client.put("/api/settings", json={"report_basis": "cash"})
    assert settings.status_code == 200, settings.text
    for report in (_annual(client), _annual(client, basis="cash")):
        assert report["basis"] == "cash"
        assert _sales(report)["amounts"] == [0, 200, 125, 275]
        assert _sales(report)["total"] == 600
        assert [c["net_income"] for c in report["columns"]] == [0, 200, 125, 275]
        assert report["total_net_income"] == 600
    accrual = _annual(client, basis="accrual")
    assert _sales(accrual)["amounts"] == [600, 1000, 0, 0]
    assert accrual["total_net_income"] == 1600


def test_partial_years_clip_both_ends_and_include_leap_day(client, annual_books):
    dates = {"start_date": "2023-01-03", "end_date": "2024-02-28"}
    cash = _annual(client, basis="cash", **dates)
    assert [(c["name"], c["start_date"], c["end_date"]) for c in cash["columns"]] == [
        ("Jan 3–Dec 31, 2023", "2023-01-03", "2023-12-31"),
        ("Jan 1–Feb 28, 2024", "2024-01-01", "2024-02-28"),
    ]
    assert [c["net_income"] for c in cash["columns"]] == [0, 0]
    accrual = _annual(client, basis="accrual", **dates)
    assert [c["net_income"] for c in accrual["columns"]] == [1000, 0]
    leap = _annual(client, basis="cash", start_date="2024-02-29", end_date="2024-02-29")
    (column,) = leap["columns"]
    assert (column["start_date"], column["end_date"]) == ("2024-02-29", "2024-02-29")
    assert column["net_income"] == leap["total_net_income"] == 125


@pytest.mark.parametrize("basis", ["accrual", "cash"])
def test_annual_drill_reaches_each_source(client, annual_books, basis):
    b = annual_books
    expected = (
        [
            [("2022-12-31", "invoice", b["paid_invoice"], 600)],
            [("2023-12-31", "invoice", b["unpaid_invoice"], 1000)],
            [],
            [],
        ]
        if basis == "accrual"
        else [
            [],
            [("2023-01-02", "payment", b["payments"][0], 200)],
            [("2024-02-29", "payment", b["payments"][1], 125)],
            [("2025-01-01", "payment", b["payments"][2], 275)],
        ]
    )
    report = _annual(client, basis=basis)
    sales = _sales(report)
    for column, cell, sources in zip(
        report["columns"], sales["amounts"], expected, strict=True
    ):
        params = {
            "start_date": column["start_date"],
            "end_date": column["end_date"],
            "basis": report["basis"],
        }
        detail = _get(client, DRILL, account_id=sales["account_id"], **params).json()
        assert detail["basis"] == basis
        assert [
            (e["date"], e["source_type"], e["source_id"], e["credit"])
            for e in detail["entries"]
        ] == sources
        expected_credit = sum(source[3] for source in sources)
        assert detail["period_credit"] == cell == expected_credit
        net = _get(client, DRILL, section="net_income", **params).json()
        assert net["period_net"] == column["net_income"] == expected_credit


def test_saved_annual_report_replays_dates_and_basis(client, annual_books):
    params = {**WINDOW, "columns": "year", "basis": "cash"}
    created = client.post(
        "/api/saved-reports",
        json={
            "name": "Annual collections",
            "report_type": "profit_loss",
            "parameters": params,
        },
    )
    assert created.status_code == 201, created.text
    saved = _get(client, f"/api/saved-reports/{created.json()['id']}").json()
    assert saved["parameters"] == params
    replay = _get(client, PL, **saved["parameters"]).json()
    assert [c["name"] for c in replay["columns"]] == YEARS
    assert replay["basis"] == "cash"
    assert _sales(replay)["amounts"] == [0, 200, 125, 275]


def test_annual_exports_name_years(client, annual_books, pdf_sections):
    params = {**WINDOW, "columns": "year", "basis": "cash"}
    wide = _get(client, f"{PL}/csv", **params)
    assert (
        "profit-loss-by-year_2022-01-01_2025-12-31.csv"
        in wide.headers["content-disposition"]
    )
    text = wide.text.lstrip("\ufeff")
    assert text.splitlines()[1] == "Report,Profit & Loss by Year"
    assert "(cash basis)" in text
    rows = rows_of(text)
    assert rows[0] == ["Section", "Account number", "Account name", *YEARS, "Total"]
    sales = next(row for row in rows[1:] if row[1] == "4000")
    assert sales[3:] == ["", "200.00", "125.00", "275.00", "600.00"]
    rows = rows_of(
        _get(client, f"{PL}/csv", layout="long", **params).text.lstrip("\ufeff")
    )
    assert rows[0] == ["Section", "Account number", "Account name", "Year", "Amount"]
    assert [(r[3], r[4]) for r in rows[1:] if r[1] == "4000"] == [
        ("2023", "200.00"),
        ("2024", "125.00"),
        ("2025", "275.00"),
    ]
    pdf = _get(client, f"{PL}/pdf", **params)
    assert pdf.headers["content-type"] == "application/pdf"
    assert "profit-loss-by-year_" in pdf.headers["content-disposition"]
    (section,) = pdf_sections
    assert section["title"] == "Profit & Loss by Year"
    assert section["columns"] == ["Account", *YEARS, "Total"]
    assert "(cash basis)" in section["period"]


def test_annual_cap_and_prior_comparison(client, db_session):
    columns = _period_columns(db_session, date(1966, 1, 1), date(2025, 12, 31), "year")
    assert [c["name"] for c in columns] == [str(year) for year in range(1966, 2026)]
    over = client.get(
        PL,
        params={
            "start_date": "1965-01-01",
            "end_date": "2025-12-31",
            "columns": "year",
        },
    )
    assert over.status_code == 400, over.text
    assert "60 columns" in over.json()["detail"]
    compare = client.get(
        PL, params={**WINDOW, "columns": "year", "compare": "prior_year"}
    )
    assert compare.status_code == 400, compare.text


def test_final_supported_calendar_year_does_not_construct_year_10000(db_session):
    columns = _period_columns(db_session, date(9999, 1, 1), date.max, "year")
    assert columns == [
        {
            "key": "9999-01-01_9999-12-31",
            "name": "9999",
            "start_date": "9999-01-01",
            "end_date": "9999-12-31",
        }
    ]


@pytest.mark.parametrize("suffix", ["", "/pdf", "/csv", "/print"])
@pytest.mark.parametrize("end_date", ["2024-01-01", "2023-12-31"])
def test_reversed_annual_window_is_refused_on_every_output(client, suffix, end_date):
    response = client.get(
        PL + suffix,
        params={
            "start_date": "2024-12-31",
            "end_date": end_date,
            "columns": "year",
        },
    )
    assert response.status_code == 400, response.text[:300]
    assert "start_date" in response.json()["detail"]
    assert "end_date" in response.json()["detail"]
