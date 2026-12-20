import unittest

import shapely
from outshine.architecture.transport.footway_joins import footway_turns
from outshine.terrain.ground_surface import _route_nodes, at_grade_routes


class FootwayJoinTest(unittest.TestCase):
    def test_batched_turns_preserve_arm_order_width_and_short_approaches(self):
        paths = []
        expected = []
        bounds = (-100., -100., 2000., 100.)
        for i in range(64):
            x = 24 * i
            width = 1.5 + i % 3
            length = 0.5 if i % 7 == 0 else 9
            y = -length if i % 2 else length
            arms = [
                ("sidewalk", shapely.LineString([(x - 9, 0), (x, 0), (x + 9, 0)]), width, None),
                ("sidewalk", shapely.LineString([(x, 0), (x, y)]), width, None),
            ]
            turns = list(footway_turns(arms, _route_nodes(arms), {0, 1}, bounds))
            self.assertEqual(len(turns), 0 if length < 1 else 2)
            expected.extend(turns)
            paths.extend(arms)
        actual = list(footway_turns(paths, _route_nodes(paths), set(range(len(paths))), bounds))
        self.assertEqual([p.wkb for p in actual], [p.wkb for p in expected])

    domain = shapely.box(-10, -10, 10, 10)

    west = shapely.LineString([(-6, 0), (0, 0)])
    east = shapely.LineString([(0.5, 0.2), (6, 0.2)])

    def setUp(self):
        self.tags = {"class": "path", "subclass": "footway"}

    def test_parallel_walk_releases_both_wheel_tracks_and_keeps_approaches(self):
        road = (shapely.LineString([(-6, 0), (6, 0)]), {"class": "tertiary"})
        path = shapely.LineString([(-10, 2), (-6, 0.4), (6, 0.8), (10, 2)])
        for axis in (path, path.reverse()):
            surfaces = at_grade_routes([road, (axis, self.tags)], self.domain)
            self.assertTrue(surfaces["road"].covers(shapely.box(-5, -1, 5, 1)))
            walk = surfaces["sidewalk"]
            self.assertEqual(walk.geom_type, "Polygon")
            self.assertTrue(walk.covers(shapely.LineString([(-5, 3.9), (5, 3.9)])))
            for x in (-9.9, 9.9):
                self.assertTrue(walk.covers(shapely.Point(x, 2)))

    def test_walk_cannot_be_shifted_across_a_service_access(self):
        roads = [
            (shapely.LineString([(-9, y), (9, y)]), {"class": "minor"}) for y in (0, 6)
        ]
        walk = shapely.LineString([(-7, 0.6), (7, 0.6)])
        # A service access ends inside the proposed walking strip.
        access = (shapely.LineString([(0, 6), (0, 3)]), {"class": "service"})
        surfaces = at_grade_routes([*roads, access, (walk, self.tags)], self.domain)
        self.assertTrue(surfaces["sidewalk"].covers(walk))

    def test_parallel_shift_cannot_disconnect_a_side_path(self):
        road = (shapely.LineString([(-9, 0), (9, 0)]), {"class": "minor"})
        walk = (shapely.LineString([(-7, 0.6), (7, 0.6)]), self.tags)
        spur = (shapely.LineString([(0, 0.6), (0, 2)]), self.tags)
        surfaces = at_grade_routes([road, walk, spur], self.domain)
        self.assertTrue(surfaces["sidewalk"].covers(walk[0]))

    def test_staggered_ends_share_a_continuous_walking_strip(self):
        routes = [(self.west, self.tags), (self.east, self.tags)]
        walk = at_grade_routes(routes, self.domain)["sidewalk"]
        self.assertTrue(walk.covers(shapely.box(-4, -0.6, 4, 0.8)))
        opposite = [(line.reverse(), tags) for line, tags in reversed(routes)]
        self.assertTrue(walk.equals(at_grade_routes(opposite, self.domain)["sidewalk"]))

    def test_do_not_extend_across_a_cut_or_restricted_endpoint(self):
        gap = shapely.Point(0.25, 0.1)
        for tags in (
            {"access": "no"},
            {"foot": "private"},
            {"subclass": "steps"},
            {"layer": 1},
            {"footway": "crossing"},
            {"surface": "gravel"},
        ):
            with self.subTest(tags=tags):
                routes = [(self.west, self.tags), (self.east, self.tags | tags)]
                self.assertFalse(
                    at_grade_routes(routes, self.domain)["sidewalk"].covers(gap)
                )
        routes = [(self.west, self.tags), (self.east, self.tags)]
        blocked = {(None, self.east): shapely.box(0.45, -1, 1, 1)}
        self.assertFalse(
            at_grade_routes(routes, self.domain, walk_cuts=blocked)["sidewalk"].covers(
                gap
            )
        )

    def test_keep_carriageway_intact_between_facing_footways(self):
        crossing = shapely.LineString([(0, -6), (0, 6)])
        routes = [
            (shapely.LineString([(-6, 0), (-0.4, 0)]), self.tags),
            (shapely.LineString([(0.4, 0), (6, 0)]), self.tags),
            (crossing, {"class": "service", "width": 3.4}),
        ]
        fitted = at_grade_routes(routes, self.domain)
        self.assertTrue(fitted["road"].covers(shapely.box(-1.5, -1, 1.5, 1)))
        self.assertFalse(fitted["sidewalk"].intersects(shapely.box(-1.5, -1, 1.5, 1)))

    def test_no_join_for_diverging_or_ambiguous_arms(self):
        routes = [(self.west, self.tags)]
        for other in (
            shapely.LineString([(0.4, 0), (0.4, 6)]),
            shapely.LineString([(1, 0), (6, 0)]),
        ):
            walk = at_grade_routes([*routes, (other, self.tags)], self.domain)[
                "sidewalk"
            ]
            self.assertFalse(walk.covers(shapely.Point(0.2, -0.2)))
        routes.extend(
            [
                (self.east, self.tags),
                (shapely.LineString([(0.5, -0.2), (6, -0.2)]), self.tags),
            ]
        )
        self.assertFalse(
            at_grade_routes(routes, self.domain)["sidewalk"].covers(
                shapely.Point(0.25, 0)
            )
        )

    def test_public_turns_match_for_split_and_continuous_through_paths(self):
        through = shapely.LineString([(-8, 0), (0, 0), (8, 0)])
        branch = shapely.LineString([(0, 0), (0, 8)])
        tags = self.tags | {"surface": "paved", "width": 2}
        walk = at_grade_routes([(through, tags), (branch, tags)], self.domain)[
            "sidewalk"
        ]
        self.assertTrue(walk.covers(shapely.box(-8, -1, 8, 1)))
        self.assertTrue(walk.covers(shapely.box(-1, 0, 1, 8)))
        for side in (-1, 1):
            self.assertTrue(walk.contains(shapely.Point(side * 1.4, 1.4)))
            self.assertFalse(walk.contains(shapely.Point(side * 1.6, 1.6)))
            self.assertFalse(walk.contains(shapely.Point(side * 1.4, -1.4)))
        split = [
            (branch.reverse(), tags),
            (shapely.LineString([(8, 0), (0, 0)]), tags),
            (shapely.LineString([(0, 0), (-8, 0)]), tags),
        ]
        other = at_grade_routes(split, self.domain)["sidewalk"]
        self.assertLess(walk.symmetric_difference(other).area, 1e-9)

    def test_turns_respect_foot_access_material_cuts_and_short_arms(self):
        through = shapely.LineString([(-8, 0), (0, 0), (8, 0)])
        branch = shapely.LineString([(0, 0), (0, 8)])
        corner = shapely.Point(1.15, 1.15)
        for attrs in (
            {"foot": "no"},
            {"access": "private"},
            {"subclass": "steps"},
            {"footway": "crossing"},
            {"surface": "fine_gravel"},
        ):
            with self.subTest(attrs=attrs):
                routes = [(through, self.tags), (branch, self.tags | attrs)]
                self.assertFalse(
                    at_grade_routes(routes, self.domain)["sidewalk"].covers(corner)
                )
        short = shapely.LineString([(0, 0), (0, 2)])
        routes = [(through, self.tags), (short, self.tags)]
        self.assertFalse(
            at_grade_routes(routes, self.domain)["sidewalk"].covers(corner)
        )
        routes = [(through, self.tags), (branch, self.tags)]
        cuts = {(None, branch): shapely.box(-1, 0, 1, 1)}
        self.assertFalse(
            at_grade_routes(routes, self.domain, walk_cuts=cuts)["sidewalk"].covers(
                corner
            )
        )

    def test_crossroads_keep_square_corners_and_turns_survive_window_clipping(self):
        through = shapely.LineString([(-8, 0), (0, 0), (8, 0)])
        north = shapely.LineString([(0, 0), (0, 8)])
        south = shapely.LineString([(0, 0), (0, -8)])
        routes = [(through, self.tags), (north, self.tags)]
        whole = at_grade_routes(routes, self.domain)["sidewalk"]
        window = shapely.box(1, 1, 5, 5)
        cropped = at_grade_routes(routes, window)["sidewalk"]
        self.assertGreater(cropped.area, 0)
        self.assertLess(
            cropped.symmetric_difference(whole.intersection(window)).area, 1e-9
        )
        cross = at_grade_routes([*routes, (south, self.tags)], self.domain)["sidewalk"]
        self.assertTrue(cross.intersection(window).is_empty)
