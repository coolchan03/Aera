import unittest

from aera.imports import parse_ofx, ImportFormatError


OFX = b"""OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<BANKMSGSRSV1><STMTTRNRS><STMTRS>
<CURDEF>USD
<BANKTRANLIST>
<DTSTART>20260101
<DTEND>20260131
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260105120000[0:GMT]
<TRNAMT>125.25
<FITID>SYN-0001
<NAME>Synthetic deposit
</STMTTRN>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260106
<TRNAMT>-3.10
<FITID>SYN-0002
<NAME>Synthetic fee
</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL><BALAMT>1000.00</BALAMT><DTASOF>20260131</DTASOF></LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1>
</OFX>
"""


class OfxImportTests(unittest.TestCase):
    def test_parses_transactions_with_fitid_exact_amount_and_date(self):
        result = parse_ofx(OFX)
        self.assertEqual(result.currency, "USD")
        self.assertEqual(result.ledger_balance, "1000.00")
        self.assertEqual(result.statement_start, "2026-01-01")
        self.assertEqual(result.statement_end, "2026-01-31")
        self.assertEqual(len(result.transactions), 2)
        first = result.transactions[0]
        self.assertEqual(first.fitid, "SYN-0001")
        self.assertEqual(first.posted, "2026-01-05")
        self.assertEqual(first.amount, "125.25")
        self.assertEqual(first.name, "Synthetic deposit")
        self.assertEqual(result.transactions[1].amount, "-3.10")

    def test_same_fitid_in_repeat_file_is_identical(self):
        a = parse_ofx(OFX).transactions[0]
        b = parse_ofx(OFX).transactions[0]
        self.assertEqual(a.content_hash, b.content_hash)

    def test_missing_statement_block_is_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_ofx(b"OFXHEADER:100\n\n<OFX></OFX>\n")

    def test_missing_fitid_is_rejected(self):
        broken = OFX.replace(b"<FITID>SYN-0001\n", b"")
        with self.assertRaises(ImportFormatError):
            parse_ofx(broken)


if __name__ == "__main__":
    unittest.main()
