"""Report designer: saved custom reports and computed rows over a base report."""
import tempfile
import unittest
from pathlib import Path

from uuid import NAMESPACE_URL, uuid5

from aera import report_designer as rd
from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DEMO_POSTINGS, DemoEngine


class DesignerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ws = services.load_demo(self.folder.name)
        self.path = self.ws.path
        self.store = CompanyStore(self.path)
        self.pnl = services.run_report(self.ws, "profit_and_loss", "2026-01-01", "2026-12-31")
        self.tb = services.run_report(self.ws, "trial_balance", "2026-01-01", "2026-12-31")

    def test_available_variables_come_from_the_base_report_rows(self):
        variables = rd.available_variables("profit_and_loss", self.pnl)
        by_label = {label: (ident, amount) for ident, label, amount in variables}
        self.assertIn("DEMO income (synthetic)", by_label)
        ident, amount = by_label["DEMO income (synthetic)"]
        self.assertEqual(ident, "DEMO_income__synthetic")
        self.assertEqual(amount, "165.25")
        tb_labels = {label for _i, label, _a in rd.available_variables("trial_balance", self.tb)}
        self.assertEqual(len(tb_labels), 2)
        with self.assertRaises(rd.DesignerError):
            rd.available_variables("balance_sheet", self.pnl)

    def test_save_and_load_design_in_company_records(self):
        design = rd.save_design(self.store, "Income check", "profit_and_loss",
                                ["DEMO income (synthetic)"],
                                [("Double income", "DEMO_income__synthetic * 2")])
        self.assertEqual(design.version, 1)
        self.assertTrue(design.definition_id)
        listed = rd.list_designs(self.store)
        self.assertEqual([(d.name, d.version) for d in listed], [("Income check", 1)])
        # Identical content returns the same version.
        again = rd.save_design(self.store, "Income check", "profit_and_loss",
                               ["DEMO income (synthetic)"],
                               [("Double income", "DEMO_income__synthetic * 2")],
                               definition_id=design.definition_id)
        self.assertEqual(again.version, 1)
        self.assertEqual(len(rd.list_designs(self.store)), 1)
        # Changed content makes version 2 and keeps version 1.
        changed = rd.save_design(self.store, "Income check", "profit_and_loss",
                                 ["DEMO income (synthetic)"],
                                 [("Double income", "DEMO_income__synthetic * 3")],
                                 definition_id=design.definition_id)
        self.assertEqual(changed.version, 2)
        store = rd.load_store(self.store)
        self.assertEqual(len(store.history(design.definition_id)), 2)
        self.assertEqual(store.get(design.definition_id, 1).formulas[0][1],
                         "DEMO_income__synthetic * 2")

    def test_bad_designs_are_refused_and_save_nothing(self):
        income = ["DEMO income (synthetic)"]
        bad = [
            ("", "profit_and_loss", income, ()),
            ("X", "cash_flow", income, ()),
            ("X", "profit_and_loss", [], ()),
            ("X", "profit_and_loss", ["A", "A"], ()),
            ("X", "profit_and_loss", income, [("A", "1 / 0"), ("A", "1")]),
            ("X", "profit_and_loss", income, [("A", "unknown_row + 1")]),
            ("X", "profit_and_loss", income, [("A", "__import__('os')")]),
            ("X", "profit_and_loss", income, [("", "1")]),
            ("X", "profit_and_loss", income, [("A", "1\n2")]),
            ("X", "profit_and_loss", income, [("A", "1 +")]),
        ]
        for args in bad:
            with self.subTest(args=args):
                with self.assertRaises(rd.DesignerError):
                    rd.save_design(self.store, *args)
        self.assertEqual(rd.list_designs(self.store), ())

    def test_run_design_keeps_rows_in_order_and_computes_formulas(self):
        design = rd.save_design(self.store, "Income plus bank", "trial_balance",
                                ["DEMO bank (synthetic)", "DEMO income (synthetic)"],
                                [("Bank plus income",
                                  "DEMO_bank__synthetic + DEMO_income__synthetic")])
        result = rd.run_design(design, self.tb)
        self.assertEqual(result.state, "ok")
        self.assertEqual(result.title, "Income plus bank")
        self.assertTrue(result.exportable)
        self.assertEqual([list(r) for r in result.rows],
                         [["Line", "Amount"], ["DEMO bank (synthetic)", "165.25"],
                          ["DEMO income (synthetic)", "-165.25"], ["Bank plus income", "0.00"]])

    def test_formula_can_use_an_earlier_formula_row(self):
        design = rd.save_design(self.store, "Chained", "trial_balance",
                                ["DEMO income (synthetic)"],
                                [("Positive income", "-DEMO_income__synthetic"),
                                 ("Quarter", "Positive_income / 4")])
        result = rd.run_design(design, self.tb)
        self.assertEqual([list(r) for r in result.rows],
                         [["Line", "Amount"], ["DEMO income (synthetic)", "-165.25"],
                          ["Positive income", "165.25"], ["Quarter", "41.31"]])

    def test_run_refuses_wrong_base_missing_row_and_division_by_zero(self):
        missing = rd.save_design(self.store, "Missing", "profit_and_loss", ["No such account"])
        with self.assertRaises(rd.DesignerError) as cm:
            rd.run_design(missing, self.pnl)
        self.assertIn("not found", str(cm.exception))
        with self.assertRaises(rd.DesignerError):
            rd.run_design(missing, self.tb)
        zero = rd.save_design(self.store, "Zero divide", "trial_balance",
                              ["DEMO bank (synthetic)"],
                              [("X", "1 / (DEMO_bank__synthetic - DEMO_bank__synthetic)")])
        with self.assertRaises(rd.DesignerError):
            rd.run_design(zero, self.tb)

    def test_damaged_saved_data_is_reported(self):
        self.store.save_records('{"schema_version": 1, "report_designer": {"designs": "not json"}}')
        with self.assertRaises(rd.DesignerError):
            rd.load_store(self.store)
        self.store.save_records('{"schema_version": 1, "report_designer": 5}')
        with self.assertRaises(rd.DesignerError):
            rd.load_store(self.store)

    def test_design_store_json_round_trip(self):
        design = rd.save_design(self.store, "Round trip", "trial_balance",
                                ["DEMO income (synthetic)"], [("Neg", "-DEMO_income__synthetic")])
        store = rd.load_store(self.store)
        restored = rd.DesignStore.from_json(store.to_json())
        self.assertEqual(restored.to_json(), store.to_json())
        self.assertEqual(restored.latest(design.definition_id), design)


if __name__ == "__main__":
    unittest.main()
