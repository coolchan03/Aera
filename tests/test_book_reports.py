import unittest
from decimal import Decimal as D

from aera import book_reports as b
from aera.ar_ap import ReceivablesBook

NAMES = {"c1": "Acme (synthetic)", "v1": "Supplier (synthetic)", "bank": "Bank", "ar": "Receivable",
         "ap": "Payable", "sales": "Sales", "rent": "Rent"}
TYPES = {"bank": "ASSET", "ar": "RECEIVABLE", "ap": "PAYABLE", "sales": "INCOME", "rent": "EXPENSE"}


class Link:
    def __init__(self, command_id, posted_on):
        self.command_id, self.posted_on, self.broken_by = command_id, posted_on, ""


def posting(command_id, on, *splits):
    return {"command_id": command_id, "posted_on": on, "description": command_id, "splits": list(splits)}


def company():
    book = ReceivablesBook()
    book.create("AR", "INV1", "c1", D("100"), "2026-01-10")
    book.pay("INV1", "p1", D("40"), "2026-02-05")
    book.create("AP", "B1", "v1", D("30"), "2026-03-01")
    postings = [posting("inv", "2026-01-10", ("ar", "100"), ("sales", "-100")),
                posting("pay", "2026-02-05", ("bank", "40"), ("ar", "-40")),
                posting("direct", "2026-02-20", ("rent", "15"), ("bank", "-15"))]
    return book, {"INV1": Link("inv", "2026-01-10")}, postings


class Tests(unittest.TestCase):
    def test_aging_and_open(self):
        book = company()[0]
        rows, columns = b.aging(book, "AR", "2026-03-31", NAMES)
        self.assertEqual((rows[1][0], rows[-1][-1], columns), ("Acme (synthetic)", "60.00", len(rows[0]) - 1))
        rows, _ = b.open_documents(book, "AR", "2026-01-31", NAMES)
        self.assertEqual(rows[1][1:], ["INV1", "2026-01-10", "21", "100.00", "100.00"])
        self.assertEqual(b.open_documents(book, "AP", "2026-03-31", NAMES)[0][-1][-1], "30.00")

    def test_statement(self):
        book, links, _ = company()
        rows, _ = b.statements(book, "2026-02-01", "2026-02-28", NAMES, links)
        self.assertEqual([(r[2], r[3], r[4]) for r in rows[1:]],
                         [("Balance brought forward", "", "100.00"), ("Payment p1 on INV1", "-40.00", "60.00"),
                          ("Balance due", "", "60.00")])

    def test_cash_basis(self):
        book, links, postings = company()
        rows, missing = b.cash_basis_profit_and_loss(postings, book, links, TYPES, "2026-01-01", "2026-01-31", NAMES)
        self.assertEqual((rows[-1], missing), (["Net income", "", "0.00"], 0))  # invoiced, not yet paid
        rows, _ = b.cash_basis_profit_and_loss(postings, book, links, TYPES, "2026-02-01", "2026-02-28", NAMES)
        self.assertEqual(rows[1:], [["Income", "Sales", "40.00"], ["Total income", "", "40.00"],
                                    ["Expense", "Rent", "15.00"], ["Total expenses", "", "15.00"],
                                    ["Net income", "", "25.00"]])

    def test_cash_basis_parts_add_back_to_the_invoice(self):
        book = ReceivablesBook()
        book.create("AR", "I", "c1", D("100"), "2026-01-01")
        for index, amount in enumerate(("33.33", "33.33", "33.34")):
            book.pay("I", f"p{index}", D(amount), f"2026-0{index + 2}-01")
        postings = [posting("i", "2026-01-01", ("ar", "100"), ("sales", "-33.33"), ("sales", "-66.67"))]
        rows, _ = b.cash_basis_profit_and_loss(postings, book, {"I": Link("i", "2026-01-01")}, TYPES,
                                               "2026-01-01", "2026-12-31", NAMES)
        self.assertEqual(rows[-1], ["Net income", "", "100.00"])

    def test_journal_and_year_before(self):
        rows, _ = b.journal(company()[2], "2026-01-01", "2026-12-31", NAMES)
        self.assertEqual(rows[-1][3:], ["155.00", "155.00"])
        self.assertEqual(b.year_before("2028-02-29"), "2027-02-28")
        now = [["Section", "Account", "Amount"], ["Income", "Sales", "150.00"], ["Net income", "", "150.00"]]
        then = [["Section", "Account", "Amount"], ["Income", "Sales", "100.00"], ["Income", "Fees", "10.00"],
                ["Net income", "", "110.00"]]
        rows, columns = b.against_previous_year(now, then, 2)
        self.assertEqual(rows[1], ["Income", "Sales", "150.00", "100.00", "50.00", "50.0"])
        self.assertEqual(rows[2], ["Income", "Fees", "0.00", "10.00", "-10.00", "-100.0"])
        self.assertEqual(columns, 4)


if __name__ == "__main__":
    unittest.main()
