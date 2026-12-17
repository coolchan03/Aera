"""Check design, voucher printing, numbering, reprints and positive pay (M18.01, M18.02).

Hand-worked figures used below:

* Voucher check 1001 to Northwind pays bill B-100 in part ($1,250.00 of
  $2,000.00) and bill B-101 in full ($349.50): 1,250.00 + 349.50 = $1,599.50,
  which reads "one thousand five hundred ninety-nine and 50/100 dollars".
* Positive pay on the operating account: checks 1001 $100.00, 1002 $250.25 and
  1003 $75.00 go in the first file: 100.00 + 250.25 + 75.00 = $425.25. Check
  2001 ($10.00) is on the payroll account and stays out of that file.
  Check 1002 is then reissued as 1004, so the second file sends 1004 as a new
  issue ($250.25) and 1002 as a void ($250.25). Check 1005 ($40.00) is voided
  before any file sends it, so it never appears; check 1003 is voided after it
  was sent, so the third file is one void for $75.00.
* Numbers 1001 to 1005 are used, so the range 1001 to 1008 is missing 1006,
  1007 and 1008, and the next number is 1006.
"""
from datetime import date
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pypdf import PdfReader

from aera.ar_ap import ArApBook
from aera.check_printing import (CheckPrintError, CheckPrintLayout, export_alignment_test_pdf,
                                 export_voucher_check_pdf, layout_from_dict, layout_to_dict,
                                 prepare_vendor_check_vouchers)
from aera.checks import CheckBook, CheckError, SQLiteCheckStore


def pdf_text(content):
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


class VoucherCheckTests(unittest.TestCase):
    def setUp(self):
        self.ar_ap = ArApBook()
        self.ar_ap.add_document("bill", "B-100", "northwind", "2000.00",
                                due_date=date(2026, 12, 20), source_id="bill-100")
        self.ar_ap.add_document("bill", "B-101", "northwind", "349.50",
                                due_date=date(2026, 12, 22), source_id="bill-101")
        self.ar_ap.add_document("bill", "B-200", "contoso", "80.00", source_id="bill-200")
        self.ar_ap.apply_payment("B-100", "1250.00", "pay-100")
        self.ar_ap.apply_payment("B-101", "349.50", "pay-101")
        self.ar_ap.apply_payment("B-200", "80.00", "pay-200")
        self.checks = CheckBook()
        self.checks.issue("1001", "northwind", "1599.50", "check-src-1001", "clerk",
                          issued_on=date(2026, 12, 18), account_id="operating")

    def vouchers(self, payments=None):
        return prepare_vendor_check_vouchers(
            self.ar_ap, self.checks, payments or {"1001": ["pay-100", "pay-101"]},
            {"1001": "Northwind Traders"}, check_dates={"1001": "2026-12-18"},
            memos={"1001": "December bills"})

    def test_voucher_stub_lists_each_bill_payment_and_totals_the_check(self):
        vouchers = self.vouchers()
        self.assertEqual([line["amount"] for line in vouchers[0]["lines"]], ["1250.00", "349.50"])
        text = pdf_text(export_voucher_check_pdf(vouchers))
        self.assertIn("one thousand five hundred ninety-nine and 50/100 dollars", text)
        self.assertIn("$1,599.50", text)
        self.assertIn("B-100", text)
        self.assertIn("2026-12-20", text)
        self.assertIn("1,250.00", text)
        self.assertIn("349.50", text)
        self.assertEqual(text.count("Check total"), 2)

    def test_voucher_refuses_payments_that_do_not_match_the_check(self):
        with self.assertRaisesRegex(CheckPrintError, "does not equal"):
            self.vouchers({"1001": ["pay-100"]})
        with self.assertRaisesRegex(CheckPrintError, "not a bill from the check's payee"):
            self.vouchers({"1001": ["pay-100", "pay-200"]})
        with self.assertRaisesRegex(CheckPrintError, "was not found"):
            self.vouchers({"1001": ["pay-100", "missing"]})
        self.ar_ap.reverse_settlement("pay-101", "reverse-101")
        with self.assertRaisesRegex(CheckPrintError, "was reversed"):
            self.vouchers()

    def test_voucher_pdf_checks_its_own_totals(self):
        voucher = dict(self.vouchers()[0])
        voucher["lines"] = [{"reference": "B-100", "date": "2026-12-20", "amount": "1250.00"}]
        with self.assertRaisesRegex(CheckPrintError, "add up to the check amount"):
            export_voucher_check_pdf([voucher])


