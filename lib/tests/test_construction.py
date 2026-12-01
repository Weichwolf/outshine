"""Check the construction catalog used by building and crossing generators."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from outshine.architecture.buildings.building_colours import FACADE_SURFACE
from outshine.architecture.construction import construction_catalog, element_recipe
from outshine.architecture.transport.bridge_truss import TRUSS_SURFACE
from outshine.architecture.transport.masonry_vaults import masonry_vaults_by_way
from outshine.architecture.transport.road_bridges import DECK_SURFACE


class ConstructionCatalog(unittest.TestCase):
    def test_resolves_the_emitted_surfaces_for_the_four_recipes(self):
        for type_id, element, material, surface in (
            ("bridge.concrete_slab", "deck", "reinforced_concrete", DECK_SURFACE),
            ("bridge.steel_truss", "truss", "steel", TRUSS_SURFACE),
            (
                "building.rendered_envelope",
                "facade_finish",
                "mineral_render",
                FACADE_SURFACE,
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
            "finishes": construction_catalog()["finishes"],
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
        with patch(
            "outshine.architecture.construction.construction_catalog",
            return_value=catalog,
        ):
            for context, material, provenance in cases:
                with self.subTest(context=context):
                    recipe = element_recipe(
                        "bridge.masonry_arch", "baluster", **context
                    )
                    self.assertEqual(
                        (recipe.material, recipe.provenance), (material, provenance)
                    )
