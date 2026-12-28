import json
import unittest
from functools import partial
from itertools import pairwise, product
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.escalators import (
    DEFAULT_ESCALATOR_PROFILE,
    draw_escalator,
)
from outshine.architecture.buildings.indoor_route import (
    draw_indoor_route,
    fit_indoor_route,
)
from outshine.architecture.buildings.indoor_stairs import (
    plan_indoor_escalators,
    plan_indoor_stairs,
)
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.architecture.transport.bridges import WaterCrossing, slab
from outshine.architecture.transport.cycleway_approaches import covered_stairway
from outshine.architecture.transport.guard_walls import site_wall_probes
from outshine.architecture.transport.stair_branches import receiving_aprons
from outshine.architecture.transport.stair_guards import (
    draw_enclosed_stair_handrail,
    draw_stair_guards,
)
from outshine.architecture.transport.stair_hall_landings import (
    share_hall_landings,
    shared_landing_level,
    with_landing_level,
)
from outshine.architecture.transport.stairs import (
    _bounded_counts,
    draw_suspended_stair,
    fit_counted_stairway,
    fit_stairway,
    fit_stairway_with_rest,
    local_stairways,
    riser_layout,
)
from outshine.architecture.transport.underdeck_paths import (
    join_underdeck_stairs,
    plan_underdeck_path,
)
from outshine.architecture.transport.walk_wall_guards import (
    draw_retained_walk_guards,
    stair_walk_edges,
)
from outshine.architecture.transport.water_span import WaterSpan
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.geodesy import local_metric
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.lattice import terrain_grid
from outshine.world.ground_contacts import fit_ground_contacts
from outshine.world.mesh import assemble
from outshine.world.road_terrain import metres_at
from outshine.world.view import support_height
from shapely.geometry import LineString, box


def chicago_indoor_fixture():
    path = (
        Path(__file__).parents[1] / "fixtures/infrastructure/chicago-union-levels.json"
    )
    fixture = json.loads(path.read_text())
    nodes = {row["id"]: (row["lon"], row["lat"]) for row in fixture["nodes"]}
    return fixture, nodes


