"""Forms 1099-NEC for 2026, checked against the dated IRS instructions fixture.

Every expected total below is added by hand from the payments listed.
"""
import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from aera.information_returns import (FORM_1099_NEC_2026, InformationReturnError,
                                      prepare_forms_1099_nec_2026)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "irs" /
                      "form-1099-nec-2026.json").read_text(encoding="utf-8"))


def pay(payee, amount, *, kind="nonemployee_compensation", payee_kind="individual",
        attorney=False, card=False, state=None, source=None, on=date(2026, 3, 2), name=None):
    return {"payee_id": payee, "payee_name": name or payee.title(), "payee_kind": payee_kind,
            "attorney": attorney, "kind": kind, "amount": amount, "paid_on": on,
            "paid_by_card": card, "source_id": source or f"bill-{payee}-{amount}-{kind}",
            "state": state}


class Form1099NecTests(unittest.TestCase):
    def test_rules_match_the_dated_fixture(self):
        self.assertEqual(FORM_1099_NEC_2026["nonemployee_compensation_threshold"],
                         Decimal(FIXTURE["rules"]["nonemployee_compensation_threshold"]))
        self.assertEqual(FORM_1099_NEC_2026["direct_sales_threshold"],
                         Decimal(FIXTURE["rules"]["direct_sales_threshold"]))

    def test_which_payees_need_a_form(self):
        state = {"state": "ZZ", "payer_state_id": "ZZ-123", "state_income": "1500.00",
                 "state_tax_withheld": "0.00"}
        result = prepare_forms_1099_nec_2026([
            pay("ann", "1500.00", state=state), pay("ann", "700.00", on=date(2026, 9, 1)),
            pay("bob", "1999.99"),
            pay("acme", "5000.00", payee_kind="corporation"),
            pay("law", "2500.00", payee_kind="corporation", attorney=True),
            pay("cara", "300.00"), pay("cara", "72.00", kind="backup_withholding"),
            pay("dan", "5000.00", kind="direct_sales"),
            pay("eve", "2500.00", card=True),
            pay("fay", "2600.00"), pay("fay", "600.00", kind="excess_golden_parachute"),
        ])
        forms = result["forms"]
        self.assertEqual(sorted(forms), ["ann", "cara", "dan", "fay", "law"])
        # Ann: 1,500 + 700 = 2,200, at or above $2,000.
        self.assertEqual(forms["ann"]["1a"], "2200.00")
        self.assertEqual(forms["ann"]["states"], ({"5": "0.00", "6": "ZZ ZZ-123", "7": "1500.00"},))
        # The law firm is a corporation, but attorneys' fees are still reported.
        self.assertEqual(forms["law"]["1a"], "2500.00")
        # Cara is below $2,000 but had $72.00 backup withholding.
        self.assertEqual((forms["cara"]["1a"], forms["cara"]["4"]), ("300.00", "72.00"))
        # Dan: $5,000 of direct sales checks box 2, with no dollar amount.
        self.assertIs(forms["dan"]["2"], True)
        self.assertEqual(forms["dan"]["1a"], "0.00")
        self.assertEqual((forms["fay"]["1a"], forms["fay"]["3"]), ("2600.00", "600.00"))
        reasons = {key: value["reason"] for key, value in result["not_required"].items()}
        self.assertEqual(reasons["bob"], "below the reporting thresholds")
        self.assertIn("corporation", reasons["acme"])
        self.assertIn("1099-K", reasons["eve"])
        # Totals: 2,200 + 300 + 0 + 2,600 + 2,500 = 7,600; backup withholding 72.00.
        self.assertEqual(dict(result["totals"]), {"count": 5, "1a": "7600.00", "4": "72.00"})
        # January 31, 2027 is a Sunday, so the forms are due Monday, February 1.
        self.assertEqual(result["due_to_irs"], FIXTURE["examples"]["january_31_2027_is_a_sunday"]["due"])
        self.assertEqual(len(result["sha256"]), 64)

    def test_refusals(self):
        cases = [
            ([pay("ann", "10.00", on=date(2025, 12, 31))], "paid in 2026"),
            ([pay("ann", "10.005")], "cents"),
            ([pay("ann", "-1.00")], "not negative"),
            ([pay("ann", "10.00", kind="rent")], "kind must be"),
            ([pay("ann", "10.00", payee_kind="llc")], "payee kind"),
            ([pay("ann", "10.00"), pay("ann", "10.00")], "repeats a source"),
            ([pay("ann", "10.00"), pay("ann", "11.00", name="Other Ann")], "different names"),
            ([pay("ann", "10.00", kind="backup_withholding", card=True)], "1099-K"),
            ([pay("ann", "100.00"), pay("ann", "200.00", kind="excess_golden_parachute")],
             "can't exceed"),
            ([pay("ann", "2000.00", state={"state": "ZZ"})], "state needs"),
            ([pay("ann", "2000.00", state={"state": s, "payer_state_id": "1", "state_income": "1.00",
                                            "state_tax_withheld": "0.00"},
                  source=f"bill-{s}") for s in ("AA", "BB", "CC")], "two states"),
            ([], "At least one"),
        ]
        for payments, message in cases:
            with self.subTest(message), self.assertRaisesRegex(InformationReturnError, message):
                prepare_forms_1099_nec_2026(payments)
        broken = pay("ann", "10.00")
        del broken["state"]
        with self.assertRaisesRegex(InformationReturnError, "needs exactly"):
            prepare_forms_1099_nec_2026([broken])


if __name__ == "__main__":
    unittest.main()


class Form1099NecAuditTests(unittest.TestCase):
    def test_results_are_frozen_and_inputs_checked(self):
        state = {"state": "ZZ", "payer_state_id": "ZZ-1", "state_income": "2500.00",
                 "state_tax_withheld": "10.00"}
        result = prepare_forms_1099_nec_2026([pay("ann", "2500.00", state=state)])
        with self.assertRaises(TypeError):
            result["forms"]["ann"]["states"][0]["5"] = "999.00"
        with self.assertRaisesRegex(InformationReturnError, "1099-K"):
            prepare_forms_1099_nec_2026([pay("dan", "6000.00", kind="direct_sales", card=True)])
        with self.assertRaisesRegex(InformationReturnError, "repeats a source"):
            prepare_forms_1099_nec_2026([pay("ann", "10.00", source="bill-1"),
                                         pay("bob", "10.00", source="bill-1")])
        with self.assertRaisesRegex(InformationReturnError, "rules need"):
            prepare_forms_1099_nec_2026([pay("ann", "10.00")], rules={})
