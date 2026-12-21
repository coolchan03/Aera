"""Bank statement categorisation proposals (foundation)."""
import unittest
from decimal import Decimal

from aera.bank_categorization import (
    BankLine, Categorizer, apply_decisions,
)


class BankCategorizationTests(unittest.TestCase):
    def _accounts(self):
        return [
            {"account_id": "acc-sales", "name": "Sales"},
            {"account_id": "acc-rent", "name": "Rent expense"},
            {"account_id": "acc-bank", "name": "Bank"},
        ]

    def _lines(self):
        return [
            BankLine("2026-01-05", "Customer sale payment", Decimal("100.00")),
            BankLine("2026-01-06", "Office rent January", Decimal("-50.00")),
            BankLine("2026-01-07", "Unknown wire transfer", Decimal("-10.00")),
        ]

    def test_proposal_requires_approval(self):
        c = Categorizer()
        p = c.propose(self._lines(), self._accounts())
        self.assertTrue(p.requires_approval)
        self.assertFalse(p.approved)
        self.assertEqual(len(p.lines), 3)

    def test_keyword_categorisation(self):
        c = Categorizer()
        p = c.propose(self._lines(), self._accounts())
        # sale -> sales
        self.assertEqual(p.lines[0].suggested_account_id, "acc-sales")
        # rent -> rent expense
        self.assertEqual(p.lines[1].suggested_account_id, "acc-rent")
        # unknown -> question
        self.assertIsNone(p.lines[2].suggested_account_id)
        self.assertTrue(len(p.questions) >= 1)

    def test_llm_path_used_when_provided(self):
        def llm(prompt, items):
            return [{"account_id": "acc-bank", "confidence": 0.9, "reason": "llm", "question": None}
                    for _ in items]
        c = Categorizer(llm=llm)
        p = c.propose(self._lines(), self._accounts())
        self.assertEqual(p.lines[0].suggested_account_id, "acc-bank")
        self.assertAlmostEqual(p.lines[0].confidence, 0.9)

    def test_llm_failure_falls_back(self):
        def llm(prompt, items):
            raise RuntimeError("boom")
        c = Categorizer(llm=llm)
        p = c.propose(self._lines(), self._accounts())
        self.assertEqual(p.lines[0].suggested_account_id, "acc-sales")

    def test_apply_decisions_resolves(self):
        c = Categorizer()
        p = c.propose(self._lines(), self._accounts())
        apply_decisions(p, {2: "acc-bank"})
        self.assertEqual(p.final_account(2), "acc-bank")
        self.assertEqual(len(p.unresolved()), 0)
        self.assertTrue(p.approved)


if __name__ == "__main__":
    unittest.main()
