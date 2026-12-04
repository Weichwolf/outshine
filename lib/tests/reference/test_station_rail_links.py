import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.station_rail_links import plan_station_rail_links
from outshine.architecture.buildings.surface_platforms import (
    MAXIMUM_BOARDING_ERROR_M,
    draw_elevated_platform,
)
from outshine.architecture.transport.elevated_rail import (
    ElevatedRailDeck,
    deck_footprint,
)
from outshine.architecture.transport.rail_arch import plan_rail_arch
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    RailRecipe,
)
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.architecture.transport.viaduct_tracks import ViaductTrack
from outshine.architecture.transport.viaducts import SLAB_DEPTH, Viaduct
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.lattice import terrain_grid


class StationRailLinkTest(unittest.TestCase):
    def setUp(self):
        self.rows = (-2.0, 2.0)
        before = tuple(shapely.LineString([(-35, y), (0, y)]) for y in self.rows)
        after = tuple(shapely.LineString([(120, y), (180, y)]) for y in self.rows)
        self.approach = Viaduct(
            deck_footprint(before),
            shapely.Polygon(),
            2,
            frozenset(),
            shapely.Polygon(),
            np.array([0.0, 0.0]),
            np.array([1.0, 0.0]),
            35,
            9,
            -0.01,
            tracks=tuple(ViaductTrack(line, RailRecipe()) for line in before),
        )
        wet = deck_footprint(after)
        arch = plan_rail_arch(wet, after, np.array([[124, 0], [176, 0]]))
        self.assertIsNotNone(arch)
        self.bridge = ElevatedRailDeck(
            wet, after, after, (), np.array([1.0, 0.0]), 8, "rail", (), arch=arch
        )
        self.building = SimpleNamespace(
            polygon=shapely.box(9, -13, 89, 13),
            bottom=0,
            top=20,
            station=None,
            passages=(),
        )
        self.platform = (
            "transportation",
            shapely.box(17, 4.8, 72, 8),
            {"class": "path", "subclass": "platform", "layer": 2},
        )
        self.road = (
            "transportation",
            shapely.LineString([(103, -20), (103, 20)]),
            {"class": "tertiary"},
        )
        rail = {"class": "rail", "brunnel": "bridge"}
        self.courses = tuple(
            ("transportation", shapely.LineString(rows), dict(rail, layer=level))
            for y in self.rows
            for rows, level in (
                ([(-35, y), (55, y)], 1),
                ([(55, y), (180, y)], 2),
            )
        )
        self.extent = shapely.box(-230, -230, 230, 230)
        self.water = shapely.box(130, -20, 174, 20)

    def plan(self, features, ground_m=0.0, engaged=()):
        source = SimpleNamespace(
            features=features,
            viaduct_context=self.courses,
            height=lambda xy: np.full(len(xy), ground_m),
        )
        vertices, quads = terrain_grid(source, 230)
        return plan_station_rail_links(
            source,
            self.extent,
            (self.approach,),
            (self.bridge,),
            [self.building],
            vertices,
            quads,
            self.water,
            engaged,
        )

    def test_through_station_matches_both_decks_across_mapped_layer_change(self):
        [link] = self.plan((self.platform, self.road))
        self.assertEqual(len(link.tracks), 2)
        self.assertEqual(len(link.hardware), 4)
        self.assertEqual(link.building, self.building.polygon)
        self.assertTrue(
            link.hall.openings.covers(shapely.LineString([(9, 2), (89, 2)]))
        )
        self.assertTrue(link.footprint.touches(self.approach.footprint))
        self.assertTrue(link.footprint.touches(self.bridge.footprint))
        self.assertTrue(
            all(not pier.intersects(self.road[1]) for pier in link.supports)
        )
        np.testing.assert_allclose(link.height(np.array([[0, 2], [120, -2]])), [9, 8])
        self.assertLessEqual(link.hall.floor, 8 - SLAB_DEPTH)

    def test_link_requires_station_evidence_and_keeps_existing_clearance(self):
        self.assertFalse(self.plan((self.road,)))
        self.assertFalse(self.plan((self.platform, self.road), ground_m=5))
        self.assertFalse(self.plan((self.platform,), engaged=(self.bridge.tracks[0],)))

    def test_mapped_platform_tracks_the_sloped_rail_and_keeps_its_finishes(self):
        [link] = self.plan((self.platform, self.road))
        [platform] = link.hall.fitted_platforms
        self.assertTrue(link.hall.openings.buffer(2e-6).covers(platform.footprint))
        rail = shapely.LineString([(0.0, 2.0), (120.0, 2.0)])
        self.assertGreaterEqual(
            platform.footprint.distance(rail), BALLAST_WIDTH / 2 - 2e-6
        )
        [edge] = platform.boarding_edges
        self.assertGreater(edge.length, 50)
        edge_points = shapely.get_coordinates(edge)
        self.assertLessEqual((edge_points[:, 1] - 2.0).max(), 1.8)
        rail_points = edge_points.copy()
        rail_points[:, 1] = 2.0
        rise = platform.heights(edge_points) - (
            link.height(rail_points) + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
        )
        np.testing.assert_allclose(rise, 0.8, atol=MAXIMUM_BOARDING_ERROR_M)
        self.assertGreater(np.ptp(platform.elevation), 0.5)
        products = MeshBuffers()
        draw_elevated_platform(products, platform, link.hall.floor)
        for name in ("platform nosing", "platform tactile", "station terrazzo"):
            self.assertGreater(len(products[name][1]), 0)
        self.assertEqual(
            np.min(np.asarray(products["tunnel concrete"][0])[:, 2]), link.hall.floor
        )
