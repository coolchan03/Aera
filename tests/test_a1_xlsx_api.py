from io import BytesIO
from openpyxl import load_workbook
from tests.test_pl_year_columns import annual_books, _get, PL  # noqa: F401


def test_selected_year_workbook_matches_reports(client,annual_books):
    params=dict(columns='selected_years',years='2025,2022,2024',basis='cash')
    response=_get(client,PL+'/xlsx',**params)
    assert response.headers['content-type']=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    assert 'attachment' in response.headers['content-disposition']
    assert '.xlsx"' in response.headers['content-disposition']
    ws=load_workbook(BytesIO(response.content)).active
    assert [ws.cell(5,i).value for i in range(4,8)]==['2025','2022','2024','Total (selected)']
    sales=next(r for r in ws.iter_rows(min_row=6,values_only=True) if r[1]=='4000')
    assert sales[3:]==(275,None,125,400)
    net=next(r for r in ws.iter_rows(min_row=6,values_only=True) if r[2]=='Net Income')
    assert net[3:]==(275,0,125,400)
    desktop=client.get(PL+'/xlsx',params=params,headers={'X-Slowbooks-Desktop':'1'})
    assert desktop.status_code==200 and 'inline' in desktop.headers['content-disposition']
    assert client.get(PL+'/xlsx',params=dict(columns='selected_years',years='2024,2024')).status_code==422
