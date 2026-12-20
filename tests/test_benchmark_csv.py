"""M12 benchmark CSV round trip and package table rows with required provenance."""
import csv
import io
import unittest
from decimal import Decimal as D

from aera.benchmarks import (BenchmarkError, BenchmarkRecord, benchmark_csv, benchmark_from_csv,
                             benchmark_package_rows)


def records():
    return [
        BenchmarkRecord("gross_margin", D("0.41"), "ratio", "Synthetic, \"quoted\" table",
                        "2025-12-31", "Not comparable across regions."),
        BenchmarkRecord("revenue", D("125000.50"), "EUR", "Synthetic € table", "2025-12-31",
                        "Synthetic only."),
    ]


class BenchmarkCsvTests(unittest.TestCase):
    def test_csv_round_trip_with_quotes_and_unicode(self):
        text = benchmark_csv(records())
        parsed = list(csv.reader(io.StringIO(text)))
        self.assertEqual(parsed[0], ["metric", "value", "unit", "source", "as_of", "limits"])
        self.assertEqual(parsed[1][1], "0.41")
        self.assertEqual(parsed[1][3], 'Synthetic, "quoted" table')
        restored = benchmark_from_csv(text)
        self.assertEqual(restored, records())
        self.assertIn("Synthetic € table", benchmark_csv(restored))

    def test_bad_csv_refuses_the_whole_import(self):
        bad = [
            "",
            "metric,value,unit,source,as_of,limits\n",
            "wrong,header\n",
            "metric,value,unit,source,as_of,limits\nmargin,not-a-number,ratio,src,2025-12-31,limits\n",
            "metric,value,unit,source,as_of,limits\nmargin,0.4,ratio,,2025-12-31,limits\n",
            "metric,value,unit,source,as_of,limits\nmargin,0.4,ratio,src,12/31/2025,limits\n",
            "metric,value,unit,source,as_of,limits\nmargin,0.4,ratio,src,2025-12-31\n",
        ]
        for text in bad:
            with self.subTest(text=text), self.assertRaises(BenchmarkError):
                benchmark_from_csv(text)
        with self.assertRaises(BenchmarkError):
            benchmark_from_csv(None)

    def test_package_rows_require_company_values_and_repeat_limits(self):
        rows = benchmark_package_rows(records(), {"gross_margin": D("0.45"),
                                                  "revenue": D("120000.00")})
        self.assertEqual(rows[0][:4], ["Metric", "Company value", "Benchmark value", "Difference"])
        self.assertEqual(rows[1][3], "0.04")
        self.assertEqual(rows[1][7], "Not comparable across regions.")
        self.assertEqual(rows[2][7], "Synthetic only.")
        with self.assertRaises(BenchmarkError):
            benchmark_package_rows(records(), {"gross_margin": D("0.45")})


if __name__ == "__main__":
    unittest.main()