class LayoutDesignTests(unittest.TestCase):
    def test_layout_round_trips_and_is_rechecked_on_load(self):
        layout = CheckPrintLayout(horizontal_offset=4.5, vertical_offset=-3.0, payee=(60.0, 90.0))
        self.assertEqual(layout_from_dict(layout_to_dict(layout)), layout)
        broken = layout_to_dict(layout)
        broken["horizontal_offset"] = 40
        with self.assertRaisesRegex(CheckPrintError, "one-half inch"):
            layout_from_dict(broken)

    def test_alignment_page_marks_every_field_with_offsets(self):
        text = pdf_text(export_alignment_test_pdf(CheckPrintLayout(horizontal_offset=2.5)))
        for label in ("check number", "payee", "amount words", "amount numeric", "memo"):
            self.assertEqual(text.count(label), 3)
        self.assertIn("+2.5 pt across", text)

    def test_saved_layout_revisions_persist(self):
        with TemporaryDirectory() as folder:
            store = SQLiteCheckStore(Path(folder) / "checks.sqlite")
            book = CheckBook.open(store, "company", create=True)
            book.save_layout("laser", CheckPrintLayout(), actor_id="owner", reason="Stock default")
            book.save_layout("laser", CheckPrintLayout(vertical_offset=6.0), actor_id="owner",
                             reason="Printer feeds low")
            reopened = CheckBook.open(store, "company")
            self.assertEqual(reopened.layout("laser").vertical_offset, 6.0)
            self.assertEqual(reopened.layout("laser", revision=1).vertical_offset, 0.0)
            self.assertEqual([item["reason"] for item in reopened.layout_history("laser")],
                             ["Stock default", "Printer feeds low"])


class NumberingAndPositivePayTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.store = SQLiteCheckStore(Path(self.folder.name) / "checks.sqlite")
        self.book = CheckBook.open(self.store, "company", create=True)
        for number, amount in (("1001", "100.00"), ("1002", "250.25"), ("1003", "75.00")):
            self.book.issue(number, f"payee-{number}", amount, f"src-{number}", "clerk",
                            issued_on="2026-12-15", account_id="operating")
        self.book.issue("2001", "employee-1", "10.00", "src-2001", "clerk",
                        issued_on="2026-12-15", account_id="payroll")

    def tearDown(self):
        self.folder.cleanup()

    def test_print_once_then_reprint_and_reissue_keep_history(self):
        pdf = b"%PDF-1.4 first print"
        self.book.record_print(["1001", "1002"], print_id="run-1", actor_id="clerk", pdf=pdf)
        self.assertEqual(self.book.record_print(["1001", "1002"], print_id="run-1",
                                                actor_id="clerk", pdf=pdf)["print_id"], "run-1")
        with self.assertRaisesRegex(CheckError, "already printed"):
            self.book.record_print(["1001"], print_id="run-2", actor_id="clerk", pdf=pdf)
        with self.assertRaisesRegex(CheckError, "reused"):
            self.book.record_print(["1001", "1002"], print_id="run-1", actor_id="clerk",
                                   pdf=b"%PDF-1.4 different")
        self.book.reprint("1001", "clerk", "Printer jam", source_id="reprint-1001")
        self.book.reissue("1002", "1004", actor_id="owner", reason="Torn in printer",
                          source_id="src-1004")
        reopened = CheckBook.open(self.store, "company")
        self.assertEqual([row["event"] for row in reopened.print_history("1001")], ["print", "reprint"])
        self.assertEqual(reopened.replaced_by("1002"), "1004")
        self.assertEqual(dict(reopened.checks()[3])["status"], "issued")
        self.assertEqual(reopened.status_history("1002")[-1]["reason"],
                         "Reissued as check 1004: Torn in printer")
        new = {row["number"]: row for row in reopened.checks()}["1004"]
        self.assertEqual((new["payee_id"], new["amount"]), ("payee-1002", "250.25"))
        self.assertEqual(dict(reopened.issue_details("1004")),
                         {"issued_on": "2026-12-15", "account_id": "operating"})
        with self.assertRaisesRegex(CheckError, "issued, unpaid"):
            reopened.reissue("1002", "1009", actor_id="owner", reason="again", source_id="src-x")

    def test_numbering_suggests_next_and_finds_gaps(self):
        self.assertEqual(self.book.next_number(start="1001", account_id="operating"), "1004")
        self.book.reissue("1002", "1004", actor_id="owner", reason="Lost", source_id="src-1004")
        self.book.issue("1005", "payee-1005", "40.00", "src-1005", "clerk",
                        issued_on="2026-12-16", account_id="operating")
        self.assertEqual(self.book.next_number(start="1001", account_id="operating"), "1006")
        self.assertEqual(self.book.number_gaps("1001", "1008", account_id="operating"),
                         ("1006", "1007", "1008"))
        self.assertEqual(self.book.next_number(start="000500", account_id="savings"), "000500")
        empty = CheckBook()
        empty.issue("000123", "p", "1.00", "s", "a")
        self.assertEqual(empty.next_number(start="000001"), "000124")

    def test_positive_pay_files_send_new_issues_and_later_voids_once(self):
        first = self.book.positive_pay_export("pp-1", account_id="operating",
                                              exported_on="2026-12-15", actor_id="clerk")
        self.assertEqual(first["issue_numbers"], ["1001", "1002", "1003"])
        self.assertEqual(first["issue_total"], "425.25")
        self.assertEqual(first["content"].splitlines()[1], "I,operating,1001,2026-12-15,100.00,payee-1001")
        self.assertNotIn("2001", first["content"])
        self.assertEqual(self.book.positive_pay_export("pp-1", account_id="operating",
                                                       exported_on="2026-12-15",
                                                       actor_id="clerk")["sha256"], first["sha256"])
        self.book.reissue("1002", "1004", actor_id="owner", reason="Lost in mail",
                          source_id="src-1004", issued_on="2026-12-16")
        self.book.issue("1005", "payee-1005", "40.00", "src-1005", "clerk",
                        issued_on="2026-12-16", account_id="operating")
        self.book.mark("1005", "void", "clerk", "Wrong payee")
        second = self.book.positive_pay_export("pp-2", account_id="operating",
                                               exported_on="2026-12-16", actor_id="clerk")
        self.assertEqual((second["issue_numbers"], second["void_numbers"]), (["1004"], ["1002"]))
        self.assertEqual((second["issue_total"], second["void_total"]), ("250.25", "250.25"))
        self.assertEqual(second["content"].splitlines()[1:],
                         ["I,operating,1004,2026-12-16,250.25,payee-1002",
                          "V,operating,1002,2026-12-15,250.25,payee-1002"])
        self.book.mark("1003", "void", "clerk", "Stop payment")
        reopened = CheckBook.open(self.store, "company")
        third = reopened.positive_pay_export("pp-3", account_id="operating",
                                             exported_on="2026-12-17", actor_id="clerk")
        self.assertEqual((third["issue_numbers"], third["void_numbers"], third["void_total"]),
                         ([], ["1003"], "75.00"))
        with self.assertRaisesRegex(CheckError, "No new"):
            reopened.positive_pay_export("pp-4", account_id="operating",
                                         exported_on="2026-12-17", actor_id="clerk")
        self.assertEqual(len(reopened.positive_pay_exports), 3)

    def test_positive_pay_refuses_checks_without_issue_details_until_added(self):
        self.book.issue("1006", "payee-1006", "5.00", "src-1006", "clerk")
        with self.assertRaisesRegex(CheckError, "1006"):
            self.book.positive_pay_export("pp-1", account_id="operating",
                                          exported_on="2026-12-15", actor_id="clerk")
        self.book.set_issue_details("1006", issued_on="2026-12-15", account_id="operating",
                                    actor_id="owner")
        with self.assertRaisesRegex(CheckError, "cannot change"):
            self.book.set_issue_details("1006", issued_on="2026-12-16", account_id="operating",
                                        actor_id="owner")
        receipt = self.book.positive_pay_export("pp-1", account_id="operating",
                                                exported_on="2026-12-15", actor_id="clerk")
        self.assertEqual(receipt["issue_total"], "430.25")

    def test_tampered_print_or_export_history_fails_reopen(self):
        self.book.record_print(["1001"], print_id="run-1", actor_id="clerk", pdf=b"%PDF-1.4 x")
        self.book.positive_pay_export("pp-1", account_id="operating",
                                      exported_on="2026-12-15", actor_id="clerk")
        revision, payload = self.store.load("company")
        payload["positive_pay_exports"]["pp-1"]["content"] += "I,operating,9999,2026-12-15,1.00,x\n"
        self.store.save("company", revision, payload)
        with self.assertRaisesRegex(CheckError, "semantic validation"):
            CheckBook.open(self.store, "company")

    def test_older_registers_without_new_sections_still_open(self):
        legacy = {"checks": {}, "reprints": {}, "status_history": {}, "sources": []}
        self.store.save("legacy", 0, legacy)
        self.assertEqual(CheckBook.open(self.store, "legacy").checks(), ())


if __name__ == "__main__":
    unittest.main()
