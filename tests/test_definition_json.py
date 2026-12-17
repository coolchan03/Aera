import json
import unittest

from aera.definitions import DefinitionStore, ReportDefinition


def definition(name="Q1 summary"):
    return ReportDefinition(name=name, kind="profit_and_loss",
                            periods=({"label": "Q1", "start": "2026-01-01", "end": "2026-03-31"},),
                            group_by="customer",
                            formulas=({"label": "margin", "expression": "Income - Expense"},),
                            row_names=("Income", "Expense"))


class DefinitionJsonTests(unittest.TestCase):
    def test_store_round_trips_identity_versions_and_hashes(self):
        store, first = DefinitionStore().save(definition())
        store, second = store.save(definition("Q1 summary v2"), definition_id=first.definition_id)
        text = store.to_json()
        restored = DefinitionStore.from_json(text)
        self.assertEqual(restored.versions, store.versions)
        self.assertEqual([d.version for d in restored.history(first.definition_id)], [1, 2])
        self.assertEqual(restored.latest(first.definition_id).content_hash(),
                         second.content_hash())

    def test_saved_json_is_plain_data(self):
        store, _ = DefinitionStore().save(definition())
        data = json.loads(store.to_json())
        self.assertIn("definitions", data)
        self.assertEqual(data["definitions"][0]["name"], "Q1 summary")

    def test_unknown_json_fields_are_rejected(self):
        store, _ = DefinitionStore().save(definition())
        data = json.loads(store.to_json())
        data["definitions"][0]["secret_token"] = "x"
        from aera.definitions import DefinitionError
        with self.assertRaises(DefinitionError):
            DefinitionStore.from_json(json.dumps(data))
