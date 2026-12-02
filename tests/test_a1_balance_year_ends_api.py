"""Synthetic journal and invoices against the real SlowBooks HTTP API."""
from io import BytesIO
from openpyxl import load_workbook
from app.services.ledger_exports import rows_of
from tests.test_cash_basis import _invoice, _payment
from tests.test_cash_basis_reports import pdf_sections_fixture  # noqa: F401

BS = "/api/reports/balance-sheet"

def journal(client, seed, day, dr, cr, amount):
    r=client.post("/api/journal",json={"date":day,"description":"A1 snapshot fixture",
        "lines":[{"account_id":seed[dr].id,"debit":str(amount),"credit":"0"},
                 {"account_id":seed[cr].id,"debit":"0","credit":str(amount)}]})
    assert r.status_code==201,r.text

def get(client,path,**params):
    r=client.get(path,params=params)
    assert r.status_code==200,r.text
    return r

def test_year_end_stocks_and_nonconsecutive_export_parity(client,seed_accounts,pdf_sections):
    journal(client,seed_accounts,"2022-01-01","1000","3200",100)
    journal(client,seed_accounts,"2023-01-01","1000","3200",25)
    journal(client,seed_accounts,"2024-01-01","1000","3200",75)
    params={"years":"2024,2022","basis":"accrual"}
    data=get(client,BS,**params).json()
    assert [c["as_of_date"] for c in data["columns"]]==["2024-12-31","2022-12-31"]
    assert [c["total_assets"] for c in data["columns"]]==[200,100]
    assert [c["total_equity"] for c in data["columns"]]==[200,100]
    account=next(r for r in data["rows"] if r["account_id"]==seed_accounts["1000"].id)
    assert account["amounts"]==[200,100]
    assert data["rows"][-1]["amounts"]==[200,100]
    assert "not additive" in data["period_description"]
    csv=get(client,BS+"/csv",**params)
    rows=rows_of(csv.text.lstrip("\ufeff"))
    assert rows[0]==["Section","Account number","Account name","2024-12-31","2022-12-31","Type"]
    assert next(r for r in rows[1:] if r[1]=="1000")[3:5]==["200.00","100.00"]
    assert rows[-1][3:5]==["200.00","100.00"]
    wb=load_workbook(BytesIO(get(client,BS+"/xlsx",**params).content),data_only=True)
    sheet=wb.active
    assert sheet.title=="Balance Sheet"
    assert [c.value for c in sheet[5]][3:5]==["2024-12-31","2022-12-31"]
    assert next(row for row in sheet.iter_rows(values_only=True) if row[1]=="1000")[3:5]==(200,100)
    assert [sheet.cell(sheet.max_row,i).value for i in (4,5)]==[200,100]
    get(client,BS+"/pdf",**params)
    assert pdf_sections[-1]["columns"]==["Account","2024-12-31","2022-12-31"]
    saved=client.post("/api/saved-reports",json={"name":"Year ends","report_type":"balance_sheet","parameters":params})
    assert saved.status_code==201,saved.text
    replay=get(client,BS,**saved.json()["parameters"]).json()
    assert replay["rows"]==data["rows"]

def test_cash_and_accrual_each_use_existing_snapshot_engine(client,seed_accounts,seed_customer):
    invoice=_invoice(client,seed_customer.id,"2022-12-31",[{"rate":600}])
    _payment(client,seed_customer.id,"2024-01-02",200,[(invoice["id"],200)])
    for basis in ("accrual","cash"):
        grid=get(client,BS,years="2022,2024",basis=basis).json()
        for col in grid["columns"]:
            single=get(client,BS,as_of_date=col["as_of_date"],basis=basis).json()
            assert col["total_assets"]==single["total_assets"]
            assert col["total_equity"]==single["total_equity"]
    assert [c["total_assets"] for c in get(client,BS,years="2022,2024",basis="accrual").json()["columns"]]==[600,600]
    assert [c["total_assets"] for c in get(client,BS,years="2022,2024",basis="cash").json()["columns"]]==[0,200]

def test_invalid_years_and_prior_comparison_refused(client,seed_accounts):
    for years in ("2022,2022","0000","2022,,2024","abc"):
        assert client.get(BS,params={"years":years}).status_code==422
    assert client.get(BS,params={"years":"2022,2024","compare":"prior_year"}).status_code==400

def test_single_date_excel_retains_type_column(client,seed_accounts):
    journal(client,seed_accounts,"2024-01-01","1000","3200",125)
    sheet=load_workbook(BytesIO(get(client,BS+"/xlsx",as_of_date="2024-12-31").content)).active
    row=next(r for r in sheet.iter_rows(values_only=True) if r[1]=="1000")
    assert row[3]==125
    assert row[4]=="Assets"
