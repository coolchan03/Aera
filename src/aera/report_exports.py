"""Deterministic text exports for verified report snapshots."""
import csv
import hashlib
from html import escape
import io
import json
import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


@dataclass(frozen=True)
class ReportFootnote:
    source_id: str
    text: str

    def __post_init__(self):
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("Footnote source ID is required.")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("Footnote text is required.")
        object.__setattr__(self, "source_id", self.source_id.strip())
        object.__setattr__(self, "text", self.text.strip())


def _package_entry(archive, name, content):
    info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    archive.writestr(info, content)


def export_csv(report):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("basis", report.basis))
    writer.writerow(("generation", report.generation))
    writer.writerow(("book_hash", report.book_hash))
    writer.writerow(("period_start", report.period_start.isoformat() if report.period_start else ""))
    writer.writerow(("period_end", report.period_end.isoformat() if report.period_end else ""))
    writer.writerow(())
    writer.writerow(("account_id", "trial_balance"))
    for account_id in sorted(report.trial_balance):
        writer.writerow((account_id, report.trial_balance[account_id]))
    writer.writerow(())
    writer.writerow(("income_account", "income_amount"))
    for account_id in sorted(report.income_summary):
        writer.writerow((account_id, report.income_summary[account_id]))
    writer.writerow(())
    writer.writerow(("cash_flow_class", "cash_flow_amount"))
    for classification in sorted(report.cash_flow_summary):
        writer.writerow((classification, report.cash_flow_summary[classification]))
    writer.writerow(())
    writer.writerow(("balance_sheet_type", "account_id", "amount"))
    for account_type in sorted(report.balance_sheet):
        for account_id in sorted(report.balance_sheet[account_type]):
            writer.writerow((account_type, account_id, report.balance_sheet[account_type][account_id]))
    for label, columns in (("annual", report.annual_columns), ("monthly", report.monthly_columns),
                           ("quarterly", report.quarterly_columns)):
        writer.writerow(())
        writer.writerow((f"{label}_period", "account_id", "amount"))
        for period in sorted(columns):
            for account_id in sorted(columns[period]):
                writer.writerow((period, account_id, columns[period][account_id]))
    if report.grouped_columns:
        writer.writerow(())
        writer.writerow(("group", "account_id", "amount"))
        for group, accounts in sorted(report.grouped_columns.items()):
            for account_id in sorted(accounts):
                writer.writerow((" / ".join(group), account_id, accounts[account_id]))
    writer.writerow(())
    writer.writerow(("source_id", "posted_on", "account_id", "amount"))
    for row in report.general_ledger:
        writer.writerow((row["source_id"], row["posted_on"], row["account_id"], row["amount"]))
    return output.getvalue()


