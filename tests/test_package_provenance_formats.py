"""M12 package provenance, all four formats, Unicode/escaping and numeric XLSX amounts."""
import csv
import io
import unittest

import openpyxl
from pypdf import PdfReader

from aera.export import ExportDependencyError
from aera.package import (Cover, FinancialPackage, PackageError, package_from_report, package_provenance,
                          package_to_csv, package_to_html, package_to_pdf, package_to_xlsx, provenance_lines)
from aera.package_bundle import (PackageBundle, Table, bundle_from_tables, bundle_provenance, bundle_to_csv,
                                 bundle_to_html, bundle_to_pdf, bundle_to_xlsx)
from aera.snapshots import ReportSnapshot, SnapshotError, make_snapshot

ROWS = [["Section", "Account", "Amount"], ["Income", "Ventes €", "500.00"],
        ["Expense", "Fees <b> & \"quoted\"", "-20.00"]]


def snapshot(**kw):
    base = dict(definition_id="def-q1", definition_version=2, definition_hash="h" * 64,
                source_revision=7, rows=ROWS[1:], basis="accrual", company_id="company-1",
                period="2026-Q1", notes=("Synthetic note",))
    base.update(kw)
    return make_snapshot(**base)


def cover(**kw):
    base = dict(title="Q1 <package>", entity="Synthetic & Co", period="2026-Q1",
                prepared_by="synthetic-preparer", source_revision=7, basis="accrual")
    base.update(kw)
    return Cover(**base)


class SnapshotMetadataTests(unittest.TestCase):
    def test_metadata_is_stored_and_hashed(self):
        first = snapshot()
        second = snapshot(period="2026-Q2")
        third = snapshot(basis="cash")
        self.assertEqual((first.basis, first.company_id, first.period, first.notes),
                         ("accrual", "company-1", "2026-Q1", ("Synthetic note",)))
        self.assertNotEqual(first.snapshot_hash, second.snapshot_hash)
        self.assertNotEqual(first.snapshot_hash, third.snapshot_hash)
        self.assertTrue(first.verify())

    def test_old_six_field_snapshot_still_verifies(self):
        # Build an old-style snapshot hash explicitly with the original six-field formula.
        import hashlib
        import json
        rows = (("Sales", "5.00"),)
        digest = hashlib.sha256(json.dumps(["def-1", 1, "h" * 64, 3, [list(rows[0])]],
                                           separators=(",", ":")).encode()).hexdigest()
        legacy = ReportSnapshot("def-1", 1, "h" * 64, 3, rows, digest)
        self.assertTrue(legacy.verify())
        self.assertEqual((legacy.basis, legacy.company_id, legacy.period, legacy.notes),
                         ("accrual", "", "", ()))

    def test_dict_round_trip_and_bad_basis(self):
        original = snapshot()
        restored = ReportSnapshot.from_dict(original.to_dict())
        self.assertEqual(restored, original)
        self.assertTrue(restored.verify())
        with self.assertRaises(SnapshotError):
            snapshot(basis="made-up")
        with self.assertRaises(SnapshotError):
            ReportSnapshot.from_dict({"definition_id": "x"})


class PackageBuilderTests(unittest.TestCase):
    def test_builds_from_rows_and_snapshot_with_provenance(self):
        snap = snapshot()
        pkg = package_from_report(cover(), ROWS, snap, notes=("Amounts in USD.",),
                                  footnotes={"f": "Synthetic footnote"}, row_footnotes={1: ("f",)})
        self.assertEqual(pkg.cover.basis, "accrual")
        self.assertEqual(pkg.provenance["snapshot_hash"], snap.snapshot_hash)
        self.assertEqual(pkg.provenance["company_id"], "company-1")
        self.assertEqual(pkg.provenance["period"], "2026-Q1")
        self.assertEqual(pkg.provenance["basis"], "accrual")

    def test_rows_must_match_the_snapshot(self):
        snap = snapshot()
        changed = [ROWS[0], ["Income", "Ventes €", "999.00"], ROWS[2]]
        with self.assertRaises(PackageError):
            package_from_report(cover(), changed, snap)

    def test_revision_period_company_and_basis_mismatches_are_refused(self):
        snap = snapshot()
        with self.assertRaises(PackageError):
            package_from_report(cover(source_revision=8), ROWS, snap)
        with self.assertRaises(PackageError):
            package_from_report(cover(period="2026-Q2"), ROWS, snap)
        with self.assertRaises(PackageError):
            package_from_report(cover(basis="cash"), ROWS, snap)
        pkg = package_from_report(cover(), ROWS, snap)
        bad_company = FinancialPackage(pkg.cover, pkg.rows, pkg.row_footnotes, pkg.footnotes,
                                       pkg.notes, {"company_id": "other-company"})
        with self.assertRaises(PackageError):
            package_provenance(bad_company, snap)

    def test_tampered_snapshot_is_refused(self):
        snap = snapshot()
        tampered = ReportSnapshot(snap.definition_id, snap.definition_version, snap.definition_hash,
                                  snap.source_revision, (("Net", "", "1.00"),), snap.snapshot_hash,
                                  snap.basis, snap.company_id, snap.period, snap.notes)
        with self.assertRaises(PackageError):
            package_from_report(cover(), ROWS, tampered)

    def test_provenance_lines_flatten_deterministically(self):
        lines = provenance_lines({"z": 1, "snapshots": [{"id": "a"}], "empty": ""})
        self.assertEqual(lines, [("snapshots[1].id", "a"), ("z", "1")])


