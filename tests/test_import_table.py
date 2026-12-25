"""Sheets in any layout, and setting bank lines aside."""
import io
import unittest
from datetime import date, datetime
from decimal import Decimal

from aera import import_table as t
from aera.bank_lines import BankLineError, empty_book
from aera.feeds import FeedTransaction


def workbook():
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    for row in (["My Bank", None, None, None], [None] * 4, ["Posted Date", "Details", "Debit", "Credit"],
                [datetime(2026, 3, 1), "Coffee", 4.5, None], ["03/02/2026", "Pay", None, "1,200.00"],
                ["bad", "x", 1, None], [None, "Total", None, None]):
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class SheetTests(unittest.TestCase):
    def test_header_and_columns_are_guessed_and_rows_converted(self):
        rows = t.read_grid(workbook(), "s.xlsx")
        header = t.guess_header_row(rows)
        self.assertEqual(header, 2)
        columns = t.guess_columns(rows[header])
        lines, skipped = t.convert(rows, header, columns)
        self.assertEqual([(d, a, p) for _n, d, a, p in lines],
                         [("2026-03-01", Decimal("-4.50"), "Coffee"), ("2026-03-02", Decimal("1200.00"), "Pay")])
        self.assertEqual([n for n, _why in skipped], [6, 7])

    def test_semicolons_day_first_and_parentheses(self):
        rows = t.read_grid(b"Date;Memo;Amount\n31/01/2026;Rent;(900.00)\n", "s.csv")
        lines, skipped = t.convert(rows, 0, t.guess_columns(rows[0]), day_first=True)
        self.assertEqual(lines[0][1:], ("2026-01-31", Decimal("-900.00"), "Rent"))
        self.assertEqual(skipped, [])

    def test_a_missing_column_is_refused(self):
        rows = t.read_grid(b"a,b\n1,2\n", "s.csv")
        with self.assertRaises(t.TableError):
            t.convert(rows, 0, {"date": None, "amount": 1})


class ExcludeTests(unittest.TestCase):
    def test_excluded_lines_are_kept_and_can_come_back(self):
        book, _ = empty_book().add_new([FeedTransaction("a", "2026-01-01", Decimal("-1"), "x")])
        out = book.exclude("a")
        self.assertEqual(out.line("a").status, "excluded")
        self.assertEqual(type(out).from_dict(out.to_dict()), out)
        self.assertEqual(out.add_new([FeedTransaction("a", "2026-01-01", Decimal("-1"), "x")])[1], 0)
        self.assertEqual(out.restore("a").line("a").status, "unmatched")
        with self.assertRaises(BankLineError):
            book.restore("a")
        with self.assertRaises(BankLineError):
            out.categorise("a", "acct")


if __name__ == "__main__":
    unittest.main()
