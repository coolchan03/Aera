import unittest

from aera.ui import services
from aera.ui.report_view import ReportResult

import test_sales_and_statements as base


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_calculation_is_read_applied_and_saved(self):
        calc = services.calculation('{"rows": [["Double", "1 + 1"]], "columns": [["Twice", "total * 2"]]}')
        result = ReportResult("profit_and_loss", "t", (("Type", "Account", "Amount"), ("Income", "Sales", "5.00")))
        out = services.calculated(result, calc)
        self.assertEqual([row[-1] for row in out.rows], ["Twice", "10.00", "4.00"])
        services.save_report_template(self.ws, "Mine", "profit_and_loss", "total",
                                      '{"columns": [["Twice", "total * 2"]]}')
        saved = services.report_templates_list(self.ws)
        self.assertEqual(saved[0]["calc"], {"rows": [], "columns": [["Twice", "total * 2"]]})

    def test_bad_or_oversized_input_is_refused(self):
        for text in ("[1]", "nonsense", '{"rows": [["a", "' + "1+" * 200 + '1"]]}', '{"rows": [["", "1"]]}'):
            with self.assertRaises(ValueError):
                services.calculation(text)


if __name__ == "__main__":
    unittest.main()
