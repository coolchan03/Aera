"""State payroll tax reference and employer-cost calculator tests.

The reference values came from official state agency pages read on 2026-12-20. These tests check
the table shape, a sample of researched figures and all calculator arithmetic with synthetic
employee wages. They do not contact any state agency and are not a filing check.
"""
from decimal import Decimal as D
import csv
import io
import unittest

from aera import state_payroll_taxes as spt
from aera.state_payroll_taxes import StatePayrollError


class ReferenceTableTests(unittest.TestCase):
    def test_51_unique_rows_with_sources_and_checked_date(self):
        rows = spt.references()
        self.assertEqual(len(rows), 51)
        self.assertEqual(len({row["code"] for row in rows}), 51)
        self.assertEqual(len(spt.BY_CODE), 51)
        for row in rows:
            with self.subTest(state=row["code"]):
                self.assertEqual(row["checked"], "2026-12-20")
                self.assertGreater(row["suta_wage_base"], D("0"))
                self.assertTrue(row["suta_url"].startswith(("https://", "http://")))
                self.assertTrue(row["wc_url"].startswith(("https://", "http://")))
                self.assertTrue(row["w4_url"].startswith(("https://", "http://")))
                self.assertTrue(row["w4_form"])
                self.assertIn(row["leave_status"], spt.LEAVE_STATUSES)
                self.assertIn(row["wc_required"], spt.WC_STATUSES)
                if row["leave_status"] == "program":
                    self.assertTrue(row["programs"])
                else:
                    self.assertEqual(row["programs"], [])
                for program in row["programs"]:
                    self.assertTrue(program["url"].startswith(("https://", "http://")))
                    self.assertGreaterEqual(program["employee_rate"], D("0"))
                    self.assertGreaterEqual(program["employer_rate"], D("0"))

    def test_known_researched_values(self):
        ca = spt.reference("CA")
        self.assertEqual(ca["suta_wage_base"], D("7000"))
        self.assertEqual(ca["suta_new_rate"], D("3.4"))
        self.assertEqual(ca["w4_form"], "DE 4")
        tx = spt.reference("TX")
        self.assertEqual(tx["suta_wage_base"], D("9000"))
        self.assertEqual(tx["suta_new_rate"], D("2.7"))
        self.assertEqual(tx["w4_form"], "Federal W-4")
        self.assertEqual(tx["wc_required"], "no")
        ny = spt.reference("NY")
        self.assertEqual(ny["suta_new_rate"], D("4.1"))
        self.assertEqual(ny["suta_wage_base"], D("17600"))
        pa = spt.reference("PA")
        self.assertEqual(pa["suta_new_rate"], D("3.8220"))
        self.assertEqual(pa["suta_construction_rate"], D("10.5924"))
        ne = spt.reference("NE")
        self.assertEqual(ne["suta_new_rate"], D("1.25"))
        self.assertEqual(ne["suta_construction_rate"], D("5.40"))
        self.assertIsNone(spt.reference("WA")["suta_new_rate"])
        self.assertEqual(spt.reference("WA")["suta_wage_base"], D("78200"))
        self.assertIsNone(spt.reference("ZZ"))

    def test_own_form_and_federal_w4_lists(self):
        own = spt.own_form_states()
        federal = spt.federal_w4_states()
        self.assertEqual(len(own) + len(federal), 51)
        self.assertEqual(set(own) & set(federal), set())
        for code in ("CA", "NY", "IL", "GA", "NC", "NJ", "VA", "AZ", "MA", "IN", "MO", "MD",
                     "MN", "SC", "AL", "LA", "KY", "OR", "OK", "CT", "IA", "AR", "MS", "KS",
                     "NE", "WV", "ID", "HI", "ME", "MT", "RI", "DE", "VT", "DC"):
            self.assertIn(code, own)
        for code in ("TX", "FL", "WA", "NV", "SD", "WY", "AK", "NH", "TN", "UT", "NM", "ND", "PA"):
            self.assertIn(code, federal)

    def test_reference_csv_has_all_states(self):
        rows = list(csv.reader(io.StringIO(spt.reference_csv())))
        self.assertEqual(len(rows), 52)
        self.assertEqual(rows[0][0], "State")
        codes = [row[0] for row in rows[1:]]
        self.assertEqual(len(set(codes)), 51)
        ca = next(row for row in rows[1:] if row[0] == "CA")
        self.assertEqual(ca[2], "7000")
        self.assertEqual(ca[3], "3.4")
        self.assertIn("DE 4", ca[9])


