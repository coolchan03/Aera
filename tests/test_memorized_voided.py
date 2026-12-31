"""A memorized entry repeats the newest entry that was not voided, with its tags."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import entry_service, sales, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_voided_entries_are_not_repeated(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        cost = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        made = []
        for day, amount in (("2026-04-01", "100.00"), ("2026-05-01", "10000.00")):
            command = entry_service.new_register_command(self.ws, bank, cost, day, "Rent", None, D(amount))
            entry_service.post_command(self.ws, command)
            made.append(command.command_id)
        services.set_entry_tags(self.ws, made[0], job="Shop")
        services.void_posting(self.ws, made[1], "2026-05-02", "typo")
        sales.enter_again(self.ws, "Rent", "2026-06-01")
        new = next(p for p in entry_service.saved_postings(self.ws) if p["posted_on"] == "2026-06-01")
        self.assertEqual(sorted(D(v) for _a, v in new["splits"]), [D("-100.00"), D("100.00")])
        tags = load_state(CompanyStore(self.ws.path))["entry_tags"]
        self.assertEqual(tags[new["command_id"]], {"job": "Shop"})


if __name__ == "__main__":
    unittest.main()
