import unittest
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from aera.report_exports import (ReportFootnote, export_csv, export_html, export_package,
                                 export_pdf, export_xlsx, verify_package,
                                 verify_package_matches_report, verify_export_matches_report)
import csv
import io
import json
from aera.reports import ReportEngine, SourcePosting
from datetime import date
from pypdf import PdfReader


class ReportExportTests(unittest.TestCase):
    def setUp(self):
        self.report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "source", "cash", "operating"),
             SourcePosting("payable", "LIABILITY", "-40.00", date(2026, 1, 1), "bill", "cash")),
            basis="cash", generation=2, book_hash="a" * 64)

    def test_csv_export_contains_provenance_and_quoted_values(self):
        output = export_csv(self.report)
        self.assertIn("basis,cash", output)
        self.assertIn("generation,2", output)
        self.assertIn("period_start,", output)
        self.assertIn("cash,100.00", output)
        self.assertIn("operating,100.00", output)
        self.assertIn("ASSET,cash,100.00", output)
        self.assertIn("source,2026-01-01,cash,100.00", output)
        self.assertIn("2026,cash,100.00", output)

    def test_all_exports_include_income_summary(self):
        income_report = ReportEngine().build(
            (SourcePosting("sales", "INCOME", "125.00", date(2026, 1, 1), "sale", "cash"),),
            basis="cash", generation=2, book_hash="a" * 64)
        csv_output = export_csv(income_report)
        self.assertIn("income_account,income_amount", csv_output)
        self.assertIn("sales,125.00", csv_output)
        self.assertIn("Income", export_html(income_report))
        with ZipFile(BytesIO(export_xlsx(income_report))) as archive:
            self.assertIn("income_account", archive.read("xl/worksheets/sheet1.xml").decode("utf-8"))
        self.assertIn(b"Income", export_pdf(income_report))

    def test_html_export_escapes_account_ids(self):
        output = export_html(self.report)
        self.assertIn("<table>", output)
        self.assertIn("cash", output)
        self.assertNotIn("<script", output.lower())
        self.assertIn("operating", output)
        self.assertIn("payable", output)
        self.assertIn("source", output)
        self.assertIn("Annual", output)
        self.assertIn("Period:", output)

    def test_xlsx_export_contains_provenance_and_trial_balance(self):
        output = export_xlsx(self.report)
        with ZipFile(BytesIO(output)) as archive:
            sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn("basis", sheet)
        self.assertIn("cash", sheet)
        self.assertIn("100.00", sheet)
        self.assertIn("book_hash", sheet)
        self.assertIn("operating", sheet)
        self.assertIn("payable", sheet)
        self.assertIn("source", sheet)
        self.assertIn("2026", sheet)
        self.assertIn("period_start", sheet)

    def test_pdf_export_contains_provenance_and_trial_balance(self):
        output = export_pdf(self.report)
        self.assertTrue(output.startswith(b"%PDF-1.4"))
        self.assertIn(b"Basis: cash", output)
        self.assertIn(b"cash 100.00", output)
        self.assertIn(b"operating 100.00", output)
        self.assertIn(b"payable -40.00", output)
        self.assertIn(b"source 2026-01-01 cash 100.00", output)
        self.assertIn(b"2026 cash 100.00", output)
        self.assertIn(b"Period:", output)
        self.assertIn(b"%%EOF", output)

    def test_package_contains_all_formats_and_shared_manifest(self):
        output = export_package(self.report, notes=("Reviewed by accountant", "Draft package"))
        with ZipFile(BytesIO(output)) as archive:
            self.assertEqual(sorted(archive.namelist()), [
                "manifest.json", "report.csv", "report.html", "report.pdf", "report.xlsx"])
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["format"], "aera-report-package/1")
            self.assertEqual(manifest["generation"], 2)
            self.assertEqual(manifest["book_hash"], "a" * 64)
            self.assertEqual(manifest["notes"], ["Reviewed by accountant", "Draft package"])
            self.assertEqual(set(manifest["files"]), {"report.csv", "report.html", "report.xlsx", "report.pdf"})
            for name, digest in manifest["files"].items():
                import hashlib
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)
            self.assertIn(b"Basis: cash", archive.read("report.pdf"))
        self.assertEqual(verify_package(output)["generation"], 2)

    def test_exports_retain_grouped_columns(self):
        report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "10.00", date(2026, 1, 1), "sales",
                           "cash", dimensions={"department": "sales"}),),
            basis="cash", generation=1, book_hash="a" * 64, group_by=("department",))
        self.assertIn("sales,cash,10.00", export_csv(report))
        self.assertIn("Grouped", export_html(report))
        with ZipFile(BytesIO(export_xlsx(report))) as archive:
            self.assertIn("grouped", archive.read("xl/worksheets/sheet1.xml").decode("utf-8"))
        self.assertIn(b"sales cash 10.00", export_pdf(report))
        for format_name, content in {
                "csv": export_csv(report), "html": export_html(report),
                "xlsx": export_xlsx(report), "pdf": export_pdf(report)}.items():
            with self.subTest(format=format_name):
                verify_export_matches_report(format_name, content, report)

    def test_package_rejects_non_text_notes(self):
        with self.assertRaises(ValueError):
            export_package(self.report, notes=("ok", 3))

    def test_package_verifier_rejects_tampered_member(self):
        original = export_package(self.report)
        tampered = BytesIO()
        with ZipFile(BytesIO(original)) as source, ZipFile(tampered, "w", ZIP_DEFLATED) as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "report.csv":
                    content += b"tampered"
                target.writestr(name, content)
        with self.assertRaises(ValueError):
            verify_package(tampered.getvalue())

    def test_package_verifier_rejects_unsupported_manifest_format(self):
        original = export_package(self.report)
        rewritten = BytesIO()
        with ZipFile(BytesIO(original)) as source, ZipFile(rewritten, "w", ZIP_DEFLATED) as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "manifest.json":
                    manifest = json.loads(content)
                    manifest["format"] = "other-package/1"
                    content = json.dumps(manifest).encode("utf-8")
                target.writestr(name, content)
        with self.assertRaises(ValueError):
            verify_package(rewritten.getvalue())

    def test_package_verifier_rejects_malformed_book_hash(self):
        original = export_package(self.report)
        rewritten = BytesIO()
        with ZipFile(BytesIO(original)) as source, ZipFile(rewritten, "w", ZIP_DEFLATED) as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "manifest.json":
                    manifest = json.loads(content)
                    manifest["book_hash"] = "Z" * 64
                    content = json.dumps(manifest).encode("utf-8")
                target.writestr(name, content)
        with self.assertRaises(ValueError):
            verify_package(rewritten.getvalue())

    def test_package_verifier_rejects_reversed_period_metadata(self):
        original = export_package(self.report)
        rewritten = BytesIO()
        with ZipFile(BytesIO(original)) as source, ZipFile(rewritten, "w", ZIP_DEFLATED) as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "manifest.json":
                    manifest = json.loads(content)
                    manifest["period_start"], manifest["period_end"] = "2027-01-01", "2026-01-01"
                    content = json.dumps(manifest).encode("utf-8")
                target.writestr(name, content)
        with self.assertRaises(ValueError):
            verify_package(rewritten.getvalue())

    def test_package_verifier_rejects_unlisted_archive_members(self):
        original = export_package(self.report)
        rewritten = BytesIO()
        with ZipFile(BytesIO(original)) as source, ZipFile(rewritten, "w") as target:
            for info in source.infolist():
                target.writestr(info, source.read(info.filename))
            target.writestr("unexpected.txt", b"unexpected")
        with self.assertRaises(ValueError):
            verify_package(rewritten.getvalue())

    def test_unicode_and_delimited_values_survive_csv_and_html_is_escaped(self):
        account = '材料,"<script>&'
        memo_source = '日本語, "quoted"\nsecond line'
        report = ReportEngine().build(
            (SourcePosting(account, "ASSET", "12.34", date(2026, 1, 1),
                           memo_source, "cash"),),
            basis="cash", generation=5, book_hash="b" * 64)
        csv_output = export_csv(report)
        parsed = list(csv.reader(io.StringIO(csv_output, newline="")))
        self.assertIn([account, "12.34"], parsed)
        self.assertIn([memo_source, "2026-01-01", account, "12.34"], parsed)
        html_output = export_html(report)
        self.assertIn("材料", html_output)
        self.assertIn("&lt;script&gt;&amp;", html_output)
        self.assertNotIn("<script>", html_output)
        with ZipFile(BytesIO(export_xlsx(report))) as archive:
            sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn("材料", sheet)
        self.assertIn("&lt;script&gt;&amp;", sheet)

    def test_pdf_uses_winansi_for_common_western_european_text(self):
        report = ReportEngine().build(
            (SourcePosting("Café & Crème", "ASSET", "12.34", date(2026, 1, 1),
                           "naïve résumé", "cash"),),
            basis="cash", generation=5, book_hash="c" * 64)
        output = export_pdf(report)
        self.assertIn(b"/Encoding /WinAnsiEncoding", output)
        self.assertIn(b"Caf\xe9 & Cr\xe8me 12.34", output)
        self.assertIn(b"na\xefve r\xe9sum\xe9", output)

    def test_report_package_reproduces_cover_notes_and_source_linked_footnotes(self):
        report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "12.34", date(2026, 1, 1),
                           "bank-deposit", "cash"),),
            basis="cash", generation=6, book_hash="d" * 64)
        footnotes = (ReportFootnote("bank-deposit", "Deposit matches statement line 8."),)
        package = export_package(report, notes=("Reviewed for board meeting",), footnotes=footnotes)
        with ZipFile(BytesIO(package)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            pdf = archive.read("report.pdf")
        self.assertEqual(manifest["footnotes"], [{
            "source_id": "bank-deposit", "text": "Deposit matches statement line 8."}])
        reader = PdfReader(BytesIO(pdf))
        self.assertEqual(len(reader.pages), 2)
        cover_text, statement_text = (page.extract_text() for page in reader.pages)
        self.assertIn("Reviewed for board meeting", cover_text)
        self.assertIn("bank-deposit", statement_text)
        self.assertIn("Deposit matches statement line 8.", statement_text)
        self.assertEqual(verify_package_matches_report(package, report), manifest)
        other_report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "12.34", date(2026, 1, 1),
                           "bank-deposit", "cash"),),
            basis="cash", generation=7, book_hash="e" * 64)
        with self.assertRaises(ValueError):
            verify_package_matches_report(package, other_report)

    def test_report_footnote_must_reference_a_report_source(self):
        with self.assertRaises(ValueError):
            export_package(self.report, footnotes=(ReportFootnote("missing", "Not a source."),))

    def test_each_export_reconciles_trial_balance_and_source_rows_to_snapshot(self):
        self.assertEqual(dict(self.report.trial_balance), {"cash": "100.00", "payable": "-40.00"})
        self.assertEqual([(row["source_id"], row["account_id"], row["amount"])
                          for row in self.report.general_ledger],
                         [("source", "cash", "100.00"), ("bill", "payable", "-40.00")])
        exports = {"csv": export_csv(self.report), "html": export_html(self.report),
                   "xlsx": export_xlsx(self.report), "pdf": export_pdf(self.report)}
        for format_name, content in exports.items():
            with self.subTest(format=format_name):
                result = verify_export_matches_report(format_name, content, self.report)
                self.assertEqual(result, {"format": format_name,
                                          "trial_balance_accounts": len(self.report.trial_balance),
                                          "ledger_sources": len(self.report.general_ledger),
                                          "sections": ("trial_balance", "income", "cash_flow",
                                                       "balance_sheet", "annual", "monthly",
                                                       "quarterly", "ledger")})

    def test_each_export_verifier_rejects_a_changed_balance(self):
        exports = {"csv": export_csv(self.report), "html": export_html(self.report),
                   "xlsx": export_xlsx(self.report), "pdf": export_pdf(self.report)}
        for format_name, content in exports.items():
            with self.subTest(format=format_name), self.assertRaisesRegex(ValueError, "does not match"):
                if format_name in {"csv", "html"}:
                    changed = content.replace("100.00", "100.01", 1)
                elif format_name == "xlsx":
                    rewritten = BytesIO()
                    with ZipFile(BytesIO(content)) as source, ZipFile(rewritten, "w", ZIP_DEFLATED) as target:
                        for name in source.namelist():
                            data = source.read(name)
                            if name == "xl/worksheets/sheet1.xml":
                                data = data.replace(b"100.00", b"100.01", 1)
                            target.writestr(name, data)
                    changed = rewritten.getvalue()
                else:
                    changed = content.replace(b"100.00", b"100.01", 1)
                verify_export_matches_report(format_name, changed, self.report)

    def test_each_export_verifier_rejects_a_changed_source_row(self):
        exports = {"csv": export_csv(self.report), "html": export_html(self.report),
                   "xlsx": export_xlsx(self.report), "pdf": export_pdf(self.report)}
        for format_name, content in exports.items():
            with self.subTest(format=format_name), self.assertRaisesRegex(ValueError, "does not match"):
                if format_name == "csv":
                    changed = content.replace("bill,2026-01-01,payable,-40.00",
                                              "fake,2026-01-01,payable,-40.00", 1)
                elif format_name == "html":
                    changed = content.replace("><td>bill</td><td>2026-01-01</td>",
                                              "><td>fake</td><td>2026-01-01</td>", 1)
                elif format_name == "xlsx":
                    rewritten = BytesIO()
                    with ZipFile(BytesIO(content)) as source, ZipFile(rewritten, "w", ZIP_DEFLATED) as target:
                        for name in source.namelist():
                            data = source.read(name)
                            if name == "xl/worksheets/sheet1.xml":
                                data = data.replace(b"<t>bill</t>", b"<t>fake</t>", 1)
                            target.writestr(name, data)
                    changed = rewritten.getvalue()
                else:
                    changed = content.replace(b"bill 2026-01-01 payable -40.00",
                                              b"fake 2026-01-01 payable -40.00", 1)
                verify_export_matches_report(format_name, changed, self.report)

    def test_export_verifier_reconciles_populated_period_and_group_sections(self):
        report = ReportEngine().build((
            SourcePosting("cash", "ASSET", "125.00", date(2026, 1, 1), "sale-cash", "accrual",
                          dimensions={"department": "retail"}),
            SourcePosting("sales", "INCOME", "125.00", date(2026, 1, 1), "sale-income", "accrual",
                          dimensions={"department": "retail"}),
            SourcePosting("rent", "EXPENSE", "25.00", date(2026, 2, 1), "rent-1", "accrual",
                          dimensions={"department": "admin"}),
        ), basis="accrual", generation=4, book_hash="f" * 64,
            group_by=("department",))
        exports = {"csv": export_csv(report), "html": export_html(report),
                   "xlsx": export_xlsx(report), "pdf": export_pdf(report)}
        for format_name, content in exports.items():
            with self.subTest(format=format_name):
                verify_export_matches_report(format_name, content, report)


if __name__ == "__main__":
    unittest.main()