def export_html(report):
    rows = "".join(
        f"<tr><td>{escape(str(account_id))}</td><td>{escape(str(amount))}</td></tr>"
        for account_id, amount in sorted(report.trial_balance.items())
    )
    cash_rows = "".join(
        f"<tr><td>{escape(str(classification))}</td><td>{escape(str(amount))}</td></tr>"
        for classification, amount in sorted(report.cash_flow_summary.items())
    )
    income_rows = "".join(
        f"<tr><td>{escape(str(account_id))}</td><td>{escape(str(amount))}</td></tr>"
        for account_id, amount in sorted(report.income_summary.items())
    )
    balance_rows = "".join(
        f"<tr><td>{escape(str(account_type))}</td><td>{escape(str(account_id))}</td>"
        f"<td>{escape(str(amount))}</td></tr>"
        for account_type in sorted(report.balance_sheet)
        for account_id, amount in sorted(report.balance_sheet[account_type].items())
    )
    period_tables = []
    for label, columns in (("annual", report.annual_columns), ("monthly", report.monthly_columns),
                           ("quarterly", report.quarterly_columns)):
        period_rows = "".join(
            f"<tr><td>{escape(str(period))}</td><td>{escape(str(account_id))}</td>"
            f"<td>{escape(str(amount))}</td></tr>"
            for period in sorted(columns) for account_id, amount in sorted(columns[period].items())
        )
        period_tables.append(
            f"<h2>{escape(label.title())}</h2><table><thead><tr><th>Period</th><th>Account</th>"
            f"<th>Amount</th></tr></thead><tbody>{period_rows}</tbody></table>"
        )
    period_tables = "".join(period_tables)
    grouped_table = ""
    if report.grouped_columns:
        grouped_rows = "".join(
            f"<tr><td>{escape(' / '.join(group))}</td><td>{escape(str(account_id))}</td>"
            f"<td>{escape(str(amount))}</td></tr>"
            for group, accounts in sorted(report.grouped_columns.items())
            for account_id, amount in sorted(accounts.items()))
        grouped_table = ("<h2>Grouped</h2><table><thead><tr><th>Group</th><th>Account</th>"
                         f"<th>Amount</th></tr></thead><tbody>{grouped_rows}</tbody></table>")
    ledger_rows = "".join(
        f"<tr><td>{escape(row['source_id'])}</td><td>{escape(row['posted_on'])}</td>"
        f"<td>{escape(row['account_id'])}</td><td>{escape(row['amount'])}</td></tr>"
        for row in report.general_ledger
    )
    return (
        "<!doctype html><meta charset=\"utf-8\">"
        f"<p>Basis: {escape(report.basis)}; generation: {report.generation}; "
        f"Period: {escape(report.period_start.isoformat() if report.period_start else '')} to "
        f"{escape(report.period_end.isoformat() if report.period_end else '')}; "
        f"book: {escape(report.book_hash)}</p>"
        "<table><thead><tr><th>Account</th><th>Trial balance</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        "<h2>Income</h2><table><thead><tr><th>Account</th><th>Amount</th></tr></thead>"
        f"<tbody>{income_rows}</tbody></table>"
        "<table><thead><tr><th>Cash-flow class</th><th>Amount</th></tr></thead>"
        f"<tbody>{cash_rows}</tbody></table>"
        "<table><thead><tr><th>Balance-sheet type</th><th>Account</th><th>Amount</th></tr></thead>"
        f"<tbody>{balance_rows}</tbody></table>"
        f"{period_tables}"
        f"{grouped_table}"
        "<table><thead><tr><th>Source</th><th>Date</th><th>Account</th><th>Amount</th></tr></thead>"
        f"<tbody>{ledger_rows}</tbody></table>"
    )


def export_xlsx(report):
    """Return a deterministic minimal XLSX workbook for a report snapshot."""
    rows = [
        ("basis", report.basis),
        ("generation", str(report.generation)),
        ("book_hash", report.book_hash),
        ("period_start", report.period_start.isoformat() if report.period_start else ""),
        ("period_end", report.period_end.isoformat() if report.period_end else ""),
        (),
        ("account_id", "trial_balance"),
    ]
    rows.extend((str(account_id), str(report.trial_balance[account_id]))
                for account_id in sorted(report.trial_balance))
    rows.extend(((), ("income_account", "income_amount")))
    rows.extend((str(account_id), str(report.income_summary[account_id]))
                for account_id in sorted(report.income_summary))
    rows.extend(((), ("cash_flow_class", "cash_flow_amount")))
    rows.extend((str(classification), str(report.cash_flow_summary[classification]))
                for classification in sorted(report.cash_flow_summary))
    rows.extend(((), ("balance_sheet_type", "account_id", "amount")))
    rows.extend((account_type, account_id, amount)
                for account_type in sorted(report.balance_sheet)
                for account_id, amount in sorted(report.balance_sheet[account_type].items()))
    for label, columns in (("annual", report.annual_columns), ("monthly", report.monthly_columns),
                           ("quarterly", report.quarterly_columns)):
        rows.extend(((), (label, "period", "account_id", "amount")))
        rows.extend((label, period, account_id, columns[period][account_id])
                    for period in sorted(columns) for account_id in sorted(columns[period]))
    if report.grouped_columns:
        rows.extend(((), ("grouped", "group", "account_id", "amount")))
    for group, accounts in sorted(report.grouped_columns.items()):
        rows.extend(("grouped", " / ".join(group), account_id, accounts[account_id])
                    for account_id in sorted(accounts))
    rows.extend(((), ("source_id", "posted_on", "account_id", "amount")))
    rows.extend((row["source_id"], row["posted_on"], row["account_id"], row["amount"])
                for row in report.general_ledger)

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


