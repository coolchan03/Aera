"""What a printed check refuses, and that long text stays on the page."""
import re
import tempfile
import unittest
from pathlib import Path

from aera.ui import check_service, sample_company
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = sample_company.create(Path(tmp.name) / "S.aera", ControlledLedgerEngine())

    def write(self, payee="Vendor", amount="5", memo="m"):
        return check_service.write(self.ws, payee=payee, amount=amount, day="2027-01-01", memo=memo,
                                   account="Operating expenses", first_number=100)

    def test_refused(self):
        for values in ({"amount": "12.345"}, {"payee": "Łukasz"}, {"memo": "\u2192 rent"}):
            with self.assertRaises(ValueError, msg=str(values)):
                self.write(**values)
        self.write(payee="José Muñoz", amount="12.340")

    def test_long_words_fit(self):
        _book, pdf = self.write(amount="777777777.77")
        size, left, text = re.search(rb"/F1 ([\d.]+) Tf ([\d.]+) [\d.]+ Td \((Seven[^)]*)\)", pdf).groups()
        self.assertLessEqual(float(left) + len(text) * float(size) * 0.55, 612)
        self.assertLess(float(size), 11)


if __name__ == "__main__":
    unittest.main()
