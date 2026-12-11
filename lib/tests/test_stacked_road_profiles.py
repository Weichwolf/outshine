import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import clarabel
import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.crossing_profiles import ProfileJoin
from outshine.architecture.transport.heights import pack_height_constraints
from outshine.architecture.transport.road_bridge_networks import (
    face_height,
    surface_overlay,
)
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.stacked_road_profiles import (
    RoadOpening,
    RoadSurface,
    crossing_area,
    fit_stacked_road_profiles,
)
from outshine.architecture.transport.viaducts import SLAB_DEPTH
from outshine.terrain.lattice import lattice
from scipy.sparse import csc_matrix
from shapely.affinity import translate


def _crossing(height):
    upper = RoadSurface(
        patch_mesh(
            shapely.box(-90, -3, 90, 3), lambda xy: height(xy) + 3, np.zeros(2), 5
        ),
        (shapely.LineString([(-90, 0), (90, 0)]),),
        tuple(shapely.LineString([(x, -3), (x, 3)]) for x in (-90, 90)),
        np.array([0.005]),
        0.0,
    )
    lower = RoadSurface(
        patch_mesh(shapely.box(-3, -90, 3, 90), height, np.zeros(2), 5),
        (shapely.LineString([(0, -90), (0, 90)]),),
        tuple(shapely.LineString([(-3, y), (3, y)]) for y in (-90, 90)),
        np.array([0.12]),
        4.0,
    )
    opening = RoadOpening(0, 1, shapely.box(-3, -3, 3, 3), 4.95 + SLAB_DEPTH)
    return (upper, lower), opening


def _shift_road(road, east, north=0.0):
    return replace(
        road,
        pavement=replace(
            road.pavement, vertices=road.pavement.vertices + [east, north, 0]
        ),
        axes=tuple(translate(axis, xoff=east, yoff=north) for axis in road.axes),
        anchors=tuple(
            translate(anchor, xoff=east, yoff=north) for anchor in road.anchors
        ),
    )


def _crossing_grid(upper, lower, opening, deck_stations, lower_stations):
    decks = tuple(_shift_road(upper, 0, north) for north in deck_stations)
    roads = (*decks, *(_shift_road(lower, east) for east in lower_stations))
    openings = tuple(
        RoadOpening(
            i,
            j,
            translate(opening.footprint, xoff=east, yoff=north),
            opening.pavement_separation_m,
        )
        for i, north in enumerate(deck_stations)
        for j, east in enumerate(lower_stations, len(decks))
    )
    return roads, openings