def export_pdf(report, *, notes=(), footnotes=(), include_cover=False):
    """Return a deterministic, paginated PDF report without external dependencies."""
    if not isinstance(notes, (tuple, list)) or any(not isinstance(note, str) for note in notes):
        raise ValueError("Report notes must be a sequence of strings.")
    if not isinstance(footnotes, (tuple, list)) or any(
            not isinstance(item, ReportFootnote) for item in footnotes):
        raise ValueError("Report footnotes must be a sequence of ReportFootnote records.")
    if type(include_cover) is not bool:
        raise ValueError("PDF cover selection must be a boolean.")
    source_ids = {row["source_id"] for row in report.general_ledger}
    if any(item.source_id not in source_ids for item in footnotes):
        raise ValueError("Every statement footnote must reference a source in the report.")
    lines = [f"Aera Report - Basis: {report.basis}",
             f"Generation: {report.generation}",
             f"Period: {report.period_start.isoformat() if report.period_start else ''} to "
             f"{report.period_end.isoformat() if report.period_end else ''}",
             f"Book hash: {report.book_hash}",
             "", "Account                         Trial balance"]
    lines.extend(f"{account_id} {report.trial_balance[account_id]}"
                 for account_id in sorted(report.trial_balance))
    lines.extend(["", "Income  Account  Amount"])
    lines.extend(f"{account_id} {report.income_summary[account_id]}"
                 for account_id in sorted(report.income_summary))
    lines.extend(["", "Cash-flow class                  Amount"])
    lines.extend(f"{classification} {report.cash_flow_summary[classification]}"
                 for classification in sorted(report.cash_flow_summary))
    lines.extend(["", "Balance-sheet type  Account  Amount"])
    lines.extend(f"{account_type} {account_id} {report.balance_sheet[account_type][account_id]}"
                 for account_type in sorted(report.balance_sheet)
                 for account_id in sorted(report.balance_sheet[account_type]))
    for label, columns in (("Annual", report.annual_columns), ("Monthly", report.monthly_columns),
                           ("Quarterly", report.quarterly_columns)):
        lines.extend(["", f"{label} period  Account  Amount"])
        lines.extend(f"{period} {account_id} {columns[period][account_id]}"
                     for period in sorted(columns) for account_id in sorted(columns[period]))
    if report.grouped_columns:
        lines.extend(["", "Grouped  Account  Amount"])
        lines.extend(f"{' / '.join(group)} {account_id} {accounts[account_id]}"
                     for group, accounts in sorted(report.grouped_columns.items())
                     for account_id in sorted(accounts))
    lines.extend(["", "Source  Date  Account  Amount"])
    lines.extend(f"{row['source_id']} {row['posted_on']} {row['account_id']} {row['amount']}"
                 for row in report.general_ledger)
    if footnotes:
        lines.extend(["", "Statement footnotes"])
        lines.extend(f"[{item.source_id}] {item.text}" for item in footnotes)

    def pdf_text(value):
        return value.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")

    cover = []
    if include_cover:
        cover = ["Aera Financial Report Package", "", f"Basis: {report.basis}",
                 f"Generation: {report.generation}",
                 f"Period: {report.period_start.isoformat() if report.period_start else ''} to "
                 f"{report.period_end.isoformat() if report.period_end else ''}",
                 f"Book hash: {report.book_hash}", "", "Review notes"]
        cover.extend(notes or ("No review notes supplied.",))
    pages = ([cover] if cover else []) + [lines[index:index + 44]
                                         for index in range(0, len(lines), 44)]
    page_ids = [3 + index * 2 for index in range(len(pages))]
    font_id = 3 + 2 * len(pages)
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               (f"<< /Type /Pages /Kids [{ ' '.join(f'{page_id} 0 R' for page_id in page_ids) }] "
                f"/Count {len(pages)} >>").encode("ascii")]
    for index, page_lines in enumerate(pages):
        commands = [b"BT", b"/F1 10 Tf", b"50 750 Td"]
        for line_index, line in enumerate(page_lines):
            if line_index:
                commands.append(b"0 -16 Td")
            commands.append(b"(" + pdf_text(line) + b") Tj")
        commands.append(b"ET")
        stream = b"\n".join(commands) + b"\n"
        page_id = page_ids[index]
        content_id = page_id + 1
        objects.extend([
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
             f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
             f"/Contents {content_id} 0 R >>").encode("ascii"),
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"endstream",
        ])
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend((f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
                   f"startxref\n{xref_offset}\n%%EOF\n").encode("ascii"))
    return bytes(output)


