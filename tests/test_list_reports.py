"""Contact lists and the account list."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import entry_service, report_view, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_lists(self):
        bank = next((i, n) for i, n, t in self.accounts if t == "BANK")
        income = next((i, n) for i, n, t in self.accounts if t == "INCOME")
        entry_service.post_command(self.ws, entry_service.new_register_command(
            self.ws, bank[0], income[0], "2026-05-01", "Sale", D("80.00"), None))
        services.save_party(self.ws, {"kind": "customer", "name": "Ada Co", "email": "ada@example.test"})
        accounts = services.run_report(self.ws, "account_list", "2026-01-01", "2026-12-31")
        balances = {row[1]: row[3] for row in accounts.rows[1:]}
        self.assertEqual((balances[bank[1]], balances[income[1]]), ("80.00", "80.00"))
        contacts = services.run_report(self.ws, "customer_contacts", "2026-01-01", "2026-12-31")
        self.assertIn(("Ada Co", "", "ada@example.test", "", "Active"), [tuple(r) for r in contacts.rows])
        trail = services.run_report(self.ws, "audit_trail", "2000-01-01", "2999-12-31")
        self.assertIn(("journal posted", "2026-05-01", "Sale", "80.00"), [tuple(r[2:]) for r in trail.rows])
        for result in (accounts, contacts, trail):
            for fmt in report_view.EXPORT_FORMATS:
                self.assertTrue(report_view.export_report(result, fmt))


if __name__ == "__main__":
    unittest.main()
