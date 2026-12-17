import datetime
import io
import unittest

from aera.imports import parse_xlsx, ImportFormatError

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None


def workbook(rows, title="Sheet1"):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


@unittest.skipIf(openpyxl is None, "openpyxl not installed; this is not a passing XLSX import test")
class XlsxImportTests(unittest.TestCase):
    def test_rows_use_source_row_numbers_and_header_names(self):
        data = workbook([["Date", "Payee", "Amount"], ["2026-01-05", "Synthetic deposit", 125.25]])
        rows = parse_xlsx(data)
        self.assertEqual(rows[0].source_row, 2)
        self.assertEqual(rows[0].fields["Payee"], "Synthetic deposit")
        self.assertEqual(rows[0].fields["Amount"], "125.25")

    def test_real_dates_become_iso_strings(self):
        data = workbook([["Date", "Amount"], [datetime.datetime(2026, 1, 5), 1]])
        self.assertEqual(parse_xlsx(data)[0].fields["Date"], "2026-01-05")

    def test_numbers_do_not_pick_up_binary_float_noise(self):
        data = workbook([["Amount"], [0.1], [3.1], [-3.10], [1000000.01]])
        self.assertEqual([r.fields["Amount"] for r in parse_xlsx(data)], ["0.1", "3.1", "-3.1", "1000000.01"])

    def test_integer_cells_stay_integers_and_blank_cells_are_empty_strings(self):
        data = workbook([["A", "B"], [5, None]])
        self.assertEqual(parse_xlsx(data)[0].fields, {"A": "5", "B": ""})

    def test_fully_blank_rows_are_skipped_but_numbering_is_kept(self):
        data = workbook([["A"], ["x"], [None], ["y"]])
        self.assertEqual([r.source_row for r in parse_xlsx(data)], [2, 4])

    def test_identical_rows_share_a_hash_with_the_csv_parser_form(self):
        from aera.imports import parse_csv
        xlsx = parse_xlsx(workbook([["Date", "Amount"], ["2026-01-05", 125.25]]))[0]
        csv_row = parse_csv(b"Date,Amount\n2026-01-05,125.25\n")[0]
        self.assertEqual(xlsx.content_hash, csv_row.content_hash)

    def test_named_sheet_and_required_columns(self):
        data = workbook([["Date"], ["2026-01-05"]], title="Statement")
        self.assertEqual(len(parse_xlsx(data, sheet="Statement")), 1)
        with self.assertRaises(ImportFormatError):
            parse_xlsx(data, sheet="Nope")
        with self.assertRaises(ImportFormatError):
            parse_xlsx(data, required=("Date", "Amount"))

    def test_not_a_workbook_and_empty_sheet_are_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_xlsx(b"not a zip file")
        with self.assertRaises(ImportFormatError):
            parse_xlsx(workbook([]))


if __name__ == "__main__":
    unittest.main()
