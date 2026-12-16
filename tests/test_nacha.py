import unittest
from datetime import date

from aera.nacha import (NachaError, NachaOrigin, PayrollDeposit,
                       build_payroll_nacha_file)


class NachaExportTests(unittest.TestCase):
    def setUp(self):
        self.origin = NachaOrigin(
            immediate_destination="021000021", immediate_origin="1123456789",
            destination_name="Example Bank", origin_name="Aera Payroll",
            company_name="Example Co", company_id="1123456789",
            company_routing_number="021000021", company_account_number="123456789")
        self.deposits = (
            PayrollDeposit("employee-1", "checking-1", "Ada Example",
                           "121000248", "9876543210", "checking", 79_000),
        )

    def build(self, deposits=None, expected=None):
        return build_payroll_nacha_file(
            self.origin, self.deposits if deposits is None else deposits,
            created_on=date(2026, 12, 15), effective_on=date(2026, 12, 16),
            creation_time="0915", expected_net_pay_by_employee=(
                {"employee-1": 79_000} if expected is None else expected))

    def test_builds_balanced_94_character_ppd_records_and_pads_one_block(self):
        lines = self.build().splitlines()
        self.assertEqual(len(lines), 10)
        self.assertTrue(all(len(line) == 94 for line in lines))
        header, batch = lines[:2]
        employee_credit, company_debit, batch_control, file_control = lines[2:6]
        self.assertEqual(header[3:13], " 021000021")
        self.assertEqual(header[23:33], "2612150915")
        self.assertEqual(header[33:40], "A094101")
        self.assertEqual(batch[1:4], "200")
        self.assertEqual(batch[50:53], "PPD")
        self.assertEqual(batch[69:75], "261216")
        self.assertEqual(employee_credit[1:3], "22")
        self.assertEqual(employee_credit[3:12], "121000248")
        self.assertEqual(employee_credit[29:39], "0000079000")
        self.assertEqual(employee_credit[54:76].rstrip(), "Ada Example")
        self.assertEqual(company_debit[1:3], "27")
        self.assertEqual(company_debit[29:39], "0000079000")
        self.assertEqual(batch_control[4:10], "000002")
        self.assertEqual(batch_control[20:32], "000000079000")
        self.assertEqual(batch_control[32:44], "000000079000")
        self.assertEqual(file_control[7:13], "000001")
        self.assertEqual(file_control[13:21], "00000002")
        self.assertEqual(file_control[31:43], "000000079000")
        self.assertEqual(file_control[43:55], "000000079000")
        self.assertTrue(all(line == "9" * 94 for line in lines[6:]))

    def test_split_deposits_reconcile_to_each_employees_approved_net_pay(self):
        deposits = (
            self.deposits[0],
            PayrollDeposit("employee-1", "savings-1", "Ada Example",
                           "021000021", "7654321", "savings", 20_000),
            PayrollDeposit("employee-2", "checking-2", "Bo Example",
                           "121000248", "12345678", "checking", 30_000),
        )
        lines = self.build(deposits, {"employee-1": 99_000, "employee-2": 30_000}).splitlines()
        credits = [line for line in lines if line.startswith("6") and line[1:3] in {"22", "32"}]
        batch_control = next(line for line in lines if line.startswith("8"))
        self.assertEqual([line[1:3] for line in credits], ["22", "32", "22"])
        self.assertEqual(sum(int(line[29:39]) for line in credits), 129_000)
        self.assertEqual(int(batch_control[20:32]), 129_000)
        self.assertEqual(int(batch_control[32:44]), 129_000)

    def test_refuses_invalid_routes_amounts_profiles_and_unreconciled_pay(self):
        bad_route = (PayrollDeposit("employee-1", "checking-1", "Ada",
                                    "121000249", "9876543210", "checking", 79_000),)
        with self.assertRaisesRegex(NachaError, "routing number"):
            self.build(bad_route)
        bad_amount = (PayrollDeposit("employee-1", "checking-1", "Ada",
                                     "121000248", "9876543210", "checking", 0),)
        with self.assertRaisesRegex(NachaError, "positive whole cents"):
            self.build(bad_amount)
        with self.assertRaisesRegex(NachaError, "do not equal approved net pay"):
            self.build(expected={"employee-1": 78_999})
        long_name = (PayrollDeposit("employee-1", "checking-1", "A" * 23,
                                    "121000248", "9876543210", "checking", 79_000),)
        with self.assertRaisesRegex(NachaError, "at most 22"):
            self.build(long_name)
        with self.assertRaisesRegex(NachaError, "valid nine-digit"):
            build_payroll_nacha_file(
                NachaOrigin("021000022", "1123456789", "Bank", "Aera", "Example",
                            "1123456789", "021000021", "123456789"),
                self.deposits, created_on=date(2026, 12, 15),
                effective_on=date(2026, 12, 16),
                expected_net_pay_by_employee={"employee-1": 79_000})
        with self.assertRaisesRegex(NachaError, "valid 24-hour"):
            build_payroll_nacha_file(self.origin, self.deposits,
                created_on=date(2026, 12, 15), effective_on=date(2026, 12, 16),
                creation_time="2460", expected_net_pay_by_employee={"employee-1": 79_000})
        with self.assertRaisesRegex(NachaError, "cannot precede"):
            build_payroll_nacha_file(self.origin, self.deposits,
                created_on=date(2026, 12, 15), effective_on=date(2026, 12, 14),
                expected_net_pay_by_employee={"employee-1": 79_000})

    def test_rejects_missing_reconciliation_empty_batches_and_duplicate_destinations(self):
        with self.assertRaisesRegex(NachaError, "Expected approved net pay"):
            build_payroll_nacha_file(self.origin, self.deposits,
                created_on=date(2026, 12, 15), effective_on=date(2026, 12, 16))
        with self.assertRaisesRegex(NachaError, "At least one"):
            self.build((), {})
        with self.assertRaisesRegex(NachaError, "only once per employee"):
            self.build(self.deposits * 2)


if __name__ == "__main__":
    unittest.main()