def verify_export_matches_report(format_name, content, report):
    """Parse an export and tie its statements, periods and source rows to a snapshot."""
    if not isinstance(format_name, str) or format_name not in {"csv", "html", "xlsx", "pdf"}:
        raise ValueError("Unsupported report export format.")
    expected = {
        "trial_balance": [(str(account), str(amount))
                          for account, amount in sorted(report.trial_balance.items())],
        "income": [(str(account), str(amount))
                   for account, amount in sorted(report.income_summary.items())],
        "cash_flow": [(str(kind), str(amount))
                      for kind, amount in sorted(report.cash_flow_summary.items())],
        "balance_sheet": [(str(kind), str(account), str(amount))
                           for kind in sorted(report.balance_sheet)
                           for account, amount in sorted(report.balance_sheet[kind].items())],
        "annual": [(str(period), str(account), str(amount))
                   for period in sorted(report.annual_columns)
                   for account, amount in sorted(report.annual_columns[period].items())],
        "monthly": [(str(period), str(account), str(amount))
                    for period in sorted(report.monthly_columns)
                    for account, amount in sorted(report.monthly_columns[period].items())],
        "quarterly": [(str(period), str(account), str(amount))
                      for period in sorted(report.quarterly_columns)
                      for account, amount in sorted(report.quarterly_columns[period].items())],
        "grouped": [(" / ".join(group), str(account), str(amount))
                    for group, accounts in sorted(report.grouped_columns.items())
                    for account, amount in sorted(accounts.items())],
        "ledger": [(str(row["source_id"]), str(row["posted_on"]),
                    str(row["account_id"]), str(row["amount"]))
                   for row in report.general_ledger],
    }
    csv_headers = {
        "trial_balance": ("account_id", "trial_balance"),
        "income": ("income_account", "income_amount"),
        "cash_flow": ("cash_flow_class", "cash_flow_amount"),
        "balance_sheet": ("balance_sheet_type", "account_id", "amount"),
        "annual": ("annual_period", "account_id", "amount"),
        "monthly": ("monthly_period", "account_id", "amount"),
        "quarterly": ("quarterly_period", "account_id", "amount"),
        "grouped": ("group", "account_id", "amount"),
        "ledger": ("source_id", "posted_on", "account_id", "amount"),
    }
    try:
        if format_name == "csv":
            text = content.decode("utf-8-sig") if isinstance(content, bytes) else content
            rows = list(csv.reader(io.StringIO(text, newline="")))
            metadata = [("basis", report.basis), ("generation", str(report.generation)),
                        ("book_hash", report.book_hash),
                        ("period_start", report.period_start.isoformat() if report.period_start else ""),
                        ("period_end", report.period_end.isoformat() if report.period_end else "")]
            if rows[:5] != [list(row) for row in metadata]:
                raise ValueError("CSV export provenance does not match the report snapshot.")
            actual = {name: [tuple(row) for row in _csv_section(rows, header)]
                      for name, header in csv_headers.items()
                      if name != "grouped" or expected["grouped"]}
        elif format_name == "html":
            text = content.decode("utf-8") if isinstance(content, bytes) else content
            parser = _ExportTableParser()
            parser.feed(text)
            if len(parser.tables) < 8:
                raise ValueError("HTML export is missing report tables.")
            table_sections = ["trial_balance", "income", "cash_flow", "balance_sheet",
                              "annual", "monthly", "quarterly"]
            if expected["grouped"]:
                table_sections.append("grouped")
            table_sections.append("ledger")
            if len(parser.tables) != len(table_sections):
                raise ValueError("HTML export contains an unexpected report table.")
            actual = {name: [tuple(row) for row in table[1:]]
                      for name, table in zip(table_sections, parser.tables)}
            expected_headers = {
                "trial_balance": [("Account", "Trial balance")],
                "income": [("Account", "Amount")],
                "cash_flow": [("Cash-flow class", "Amount")],
                "balance_sheet": [("Balance-sheet type", "Account", "Amount")],
                "annual": [("Period", "Account", "Amount")],
                "monthly": [("Period", "Account", "Amount")],
                "quarterly": [("Period", "Account", "Amount")],
                "grouped": [("Group", "Account", "Amount")],
                "ledger": [("Source", "Date", "Account", "Amount")],
            }
            for name in table_sections:
                actual[name] = [tuple(parser.tables[table_sections.index(name)][0])] + actual[name]
                expected[name] = expected_headers[name] + expected[name]
            html_metadata = (f"Basis: {report.basis}; generation: {report.generation}; "
                             f"Period: {report.period_start.isoformat() if report.period_start else ''} to "
                             f"{report.period_end.isoformat() if report.period_end else ''}; "
                             f"book: {report.book_hash}")
            if html_metadata not in " ".join(parser.document_text):
                raise ValueError("HTML export provenance does not match the report snapshot.")
        elif format_name == "xlsx":
            with ZipFile(io.BytesIO(content)) as archive:
                root = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            rows = []
            for row in root.findall(".//x:sheetData/x:row", namespace):
                values = []
                for cell in row.findall("x:c", namespace):
                    inline = cell.find("x:is/x:t", namespace)
                    numeric = cell.find("x:v", namespace)
                    values.append(inline.text if inline is not None and inline.text is not None
                                  else numeric.text if numeric is not None and numeric.text is not None
                                  else "")
                rows.append(values)
            metadata = [["basis", report.basis], ["generation", str(report.generation)],
                        ["book_hash", report.book_hash],
                        ["period_start", report.period_start.isoformat() if report.period_start else ""],
                        ["period_end", report.period_end.isoformat() if report.period_end else ""]]
            if rows[:5] != metadata:
                raise ValueError("XLSX export provenance does not match the report snapshot.")
            xlsx_headers = {
                "trial_balance": ("account_id", "trial_balance"),
                "income": ("income_account", "income_amount"),
                "cash_flow": ("cash_flow_class", "cash_flow_amount"),
                "balance_sheet": ("balance_sheet_type", "account_id", "amount"),
                "annual": ("annual", "period", "account_id", "amount"),
                "monthly": ("monthly", "period", "account_id", "amount"),
                "quarterly": ("quarterly", "period", "account_id", "amount"),
                "grouped": ("grouped", "group", "account_id", "amount"),
                "ledger": ("source_id", "posted_on", "account_id", "amount"),
            }
            actual = {name: [tuple(row) for row in _xlsx_section(rows, header)]
                      for name, header in xlsx_headers.items()
                      if name != "grouped" or expected["grouped"]}
            for label in ("annual", "monthly", "quarterly"):
                expected[label] = [(label, *row) for row in expected[label]]
            expected["grouped"] = [("grouped", *row) for row in expected["grouped"]]
        else:
            from pypdf import PdfReader
            raw = content if isinstance(content, bytes) else content.encode("latin-1")
            reader = PdfReader(io.BytesIO(raw))
            lines = [re.sub(r"\s+", " ", line).strip()
                     for page in reader.pages for line in (page.extract_text() or "").splitlines()]
            pdf_rows = {"trial_balance": expected["trial_balance"], "income": expected["income"],
                        "cash_flow": expected["cash_flow"],
                        "balance_sheet": expected["balance_sheet"],
                        "annual": expected["annual"], "monthly": expected["monthly"],
                        "quarterly": expected["quarterly"], "grouped": expected["grouped"],
                        "ledger": expected["ledger"]}
            actual_lines = [_pdf_line(line) for line in lines]
            pdf_headers = {
                "trial_balance": "Account Trial balance", "income": "Income Account Amount",
                "cash_flow": "Cash-flow class Amount",
                "balance_sheet": "Balance-sheet type Account Amount",
                "annual": "Annual period Account Amount", "monthly": "Monthly period Account Amount",
                "quarterly": "Quarterly period Account Amount", "grouped": "Grouped Account Amount",
                "ledger": "Source Date Account Amount",
            }
            section_names = [name for name in pdf_headers
                             if name != "grouped" or expected["grouped"]]
            indexes = {name: actual_lines.index(_pdf_line(pdf_headers[name])) for name in section_names}
            footnotes_index = (actual_lines.index("Statement footnotes")
                               if "Statement footnotes" in actual_lines else len(actual_lines))
            ordered_indexes = sorted((index, name) for name, index in indexes.items())
            actual = {}
            for position, (start, name) in enumerate(ordered_indexes):
                end = (ordered_indexes[position + 1][0] if position + 1 < len(ordered_indexes)
                       else footnotes_index)
                actual[name] = [line for line in actual_lines[start + 1:end] if line]
            expected_metadata = [f"Aera Report - Basis: {report.basis}",
                                 f"Generation: {report.generation}",
                                 f"Period: {report.period_start.isoformat() if report.period_start else ''} to "
                                 f"{report.period_end.isoformat() if report.period_end else ''}",
                                 f"Book hash: {report.book_hash}"]
            if any(_pdf_line(value) not in actual_lines for value in expected_metadata):
                raise ValueError("PDF export provenance does not match the report snapshot.")
            expected = {name: [_pdf_line(" ".join(row)) for row in pdf_rows[name]]
                        for name in section_names}
    except (OSError, UnicodeError, csv.Error, KeyError, IndexError, TypeError,
            ElementTree.ParseError) as error:
        raise ValueError(f"{format_name.upper()} report export is invalid.") from error
    if format_name != "pdf" and actual != {name: expected[name] for name in actual}:
        raise ValueError(f"{format_name.upper()} export does not match the report snapshot.")
    if format_name == "pdf":
        if actual != expected:
            raise ValueError("PDF export does not match the report snapshot.")
    return {"format": format_name,
            "trial_balance_accounts": len(report.trial_balance),
            "ledger_sources": len(report.general_ledger),
            "sections": tuple(actual)}


