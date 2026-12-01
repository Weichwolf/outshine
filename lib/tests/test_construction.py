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

    def test_prefers_observations_then_matching_region_and_element_age(self):
        profiles = (
            {"through_year": 1870, "finish": "brick_lining", "reference": "historic"},
            {"region": "XX", "finish": "concrete", "reference": "regional"},
            {
                "region": "XX",
                "from_year": 1980,
                "finish": "cast_stone_replica",
                "reference": "regional restoration",
            },
            {
                "region": "XX-N",
                "from_year": 1990,
                "finish": "brick_lining",
                "reference": "local restoration",
            },
        )
        catalog = {
            "version": 1,
            "finishes": json.loads(SOURCE.read_text(encoding="utf-8"))["finishes"],
            "types": {
                "bridge.masonry_arch": {
                    "elements": {
                        "baluster": {
                            "finish": "masonry_sandstone",
                            "variants": profiles,
                        }
                    }
                }
            },
        }
        cases = (
            ({}, "sandstone", "global"),
            ({"year": 1860}, "fired_clay_brick", "historic"),
            ({"region": "XX"}, "reinforced_concrete", "regional"),
            ({"region": "XX", "year": 1979}, "reinforced_concrete", "regional"),
            ({"region": "XX", "year": 1980}, "cast_stone", "regional restoration"),
            ({"region": "XX-N", "year": 1980}, "cast_stone", "regional restoration"),
            ({"region": "XX-N", "year": 1990}, "fired_clay_brick", "local restoration"),
            ({"region": "XX-S", "year": 1990}, "cast_stone", "regional restoration"),
            ({"region": "XY", "year": 1980}, "sandstone", "global"),
            (
                {"region": "XX", "year": 1980, "observed": "masonry_sandstone"},
                "sandstone",
                "observed",
            ),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "variants.sqlite3"
            compile_recipes(catalog, path)
            with patch(
                "outshine.architecture.construction.construction_catalog",
                return_value=RecipeCatalog(path),
            ):
                for context, material, provenance in cases:
                    with self.subTest(context=context):
                        recipe = element_recipe(
                            "bridge.masonry_arch", "baluster", **context
                        )
                        self.assertEqual(
                            (recipe.material, recipe.provenance), (material, provenance)
                        )
