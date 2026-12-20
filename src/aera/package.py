"""Financial package: cover page, report table with footnote markers, footnotes and notes.
All source text is escaped; footnote references must resolve in both directions.

A package can be built from report rows and a saved snapshot (`package_from_report`), which ties
the figures to the exact snapshot and carries basis, company and period provenance into every
export format (CSV, HTML, XLSX and PDF). XLSX amount cells in the last column are numeric.
"""
import csv
import html
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from aera.export import ExportDependencyError
from aera.snapshots import BASES


class PackageError(ValueError):
    pass


@dataclass(frozen=True)
class Cover:
    title: str
    entity: str
    period: str
    prepared_by: str
    source_revision: int
    basis: str = ""

    def __post_init__(self):
        for name in ("title", "entity", "period"):
            if not getattr(self, name) or not getattr(self, name).strip():
                raise PackageError(f"cover {name} is required")
        if self.basis not in ("",) + BASES:
            raise PackageError(f"basis must be one of: {', '.join(BASES)}")


def _normalise_provenance(provenance):
    if provenance is None:
        return {}
    if not isinstance(provenance, dict):
        raise PackageError("package provenance must be a mapping")
    out = {}
    for key, value in provenance.items():
        if not isinstance(key, str) or not key.strip():
            raise PackageError("package provenance keys must be non-empty text")
        out[key] = value
    return out


def provenance_lines(provenance):
    """Deterministic (key, text) lines for a provenance mapping, including nested lists/maps."""
    if not provenance:
        return []
    lines = []

    def emit(prefix, value):
        if isinstance(value, dict):
            for key in sorted(value):
                emit(f"{prefix}.{key}" if prefix else str(key), value[key])
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value, start=1):
                emit(f"{prefix}[{index}]" if prefix else f"[{index}]", item)
        elif value is None:
            return
        elif isinstance(value, bool):
            lines.append((prefix, "true" if value else "false"))
        elif isinstance(value, (int, Decimal)):
            lines.append((prefix, str(value)))
        else:
            text = str(value)
            if text.strip():
                lines.append((prefix, text))

    for key in sorted(provenance):
        emit(str(key), provenance[key])
    return lines


@dataclass(frozen=True)
class FinancialPackage:
    cover: Cover
    rows: list           # first row is the header
    row_footnotes: dict  # row index (1-based into body rows, header is 0) -> tuple of footnote ids
    footnotes: dict      # id -> text
    notes: tuple = field(default=())
    provenance: dict = field(default_factory=dict)

    def __post_init__(self):
        if len(self.rows) < 2:
            raise PackageError("a package needs a header row and at least one data row")
        used = set()
        for row_index, ids in self.row_footnotes.items():
            if not 1 <= row_index < len(self.rows):
                raise PackageError(f"footnote on row {row_index}: only data rows 1..{len(self.rows) - 1} can carry footnotes")
            for footnote_id in ids:
                if footnote_id not in self.footnotes:
                    raise PackageError(f"row {row_index} references undefined footnote {footnote_id!r}")
                used.add(footnote_id)
        unused = sorted(set(self.footnotes) - used)
        if unused:
            raise PackageError(f"footnotes defined but never referenced: {', '.join(unused)}")
        if not isinstance(self.notes, tuple):
            object.__setattr__(self, "notes", tuple(self.notes))
        object.__setattr__(self, "provenance", _normalise_provenance(self.provenance))

    def footnote_order(self):
        order = []
        for row_index in sorted(self.row_footnotes):
            for footnote_id in self.row_footnotes[row_index]:
                if footnote_id not in order:
                    order.append(footnote_id)
        return order


def _cover_lines(cover):
    lines = [cover.title, cover.entity, cover.period, f"Prepared by {cover.prepared_by}",
             f"Source revision {cover.source_revision}"]
    if cover.basis:
        lines.append(f"Basis: {cover.basis}")
    return lines


def _provenance_pairs(provenance):
    return provenance_lines(provenance)


