"""Professional, typed Excel rendition of existing P&L export rows.

No calculations are recomputed. The canonical P&L CSV renderer supplies the
same hierarchy, signs, periods, basis and totals used by existing reports.
"""
import csv
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
import re

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MONEY_FORMAT = '#,##0.00;(#,##0.00);"–"'
PERCENT_FORMAT = '0.0%;(0.0%);"–"'
# Excel retains 15 significant decimal digits. Keep larger cent amounts as
# explicit text and report the limitation instead of silently rounding them.
NUMERIC_LIMIT = Decimal('10000000000000')


def _text(cell, value):
    if ILLEGAL_CHARACTERS_RE.search(value):
        raise ValueError('Report text contains a character Excel cannot store; use CSV for the complete text')
    if len(value)>32767:
        raise ValueError('Report text exceeds Excel cell length; use CSV for the complete text')
    cell.value = value
    cell.data_type = 's'  # even user-supplied text beginning with '=' is inert


def _amount(cell, value, percent=False):
    if not value:
        return False
    try:
        raw = value[:-1] if percent and value.endswith('%') else value
        if percent and not value.endswith('%'):
            raise InvalidOperation
        if not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?',raw):
            raise InvalidOperation
        d=Decimal(raw)
    except InvalidOperation:
        # A legacy oversized Decimal can be emitted in exponent notation.
        # Preserve finite values only; malformed financial cells fail closed.
        try:
            original=Decimal(value)
        except InvalidOperation as exc:
            raise ValueError('Unexpected financial amount in report export') from exc
        if not original.is_finite() or percent or abs(original)<NUMERIC_LIMIT:
            raise ValueError('Unexpected financial amount in report export')
        _text(cell,value)
        return True
    if not d.is_finite() or abs(d) >= NUMERIC_LIMIT or len(d.normalize().as_tuple().digits)>15:
        _text(cell,value)
        return True
    cell.value=d/100 if percent else d
    cell.number_format=PERCENT_FORMAT if percent else MONEY_FORMAT
    return False


def _statement_workbook(csv_text: str, sheet_title: str, trailing_text: int = 0) -> bytes:
    """Convert a wide P&L export to XLSX, preserving account codes as text."""
    rows=list(csv.reader(StringIO(csv_text.lstrip('\ufeff'))))
    if len(rows)>1048576:
        raise ValueError('Report exceeds the Excel worksheet row limit; use CSV')
    if len(rows)<5 or [r[0] if r else '' for r in rows[:3]]!=['Company','Report','Period']:
        raise ValueError('Unexpected financial report preamble')
    header=rows[4]
    if (header[:3]!=['Section','Account number','Account name'] or len(header)<4+trailing_text
            or len(header)>64+trailing_text or (trailing_text and header[-1]!="Type")):
        raise ValueError('Unexpected financial report column layout')
    if any(len(r)!=len(header) for r in rows[5:]):
        raise ValueError('Financial report row width does not match its header')
    wb=Workbook(); ws=wb.active; ws.title=sheet_title
    ws.sheet_view.showGridLines=False
    n=len(header)
    last_amount=n-trailing_text
    # Simple grayscale/navy financial document theme; no app accent colors.
    ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=n)
    _text(ws.cell(1,1),rows[0][1]);ws.cell(1,1).font=Font(name='Calibri',size=16,bold=True,color='20364F')
    ws.merge_cells(start_row=2,start_column=1,end_row=2,end_column=n)
    _text(ws.cell(2,1),rows[1][1]);ws.cell(2,1).font=Font(name='Calibri',size=14,bold=True,color='20364F')
    ws.merge_cells(start_row=3,start_column=1,end_row=3,end_column=n)
    _text(ws.cell(3,1),rows[2][1]);ws.cell(3,1).alignment=Alignment(wrap_text=True,vertical='center')
    ws.row_dimensions[3].height=30
    for col,name in enumerate(header,1):
        c=ws.cell(5,col);_text(c,name);c.font=Font(name='Calibri',bold=True,color='FFFFFF');c.fill=PatternFill('solid',fgColor='31465B');c.alignment=Alignment(horizontal='right' if 4<=col<=last_amount else 'left',wrap_text=True,vertical='center')
    ws.row_dimensions[5].height=30
    overflow=0
    for row_no,row in enumerate(rows[5:],6):
        total=not row[1] and bool(row[2]) and any(row[3:last_amount])
        final=row_no==len(rows)
        for col,value in enumerate(row,1):
            c=ws.cell(row_no,col)
            if col<=3 or col>last_amount:
                if value: _text(c,value)
                c.alignment=Alignment(horizontal='left',vertical='top')
            else:
                overflow+=_amount(c,value,percent=header[col-1]=='% Change')
                c.alignment=Alignment(horizontal='right',vertical='top')
            c.font=Font(name='Calibri',size=11,bold=total or final,color='182B3D')
            if total or final:
                c.fill=PatternFill('solid',fgColor='DCE5EC' if final else 'F1F4F6')
                c.border=Border(top=Side(style='thin',color='AAB9C4'))
    if overflow:
        ws.merge_cells(start_row=4,start_column=1,end_row=4,end_column=n)
        _text(ws.cell(4,1),f'Precision notice: {overflow} value(s) exceed Excel’s 15-digit numeric precision and are preserved as text.')
        ws.cell(4,1).font=Font(italic=True,color='805400');ws.cell(4,1).alignment=Alignment(wrap_text=True);ws.row_dimensions[4].height=28
    ws.column_dimensions['A'].width=23
    ws.column_dimensions['B'].width=17
    ws.column_dimensions['C'].width=46
    for col in range(4,n+1): ws.column_dimensions[get_column_letter(col)].width=18
    ws.freeze_panes='D6'
    ws.print_title_rows='1:5'
    ws.print_options.horizontalCentered=True
    ws.sheet_properties.pageSetUpPr.fitToPage=True
    ws.page_setup.orientation='landscape' if n>5 else 'portrait'
    ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
    ws.print_area=f'A1:{get_column_letter(n)}{max(ws.max_row,5)}'
    ws.oddFooter.center.text='Page &P of &N'
    out=BytesIO();wb.save(out);return out.getvalue()

def profit_loss_workbook(csv_text: str) -> bytes:
    return _statement_workbook(csv_text, "Profit and Loss")


def balance_sheet_workbook(csv_text: str) -> bytes:
    return _statement_workbook(csv_text, "Balance Sheet", trailing_text=1)
