import io
import unittest
from datetime import date
from decimal import Decimal

from aera.check_flow import CheckBook
from aera.checks import CheckLayout, LayoutField
from aera.pay_stubs import PayStubError, StubLayout, check_draft_for_result, render_stub_pdf, stub_lines
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, approve_run, run_payroll

D = Decimal
ACCOUNT = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
PERIOD = (date(2026, 1, 1), date(2026, 1, 14))
LAYOUT = StubLayout(page_width=D("612"), page_height=D("792"), left=D("54"), top=D("720"),
                    line_height=D("16"), font_size=D("11"))


def approved_run(name="Synthetic Employee (Test)"):
    emp = EmployeeInput("E-1", name, "TX", "single", 26, None, D("0"), None, D("2000.00"), D("40"), D("1.5"),
                        W4Inputs(False, D("0"), D("0"), D("0"), D("0")), (), (), D("0"), D("0"), D("0"))
    rules = StateRules(confirmed={"TX": ("https://example.invalid/synthetic-primary-source", "2026-12-17")})
    run = run_payroll("RUN-1", date(2026, 1, 15), (emp,), "prep.user", 2026, rules)
    return approve_run(run, "approver.user")


def check_layout():
    return CheckLayout(D("215.90"), D("88.90"), (
        LayoutField("date", D("170"), D("5"), D("35"), D("6")),
        LayoutField("payee", D("20"), D("25"), D("120"), D("8")),
        LayoutField("amount", D("170"), D("25"), D("35"), D("8")),
        LayoutField("memo", D("20"), D("70"), D("80"), D("6")),
    ))


def extracted_text(pdf_bytes):
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover
        raise unittest.SkipTest("pypdf is not installed")
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(page.extract_text() for page in reader.pages)


class StubContentTests(unittest.TestCase):
    def setUp(self):
        self.run = approved_run()
        self.result = self.run.results[0]

    def test_stub_lines_carry_earnings_deductions_taxes_net_period_and_check_number(self):
        text = "\n".join(stub_lines(self.result, self.run, PERIOD, 1001))
        for needle in ("Check No. 1001", "2026-01-01 to 2026-01-14", "Gross pay 2000.00",
                       "Federal income tax withholding 156.15", "Social Security 124.00", "Medicare 29.00",
                       "Net pay 1690.85"):
            self.assertIn(needle, text)

    def test_unapproved_run_has_no_stub(self):
        emp = EmployeeInput("E-1", "Synthetic", "TX", "single", 26, None, D("0"), None, D("2000.00"), D("40"),
                            D("1.5"), W4Inputs(False, D("0"), D("0"), D("0"), D("0")), (), (), D("0"), D("0"),
                            D("0"))
        draft_run = run_payroll("RUN-3", date(2026, 1, 15), (emp,), "prep.user", 2026,
                       StateRules(confirmed={"TX": ("https://example.invalid/x", "2026-12-17")}))
        with self.assertRaises(PayStubError):
            stub_lines(draft_run.results[0], draft_run, PERIOD, 1001)


class StubPdfTests(unittest.TestCase):
    def test_pdf_text_extracts_the_stub_lines(self):
        run = approved_run()
        pdf = render_stub_pdf(run.results[0], run, PERIOD, 1001, LAYOUT)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        text = extracted_text(pdf)
        self.assertIn("Check No. 1001", text)
        self.assertIn("Net pay 1690.85", text)

    def test_special_characters_in_names_are_escaped_and_survive(self):
        run = approved_run(name="Synthetic (Test) \\ Name")
        text = extracted_text(render_stub_pdf(run.results[0], run, PERIOD, 1002, LAYOUT))
        self.assertIn("Synthetic (Test) \\ Name", text)

    def test_caller_layout_that_cannot_fit_the_lines_is_refused(self):
        run = approved_run()
        tiny = StubLayout(D("612"), D("792"), D("54"), D("40"), D("16"), D("11"))
        with self.assertRaises(PayStubError):
            render_stub_pdf(run.results[0], run, PERIOD, 1001, tiny)

    def test_zero_or_negative_net_pay_is_refused(self):
        run = approved_run()
        result = run.results[0]
        broke = type(result)(**{**result.__dict__, "net_pay": D("0")})
        with self.assertRaises(PayStubError):
            render_stub_pdf(broke, run, PERIOD, 1001, LAYOUT)


class CheckVoucherTests(unittest.TestCase):
    def test_voucher_lines_total_the_net_pay_and_post_to_a_check_book(self):
        run = approved_run()
        draft = check_draft_for_result(run.results[0], run, PERIOD, "PAY-1")
        self.assertEqual(draft.amount, D("1690.85"))
        self.assertEqual(draft.voucher_lines, (("Net pay to employee", "net pay", D("1690.85")),))
        book = CheckBook.open(ACCOUNT, 1001, check_layout()).print_check(draft)
        self.assertEqual(len(book.vouchers), 1)
        self.assertEqual(book.vouchers[0].number, 1001)
        self.assertEqual(book.vouchers[0].amount, D("1690.85"))


if __name__ == "__main__":
    unittest.main()
