"""Section 17 formula check route (rough draft)."""


def test_formula_is_evaluated_over_posted_rows(client):
    r = client.post("/api/reports/formulas/evaluate", json={
        "formula": "income - cogs - expenses",
        "rows": {"income": 1000, "cogs": 200, "expenses": 300},
    })
    assert r.status_code == 200
    assert r.json() == {"formula": "income - cogs - expenses", "value": 500.0}


def test_missing_row_gives_null_value(client):
    r = client.post("/api/reports/formulas/evaluate", json={"formula": "income + other", "rows": {"income": 1}})
    assert r.json()["value"] is None


def test_unsafe_formula_is_refused(client):
    r = client.post("/api/reports/formulas/evaluate", json={"formula": "__import__('os')", "rows": {}})
    assert r.status_code == 422


def test_too_many_rows_is_refused(client):
    rows = {f"r{i}": 1 for i in range(101)}
    r = client.post("/api/reports/formulas/evaluate", json={"formula": "r1", "rows": rows})
    assert r.status_code == 422
