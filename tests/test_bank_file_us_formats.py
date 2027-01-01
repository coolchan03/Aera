"""Bank downloads as US banks write them."""
import unittest
from decimal import Decimal as D

from aera import bank_file_import, imports
from aera.imports import ColumnMapping

MAPPING = ColumnMapping("m", {"date": "Date", "amount": "Amount", "payee": "Payee"})


class Tests(unittest.TestCase):
    def test_csv_us_dates_and_amounts(self):
        data = b'Date,Amount,Payee\n01/31/2027,"1,200.00",A\n2/1/27,(45.00),B\n2027-02-02,-$5.00,C\n'
        lines = bank_file_import.parse_file(data, "csv", MAPPING)
        self.assertEqual([(t.date, t.amount) for t in lines],
                         [("2027-01-31", D("1200")), ("2027-02-01", D("-45")), ("2027-02-02", D("-5"))])

    def test_csv_bad_values_still_refused(self):
        for row in (b"13/01/2027,5,A", b"01/01/2027,\"1,5\",A"):
            with self.assertRaises(bank_file_import.BankFileError, msg=row):
                bank_file_import.parse_file(b"Date,Amount,Payee\n" + row + b"\n", "csv", MAPPING)

    def test_card_qif_and_bad_date(self):
        self.assertEqual(imports.parse_qif(b"!Type:CCard\nD1/5/2027\nT-3.00\n^\n")[0].posted, "2027-01-05")
        with self.assertRaises(imports.ImportFormatError):
            imports.parse_qif(b"!Type:Bank\nD2027-01-05\nT1.00\n^\n")

    def test_ofx_names(self):
        data = (b"<STMTRS><CURDEF>USD<DTSTART>20270101<DTEND>20270131<BALAMT>0<BANKTRANLIST>"
                b"<STMTTRN><FITID>1<DTPOSTED>20270102<TRNAMT>-1<NAME>AT&amp;T</STMTTRN>"
                b"<STMTTRN><FITID>2<DTPOSTED>20270103<TRNAMT>-2<MEMO>Fee</STMTTRN></BANKTRANLIST></STMTRS>")
        self.assertEqual([t.name for t in imports.parse_ofx(data).transactions], ["AT&T", "Fee"])


if __name__ == "__main__":
    unittest.main()
