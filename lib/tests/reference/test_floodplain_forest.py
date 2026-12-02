import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.vegetation import floodplain_forest as floodplain
from outshine.vegetation.regional_canopy import crown_template, rooted_crowns
from outshine.vegetation.woodland_prior import unmapped_woodland
from outshine.vegetation.woodland_sites import CANOPY_SCALE


class FloodplainForestTest(unittest.TestCase):
    def test_coherent_stands_fill_vector_gaps_and_keep_reserved_contacts(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.array([120_000, 120_000]))

        def land_cells(lat, lon):
            y, x = np.broadcast_arrays(lat * 120_000, lon * 120_000)
            tree = ((x < 60) & (abs(y) < 70)) | ((x > 90) & (y >= 0) & (y < 8))
            return np.where(tree, 10, 90), np.where(
                x > -65,
                floodplain.PANTANAL,
                42,
            )

        atlas = SimpleNamespace(
            land_cells=land_cells,
            evidence_windows=lambda *_: [(-0.001, -0.001, 0.001, 0.001)],
        )
        forest = floodplain.FloodplainForest.from_atlas(
            atlas,
            source,
            SimpleNamespace(ecoregion_id=floodplain.PANTANAL),
            700,
        )
        self.assertIsNotNone(forest)
        road = shapely.LineString([(-120, 0), (120, 0)])
        water, meadow, building = (
            shapely.box(x - 3, 14, x + 3, 23) for x in (-20, 0, 20)
        )
        features = [
            ("transportation", road, {"class": "tertiary"}),
            ("landcover", meadow, {"class": "grass", "subclass": "meadow"}),
            ("building", building, {}),
        ]
        prior = unmapped_woodland(
            forest.footprint,
            features,
            (water,),
            floodplain=forest.clear_routes(features),
        )
        self.assertTrue(prior.contains(shapely.Point(15, 30)))
        for reserved in (water, meadow, building, road.buffer(8.0)):
            self.assertEqual(prior.intersection(reserved).area, 0)
        self.assertFalse(prior.covers(shapely.Point(-85, 20)))
        self.assertFalse(forest.footprint.covers(shapely.Point(105, 5)))
        self.assertFalse(prior.covers(shapely.Point(15, 92)))

    def test_regional_crowns_use_fitted_roots_and_the_mature_floodplain_forms(self):
        source = SimpleNamespace(
            lat=-17,
            lon=-57,
            datum=115,
            metres=np.array([106_000, 111_000]),
            features=(),
            metric_features=lambda *_: (),
        )
        xy = np.array([(410, 20), (760, 20), (1250, 20)])
        ranks = np.array([0.4, 0.62, 0.97])
        signs = np.full(3, 0.25)
        scale = np.full(3, CANOPY_SCALE[1])
        marks = np.column_stack((ranks, signs, scale))
        bounds = (250, -20, 1500, 55)
        forest = floodplain.FloodplainForest(shapely.box(*bounds), 1500)
        ground = np.array([(250, -20), (1500, -20), (1500, 55), (250, 55)])
        mesh = [(np.c_[ground, ground[:, 0] * 0.002], np.array([[0, 1, 2, 3]]))]
        batches = list(
            rooted_crowns(
                source,
                {},
                {},
                mesh,
                930,
                2083,
                (xy, marks),
                bounds,
                floodplain_forest=forest,
            )
        )
        self.assertEqual(
            [kind for kind, _ in batches],
            [(floodplain.SPECIES, k) for k in (2, 3, 4)],
        )
        np.testing.assert_allclose(
            np.vstack([position for _, position in batches]),
            np.column_stack(
                (
                    xy,
                    xy[:, 0] * 0.002 - 0.10,
                    signs * 2 * np.pi,
                    floodplain.site_scale(scale, canopy=True),
                )
            ),
            rtol=1e-6,
        )
        for kind, _ in batches:
            crown, _ = crown_template(*kind)
            self.assertLessEqual(len(crown[1]), 120)
            self.assertLess(crown[0][:, 2].max(), 12.0)
