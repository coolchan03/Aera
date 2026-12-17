"""Forms W-2c and W-3c, with every expected amount added by hand.

The rules come from the General Instructions for Forms W-2 and W-3 (2026),
which include Forms W-2c and W-3c (retrieved from IRS.gov on 2026-12-17).
"""
import unittest

from aera.payroll import (PayrollError, prepare_forms_w2_w3_2026,
                          prepare_forms_w2c_w3c_2026)


def original():
    return prepare_forms_w2_w3_2026({
        "emp-ada": {"1": "50000.00", "2": "5000.00", "3": "50000.00", "4": "3100.00",
                    "5": "50000.00", "6": "725.00", "7": "0.00", "source_ids": ("payroll-ada",)},
        "emp-ben": {"1": "30000.00", "2": "2000.00", "3": "30000.00", "4": "1860.00",
                    "5": "30000.00", "6": "435.00", "7": "0.00", "source_ids": ("payroll-ben",)},
    }, kind_of_payer="941")


class FormsW2cW3cTests(unittest.TestCase):
    def test_only_changed_boxes_and_w3c_columns(self):
        # Ada's $2,000 bonus was left off: 52,000 x 6.2% = 3,224.00 and x 1.45% = 754.00.
        # Ben's box 2 showed 2,000.00 but 2,100.00 was actually withheld.
        result = prepare_forms_w2c_w3c_2026(original(), {
            "emp-ada": {"1": "52000.00", "3": "52000.00", "4": "3224.00", "5": "52000.00",
                        "6": "754.00", "source_ids": ("bonus-memo",)},
            "emp-ben": {"2": "2100.00", "source_ids": ("withholding-register",)},
        }, explanation_source_ids=("correction-review",), administrative_error=True)
        self.assertEqual(set(result["forms_w2c"]["emp-ada"]["boxes"]), {"1", "3", "4", "5", "6"})
        self.assertEqual(dict(result["forms_w2c"]["emp-ada"]["boxes"]["4"]),
                         {"previously_reported": "3100.00", "correct_information": "3224.00"})
        self.assertEqual(set(result["forms_w2c"]["emp-ben"]["boxes"]), {"2"})
        w3c = result["form_w3c"]
        self.assertEqual((w3c["d"], w3c["c_kind_of_payer"]), (2, "941"))
        self.assertEqual({box: (w3c[box]["previously_reported"], w3c[box]["correct_information"])
                          for box in ("1", "2", "3", "4", "5", "6")}, {
            "1": ("50000.00", "52000.00"), "2": ("2000.00", "2100.00"),
            "3": ("50000.00", "52000.00"), "4": ("3100.00", "3224.00"),
            "5": ("50000.00", "52000.00"), "6": ("725.00", "754.00")})
        self.assertNotIn("7", w3c)
        # Corrected W-3 totals: 52,000 + 30,000 = 82,000; 5,000 + 2,100 = 7,100;
        # 3,224 + 1,860 = 5,084; 754 + 435 = 1,189.
        self.assertEqual(dict(result["corrected_w3_totals"]), {
            "1": "82000.00", "2": "7100.00", "3": "82000.00", "4": "5084.00",
            "5": "82000.00", "6": "1189.00", "7": "0.00"})
        self.assertTrue(any("941-X" in item for item in result["remaining_required_review"]))
        self.assertEqual(result["warnings"], ())

        # A second correction builds on the first: "previously reported" is the W-2c amount.
        again = prepare_forms_w2c_w3c_2026(result, {
            "emp-ben": {"1": "30500.00", "source_ids": ("late-timecard",)}},
            explanation_source_ids=("second-review",))
        self.assertEqual(dict(again["forms_w2c"]["emp-ben"]["boxes"]["1"]),
                         {"previously_reported": "30000.00", "correct_information": "30500.00"})
        self.assertEqual(again["corrected_w3_totals"]["1"], "82500.00")
        self.assertEqual(again["corrected_w3_totals"]["2"], "7100.00")
        self.assertEqual(again["corrects_sha256"], result["sha256"])

    def test_refusals(self):
        base = original()
        cases = [
            ({"emp-ben": {"2": "2100.00", "source_ids": ("x",)}}, {}, "administrative error"),
            ({"emp-zed": {"1": "1.00", "source_ids": ("x",)}}, {}, "no earlier Form W-2"),
            ({"emp-ada": {"1": "50000.00", "source_ids": ("x",)}}, {}, "nothing to correct"),
            ({"emp-ada": {"source_ids": ("x",)}}, {}, "at least one of boxes"),
            ({"emp-ada": {"12": "1.00", "source_ids": ("x",)}}, {}, "at least one of boxes"),
            ({"emp-ada": {"1": "1.005", "source_ids": ("x",)}}, {}, "cent precision"),
            ({"emp-ada": {"5": "40000.00", "source_ids": ("x",)}}, {}, "can't be less"),
            ({"emp-ada": {"1": "1.00", "source_ids": ()}}, {}, "needs source IDs"),
            ({"emp-ada": {"1": "1.00", "source_ids": ("x",)}},
             {"explanation_source_ids": ()}, "source that shows the error"),
        ]
        for corrections, options, message in cases:
            arguments = {"explanation_source_ids": ("review",)}
            arguments.update(options)
            with self.subTest(message), self.assertRaisesRegex(PayrollError, message):
                prepare_forms_w2c_w3c_2026(base, corrections, **arguments)
        tampered = dict(base)
        tampered["form_w3"] = dict(base["form_w3"], c=3)
        with self.assertRaisesRegex(PayrollError, "changed after"):
            prepare_forms_w2c_w3c_2026(tampered, {"emp-ada": {"1": "1.00", "source_ids": ("x",)}},
                                       explanation_source_ids=("review",))
        with self.assertRaisesRegex(PayrollError, "prepared 2026 Forms"):
            prepare_forms_w2c_w3c_2026({"form": "941"}, {}, explanation_source_ids=("review",))


if __name__ == "__main__":
    unittest.main()


class FormsW2cAuditTests(unittest.TestCase):
    def test_decreases_and_additional_medicare(self):
        lower = prepare_forms_w2c_w3c_2026(original(), {
            "emp-ben": {"1": "29000.00", "3": "29000.00", "4": "1798.00", "5": "29000.00",
                        "6": "420.50", "source_ids": ("refund-memo",)}},
            explanation_source_ids=("review",))
        self.assertTrue(any("decrease" in item for item in lower["remaining_required_review"]))
        high = prepare_forms_w2_w3_2026({
            "emp-cy": {"1": "250000.00", "2": "50000.00", "3": "184500.00", "4": "11439.00",
                       "5": "250000.00", "6": "4075.00", "7": "0.00", "source_ids": ("p",)}},
            kind_of_payer="941")
        # 250,000 x 1.45% = 3,625 plus 50,000 x 0.9% = 450, so 4,075.00. Taking the 450 off
        # box 6 alone is an Additional Medicare Tax correction.
        change = {"emp-cy": {"6": "3625.00", "source_ids": ("q",)}}
        with self.assertRaisesRegex(PayrollError, "Additional Medicare Tax"):
            prepare_forms_w2c_w3c_2026(high, change, explanation_source_ids=("review",))
        fixed = prepare_forms_w2c_w3c_2026(high, change, explanation_source_ids=("review",),
                                           administrative_error=True)
        self.assertEqual(fixed["forms_w2c"]["emp-cy"]["boxes"]["6"]["correct_information"], "3625.00")
