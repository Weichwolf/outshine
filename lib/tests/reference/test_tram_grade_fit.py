import unittest

import numpy as np
import shapely
from outshine.architecture.transport.rail_parameters import TRAM_GRADE_LIMIT
from outshine.architecture.transport.road_grade_contacts import GRADE_CHANGE_PER_M
from outshine.architecture.transport.road_landing_grades import LandingGrade
from outshine.architecture.transport.tram_grades import (
    TRAM_CROSSLEVEL_M,
    fit_bench_tracks,
    fit_tram_grades,
)
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice, terrain_height
from outshine.world.road_terrain import _tram_reservations
from scipy.sparse import csc_matrix


class TramGradeFitTests(unittest.TestCase):
    def test_levelling_crossfall_preserves_vertical_curve_at_fixed_ends(self):
        axis = np.arange(-10.0, 11)
        vertices, quads = lattice(
            axis, axis, lambda xy: 0.002 * xy[:, 0] ** 2 + 0.085 * xy[:, 1]
        )
        mesh = Mesh(vertices, terrain_triangles(quads))
        pins = np.flatnonzero((abs(vertices[:, :2]) == 10).any(axis=1))
        grade = LandingGrade(
            csc_matrix((0, len(vertices))), np.empty(0), pins, np.ones(len(vertices))
        )
        line = shapely.LineString([(-10, 0), (10, 0)])
        fitted = fit_bench_tracks(mesh, grade, [line], shapely.box(-10, -10, 10, 10))
        np.testing.assert_array_equal(fitted.vertices[pins], vertices[pins])
        height = indexed_surface_elevations((fitted.vertices, fitted.triangles))
        heads = [
            height(np.c_[axis, np.full(len(axis), side * RAIL_HEAD_SPACING_M / 2)])
            for side in (-1, 1)
        ]
        self.assertLess(abs(heads[0][10] - heads[1][10]), TRAM_CROSSLEVEL_M)
        for head in heads:
            self.assertLessEqual(abs(np.diff(head, 2)).max(), GRADE_CHANGE_PER_M + 1e-7)

    def crossing(self, crossfall):
        axis = np.linspace(-24, 24, 49)
        prior, quads = lattice(axis, axis, lambda xy: xy @ [0.10, crossfall])
        line = shapely.LineString(((-7, 0), (7, 0)))
        carriageway = ((shapely.LineString(((0, -24), (0, 24))), 4.0, 0.14),)
        building = shapely.box(1, 5, 7, 8)
        fitted = fit_tram_grades(prior, quads, (line,), carriageway, (building,))
        border = (abs(prior[:, :2]) == 24).any(axis=1)
        protected = shapely.intersects_xy(building, *prior[:, :2].T)
        np.testing.assert_array_equal(fitted[:, :2], prior[:, :2])
        np.testing.assert_array_equal(
            fitted[border | protected], prior[border | protected]
        )
        return prior, fitted

    def slopes(self, vertices):
        x = np.linspace(-6, 6, 97)
        rails = x[:, None, None] * [1, 0] + np.array([[0, -1.435 / 2], [0, 1.435 / 2]])
        z = terrain_height(vertices, rails.reshape(-1, 2)).reshape(-1, 2)
        grade = abs(np.diff(z, axis=0) / np.diff(x)[:, None]).max()
        crosslevel = abs(z[:, 0] - z[:, 1]).max()
        road = terrain_height(vertices, np.column_stack((np.zeros_like(x), x)))
        road_grade = abs(np.diff(road) / np.diff(x)).max()
        return np.array((grade, crosslevel, road_grade))

    def test_fit_joins_track_and_street_while_pinning_tile_edges_and_buildings(self):
        _, fitted = self.crossing(0.10)
        self.assertTrue(np.all(self.slopes(fitted) <= [0.06001, 0.07501, 0.14001]))

    def test_fixed_contact_with_a_steep_road_allows_partial_improvement(self):
        prior, fitted = self.crossing(0.12)
        grade, crosslevel, road = self.slopes(fitted)
        old_grade, old_crosslevel, _ = self.slopes(prior)
        self.assertLess(grade, old_grade)
        self.assertLess(crosslevel, old_crosslevel)
        self.assertLessEqual(road, 0.14001)

    def test_ground_track_can_grade_under_a_higher_tram_between_tie_ins(self):
        axis = np.arange(-24, 25, dtype=float)
        prior, quads = lattice(axis, axis, lambda xy: xy @ [0.10, 0.10])
        ground = shapely.LineString([(-7, 0), (7, 0)])
        upper = shapely.LineString([(0, -21), (0, 21)])
        tags = {"class": "transit", "subclass": "tram", "layer": 1}
        fixed, cover = _tram_reservations([("transportation", upper, tags)], ())
        self.assertFalse(cover)
        fitted = fit_tram_grades(prior, quads, (ground,), (), fixed)
        self.assertTrue(np.all(self.slopes(fitted)[:2] <= [0.06001, 0.07501]))
        x, y = prior[:, :2].T
        ends = (x == 0) & (abs(y) == 20)
        np.testing.assert_array_equal(fitted[ends], prior[ends])
        for override in ({"layer": -1}, {"indoor": 1}, {"brunnel": "tunnel"}):
            with self.subTest(override=override):
                fixed, _ = _tram_reservations(
                    [("transportation", upper, tags | override)], ()
                )
                self.assertTrue(
                    any(shapely.intersects_xy(area, 0, 0) for area in fixed)
                )

    def test_tram_under_road_bridge_grades_between_fixed_landings(self):
        axis = np.arange(-24, 25, dtype=float)
        prior, quads = lattice(axis, axis, lambda xy: xy @ [0.10, 0.10])
        track = shapely.LineString([(-7, 0), (7, 0)])
        deck = shapely.MultiLineString([[(0, -21), (0, 21)], [(14, -4), (14, 4)]])
        features = [
            (
                "transportation",
                deck,
                {"class": "secondary", "brunnel": "bridge", "layer": 1},
            )
        ]
        fixed, cover = _tram_reservations(features, ())
        self.assertFalse(cover)
        fitted = fit_tram_grades(prior, quads, (track,), (), fixed)
        self.assertTrue(np.all(self.slopes(fitted)[:2] <= [0.06001, 0.07501]))
        x, y = prior[:, :2].T
        keep = ((abs(x) <= 3) & (abs(y) >= 15) & (abs(y) <= 21)) | (
            (abs(x - 14) <= 3) & (abs(y) <= 4)
        )
        np.testing.assert_array_equal(fitted[keep], prior[keep])

    def test_track_can_regrade_between_fixed_contacts_on_both_sides(self):
        axis = np.arange(-18, 19, dtype=float)
        prior, quads = lattice(
            axis, axis, lambda xy: ((xy[:, 0] == 0) & (xy[:, 1] == 0)) * 0.07
        )
        line = shapely.LineString(((-6, -0.33), (6, -0.33)))
        buildings = (shapely.box(-18, 1.35, 18, 18), shapely.box(-18, -18, 18, -1.35))
        fitted = fit_tram_grades(prior, quads, (line,), (), buildings)
        pinned = abs(prior[:, 1]) >= 1
        np.testing.assert_array_equal(fitted[pinned], prior[pinned])
        x = np.linspace(-5.5, 5.5, 111)
        before_grade = []
        after_grade = []
        for y in (-0.33 - 1.435 / 2, -0.33 + 1.435 / 2):
            queries = np.column_stack((x, np.full_like(x, y)))
            before = terrain_height(prior, queries)
            after = terrain_height(fitted, queries)
            before_grade.append(np.max(abs(np.diff(before) / np.diff(x))))
            after_grade.append(np.max(abs(np.diff(after) / np.diff(x))))
        self.assertGreater(max(before_grade), 0.06001)
        self.assertLessEqual(max(after_grade), 0.06001)

    def test_track_with_compatible_ground_keeps_the_original_surface(self):
        axis = np.arange(-4, 5, dtype=float)
        prior, quads = lattice(axis, axis, lambda xy: xy @ [0.03, 0.015])
        line = shapely.LineString(((-3, 0), (3, 0)))
        self.assertIs(fit_tram_grades(prior, quads, (line,), (), ()), prior)

    def test_outer_rail_head_at_a_bend_uses_its_own_running_direction(self):
        axis = np.arange(-24, 25, dtype=float)
        prior, quads = lattice(axis, axis, lambda xy: xy[:, 0] * 0.061)
        line = shapely.LineString(((-10, -2.7), (0, 0), (10, -2.7)))
        fitted = fit_tram_grades(prior, quads, (line,), (), ())
        head = line.offset_curve(RAIL_HEAD_SPACING_M / 2, join_style="round")
        stations = np.linspace(0, head.length, 2001)
        xy = shapely.get_coordinates(shapely.line_interpolate_point(head, stations))
        before = np.diff(terrain_height(prior, xy)) / np.diff(stations)
        after = np.diff(terrain_height(fitted, xy)) / np.diff(stations)
        self.assertGreater(np.abs(before).max(), TRAM_GRADE_LIMIT)
        self.assertLessEqual(np.abs(after).max(), TRAM_GRADE_LIMIT + 1e-7)

    def test_grade_can_run_out_beyond_the_first_local_fit(self):
        x = np.arange(-45, 46, dtype=float)
        y = np.arange(-10, 11, dtype=float)
        rise = 0.24
        baseline = TRAM_GRADE_LIMIT - rise / 45
        prior, quads = lattice(
            x, y, lambda xy: baseline * xy[:, 0] + rise * np.clip(xy[:, 0], -2, 2) / 4
        )
        tram = shapely.LineString(((-37, 0), (37, 0)))
        building = shapely.box(-4, 4, 4, 8)
        fitted = fit_tram_grades(prior, quads, (tram,), (), (building,))
        pinned = shapely.intersects_xy(building, *prior[:, :2].T)
        pinned |= np.abs(prior[:, 0]) == 45
        np.testing.assert_array_equal(fitted[pinned], prior[pinned])
        samples = np.linspace(-34, 34, 273)
        for side in (-1, 1):
            head = np.column_stack(
                (samples, np.full_like(samples, side * RAIL_HEAD_SPACING_M / 2))
            )
            grades = np.diff(terrain_height(fitted, head)) / np.diff(samples)
            self.assertLessEqual(np.abs(grades).max(), TRAM_GRADE_LIMIT + 1e-7)

    def test_internal_stair_between_concourses_is_not_a_surface_portal(self):
        def path(points, mode, **tags):
            return (
                "transportation",
                shapely.LineString(points),
                {"class": "path", "subclass": mode, **tags},
            )

        stair = path([(0, 0), (9, 0)], "steps", indoor=1, layer=-2, level=-2)
        upper = path([(-12, 0), (0, 0)], "corridor", brunnel="tunnel", layer=-2)
        lower = path([(9, 0), (9, 12)], "corridor", layer=-3)
        crossing = path([(4, -6), (4, 6)], "footway")
        approach = path([(0, -6), (0, 0)], "footway")
        connected = [stair, upper, lower, crossing]
        for paths in (connected, connected[::-1]):
            fixed, cover = _tram_reservations(paths, None)
            for x, y in ((-1, 0), (4, 0), (9, 1)):
                self.assertFalse(shapely.intersects_xy(shapely.union_all(fixed), x, y))
                self.assertTrue(shapely.intersects_xy(shapely.union_all(cover), x, y))
            for x, y in ((-11, 0), (9, 11)):
                self.assertTrue(shapely.intersects_xy(shapely.union_all(fixed), x, y))
        for paths in ([stair, upper], [*connected, approach]):
            fixed, _ = _tram_reservations(paths, None)
            self.assertTrue(shapely.intersects_xy(shapely.union_all(fixed), 0, 0))

    def test_walkway_under_track_preserves_cover_and_access(self):
        passage = shapely.MultiLineString([[(-15, 0), (15, 0)], [(0, 8), (0, 10)]])
        tags = {"class": "path", "layer": -1, "brunnel": "tunnel"}
        for mode in ("footway", "corridor", "steps", "platform"):
            with self.subTest(mode=mode):
                feature = ("transportation", passage, tags | {"subclass": mode})
                fixed, cover = _tram_reservations([feature], None)
                pinned = shapely.union_all(fixed)
                for x, y in ((-15, 0), (15, 0), (0, 9)):
                    self.assertTrue(shapely.intersects_xy(pinned, x, y))
                if mode in {"footway", "corridor"}:
                    self.assertFalse(shapely.intersects_xy(pinned, 0, 0))
                    self.assertTrue(
                        shapely.intersects_xy(shapely.union_all(cover), 0, 0)
                    )
                else:
                    self.assertTrue(shapely.intersects_xy(pinned, 0, 0))

    def test_tram_grading_preserves_cover_between_tunnel_portals(self):
        axis = np.arange(-24, 25, dtype=float)
        prior, quads = lattice(axis, axis, lambda xy: xy @ [0.08, 0.015])
        tram = shapely.LineString(((-7, 0), (7, 0)))
        cover = shapely.box(-18, 0.24, 18, 0.28)
        portals = (shapely.box(-18, -1, -13, 1), shapely.box(13, -1, 18, 1))
        fitted = fit_tram_grades(
            prior, quads, (tram,), (), portals, tunnel_cover=(cover,)
        )
        pinned = shapely.intersects_xy(shapely.union_all(portals), *prior[:, :2].T)
        np.testing.assert_array_equal(fitted[pinned], prior[pinned])
        x = np.linspace(-18, 18, 289)
        probes = np.column_stack((x, np.full_like(x, 0.26)))
        lift = terrain_height(fitted, probes) - terrain_height(prior, probes)
        self.assertGreaterEqual(lift.min(), -1e-10)
        self.assertGreater(lift.max(), 0)
        x = np.linspace(-7, 7, 141)
        for y in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
            z = terrain_height(fitted, np.column_stack((x, np.full_like(x, y))))
            self.assertLessEqual(np.max(abs(np.diff(z) / np.diff(x))), 0.06001)
