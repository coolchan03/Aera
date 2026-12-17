import unittest
from dataclasses import replace

from aera.imports import parse_ofx, check_statement_completeness, OfxTransaction
from tests.test_import_ofx import OFX


class CompletenessTests(unittest.TestCase):
    def test_clean_statement_has_no_issues(self):
        stmt = parse_ofx(OFX)
        self.assertEqual(check_statement_completeness(stmt), [])

    def test_transaction_outside_statement_period_is_flagged(self):
        stmt = parse_ofx(OFX)
        late = replace(stmt.transactions[0], posted="2026-02-15")
        stmt = replace(stmt, transactions=(late,) + stmt.transactions[1:])
        issues = check_statement_completeness(stmt)
        self.assertEqual([i.kind for i in issues], ["outside_period"])

    def test_repeated_fitid_is_flagged_as_possible_duplicate(self):
        stmt = parse_ofx(OFX)
        dup = stmt.transactions[1]
        stmt = replace(stmt, transactions=(stmt.transactions[0], replace(dup, fitid=stmt.transactions[0].fitid)))
        self.assertIn("repeated_fitid", [i.kind for i in check_statement_completeness(stmt)])


if __name__ == "__main__":
    unittest.main()
