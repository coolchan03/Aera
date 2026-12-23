"""Payroll journal account roles: one list, each with the account type the payroll journal needs."""
import unittest

from aera.payroll_accounts import PAYROLL_ROLES, ROLE_KEYS, role_by_key
from aera.payroll_v1 import JOURNAL_KEYS


class PayrollRoleTests(unittest.TestCase):
    def test_roles_cover_exactly_the_accounts_the_payroll_journal_uses(self):
        self.assertEqual(set(ROLE_KEYS), set(JOURNAL_KEYS))
        self.assertEqual(len(ROLE_KEYS), len(set(ROLE_KEYS)))

    def test_each_role_has_a_label_default_name_and_a_create_type_it_accepts(self):
        for role in PAYROLL_ROLES:
            with self.subTest(role=role.key):
                self.assertTrue(role.label.strip())
                self.assertTrue(role.default_name.startswith("Payroll"))
                self.assertIn(role.create_type, role.allowed_types)
                self.assertTrue(role.allowed_types)

    def test_expense_roles_need_expense_accounts_and_liabilities_need_liability_types(self):
        self.assertEqual(role_by_key("wages").allowed_types, ("EXPENSE",))
        self.assertEqual(role_by_key("employer_tax").allowed_types, ("EXPENSE",))
        for key in ("withholding", "fica", "futa", "deductions"):
            with self.subTest(key=key):
                self.assertTrue(set(role_by_key(key).allowed_types) <= {"LIABILITY", "PAYABLE"})
        self.assertIn("BANK", role_by_key("net_pay").allowed_types)

    def test_unknown_role_is_refused(self):
        with self.assertRaisesRegex(ValueError, "unknown payroll role"):
            role_by_key("nonsense")


if __name__ == "__main__":
    unittest.main()
