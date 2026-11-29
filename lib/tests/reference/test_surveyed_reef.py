from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.coastal_survey import SurveyedDepth, SurveyedSubstrate
from outshine.water.surveyed_reef import SurveyedReef, split_edges
from outshine.water.water_bed import inferred_beds
from outshine.water.water_surface import WaterBody


class SurveyedReefTest(TestCase):
    def test_refinement_splits_the_neighbour_across_the_shared_edge(self):
        xy = np.array([[0, 0], [2, 0], [2, 2], [0, 2]], dtype=float)
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        vertices, panels = split_edges(xy, faces, [0])
        self.assertEqual(len(panels), 6)
        polygons = shapely.polygons(vertices[panels])
        self.assertTrue((shapely.area(polygons) > 0).all())
        self.assertAlmostEqual(shapely.area(shapely.union_all(polygons)), 4)
        edges = np.sort(panels[:, [[0, 1], [1, 2], [2, 0]]], axis=-1)
        counts = {
            tuple(edge): n
            for edge, n in zip(
                *np.unique(edges.reshape(-1, 2), axis=0, return_counts=True)
            )
        }
        mid = int(np.flatnonzero((vertices == [1, 1]).all(axis=1))[0])
        self.assertNotIn((0, 2), counts)
        self.assertEqual(counts[0, mid], 2)
        self.assertEqual(counts[2, mid], 2)

    def test_relief_anchors_soundings_and_preserves_sand_and_overlapping_crops(self):
        from affine import Affine
        from pyproj import Transformer

        source = SimpleNamespace(
            lon=-121.90092,
            lat=36.620855,
            metres=np.array([89453.0, 110963.0]),
            datum=0.0,
        )
        project = Transformer.from_crs(4326, 32610, always_xy=True)
        east, north = project.transform(source.lon, source.lat)
        affine = Affine(2, 0, east - 64, 0, -2, north + 64)
        survey = SurveyedDepth(np.full((64, 64), -10.0), affine, 32610, 1.0)
        codes = np.full((64, 64), 3)
        codes[:, 36:] = 1
        substrate = SurveyedSubstrate(codes, affine, 32610)
        reef = SurveyedReef(shapely.box(-18, -18, 18, 18), substrate, 0.54)
        sea = WaterBody(shapely.box(-60, -60, 60, 60), 1.0)
        anchors, weights = survey.soundings_around(
            source, np.array([[0.2, 0.4], [-8.0, 3.4]])
        )
        np.testing.assert_allclose(weights.sum(axis=1), 1.0)
        anchors = anchors.reshape(-1, 2)
        np.testing.assert_allclose(
            reef.relief(source, anchors, survey, np.ones(len(anchors)), 2083),
            0,
            atol=1e-8,
        )
        key = sea.water_class, sea.source_id

        def sample(extent):
            ((_, mesh),) = inferred_beds(
                source,
                (sea,),
                extent,
                surveyed={key: survey},
                reefs={key: reef},
                seed=2083,
            )
            return indexed_surface_elevations(mesh)

        xy = np.random.default_rng(10).uniform(-13, 13, (300, 2))
        floor = sample(shapely.box(-32, -32, 32, 32))
        first = floor(xy)
        second = sample(shapely.box(-25.3, -24.8, 25.2, 25.4))(xy)
        np.testing.assert_allclose(first, second, atol=1e-10, rtol=0)
        self.assertGreater(np.max(np.abs(first + 10.0)), 0.13)
        sand = np.column_stack((np.full(19, 15.0), np.arange(-9.0, 10.0)))
        ((_, baseline),) = inferred_beds(
            source, (sea,), shapely.box(-32, -32, 32, 32), surveyed={key: survey}
        )
        np.testing.assert_array_equal(
            floor(sand), indexed_surface_elevations(baseline)(sand)
        )
