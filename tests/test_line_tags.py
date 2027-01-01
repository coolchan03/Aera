"""A tag on one line of a split entry: the reports by job follow the line, the other lines keep the entry's tag."""
import unittest
from decimal import Decimal

import test_sales_and_statements as base
from aera.ui import book_links, entry_service, services


class LineTagTests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_one_line_of_a_split_entry_can_belong_to_another_job(self):
        ids = {kind: identity for identity, _name, kind in self.accounts}
        bank, expense = ids["BANK"], ids["EXPENSE"]
        other = next(i for i, _n, k in self.accounts if k == "EXPENSE" and i != expense)
        names = {identity: name for identity, name, _kind in self.accounts}
        command = entry_service.new_split_command(self.ws, "2026-03-01", "Supplies", [
            (expense, Decimal("60.00"), ""), (other, Decimal("40.00"), ""), (bank, Decimal("-100.00"), "")])
        entry_service.post_command(self.ws, command)
        services.set_entry_tags(self.ws, command.command_id, job="Kitchen")
        services.set_entry_tags(self.ws, command.command_id, account=names[other], job="Roof")
        rows = services.run_report(self.ws, "by_job", "2026-01-01", "2026-12-31").rows
        self.assertEqual(list(rows[0][2:]), ["Kitchen", "Roof", "Total"])
        self.assertEqual(list(rows[-1][2:]), ["-60.00", "-40.00", "-100.00"])
        self.assertEqual(sorted((job, str(amount)) for job, _account, amount in book_links.job_costs(self.ws)),
                         [("Kitchen", "60.00"), ("Roof", "40.00")])
        self.assertIn("40.00", services.tag_entries_text(self.ws, "2026-01-01", "2026-12-31", "by_job", "Roof",
                                                         names[other]))
        services.set_entry_tags(self.ws, command.command_id, account=other, job="")
        rows = services.run_report(self.ws, "by_job", "2026-01-01", "2026-12-31").rows
        self.assertEqual(list(rows[0][2:]), ["Kitchen", "Total"])
        with self.assertRaises(ValueError):
            services.set_entry_tags(self.ws, command.command_id, account="No such account", job="x")


if __name__ == "__main__":
    unittest.main()
