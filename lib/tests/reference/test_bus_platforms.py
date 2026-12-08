import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.transport.bus_platforms import (
    KERB_M,
    plan_bus_platforms,
)
from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    surface_index,
)
from outshine.architecture.transport.viaducts import Viaduct, draw_viaduct
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


def _site():
    deck = Viaduct(
        shapely.box(-24, -8, 24, 8),
        shapely.box(-24, -1.7, 24, 1.7),
        1,
        frozenset(),
        shapely.Polygon(),
        np.zeros(2),
        np.array([1.0, 0.0]),
        48.0,
        7.0,
        0.025,
        outline_id=1,
        carriageway_uses=frozenset({("busway", 1)}),
    )
    features = [
        (
            "transportation",
            shapely.LineString([(-22, -4), (21, -4)]),
            {"class": "path", "subclass": "footway", "layer": 3, "id": 17},
        ),
        ("poi", shapely.Point(0, -4.6), {"class": "bus", "subclass": "bus_stop"}),
    ]
    return deck, features


class BusPlatformTest(unittest.TestCase):
    def test_carrier_opening_cuts_the_raised_platform_without_refitting_its_surface(
        self,
    ):
        deck, features = _site()
        platforms = plan_bus_platforms((deck,), features, ())[id(deck)]
        opening = shapely.box(-6.2, -4.8, -3.5, -2.2)
        self.assertTrue(platforms[0].footprint.covers(opening))

        def draw(access_openings):
            vertex_buffers = MeshBuffers()
            draw_viaduct(
                vertex_buffers,
                deck,
                lambda xy: np.zeros(len(xy)),
                bus_platforms=platforms,
                access_openings=access_openings,
            )
            return vertex_buffers

        baseline = draw(None)
        cut = draw(opening)
        centre = [[opening.centroid.x, opening.centroid.y]]
        for material in ("station terrazzo", "bridge deck"):
            self.assertTrue(
                np.isneginf(indexed_surface_elevations(cut[material])(centre))
            )
        for material in ("platform tactile", "platform nosing"):
            for original, retained in zip(
                baseline[material], cut[material], strict=True
            ):
                np.testing.assert_array_equal(original, retained)

        old_road, new_road = (
            Mesh(*map(np.asarray, s["road"])) for s in (baseline, cut)
        )
        for road in (old_road, new_road):
            area = shapely.union_all(
                shapely.polygons(road.vertices[road.triangles, :2])
            )
            self.assertTrue(area.equals(deck.pavement))
        xy, old, new = surface_overlay(old_road, new_road, deck.pavement)
        self.assertTrue(len(xy))
        np.testing.assert_allclose(
            face_height(old_road, old, xy), face_height(new_road, new, xy), atol=1e-9
        )

        edge = shapely.LineString([(-6.2, -4.75), (-6.2, -2.25)])
        trimmed = Mesh(*map(np.asarray, cut["station terrazzo"]))
        profile = pavement_edge_profile(trimmed, surface_index(trimmed), edge)
        self.assertIsNotNone(profile)
        points = shapely.get_coordinates(profile, include_z=True)
        self.assertGreater(len(points), 2)
        np.testing.assert_allclose(
            points[:, 2],
            indexed_surface_elevations(baseline["station terrazzo"])(points[:, :2]),
            atol=1e-9,
            rtol=0,
        )

    def test_raised_boarding_seats_on_the_rendered_deck_and_keeps_the_bus_lane(self):
        deck, features = _site()
        source = SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))
        world = assemble(source, 35, (deck,))
        (platform,) = world.architecture.bus_platforms
        self.assertEqual((platform.source_way, platform.source_layer), (17, 3))
        self.assertTrue(deck.footprint.covers(platform.footprint))
        self.assertEqual(deck.pavement.intersection(platform.footprint).area, 0)
        edge = shapely.union_all(platform.boarding_edges)
        self.assertGreater(edge.length, 7.5)
        road = indexed_surface_elevations(world["road"])
        nosing = indexed_surface_elevations(world["platform nosing"])
        tactile = indexed_surface_elevations(world["platform tactile"])
        stations = np.linspace(-3, 3, 13)
        kerb = np.c_[stations, np.full_like(stations, -1.75)]
        bus = np.c_[stations, np.full_like(stations, -1.65)]
        warning = np.c_[stations, np.full_like(stations, -1.98)]
        np.testing.assert_allclose(road(bus), deck.height(bus), atol=1e-6)
        np.testing.assert_allclose(nosing(kerb) - road(bus), KERB_M, atol=1e-6)
        np.testing.assert_allclose(
            tactile(warning), platform.heights(warning), atol=1e-6
        )
        ends = np.array([[-9, -4], [9, -4]])
        np.testing.assert_allclose(platform.heights(ends), deck.height(ends), atol=1e-6)

    def test_boarding_seat_requires_a_public_side_and_unambiguous_headroom(self):
        deck, features = _site()
        name, side, tags = features[0]
        stop = features[1]
        low_roof = BuildingVolume(shapely.box(-3, -6, 3, -1), 8.0, 8.7)
        stacked = replace(deck, outline_id=2, elevation=12)
        blocked = replace(stacked, elevation=9.0, carriageway_uses=frozenset())
        for decks, evidence, occupied in (
            ((deck,), [(name, side, tags | {"foot": "no"}), stop], ()),
            ((deck,), features, (low_roof,)),
            ((deck, stacked), features, ()),
            ((deck, blocked), features, ()),
        ):
            self.assertEqual(plan_bus_platforms(decks, evidence, occupied), {})