class SutaCalculationTests(unittest.TestCase):
    def test_california_new_employer_rate_and_wage_base(self):
        result = spt.suta_tax("CA", "60000")
        self.assertEqual(result["taxable_wages"], D("7000.00"))
        self.assertEqual(result["rate_percent"], D("3.4"))
        self.assertEqual(result["tax"], D("238.00"))
        self.assertTrue(result["used_researched_new_employer_rate"])

    def test_new_york_total_rate_includes_rsf(self):
        result = spt.suta_tax("NY", "60000")
        self.assertEqual(result["taxable_wages"], D("17600.00"))
        self.assertEqual(result["tax"], D("721.60"))

    def test_construction_rate_and_typed_override(self):
        pa = spt.suta_tax("PA", "60000", construction=True)
        self.assertEqual(pa["rate_percent"], D("10.5924"))
        self.assertEqual(pa["tax"], D("1059.24"))
        typed = spt.suta_tax("PA", "60000", rate="1.5")
        self.assertEqual(typed["rate_percent"], D("1.5"))
        self.assertEqual(typed["tax"], D("150.00"))
        self.assertFalse(typed["used_researched_new_employer_rate"])
        self.assertEqual(typed["rate_basis"], "typed rate")

    def test_state_without_single_new_employer_rate_requires_typed_rate(self):
        for code in ("WA", "UT", "LA", "MN", "MT", "NM", "MD", "VT", "WV", "WY"):
            with self.subTest(state=code):
                with self.assertRaises(StatePayrollError) as caught:
                    spt.suta_tax(code, "60000")
                self.assertIn("no single published new-employer SUTA rate", str(caught.exception))
                result = spt.suta_tax(code, "60000", rate="2.0")
                base = spt.reference(code)["suta_wage_base"]
                self.assertEqual(result["taxable_wages"], min(D("60000"), base))
                self.assertEqual(result["tax"], (min(D("60000"), base) * D("0.02")).quantize(D("0.01")))

    def test_zero_wages_and_bad_inputs(self):
        self.assertEqual(spt.suta_tax("TX", "0")["tax"], D("0.00"))
        for bad in ("-1", "abc", True, None):
            with self.subTest(value=bad):
                with self.assertRaises(StatePayrollError):
                    spt.suta_tax("TX", bad)
        with self.assertRaises(StatePayrollError):
            spt.suta_tax("TX", "1000", rate="30")
        with self.assertRaises(StatePayrollError):
            spt.suta_tax("ZZ", "1000")
        with self.assertRaises(StatePayrollError):
            spt.suta_tax("TX", "1000", construction="yes")


class LeaveCalculationTests(unittest.TestCase):
    def test_california_sdi_no_cap(self):
        rows = spt.leave_taxes("CA", "200000")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["employee_rate_percent"], D("1.3"))
        self.assertEqual(rows[0]["employee_tax"], D("2600.00"))
        self.assertEqual(rows[0]["employer_tax"], D("0.00"))

    def test_new_york_dbl_and_pfl_annual_caps(self):
        rows = spt.leave_taxes("NY", "60000")
        self.assertEqual([row["employee_tax"] for row in rows], [D("31.20"), D("259.20")])
        rows = spt.leave_taxes("NY", "200000")
        self.assertEqual([row["employee_tax"] for row in rows], [D("31.20"), D("411.91")])
        self.assertTrue(all(row["employer_tax"] == D("0.00") for row in rows))

    def test_washington_pfml_split_and_small_employer(self):
        standard = spt.leave_taxes("WA", "200000", "standard")
        self.assertEqual(standard[0]["employee_tax"], D("1489.28"))
        self.assertEqual(standard[0]["employer_tax"], D("595.57"))
        self.assertEqual(standard[1]["employee_tax"], D("1160.00"))
        small = spt.leave_taxes("WA", "200000", "small")
        self.assertEqual(small[0]["employer_tax"], D("0.00"))
        self.assertEqual(small[0]["employee_tax"], D("1489.28"))
        exempt = spt.leave_taxes("WA", "60000", "exempt")
        self.assertTrue(all(row["employer_tax"] == D("0.00") for row in exempt))

    def test_new_jersey_employee_and_employer_caps(self):
        rows = spt.leave_taxes("NJ", "200000")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["employee_tax"], D("325.09"))  # 0.19% x 171,100
        self.assertEqual(rows[0]["employer_tax"], D("224.00"))  # 0.50% x 44,800
        self.assertEqual(rows[1]["employee_tax"], D("393.53"))  # 0.23% x 171,100

    def test_vermont_child_care_split(self):
        rows = spt.leave_taxes("VT", "60000")
        self.assertEqual(rows[0]["employee_tax"], D("66.00"))
        self.assertEqual(rows[0]["employer_tax"], D("198.00"))

    def test_delaware_size_tiers(self):
        standard = spt.leave_taxes("DE", "200000", "standard")[0]
        self.assertEqual(standard["employee_tax"], D("738.00"))
        self.assertEqual(standard["employer_tax"], D("738.00"))
        small = spt.leave_taxes("DE", "200000", "small")[0]
        self.assertEqual(small["employee_tax"], D("295.20"))
        self.assertEqual(small["employer_tax"], D("295.20"))
        self.assertEqual(spt.leave_taxes("DE", "200000", "exempt")[0]["employer_tax"], D("0.00"))

    def test_alaska_employee_ui_capped_at_wage_base(self):
        rows = spt.leave_taxes("AK", "80000")
        self.assertEqual(rows[0]["employee_tax"], D("271.00"))

    def test_dc_employer_funded_leave(self):
        rows = spt.leave_taxes("DC", "60000")
        self.assertEqual(rows[0]["employee_tax"], D("0.00"))
        self.assertEqual(rows[0]["employer_tax"], D("450.00"))

    def test_no_program_and_bad_size(self):
        self.assertEqual(spt.leave_taxes("TX", "60000"), [])
        with self.assertRaises(StatePayrollError):
            spt.leave_taxes("CA", "60000", "large")
        with self.assertRaises(StatePayrollError):
            spt.leave_taxes("CA", "-5")


