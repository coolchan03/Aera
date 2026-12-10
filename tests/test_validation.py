import unittest
from dataclasses import replace
from datetime import date
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.validation import ValidationError, validate_posting

COMPANY = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
COMMAND = "33333333-3333-4333-8333-333333333333"
CASH = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
SALES = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

def book(**changes):
    return replace(BookView(COMPANY, "USD", 100, (
        AccountView(CASH, COMPANY, "USD", 100, "BANK"),
        AccountView(SALES, COMPANY, "USD", 100, "INCOME"),
    )), **changes)

def command(**changes):
    return replace(PostingCommand(COMMAND, COMPANY, "2026-11-30", "USD",
        "Customer receipt", (SplitInput(CASH, "125.25"), SplitInput(SALES, "-125.25"))),
        **changes)

class ValidationTests(unittest.TestCase):
    def assert_code(self, code, item=None, snapshot=None, **kwargs):
        with self.assertRaises(ValidationError) as cm:
            validate_posting(item or command(), snapshot or book(), **kwargs)
        self.assertIn(code, {issue.code for issue in cm.exception.issues})

    def test_balanced_journal_has_exact_units_and_stable_hash(self):
        result = validate_posting(command(), book())
        self.assertEqual([s.value_minor for s in result.splits], [12525, -12525])
        self.assertEqual(result.posted_on, date(2026, 11, 30))
        self.assertEqual(result.request_hash, validate_posting(command(), book()).request_hash)
        self.assertNotEqual(result.request_hash, validate_posting(
            command(description="Different evidence"), book()).request_hash)

    def test_decimal_equivalent_forms_share_canonical_hash(self):
        short = command(splits=(SplitInput(CASH, "1"), SplitInput(SALES, "-1")))
        padded = command(splits=(SplitInput(CASH, "1.00"), SplitInput(SALES, "-1.00")))
        self.assertEqual(validate_posting(short, book()).request_hash,
                         validate_posting(padded, book()).request_hash)

    def test_one_cent_imbalance_is_rejected(self):
        self.assert_code("entry.unbalanced", command(
            splits=(SplitInput(CASH, "10.00"), SplitInput(SALES, "-9.99"))))

    def test_no_zero_or_single_split_posting(self):
        self.assert_code("entry.splits", command(splits=(SplitInput(CASH, "1"),)))
        self.assert_code("amount.zero", command(
            splits=(SplitInput(CASH, "0"), SplitInput(SALES, "0"))))

    def test_numeric_input_is_exact_and_bounded(self):
        cases = [(1.5, "amount.format"), (True, "amount.format"), (None, "amount.format"),
                 ("NaN", "amount.format"), ("Infinity", "amount.format"),
                 ("1e2", "amount.format"), (" 1.00", "amount.format"),
                 ("0.001", "amount.precision"), ("92233720368547758.08", "amount.overflow")]
        for value, code in cases:
            with self.subTest(value=value):
                self.assert_code(code, command(splits=(SplitInput(CASH, value),
                                                        SplitInput(SALES, "-1"))))

    def test_more_than_currency_precision_rejected_without_rounding(self):
        self.assert_code("amount.precision", command(splits=(
            SplitInput(CASH, "1.005"), SplitInput(SALES, "-1.005"))))

    def test_account_must_exist_and_belong_to_company(self):
        self.assert_code("account.missing", command(splits=(
            SplitInput("cccccccccccccccccccccccccccccccc", "1"), SplitInput(SALES, "-1"))))
        foreign = replace(book().accounts[0], company_id=OTHER)
        self.assert_code("account.company", snapshot=book(accounts=(foreign, book().accounts[1])))
        self.assert_code("entry.company", command(company_id=OTHER))

    def test_receivable_and_payable_are_postable_but_other_control_accounts_are_not(self):
        for account_type in ("RECEIVABLE", "PAYABLE"):
            account = replace(book().accounts[0], account_type=account_type)
            validated = validate_posting(command(), book(accounts=(account, book().accounts[1])))
            self.assertEqual(validated.splits[0].account_id, CASH)
        for field in ({"placeholder": True}, {"inactive": True}, {"account_type": "ROOT"},
                      {"account_type": "STOCK"}, {"account_type": "TRADING"}):
            with self.subTest(field=field):
                account = replace(book().accounts[0], **field)
                self.assert_code("account.nonpostable",
                                 snapshot=book(accounts=(account, book().accounts[1])))

    def test_same_account_can_have_distinct_splits(self):
        result = validate_posting(command(splits=(SplitInput(CASH, "5", "First"),
            SplitInput(CASH, "7", "Second"), SplitInput(SALES, "-12"))), book())
        self.assertEqual(len(result.splits), 3)

    def test_multicurrency_rejected_explicitly(self):
        self.assert_code("entry.currency", command(currency="EUR"))
        account = replace(book().accounts[0], currency="EUR")
        self.assert_code("account.currency", snapshot=book(accounts=(account, book().accounts[1])))

    def test_currency_fraction_is_not_assumed_to_be_cents(self):
        snapshot = BookView(COMPANY, "JPY", 1, (
            AccountView(CASH, COMPANY, "JPY", 1, "BANK"),
            AccountView(SALES, COMPANY, "JPY", 1, "INCOME")))
        entry = command(currency="JPY", splits=(SplitInput(CASH, "125"), SplitInput(SALES, "-125")))
        self.assertEqual(validate_posting(entry, snapshot).splits[0].value_minor, 125)
        self.assert_code("amount.precision", replace(entry, splits=(
            SplitInput(CASH, "1.1"), SplitInput(SALES, "-1.1"))), snapshot)

    def test_period_lock_is_inclusive_and_date_is_valid(self):
        self.assert_code("period.locked", closed_through=date(2026, 11, 30))
        self.assertEqual(validate_posting(command(), book(), date(2026, 11, 29)).posted_on,
                         date(2026, 11, 30))
        self.assert_code("entry.date", command(posted_on="2026-02-30"))
        self.assert_code("entry.date", command(posted_on="20261130"))

    def test_nonposting_documents_and_malformed_identifiers_rejected(self):
        for kind in ("estimate", "purchase_order", "draft", "payroll"):
            self.assert_code("entry.kind", command(kind=kind))
        self.assert_code("entry.id", command(command_id=""))
        self.assert_code("entry.description", command(description="  "))

if __name__ == "__main__":
    unittest.main()