class PackageFormatTests(unittest.TestCase):
    def build(self):
        snap = snapshot()
        return package_from_report(cover(), ROWS, snap, notes=("Amounts in USD & EUR.",),
                                   footnotes={"f": "One-time <setup> & fee."}, row_footnotes={2: ("f",)})

    def test_html_csv_and_pdf_carry_values_footnotes_provenance_and_escape_text(self):
        pkg = self.build()
        html_text = package_to_html(pkg)
        self.assertIn("Ventes €", html_text)
        self.assertIn("&lt;b&gt; &amp; &quot;quoted&quot;", html_text)
        self.assertIn("company-1", html_text)
        self.assertIn("Basis: accrual", html_text)
        self.assertNotIn("<b>", html_text)
        parsed = list(csv.reader(io.StringIO(package_to_csv(pkg))))
        flat = {cell for row in parsed for cell in row}
        self.assertIn("Ventes €", flat)
        self.assertIn("Fees <b> & \"quoted\"", flat)
        self.assertIn("company-1", flat)
        self.assertIn("One-time <setup> & fee.", flat)
        pdf_text = "".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(package_to_pdf(pkg))).pages)
        self.assertIn("Ventes €", pdf_text)
        self.assertIn("company-1", pdf_text)
        self.assertIn("One-time <setup> & fee.", pdf_text)

    def test_xlsx_has_numeric_amounts_and_metadata(self):
        data = package_to_xlsx(self.build())
        wb = openpyxl.load_workbook(io.BytesIO(data))
        self.assertEqual(wb.sheetnames, ["Cover", "Report"])
        report = wb["Report"]
        self.assertEqual(report["C2"].value, 500)
        self.assertEqual(report["C3"].value, -20)
        self.assertEqual(report["C2"].number_format, "0.00")
        cover_values = {str(c.value) for row in wb["Cover"].iter_rows() for c in row if c.value is not None}
        self.assertIn("company-1", cover_values)
        self.assertIn("One-time <setup> & fee.", cover_values)

    def test_xlsx_fails_closed_without_openpyxl(self):
        from unittest import mock
        import sys
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            with self.assertRaises(ExportDependencyError):
                package_to_xlsx(self.build())


class BundleProvenanceTests(unittest.TestCase):
    def tables(self):
        return (Table("Income", tuple(ROWS)),)

    def test_bundle_from_tables_carries_provenance_to_every_format(self):
        snap = snapshot()
        bundle = bundle_from_tables(cover(), self.tables(), {}, (snap,))
        self.assertEqual(bundle.provenance["basis"], "accrual")
        self.assertEqual(bundle.provenance["company_id"], "company-1")
        self.assertIn("company-1", bundle_to_html(bundle))
        self.assertIn("company-1", bundle_to_csv(bundle))
        pdf_text = "".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(bundle_to_pdf(bundle))).pages)
        self.assertIn("company-1", pdf_text)
        wb = openpyxl.load_workbook(io.BytesIO(bundle_to_xlsx(bundle)))
        values = {str(c.value) for row in wb["Cover"].iter_rows() for c in row if c.value is not None}
        self.assertIn("company-1", values)
        self.assertEqual(wb["Income"]["C2"].value, 500)

    def test_bundle_refuses_mismatched_rows_snapshot_and_count(self):
        snap = snapshot()
        bad_rows = Table("Income", (ROWS[0], ["Income", "Ventes €", "1.00"], ROWS[2]))
        with self.assertRaises(Exception):
            bundle_from_tables(cover(), (bad_rows,), {"f": "x"}, (snap,))
        with self.assertRaises(Exception):
            bundle_from_tables(cover(), self.tables(), {"f": "x"}, (snap, snapshot()))
        with self.assertRaises(Exception):
            bundle_provenance(PackageBundle(cover(source_revision=8), self.tables()), (snap,))
        tampered = ReportSnapshot(snap.definition_id, snap.definition_version, snap.definition_hash,
                                  snap.source_revision, snap.rows, snap.snapshot_hash, "cash",
                                  snap.company_id, snap.period, snap.notes)
        with self.assertRaises(Exception):
            bundle_provenance(PackageBundle(cover(), self.tables()), (tampered,))


if __name__ == "__main__":
    unittest.main()