class StairwayTest(unittest.TestCase):
    def test_mapped_flight_divides_long_runs_and_keeps_resting_turns(self):
        for line, height, expected in (
            (LineString([(0, 0), (20, 0)]), [0, 4.8], [15, 15]),
            (LineString([(20, 0), (0, 0)]), [4.8, 0], [15, 15]),
            (LineString([(0, 0), (10, 0), (10, 10)]), [0, 1.6, 4], [10, 15]),
            # Even the shortest allowed treads leave no space for a rest.
            (LineString([(0, 0), (5, 0)]), [0, 3.5], [18]),
        ):
            with self.subTest(height=height):
                feature = (
                    "transportation",
                    line,
                    {"class": "path", "subclass": "steps", "surface": "paved"},
                )
                (stair,), _ = local_stairways(
                    [feature, feature],
                    box(-5, -5, 25, 25),
                    shapely.Polygon(),
                    lambda _, levels=height: np.array(levels),
                    carried=set(),
                    rail_space=shapely.Polygon(),
                )
                self.assertEqual(
                    [port.elevation for port in stair.ports], [height[0], height[-1]]
                )
                cuts = np.flatnonzero(np.diff(stair.heights)) + 1
                positions = stair.sections[cuts].mean(axis=1)
                stations = shapely.line_locate_point(line, shapely.points(positions))
                rests = np.flatnonzero(np.diff(stations) >= 1.5) + 1
                self.assertEqual(np.diff(np.r_[0, rests, len(cuts)]).tolist(), expected)

    def test_crossing_walk_keeps_a_short_terminal_turn_level(self):
        steps = LineString([(0, 0), (1.4, 0), (1.4, 8)])
        crossing = (
            "transportation",
            LineString([(-0.5, -5), (-0.5, 5)]),
            {"class": "path", "subclass": "footway"},
        )
        for line in (steps, steps.reverse()):
            feature = ("transportation", line, {"class": "path", "subclass": "steps"})
            (stair,), _ = local_stairways(
                [feature, crossing],
                box(-6, -6, 10, 10),
                shapely.Polygon(),
                lambda xy: np.where(xy[:, 0] == 0, 1.6, 1.15 - xy[:, 1] * 1.15 / 8),
                carried=set(),
                rail_space=shapely.Polygon(),
            )
            cuts = np.flatnonzero(np.diff(stair.heights)) + 1
            self.assertEqual(len(cuts), 10)
            self.assertTrue(np.all(stair.sections[cuts, :, 1] > 0.9))
            self.assertEqual(sorted(p.elevation for p in stair.ports), [0, 1.6])

    def test_adjacent_ground_flights_keep_the_widest_centred_treads(self):
        def fit(gap, widths, reverse=False):
            features = []
            for x, width in zip((0, gap), widths, strict=True):
                tags = {"class": "path", "subclass": "steps"}
                if width:
                    tags["width"] = width
                features.append(("transportation", LineString([(x, 0), (x, 9)]), tags))
            return local_stairways(
                features[::-1] if reverse else features,
                box(-5, -5, 15, 15),
                shapely.Polygon(),
                lambda xy: xy[:, 1] / 6,
                carried=set(),
                rail_space=shapely.Polygon(),
            )

        for reverse in (True, False):
            stairs, displaced = fit(1.3572, (None, None), reverse)
            self.assertEqual(len(displaced), 2)
            first, second = stairs
            self.assertAlmostEqual(first.footprint.distance(second.footprint), 0.0002)
            reference = fit(2, (None, None))[0][0]
            for stair in stairs:
                np.testing.assert_allclose(stair.heights, reference.heights)
                np.testing.assert_allclose(
                    stair.sections.mean(axis=1)[:, 1],
                    reference.sections.mean(axis=1)[:, 1],
                )
                for port in stair.ports:
                    self.assertAlmostEqual(LineString(port.edge).length, 1.357)
                    np.testing.assert_allclose(port.edge.mean(axis=0), port.point)
        for widths in ((1.8, None), (None, 1.8)):
            stairs, displaced = fit(1.55, widths)
            self.assertEqual(len(displaced), 1)
            self.assertEqual(
                sorted(round(LineString(s.ports[0].edge).length, 3) for s in stairs),
                [1.299, 1.8],
            )
        for gap, widths in ((1.1, (None, None)), (1.5, (1.8, 1.8)), (1.4, (None, 1.8))):
            stairs, displaced = fit(gap, widths)
            self.assertEqual(len(stairs), 1)
            self.assertFalse(displaced)
            self.assertAlmostEqual(LineString(stairs[0].ports[0].edge).length, 1.8)

    def test_hall_toe_minimax_with_bounded_risers(self):
        def run(toe, top):
            return SimpleNamespace(heights=np.linspace(toe, top, 11))

        # The midpoint is below the second flight's lowest feasible toe.
        self.assertAlmostEqual(shared_landing_level([run(0, 1.5), run(0.6, 2.5)]), 0.5)
        self.assertIsNone(shared_landing_level([run(0, 1.5), run(1, 2.7)]))

    def test_upper_hall_respects_exit_grade_and_both_locked_toes(self):
        stairs = [
            fit_counted_stairway(LineString([(0, 0), (0, 6)]), 1.4, (0, 1.4), 10),
            fit_counted_stairway(LineString([(2, 6), (2, 0)]), 1.4, (1.8, 0), 10),
        ]
        self.assertAlmostEqual(shared_landing_level(stairs, upper=True), 1.6)
        level = shared_landing_level(stairs, upper=True, bounds=(1.7, 2.1))
        self.assertEqual(level, 1.7)
        for stair, head, toe in zip(stairs, (-1, 0), (0, -1), strict=True):
            fitted = with_landing_level(stair, head, level)
            self.assertIs(fitted.ports[toe], stair.ports[toe])
            self.assertEqual(fitted.ports[head].elevation, level)
            self.assertEqual(fitted.heights[head], level)
            np.testing.assert_allclose(abs(np.diff(fitted.heights)), 0.17)
            self.assertIs(fitted.treads, stair.treads)
        self.assertIsNone(shared_landing_level(stairs, upper=True, bounds=(2.1, 2.4)))

    def test_shared_hall_landing_keeps_upper_contacts_and_free_width(self):
        axes = [LineString([(x, 0), (x, 10)]) for x in (0, 1.3572)]
        features = [
            ("transportation", line, {"class": "path", "subclass": "steps"})
            for line in axes
        ]
        hall = SimpleNamespace(ground_branches=axes, corridor=box(-1, -1, 3, 5))
        empty = shapely.Polygon()
        original, _ = local_stairways(
            features,
            box(-5, -5, 15, 15),
            empty,
            lambda xy: xy[:, 1] * 0.16 + 0.2 * (xy[:, 0] > 1),
            carried=set(),
            rail_space=empty,
        )
        for initial in (original, original[::-1]):
            fitted = initial.copy()
            share_hall_landings(fitted, [hall], features, empty)
            for old, new in zip(initial, fitted, strict=True):
                self.assertAlmostEqual(new.heights[0], 0.1)
                self.assertEqual(new.heights[-1], old.heights[-1])
                np.testing.assert_array_equal(new.sections, old.sections)
                np.testing.assert_allclose(
                    np.diff(new.heights), np.diff(new.heights)[0]
                )
            a, b = fitted
            self.assertGreater(a.footprint.intersection(b.footprint).length, 0.8)
            self.assertEqual(a.footprint.intersection(b.footprint).area, 0)
        walk = (
            "transportation",
            LineString([(0, 0), (0, -4)]),
            {"class": "path", "subclass": "footway"},
        )
        for reserved, paths in ((empty, [*features, walk]), (hall.corridor, features)):
            fitted = original.copy()
            share_hall_landings(fitted, [hall], paths, reserved)
            self.assertEqual(fitted, original)

    def test_recovering_one_stair_cannot_displace_the_next_pair(self):
        features = [
            (
                "transportation",
                LineString([(x, 0), (x, length)]),
                {"class": "path", "subclass": "steps"},
            )
            for x, length in ((0, 10), (1.4, 9), (2.8, 8))
        ]
        stairs, displaced = local_stairways(
            features,
            box(-5, -5, 15, 15),
            shapely.Polygon(),
            lambda xy: xy[:, 1] / 6,
            carried=set(),
            rail_space=shapely.Polygon(),
        )
        self.assertFalse(displaced)
        self.assertEqual([s.ports[0].point for s in stairs], [(0, 0), (2.8, 0)])

    def test_switchback_reserves_a_level_turn_and_clear_pedestrian_strip(self):
        def fit(points, **tags):
            axis = LineString(points)
            feature = (
                "transportation",
                axis,
                {"class": "path", "subclass": "steps", **tags},
            )
            stairs, displaced = local_stairways(
                [feature],
                box(-10, -10, 12, 12),
                shapely.Polygon(),
                lambda xy: xy[:, 1],
                carried=set(),
                rail_space=shapely.Polygon(),
            )
            return axis, stairs, displaced

        points = [(0, 0), (6, 0), (2, 3)]
        for direction in (points, points[::-1]):
            axis, (stair,), displaced = fit(direction)
            self.assertIn(shapely.normalize(axis), displaced)
            self.assertAlmostEqual(shapely.LineString(stair.ports[0].edge).length, 1.20)
            self.assertAlmostEqual(stair.footprint.area, 1.20 * axis.length, places=5)
            self.assertAlmostEqual(
                stair.footprint.area, shapely.area(stair.treads).sum()
            )
            turn = shapely.Point(6, 0)
            at_turn = shapely.covers(stair.treads, turn)
            self.assertEqual(at_turn.sum(), 2)
            self.assertEqual(np.ptp(stair.heights[at_turn]), 0.0)
            mesh = MeshBuffers()
            draw_stair_guards(
                mesh,
                [stair],
                [],
                ground_stairs=[stair],
                wall_ground=SimpleNamespace(heights=lambda xy: np.full(len(xy), -1.0)),
            )
            vertices, faces = mesh["painted iron"]
            triangles = shapely.polygons(np.asarray(vertices)[faces, :2])
            self.assertFalse(shapely.intersects(triangles, axis.buffer(0.40)).any())

        # An explicit width is retained even on a tight bend.
        _, (mapped,), displaced = fit(points, width="1.6 m")
        self.assertAlmostEqual(shapely.LineString(mapped.ports[0].edge).length, 1.60)
        self.assertFalse(displaced)
        # Never replace a path when its turn would fold across the incoming leg.
        _, rejected, displaced = fit([(0, 0), (6, 0), (0, 0.5)])
        self.assertFalse(rejected)
        self.assertFalse(displaced)

    def test_symmetric_rest_positions_keep_the_same_flight_allocation(self):
        for rise in (7.206536, 7.206537, 7.206538):
            run = rise / 0.16 * 0.31 + 3
            stair = fit_stairway_with_rest(
                LineString([(0, 0), (run, 0)]),
                2,
                0,
                rise,
                "sidewalk",
                rest_depth=1.5,
                max_risers=16,
            )
            self.assertIsNotNone(stair)
            rises = np.flatnonzero(np.diff(stair.heights))
            rests = np.flatnonzero(np.diff(rises) > 1) + 1
            flights = np.diff(np.r_[0, rests, len(rises)])
            np.testing.assert_array_equal(flights, [16, 13, 15])

    def test_flight_limit_rebalances_an_otherwise_rejected_stair(self):
        state, levels, depth = riser_layout(
            np.array([0, 4.2, 4.2, 4.8]),
            np.array([8, 1.5, 6]),
            None,
            rest=np.array([False, True, False]),
            max_risers=18,
        )
        np.testing.assert_array_equal(state, [0, 18, 18, 30])
        self.assertAlmostEqual(levels[-1], 4.8)
        self.assertAlmostEqual(depth, 0.31)

    def test_bounded_counts_match_exhaustive_segment_allocations(self):
        rest = np.array([False, False, True, False])
        for direction, count, limit, first, second, last, ceiling in product(
            (1, -1), range(1, 6), (1, 2), range(3), range(3), range(3), (None, 0.4)
        ):
            levels = np.linspace(0, 1, count + 1)[::direction]
            heights = np.array([0, 0.15, 0.7, 0.7, 1])[::direction]
            ceilings = None if ceiling is None else [1, 1, ceiling, 1]
            got = _bounded_counts(
                heights, [first, second, 0, last], levels, ceilings, rest, limit
            )
            valid = []
            for a, b in product(range(first + 1), range(second + 1)):
                if a + b > limit or not 0 <= count - a - b <= min(last, limit):
                    continue
                z = levels[[0, a, a + b, a + b, count]]
                if ceiling is None or z[2] <= ceiling:
                    valid.append(np.sum((z - heights) ** 2))
            if not valid:
                self.assertIsNone(got)
            else:
                self.assertIsNotNone(got)
                self.assertEqual((got[0], got[-1]), (0, count))
                delta = np.diff(got)
                self.assertTrue(np.all(delta >= 0))
                self.assertTrue(np.all(delta <= [first, second, 0, last]))
                self.assertLessEqual(max(got[2], delta[-1]), limit)
                if ceiling is not None:
                    self.assertLessEqual(levels[got[2]], ceiling)
                self.assertAlmostEqual(np.sum((levels[got] - heights) ** 2), min(valid))

    def test_high_stair_has_two_landings_and_bounded_flights(self):
        axis = LineString([(0, 0), (19, 0)])
        stair = fit_stairway_with_rest(
            axis, 1.8, 0.4, 8.7, "sidewalk", rest_depth=1.5, max_risers=17
        )
        self.assertIsNotNone(stair)
        levels = np.unique(stair.heights)
        self.assertGreater(len(levels) - 1, 34)
        self.assertLessEqual(np.diff(levels).max(), 0.20 + 1e-8)
        for station in (19 / 3, 38 / 3):
            points = np.c_[np.linspace(station - 0.7, station + 0.7, 9), np.zeros(9)]
            probe, owners = shapely.STRtree(stair.treads).query(
                shapely.points(points), "intersects"
            )
            self.assertEqual(len(np.unique(probe)), 9)
            self.assertEqual(len(np.unique(stair.heights[owners])), 1)
        self.assertAlmostEqual(stair.ports[0].elevation, 0.4)
        self.assertAlmostEqual(stair.ports[-1].elevation, 8.7)

    def test_guard_opening_depends_only_on_adjoining_landings(self):
        stair = fit_counted_stairway(LineString([(0, 0), (8, 0)]), 1.8, (0, 1.6), 10)

        def iron(areas, attached=()):
            mesh = MeshBuffers()
            draw_stair_guards(
                mesh,
                [stair],
                [SimpleNamespace(footprint=area) for area in areas],
                attached,
                ground_stairs=[stair],
                wall_ground=SimpleNamespace(heights=lambda xy: np.zeros(len(xy))),
            )
            return np.asarray(mesh["painted iron"][0])

        opening = box(3, 0.9, 5, 2.4)
        rail = iron([opening])
        full = iron([])
        self.assertFalse(np.any((rail[:, 1] > 0) & (abs(rail[:, 0] - 4) < 0.9)))
        self.assertTrue(np.any((full[:, 1] > 0) & (abs(full[:, 0] - 4) < 0.9)))
        remote = [box(i, 25, i + 1, 26) for i in range(24)]
        np.testing.assert_array_equal(
            rail, iron([*remote, opening], [LineString([(2, 20), (8, 20)])])
        )

    def test_stair_edge_guard_ends_at_solid_walls_and_returns_in_open_bays(self):
        stair = fit_counted_stairway(LineString([(0, 0), (8, 0)]), 1.8, (0, 1.6), 10)

        def rail(runs, *, y=0.94, low=-1, high=3, material="retaining wall"):
            mesh = MeshBuffers()
            for a, b in runs:
                mesh.add(
                    material,
                    [(a, y, low), (b, y, low), (b, y, high), (a, y, high)],
                    [(0, 1, 2), (0, 2, 3)],
                )
            draw_stair_guards(mesh, [stair], [])
            return np.asarray(mesh["painted iron"][0])

        clear = rail([])
        wall = [(0, 8)]
        for finish in ("wall", "retaining wall", "sidewalk"):
            guarded = rail(wall, material=finish)
            np.testing.assert_array_equal(guarded, clear[clear[:, 1] < 0])
        partial = rail([(0, 3), (5, 8)])
        bay = partial[partial[:, 1] > 0, 0]
        self.assertGreater(len(bay), 0)
        self.assertLessEqual(bay.min(), 3.1)
        self.assertGreaterEqual(bay.max(), 4.9)
        self.assertGreater(bay.min(), 2.6)
        self.assertLess(bay.max(), 5.4)
        for control in (rail(wall, y=1.5), rail(wall, high=0.4), rail(wall, low=2.4)):
            np.testing.assert_array_equal(control, clear)

    def test_enclosed_shaft_has_grip_and_lamp_posts_without_guard_infill(self):
        mesh, seats = MeshBuffers(), []
        edge = np.array([[0., 0.], [2., 0.], [4., 0.]])
        draw_enclosed_stair_handrail(
            mesh, edge, np.tile([0., 1.], (3, 1)), edge[:, 0] / 2,
            inset=0.12, post_spacing=0.95, post_seats=seats,
        )
        vertices = np.asarray(mesh["painted iron"][0])
        above = vertices[:, 2] - vertices[:, 0] / 2
        self.assertFalse(((above > 0.1) & (above < 0.85)).any())
        self.assertLess(vertices[:, 0].min(), 0.2)
        self.assertGreater(vertices[:, 0].max(), 3.8)
        posts = np.array([seat for seat, _ in seats])
        self.assertLessEqual(np.diff(posts[:, 0]).max(), 0.95)
        np.testing.assert_allclose(posts[:, 2], posts[:, 0] / 2)

    def test_ground_stairs_separate_the_handrail_from_exposed_bays(self):
        def rail(count, ground):
            stair = fit_counted_stairway(
                LineString([(0, 0), (8, 0)]), 1.8, (0, 0.16 * count), count
            )
            mesh = MeshBuffers()
            draw_stair_guards(
                mesh,
                [stair],
                [],
                ground_stairs=[stair],
                wall_ground=SimpleNamespace(heights=ground),
            )
            self.assertNotIn("stair limestone", mesh)
            return np.array(mesh.get("painted iron", ([], []))[0])

        def bank(points):
            return np.where(points[:, 0] < 4, 0.0, 0.32)

        self.assertFalse(rail(2, bank).size)
        # A short stair can still have a drop on one side.
        short = rail(2, lambda xy: np.where(xy[:, 1] > 0, -1.0, bank(xy)))
        self.assertGreater(short[:, 1].min(), 0)
        level = rail(5, lambda xy: 0.10 * xy[:, 0])
        # Four 270 mm goings and a grip extension at either end. The
        # remainder of both level approaches stays clear for transverse paths.
        self.assertAlmostEqual(level[:, 0].min(), 3.46 - 0.30, delta=0.01)
        self.assertAlmostEqual(level[:, 0].max(), 4.54 + 0.30, delta=0.01)
        self.assertLess(level[:, 1].min(), 0)
        self.assertGreater(level[:, 1].max(), 0)
        # The cliff only affects the second half of one edge. The handrail
        # stays continuous on both sides, with infill in the exposed bays.
        mixed = rail(
            5,
            lambda xy: np.where((xy[:, 0] > 5) & (xy[:, 1] > 0), -2.0, 0.10 * xy[:, 0]),
        )
        self.assertEqual((mixed[:, 1] < 0).sum(), (level[:, 1] < 0).sum())
        self.assertGreater((mixed[:, 1] > 0).sum(), (level[:, 1] > 0).sum())
        self.assertGreater(mixed[mixed[:, 1] > 0, 0].max(), 7.8)
        self.assertLess(mixed[mixed[:, 1] < 0, 0].max(), 5)
        self.assertGreater(mixed[:, 0].min(), 3)
        missing = rail(5, lambda xy: np.full(len(xy), -np.inf))
        self.assertGreater(len(missing), len(mixed))

    def test_stone_guards_leave_oblique_portal_thresholds_open(self):
        for length, width, rise, steps, going in (
            (8, 1.8, 1.8, 10, 0.27),
            (1, 1.5, 0.76, 4, 0.32),
        ):
            axis = LineString([(0, 0), (length, 0)])
            stair = fit_counted_stairway(
                axis, width, (0, rise), steps, minimum_going=going
            )
            mesh = MeshBuffers()
            draw_stair_guards(mesh, [stair], [])
            for material in ("stair limestone", "painted iron"):
                vertices = np.asarray(mesh[material][0])
                for sign in (-1, 1):
                    side = vertices[sign * vertices[:, 1] > 0]
                    self.assertGreater(np.ptp(side[:, 0]), length - 0.5)
                    station = side[:, 0] - 0.04 * side[:, 1]
                    self.assertGreater(station.min(), 0)
                    self.assertLess(station.max(), length)

    def test_upper_walk_guard_follows_only_its_shared_stair_edge(self):
        points = np.array([[0, 0, 2.0], [3, 0, 2.3], [3, 2, 2.3], [0, 2, 2.0]])
        walks = [(points, np.array([[0, 1, 2], [2, 3, 0]]))]
        edge = points[[1, 0]][None]
        other_level = edge + [0, 0, 4]
        mesh = MeshBuffers()
        site = stair_walk_edges([(edge, 1), (other_level, 5)], walks)
        draw_retained_walk_guards(mesh, site, site_wall_probes(mesh, (site,)))
        metal = np.asarray(mesh["bridge metal"][0])
        self.assertLessEqual(metal[:, 1].max(), 1e-6)
        self.assertAlmostEqual(metal[:, 0].min(), 0)
        self.assertAlmostEqual(metal[:, 0].max(), 3)
        self.assertAlmostEqual((metal[:, 2] - 0.1 * metal[:, 0]).max(), 3.05)

        self.assertIsNone(stair_walk_edges([(edge, 1.9), (other_level, 5)], walks))

        def guarded(start, end, top):
            result = MeshBuffers()
            result.add(
                "wall",
                [
                    (start, -0.1, 1),
                    (end, -0.1, 1),
                    (end, -0.1, top),
                    (start, -0.1, top),
                ],
                [(0, 1, 2), (0, 2, 3)],
            )
            draw_retained_walk_guards(result, site, site_wall_probes(result, (site,)))
            return result

        self.assertNotIn("bridge metal", guarded(0, 3, 4))
        np.testing.assert_array_equal(guarded(0, 3, 2.4)["bridge metal"][0], metal)
        exposed = np.asarray(guarded(1, 2, 4)["bridge metal"][0])
        self.assertTrue(np.all(abs(exposed[:, 0] - 1.5) >= 0.49))
        self.assertAlmostEqual(exposed[:, 0].min(), 0)
        self.assertAlmostEqual(exposed[:, 0].max(), 3)
        self.assertAlmostEqual((exposed[:, 2] - 0.1 * exposed[:, 0]).max(), 3.05)

    def test_stair_guards_keep_an_adjacent_walking_corridor_clear(self):
        axis = LineString([(0, 0), (8, 0)])
        stair = fit_counted_stairway(axis, 1.8, (0.0, 1.8), 10)
        triangles = np.array([[0, 1, 2], [0, 2, 3]])

        def guards(footprint, bed):
            xy = np.asarray(footprint.exterior.coords)[:4]
            surface = Mesh(np.c_[xy, np.full(len(xy), bed)], triangles)
            walk = SimpleNamespace(
                footprint=footprint, surface=SimpleNamespace(mesh=surface)
            )
            mesh = MeshBuffers()
            draw_stair_guards(mesh, [stair], [], keep_clear=(walk,), headroom=2.6)
            clearance = ClearanceCut(surface.vertices[triangles], 2.6)
            self.assertFalse(
                any(clearance.intersects_surface(*parts) for parts in mesh.values())
            )
            return mesh

        side = box(-1, 0.76, 9, 2.56)
        close, above = guards(side, 0.4), guards(side, 4.0)
        self.assertIn("stair limestone", above)
        self.assertNotIn("stair limestone", close)
        self.assertIn("stair limestone", guards(box(-1, 0.59, 0.11, 2.56), 0.4))
        vertices = np.asarray(close["painted iron"][0])
        for sign in (-1, 1):
            corridor = box(-1, sign * 0.60, 9, sign * 2.4)
            tight = guards(corridor, 0.4)
            y = sign * np.asarray(tight["painted iron"][0])[:, 1]
            self.assertGreaterEqual(y[y > 0].min(), 0.40)
            self.assertLess(y[y > 0].max(), 0.60)
            baseline = sign * vertices[:, 1]
            np.testing.assert_array_equal(y[y < 0], baseline[baseline < 0])
            rail = vertices[sign * vertices[:, 1] > 0]
            self.assertGreater(np.ptp(rail[:, 0]), 7.5)
            self.assertGreater(np.ptp(rail[:, 2]), 1.0)

    def test_narrow_stair_beside_walk_preserves_the_central_passage(self):
        stair = fit_counted_stairway(LineString([(0, 0), (8, 0)]), 1.2, (0, 1.8), 10)
        area = box(-1, 0.51, 9, 2.4)
        xy = np.asarray(area.exterior.coords)[:4]
        floor = Mesh(np.c_[xy, np.zeros(4)], np.array([[0, 1, 2], [0, 2, 3]]))
        walk = SimpleNamespace(footprint=area, surface=SimpleNamespace(mesh=floor))
        mesh = MeshBuffers()
        draw_stair_guards(mesh, [stair], [], keep_clear=(walk,))
        y = np.asarray(mesh["painted iron"][0])[:, 1]
        self.assertLess(y.max(), 0.51)
        self.assertGreaterEqual(y[y > 0].min() - y[y < 0].max(), 0.8 - 1e-9)

    def test_counted_stair_fits_the_goings_between_risers_at_the_exact_limit(self):
        length = 6 * 0.28
        axis = LineString([(0, 0), (length, 0)])
        flight = fit_counted_stairway(axis, 1.8, (0.0, 1.12), 7, minimum_going=0.28)
        self.assertIsNotNone(flight)
        self.assertEqual(tuple(port.elevation for port in flight.ports), (0.0, 1.12))
        np.testing.assert_allclose(np.diff(flight.sections[:, 0, 0]), 0.28)
        for reversed_flight in (
            flight,
            fit_counted_stairway(
                shapely.reverse(axis), 1.8, (1.12, 0.0), 7, minimum_going=0.28
            ),
        ):
            mesh = MeshBuffers()
            draw_suspended_stair(mesh, reversed_flight, 0.25)
            points, faces = mesh["sidewalk"]
            visible = np.asarray(points)[faces]
            risers = visible[np.ptp(visible[:, :, 2], axis=1) > 1e-6]
            self.assertEqual(len(risers), 14)
            np.testing.assert_allclose(np.ptp(risers[:, :, 2], axis=1), 0.16)
        short = LineString([(0, 0), (length - 0.01, 0)])
        self.assertIsNone(
            fit_counted_stairway(short, 1.8, (0.0, 1.12), 7, minimum_going=0.28)
        )

    def test_pinned_indoor_stair_connects_only_levelled_osm_landings(self):
        fixture, nodes = chicago_indoor_fixture()
        source = fixture["observed_stair_joins"][0]
        upper, lower = source["nodes"]
        origin = nodes[lower]
        project = partial(local_metric, origin=origin, metres=metres_at(origin[1]))
        levels = {(lower, -2): 0.0, (upper, -1): 1.12}
        fit = partial(
            plan_indoor_stairs,
            nodes,
            fixture["ways"],
            project=project,
            width=1.8,
            minimum_going=0.2794,
            riser_range=(0.1016, 0.1778),
        )
        flights = fit(levels)
        self.assertEqual(set(flights), {source["ways"][1]})
        flight = flights[source["ways"][1]]
        np.testing.assert_allclose(np.diff(flight.heights), 0.16)
        points = project(*np.asarray([nodes[lower], nodes[upper]]).T)
        np.testing.assert_allclose([port.point for port in flight.ports], points)
        self.assertFalse(fit({(lower, -2): 0.0, (upper, 0): 1.12}))
        self.assertFalse(fit({(lower, -2): 0.0, (upper, -1): 2.4}))

    def test_pinned_escalator_fits_the_mapped_route_with_fixed_landing_heights(self):
        fixture, nodes = chicago_indoor_fixture()
        route = fixture["track_to_surface"]
        ways = {w["id"]: w for w in fixture["ways"]}
        chain = route["ways"]
        for a, b, joint in zip(chain[:-1], chain[1:], route["nodes"], strict=True):
            self.assertIn(joint, ways[a]["nodes"])
            self.assertIn(joint, ways[b]["nodes"])
        escalator = route["escalator"]
        lower, upper = ways[escalator]["nodes"]
        origin = nodes[lower]
        project = partial(local_metric, origin=origin, metres=metres_at(origin[1]))
        fit = partial(
            plan_indoor_escalators, nodes, ways.values(), project=project, width=1.0
        )
        landings = {(lower, -2): -4.352, (upper, 0): 1.648}
        flights = fit(landings)
        self.assertEqual(set(flights), {escalator})
        product = flights[escalator]
        self.assertEqual(
            (product.start, product.end, product.conveying),
            ((lower, -2), (upper, 0), "forward"),
        )
        flight = product.flight
        np.testing.assert_allclose(
            [port.elevation for port in flight.ports], [-4.352, 1.648]
        )
        profile = DEFAULT_ESCALATOR_PROFILE
        stations = flight.sections.mean(axis=1)
        treads = np.linalg.norm(np.diff(stations, axis=0), axis=1)
        self.assertTrue(np.all(treads[[0, -1]] >= profile.minimum_flat_run - 1e-6))
        self.assertAlmostEqual(treads.sum(), 15.495, places=3)
        rise = profile.maximum_rise(treads.sum())
        self.assertAlmostEqual(rise, 6.30768, places=4)
        self.assertTrue(np.all(np.diff(flight.heights) > 0))
        self.assertLess(np.diff(flight.heights).max(), 0.2)
        mesh = MeshBuffers()
        draw_escalator(mesh, flight)
        self.assertTrue(mesh["painted iron"][1])
        self.assertFalse(fit({(lower, -2): 1.648 - rise - 0.01, (upper, 0): 1.648}))
        self.assertFalse(fit({(lower, -2): -4.352, (upper, -1): 1.648}))

    def test_chicago_route_joins_the_corridors_to_the_directed_escalator(self):
        fixture, nodes = chicago_indoor_fixture()
        source = fixture["track_to_surface"]
        ways = {w["id"]: w for w in fixture["ways"]}
        lower, upper = ways[source["escalator"]]["nodes"]
        origin = nodes[source["street_door"]["id"]]
        project = partial(local_metric, origin=origin, metres=metres_at(origin[1]))
        [transfer] = plan_indoor_escalators(
            nodes,
            ways.values(),
            {(lower, -2): -4.352, (upper, 0): 1.648},
            project,
            width=1.0,
        ).values()
        joints = [source["track_door"]["id"], *source["nodes"]]
        itinerary = [
            (ways[key], a, b)
            for key, (a, b) in zip(source["ways"][:-1], pairwise(joints), strict=True)
        ]
        route = fit_indoor_route(nodes, itinerary, transfer, project)
        self.assertIsNotNone(route)
        for corridor, edge, height in (
            (route.approach, route.shaft[0], -4.352),
            (route.exit, route.shaft[-1], 1.648),
        ):
            mouth = LineString(edge)
            self.assertTrue(any(mouth.equals(port) for port in corridor.ports))
            self.assertAlmostEqual(
                corridor.footprint.boundary.intersection(mouth).length, mouth.length
            )
            self.assertEqual(corridor.height, height)
        world = MeshBuffers()
        draw_indoor_route(world, route)
        for corridor in (route.approach, route.exit):
            path = corridor.path
            for s in np.linspace(0, path.length, 51):
                (point,) = path.interpolate(s).coords
                self.assertAlmostEqual(
                    support_height(world["paving"], point).max(), corridor.height
                )
        reverse = [(way, b, a) for way, a, b in reversed(itinerary)]
        self.assertIsNone(fit_indoor_route(nodes, reverse, transfer, project))

    def test_assemble_reconciles_indoor_floor_and_public_threshold(self):
        fixture, nodes = chicago_indoor_fixture()
        route = fixture["track_to_surface"]
        step = next(w for w in fixture["ways"] if w["id"] == route["escalator"])
        lower, upper = step["nodes"]
        door = route["street_door"]["id"]
        origin = nodes[door]
        project = partial(local_metric, origin=origin, metres=metres_at(origin[1]))
        record = {
            "nodes": fixture["nodes"],
            "ways": fixture["ways"],
            "surface_way": route["ways"][-1],
            "escalator": step["id"],
            "landings": [(lower, -2), (upper, 0)],
            "rise_m": 6.0,
            "platform": fixture["platform"],
            "itinerary": [
                (w, a, b)
                for w, (a, b) in zip(
                    route["ways"][:-1],
                    pairwise([route["track_door"]["id"], *route["nodes"]]),
                    strict=True,
                )
            ],
        }
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            metric=project,
            features=[("building", box(0, -9, 15, 13), {"render_height": 8})],
            indoor_routes=(record,),
        )
        world = assemble(source, 55)
        [mounted] = world.architecture.indoor_routes
        self.assertEqual(mounted.route.exit.height, 0.0)
        self.assertTrue(mounted.apron.covers(shapely.Point(-0.5, 0)))
        self.assertAlmostEqual(support_height(world["paving"], (-0.5, 0)).max(), 0)
        self.assertEqual(len(support_height(world["ground"], (-0.5, 0))), 0)
        np.testing.assert_allclose(support_height(world["ground"], (-0.8, 0)), 0)
        roof = world.get("roof tile", world.get("roof"))
        self.assertGreater(support_height(roof, (4.0, -4.0)).max(), 7.0)
        platform = mounted.platform
        self.assertIsNotNone(platform)
        self.assertEqual(platform.height, mounted.route.approach.height)
        self.assertAlmostEqual(platform.height - platform.rail_head, 0.2032)
        self.assertAlmostEqual(
            platform.roof - platform.rail_head, fixture["platform"]["track_headroom_m"]
        )
        self.assertAlmostEqual(
            platform.surface.boundary.intersection(
                platform.doorway, grid_size=1e-6
            ).length,
            platform.doorway.length,
        )
        for track in platform.tracks:
            self.assertGreaterEqual(
                platform.surface.distance(track.axis), platform.boarding_offset - 1e-6
            )
            self.assertAlmostEqual(
                track.hardware.rails.vertices[:, 2].max(), platform.rail_head
            )
            self.assertEqual(len(track.stops), 1)
            self.assertEqual(len(track.portals), 1)
        self.assertGreater(len(world["rail buffer"][1]), 0)
        road = ("transportation", LineString([(-6, 0), (6, 0)]), {"class": "service"})
        source.features.append(road)
        self.assertFalse(assemble(source, 55).architecture.indoor_routes)
        source.features.pop()
        source.features[0] = ("building", box(1, -9, 15, 13), {"render_height": 8})
        self.assertFalse(assemble(source, 55).architecture.indoor_routes)

    def test_underdeck_path_levels_both_stair_ports_and_joins_the_banks(self):
        domain = box(-50, -10, 50, 10)
        roof = box(-4, -2, 4, 2)
        span = WaterSpan(np.array([0, 0]), np.array([0, 1]), 80, 3.5, 0)
        crossing = WaterCrossing(roof, span, roof, 1)
        route = LineString([(-45, 0), (45, 0)])
        ground = SimpleNamespace(
            heights=lambda xy: 0.01 * xy[:, 0] + 0.15 * xy[:, 1],
            end_breaks=lambda *_: np.empty(0),
        )
        flights = [LineString([(x, 0.55), (x, 5.55)]) for x in (0, 6)]
        initial = [fit_stairway(flight, 1.6, lambda _: [0, 1]) for flight in flights]
        ports = tuple(stair.ports[0] for stair in initial)
        path = (route, 2.0, "sidewalk")
        lower = plan_underdeck_path(
            path,
            ports,
            crossing,
            ground,
            domain,
            shapely.Polygon(),
            shapely.Polygon(),
        )
        self.assertIsNotNone(lower)
        stairs = []
        for flight, stair, elevation in zip(
            flights, initial, lower.elevations, strict=True
        ):
            fitted, _ = covered_stairway(
                flight,
                1.6,
                lambda xy, bottom=elevation: np.linspace(bottom, 1, len(xy)),
                stair,
                crossing,
                shapely.Polygon(),
                landing=(lower.path.footprint, elevation),
            )
            self.assertIsNotNone(fitted)
            stairs.append(fitted)
        passage = join_underdeck_stairs(lower, stairs)
        self.assertIsNotNone(passage)
        edges = passage.route.sections[[0, -1]].reshape(-1, 2)
        np.testing.assert_allclose(
            passage.surface.partition_heights(edges), ground.heights(edges)
        )
        cross_sections = np.array(
            [[x, y] for x in (-3.0, 0.0, 3.0) for y in (-0.75, 0.25)]
        )
        z = passage.surface.partition_heights(cross_sections).reshape(-1, 2)
        np.testing.assert_allclose(z[:, 0], z[:, 1])
        for stair in stairs:
            np.testing.assert_allclose(
                passage.surface.partition_heights(stair.ports[0].edge), stair.heights[0]
            )
            self.assertLessEqual(
                passage.footprint.intersection(stair.footprint).area, 1e-6
            )
        self.assertIsNone(
            plan_underdeck_path(
                path,
                ports,
                crossing,
                ground,
                domain,
                shapely.Polygon(),
                box(-2, -1, -1, 1),
            )
        )

    def test_underdeck_stairs_keep_both_ports_and_full_width_clearance(self):
        route = LineString([(0, 0), (4, 0), (12, 0)])
        ground = lambda xy: xy[:, 0] / 4
        stair = fit_stairway(route, 1.8, ground)
        roof = box(-0.4, -3, 3.5, 3)
        span = WaterSpan(np.array([0, 0]), np.array([1, 0]), 80, 2.7, 0)
        crossing = WaterCrossing(roof, span, roof, 1)
        fitted, recess = covered_stairway(
            route, 1.8, ground, stair, crossing, shapely.Polygon()
        )
        self.assertIsNotNone(recess)
        meshes = MeshBuffers()
        slab(meshes, "deck", roof, span.height, crossing.thickness, recess=recess)
        for old, new in zip(stair.ports, fitted.ports, strict=True):
            np.testing.assert_array_equal(old.edge, new.edge)
            self.assertEqual(old.elevation, new.elevation)
        for tread, floor in zip(fitted.treads, fitted.heights, strict=True):
            for xy in shapely.get_coordinates(tread.intersection(roof)):
                self.assertGreaterEqual(
                    min(support_height(meshes["deck"], xy)) - floor, 2.1
                )
        np.testing.assert_allclose(
            np.sort(support_height(meshes["deck"], (2, 2.5))), [0.7, 2.7]
        )
        self.assertEqual(
            covered_stairway(route, 1.8, ground, stair, crossing, box(-1, -1, 1, 1)),
            (None, None),
        )

    def test_ground_without_stairs_keeps_its_walkable_surface(self):
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])
        meshes = MeshBuffers()
        vertices, quads = terrain_grid(source, 4)
        fit_ground_contacts(
            meshes,
            source,
            box(-4, -4, 4, 4),
            shapely.Polygon(),
            vertices,
            quads,
            architecture=ArchitecturePlan(),
        )
        self.assertEqual(set(meshes), {"ground"})
        self.assertEqual(support_height(meshes["ground"]).max(), 0)

    def test_steep_turn_off_a_landing_gets_treads_and_a_terrain_apron(self):
        source = SimpleNamespace(
            height=lambda xy: (
                0.25 * np.maximum(xy[:, 1] - 3, 0)
                + 0.55 * np.maximum(-xy[:, 0] - 0.9, 0)
            ),
            features=[
                (
                    "transportation",
                    LineString([(0, 0), (0, 3), (0, 7)]),
                    {"class": "path", "subclass": "steps"},
                ),
                (
                    "transportation",
                    LineString([(0, 0), (-3.6, 0.9)]),
                    {"class": "path", "subclass": "footway"},
                ),
            ],
        )
        meshes = MeshBuffers()
        vertices, quads = terrain_grid(source, 9)
        fit_ground_contacts(
            meshes,
            source,
            box(-9, -9, 9, 9),
            shapely.Polygon(),
            vertices,
            quads,
            architecture=ArchitecturePlan(),
        )
        z = lambda x, y: support_height(meshes["sidewalk"], (x, y)).max()
        for y in np.linspace(0.1, 1.7, 9):
            self.assertAlmostEqual(z(-0.89, y), z(-0.91, y), places=5)
            self.assertLess(abs(z(-3.59, y) - z(-3.61, y)), 0.01)
        heights = {round(z(x, 0.9), 6) for x in np.linspace(-3.58, -0.92, 201)}
        self.assertEqual(len(heights), 9)
        np.testing.assert_allclose(np.diff(sorted(heights)), 1.485 / 8, atol=1e-6)

    def test_shared_landing_meets_a_third_flight_across_its_side(self):
        source = SimpleNamespace(
            height=lambda xy: (
                0.18 * np.maximum(abs(xy[:, 1]) - 2, 0)
                + 0.09 * np.maximum(-xy[:, 0], 0)
            ),
            features=[
                (
                    "transportation",
                    LineString(points),
                    {"class": "path", "subclass": role},
                )
                for points, role in (
                    ([(0, -5), (0, -2)], "steps"),
                    ([(0, 2), (0, 5)], "steps"),
                    ([(-4, 0), (-0.9, 0)], "steps"),
                    ([(0, -2), (0, 2)], "footway"),
                )
            ],
        )
        meshes = MeshBuffers()
        vertices, quads = terrain_grid(source, 6)
        fit_ground_contacts(
            meshes,
            source,
            box(-6, -6, 6, 6),
            shapely.Polygon(),
            vertices,
            quads,
            architecture=ArchitecturePlan(),
        )
        for y in np.linspace(-0.8, 0.8, 17):
            tread = support_height(meshes["sidewalk"], (-0.902, y)).max()
            landing = support_height(meshes["sidewalk"], (-0.898, y)).max()
            self.assertLess(abs(tread - landing), 0.001)

    def test_receiving_apron_respects_existing_contacts_and_reserved_areas(self):
        stair = fit_stairway(LineString([(0, 0), (5, 0)]), 1.8, lambda _: [0, 1])
        line = LineString([(-2, 1), (0, 0)])
        feature = ("transportation", line, {"class": "path", "subclass": "footway"})
        domain = box(-3, -2, 8, 2)
        # Reservations can contain both area and line geometry.
        reservation = shapely.GeometryCollection([box(2, 2, 3, 3), line])

        unjoined = LineString()

        def candidates(*extra, joined=unjoined, replaced=()):
            return list(
                receiving_aprons(
                    [feature, feature],
                    [stair],
                    domain,
                    [stair.footprint, reservation, *extra],
                    joined,
                    replaced,
                    height=lambda xy: np.zeros(len(xy)),
                )
            )

        (apron,) = candidates()
        self.assertEqual(apron.elevation, 0)
        self.assertAlmostEqual(apron.edge.length, 1.8)
        cap = box(-0.9, -0.9, 0, 0.9)
        walk = line.buffer(0.9, cap_style="flat")
        self.assertTrue(apron.footprint.covers(apron.edge))
        self.assertTrue(apron.footprint.buffer(2e-6).covers(cap.intersection(walk)))
        self.assertFalse(apron.footprint.covers(shapely.Point(-0.85, -0.85)))
        self.assertFalse(candidates(box(-0.5, -0.1, -0.2, 0.1)))
        self.assertFalse(candidates(joined=apron.edge))
        self.assertFalse(candidates(replaced={shapely.normalize(line)}))

    def test_return_leg_tangent_to_apron_does_not_change_the_landing(self):
        stair = fit_stairway(LineString([(0, 0), (5, 0)]), 1.8, lambda _: [0, 1])

        def landing(points):
            walk = (
                "transportation",
                LineString(points),
                {"class": "path", "subclass": "footway"},
            )
            (apron,) = receiving_aprons(
                [walk],
                [stair],
                box(-4, -6, 8, 6),
                [stair.footprint],
                LineString(),
                (),
                height=lambda xy: np.zeros(len(xy)),
            )
            return apron.footprint

        across = [(-0.45, -4), (-0.45, 4)]
        expected = landing(across)
        # The return leg touches the buffer along a line opposite the paved area.
        loop = across + [(1.8, 4), (1.8, -4)]
        for points in (loop, loop[::-1]):
            self.assertTrue(landing(points).equals(expected))

    def test_oblique_apron_keeps_the_full_seam_after_snapping(self):
        # Fractional offsets leave a short line at the snapped cap corner.
        origin = np.array([1 / 3, 2 / 3])
        direction = np.array([1, 4])
        stair = fit_stairway(
            LineString([origin - direction, origin]), 1.8, lambda _: [0, 1]
        )
        walk = (
            "transportation",
            LineString([origin, origin + direction]),
            {"class": "path", "subclass": "footway"},
        )
        (apron,) = receiving_aprons(
            [walk],
            [stair],
            box(-8, -8, 8, 8),
            [stair.footprint],
            LineString(),
            (),
            height=lambda xy: np.zeros(len(xy)),
        )
        self.assertAlmostEqual(apron.footprint.area, 1.62, places=5)
        self.assertTrue(apron.footprint.covers(apron.edge))
        self.assertAlmostEqual(apron.footprint.intersection(stair.footprint).area, 0)

    def test_crossing_walk_must_already_support_the_full_apron(self):
        stair = fit_stairway(LineString([(0, 0), (5, 0)]), 1.8, lambda _: [0, 1])

        def candidates(x, **tags):
            line = LineString([(x, -4), (x, 4)])
            walk = (
                "transportation",
                line,
                {"class": "path", "subclass": "footway", **tags},
            )
            return list(
                receiving_aprons(
                    [walk],
                    [stair],
                    box(-4, -5, 8, 5),
                    [stair.footprint],
                    LineString(),
                    (),
                    height=lambda xy: np.zeros(len(xy)),
                )
            )

        (apron,) = candidates(-0.3)
        self.assertTrue(apron.footprint.covers(box(-0.89, -0.89, 0, 0.89)))
        self.assertFalse(candidates(0.1))
        self.assertFalse(candidates(-0.3, brunnel="bridge"))

    def test_steep_side_exit_sets_the_turn_level_in_both_directions(self):
        for reverse in (False, True):
            axis = LineString([(0, 0), (6, 0)])
            features = [
                (
                    "transportation",
                    axis.reverse() if reverse else axis,
                    {"class": "path", "subclass": "steps"},
                ),
                (
                    "transportation",
                    LineString([(0, 0), (0, 4)]),
                    {"class": "path", "subclass": "footway"},
                ),
            ]
            stairs, _ = local_stairways(
                features,
                box(-8, -8, 8, 8),
                shapely.Polygon(),
                lambda xy: 0.2 * xy[:, 0] + 0.15 * xy[:, 1],
                carried=set(),
                rail_space=shapely.Polygon(),
            )
            (flight,) = stairs
            start, end = flight.ports[::-1] if reverse else flight.ports
            self.assertAlmostEqual(start.elevation, -0.45 * 0.2 + 1.8 * 0.15)
            self.assertAlmostEqual(end.elevation, 1.2)
            landing, ramp = receiving_aprons(
                features,
                stairs,
                box(-8, -8, 8, 8),
                [flight.footprint],
                LineString(),
                (),
                height=lambda xy: 0.2 * xy[:, 0] + 0.15 * xy[:, 1],
            )
            # The receiving path reaches the same level on its far rim.
            # Do not follow the lower terrain beneath the turn.
            probes = np.array([[-0.45, y, 0.15 * y - 0.09] for y in (0.9, 1.35, 1.8)])
            np.testing.assert_allclose(ramp.heights(probes), landing.elevation)
            # Immediately behind the corner, stay flush with the tread side.
            inside = np.array([[0.1, 0.9, 0.155], [0.1, 1.8, 0.29]])
            np.testing.assert_allclose(ramp.heights(inside), [landing.elevation, 0.29])

    def test_turning_landing_and_pedestrian_street_meet_emitted_treads(self):
        source = SimpleNamespace(
            height=lambda xy: 0.16 * xy[:, 0] + 0.07 * xy[:, 1],
            features=[
                (
                    "transportation",
                    LineString(points),
                    {"class": "path", "subclass": role},
                )
                for points, role in (
                    ([(0, 0), (4, 0)], "steps"),
                    ([(0.2, 4), (0, 0)], "footway"),
                    ([(4, 0), (7, 0)], "pedestrian"),
                )
            ],
        )
        meshes = MeshBuffers()
        vertices, quads = terrain_grid(source, 8)
        fit_ground_contacts(
            meshes,
            source,
            box(-8, -8, 8, 8),
            shapely.Polygon(),
            vertices,
            quads,
            architecture=ArchitecturePlan(),
        )
        for y in np.linspace(-0.4, 0.4, 17):
            for x in (-0.0001, -0.45, -0.85):
                z = support_height(meshes["sidewalk"], (x, y))
                self.assertTrue(len(z))
                np.testing.assert_allclose(z, 0, atol=1e-4)
            z = support_height(meshes["paving"], (4.0001, y))
            self.assertTrue(len(z))
            np.testing.assert_allclose(z, 0.64, atol=1e-4)
        for y in (0.8999, 0.9001):
            z = support_height(meshes["sidewalk"], (-0.4, y))
            self.assertTrue(len(z))
            np.testing.assert_allclose(z, 0, atol=1e-4)

    def test_bent_receiving_walk_matches_both_edges_of_a_ground_flight(self):
        source = SimpleNamespace(
            height=lambda xy: 0.18 * xy[:, 0] + 0.09 * xy[:, 1],
            features=[
                (
                    "transportation",
                    LineString(points),
                    {"class": "path", "subclass": role},
                )
                for points, role in (
                    ([(-2, 0), (2, 0)], "steps"),
                    ([(-2, 0), (-4, 1), (-5, 1)], "footway"),
                    ([(5, 1), (4, 1), (2, 0)], "footway"),
                )
            ],
        )
        meshes = MeshBuffers()
        vertices, quads = terrain_grid(source, 6)
        fit_ground_contacts(
            meshes,
            source,
            box(-6, -6, 6, 6),
            shapely.Polygon(),
            vertices,
            quads,
            architecture=ArchitecturePlan(),
        )
        for side in (-1, 1):
            for y in np.linspace(-0.4, 0.4, 21):
                z = support_height(meshes["sidewalk"], (side * 2.0001, y))
                self.assertTrue(len(z))
                np.testing.assert_allclose(z, 0.36 * side, atol=0.0001)

    def test_oblique_footway_meets_the_full_stair_port(self):
        source = SimpleNamespace(
            height=lambda xy: 0.07 * xy[:, 0] + 0.08 * xy[:, 1],
            features=[
                (
                    "transportation",
                    LineString([(0, 0), (4, 0)]),
                    {"class": "path", "subclass": "steps"},
                ),
                (
                    "transportation",
                    LineString([(-3, -1), (0, 0)]),
                    {"class": "path", "subclass": "footway"},
                ),
            ],
        )
        meshes = MeshBuffers()
        vertices, quads = terrain_grid(source, 5)
        fit_ground_contacts(
            meshes,
            source,
            box(-5, -5, 5, 5),
            shapely.Polygon(),
            vertices,
            quads,
            architecture=ArchitecturePlan(),
        )
        for y in np.linspace(-0.8, 0.8, 17):
            self.assertAlmostEqual(
                support_height(meshes["sidewalk"], (0.002, y)).max(), 0
            )
            self.assertLess(
                abs(support_height(meshes["sidewalk"], (-0.002, y)).max()), 0.003
            )

    def test_turn_has_landings_and_uniform_risers_between_fixed_endpoints(self):
        line = LineString([(-3, 0), (0, 0), (0, 3)])
        stair = fit_stairway(line, 1.8, lambda xy: [0, 1, 2])
        self.assertIsNotNone(stair)
        self.assertAlmostEqual(stair.footprint.area, 6 * 1.8)
        self.assertAlmostEqual(shapely.area(stair.treads).sum(), stair.footprint.area)
        self.assertEqual((stair.heights[0], stair.heights[-1]), (0, 2))
        risers = np.diff(stair.heights)
        self.assertGreaterEqual(risers.min(), 0)
        np.testing.assert_allclose(risers[risers != 0], 2 / 12)
        # The tread at the turn shares the full cross section with both flights.
        turn = shapely.Point(0, 0)
        self.assertEqual(sum(shape.covers(turn) for shape in stair.treads), 2)

    def test_terrain_is_cut_and_the_stairway_carries_walkable_treads(self):
        route = LineString([(-2, 0), (2, 0)])
        source = SimpleNamespace(
            height=lambda xy: 0.25 * xy[:, 0],
            features=[
                ("transportation", route, {"class": "path", "subclass": "steps"})
            ],
        )
        meshes = MeshBuffers()
        vertices, quads = terrain_grid(source, 4)
        fit_ground_contacts(
            meshes,
            source,
            box(-4, -4, 4, 4),
            shapely.Polygon(),
            vertices,
            quads,
            architecture=ArchitecturePlan(),
        )
        vertices, indices = meshes["sidewalk"]
        triangles = np.asarray(vertices)[indices]
        flat = np.ptp(triangles[:, :, 2], axis=1) == 0
        self.assertTrue(np.any(~flat))
        self.assertAlmostEqual(
            shapely.area(shapely.polygons(triangles[flat, :, :2])).sum(), 4 * 1.8
        )
        self.assertEqual(triangles[flat, :, 2].min(), -0.5)
        self.assertEqual(triangles[flat, :, 2].max(), 0.5)
        self.assertAlmostEqual(support_height(meshes["sidewalk"], [1.8, 0]).max(), 0.5)
        ground, indices = meshes["ground"]
        area = shapely.area(shapely.polygons(np.asarray(ground)[indices, :2])).sum()
        self.assertAlmostEqual(area, 8 * 8 - 4 * 1.8, places=5)
