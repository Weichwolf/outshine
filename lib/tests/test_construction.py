"""Check the construction catalog used by building and crossing generators."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from outshine.architecture.buildings.building_colours import facade_material
from outshine.architecture.compile_recipes import compile_recipes
from outshine.architecture.construction import construction_catalog, element_recipe
from outshine.architecture.recipe_catalog import RecipeCatalog
from outshine.architecture.transport.masonry_vaults import masonry_vaults_by_way
from outshine.contracts import immutable

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "outshine/architecture/data/construction-1.json"
)


class ConstructionCatalog(unittest.TestCase):
    def test_resolves_the_emitted_surfaces_for_the_four_recipes(self):
        for type_id, element, material, surface in (
            ("bridge.concrete_slab", "deck", "reinforced_concrete", "bridge deck"),
            ("bridge.steel_truss", "truss", "steel", "bridge metal"),
            (
                "building.rendered_envelope",
                "facade_finish",
                "mineral_render",
                facade_material(None),
            ),
        ):
            with self.subTest(type_id=type_id):
                recipe = element_recipe(type_id, element)
                self.assertEqual((recipe.material, recipe.surface), (material, surface))
        path = (
            Path(__file__).parent
            / "fixtures/infrastructure/central-park-glade-arch.json"
        )
        (profile,) = masonry_vaults_by_way(
            json.loads(path.read_text())["masonry_vaults"]
        ).values()
        self.assertEqual(profile.surface("intrados"), "vault brick")
        self.assertEqual(profile.surface("arch_ring"), "arch sandstone")

    def test_packaged_catalog_matches_authored_recipes(self):
        authored = json.loads(SOURCE.read_text(encoding="utf-8"))
        catalog = construction_catalog()
        for family in ("finishes", "types"):
            for identity, record in authored[family].items():
                self.assertEqual(catalog.record(family, identity), immutable(record))

    def test_lookup_decodes_only_the_selected_record(self):
        resource = construction_catalog()._resource
        catalog = RecipeCatalog(resource)
        with patch(
            "outshine.architecture.recipe_catalog.json.loads", wraps=json.loads
        ) as decode:
            chosen = catalog.record("types", "bridge.steel_truss")
            self.assertIn("truss", chosen["elements"])
            self.assertIs(catalog.record("types", "bridge.steel_truss"), chosen)
            decode.assert_called_once()

    def test_observed_finish_is_scoped_to_one_element(self):
        vaults = masonry_vaults_by_way(
            {
                1: {
                    "span_m": 9,
                    "length_m": 15,
                    "crown_m": 3,
                    "finishes": {"intrados": "concrete"},
                },
                2: {"span_m": 9, "length_m": 15, "crown_m": 3},
            }
        )
        self.assertEqual(vaults[1].surface("intrados"), "bridge deck")
        self.assertEqual(vaults[1].surface("arch_ring"), "arch sandstone")
        self.assertEqual(vaults[2].surface("intrados"), "vault brick")

    def test_compiler_rejects_regional_and_dated_overrides(self):
        source = json.loads(SOURCE.read_text())
        element = source["types"]["bridge.masonry_arch"]["elements"]["baluster"]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "recipes.sqlite3"
            for selector in ({"region": "XX"}, {"from_year": 1980}):
                with self.subTest(selector=selector):
                    element["variants"] = [dict(selector, finish="concrete")]
                    with self.assertRaisesRegex(ValueError, "single global finish"):
                        compile_recipes(source, path)
                    self.assertFalse(path.exists())

    def test_compiler_rejects_unknown_global_finish(self):
        source = json.loads(SOURCE.read_text())
        del source["finishes"]["concrete"]
        with (
            TemporaryDirectory() as directory,
            self.assertRaisesRegex(ValueError, "unknown finish concrete"),
        ):
            compile_recipes(source, Path(directory) / "recipes.sqlite3")
