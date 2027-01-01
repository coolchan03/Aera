"""Card payments and refunds are left out of what a 1099 reports."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import sales, services, tax_forms_service


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_card_and_refunds(self):
        bank = next(n for _i, n, t in self.accounts if t == "BANK")
        card = next(n for _i, n, t in self.accounts if t == "CREDIT")
        party = services.save_party(self.ws, {"kind": "vendor", "name": "Sub", "form_1099": "yes"})
        party = party["id"] if isinstance(party, dict) else party
        bills = []
        for amount in ("3000.00", "500.00"):
            bill = services.create_document(self.ws, "AP", party, amount, "2026-03-01")
            services.post_document(self.ws, bill)
            bills.append(bill)
        sales.pay_bills(self.ws, [(bills[0], "")], "2026-03-02", bank)
        sales.pay_bills(self.ws, [(bills[1], "")], "2026-03-02", card)
        payment = next(d for d in services.report_documents(self.ws, "2026-01-01", "2026-12-31", "by_vendor")["Sub"]
                       if d["id"] == bills[0])
        self.assertEqual(payment["paid"], "3000.00")
        from aera.company_records import load_state
        from aera.storage import CompanyStore
        doc = next(d for d in load_state(CompanyStore(self.ws.path))["receivables"].to_dict()["documents"]
                   if d["id"] == bills[0])
        services.refund_document(self.ws, bills[0], doc["payments"][0][0], "400.00", "2026-04-01")
        totals = lambda **kw: sum(D(a) for _v, _d, a in tax_forms_service.vendor_payments(self.ws, **kw))
        self.assertEqual((totals(), totals(by_card=True)), (D("2600.00"), D("500.00")))
        report = services.run_report(self.ws, "vendors_1099", "2026-01-01", "2026-12-31")
        self.assertEqual(list(report.rows[1][2:]), ["500.00", "2600.00"])


if __name__ == "__main__":
    unittest.main()
