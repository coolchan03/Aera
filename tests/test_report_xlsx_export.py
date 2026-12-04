"""10.3: every report exports to Excel (checklist 10.3).

A report's .xlsx carries the same figures as its .csv: the same rows, read
back from the workbook, in the same order. The Trial Balance is the first
report to get the workbook route; the rest follow the same helper.
"""

import csv
import io

import openpyxl


PERIOD = "start_date=2026-01-01&end_date=2026-12-31"


def _sheet_rows(xlsx_bytes: bytes) -> list[list[str]]:
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    ws = wb.worksheets[0]
    out = []
    for row in ws.iter_rows(values_only=True):
        out.append(["" if v is None else str(v) for v in row])
    return out


def test_the_trial_balance_xlsx_carries_the_same_rows_as_the_csv(
    client, seed_accounts
):
    csv_resp = client.get(f"/api/reports/trial-balance/csv?{PERIOD}")
    assert csv_resp.status_code == 200, csv_resp.text
    xlsx_resp = client.get(f"/api/reports/trial-balance/xlsx?{PERIOD}")
    assert xlsx_resp.status_code == 200, xlsx_resp.text
    assert "spreadsheetml" in xlsx_resp.headers["content-type"]
    assert "attachment" in xlsx_resp.headers["content-disposition"]
    assert '.xlsx"' in xlsx_resp.headers["content-disposition"]

    csv_text = csv_resp.text.lstrip("﻿")  # the CSV's Excel byte-order mark
    csv_rows = [r for r in csv.reader(io.StringIO(csv_text)) if any(r)]
    sheet = [r for r in _sheet_rows(xlsx_resp.content) if any(r)]
    assert len(sheet) == len(csv_rows)
    for want, got in zip(csv_rows, sheet):
        for w, g in zip(want, got):
            try:
                assert float(g) == float(w), (w, g)
            except ValueError:
                assert g == w, (w, g)


def test_the_general_ledger_xlsx_carries_the_same_rows_as_the_csv(
    client, seed_accounts
):
    csv_resp = client.get(f"/api/reports/general-ledger/csv?{PERIOD}")
    assert csv_resp.status_code == 200, csv_resp.text
    xlsx_resp = client.get(f"/api/reports/general-ledger/xlsx?{PERIOD}")
    assert xlsx_resp.status_code == 200, xlsx_resp.text
    assert "spreadsheetml" in xlsx_resp.headers["content-type"]
    assert '.xlsx"' in xlsx_resp.headers["content-disposition"]

    csv_text = csv_resp.text.lstrip("\ufeff")
    csv_rows = [r for r in csv.reader(io.StringIO(csv_text)) if any(r)]
    sheet = [r for r in _sheet_rows(xlsx_resp.content) if any(r)]
    assert len(sheet) == len(csv_rows)
    for want, got in zip(csv_rows, sheet):
        for w, g in zip(want, got):
            try:
                assert float(g) == float(w), (w, g)
            except ValueError:
                assert g == w, (w, g)


def _same_figures(csv_text: str, xlsx_bytes: bytes):
    csv_rows = [r for r in csv.reader(io.StringIO(csv_text.lstrip("\ufeff"))) if any(r)]
    sheet = [r for r in _sheet_rows(xlsx_bytes) if any(r)]
    assert len(sheet) == len(csv_rows)
    for want, got in zip(csv_rows, sheet):
        for w, g in zip(want, got):
            try:
                assert float(g) == float(w), (w, g)
            except ValueError:
                assert g == w, (w, g)


def test_the_ar_aging_xlsx_carries_the_same_rows_as_the_csv(client, seed_accounts):
    csv_resp = client.get("/api/reports/ar-aging/csv?as_of_date=2026-12-31")
    assert csv_resp.status_code == 200, csv_resp.text
    xlsx_resp = client.get("/api/reports/ar-aging/xlsx?as_of_date=2026-12-31")
    assert xlsx_resp.status_code == 200, xlsx_resp.text
    assert "spreadsheetml" in xlsx_resp.headers["content-type"]
    _same_figures(csv_resp.text, xlsx_resp.content)


def test_the_ap_aging_xlsx_carries_the_same_rows_as_the_csv(client, seed_accounts):
    csv_resp = client.get("/api/reports/ap-aging/csv?as_of_date=2026-12-31")
    assert csv_resp.status_code == 200, csv_resp.text
    xlsx_resp = client.get("/api/reports/ap-aging/xlsx?as_of_date=2026-12-31")
    assert xlsx_resp.status_code == 200, xlsx_resp.text
    assert "spreadsheetml" in xlsx_resp.headers["content-type"]
    _same_figures(csv_resp.text, xlsx_resp.content)
