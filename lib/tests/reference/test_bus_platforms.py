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
from outshine.architecture.transport.viaducts import Viaduct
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
