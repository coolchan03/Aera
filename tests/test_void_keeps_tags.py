"""Voiding an entry takes its cost back out of the job it was tagged with."""
import unittest
from decimal import Decimal as D

from aera.ui import book_links, entry_service, services
from tests import test_itemized_inventory as base


class Tests(base.ItemizedInventoryBase):
    def test_reversal_carries_the_job_tag(self):
        entry_service.post_command(self.ws, entry_service.new_register_command(
            self.ws, self.ids["Operating bank"], self.office, "2026-02-01", "Lumber", None, D("40.00")))
        cost = self.postings()[-1]["command_id"]
        services.set_entry_tags(self.ws, cost, job="Deck")
        self.assertEqual(book_links.job_costs(self.ws), [("Deck", "Office and administration", D("40.00"))])
        services.void_posting(self.ws, cost, "2026-02-02", "Entered twice")
        self.assertEqual([total for _job, _account, total in book_links.job_costs(self.ws)], [D("0.00")])


if __name__ == "__main__":
    unittest.main()
