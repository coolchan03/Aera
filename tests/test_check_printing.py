import io
import unittest

from pypdf import PdfReader

from aera.check_printing import (CheckPrintError, CheckPrintLayout,
                                 amount_in_words, export_check_pdf)


class CheckPrintingTests(unittest.TestCase):
    def test_amount_words_are_exact_and_handle_grouping_and_cents(self):
        self.assertEqual(amount_in_words("125.25"), "one hundred twenty-five and 25/100 dollars")
        self.assertEqual(amount_in_words("1000000.00"), "one million and 00/100 dollars")
        self.assertEqual(amount_in_words("0.05"), "zero and 05/100 dollars")
        for invalid in ("0.00", "-1.00", "1.001", "1000000000.00", "NaN"):
            with self.subTest(invalid=invalid), self.assertRaises(CheckPrintError):
                amount_in_words(invalid)

    def test_check_pdf_contains_exact_payment_data_and_three_checks_per_page(self):
        checks = [
            {"number": str(1001 + index), "payee_id": f"vendor-{index}",
             "amount": f"{index + 1}.25", "status": "issued"}
            for index in range(4)
        ]
        details = {
            check["number"]: {"payee_name": f"Vendor {index}, Inc.",
                              "date": "2026-12-15", "memo": f"Invoice {index} (A)"}
            for index, check in enumerate(checks)
        }
        content = export_check_pdf(checks, details)
        reader = PdfReader(io.BytesIO(content))
        self.assertEqual(len(reader.pages), 2)
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("Vendor 0, Inc.", text)
        self.assertIn("one and 25/100 dollars", text)
        self.assertIn("$4.25", text)
        self.assertIn("Invoice 3 (A)", text)

    def test_print_rejects_incomplete_or_unissued_checks_and_bad_layout(self):
        issued = {"number": "1001", "amount": "10.00", "status": "issued"}
        with self.assertRaisesRegex(CheckPrintError, "payee display name"):
            export_check_pdf([issued], {"1001": {"date": "2026-12-15"}})
        with self.assertRaisesRegex(CheckPrintError, "Only issued"):
            export_check_pdf([{**issued, "status": "void"}],
                             {"1001": {"payee_name": "Vendor", "date": "2026-12-15"}})
        with self.assertRaisesRegex(CheckPrintError, "ISO calendar date"):
            export_check_pdf([issued], {"1001": {"payee_name": "Vendor", "date": "2026-02-30"}})
        with self.assertRaisesRegex(CheckPrintError, "fit on a US Letter page"):
            export_check_pdf([issued], {"1001": {"payee_name": "Vendor", "date": "2026-12-15"}},
                             layout=CheckPrintLayout(check_height=250, vertical_gap=22))
        with self.assertRaisesRegex(CheckPrintError, "within one-half inch"):
            CheckPrintLayout(horizontal_offset=37)


if __name__ == "__main__":
    unittest.main()
