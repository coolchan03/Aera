import unittest
from decimal import Decimal

from aera.checks import CheckError, CheckRegister, PositivePaySpec, positive_pay_from_spec
from aera.attachments import AttachmentSet

ACCOUNT = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def register():
    reg = CheckRegister(account=ACCOUNT, next_number=500)
    reg, _ = reg.issue("2026-12-01", "Synthetic Vendor", Decimal("12.50"))
    reg, _ = reg.issue("2026-12-02", "Synthetic Vendor B", Decimal("7.00"))
    reg = reg.void(501, "misprinted", "accountant")
    return reg


class PositivePaySpecTests(unittest.TestCase):
    def test_caller_spec_controls_columns_delimiter_and_amount_places(self):
        spec = PositivePaySpec(columns=("check_number", "amount"), delimiter="|", header=False,
                               amount_places=2, include_void=False)
        text = positive_pay_from_spec(register(), spec)
        self.assertEqual(text.splitlines(), ["500|12.50"])

    def test_void_rows_are_included_only_when_spec_asks(self):
        spec = PositivePaySpec(columns=("check_number", "status"), delimiter=",", header=True,
                               amount_places=2, include_void=True)
        lines = positive_pay_from_spec(register(), spec).splitlines()
        self.assertEqual(lines, ["check_number,status", "500,issued", "501,void"])

    def test_unknown_column_and_bad_places_are_rejected(self):
        with self.assertRaises(CheckError):
            PositivePaySpec(columns=("check_number", "routing"), delimiter=",", header=False,
                            amount_places=2, include_void=False)
        with self.assertRaises(CheckError):
            PositivePaySpec(columns=("amount",), delimiter=",", header=False,
                            amount_places=-1, include_void=False)

    def test_no_bank_layout_is_assumed_without_a_spec(self):
        with self.assertRaises(TypeError):
            positive_pay_from_spec(register())


class AttachmentTests(unittest.TestCase):
    def test_several_attachments_per_transaction_are_hashed_and_verified(self):
        s = AttachmentSet("TX-1")
        s = s.add("a1", "receipt.txt", b"synthetic receipt")
        s = s.add("a2", "bill.txt", b"synthetic bill")
        self.assertEqual(len(s.attachments), 2)
        self.assertTrue(s.verify("a1", b"synthetic receipt"))
        self.assertFalse(s.verify("a1", b"tampered"))

    def test_identical_content_twice_on_one_transaction_is_rejected(self):
        from aera.attachments import AttachmentError
        s = AttachmentSet("TX-1").add("a1", "r.txt", b"same")
        with self.assertRaises(AttachmentError):
            s.add("a2", "copy.txt", b"same")


if __name__ == "__main__":
    unittest.main()
