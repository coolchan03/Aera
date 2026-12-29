"""Statement parsing: multi-column rows, signs, dates, page retention and explicit unresolved rows."""
import unittest
from decimal import Decimal as D

from aera import ocr


def page(number, text, confidence=1.0, method="text"):
    return {"page": number, "text": text, "confidence": confidence, "method": method}


class StatementParsingTests(unittest.TestCase):
    def test_dates_signs_and_page_retention(self):
        pages = [
            page(1, "2026-01-05 Deposit 100.00\n1/6/2026 Coffee (5.00) 95.00"),
            page(2, "01/07/26 Fee 5.00 DR 90.00\n01/08/2026 Pay 10.00 CR 100.00\n"
                     "01/09/2026 Rebate +2.00 102.00"),
        ]
        report = ocr.statement_lines_report(pages, 2026)
        rows = report["lines"]
        self.assertEqual([(r["date"], r["description"], r["amount"], r["page"]) for r in rows], [
            ("2026-01-05", "Deposit", D("100.00"), 1),
            ("2026-01-06", "Coffee", D("-5.00"), 1),
            ("2026-01-07", "Fee", D("-5.00"), 2),
            ("2026-01-08", "Pay", D("10.00"), 2),
            ("2026-01-09", "Rebate", D("2.00"), 2),
        ])
        self.assertEqual([r["page"] for r in rows], [1, 1, 2, 2, 2])
        self.assertEqual(report["unresolved"], [])
        self.assertEqual([p["page"] for p in report["pages"]], [1, 2])
        self.assertIn("sign_unmarked", rows[0]["flags"])
        self.assertNotIn("sign_unmarked", rows[3]["flags"])
        self.assertEqual(rows[-1]["running_balance"], "102.00")

    def test_pipe_delimited_header_maps_empty_debit_and_credit_cells(self):
        pages = [page(1, "Date | Description | Debit | Credit | Balance\n"
                         "01/05/2026 | Coffee | 4.50 | | 995.50\n"
                         "01/06/2026 | Deposit | | 1,200.00 | 2,195.50\n"
                         "01/07/2026 | Fee | 2.00 | 0.00 | 2,193.50")]
        report = ocr.statement_lines_report(pages, 2026)
        self.assertEqual(report["unresolved"], [])
        self.assertEqual([(r["date"], r["description"], r["amount"], r["running_balance"])
                          for r in report["lines"]], [
            ("2026-01-05", "Coffee", D("-4.50"), "995.50"),
            ("2026-01-06", "Deposit", D("1200.00"), "2195.50"),
            ("2026-01-07", "Fee", D("-2.00"), "2193.50"),
        ])

    def test_tab_delimited_header_with_void_and_credit_markers(self):
        pages = [page(1, "Posted Date\tMemo\tWithdrawal\tDeposit\tRunning Balance\n"
                         "2026-02-01\tRent\t900.00\t\t2,000.00\n"
                         "2026-02-02\tRefund\t\t50.00\t2,050.00")]
        rows = ocr.statement_lines(pages, 2026)
        self.assertEqual([(r["date"], r["description"], r["amount"]) for r in rows],
                         [("2026-02-01", "Rent", D("-900.00")),
                          ("2026-02-02", "Refund", D("50.00"))])

    def test_collapsed_header_uses_three_columns_then_running_balance_for_two(self):
        pages = [page(1, "Date Description Debit Credit Balance\n"
                         "01/05/2026 RENT 100.00 0.00 900.00\n"
                         "01/06/2026 COFFEE SHOP 20.00 880.00\n"
                         "01/07/2026 PAYROLL 0.00 200.00 1,080.00")]
        report = ocr.statement_lines_report(pages, 2026)
        self.assertEqual(report["unresolved"], [])
        self.assertEqual([(r["description"], r["amount"], r["flags"]) for r in report["lines"]], [
            ("RENT", D("-100.00"), []),
            ("COFFEE SHOP", D("-20.00"), ["sign_from_running_balance"]),
            ("PAYROLL", D("200.00"), []),
        ])

    def test_ambiguous_first_debit_credit_row_is_unresolved_not_guessed(self):
        pages = [page(1, "Date Description Debit Credit Balance\n"
                         "01/05/2026 COFFEE SHOP 20.00 980.00")]
        report = ocr.statement_lines_report(pages, 2026)
        self.assertEqual(report["lines"], [])
        self.assertEqual(len(report["unresolved"]), 1)
        self.assertIn("ambiguous", report["unresolved"][0]["reason"])
        self.assertEqual(report["unresolved"][0]["page"], 1)

    def test_debit_and_credit_both_filled_is_unresolved(self):
        pages = [page(1, "Date | Description | Debit | Credit | Balance\n"
                         "01/05/2026 | Bad | 4.50 | 3.00 | 995.50")]
        report = ocr.statement_lines_report(pages, 2026)
        self.assertEqual(report["lines"], [])
        self.assertIn("both debit and credit", report["unresolved"][0]["reason"])

    def test_rows_without_a_reliable_amount_are_unresolved(self):
        pages = [page(1, "01/09/2026 Unknown\n01/10/2026 Three 1.00 2.00 3.00")]
        report = ocr.statement_lines_report(pages, 2026)
        self.assertEqual(report["lines"], [])
        self.assertEqual(len(report["unresolved"]), 2)
        self.assertIn("no amount", report["unresolved"][0]["reason"])
        self.assertIn("ambiguous", report["unresolved"][1]["reason"])
        self.assertEqual([r["line"] for r in report["unresolved"]], [1, 2])

    def test_missing_year_and_invalid_dates_are_unresolved(self):
        pages = [page(1, "01/05 Coffee 4.50\n02/30/2026 Bad 4.50\n2026-13-01 Bad 4.50")]
        report = ocr.statement_lines_report(pages, None)
        self.assertEqual(report["lines"], [])
        reasons = [r["reason"] for r in report["unresolved"]]
        self.assertEqual(len(reasons), 3)
        self.assertIn("year is missing", reasons[0])
        self.assertIn("real calendar date", reasons[1])
        self.assertIn("real calendar date", reasons[2])

    def test_low_confidence_and_balance_mismatch_are_flagged(self):
        pages = [page(1, "01/05/2026 COFFEE 4.50 100.00\n01/06/2026 FEES 2.00- 95.00",
                      confidence=0.61, method="ocr")]
        rows = ocr.statement_lines(pages, 2026)
        self.assertEqual(len(rows), 2)
        self.assertIn("low_confidence", rows[0]["flags"])
        self.assertIn("running_balance_mismatch", rows[1]["flags"])
        self.assertEqual(rows[1]["amount"], D("-2.00"))
        self.assertEqual(rows[1]["confidence"], 0.61)
        self.assertEqual(rows[1]["method"], "ocr")

    def test_receipt_proposals_keep_missing_fields_explicit(self):
        fields = ocr.receipt_fields("Thank you\n4.00")
        self.assertEqual(fields["date"], "")
        self.assertIn("date", fields["unresolved"])
        self.assertIn("No date was found.", fields["notes"])

    def test_pdf_import_refuses_explicitly_when_a_row_cannot_be_read(self):
        import io
        from reportlab.pdfgen import canvas
        from aera import bank_file_import
        out = io.BytesIO()
        blank = canvas.Canvas(out)
        blank.showPage()
        blank.save()
        with self.assertRaisesRegex(bank_file_import.BankFileError,
                                    "could not be read without guessing.*page 1 line 1: no amount"):
            bank_file_import.parse_file(out.getvalue(), "pdf", {"year": "2026"},
                                        ocr=lambda png: ("01/05/2026 UNKNOWN", 0.9))


if __name__ == "__main__":
    unittest.main()
