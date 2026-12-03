from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from reconcile import SchemaStore
from schema import normalize_relations


class ReconcileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = SchemaStore(Path(self.temp.name) / "store.json")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_synonym_is_merged(self) -> None:
        car, _ = self.store.reconcile(
            normalize_relations([{"name": "car", "value_type": "entity"}])[0]
        )
        automobile, action = self.store.reconcile(
            normalize_relations([{"name": "automobile", "value_type": "entity"}])[0]
        )
        self.assertEqual(action, "merge_alias")
        self.assertEqual(automobile["name"], "car")
        self.assertIn("automobile", car["aliases"])

    def test_shared_hypernym_alone_does_not_merge(self) -> None:
        self.store.reconcile(normalize_relations([{"name": "car", "value_type": "entity"}])[0])
        bus, action = self.store.reconcile(
            normalize_relations([{"name": "bus", "value_type": "entity"}])[0]
        )
        self.assertNotEqual(action, "merge_alias")
        self.assertEqual(bus["name"], "bus")

    def test_measure_aliases_merge(self) -> None:
        first, _ = self.store.reconcile(
            normalize_relations(
                [{"name": "number_of_arrondissements", "value_type": "integer"}]
            )[0]
        )
        second, action = self.store.reconcile(
            normalize_relations(
                [{"name": "arrondissements_count", "value_type": "integer"}]
            )[0]
        )
        self.assertEqual(action, "merge_alias")
        self.assertEqual(second["name"], first["name"])
        self.assertIn("arrondissements_count", first["aliases"])

    def test_shape_and_measure_do_not_merge(self) -> None:
        self.store.reconcile(
            normalize_relations(
                [{"name": "list_of_arrondissements", "value_type": "list"}]
            )[0]
        )
        second, action = self.store.reconcile(
            normalize_relations(
                [{"name": "arrondissements_count", "value_type": "integer"}]
            )[0]
        )
        self.assertNotEqual(action, "merge_alias")
        self.assertNotEqual(second["name"], "list_of_arrondissements")

    def test_population_and_inhabitants_do_not_merge(self) -> None:
        self.store.reconcile(
            normalize_relations([{"name": "population", "value_type": "integer"}])[0]
        )
        inhabitants, action = self.store.reconcile(
            normalize_relations([{"name": "inhabitants", "value_type": "integer"}])[0]
        )
        self.assertNotEqual(action, "merge_alias")
        self.assertEqual(inhabitants["name"], "inhabitants")


if __name__ == "__main__":
    unittest.main()
