"""Each imported bank file is logged with its SHA-256 and the lines it added, and every entry posted from
it can be reversed together (M06). Synthetic data only."""
import hashlib
import unittest
from decimal import Decimal

from aera import bank_review
from aera.postings import read_postings
from tests.test_account_merge_and_status import CARD, MAPPING, Company


class ImportReversalTests(Company):
    def setUp(self):
        super().setUp()
        self.card = self.account("Card synthetic", "CREDIT")

    def load(self, data=CARD):
        return services_import(self, data)

    def test_import_is_logged_and_its_postings_reverse_together(self):
        self.load()
        (log,) = services.list_bank_imports(self.ws)
        self.assertEqual((log["sha256"], log["bytes"], len(log["provider_ids"])),
                         (hashlib.sha256(CARD).hexdigest(), len(CARD), 3))
        self.load()  # the same file again adds no lines and no log entry
        self.assertEqual(len(services.list_bank_imports(self.ws)), 1)
        first, second, third = log["provider_ids"]
        for line in (first, second):
            services.bank_categorise(self.ws, line, self.fuel)
            services.bank_post(self.ws, line, actor="t")
        before = len(read_postings(self.store))
        result = services.reverse_bank_import(self.ws, log["import_id"], reversal_date="2026-03-31",
                                              reason="Imported to the wrong card", actor="t")
        self.assertEqual(len(result["command_ids"]), 2)
        postings = read_postings(self.store)
        self.assertEqual(len(postings), before + 2)
        # 54.20 and 8.00 went to fuel; their reversals take 62.20 back out, leaving nothing.
        fuel = sum(Decimal(v) for p in postings for a, v in p["splits"] if a == self.fuel)
        self.assertEqual(fuel, Decimal("0"))
        self.assertTrue(all(p["description"].startswith("Reversal of ") for p in postings[before:]))
        self.assertEqual(services.list_bank_imports(self.ws)[0]["reversal"]["reason"], "Imported to the wrong card")
        # Running it again is refused and posts nothing.
        with self.assertRaisesRegex(bank_review.BankReviewError, "already reversed on 2026-03-31"):
            services.reverse_bank_import(self.ws, log["import_id"], reversal_date="2026-03-31", reason="again",
                                         actor="t")
        self.assertEqual(len(read_postings(self.store)), before + 2)

    def test_refusals(self):
        self.load()
        (log,) = services.list_bank_imports(self.ws)
        with self.assertRaisesRegex(bank_review.BankReviewError, "nothing to reverse"):
            services.reverse_bank_import(self.ws, log["import_id"], reversal_date="2026-03-31", reason="r", actor="t")
        with self.assertRaisesRegex(bank_review.BankReviewError, "not in this company"):
            services.reverse_bank_import(self.ws, "nope", reversal_date="2026-03-31", reason="r", actor="t")
        services.bank_categorise(self.ws, log["provider_ids"][0], self.fuel)
        services.bank_post(self.ws, log["provider_ids"][0], actor="t")
        with self.assertRaisesRegex(bank_review.BankReviewError, "requires a reason"):
            services.reverse_bank_import(self.ws, log["import_id"], reversal_date="2026-03-31", reason=" ", actor="t")


def services_import(test, data):
    return services.import_bank_file(test.ws, data, "card.csv", bank_account_id=test.card, granted_by="t",
                                     mapping=MAPPING)


from aera.ui import services  # noqa: E402

if __name__ == "__main__":
    unittest.main()
