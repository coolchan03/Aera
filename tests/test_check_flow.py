import unittest
from decimal import Decimal

from aera.check_access import CheckAccessError
from aera.check_flow import CheckBook, CheckFlowError, CheckDraft
from aera.checks import CheckLayout, LayoutField

ACCOUNT = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
D = Decimal


def layout():
    return CheckLayout(D("215.90"), D("88.90"), (
        LayoutField("date", D("170"), D("5"), D("35"), D("6")),
        LayoutField("payee", D("20"), D("25"), D("120"), D("8")),
        LayoutField("amount", D("170"), D("25"), D("35"), D("8")),
        LayoutField("memo", D("20"), D("70"), D("80"), D("6")),
    ))


def draft(amount=D("125.50"), lines=None):
    lines = lines if lines is not None else (("6000 Supplies", "paper", D("100.00")),
                                             ("6010 Freight", "shipping", D("25.50")))
    return CheckDraft("DR-1", "Synthetic Vendor", amount, "2026-12-17", "Invoice 77", lines)


class CheckDraftTests(unittest.TestCase):
    def test_voucher_lines_must_total_the_check_amount_exactly(self):
        self.assertEqual(draft().amount, D("125.50"))
        with self.assertRaises(CheckFlowError):
            draft(lines=(("6000", "x", D("100.00")),))

    def test_payee_amount_and_memo_are_validated(self):
        with self.assertRaises(CheckFlowError):
            CheckDraft("DR-2", "", D("1.00"), "2026-12-17", "m", (("6000", "x", D("1.00")),))
        with self.assertRaises(CheckFlowError):
            CheckDraft("DR-3", "V", 1.0, "2026-12-17", "m", (("6000", "x", D("1.00")),))


class CheckBookFlowTests(unittest.TestCase):
    def book(self):
        return CheckBook.open(ACCOUNT, 3001, layout())

    def test_printing_issues_the_next_number_linked_to_the_voucher(self):
        book = self.book().print_check(draft())
        self.assertEqual(book.register.next_number, 3002)
        record = book.vouchers[0]
        self.assertEqual((record.number, record.payee, record.memo), (3001, "Synthetic Vendor", "Invoice 77"))
        self.assertEqual(book.register.get(3001).amount, D("125.50"))

    def test_layout_missing_a_required_field_is_rejected(self):
        bad = CheckLayout(D("215.90"), D("88.90"), (LayoutField("payee", D("1"), D("1"), D("10"), D("5")),))
        with self.assertRaises(CheckFlowError):
            CheckBook.open(ACCOUNT, 1, bad)

    def test_clerk_cannot_void_but_accountant_can_with_reason(self):
        book = self.book().print_check(draft())
        with self.assertRaises(CheckAccessError):
            book.void_check(3001, "clerk", "misprinted", "c.user")
        voided = book.void_check(3001, "accountant", "misprinted", "a.user")
        self.assertEqual(voided.register.get(3001).status, "void")
        self.assertEqual(voided.access_log[-1].outcome, "allowed")

    def test_reprint_is_role_gated_and_recorded_on_the_register(self):
        book = self.book().print_check(draft())
        with self.assertRaises(CheckAccessError):
            book.reprint_check(3001, "clerk", "jam", "c.user")
        reprinted = book.reprint_check(3001, "administrator", "printer jam", "admin.user")
        self.assertEqual(reprinted.register.get(3001).print_count, 2)

    def test_book_round_trips_through_json(self):
        book = self.book().print_check(draft())
        restored = CheckBook.from_json(book.to_json())
        self.assertEqual(restored.register.get(3001).amount, D("125.50"))
        self.assertEqual(restored.vouchers, book.vouchers)


if __name__ == "__main__":
    unittest.main()
