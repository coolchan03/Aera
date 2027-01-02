"""Multi-table financial package with one cover page and shared footnotes.

Values are rendered as the same strings in every format (HTML, CSV, XLSX and PDF), so each
format can be read back and compared cell by cell. Notes appear once on the cover sheet/page.
"""
import csv
import html
import io
from dataclasses import dataclass, field

from aera.export import _runs_as_formula
from aera.package import Cover


class BundleError(ValueError):
    pass


@dataclass(frozen=True)
class Table:
    title: str
    rows: tuple  # first row is the header; every row has the same width
    footnotes: tuple = ()

    def __post_init__(self):
        if not isinstance(self.title, str) or not self.title.strip():
            raise BundleError("table title is required")
        rows = tuple(tuple(str(c) for c in row) for row in self.rows)
        if len(rows) < 2:
            raise BundleError(f"table {self.title!r} needs a header and at least one row")
        if len({len(r) for r in rows}) != 1:
            raise BundleError(f"table {self.title!r} has ragged rows")
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "footnotes", tuple(self.footnotes))


@dataclass(frozen=True)
class PackageBundle:
    cover: Cover
    tables: tuple
    footnotes: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.tables:
            raise BundleError("a package needs at least one table")
        used = set()
        for table in self.tables:
            for note in table.footnotes:
                if note not in self.footnotes:
                    raise BundleError(f"table {table.title!r} references undefined footnote {note!r}")
                used.add(note)
        unused = sorted(set(self.footnotes) - used)
        if unused:
            raise BundleError(f"footnotes defined but never referenced: {', '.join(unused)}")

    def cover_lines(self):
        c = self.cover
        return [c.title, c.entity, c.period, f"Prepared by {c.prepared_by}",
                f"Source revision {c.source_revision}"]

    def note_lines(self):
        return [(key, self.footnotes[key]) for key in sorted(self.footnotes)]


def bundle_to_html(bundle):
    e = html.escape
    out = ["<!DOCTYPE html><html><head><meta charset=\"utf-8\">",
           f"<title>{e(bundle.cover.title)}</title></head><body>",
           "<section class=\"cover\">" + "".join(f"<p>{e(line)}</p>" for line in bundle.cover_lines()) + "</section>"]
    for table in bundle.tables:
        out.append(f"<section class=\"report\"><h2>{e(table.title)}</h2><table>")
        out.append("<tr>" + "".join(f"<th>{e(c)}</th>" for c in table.rows[0]) + "</tr>")
        for row in table.rows[1:]:
            out.append("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>")
        out.append("</table></section>")
    if bundle.footnotes:
        out.append("<section class=\"notes\"><h3>Notes</h3><ul>")
        out += [f"<li>{e(key)}: {e(text)}</li>" for key, text in bundle.note_lines()]
        out.append("</ul></section>")
    out.append("</body></html>")
    return "\n".join(out)


def bundle_to_csv(bundle):
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    write = lambda row: writer.writerow(["'" + v if _runs_as_formula(v) else v for v in row])
    for line in bundle.cover_lines():
        write([line])
    for table in bundle.tables:
        write([])
        write([table.title])
        for row in table.rows:
            write(row)
    if bundle.footnotes:
        write([])
        write(["Notes"])
        for note in bundle.note_lines():
            write(note)
    return buffer.getvalue()


def bundle_to_xlsx(bundle):
    try:
        import openpyxl
    except ImportError as error:
        from aera.export import ExportDependencyError
        raise ExportDependencyError("openpyxl is required for XLSX export") from error
    wb = openpyxl.Workbook()
    cover = wb.active
    cover.title = "Cover"
    for line in bundle.cover_lines():
        cover.append([line])
    if bundle.footnotes:
        cover.append([])
        cover.append(["Notes"])
        for key, text in bundle.note_lines():
            cover.append([key, text])
    used_titles = set()
    for table in bundle.tables:
        name = table.title[:31]
        if name in used_titles:
            raise BundleError(f"duplicate sheet name {name!r}")
        used_titles.add(name)
        sheet = wb.create_sheet(name)
        for row in table.rows:
            sheet.append(list(row))
    for sheet in wb.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.data_type = "s"  # shown as typed, never calculated
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def bundle_to_pdf(bundle):
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table as PdfTable
    styles = getSampleStyleSheet()
    e = html.escape
    story = [Paragraph(e(line), styles["Normal"]) for line in bundle.cover_lines()]
    for table in bundle.tables:
        story.append(PageBreak())
        story.append(Paragraph(e(table.title), styles["Heading2"]))
        data = [[Paragraph(e(c), styles["Normal"]) for c in row] for row in table.rows]
        story.append(PdfTable(data))
        story.append(Spacer(1, 12))
    if bundle.footnotes:
        story.append(PageBreak())
        story.append(Paragraph("Notes", styles["Heading2"]))
        for key, text in bundle.note_lines():
            story.append(Paragraph(e(f"{key}: {text}"), styles["Normal"]))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter).build(story)
    return buffer.getvalue()
