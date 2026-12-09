import unittest

from aera.checks import CheckBook, CheckError


class CheckTests(unittest.TestCase):
    def test_check_registers_number_and_positive_pay_record(self):
        book = CheckBook()
        check = book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        self.assertEqual(check["number"], "1001")
        self.assertEqual(check["status"], "issued")
        self.assertEqual(book.status_history("1001")[0]["source_id"], "invoice-1")
        self.assertEqual(book.positive_pay()[0]["amount"], "125.00")
        self.assertEqual(book.checks()[0]["number"], "1001")

    def test_duplicate_number_and_reprint_require_explicit_history(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        with self.assertRaises(CheckError):
            book.issue("1001", "vendor-2", "25.00", "invoice-2", "actor-1")
        reprint = book.reprint(" 1001 ", "actor-2", "printer jam")
        self.assertEqual(reprint["number"], "1001")
        self.assertEqual(reprint["reason"], "printer jam")
        self.assertEqual(len(book.history("1001")), 1)

    def test_invalid_amount_and_status_changes_fail_closed(self):
        book = CheckBook()
        with self.assertRaises(CheckError):
            book.issue("1001", "vendor-1", "-1.00", "invoice-1", "actor-1")
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        book.mark(" 1001 ", " void ", "actor-2", "duplicate")
        self.assertEqual([item["status"] for item in book.status_history("1001")],
                         ["issued", "void"])
        with self.assertRaises(CheckError):
            book.mark("1001", "cleared", "actor-2", "late")

    def test_positive_pay_excludes_void_checks(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        book.issue("1002", "vendor-2", "25.00", "invoice-2", "actor-1")
        book.mark("1002", "void", "actor-2", "duplicate")
        self.assertEqual([item["number"] for item in book.positive_pay()], ["1001"])

    def test_check_source_ids_are_unique_and_identifiers_are_validated(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        with self.assertRaises(CheckError):
            book.issue("1002", "vendor-2", "25.00", "invoice-1", "actor-1")
        with self.assertRaises(CheckError):
            book.reprint(" ", "actor-2", "printer jam")

    def test_status_and_reprint_sources_are_retained_and_unique(self):
        book = CheckBook()
        book.issue("1001", "vendor-1", "125.00", "invoice-1", "actor-1")
        book.mark("1001", "void", "actor-2", "duplicate", source_id="void-evidence")
        self.assertEqual(book.status_history("1001")[-1]["source_id"], "void-evidence")
        with self.assertRaises(CheckError):
            book.reprint("1001", "actor-3", "printer jam", source_id="void-evidence")

        book2 = CheckBook()
        book2.issue("1002", "vendor-2", "25.00", "invoice-2", "actor-1")
        reprint = book2.reprint("1002", "actor-2", "printer jam", source_id="reprint-evidence")
        self.assertEqual(reprint["source_id"], "reprint-evidence")

    def test_issue_batch_is_atomic(self):
        book = CheckBook()
        with self.assertRaises(CheckError):
            book.issue_batch((
                {"number": "1001", "payee_id": "vendor-1", "amount": "10.00",
                 "source_id": "invoice-1", "actor_id": "actor-1"},
                {"number": "1001", "payee_id": "vendor-2", "amount": "20.00",
                 "source_id": "invoice-2", "actor_id": "actor-1"},
            ))
        self.assertEqual(book.checks(), ())

    def test_issue_batch_returns_recorded_checks(self):
        book = CheckBook()
        checks = book.issue_batch((
            {"number": "1001", "payee_id": "vendor-1", "amount": "10.00",
             "source_id": "invoice-1", "actor_id": "actor-1"},))
        self.assertEqual(checks[0]["number"], "1001")


if __name__ == "__main__":
    unittest.main()
