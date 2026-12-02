"""One canonical table for the analysis screen, CSV, XLSX and native PDFs."""
import csv
import io
from decimal import Decimal

from app.services.csv_export import _csv_safe

MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def notes_for(report):
    notes = list(report['notes'])
    periods = report.get('periods', [])
    for ratio in report.get('ratios', []):
        suffix = '%' if ratio['kind'] == 'percent' else 'x'
        for p, value in zip(periods, ratio['values']):
            notes.append(f'{p["label"]}: {ratio["label"]}: '+('Unavailable' if value is None else value+suffix))
    return notes


def _text_csv(value):
    value = str(value or '')
    # Include whitespace-prefixed formulas, and keep user account codes text.
    if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')):
        return "'"+value
    return _csv_safe(value)


def _display(value, kind, currency='USD'):
    if value is None:
        return ''
    if kind == 'percent':
        return value+'%'
    if kind == 'count':
        return value
    d = Decimal(value)
    return ('-' if d < 0 else '')+('$' if currency == 'USD' else currency+' ')+f'{abs(d):,.2f}'


def forecast_evidence_tables(report):
    """Structured source appendix; same exact home-currency values as JSON.

    Named journal obligations have no stable document ID in the native aging
    reader. Keep that cell blank rather than constructing a fictitious ID.
    """
    if report.get('kind') != 'cash-forecast':
        return []
    tables = [
        ('Opening bank evidence', [('Account ID','text'), ('Account number','text'),
            ('Account name','text'), ('Ledger balance','money')],
            [[a['account_id'],a['account_number'],a['name'],a['amount']] for a in report['opening_accounts']]),
        ('Control reconciliation', [('Measure','text'), ('Receivables','money'), ('Payables','money')],
            [[label, report['reconciliation']['receivables'][key], report['reconciliation']['payables'][key]]
             for key,label in [('ledger','Accrual ledger'), ('gross','Open obligations'), ('credits','Available credits'),
                               ('net','Net source evidence'), ('difference','Unexplained difference'),
                               ('scheduled','Scheduled within horizon'), ('deferred','Beyond horizon'), ('unused','Unused credits')]])
    ]
    if report.get('source_items') is not None:
        for side,title in [('receivables','Receivable evidence'), ('payables','Payable evidence')]:
            fields = [('party_id','Billing contact ID','text'), ('party_name','Billing contact','text'),
                      ('source_kind','Source type','text'), ('source_id','Source ID','text'),
                      ('reference','Source reference','text'), ('due_date','Due / entry date','text'),
                      ('scheduled_date','Modeled date','text'), ('gross','Open amount','money'),
                      ('credit_offset','Credit offset','money'), ('modeled_amount','Modeled amount','money'),
                      ('week','Forecast week','text')]
            rows = [[i.get(k) if k!='week' else (i.get(k) or 'Beyond horizon') for k,_,_ in fields]
                    for i in report['source_items'][side]]
            tables.append((title, [(label,kind) for _,label,kind in fields], rows))
    return tables


def csv_text(report, company):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(['Company', _text_csv(company)])
    writer.writerow(['Report', _text_csv(report['title'])])
    writer.writerow(['Period', _text_csv(report['period'])])
    for note in notes_for(report):
        writer.writerow(['Note', _text_csv(note)])
    writer.writerow([])
    writer.writerow(['Account number', 'Account'] + [_text_csv(c['label']) for c in report['columns']])
    for r in report['rows']:
        cells = []
        for c, value in zip(report['columns'], r['cells']):
            if value is None:
                cells.append('')
            elif c['kind'] == 'percent':
                cells.append(value+'%')
            else:
                cells.append(Decimal(value))
        writer.writerow([_text_csv(r['account_number']), _text_csv(r['label'])]+cells)
    for title, headers, data in forecast_evidence_tables(report):
        writer.writerow([])
        writer.writerow([_text_csv(title)])
        writer.writerow([_text_csv(label) for label,_ in headers])
        for values in data:
            writer.writerow([Decimal(v) if kind=='money' and v is not None else _text_csv(v)
                             for (_,kind),v in zip(headers,values)])
    return stream.getvalue()


