"""Amended 2026 Form 940, following the IRS steps for amending a return (M17.01).

Instructions for Form 940 (2026), "Can You Amend a Return?": check box a, fill
in every amount that should have been on the original and attach an
explanation. Expected values are worked out by hand in the comments.
"""
from types import MappingProxyType
import unittest

from aera.payroll import PayrollError, prepare_amended_form_940_2026, prepare_form_940_2026

SUMMARY = {"period_start": "2026-01-01", "period_end": "2026-12-31",
           "source_coverage_complete": True, "breakdown_complete": True,
           "liabilities_reconciled": True, "gross_wages": "15000.00", "source_ids": ("payroll-2026",)}
SOURCES = {"line9": ("state-a",), "line10": ("state-b",), "line11": ("state-c",)}


def inputs(b_exempt="0.00"):
    return dict(employee_wages={
        "a": {"payments": "10000.00", "exempt_payments": "0.00", "source_ids": ("w2-a",)},
        "b": {"payments": "5000.00", "exempt_payments": b_exempt, "source_ids": ("w2-b",)}},
        line9_adjustment="0.00", line10_adjustment="0.00", line11_credit_reduction="0.00",
        deposits="72.00", adjustment_source_ids=SOURCES)


class AmendedForm940Tests(unittest.TestCase):
    def test_exempt_payments_found_later_give_an_overpayment(self):
        original = prepare_form_940_2026(SUMMARY, **inputs())
        # Original: 15,000 paid; A's 3,000 over the 7,000 base, so 12,000 taxable and
        # 12,000 x 0.006 = 72.00, all deposited.
        self.assertEqual((original["lines"]["7"], original["lines"]["8"], original["lines"]["14"]),
                         ("12000.00", "72.00", "0.00"))
        amended = prepare_amended_form_940_2026(
            original, SUMMARY, explanation="1,000 of B's pay was exempt dependent care assistance.",
            explanation_source_ids=("benefits-statement-b",), **inputs(b_exempt="1000.00"))
        # Corrected: line 4 1,000; line 5 still 3,000 (B's 4,000 is under the base);
        # line 6 4,000; line 7 11,000; line 8 66.00; 72.00 deposited, so 6.00 overpaid.
        self.assertEqual({line: amended["lines"][line] for line in ("4", "5", "6", "7", "8", "12", "13",
                                                                    "14", "15a")},
                         {"4": "1000.00", "5": "3000.00", "6": "4000.00", "7": "11000.00",
                          "8": "66.00", "12": "66.00", "13": "72.00", "14": "0.00", "15a": "6.00"})
        self.assertEqual({line: dict(value) for line, value in amended["changes"].items()}, {
            "4": {"original": "0.00", "corrected": "1000.00", "difference": "1000.00"},
            "6": {"original": "3000.00", "corrected": "4000.00", "difference": "1000.00"},
            "7": {"original": "12000.00", "corrected": "11000.00", "difference": "-1000.00"},
            "8": {"original": "72.00", "corrected": "66.00", "difference": "-6.00"},
            "12": {"original": "72.00", "corrected": "66.00", "difference": "-6.00"},
            "15a": {"original": "0.00", "corrected": "6.00", "difference": "6.00"}})
        self.assertEqual((amended["amended"], amended["type_of_return_boxes"], amended["amends_sha256"]),
                         (True, ("a",), original["sha256"]))
        self.assertIn("benefits-statement-b", amended["source_ids"])
        self.assertEqual(len(amended["sha256"]), 64)
        # A second amendment compares with the return as last amended: 500 exempt instead
        # of 1,000 puts line 4 back to 500, line 7 to 11,500 and line 8 to 69.00.
        again = prepare_amended_form_940_2026(amended, SUMMARY, explanation="Only 500 was exempt.",
                                              explanation_source_ids=("benefits-correction",),
                                              **inputs(b_exempt="500.00"))
        self.assertEqual(again["amends_sha256"], amended["sha256"])
        self.assertEqual(dict(again["changes"]["8"]),
                         {"original": "66.00", "corrected": "69.00", "difference": "3.00"})
        self.assertEqual(again["lines"]["15a"], "3.00")

    def test_refusals(self):
        original = prepare_form_940_2026(SUMMARY, **inputs())
        with self.assertRaisesRegex(PayrollError, "nothing to amend"):
            prepare_amended_form_940_2026(original, SUMMARY, explanation="Checked again",
                                          explanation_source_ids=("review",), **inputs())
        with self.assertRaisesRegex(PayrollError, "needs an explanation"):
            prepare_amended_form_940_2026(original, SUMMARY, explanation=" ",
                                          explanation_source_ids=("review",), **inputs("1000.00"))
        with self.assertRaisesRegex(PayrollError, "needs source IDs"):
            prepare_amended_form_940_2026(original, SUMMARY, explanation="Exempt pay",
                                          explanation_source_ids=(), **inputs("1000.00"))
        with self.assertRaisesRegex(PayrollError, "needs every amount"):
            prepare_amended_form_940_2026(original, SUMMARY, explanation="Exempt pay",
                                          explanation_source_ids=("review",), employee_wages={})
        # Rehashing a changed form doesn't help when its sources are gone.
        import hashlib
        import json as json_module
        stripped = {key: value for key, value in original.items() if key != "sha256"}
        stripped["source_ids"] = ()
        plain = json_module.loads(json_module.dumps(
            {key: dict(value) if isinstance(value, MappingProxyType) else value
             for key, value in stripped.items()}))
        stripped["sha256"] = hashlib.sha256(json_module.dumps(
            plain, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        with self.assertRaisesRegex(PayrollError, "no source IDs"):
            prepare_amended_form_940_2026(MappingProxyType(stripped), SUMMARY, explanation="Exempt pay",
                                          explanation_source_ids=("review",), **inputs("1000.00"))
        tampered = MappingProxyType({**original, "lines": MappingProxyType(
            {**original["lines"], "8": "70.00"})})
        with self.assertRaisesRegex(PayrollError, "changed after it was prepared"):
            prepare_amended_form_940_2026(tampered, SUMMARY, explanation="Exempt pay",
                                          explanation_source_ids=("review",), **inputs("1000.00"))


if __name__ == "__main__":
    unittest.main()
