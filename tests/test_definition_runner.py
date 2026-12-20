"""Report definitions run with dated columns, safe formulas, grouping and strict validation."""
import unittest
from decimal import Decimal as D

from aera.definitions import (DefinitionError, DefinitionStore, ReportDefinition, _resolve_periods,
                              run_definition, run_saved_definition)
from aera.periods import Period
from aera.reports import (Split, balance_sheet_columns, cash_flow_periods, general_ledger_periods,
                          trial_balance_columns)

TYPES = {"Cash": "ASSET", "Income": "INCOME", "Rent": "EXPENSE", "Equity": "EQUITY"}
CATS = {"Income": "operating", "Rent": "operating"}


def splits():
    rows = [("t0", "2021-12-31", "Cash", "300", {}), ("t0", "2021-12-31", "Equity", "-300", {}),
            ("t1", "2022-06-01", "Cash", "100", {"customer": "Acme"}),
            ("t1", "2022-06-01", "Income", "-100", {"customer": "Acme"}),
            ("t2", "2023-06-01", "Cash", "150", {"customer": "Beta"}),
            ("t2", "2023-06-01", "Income", "-150", {"customer": "Beta"}),
            ("t3", "2023-07-01", "Rent", "40", {}), ("t3", "2023-07-01", "Cash", "-40", {})]
    return [Split(f"s{i}", t, day, account, D(amount), dimensions=dims)
            for i, (t, day, account, amount, dims) in enumerate(rows, 1)]


def definition(kind="profit_and_loss", periods=None, **kw):
    base = dict(name="Synthetic definition", kind=kind,
                periods=periods if periods is not None else ({"type": "annual_columns", "years": [2022, 2023]},),
                group_by="", formulas=(), row_names=("Income", "Rent"))
    base.update(kw)
    return ReportDefinition(**base)


class DatedReportColumnTests(unittest.TestCase):
    def test_balance_sheet_columns_have_one_column_per_date(self):
        result = balance_sheet_columns(splits(), TYPES, ["2022-12-31", "2023-12-31"], 4)
        self.assertEqual([c.as_of for c in result.columns], ["2022-12-31", "2023-12-31"])
        self.assertEqual(result.columns[0].report.total_assets, D("400"))
        self.assertEqual(result.columns[1].report.total_assets, D("510"))
        self.assertIn("Cash", result.asset_rows)

    def test_trial_balance_columns_show_each_account_and_zero_when_absent(self):
        result = trial_balance_columns(splits(), ["2022-12-31", "2023-12-31"], 4)
        self.assertEqual(result.account_rows, ("Cash", "Equity", "Income", "Rent"))
        rent = result.columns[0].report.balances.get("Rent")
        self.assertIsNone(rent)  # no Rent posting exists yet in 2022

    def test_general_ledger_and_cash_flow_period_columns(self):
        periods = [Period("2022", "2022-01-01", "2022-12-31"), Period("2023", "2023-01-01", "2023-12-31")]
        gl = general_ledger_periods(splits(), "Cash", periods, 4)
        self.assertEqual([c.report.closing_balance for c in gl.columns], [D("400"), D("510")])
        cf = cash_flow_periods(splits(), {"Cash"}, CATS, periods, 4)
        self.assertEqual([c.report.closing_cash for c in cf.columns], [D("400"), D("510")])

    def test_invalid_dates_are_refused(self):
        with self.assertRaises(ValueError):
            Period("Bad", "2026-13-40", "2026-12-31")
        with self.assertRaises(ValueError):
            balance_sheet_columns(splits(), TYPES, ["2026-13-40"], 1)
        with self.assertRaises(ValueError):
            general_ledger_periods(splits(), "Cash", [Period("Bad", "2026-01-01", "2026-13-40")], 1)


