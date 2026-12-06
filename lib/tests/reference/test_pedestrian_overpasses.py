import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.pedestrian_overpasses import (
    DECK_DEPTH_M,
    MAX_SUPPORT_SPAN_M,
    walking_deck_supports,
)
from outshine.architecture.transport.viaducts import LOWER_CLEARANCE
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


class PedestrianOverpassTest(unittest.TestCase):
    def test_rail_footbridge_joins_fragmented_guides_to_public_paths(self):
        def route(points, tags):
            return "transportation", shapely.LineString(points), tags

        foot = {"class": "path", "subclass": "footway"}
        bridge = foot | {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                route([(0, -48), (0, 48)], {"class": "rail", "subclass": "rail"}),
                route([(-18, 0), (18, 0)], bridge),
                route([(18, 0), (25, 0)], bridge),
                route([(-44, 0), (-18, 0)], foot),
                route([(25, 0), (44, 0)], foot),
            ],
        )
        world = assemble(source, 45)
        (deck,) = world.architecture.pedestrian_overpasses
        self.assertEqual(len(deck.stairs), 2)
        sidewalk = indexed_surface_elevations(world["sidewalk"])
        tops = np.array([s.ports[-1].edge.mean(axis=0) for s in deck.stairs])
        np.testing.assert_allclose(sidewalk(tops), deck.elevation, atol=2e-6)
        bottoms = np.array([s.ports[0].edge.mean(axis=0) for s in deck.stairs])
        np.testing.assert_allclose(sidewalk(bottoms), 0.0, atol=2e-6)
        self.assertTrue(deck.replaced_walk.covers(shapely.Point(22, 0)))
        heads = indexed_surface_elevations(world["rail head"])([[0.75, 0]])
        self.assertGreaterEqual(
            deck.elevation - DECK_DEPTH_M - heads[0], LOWER_CLEARANCE["rail"]
        )

    def test_long_walkway_seats_intermediate_piers_outside_the_running_corridors(self):
        path = shapely.LineString([(0, 0), (93, 0)])
        deck = shapely.box(0, -1, 93, 1)
        corridors = shapely.union_all(
            [
                shapely.box(a, -4, b, 4)
                for a, b in ((10, 24), (29, 46), (52, 70), (77, 87))
            ]
        )
        supports = walking_deck_supports(path, deck, corridors)
        self.assertEqual(len(supports), 5)
        stations = [point[0] for point, _ in supports]
        self.assertLessEqual(max(np.diff(stations)), MAX_SUPPORT_SPAN_M)
        self.assertTrue(
            all(deck.covers(pier) and pier.disjoint(corridors) for _, pier in supports)
        )
        self.assertFalse(walking_deck_supports(path, deck, shapely.box(4, -4, 38, 4)))

    def test_station_concourse_connects_both_ends_of_each_platform(self):
        rail = {"class": "rail", "subclass": "rail"}
        covered = rail | {"brunnel": "tunnel", "layer": -1}
        foot = {"class": "path", "subclass": "footway"}
        steps = foot | {"subclass": "steps"}
        platform = foot | {"subclass": "platform"}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", shapely.box(-24, -28, 24, 28), {"render_height": 5}),
                *(
                    ("transportation", shapely.LineString([(a, y), (b, y)]), tags)
                    for y in (-8, 0, 8)
                    for a, b, tags in (
                        (-44, -26, rail),
                        (-26, 26, covered),
                        (26, 44, rail),
                    )
                ),
                *(
                    ("transportation", shapely.box(-23, y - 2, 23, y + 2), platform)
                    for y in (-4, 4)
                ),
                ("transportation", shapely.LineString([(0, -14), (0, 14)]), foot),
                *(
                    ("transportation", shapely.LineString([(a, y), (b, y)]), tags)
                    for y in (-4, 4)
                    for a, b, tags in ((-9, 9, foot), (-21, -9, steps), (9, 21, steps))
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(0, sign * a), (0, sign * b)]),
                        tags,
                    )
                    for sign in (-1, 1)
                    for a, b, tags in ((14, 25, steps), (25, 38, foot))
                ),
            ],
        )
        world = assemble(source, 48)
        (deck,) = world.architecture.pedestrian_overpasses
        self.assertEqual(len(deck.stairs), 6)
        self.assertEqual(
            [len(p.landings) for p in world.architecture.surface_platforms], [2, 2]
        )
        paving = indexed_surface_elevations(world["paving"])
        for stair in deck.stairs:
            np.testing.assert_allclose(
                paving(np.linspace(*stair.ports[-1].edge, num=9)),
                deck.elevation,
                atol=2e-6,
            )
            self.assertLessEqual(np.diff(stair.heights).max(), 0.20 + 1e-8)
        np.testing.assert_allclose(paving(np.array([[0, -25.1], [0, 25.1]])), 0.0)
        vertices, faces = map(np.asarray, world["wall"])
        triangles = vertices[faces]
        eye_level = (triangles[:, :, 2].min(axis=1) < 1.7) & (
            triangles[:, :, 2].max(axis=1) > 1.7
        )
        walls = shapely.convex_hull(shapely.multipoints(triangles[eye_level, :, :2]))
        for sign in (-1, 1):
            entry = shapely.LineString([(0, sign * 25.3), (0, sign * 28.5)]).buffer(
                0.6, cap_style="flat"
            )
            self.assertFalse(shapely.intersects(walls, entry).any())
        head = indexed_surface_elevations(world["rail head"])(np.array([[0, 0.75]]))[0]
        self.assertGreaterEqual(
            deck.elevation - DECK_DEPTH_M - head, LOWER_CLEARANCE["rail"]
        )

        source.features.pop()
        self.assertFalse(assemble(source, 48).architecture.pedestrian_overpasses)

    def test_station_stairs_join_raised_platforms_under_a_clear_ceiling(self):
        outline = shapely.box(-18, -20, 18, 20)
        bridge = shapely.LineString(
            [(-9.5, 0), (-9.5, 2), (-8, 4), (8, 4), (9.5, 2), (9.5, 0)]
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", outline, {"render_height": 13}),
                *(
                    (
                        "transportation",
                        shapely.LineString([(x, -45), (x, 45)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for x in (-3, 3)
                ),
                *(
                    (
                        "transportation",
                        shapely.box(lo, -17, hi, 17),
                        {"class": "path", "subclass": "platform"},
                    )
                    for lo, hi in ((-10, -5.1), (5.1, 10))
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(x, -10), (x, 0)]),
                        {"class": "path", "subclass": "steps"},
                    )
                    for x in (-9.5, 9.5)
                ),
                (
                    "transportation",
                    bridge,
                    {
                        "class": "path",
                        "subclass": "footway",
                        "brunnel": "bridge",
                        "layer": 1,
                    },
                ),
            ],
        )
        world = assemble(source, 48)
        (deck,) = world.architecture.pedestrian_overpasses
        paving = indexed_surface_elevations(world["paving"])
        handrail = indexed_surface_elevations(world["painted iron"])
        for stair in deck.stairs:
            toe = stair.ports[0]
            platform, landing = next(
                (platform, landing)
                for platform in world.architecture.surface_platforms
                for landing in platform.landings
                if landing.approach.coords[0] == toe.point
            )
            approach = landing.approach.buffer(0.60, cap_style="flat")
            self.assertLess(approach.difference(platform.footprint).area, 1e-6)
            self.assertGreater(toe.elevation, 1.0)
            section = np.linspace(*toe.edge, num=9)
            np.testing.assert_allclose(paving(section), toe.elevation, atol=2e-6)
            rises = np.diff(stair.heights)
            self.assertLessEqual(rises.max(), 0.20 + 1e-8)
            landings = np.flatnonzero(rises == 0)
            self.assertGreaterEqual(landings.size, 2)
            self.assertLessEqual(max(landings[0], len(rises) - landings[-1] - 1), 17)
            middle = len(stair.heights) // 2
            section = stair.sections[middle]
            inward = section[::-1] - section
            inward /= np.linalg.norm(inward, axis=1, keepdims=True)
            self.assertTrue(
                np.all(handrail(section + 0.14 * inward) > stair.heights[middle] + 0.7)
            )
        section = np.array([[-3.75, 4.0], [3.75, 4.0]])
        rail_heads = indexed_surface_elevations(world["rail head"])(section)
        np.testing.assert_allclose(rail_heads, 0.532)
        self.assertGreaterEqual(
            deck.elevation - DECK_DEPTH_M - rail_heads.max(), LOWER_CLEARANCE["rail"]
        )

        source.features[0] = ("building", outline, {"render_height": 8})
        self.assertFalse(assemble(source, 48).architecture.pedestrian_overpasses)

        source.features[0] = ("building", outline, {"render_height": 13})
        name, _, tags = source.features[3]
        platform = shapely.box(-9, -6, -5.1, 17).union(
            shapely.box(-9, -11.4, -8.55, -5.9)
        )
        source.features[3] = name, platform, tags
        pinched = assemble(source, 48)
        self.assertEqual(len(pinched.architecture.surface_platforms), 2)
        self.assertFalse(pinched.architecture.pedestrian_overpasses)

    def test_walk_joins_both_stairs_and_keeps_the_track_open(self):
        bridge = shapely.LineString([(-8, 0), (8, 0)])
        stairs = (
            shapely.LineString([(-18, 0), (-8, 0)]),
            shapely.LineString([(8, 0), (18, 0)]),
        )
        axis = shapely.LineString([(0, -30), (0, 30)])
        bridge_tags = {"class": "path", "subclass": "footway", "brunnel": "bridge"}
        stairs_tags = {"class": "path", "subclass": "steps"}
        features = [
            ("transportation", axis, {"class": "rail", "subclass": "rail"}),
            ("transportation", bridge, bridge_tags),
            ("transportation", stairs[0], stairs_tags),
            ("transportation", shapely.reverse(stairs[0]), stairs_tags),
            ("transportation", stairs[1], stairs_tags),
        ]
        source = SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))
        source.road_bridge_context = (
            {},
            [
                (axis, features[0][2]),
                (
                    shapely.MultiLineString([stairs[0], [(8 - 0.3e-6, 0), (18, 0)]]),
                    stairs_tags,
                ),
            ],
        )

        world = assemble(source, 32)
        (overpass,) = world.architecture.pedestrian_overpasses
        (suspended,) = world.support.suspended_route_decks
        vertices, faces = map(np.asarray, world[overpass.material])
        top = vertices[faces[suspended.faces]]
        self.assertEqual(suspended.material, overpass.material)
        self.assertAlmostEqual(suspended.soffit_m, overpass.elevation - DECK_DEPTH_M)
        np.testing.assert_allclose(top[:, :, 2], overpass.elevation)
        self.assertTrue(suspended.footprint.equals(overpass.footprint))
        path = indexed_surface_elevations(world["sidewalk"])
        for stair, contact in zip(overpass.stairs, overpass.contacts, strict=True):
            np.testing.assert_allclose(
                path(shapely.get_coordinates(contact)), overpass.elevation
            )
            self.assertAlmostEqual(stair.ports[0].elevation, 0)
            rises = np.diff(stair.heights)
            self.assertGreater(rises[0], 0)
            self.assertLessEqual(max(rises), 0.20 + 1e-8)
        self.assertEqual(len(overpass.supports), 2)

        xy = (
            np.array(np.meshgrid([-0.75, 0.75], np.linspace(-0.6, 0.6, 25)))
            .reshape(2, -1)
            .T
        )
        rails = indexed_surface_elevations(world["rail head"])(xy)
        self.assertTrue(np.isfinite(rails).all())
        clearance = overpass.elevation - DECK_DEPTH_M - rails.max()
        self.assertGreaterEqual(clearance, LOWER_CLEARANCE["rail"])

        features[-1] = (
            "transportation",
            shapely.LineString([(8, 0), (10, 0)]),
            stairs_tags,
        )
        self.assertFalse(assemble(source, 32).architecture.pedestrian_overpasses)
