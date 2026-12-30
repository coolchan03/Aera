"""A one-time posting that was voided can be posted again."""
import unittest
from decimal import Decimal as D

from aera.ui import book_links, services
from tests import test_itemized_inventory as base


class Tests(base.ItemizedInventoryBase):
    def post(self):
        book_links.post_once(self.ws, "accrual|Insurance|2026-02", "2026-02-01", "Insurance",
                             "Office and administration", "Operating bank", D("100.00"))

    def test_void_frees_the_key(self):
        self.post()
        with self.assertRaisesRegex(ValueError, "already posted"):
            self.post()
        services.void_posting(self.ws, self.postings()[-1]["command_id"], "2026-02-02", "Wrong amount")
        self.assertFalse(book_links.already_posted(self.ws, "accrual|Insurance|2026-02"))
        self.post()
        with self.assertRaisesRegex(ValueError, "already posted"):
            self.post()


if __name__ == "__main__":
    unittest.main()
