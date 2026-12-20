"""Multi-table financial package with one cover page and shared footnotes.

Values are rendered as the same strings in every format (HTML, CSV, XLSX and PDF), so each
format can be read back and compared cell by cell. Notes appear once on the cover sheet/page.
XLSX amount cells in the last column are numeric. Provenance from saved snapshots is carried
into every format when supplied.
"""
import csv
import html
import io
from dataclasses import dataclass, field

from aera.export import ExportDependencyError
from aera.package import Cover, _append_xlsx_rows, _cover_lines, _provenance_pairs
from aera.snapshots import BASES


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
    provenance: dict = field(default_factory=dict)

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
        if not isinstance(self.provenance, dict):
            raise BundleError("bundle provenance must be a mapping")
        object.__setattr__(self, "provenance", dict(self.provenance))

    def cover_lines(self):
        return _cover_lines(self.cover)

    def note_lines(self):
        return [(key, self.footnotes[key]) for key in sorted(self.footnotes)]

    def provenance_pairs(self):
        return _provenance_pairs(self.provenance)


def bundle_to_html(bundle):
    e = html.escape
    out = ["<!DOCTYPE html><html><head><meta charset=\"utf-8\">",
           f"<title>{e(bundle.cover.title)}</title></head><body>",
           "<section class=\"cover\">" + "".join(f"<p>{e(line)}</p>" for line in bundle.cover_lines()) + "</section>"]
    if bundle.provenance:
        out.append("<section class=\"provenance\"><h3>Provenance</h3><dl>")
        out += [f"<dt>{e(key)}</dt><dd>{e(value)}</dd>" for key, value in bundle.provenance_pairs()]
        out.append("</dl></section>")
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
    writer.writerow(["Cover"])
    for line in bundle.cover_lines():
        writer.writerow([line])
    if bundle.provenance:
        writer.writerow([])
        writer.writerow(["Provenance"])
        writer.writerows(bundle.provenance_pairs())
    for table in bundle.tables:
        writer.writerow([])
        writer.writerow([table.title])
        writer.writerows(table.rows)
    if bundle.footnotes:
        writer.writerow([])
        writer.writerow(["Notes"])
        writer.writerows(bundle.note_lines())
    return buffer.getvalue()


def bundle_to_xlsx(bundle):
    try:
        import openpyxl
    except ImportError as error:
        raise ExportDependencyError("openpyxl is required for XLSX export") from error
    wb = openpyxl.Workbook()
    cover = wb.active
    cover.title = "Cover"
    for line in bundle.cover_lines():
        cover.append([line])
    if bundle.provenance:
        cover.append([])
        cover.append(["Provenance"])
        for key, value in bundle.provenance_pairs():
            cover.append([key, value])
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
        _append_xlsx_rows(sheet, table.rows)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def bundle_to_pdf(bundle):
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table as PdfTable
    except ImportError as error:
        raise ExportDependencyError("reportlab is required for PDF export") from error
    styles = getSampleStyleSheet()
    e = html.escape
    story = [Paragraph(e(line), styles["Normal"]) for line in bundle.cover_lines()]
    if bundle.provenance:
        story.append(Paragraph("Provenance", styles["Heading2"]))
        story += [Paragraph(e(f"{key}: {value}"), styles["Normal"]) for key, value in bundle.provenance_pairs()]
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
    SimpleDocTemplate(buffer, pagesize=letter, title=bundle.cover.title).build(story)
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


def bundle_provenance(bundle, snapshots):
    """Tie a bundle to one or more saved snapshots; mismatch in hash/revision/basis/company/period fails."""
    if snapshots is None:
        snapshots = ()
    if not isinstance(snapshots, (list, tuple)):
        snapshots = (snapshots,)
    if not snapshots:
        raise BundleError("at least one saved snapshot is needed for provenance")
    company_ids = {s.company_id for s in snapshots if s.company_id}
    if len(company_ids) > 1:
        raise BundleError("snapshots come from different companies")
    company_id = next(iter(company_ids), "")
    declared_company = str(bundle.provenance.get("company_id") or "")
    if company_id and declared_company and declared_company != company_id:
        raise BundleError("bundle company does not match the snapshot")
    if declared_company and not company_id:
        company_id = declared_company
    infos = []
    for snapshot in snapshots:
        if not snapshot.verify():
            raise BundleError("snapshot hash does not verify")
        if snapshot.source_revision != bundle.cover.source_revision:
            raise BundleError("package source revision does not match the snapshot")
        if snapshot.basis and bundle.cover.basis and snapshot.basis != bundle.cover.basis:
            raise BundleError("package basis does not match the snapshot")
        if snapshot.period and bundle.cover.period and snapshot.period != bundle.cover.period:
            raise BundleError("package period does not match the snapshot")
        infos.append(_snapshot_info(snapshot))
    bases = {s.basis for s in snapshots if s.basis}
    basis = bundle.cover.basis or next(iter(bases), "accrual")
    return {"source_revision": bundle.cover.source_revision, "basis": basis,
            "company_id": company_id, "period": bundle.cover.period, "snapshots": infos}


def bundle_from_tables(cover, tables, footnotes=None, snapshots=None, *, basis=None, company_id=""):
    """Build a bundle from tables and the saved snapshots they came from.

    Each table is paired with the snapshot at the same index. A table may carry the header plus
    snapshot rows, or equal the snapshot rows directly. Snapshot hash, revision, basis, company and
    period checks are enforced before the bundle is returned.
    """
    if basis is not None and basis not in BASES:
        raise BundleError(f"basis must be one of: {', '.join(BASES)}")
    if cover.basis and basis and cover.basis != basis:
        raise BundleError("bundle basis does not match the cover")
    snapshots = tuple(snapshots or ())
    tables = tuple(tables)
    if snapshots and len(snapshots) != len(tables):
        raise BundleError("each table needs one matching snapshot")
    for table, snapshot in zip(tables, snapshots):
        if not snapshot.verify():
            raise BundleError("snapshot hash does not verify")
        if snapshot.source_revision != cover.source_revision:
            raise BundleError("package source revision does not match the snapshot")
        if not (table.rows == snapshot.rows or (len(table.rows) > 1 and table.rows[1:] == snapshot.rows)):
            raise BundleError(f"table {table.title!r} rows do not match the snapshot")
        if snapshot.period and cover.period != snapshot.period:
            raise BundleError("package period does not match the snapshot")
    chosen_basis = basis or cover.basis or (snapshots[0].basis if snapshots else "accrual")
    if chosen_basis not in BASES:
        raise BundleError(f"basis must be one of: {', '.join(BASES)}")
    for snapshot in snapshots:
        if snapshot.basis and chosen_basis != snapshot.basis:
            raise BundleError("bundle basis does not match the snapshot")
    chosen_cover = cover if cover.basis == chosen_basis else Cover(
        cover.title, cover.entity, cover.period, cover.prepared_by, cover.source_revision, chosen_basis)
    provisional = PackageBundle(chosen_cover, tables, dict(footnotes or {}),
                                {"company_id": company_id} if company_id else {})
    if snapshots:
        info = bundle_provenance(provisional, snapshots)
        info["basis"] = chosen_basis
        return PackageBundle(chosen_cover, tables, dict(footnotes or {}), info)
    return provisional
