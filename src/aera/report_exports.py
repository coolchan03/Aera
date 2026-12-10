"""Deterministic text exports for verified report snapshots."""
import csv
import hashlib
from html import escape
import io
import json
import re
from datetime import date
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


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
    rows.append(("income_account", "income_amount"))
    rows.extend((str(account_id), str(report.income_summary[account_id]))
                for account_id in sorted(report.income_summary))
    rows.extend((str(classification), str(report.cash_flow_summary[classification]))
                for classification in sorted(report.cash_flow_summary))
    rows.extend((account_type, account_id, amount)
                for account_type in sorted(report.balance_sheet)
                for account_id, amount in sorted(report.balance_sheet[account_type].items()))
    for label, columns in (("annual", report.annual_columns), ("monthly", report.monthly_columns),
                           ("quarterly", report.quarterly_columns)):
        rows.append((label, "period", "account_id", "amount"))
        rows.extend((label, period, account_id, columns[period][account_id])
                    for period in sorted(columns) for account_id in sorted(columns[period]))
    for group, accounts in sorted(report.grouped_columns.items()):
        rows.extend(("grouped", " / ".join(group), account_id, accounts[account_id])
                    for account_id in sorted(accounts))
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


def export_pdf(report):
    """Return a deterministic, single-page PDF report without external dependencies."""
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

    def pdf_text(value):
        return value.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")

    commands = [b"BT", b"/F1 10 Tf", b"50 750 Td"]
    for index, line in enumerate(lines):
        if index:
            commands.append(b"0 -16 Td")
        commands.append(b"(" + pdf_text(line) + b") Tj")
    commands.append(b"ET")
    stream = b"\n".join(commands) + b"\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"endstream",
    ]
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


def export_package(report, *, notes=()):
    """Return a deterministic ZIP package containing every report format.

    The manifest is the package-level source of truth for the report snapshot,
    while notes are retained as caller-supplied review context.
    """
    if not isinstance(notes, (tuple, list)) or any(not isinstance(note, str) for note in notes):
        raise ValueError("Report notes must be a sequence of strings.")
    files = {
        "report.csv": export_csv(report).encode("utf-8"),
        "report.html": export_html(report).encode("utf-8"),
        "report.xlsx": export_xlsx(report),
        "report.pdf": export_pdf(report),
    }
    manifest = {
        "format": "aera-report-package/1",
        "basis": report.basis,
        "generation": report.generation,
        "book_hash": report.book_hash,
        "period_start": report.period_start.isoformat() if report.period_start else None,
        "period_end": report.period_end.isoformat() if report.period_end else None,
        "notes": list(notes),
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
                        "period_end", "notes", "files"}
            if set(manifest) != required:
                raise ValueError("Report package manifest is incomplete.")
            if (manifest["basis"] not in {"cash", "accrual", "tax"} or
                    type(manifest["generation"]) is not int or manifest["generation"] < 0 or
                    not isinstance(manifest["book_hash"], str) or
                    not re.fullmatch(r"[0-9a-f]{64}", manifest["book_hash"]) or
                    not isinstance(manifest["notes"], list) or
                    any(not isinstance(note, str) for note in manifest["notes"])):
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
