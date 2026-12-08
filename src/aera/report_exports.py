"""Deterministic text exports for verified report snapshots."""
import csv
from html import escape
import io
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def export_csv(report):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("basis", report.basis))
    writer.writerow(("generation", report.generation))
    writer.writerow(("book_hash", report.book_hash))
    writer.writerow(())
    writer.writerow(("account_id", "trial_balance"))
    for account_id in sorted(report.trial_balance):
        writer.writerow((account_id, report.trial_balance[account_id]))
    return output.getvalue()


def export_html(report):
    rows = "".join(
        f"<tr><td>{escape(str(account_id))}</td><td>{escape(str(amount))}</td></tr>"
        for account_id, amount in sorted(report.trial_balance.items())
    )
    return (
        "<!doctype html><meta charset=\"utf-8\">"
        f"<p>Basis: {escape(report.basis)}; generation: {report.generation}; "
        f"book: {escape(report.book_hash)}</p>"
        "<table><thead><tr><th>Account</th><th>Trial balance</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def export_xlsx(report):
    """Return a deterministic minimal XLSX workbook for a report snapshot."""
    rows = [
        ("basis", report.basis),
        ("generation", str(report.generation)),
        ("book_hash", report.book_hash),
        (),
        ("account_id", "trial_balance"),
    ]
    rows.extend((str(account_id), str(report.trial_balance[account_id]))
                for account_id in sorted(report.trial_balance))

    def cell(value, column, row_number):
        text = escape(str(value), quote=True)
        return (f'<c r="{column}{row_number}" t="inlineStr"><is><t>{text}</t>'
                "</is></c>")

    sheet_rows = []
    for row_number, row in enumerate(rows, start=1):
        cells = "".join(cell(value, chr(ord("A") + index), row_number)
                         for index, value in enumerate(row))
        sheet_rows.append(f'<row r="{row_number}">{cells}</row>')
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>')
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Report" sheetId="1" r:id="rId1"/></sheets></workbook>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/></Relationships>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                 'Target="xl/workbook.xml"/></Relationships>')
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                     '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                     '</Types>')
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, content in (("[Content_Types].xml", content_types),
                              ("_rels/.rels", root_rels),
                              ("xl/workbook.xml", workbook),
                              ("xl/_rels/workbook.xml.rels", rels),
                              ("xl/worksheets/sheet1.xml", sheet)):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, content.encode("utf-8"))
    return output.getvalue()