class DefinitionRunnerTests(unittest.TestCase):
    def test_annual_columns_and_formula_rows(self):
        d = definition(formulas=({"label": "Margin", "expression": "Income - Rent"},))
        store, saved = DefinitionStore().save(d)
        result = run_saved_definition(store, saved.definition_id, 1, splits(), TYPES, source_revision=7)
        self.assertEqual(result.period_labels, ("2022", "2023"))
        self.assertEqual(result.source_revision, 7)
        self.assertEqual(result.rows, (("Income", D("100"), D("150")), ("Rent", D("0"), D("40")),
                                       ("Margin", D("100"), D("110"))))

    def test_quarterly_monthly_and_custom_periods_run(self):
        quarterly = definition(periods=({"type": "quarterly", "year": 2023},), row_names=("Income",))
        result = run_definition(quarterly, splits(), TYPES)
        self.assertEqual(result.period_labels, ("Q1 2023", "Q2 2023", "Q3 2023", "Q4 2023"))
        custom = definition(periods=({"type": "custom", "periods": [
            {"label": "First", "start": "2022-01-01", "end": "2022-12-31"},
            {"label": "Second", "start": "2023-01-01", "end": "2023-12-31"}]},), row_names=("Income",))
        self.assertEqual(run_definition(custom, splits(), TYPES).rows,
                         (("Income", D("100"), D("150")), ("Rent", D("0"), D("40"))))

    def test_dimension_grouping_produces_one_result_per_group_with_unassigned(self):
        d = definition(periods=({"type": "year", "year": 2023},), group_by="customer",
                       row_names=("Income",))
        result = run_definition(d, splits(), TYPES)
        self.assertEqual(sorted(result.grouped), ["(unassigned)", "Acme", "Beta"])
        self.assertEqual(result.grouped["Beta"].rows, (("Income", D("150")),))

    def test_filters_and_formulas_on_grouped_report(self):
        d = definition(periods=({"type": "year", "year": 2023},), group_by="customer",
                       formulas=({"label": "Double", "expression": "Income * 2"},),
                       row_names=("Income",))
        result = run_definition(d, splits(), TYPES, filters={"customer": "Beta"})
        self.assertEqual(set(result.grouped), {"Beta"})
        self.assertEqual(result.grouped["Beta"].rows[-1], ("Double", D("300")))

    def test_balance_sheet_trial_balance_and_cash_flow_definitions_run(self):
        bs = definition(kind="balance_sheet", periods=({"type": "year", "year": 2023},),
                        row_names=("Cash",))
        rows = dict(run_definition(bs, splits(), TYPES).rows)
        self.assertEqual(rows["Cash"], D("510"))
        tb = definition(kind="trial_balance", periods=({"type": "year", "year": 2023},),
                        row_names=("Cash",))
        self.assertEqual(dict(run_definition(tb, splits(), {"Cash": "ASSET"}).rows)["Cash"], D("510"))
        cf = definition(kind="cash_flow", periods=({"type": "year", "year": 2023},),
                        row_names=("Operating",))
        result = run_definition(cf, splits(), TYPES, cash_accounts={"Cash"}, categories=CATS)
        self.assertEqual(dict(result.rows)["Operating"], D("110"))

    def test_formula_referencing_unknown_row_or_zero_division_is_refused_at_run_time(self):
        unknown = definition(formulas=({"label": "X", "expression": "Unknown + 1"},), row_names=("Unknown",))
        with self.assertRaises(DefinitionError) as caught:
            run_definition(unknown, splits(), TYPES)
        self.assertIn("unknown row", str(caught.exception))
        zero = definition(formulas=({"label": "Z", "expression": "1 / (Income - Income)"},))
        with self.assertRaises(DefinitionError):
            run_definition(zero, splits(), TYPES)

    def test_validation_rejects_bad_periods_fields_dates_and_group_by(self):
        bad = [
            definition(periods=()),
            definition(periods=({"type": "mystery", "year": 2026},)),
            definition(periods=({"type": "year", "year": 2026, "extra": 1},)),
            definition(periods=({"type": "custom", "label": "Bad", "start": "2026-13-40", "end": "2026-12-31"},)),
            definition(periods=({"type": "custom", "label": "Backwards", "start": "2026-12-31", "end": "2026-01-01"},)),
            definition(group_by="secret_dimension"),
            definition(periods=({"type": "annual_columns", "years": []},)),
        ]
        for item in bad:
            with self.subTest(item=item):
                with self.assertRaises(DefinitionError):
                    DefinitionStore().save(item)

    def test_saved_definition_can_be_rerun_after_json_round_trip(self):
        store, saved = DefinitionStore().save(definition())
        restored = DefinitionStore.from_json(store.to_json())
        result = run_saved_definition(restored, saved.definition_id, 1, splits(), TYPES)
        self.assertEqual(result.definition_hash, saved.content_hash())


if __name__ == "__main__":
    unittest.main()
