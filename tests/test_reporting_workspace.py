"""Section 17 financial reporting workspace: the view's data wiring and its page entry.

The view's logic runs under node in tests/js/reporting_workspace.test.cjs; this
file runs that suite and checks that the workspace is reachable from the app.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_reporting_workspace_js_suite():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    result = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js" / "reporting_workspace.test.cjs")],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_workspace_is_routed_scripted_and_linked():
    app_js = (ROOT / "app" / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "'/financial-reports': { page: 'financial-reports'" in app_js
    index = (ROOT / "index.html").read_text(encoding="utf-8")
    assert '<script src="/static/js/reporting_workspace.js"></script>' in index
    assert '<link rel="stylesheet" href="/static/css/reporting_workspace.css">' in index
    assert 'href="#/financial-reports" class="nav-link" data-page="financial-reports"' in index


def test_workspace_nav_entry_is_registered():
    registry = json.loads((ROOT / "app" / "static" / "js" / "nav_registry.json").read_text(encoding="utf-8"))
    entries = [i for i in registry if i["page"] == "financial-reports"]
    assert len(entries) == 1
    assert entries[0]["section"] == "Accounting"
    assert entries[0]["href"] == "#/financial-reports"


def _post_sale(client, a, amount="100.00"):
    r = client.post(
        "/api/journal",
        json={
            "date": "2026-03-01",
            "description": "cash sale",
            "lines": [
                {"account_id": a["1000"].id, "debit": amount},
                {"account_id": a["4000"].id, "credit": amount},
            ],
        },
    )
    assert r.status_code in (200, 201), r.text


def test_profit_loss_endpoint_has_the_shape_the_workspace_reads(client, seed_accounts):
    _post_sale(client, seed_accounts)
    pl = client.get(
        "/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-12-31"
    ).json()
    # the workspace's sections and totals
    for key in ("income", "cogs", "expenses", "other_income", "other_expense"):
        assert key in pl["tree"]
    for key in (
        "operating_gross_profit", "net_operating_income", "net_other_income",
    ):
        assert key in pl
    rows = pl["tree"]["income"]
    kinds = {r["kind"] for r in rows}
    assert kinds <= {"account", "heading", "direct", "total"}
    assert all("depth" in r and "label" in r for r in rows)
    sales = [r for r in rows if r.get("account_id") == seed_accounts["4000"].id]
    assert sales and sales[0]["amount"] == 100.0
    # the workspace's Net income is the sum of the two net lines
    net = round(pl["net_operating_income"] + pl["net_other_income"], 2)
    assert net == 100.0


def test_profit_loss_columns_endpoint_has_the_shape_the_grid_reads(client, seed_accounts):
    _post_sale(client, seed_accounts)
    pl = client.get(
        "/api/reports/profit-loss?start_date=2026-01-01&end_date=2026-03-31&columns=month"
    ).json()
    assert len(pl["columns"]) == 3
    assert all("label" in c or "key" in c for c in pl["columns"])
    income = pl["accounts"]["income"]
    sale = [a for a in income if a["account_id"] == seed_accounts["4000"].id][0]
    assert len(sale["amounts"]) == 3
    assert round(sum(sale["amounts"]), 2) == sale["total"] == 100.0


def test_balance_sheet_endpoint_has_the_shape_the_workspace_reads(client, seed_accounts):
    _post_sale(client, seed_accounts)
    bs = client.get("/api/reports/balance-sheet?as_of_date=2026-12-31").json()
    assert "assets" in bs["groups"] and "liabilities" in bs["groups"]
    assert "equity" in bs["tree"]
    assert bs["total_assets"] == 100.0
    for group in bs["groups"]["assets"]:
        assert "heading" in group and isinstance(group["tree"], list)