def package_to_html(pkg):
    e = html.escape
    out = ["<!DOCTYPE html><html><head><meta charset=\"utf-8\">",
           f"<title>{e(pkg.cover.title)}</title></head><body>",
           f"<section class=\"cover\"><h1>{e(pkg.cover.title)}</h1><h2>{e(pkg.cover.entity)}</h2>",
           f"<p>{e(pkg.cover.period)}</p><p>Prepared by {e(pkg.cover.prepared_by)}</p>",
           f"<p>Source revision {pkg.cover.source_revision}</p></section>"]
    if pkg.cover.basis:
        out.append(f"<p class=\"basis\">Basis: {e(pkg.cover.basis)}</p>")
    if pkg.provenance:
        out.append("<section class=\"provenance\"><h3>Provenance</h3><dl>")
        out += [f"<dt>{e(key)}</dt><dd>{e(value)}</dd>" for key, value in _provenance_pairs(pkg.provenance)]
        out.append("</dl></section>")
    out += ["<section class=\"report\"><table>",
            "<tr>" + "".join(f"<th>{e(str(c))}</th>" for c in pkg.rows[0]) + "</tr>"]
    for index, row in enumerate(pkg.rows[1:], start=1):
        marks = "".join(f"<sup>{e(i)}</sup>" for i in pkg.row_footnotes.get(index, ()))
        cells = []
        for column, value in enumerate(row):
            cells.append(f"<td>{e(str(value))}{marks if column == 1 else ''}</td>")
        out.append("<tr>" + "".join(cells) + "</tr>")
    out.append("</table></section>")
    if pkg.footnotes:
        out.append("<section class=\"footnotes\"><h3>Footnotes</h3><ol>")
        out += [f"<li><sup>{e(i)}</sup> {e(pkg.footnotes[i])}</li>" for i in pkg.footnote_order()]
        out.append("</ol></section>")
    if pkg.notes:
        out.append("<section class=\"notes\"><h3>Notes</h3><ol>")
        out += [f"<li>{e(n)}</li>" for n in pkg.notes]
        out.append("</ol></section>")
    out.append("</body></html>")
    return "\n".join(out)


