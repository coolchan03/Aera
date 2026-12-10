"""Section 17 Save Template payloads (rough draft)."""

import pytest

from app.services.report_templates import build_template


def test_profit_loss_template_keeps_applied_options_only():
    t = build_template("Quarterly P&L", "profit-loss",
                       {"start_date": "2025-01-01", "end_date": "2025-03-31", "customer_id": 5, "columns": "month"},
                       notes="Unaudited.")
    assert t["report_type"] == "profit_loss"
    assert t["name"] == "Quarterly P&L"
    assert t["parameters"] == {"start_date": "2025-01-01", "end_date": "2025-03-31", "columns": "month", "notes": "Unaudited."}


def test_balance_sheet_template_uses_as_of_date():
    t = build_template("Year end", "balance-sheet", {"as_of_date": "2025-12-31"})
    assert t == {"name": "Year end", "report_type": "balance_sheet", "parameters": {"as_of_date": "2025-12-31"}}


@pytest.mark.parametrize("kwargs", [
    dict(name="", report="profit-loss", options={}),
    dict(name="x" * 121, report="profit-loss", options={}),
    dict(name="ok", report="cash-flow", options={}),
    dict(name="ok", report="profit-loss", options={"bogus": 1}),
    dict(name="ok", report="profit-loss", options={}, notes="x" * 8001),
    dict(name="ok", report="profit-loss", options={}, notes=5),
])
def test_invalid_templates_are_refused(kwargs):
    with pytest.raises(ValueError):
        build_template(**kwargs)
