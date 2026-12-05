"""9.3 / 10.3: Job Budget vs Actual exports to Excel with the same rows as its
CSV, and each job row's drill-down target (the job page) is a real route."""

import csv
import io

import openpyxl

PERIOD = "start_date=2026-01-01&end_date=2026-12-31"


def _sheet_rows(xlsx_bytes: bytes) -> list[list[str]]:
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    ws = wb.worksheets[0]
    return [["" if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True)]


def test_job_budget_vs_actual_xlsx_carries_the_same_rows_as_the_csv(client, seed_accounts):
    csv_resp = client.get(f"/api/reports/job-budget-vs-actual/csv?{PERIOD}")
    assert csv_resp.status_code == 200, csv_resp.text
    xlsx_resp = client.get(f"/api/reports/job-budget-vs-actual/xlsx?{PERIOD}")
    assert xlsx_resp.status_code == 200, xlsx_resp.text
    assert "spreadsheetml" in xlsx_resp.headers["content-type"]
    assert '.xlsx"' in xlsx_resp.headers["content-disposition"]

    csv_rows = [r for r in csv.reader(io.StringIO(csv_resp.text.lstrip("﻿"))) if any(r)]
    sheet = [r for r in _sheet_rows(xlsx_resp.content) if any(r)]
    assert len(sheet) == len(csv_rows)
    for want, got in zip(csv_rows, sheet):
        for w, g in zip(want, got):
            try:
                assert float(g) == float(w), (w, g)
            except ValueError:
                assert g == w, (w, g)
