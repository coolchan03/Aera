import json
import unittest
from decimal import Decimal

from aera.checks import CheckRegister, register_from_json, register_to_json

ACCOUNT = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def build():
    reg = CheckRegister(account=ACCOUNT, next_number=1001)
    reg, _ = reg.issue("2026-12-01", "Synthetic Vendor", Decimal("250.10"))
    reg, _ = reg.issue("2026-12-02", "Synthetic Vendor B", Decimal("0.01"))
    reg = reg.reprint(1001, "printer jam", "accountant")
    return reg


class RegisterBackupTests(unittest.TestCase):
    def test_round_trip_preserves_exact_amounts_status_and_history(self):
        reg = build()
        text = register_to_json(reg)
        json.loads(text)
        restored = register_from_json(text)
        self.assertEqual(restored, reg)
        self.assertEqual(restored.get(1002).amount, Decimal("0.01"))
        self.assertEqual(restored.get(1001).print_count, 2)

    def test_export_is_deterministic(self):
        self.assertEqual(register_to_json(build()), register_to_json(build()))

    def test_float_amount_in_backup_is_rejected(self):
        bad = {"account": ACCOUNT, "next_number": 1002, "checks": [
            {"number": 1001, "date": "2026-12-01", "payee": "V", "amount": 250.1,
             "status": "issued", "print_count": 1, "reprints": [], "void_reason": ""}]}
        with self.assertRaises(ValueError):
            register_from_json(json.dumps(bad))

    def test_next_number_must_follow_highest_check(self):
        bad = {"account": ACCOUNT, "next_number": 1001, "checks": [
            {"number": 1001, "date": "2026-12-01", "payee": "V", "amount": "1.00",
             "status": "issued", "print_count": 1, "reprints": [], "void_reason": ""}]}
        with self.assertRaises(ValueError):
            register_from_json(json.dumps(bad))


if __name__ == "__main__":
    unittest.main()
