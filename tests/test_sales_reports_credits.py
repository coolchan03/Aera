"""Sales reports take off credit notes, and not bad debt write-offs."""
import unittest

import test_sales_and_statements as base
from aera import itemized_documents
from aera.storage import CompanyStore
from aera.ui import services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def invoice(self):
        fields = {"kind": "AR", "party_id": services.list_parties(self.ws)[0]["id"], "posted_on": "2026-03-01",
                  "due_date": "2026-03-31", "tax_rate": "10", "tax_account":
                  next(i for i, _n, t in self.accounts if t == "LIABILITY"),
                  "lines": [{"description": "Work", "quantity": "1", "unit_price": "100.00", "taxable": True,
                             "account_id": next(i for i, _n, t in self.accounts if t == "INCOME")}]}
        doc_id = itemized_documents.approve_document(CompanyStore(self.ws.path), fields)
        services.post_document(self.ws, doc_id)
        return doc_id

    def totals(self):
        return [list(services.run_report(self.ws, kind, "2026-01-01", "2026-12-31").rows)[-1][-1]
                for kind in ("by_customer", "sales_by_rep", "sales_by_item")]

    def test_credit_note_reduces_sales_and_write_off_does_not(self):
        cancelled, unpaid = self.invoice(), self.invoice()
        self.assertEqual(self.totals(), ["220.00", "200.00", "200.00"])
        services.credit_document(self.ws, cancelled, "110.00", "2026-03-02")
        self.assertEqual(self.totals(), ["110.00", "100.00", "100.00"])
        expense = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        services.write_off_document(self.ws, unpaid, "110.00", "2026-03-03", expense)
        self.assertEqual(self.totals(), ["110.00", "100.00", "100.00"])

    def test_a_credit_counts_in_the_period_it_is_dated(self):
        doc_id = self.invoice()
        services.credit_document(self.ws, doc_id, "55.00", "2026-04-02")
        services.credit_document(self.ws, doc_id, "55.00", "2026-05-02")
        run = lambda start, end: [list(services.run_report(self.ws, kind, start, end).rows)[-1][-1]
                                  for kind in ("by_customer", "sales_by_rep", "sales_by_item")]
        self.assertEqual(run("2026-03-01", "2026-03-31"), ["110.00", "100.00", "100.00"])
        self.assertEqual(run("2026-04-01", "2026-04-30"), ["-55.00", "-50.00", "-50.00"])
        self.assertEqual(run("2026-01-01", "2026-12-31"), ["0.00", "0.00", "0.00"])

    def test_a_credit_on_account_comes_off_the_reps_sales(self):
        from aera.ui import party_credits
        self.invoice()
        customer = services.list_parties(self.ws)[0]["id"]
        income = next(i for i, _n, t in self.accounts if t == "INCOME")
        party_credits.record(self.ws, customer, "2026-03-05", "30.00", income)
        rows = services.run_report(self.ws, "sales_by_rep", "2026-01-01", "2026-12-31").rows
        self.assertEqual(list(rows)[-1][-1], "70.00")


if __name__ == "__main__":
    unittest.main()