class EmployerCostTests(unittest.TestCase):
    def test_workers_comp_typed_rate(self):
        result = spt.workers_comp_premium("60000", "1.50")
        self.assertEqual(result["premium"], D("900.00"))
        with self.assertRaises(StatePayrollError):
            spt.workers_comp_premium("60000", "-1")

    def test_california_two_employee_estimate(self):
        result = spt.estimate_costs(
            "CA", [{"employee_id": "E-1", "wages": "60000"}, {"employee_id": "E-2", "wages": "20000"}],
            workers_comp_rate_per_100="1.50")
        totals = result["totals"]
        self.assertEqual(totals["wages"], D("80000.00"))
        self.assertEqual(totals["suta_taxable_wages"], D("14000.00"))
        self.assertEqual(totals["suta_tax"], D("476.00"))
        self.assertEqual(totals["leave_employee"], D("1040.00"))
        self.assertEqual(totals["leave_employer"], D("0.00"))
        self.assertEqual(totals["workers_comp"], D("1200.00"))
        self.assertEqual(totals["employer_total"], D("1676.00"))
        self.assertEqual(result["rows"][0]["suta_tax"], D("238.00"))
        self.assertEqual(result["rows"][1]["suta_tax"], D("238.00"))
        self.assertEqual(len(result["rows"][0]["leave"]), 1)

    def test_workers_comp_omitted_is_zero_and_noted(self):
        result = spt.estimate_costs("TX", [{"employee_id": "E-1", "wages": "60000"}])
        self.assertEqual(result["totals"]["workers_comp"], D("0.00"))
        self.assertEqual(result["totals"]["suta_tax"], D("243.00"))
        self.assertTrue(any("Workers' compensation is not included" in text for text in result["warnings"]))
        self.assertTrue(any("not required for most private employers" in text for text in result["warnings"]))
        self.assertIsNone(result["workers_comp_rate_per_100"])

    def test_typed_suta_rate_and_construction_flag(self):
        result = spt.estimate_costs("WA", [{"employee_id": "E-1", "wages": "100000"}],
                                    suta_rate="1.5", construction=True,
                                    workers_comp_rate_per_100="2.00")
        row = result["rows"][0]
        self.assertEqual(row["suta_taxable_wages"], D("78200.00"))
        self.assertEqual(row["suta_tax"], D("1173.00"))
        self.assertEqual(row["leave_employee"], D("1387.20"))
        self.assertEqual(row["leave_employer"], D("322.80"))
        self.assertEqual(row["workers_comp"], D("2000.00"))
        self.assertEqual(row["employer_total"], D("3495.80"))
        self.assertEqual(result["totals"]["employer_total"], D("3495.80"))

    def test_validation_refusals(self):
        good = [{"employee_id": "E-1", "wages": "50000"}]
        with self.assertRaises(StatePayrollError):
            spt.estimate_costs("CA", [])
        with self.assertRaises(StatePayrollError):
            spt.estimate_costs("CA", [{"employee_id": "", "wages": "1"}])
        with self.assertRaises(StatePayrollError):
            spt.estimate_costs("CA", good + good)
        with self.assertRaises(StatePayrollError):
            spt.estimate_costs("CA", [{"employee_id": "E-1", "wages": "-1"}])
        with self.assertRaises(StatePayrollError):
            spt.estimate_costs("CA", [{"employee_id": "E-1", "wages": "50000"}], employer_size="huge")
        with self.assertRaises(StatePayrollError):
            spt.estimate_costs("ZZ", good)

    def test_estimate_csv_contains_rows_and_notes(self):
        estimate = spt.estimate_costs("NY", [{"employee_id": "E-1", "wages": "60000"}],
                                      workers_comp_rate_per_100="1.25")
        text = spt.estimate_csv(estimate)
        self.assertIn("Employee,Annual wages,SUTA taxable wages,SUTA rate %,SUTA rate basis,SUTA tax", text)
        self.assertIn("E-1,60000.00,17600.00,4.1,researched new employer rate,721.60", text)
        self.assertIn("TOTAL,60000.00,17600.00,,,721.60,290.40,0.00,750.00,1471.60", text)
        self.assertIn("Disability Benefits (DBL)", text)
        self.assertIn("Paid Family Leave (PFL)", text)
        self.assertIn("does not calculate state income tax withholding", text)


if __name__ == "__main__":
    unittest.main()