def _csv_section(rows, header):
    try:
        index = rows.index(list(header))
    except ValueError as error:
        raise ValueError("CSV export is missing a required report section.") from error
    result = []
    for row in rows[index + 1:]:
        if not row:
            break
        result.append(row)
    return result


def _xlsx_section(rows, header):
    try:
        index = rows.index(list(header))
    except ValueError as error:
        raise ValueError("XLSX export is missing a required report section.") from error
    result = []
    for row in rows[index + 1:]:
        if not row:
            break
        result.append(row)
    return result


def _pdf_line(value):
    return re.sub(r"\s+", " ", value.encode("cp1252", "replace").decode("cp1252")).strip()


class _ExportTableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.document_text = []
        self._table = None
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._table = []
            self.tables.append(self._table)
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        self.document_text.append(data)
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self._cell is not None:
            self._row.append("".join(self._cell))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self._table.append(self._row)
            self._row = None
        elif tag == "table":
            self._table = None


def export_package(report, *, notes=(), footnotes=()):
    """Return a deterministic ZIP package containing every report format.

    The manifest is the package-level source of truth for the report snapshot,
    while notes are retained as caller-supplied review context.
    """
    if not isinstance(notes, (tuple, list)) or any(not isinstance(note, str) for note in notes):
        raise ValueError("Report notes must be a sequence of strings.")
    if not isinstance(footnotes, (tuple, list)) or any(
            not isinstance(item, ReportFootnote) for item in footnotes):
        raise ValueError("Report footnotes must be a sequence of ReportFootnote records.")
    source_ids = {row["source_id"] for row in report.general_ledger}
    if any(item.source_id not in source_ids for item in footnotes):
        raise ValueError("Every statement footnote must reference a source in the report.")
    files = {
        "report.csv": export_csv(report).encode("utf-8"),
        "report.html": export_html(report).encode("utf-8"),
        "report.xlsx": export_xlsx(report),
        "report.pdf": export_pdf(report, notes=notes, footnotes=footnotes,
                                 include_cover=True),
    }
    manifest = {
        "format": "aera-report-package/1",
        "basis": report.basis,
        "generation": report.generation,
        "book_hash": report.book_hash,
        "period_start": report.period_start.isoformat() if report.period_start else None,
        "period_end": report.period_end.isoformat() if report.period_end else None,
        "notes": list(notes),
        "footnotes": [{"source_id": item.source_id, "text": item.text}
                      for item in footnotes],
        "files": {name: hashlib.sha256(content).hexdigest()
                  for name, content in files.items()},
    }
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        _package_entry(archive, "manifest.json", (json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"))
        for name, content in files.items():
            _package_entry(archive, name, content)
    return output.getvalue()


def verify_package(package):
    """Validate a report package manifest and return its canonical metadata."""
    if not isinstance(package, bytes) or not package:
        raise ValueError("A nonempty report package is required.")
    try:
        with ZipFile(io.BytesIO(package)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            if not isinstance(manifest, dict) or manifest.get("format") != "aera-report-package/1":
                raise ValueError("Report package format is unsupported.")
            required = {"format", "basis", "generation", "book_hash", "period_start",
                        "period_end", "notes", "footnotes", "files"}
            if set(manifest) != required:
                raise ValueError("Report package manifest is incomplete.")
            if (manifest["basis"] not in {"cash", "accrual", "tax"} or
                    type(manifest["generation"]) is not int or manifest["generation"] < 0 or
                    not isinstance(manifest["book_hash"], str) or
                    not re.fullmatch(r"[0-9a-f]{64}", manifest["book_hash"]) or
                    not isinstance(manifest["notes"], list) or
                    any(not isinstance(note, str) for note in manifest["notes"]) or
                    not isinstance(manifest["footnotes"], list) or
                    any(not isinstance(item, dict) or set(item) != {"source_id", "text"} or
                        not isinstance(item["source_id"], str) or not item["source_id"].strip() or
                        not isinstance(item["text"], str) or not item["text"].strip()
                        for item in manifest["footnotes"])):
                raise ValueError("Report package manifest metadata is invalid.")
            for key in ("period_start", "period_end"):
                if manifest[key] is not None and not isinstance(manifest[key], str):
                    raise ValueError("Report package period metadata is invalid.")
            if manifest["period_start"] is not None or manifest["period_end"] is not None:
                if manifest["period_start"] is None or manifest["period_end"] is None:
                    raise ValueError("Report package period metadata is incomplete.")
                try:
                    start = date.fromisoformat(manifest["period_start"])
                    end = date.fromisoformat(manifest["period_end"])
                except ValueError as error:
                    raise ValueError("Report package period metadata is invalid.") from error
                if start > end:
                    raise ValueError("Report package period metadata is reversed.")
            files = manifest.get("files")
            if not isinstance(files, dict) or not files:
                raise ValueError("Report package file hashes are missing.")
            expected_members = {"manifest.json", "report.csv", "report.html",
                                "report.xlsx", "report.pdf"}
            member_names = archive.namelist()
            if (len(member_names) != len(set(member_names)) or
                    set(member_names) != expected_members):
                raise ValueError("Report package members are incomplete or unexpected.")
            for name, expected in files.items():
                if not isinstance(name, str) or not isinstance(expected, str):
                    raise ValueError("Report package file hashes are invalid.")
                actual = hashlib.sha256(archive.read(name)).hexdigest()
                if actual != expected:
                    raise ValueError(f"Report package member hash mismatch: {name}.")
            if set(files) != expected_members - {"manifest.json"}:
                raise ValueError("Report package members are incomplete.")
            return manifest
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as error:
        if isinstance(error, ValueError) and str(error).startswith("Report package"):
            raise
        raise ValueError("Report package is invalid.") from error


def verify_package_matches_report(package, report):
    """Verify package provenance, footnote sources, and deterministic reproduction."""
    manifest = verify_package(package)
    expected_period_start = report.period_start.isoformat() if report.period_start else None
    expected_period_end = report.period_end.isoformat() if report.period_end else None
    if (manifest["basis"], manifest["generation"], manifest["book_hash"],
            manifest["period_start"], manifest["period_end"]) != (
            report.basis, report.generation, report.book_hash,
            expected_period_start, expected_period_end):
        raise ValueError("Report package provenance does not match the supplied snapshot.")
    source_ids = {row["source_id"] for row in report.general_ledger}
    if any(item["source_id"] not in source_ids for item in manifest["footnotes"]):
        raise ValueError("Report package footnote source is absent from the supplied snapshot.")
    footnotes = tuple(ReportFootnote(item["source_id"], item["text"])
                      for item in manifest["footnotes"])
    with ZipFile(io.BytesIO(package)) as archive:
        for format_name, member in (("csv", "report.csv"), ("html", "report.html"),
                                    ("xlsx", "report.xlsx"), ("pdf", "report.pdf")):
            verify_export_matches_report(format_name, archive.read(member), report)
    expected = export_package(report, notes=tuple(manifest["notes"]), footnotes=footnotes)
    if package != expected:
        raise ValueError("Report package contents cannot be reproduced from the supplied snapshot.")
    return manifest
