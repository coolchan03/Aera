"""Financial package: cover page, report table with footnote markers, footnotes and notes.
All source text is escaped; footnote references must resolve in both directions."""
import html
import io
from dataclasses import dataclass, field

from aera.export import ExportDependencyError


class PackageError(ValueError):
    pass


@dataclass(frozen=True)
class Cover:
    title: str
    entity: str
    period: str
    prepared_by: str
    source_revision: int

    def __post_init__(self):
        for name in ("title", "entity", "period"):
            if not getattr(self, name) or not getattr(self, name).strip():
                raise PackageError(f"cover {name} is required")


@dataclass(frozen=True)
class FinancialPackage:
    cover: Cover
    rows: list           # first row is the header
    row_footnotes: dict  # row index (1-based into body rows, header is 0) -> tuple of footnote ids
    footnotes: dict      # id -> text
    notes: tuple = field(default=())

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

    def footnote_order(self):
        order = []
        for row_index in sorted(self.row_footnotes):
            for footnote_id in self.row_footnotes[row_index]:
                if footnote_id not in order:
                    order.append(footnote_id)
        return order


def package_to_html(pkg):
    e = html.escape
    out = ["<!DOCTYPE html><html><head><meta charset=\"utf-8\">",
           f"<title>{e(pkg.cover.title)}</title></head><body>",
           f"<section class=\"cover\"><h1>{e(pkg.cover.title)}</h1><h2>{e(pkg.cover.entity)}</h2>",
           f"<p>{e(pkg.cover.period)}</p><p>Prepared by {e(pkg.cover.prepared_by)}</p>",
           f"<p>Source revision {pkg.cover.source_revision}</p></section>",
           "<section class=\"report\"><table>",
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
             para(f"Source revision {pkg.cover.source_revision}"), PageBreak()]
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


def package_provenance(pkg, snapshot):
    """Tie a package to the saved snapshot it was built from; a mismatch is rejected."""
    if not snapshot.verify():
        raise PackageError("snapshot hash does not verify")
    if snapshot.source_revision != pkg.cover.source_revision:
        raise PackageError("package source revision does not match the snapshot")
    return {"source_revision": snapshot.source_revision,
            "definition_id": snapshot.definition_id,
            "definition_version": snapshot.definition_version,
            "definition_hash": snapshot.definition_hash,
            "snapshot_hash": snapshot.snapshot_hash}
