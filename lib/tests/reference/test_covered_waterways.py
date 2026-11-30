import unittest
from types import SimpleNamespace

import numpy as np
from outshine.contracts import Mesh
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.covered_waterways import FALL, ROAD_COVER_M
from outshine.transport.road_bridge_networks import face_height, surface_overlay
from outshine.world.mesh import assemble
from shapely.geometry import LineString


def stream(start, end, **tags):
    return "waterway", LineString([start, end]), {"class": "stream", **tags}


def crossing(*streams):
    road = "transportation", LineString([(0, -19), (0, 19)]), {"class": "service"}
    return assemble(
        SimpleNamespace(height=lambda xy: -0.02 * xy[:, 0], features=[road, *streams]),
        20,
    )


class CoveredWaterwayTest(unittest.TestCase):
    def test_connected_water_below_an_uncut_road(self):
        before = stream((-18, 0), (-3, 0))
        after = stream((3, 0), (19, 0))
        baseline = crossing(before, after)
        world = crossing(before, stream((-3, 0), (3, 0), brunnel="tunnel", id=7), after)

        (waterway,) = world.covered_waterways
        self.assertEqual(waterway.source_id, 7)
        self.assertTrue(waterway.wet)
        centre = waterway.bed.mean(axis=1)
        run = np.linalg.norm(np.diff(centre[:, :2], axis=0), axis=1)
        self.assertTrue(np.all(-np.diff(centre[:, 2]) >= FALL * run - 1e-6))

        road, roof = (
            Mesh(*map(np.asarray, world[name])) for name in ("road", "bridge deck")
        )
        xy, road_face, roof_face = surface_overlay(road, roof, waterway.footprint)
        self.assertGreater(len(xy), 0)
        cover = face_height(road, road_face, xy) - face_height(roof, roof_face, xy)
        self.assertGreaterEqual(float(cover.min()), ROAD_COVER_M - 1e-6)
        points = [(x, y) for x in (-1.5, 0.0, 1.5) for y in np.linspace(-8, 8, 17)]
        actual = indexed_surface_elevations(world["road"])(points)
        original = indexed_surface_elevations(baseline["road"])(points)
        self.assertTrue(np.isfinite(actual).all())
        np.testing.assert_allclose(actual, original, atol=1e-6)

    def test_requires_unique_open_reaches_at_both_ports(self):
        before = stream((-18, 0), (-3, 0))
        bore = stream((-3, 0), (3, 0), brunnel="tunnel", id=7)
        ambiguous = stream((-18, 1), (-3, 0))
        after = stream((3, 0), (19, 0))
        self.assertEqual(crossing(before, bore).covered_waterways, ())
        self.assertEqual(crossing(before, ambiguous, bore, after).covered_waterways, ())