def package_to_csv(pkg):
    """CSV with cover, basis, provenance, table rows, footnotes and notes. Standard CSV quoting."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["Cover"])
    for line in _cover_lines(pkg.cover):
        writer.writerow([line])
    if pkg.provenance:
        writer.writerow([])
        writer.writerow(["Provenance"])
        for key, value in _provenance_pairs(pkg.provenance):
            writer.writerow([key, value])
    writer.writerow([])
    writer.writerows(pkg.rows)
    if pkg.footnotes:
        writer.writerow([])
        writer.writerow(["Footnotes"])
        for note_id in pkg.footnote_order():
            writer.writerow([note_id, pkg.footnotes[note_id]])
    if pkg.notes:
        writer.writerow([])
        writer.writerow(["Notes"])
        for note in pkg.notes:
            writer.writerow([note])
    return buffer.getvalue()


def _amount_number(text):
    """Return a Decimal when text is a plain amount, else None. Used for numeric XLSX cells."""
    if not isinstance(text, str):
        return None
    candidate = text.strip()
    if not candidate:
        return None
    try:
        value = Decimal(candidate)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite():
        return None
    return value


def _append_xlsx_rows(sheet, rows):
    """Append rows; header stays text and numeric amount cells in the last column are numeric."""
    for index, row in enumerate(rows):
        values = []
        numeric_columns = []
        for column, value in enumerate(row):
            amount = _amount_number(value) if index > 0 and column == len(row) - 1 else None
            if amount is not None:
                values.append(float(amount))
                numeric_columns.append(column)
            else:
                values.append(value if value != "" else None)
        sheet.append(values)
        if numeric_columns:
            excel_row = sheet.max_row
            for column in numeric_columns:
                sheet.cell(row=excel_row, column=column + 1).number_format = "0.00"


def package_to_xlsx(pkg):
    """XLSX bytes: a Cover sheet (cover, provenance, footnotes, notes) and a Report sheet."""
    try:
        import openpyxl
    except ImportError as error:
        raise ExportDependencyError("openpyxl is required for XLSX export") from error
    wb = openpyxl.Workbook()
    cover_sheet = wb.active
    cover_sheet.title = "Cover"
    for line in _cover_lines(pkg.cover):
        cover_sheet.append([line])
    if pkg.provenance:
        cover_sheet.append([])
        cover_sheet.append(["Provenance"])
        for key, value in _provenance_pairs(pkg.provenance):
            cover_sheet.append([key, value])
    if pkg.footnotes:
        cover_sheet.append([])
        cover_sheet.append(["Footnotes"])
        for note_id in pkg.footnote_order():
            cover_sheet.append([note_id, pkg.footnotes[note_id]])
    if pkg.notes:
        cover_sheet.append([])
        cover_sheet.append(["Notes"])
        for note in pkg.notes:
            cover_sheet.append([note])
    report_sheet = wb.create_sheet("Report")
    _append_xlsx_rows(report_sheet, pkg.rows)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def package_to_pdf(pkg):
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as error:
        raise ExportDependencyError("reportlab is required for PDF export") from error
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(html.escape(str(text)), styles[style])
    story = [Spacer(1, 150), para(pkg.cover.title, "Title"), para(pkg.cover.entity, "Heading2"),
             para(pkg.cover.period), para(f"Prepared by {pkg.cover.prepared_by}"),
             para(f"Source revision {pkg.cover.source_revision}")]
    if pkg.cover.basis:
        story.append(para(f"Basis: {pkg.cover.basis}"))
    if pkg.provenance:
        story.append(para("Provenance", "Heading3"))
        story += [para(f"{key}: {value}") for key, value in _provenance_pairs(pkg.provenance)]
    story.append(PageBreak())
    body = [[para(c) for c in pkg.rows[0]]]
    for index, row in enumerate(pkg.rows[1:], start=1):
        marks = ",".join(pkg.row_footnotes.get(index, ()))
        cells = [para(c) for c in row]
        if marks:
            cells[1] = para(f"{row[1]} [{marks}]")
        body.append(cells)
    table = Table(body, repeatRows=1)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]))
    story.append(table)
    if pkg.footnotes:
        story.append(Spacer(1, 12))
        story.append(para("Footnotes", "Heading3"))
        story += [para(f"[{i}] {pkg.footnotes[i]}") for i in pkg.footnote_order()]
    if pkg.notes:
        story.append(para("Notes", "Heading3"))
        story += [para(f"{n}. {text}") for n, text in enumerate(pkg.notes, start=1)]
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=pkg.cover.title).build(story)
    return buffer.getvalue()


def _snapshot_info(snapshot):
    return {"source_revision": snapshot.source_revision,
            "definition_id": snapshot.definition_id,
            "definition_version": snapshot.definition_version,
            "definition_hash": snapshot.definition_hash,
            "snapshot_hash": snapshot.snapshot_hash,
            "basis": snapshot.basis,
            "company_id": snapshot.company_id,
            "period": snapshot.period}


def package_provenance(pkg, snapshot):
    """Tie a package to the saved snapshot it was built from; a mismatch is rejected."""
    if not snapshot.verify():
        raise PackageError("snapshot hash does not verify")
    if snapshot.source_revision != pkg.cover.source_revision:
        raise PackageError("package source revision does not match the snapshot")
    if snapshot.basis and pkg.cover.basis and snapshot.basis != pkg.cover.basis:
        raise PackageError("package basis does not match the snapshot")
    if snapshot.period and pkg.cover.period and snapshot.period != pkg.cover.period:
        raise PackageError("package period does not match the snapshot")
    info = _snapshot_info(snapshot)
    declared_company = pkg.provenance.get("company_id") if pkg.provenance else None
    if snapshot.company_id and declared_company and str(declared_company) != snapshot.company_id:
        raise PackageError("package company does not match the snapshot")
    if declared_company and not snapshot.company_id:
        info["company_id"] = str(declared_company)
    return info


def package_from_report(cover, rows, snapshot, *, row_footnotes=None, footnotes=None, notes=(),
                        basis=None):
    """Build a package from report rows and the saved snapshot they came from.

    rows may include the header (normal case) or equal the snapshot rows directly. The snapshot
    must verify, its revision/basis/company/period must agree with the cover and metadata, and the
    package figures must equal the snapshot rows exactly. Nothing is saved or changed.
    """
    if not snapshot.verify():
        raise PackageError("snapshot hash does not verify")
    if snapshot.source_revision != cover.source_revision:
        raise PackageError("package source revision does not match the snapshot")
    normalized = tuple(tuple(str(cell) for cell in row) for row in rows)
    if normalized == snapshot.rows:
        package_rows = [list(r) for r in normalized]
    elif len(normalized) > 1 and normalized[1:] == snapshot.rows:
        package_rows = [list(r) for r in normalized]
    else:
        raise PackageError("report rows do not match the snapshot rows")
    chosen_basis = basis or cover.basis or snapshot.basis
    if chosen_basis not in BASES:
        raise PackageError(f"basis must be one of: {', '.join(BASES)}")
    if snapshot.basis and chosen_basis != snapshot.basis:
        raise PackageError("package basis does not match the snapshot")
    if cover.basis and basis and cover.basis != basis:
        raise PackageError("package basis does not match the cover")
    if snapshot.period and cover.period != snapshot.period:
        raise PackageError("package period does not match the snapshot")
    chosen_cover = cover if cover.basis == chosen_basis else Cover(
        cover.title, cover.entity, cover.period, cover.prepared_by, cover.source_revision, chosen_basis)
    provisional = FinancialPackage(chosen_cover, package_rows, dict(row_footnotes or {}),
                                   dict(footnotes or {}), tuple(notes or ()), {})
    info = package_provenance(provisional, snapshot)
    info["basis"] = chosen_basis
    return FinancialPackage(chosen_cover, package_rows, dict(row_footnotes or {}),
                            dict(footnotes or {}), tuple(notes or ()), info)