class StackedRoadProfilesTest(unittest.TestCase):
    def test_crossing_footprint_keeps_an_overpass_away_from_the_shared_edge(self):
        deck = shapely.box(0, -3, 90, 3)
        other = shapely.MultiPolygon(
            [shapely.box(-50, -3, 1e-6, 3), shapely.box(17, -15, 23, 15)]
        )
        seam = shapely.LineString([(0, -3), (0, 3)])
        opening = shapely.box(17, -3, 23, 3)
        self.assertGreater(crossing_area(deck, other).area, opening.area)
        self.assertTrue(crossing_area(deck, other, seam=seam).equals(opening))

    def test_middle_span_inherits_the_height_ties_through_joined_pavement(self):
        def height(xy):
            return np.zeros(len(xy))

        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-130.0, 131.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))

        def edge(x):
            return shapely.LineString([(x, -3), (x, 3)])

        def road(start, end, anchors):
            return RoadSurface(
                patch_mesh(shapely.box(start, -3, end, 3), height, np.zeros(2), 5.0),
                (shapely.LineString([(start, 0), (end, 0)]),),
                anchors,
                np.array([0.10]),
                0.0,
            )

        _, lower = _crossing(height)[0]
        roads = (
            road(-110, -35, (edge(-110),)),
            road(-35, 35, ()),
            road(35, 110, (edge(110),)),
            replace(lower, ground_relief_m=0.0),
        )
        opening = RoadOpening(1, 3, shapely.box(-3, -3, 3, 3), 4.8 + SLAB_DEPTH)
        joins = (ProfileJoin(0, 1, edge(-35)), ProfileJoin(1, 2, edge(35)))
        fitted = fit_stacked_road_profiles(
            roads, (opening,), ground, source, joins=joins
        )
        self.assertIsNotNone(fitted)
        for join in joins:
            left, right = fitted[join.first], fitted[join.second]
            xy, a, b = surface_overlay(left, right, join.contact, boundary=True)
            self.assertGreaterEqual(len(xy), 2)
            self.assertGreater(face_height(left, a, xy).min(), 1.0)
            np.testing.assert_allclose(
                face_height(left, a, xy), face_height(right, b, xy), atol=2e-6
            )
        xy, a, b = surface_overlay(fitted[1], fitted[3], opening.footprint)
        clearance = face_height(fitted[1], a, xy) - face_height(fitted[3], b, xy)
        self.assertGreaterEqual(clearance.min(), opening.pavement_separation_m - 2e-6)

        unanchored = tuple(replace(road, anchors=()) for road in roads[:3]) + (
            roads[3],
        )
        self.assertIsNone(
            fit_stacked_road_profiles(
                unanchored, (opening,), ground, source, joins=joins
            )
        )

    def test_joint_profile_keeps_the_whole_seam_and_crossing_clearance(self):
        def height(xy):
            return np.zeros(len(xy))

        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-100.0, 101.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))

        def road(start, end, tie, z, spacing):
            return RoadSurface(
                patch_mesh(
                    shapely.box(start, -3, end, 3),
                    lambda xy: height(xy) + z,
                    np.zeros(2),
                    spacing,
                ),
                (shapely.LineString([(start, 0), (end, 0)]),),
                (shapely.LineString([(tie, -3), (tie, 3)]),),
                np.array([0.1]),
                0.0,
            )

        left = road(-80, 0, -80, 0, 4)
        right = road(0, 80, 80, 6, 5)
        (_, lower), _ = _crossing(height)
        lower = replace(_shift_road(lower, 20), ground_relief_m=0.0)
        area = shapely.box(17, -3, 23, 3)
        opening = RoadOpening(1, 2, area, 4.8 + SLAB_DEPTH)
        edge = shapely.LineString([(0, -3), (0, 3)])
        join = ProfileJoin(0, 1, edge)
        roads = (left, right, lower)
        fitted = fit_stacked_road_profiles(
            roads, (opening,), ground, source, joins=(join,)
        )
        self.assertIsNotNone(fitted)
        a, b, c = fitted
        xy, first, second = surface_overlay(a, b, edge, boundary=True)
        self.assertGreater(len(np.unique(xy, axis=0)), 2)
        np.testing.assert_allclose(
            face_height(a, first, xy), face_height(b, second, xy), atol=2e-6, rtol=0
        )
        xy, high, low = surface_overlay(b, c, area)
        gap = face_height(b, high, xy) - face_height(c, low, xy)
        self.assertGreaterEqual(gap.min(), opening.pavement_separation_m - 2e-6)
        broken = replace(join, contact=shapely.LineString([(0, -3), (0, 4)]))
        self.assertIsNone(
            fit_stacked_road_profiles(
                roads, (opening,), ground, source, joins=(broken,)
            )
        )
        for offset, valid in ((1e-7, True), (0.001, False)):
            shifted = (left, _shift_road(right, offset), lower)
            result = fit_stacked_road_profiles(
                shifted, (opening,), ground, source, joins=(join,)
            )
            self.assertEqual(result is not None, valid)

    def test_constraint_packing_keeps_the_tightest_bound_and_whole_cones(self):
        matrix = csc_matrix(
            [
                (-1, 0),
                (-1, 0),
                (1, 0),
                (0, 0),
                (0, 0),
                (0, 1),
                (0, 0),
                (1, 0),
                (1, 0),
            ]
        )
        bounds = np.array([-1.0, -2.0, 3.0, 0.0, -0.1, 4.0, 5.0, 0.0, 0.0])
        cones = [
            clarabel.NonnegativeConeT(5),
            clarabel.ZeroConeT(1),
            clarabel.SecondOrderConeT(3),
        ]
        packed, limits, groups = pack_height_constraints(matrix, bounds, cones)
        keep = [1, 2, 4, 5, 6, 7, 8]
        np.testing.assert_array_equal(packed.toarray(), matrix[keep].toarray())
        np.testing.assert_array_equal(limits, bounds[keep])
        self.assertEqual([group.dim for group in groups], [3, 1, 3])
        self.assertIs(groups[1], cones[1])
        self.assertIs(groups[2], cones[2])

    def test_levels_share_clearance_without_changing_road_ties(self):
        def height(xy):
            return np.zeros(len(xy))

        source = SimpleNamespace(height=height)
        grid = np.arange(-100.0, 101.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))
        roads, opening = _crossing(height)
        upper, lower = roads
        fitted = fit_stacked_road_profiles((upper, lower), (opening,), ground, source)
        self.assertIsNotNone(fitted)
        original = clarabel.DefaultSolver
        attempted = []

        def without_smoother(cost, *args):
            attempted.append(bool(cost.nnz))
            if cost.nnz:
                return SimpleNamespace(solve=lambda: SimpleNamespace(x=[]))
            return original(cost, *args)

        openings = (opening,)
        with patch.object(clarabel, "DefaultSolver", side_effect=without_smoother):
            fallback = fit_stacked_road_profiles(roads, openings, ground, source)
            self.assertEqual(attempted, [False, True])
            attempted.clear()
            source.optimize_bridge_surfaces = False
            baseline = fit_stacked_road_profiles(roads, openings, ground, source)
            self.assertEqual(attempted, [False])
        for mesh1, mesh2 in zip(fallback, baseline, strict=True):
            np.testing.assert_array_equal(mesh1.vertices, mesh2.vertices)

        for high, low in (fitted, baseline):
            points, a, b = surface_overlay(high, low, opening.footprint)
            gap = (
                face_height(high, a, points) - face_height(low, b, points) - SLAB_DEPTH
            )
            self.assertGreaterEqual(gap.min(), 4.95 - 2e-6)
            for road, mesh in zip(roads, (high, low), strict=True):
                ties = shapely.dwithin(
                    shapely.points(mesh.vertices[:, :2]),
                    shapely.union_all(road.anchors),
                    2e-6,
                )
                np.testing.assert_allclose(
                    mesh.vertices[ties, 2],
                    road.pavement.vertices[ties, 2],
                    atol=2e-6,
                    rtol=0,
                )
        self.assertIsNone(
            fit_stacked_road_profiles(
                (upper, replace(lower, ground_relief_m=0.0)), (opening,), ground, source
            )
        )
        partial = replace(opening, footprint=shapely.box(-3, -3, 3, 4))
        self.assertIsNone(
            fit_stacked_road_profiles((upper, lower), (partial,), ground, source)
        )

    def test_independent_crossings_keep_separate_solver_jobs_and_clearances(self):
        def height(xy):
            return np.zeros(len(xy))

        roads, opening = _crossing(height)
        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-100.0, 501.0, 5.0)
        regional = BridgeGround(source, *lattice(grid, np.arange(-100, 101, 5), height))
        independent = [roads]
        crossings = [opening]
        for index in (1, 2):
            spacing = 200 * index
            independent.append(tuple(_shift_road(road, spacing) for road in roads))
            crossings.append(
                replace(
                    opening,
                    upper=2 * index,
                    lower=2 * index + 1,
                    footprint=translate(opening.footprint, xoff=spacing),
                )
            )
        all_roads = sum(independent, ())
        jobs = []
        original = clarabel.DefaultSolver

        def measure(cost, linear, constraints, *args):
            jobs.append(constraints.shape[1])
            return original(cost, linear, constraints, *args)

        with patch.object(clarabel, "DefaultSolver", side_effect=measure):
            whole = fit_stacked_road_profiles(
                all_roads, tuple(crossings[::-1]), regional, source
            )
        self.assertIsNotNone(whole)
        self.assertEqual(jobs, [sum(len(r.pavement.vertices) for r in roads)] * 3)
        for group, contact in enumerate(crossings):
            high, low = whole[group * 2 : group * 2 + 2]
            points, a, b = surface_overlay(high, low, contact.footprint)
            gap = face_height(high, a, points) - face_height(low, b, points)
            self.assertGreaterEqual(gap.min(), contact.pavement_separation_m - 2e-6)

    def test_verified_shared_deck_splits_nine_crossings(self):
        def height(xy):
            return np.zeros(len(xy))

        (upper, lower), opening = _crossing(height)
        stations = range(-64, 65, 16)
        roads = (upper, *(_shift_road(lower, east) for east in stations))
        openings = tuple(
            replace(opening, lower=i, footprint=translate(opening.footprint, xoff=east))
            for i, east in enumerate(stations, 1)
        )
        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-100.0, 101.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))
        with patch.object(
            clarabel, "DefaultSolver", wraps=clarabel.DefaultSolver
        ) as solver:
            fitted = fit_stacked_road_profiles(roads, openings[::-1], ground, source)
        self.assertIsNotNone(fitted)
        self.assertIs(fitted[0], upper.pavement)
        self.assertEqual(
            [call.args[2].shape[1] for call in solver.call_args_list],
            [len(lower.pavement.vertices)] * len(openings),
        )
        for contact in openings:
            low = fitted[contact.lower]
            xy, a, b = surface_overlay(fitted[0], low, contact.footprint)
            gap = face_height(fitted[0], a, xy) - face_height(low, b, xy)
            self.assertGreaterEqual(gap.min(), contact.pavement_separation_m - 2e-6)

    def test_multiple_verified_decks_split_a_connected_crossing_grid(self):
        def height(xy):
            return np.zeros(len(xy))

        (upper, lower), opening = _crossing(height)
        upper_stations = (-40, 0, 40)
        lower_stations = range(-64, 65, 16)
        roads, openings = _crossing_grid(
            upper, lower, opening, upper_stations, lower_stations
        )
        decks = roads[: len(upper_stations)]
        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-100.0, 101.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))
        with patch.object(
            clarabel, "DefaultSolver", wraps=clarabel.DefaultSolver
        ) as solver:
            fitted = fit_stacked_road_profiles(roads, openings[::-1], ground, source)
        self.assertIsNotNone(fitted)
        self.assertEqual(
            [call.args[2].shape[1] for call in solver.call_args_list],
            [len(lower.pavement.vertices)] * len(lower_stations),
        )
        for deck, mesh in zip(decks, fitted[: len(decks)], strict=True):
            self.assertIs(mesh, deck.pavement)
        ordered = fit_stacked_road_profiles(roads, openings, ground, source)
        self.assertIsNotNone(ordered)
        for first, second in zip(fitted, ordered, strict=True):
            np.testing.assert_array_equal(first.vertices, second.vertices)
        for contact in openings:
            high, low = fitted[contact.upper], fitted[contact.lower]
            points, a, b = surface_overlay(high, low, contact.footprint)
            gap = face_height(high, a, points) - face_height(low, b, points)
            self.assertGreaterEqual(gap.min(), contact.pavement_separation_m - 2e-6)

    def test_compact_profile_clears_crossings_when_all_roads_need_adjustment(self):
        def height(xy):
            return np.zeros(len(xy))

        (upper, lower), opening = _crossing(height)
        vertices = upper.pavement.vertices.copy()
        vertices[abs(vertices[:, 0]) < 10, 2] = 1
        upper = replace(
            upper,
            pavement=replace(upper.pavement, vertices=vertices),
            grade_limits=np.array([0.12]),
        )
        lower = replace(lower, ground_relief_m=0.0)
        roads, openings = _crossing_grid(
            upper, lower, opening, (-40, 0, 40), range(-48, 49, 12)
        )
        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-100.0, 101.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))
        with patch.object(
            clarabel, "DefaultSolver", wraps=clarabel.DefaultSolver
        ) as solver:
            fitted = fit_stacked_road_profiles(roads, openings, ground, source)
        self.assertIsNotNone(fitted)
        solver.assert_called_once()
        original_variables = sum(len(road.pavement.vertices) for road in roads)
        self.assertLess(solver.call_args.args[2].shape[1], original_variables // 4)
        for road, surface in zip(roads, fitted, strict=True):
            original = road.pavement.vertices
            self.assertGreater(
                np.max(abs(surface.vertices[:, 2] - original[:, 2])), 0.02
            )
            at_tie = shapely.dwithin(
                shapely.points(original[:, :2]), shapely.union_all(road.anchors), 3e-6
            )
            np.testing.assert_array_equal(surface.vertices[at_tie], original[at_tie])
        for contact in openings:
            high, low = fitted[contact.upper], fitted[contact.lower]
            points, a, b = surface_overlay(high, low, contact.footprint)
            gap = face_height(high, a, points) - face_height(low, b, points)
            self.assertGreaterEqual(gap.min(), contact.pavement_separation_m - 2e-6)

    def test_shared_deck_moves_when_a_crossing_cannot_fit_under_its_seed(self):
        def height(xy):
            return np.zeros(len(xy))

        (upper, lower), opening = _crossing(height)
        roads = (
            replace(upper, grade_limits=np.array([0.12])),
            replace(_shift_road(lower, -26), ground_relief_m=0.0),
            _shift_road(lower, 26),
        )
        openings = tuple(
            replace(opening, lower=i, footprint=translate(opening.footprint, xoff=east))
            for i, east in enumerate((-26, 26), 1)
        )
        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-100.0, 101.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))
        with patch.object(
            clarabel, "DefaultSolver", wraps=clarabel.DefaultSolver
        ) as solver:
            fitted = fit_stacked_road_profiles(roads, openings, ground, source)
        self.assertIsNotNone(fitted)
        self.assertEqual(
            solver.call_args.args[2].shape[1],
            sum(len(road.pavement.vertices) for road in roads),
        )
        high = fitted[0]
        self.assertGreater(
            high.vertices[:, 2].max(), upper.pavement.vertices[:, 2].max()
        )
        ties = np.isin(high.vertices[:, 0], [-90, 90])
        self.assertTrue(ties.any())
        np.testing.assert_allclose(
            high.vertices[ties, 2], upper.pavement.vertices[ties, 2], atol=2e-6, rtol=0
        )
        for contact in openings:
            low = fitted[contact.lower]
            xy, a, b = surface_overlay(high, low, contact.footprint)
            gap = face_height(high, a, xy) - face_height(low, b, xy)
            self.assertGreaterEqual(gap.min(), contact.pavement_separation_m - 2e-6)

    def test_adjustment_prefers_the_new_road_in_either_crossing_orientation(self):
        def height(xy):
            return np.zeros(len(xy))

        roads, opening = _crossing(height)
        roads = (replace(roads[0], grade_limits=np.array([0.12])), roads[1])
        source = SimpleNamespace(height=height, optimize_bridge_surfaces=False)
        grid = np.arange(-130.0, 131.0, 5.0)
        ground = BridgeGround(source, *lattice(grid, grid, height))
        for new in (0, 1):
            with self.subTest(new=new):
                fitted = fit_stacked_road_profiles(
                    tuple(
                        replace(road, adjustment_weight=0.04 if i == new else 1.0)
                        for i, road in enumerate(roads)
                    ),
                    (opening,),
                    ground,
                    source,
                )
                self.assertIsNotNone(fitted)
                movement = [
                    np.linalg.norm(
                        surface.vertices[:, 2] - road.pavement.vertices[:, 2]
                    )
                    for road, surface in zip(roads, fitted, strict=True)
                ]
                self.assertGreater(movement[new], movement[1 - new])
                high, low = fitted
                xy, above, below = surface_overlay(high, low, opening.footprint)
                gap = face_height(high, above, xy) - face_height(low, below, xy)
                self.assertGreaterEqual(gap.min(), opening.pavement_separation_m - 2e-6)
