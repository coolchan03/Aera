import json
import unittest

from aera.definitions import DefinitionStore, ReportDefinition, DefinitionError


def definition(**kw):
    base = dict(name="Quarterly P&L", kind="profit_and_loss",
                periods=({"type": "quarterly", "year": 2026, "fiscal_start_month": 1},),
                group_by="customer",
                formulas=({"label": "Margin", "expression": "(revenue - cogs) / revenue"},),
                row_names=("revenue", "cogs"))
    base.update(kw)
    return ReportDefinition(**base)


class DefinitionTests(unittest.TestCase):
    def test_first_save_assigns_a_stable_id_and_version_one(self):
        store, saved = DefinitionStore().save(definition())
        self.assertEqual(saved.version, 1)
        self.assertTrue(saved.definition_id)
        self.assertEqual(store.latest(saved.definition_id).version, 1)

    def test_saving_a_changed_definition_creates_a_new_version_under_the_same_id(self):
        store, v1 = DefinitionStore().save(definition())
        store, v2 = store.save(definition(group_by="project"), definition_id=v1.definition_id)
        self.assertEqual((v2.definition_id, v2.version), (v1.definition_id, 2))
        self.assertEqual(store.get(v1.definition_id, 1).group_by, "customer")
        self.assertEqual(store.latest(v1.definition_id).group_by, "project")

    def test_saving_identical_content_does_not_create_a_new_version(self):
        store, v1 = DefinitionStore().save(definition())
        store, again = store.save(definition(), definition_id=v1.definition_id)
        self.assertEqual(again.version, 1)
        self.assertEqual(len(store.history(v1.definition_id)), 1)

    def test_content_hash_is_stable_and_changes_with_content(self):
        a, b = definition(), definition()
        self.assertEqual(a.content_hash(), b.content_hash())
        self.assertNotEqual(a.content_hash(), definition(group_by="project").content_hash())

    def test_round_trip_through_json_preserves_the_hash(self):
        d = definition()
        again = ReportDefinition.from_dict(json.loads(json.dumps(d.to_dict())))
        self.assertEqual(again.content_hash(), d.content_hash())

    def test_a_formula_that_is_unsafe_or_uses_unknown_rows_is_rejected_at_save_time(self):
        for bad in ("__import__('os')", "revenue / nothing", "revenue +"):
            with self.subTest(expr=bad), self.assertRaises(DefinitionError):
                DefinitionStore().save(definition(formulas=({"label": "X", "expression": bad},)))

    def test_unknown_kind_and_blank_name_are_rejected(self):
        with self.assertRaises(DefinitionError):
            DefinitionStore().save(definition(kind="mystery"))
        with self.assertRaises(DefinitionError):
            DefinitionStore().save(definition(name="  "))

    def test_updating_an_unknown_id_is_rejected_and_store_is_immutable(self):
        with self.assertRaises(DefinitionError):
            DefinitionStore().save(definition(), definition_id="nope")
        base = DefinitionStore()
        base.save(definition())
        self.assertEqual(base.all_ids(), ())

    def test_a_valid_formula_is_not_rejected_just_because_a_sample_value_divides_by_zero(self):
        store, saved = DefinitionStore().save(
            definition(formulas=({"label": "Ratio", "expression": "revenue / (cogs - revenue)"},)))
        self.assertEqual(saved.version, 1)

    def test_duplicate_formula_labels_are_rejected(self):
        two = ({"label": "M", "expression": "revenue"}, {"label": "M", "expression": "cogs"})
        with self.assertRaises(DefinitionError):
            DefinitionStore().save(definition(formulas=two))


if __name__ == "__main__":
    unittest.main()
