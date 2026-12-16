import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.building_sites import survey_buildings
from outshine.architecture.buildings.building_support import supported_parts
from outshine.world.regional_detail import building_shells


class BuildingSupportTest(unittest.TestCase):
    base = shapely.box(30, 350, 90, 410)
    block = shapely.box(40, 360, 80, 400)

    def setUp(self):
        self.hidden = {"hide_3d": True, "render_height": 122}
        self.part = {"render_height": 134, "render_min_height": 121}

    def test_missing_base_reaches_ground_at_each_distance(self):
        lots = [(self.base, self.hidden), (self.block, self.part)]
        survey = survey_buildings(
            [], (), transport=(), extent=self.base, observations=lots
        )
        tags = dict(survey.footprints)[self.block]
        self.assertEqual(tags["render_min_height"], 0)
        self.assertEqual(tags["render_height"], 134)
        self.assertEqual(self.part["render_min_height"], 121)
        data = {
            "building": {
                "extent": 500,
                "features": [
                    {
                        "geometry": shapely.geometry.mapping(plan),
                        "properties": properties,
                    }
                    for plan, properties in lots
                ],
            }
        }
        source = SimpleNamespace(lon=0, lat=0, datum=0, metres=np.full(2, 111000.0))
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **kw: (np.zeros_like(lat), None)
        )
        for distant in (False, True):
            products = building_shells(
                data,
                np.array([0, 500]),
                np.array([500, 0]),
                source,
                dem,
                1,
                900,
                distant=distant,
            )
            walls = np.concatenate(
                [
                    v[f]
                    for name, v, f in products
                    if name.startswith("regional walls") and f.shape[1] == 4
                ]
            )
            self.assertTrue((walls[:, :, 2].min(axis=1) <= 0).all())
            self.assertGreater(walls[:, :, 2].max(), 120)

    def test_keep_open_clearances_and_supported_storeys(self):
        for extra in (
            {"building": "roof"},
            {"building:part": "bridge"},
            {"render_min_height": 2.4},
        ):
            tags = [self.hidden, self.part | extra]
            self.assertEqual(supported_parts([self.base, self.block], tags), tags)
        plans = [self.base, self.block, shapely.box(40, 360, 43, 400)]
        tags = [self.hidden, self.part, {"render_height": 121}]
        self.assertEqual(supported_parts(plans, tags), tags)

    def test_only_lowest_unsupported_part_extends_through_missing_storeys(self):
        upper = {"render_height": 150, "render_min_height": 132}
        for order in ((0, 1, 2), (2, 1, 0)):
            plans = [self.base, self.block, self.block.buffer(-4)]
            tags = [self.hidden, self.part, upper]
            fitted = supported_parts(
                [plans[i] for i in order], [tags[i] for i in order]
            )
            self.assertEqual(fitted[order.index(1)]["render_min_height"], 0)
            self.assertEqual(fitted[order.index(2)], upper)