def workbook(report, company):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    book = Workbook()
    ws = book.active
    ws.title = 'Financial analysis'
    width = len(report['columns'])+2
    header_fill = PatternFill('solid', fgColor='23354A')
    subtotal_fill = PatternFill('solid', fgColor='E9EDF2')
    border = Border(top=Side(style='thin', color='99A6B4'))
    money_fmt = '#,##0.00;[Red](#,##0.00);0.00'
    precision_warnings = []

    def text(cell, value):
        cell.value = ILLEGAL_CHARACTERS_RE.sub('', str(value or ''))[:32767]
        cell.data_type = 's'  # never interpret supplied text as a formula

    for i, value in enumerate((company, report['title'], report['period']), 1):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=width)
        text(ws.cell(i, 1), value)
        ws.cell(i, 1).font = Font(bold=i != 3, size=14 if i == 2 else 11)
        ws.cell(i, 1).alignment = Alignment(wrap_text=True, vertical='center')
    ws.row_dimensions[3].height = 32
    headers = ['Account number', 'Account']+[c['label'] for c in report['columns']]
    for i, value in enumerate(headers, 1):
        cell = ws.cell(5, i)
        text(cell, value)
        cell.fill = header_fill
        cell.font = Font(color='FFFFFF', bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical='center', horizontal='left' if i <= 2 else 'right')
    ws.row_dimensions[5].height = 36
    for index, r in enumerate(report['rows'], 6):
        text(ws.cell(index, 1), r['account_number'])
        text(ws.cell(index, 2), r['label'])
        ws.cell(index, 2).alignment = Alignment(wrap_text=True, vertical='top')
        for offset, (c, value) in enumerate(zip(report['columns'], r['cells']), 3):
            cell = ws.cell(index, offset)
            if value is None:
                continue
            d = Decimal(value)
            if c['kind'] == 'percent':
                d /= 100
            # Excel stores at most 15 significant decimal digits. Keep an
            # exact textual amount rather than silently losing cents.
            if len(d.normalize().as_tuple().digits) > 15:
                text(cell, value+('%' if c['kind'] == 'percent' else ''))
                precision_warnings.append(f'{get_column_letter(offset)}{index}')
            else:
                cell.value = d
                cell.number_format = '0.00%' if c['kind'] == 'percent' else ('0' if c['kind'] == 'count' else money_fmt)
            cell.alignment = Alignment(horizontal='right', vertical='top')
        if r['kind'] in ('heading', 'subtotal', 'grand-total'):
            for cell in ws[index]:
                cell.font = Font(bold=True)
                cell.fill = subtotal_fill
                if r['kind'] != 'heading':
                    cell.border = border
    ws.column_dimensions['A'].width = 16
    ws.column_dimensions['B'].width = 42
    for i in range(3, width+1):
        ws.column_dimensions[get_column_letter(i)].width = 20
    ws.freeze_panes = 'C6'
    ws.sheet_view.showGridLines = False
    ws.print_title_rows = '1:5'
    ws.print_title_cols = 'A:B'
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1 if width <= 10 else 0
    ws.page_setup.fitToHeight = 0
    for title, headers, rows in forecast_evidence_tables(report):
        sheet = book.create_sheet(title)
        for c,(label,kind) in enumerate(headers,1):
            cell = sheet.cell(1,c)
            text(cell,label);cell.fill=header_fill;cell.font=Font(color='FFFFFF',bold=True)
            cell.alignment=Alignment(wrap_text=True,vertical='center')
            sheet.column_dimensions[get_column_letter(c)].width=32 if 'name' in label.lower() or 'contact' == label.lower().split()[-1] else 20
        sheet.row_dimensions[1].height=32
        for n,values in enumerate(rows,2):
            for c,((_,kind),value) in enumerate(zip(headers,values),1):
                cell=sheet.cell(n,c)
                if kind=='money' and value is not None:
                    d=Decimal(value)
                    if len(d.normalize().as_tuple().digits)>15:
                        text(cell,value);precision_warnings.append(f'{title}!{get_column_letter(c)}{n}')
                    else:
                        cell.value=d;cell.number_format=money_fmt
                elif value is not None:
                    text(cell,value)
        sheet.freeze_panes='A2'
        sheet.auto_filter.ref=sheet.dimensions
        sheet.sheet_view.showGridLines=False
        sheet.print_title_rows='1:1'
        sheet.page_setup.orientation='landscape'
    note_sheet = book.create_sheet('Report notes')
    text(note_sheet.cell(1, 1), 'Report notes and assumptions')
    note_sheet.cell(1, 1).font = Font(bold=True, size=14)
    notes = notes_for(report)
    if precision_warnings:
        notes.append(f'{len(precision_warnings)} value(s) exceed Excel precision and are stored as exact text: '+', '.join(precision_warnings[:100]))
    for i, note in enumerate(notes, 3):
        text(note_sheet.cell(i, 1), note)
        note_sheet.cell(i, 1).alignment = Alignment(wrap_text=True, vertical='top')
        note_sheet.row_dimensions[i].height = max(32, min(160, 16*((len(note)+99)//100+1)))
    note_sheet.column_dimensions['A'].width = 110
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def pdf_sections(report):
    """Split by full period groups, at most eight figure columns per page."""
    cols, groups = report['columns'], []
    for i, c in enumerate(cols):
        if not groups or cols[groups[-1][0]]['group'] != c['group']:
            groups.append([])
        groups[-1].append(i)
    pages, current = [], []
    for group in groups:
        if current and len(current)+len(group) > 8:
            pages.append(current)
            current = []
        current.extend(group)
    if current:
        pages.append(current)
    sections = []
    for idx in pages:
        rows = []
        for r in report['rows']:
            label = ' '.join(x for x in (r['account_number'], r['label']) if x)
            data = {'cells': [label]+[_display(r['cells'][i], cols[i]['kind'], report.get('currency', 'USD')) for i in idx]}
            if r['kind'] == 'heading':
                data['style'] = 'group'
            elif r['kind'] in ('subtotal', 'grand-total'):
                data['style'] = r['kind']
            rows.append(data)
        section = {'title': report['title'], 'period': report['period'],
                   'columns': ['Account']+[cols[i]['label'] for i in idx], 'rows': rows}
        if len(pages) > 1:
            section['period'] += f' | columns {idx[0]+1}-{idx[-1]+1} of {len(cols)}'
        # Repeat key assumptions on every page, including the basis warning.
        section['note'] = ' | '.join(notes_for(report))
        sections.append(section)
    for title, headers, rows in forecast_evidence_tables(report)[:2]:
        sections.append({'title':title,'period':report['period'],
                         'columns':[name for name,_ in headers],
                         'rows':[{'cells':[_display(v,kind,report.get('currency','USD')) if kind=='money' else str(v if v is not None else '')
                                           for (_,kind),v in zip(headers,values)]} for values in rows],
                         'note':'Dated accrual ledger and native open-document reconciliation; this is scenario source evidence, not bank-statement reconciliation.'})
    return sections
