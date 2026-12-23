import unittest
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.crown_constraints import CrownConstraints
from outshine.architecture.transport.grade_constraints import (
    ROAD_CROSSFALL_LIMIT,
    corridor_faces,
    pavement_faces,
)
from outshine.architecture.transport.heights import _face_gradients, _gradient_weights
from outshine.architecture.transport.rail_parameters import TRAM_GRADE_LIMIT
from outshine.architecture.transport.road_benches import (
    RetainedRoadBench,
    RoadFrame,
    available_road_benches,
    fit_road_benches,
)
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_grades import (
    GRADE_BUDGET,
    GradeMesh,
    _incompatible_contacts,
    _patch_heights,
    _patches,
    _reserved_cells,
    _walk_contacts,
    carriageway_width,
    fit_road_grades,
    layered_grade_contacts,
)
from outshine.architecture.transport.road_landing_grades import (
    PAVEMENT_EDGE_MARGIN_M,
    _road_bands,
)
from outshine.architecture.transport.roadside_clearances import fit_roadside_alignment
from outshine.architecture.transport.street_landing_benches import landing_bench
from outshine.architecture.transport.tram_grades import TRAM_CROSSLEVEL_M
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.architecture.transport.weighted_heights._solve import solve
from outshine.geometry.geodesy import local_metric
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import (
    boundary_stations,
    lattice,
    terrain_grid,
    terrain_height,
)
from outshine.world.crown_surface import CrownPatch
from outshine.world.mesh import assemble
from outshine.world.road_terrain import (
    RoadTerrain,
    _geography,
    _reservations,
    metres_at,
    terrain_tiles,
)
from outshine.world.view import support_height


class GradeLatticeTest(unittest.TestCase):
    def test_lattice_gradients_match_both_faces_after_changes_to_heights(self):
        east = 1e7 + np.array([0., .31, 1.7, 2.73, 8.])
        north = np.array([-2.3, .1, 3., 4.2])
        vertices, quads = lattice(east, north, np.zeros((4, 5)))
        mesh = GradeMesh(vertices, quads, lattice_width=len(east))
        rng = np.random.default_rng(2026)
        for datum in (0., 1200.):
            vertices[:, 2] = datum + rng.normal(size=len(vertices))
            expected = _face_gradients(vertices[:, :2], mesh.faces, vertices[:, 2])
            np.testing.assert_array_equal(mesh.gradients(vertices), expected, strict=True)

    def test_grid_contacts_match_triangle_tree(self):
        east = 1e7 + np.array([0., 1., 2.5, 4., 8.])
        north = np.array([-2., 0., 3., 4.])
        grid = lattice(east, north, np.zeros((4, 5)))
        tree = GradeMesh(*grid)
        mesh = GradeMesh(*grid, lattice_width=len(east))
        shapes = [
            shapely.Point(east[1], 0),
            shapely.Point(np.nextafter(east[1], east[0]), 0),
            shapely.LineString([(east[2], -2), (east[2], 4)]),
            shapely.box(east[0], -2, east[-1], 4) - shapely.box(east[1], -1, east[3], 3),
            shapely.Point(0, 0), shapely.Polygon(),
        ]
        for predicate in (None, "intersects"):
            expected = tree.index.query(shapes, predicate)
            actual = mesh.index.query(shapes, predicate)
            self.assertEqual(sorted(map(tuple, actual.T)), sorted(map(tuple, expected.T)))

    def test_sparse_diagonal_only_builds_nearby_faces(self):
        axis = np.arange(65.)
        grid = lattice(axis, axis, np.zeros((65, 65)))
        tree = GradeMesh(*grid)
        mesh = GradeMesh(*grid, lattice_width=len(axis))
        lines = [shapely.LineString([(0, 0), (64, 64)])]
        for actual, expected in zip(mesh.corridor(lines, 2.), tree.corridor(lines, 2.)):
            np.testing.assert_array_equal(actual, expected)
        bed = shapely.buffer(lines, 1.)
        hits = pavement_faces(mesh.index, bed, mesh.triangles)
        expected = pavement_faces(tree.index, bed, tree.triangles)
        np.testing.assert_array_equal(np.sort(hits), np.sort(expected))
        self.assertLess(np.count_nonzero(~mesh.index._pending), len(mesh.faces) // 8)

    def test_tile_wide_batches_preserve_route_owners(self):
        axis = np.arange(129.)
        grid = lattice(axis, axis, np.zeros((129, 129)))
        mesh = GradeMesh(*grid, lattice_width=len(axis))
        lines = shapely.linestrings([[(0., y), (128., 128. - y)] for y in range(20)])
        faces, _, owners = mesh.corridor(lines, 2.)
        self.assertIsNone(mesh.index._tree)
        for i, line in enumerate(lines):
            single, _, _ = mesh.corridor([line], 2.)
            np.testing.assert_array_equal(faces[owners == i], single)
        beds = shapely.buffer(lines, 1.)
        expected = np.concatenate([
            pavement_faces(mesh.index, beds[i:i + 1], mesh.triangles) for i in range(len(beds))
        ])
        actual = pavement_faces(mesh.index, beds, mesh.triangles)
        np.testing.assert_array_equal(np.sort(actual), np.sort(expected))
        self.assertIsNone(mesh.index._tree)


class AxialGradeTest(unittest.TestCase):
    def fit(self, target, frames, fixed, **options):
        xy = np.array([[0., 0.], [1., 0.], [0., 1.]])
        faces = np.tile([0, 1, 2], (len(frames), 1))
        return solve(
            faces, target, np.asarray(frames), _gradient_weights(xy, faces),
            fixed, target[fixed], np.ones(3), GRADE_BUDGET, **options,
        )

    def test_both_signs_bound_only_the_selected_axis(self):
        for sign in (-1, 1):
            heights, report = self.fit(
                np.array([0., 3. * sign, 4.]), [[[1., 0.], [0., 0.]]], [0],
            )
            np.testing.assert_allclose(heights, [0., sign, 4.], atol=1e-7)
            self.assertEqual(report["matrix_shape"], [3, 3])

    def test_axial_and_circular_limits_bind_together(self):
        frames = [np.diag([1., 0.]), np.eye(2) / 2]
        heights, report = self.fit(np.array([0., 3., 4.]), frames, [0])
        np.testing.assert_allclose(heights, [0., 1., np.sqrt(3.)], atol=1e-6)
        self.assertEqual(report["matrix_shape"], [6, 3])

    def test_fill_only_and_multiple_slacks_keep_their_own_constraints(self):
        frames = [np.diag([1., 0.]), np.eye(2) / 4., np.diag([0., 1.])]
        target = np.array([10., 11.5, 12.])
        heights, report = self.fit(
            target, frames, [0, 1], fill_only=[2], excess_limits=np.array([.5, 0., 1.]),
        )
        np.testing.assert_allclose(heights, target, atol=1e-6)
        self.assertEqual(report["matrix_shape"], [16, 5])

    def test_softened_axis_keeps_slack_on_the_original_face(self):
        frames = [np.diag([1., 0.]), np.eye(2) / 2]
        heights, _ = self.fit(
            np.array([0., 1.5, 4.]), frames, [0, 1], excess_limits=np.array([.5, 0.]),
        )
        np.testing.assert_allclose(heights, [0., 1.5, np.sqrt(1.75)], atol=1e-6)


class RoadGradeTest(unittest.TestCase):
    def test_grid_and_foundations_leave_unrelated_seams_until_requested(self):
        tile = (16, 32768, 32768)
        longitude, latitude = _geography(tile)
        mid = len(latitude) // 2
        lon, lat = longitude[mid], latitude[mid]
        metres = metres_at(lat)
        project = partial(local_metric, origin=(lon, lat), metres=metres)
        terrain = RoadTerrain(SimpleNamespace(
            lon=lon, lat=lat, metres=metres, datum=0., metric=project,
        ), {})
        prior = np.zeros((len(latitude), len(longitude)))
        target = prior.copy()
        target[mid, [0, mid]] = 1.
        node = mid * len(longitude) + mid
        constraints = CrownConstraints(
            np.array([[node - 1, node, node + 1]]), np.array([[0., 1., 0.]]),
            np.array([-.25]), np.array([.25]),
        )
        patch_data = longitude, latitude, CrownPatch(prior, target, constraints)

        with patch.object(terrain, "_prepare_tile", side_effect=lambda key: patch_data if key == tile else None) as build:
            points = np.array([[0., 0.], [1., -1.], [-2., 1.]])
            heights = terrain.ground_height(points)
            vertices, _ = terrain.grid(25)
            self.assertAlmostEqual(heights[0], .25)
            np.testing.assert_allclose(heights, terrain_height(vertices, points), atol=1e-10)
            build.assert_called_once_with(tile)
            # A later full request must still check the missing west neighbour.
            whole = terrain._tile(tile).height
            self.assertEqual(build.call_count, 2)
            self.assertEqual(whole[mid, 0], 0.)
            self.assertEqual(whole[mid, mid], heights[0])

    def test_corridor_keeps_tangencies_and_reuses_only_matching_mesh_contacts(self):
        axis = np.arange(9) + 1e7
        vertices, quads = lattice(axis, axis, np.zeros((9, 9)))
        mesh = GradeMesh(vertices, quads)
        lines = [
            shapely.multilinestrings(np.asarray([
                [(20, y), (30, y)] for y in range(64)
            ] + [[(-2, 3), (10, 5)]]) + axis[0]),
            shapely.LineString(np.array([(1, 9), (6, 9)]) + axis[0]),
        ]
        expected = corridor_faces(mesh.index, lines, 2.)
        with patch("shapely.buffer", wraps=shapely.buffer) as buffer:
            actual = mesh.corridor(lines, 2.)
            self.assertEqual(len(buffer.call_args.args[0]), 2)
        for result, reference in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(result, reference)
        self.assertIn(1, actual[2])
        vertices[:, 2] += 1
        self.assertIs(mesh.corridor(tuple(lines), [2., 2.]), actual)
        self.assertNotIn(1, mesh.corridor(lines, (2., 1.))[2])
        reversed_lines = lines[::-1]
        other = mesh.corridor(reversed_lines, 2.)
        for result, reference in zip(other, corridor_faces(mesh.index, reversed_lines, 2.), strict=True):
            np.testing.assert_array_equal(result, reference)
        self.assertEqual(len(mesh.corridor([], 2.)[0]), 0)

    def test_pinned_rise_is_bounded_along_connected_face_edges(self):
        xyz = np.array([
            [0., 0., -10.], [1., 0., 20.], [0., 1., -40.], [1., 1., -8.],
            [3., 0., -100.], [4., 0., 0.], [3., 1., 0.],
        ])
        faces = np.array([[0, 1, 2], [2, 1, 3], [4, 5, 6]])
        fixed = np.array([True, False, False, True, True, False, False])
        caps = np.ones(3)
        # Neither pin shares a face with the other. A third, much lower
        # pin is disconnected. Interior heights remain free to move.
        self.assertFalse(_incompatible_contacts(xyz, faces, caps, fixed))
        xyz[3, 2] += 1e-7
        self.assertFalse(_incompatible_contacts(xyz, faces, caps, fixed))
        xyz[3, 2] += .01
        for oriented in (faces, faces[:, ::-1]):
            self.assertTrue(_incompatible_contacts(xyz, oriented, caps, fixed))
        fixed[0] = False
        self.assertFalse(_incompatible_contacts(xyz, faces, caps, fixed))

    def test_infeasible_subset_skips_full_hard_fit_but_keeps_soft_fit(self):
        vertices = np.array([[0., 0., 0.], [1., 0., 2.], [0., 1., 0.]])
        faces = np.tile([0, 1, 2], (100, 1))
        coefficients = _gradient_weights(vertices[:, :2], faces)
        frames = np.tile(np.eye(2) / 5, (len(faces), 1, 1))
        frames[0] = np.eye(2)
        fixed = np.array([True, True, False])
        args = faces, vertices, frames, coefficients, fixed, np.ones(3)
        excess = np.zeros(len(faces))
        excess[0] = 1.
        with patch("outshine.architecture.transport.road_grades.solve", wraps=solve) as fit:
            self.assertIsNone(_patch_heights(*args, {}))
            fit.assert_called_once()
            heights = _patch_heights(*args, {"excess_limits": excess})
        self.assertEqual([len(call.args[0]) for call in fit.call_args_list], [1, 100])
        np.testing.assert_allclose(heights, vertices[:, 2], atol=1e-6)

    def test_grade_fit_adds_limits_that_become_binding_after_the_first_cut(self):
        vertices, quads = lattice(
            np.arange(61, dtype=float), np.arange(2, dtype=float),
            lambda xy: np.minimum(3 * xy[:, 0], 3),
        )
        faces = terrain_triangles(quads)
        coefficients = _gradient_weights(vertices[:, :2], faces)
        frames = np.tile(np.eye(2), (len(faces), 1, 1))
        fixed = vertices[:, 0] == 0
        weights = np.ones(len(vertices))
        with patch("outshine.architecture.transport.road_grades.solve", wraps=solve) as fit:
            heights = _patch_heights(faces, vertices, frames, coefficients, fixed, weights, {})
        sizes = [len(call.args[0]) for call in fit.call_args_list]
        self.assertGreater(len(sizes), 1)
        self.assertLess(sizes[0], sizes[1])
        self.assertLess(sizes[-1], len(faces))
        np.testing.assert_array_equal(heights[fixed], vertices[fixed, 2])
        np.testing.assert_allclose(heights, np.minimum(vertices[:, 0], 3), atol=1e-4)
        gradients = _face_gradients(vertices[:, :2], faces, heights)
        self.assertLessEqual(np.linalg.norm(gradients, axis=1).max(), 1 + 1e-7)

    def test_inconclusive_grade_reduction_retries_all_limits(self):
        vertices = np.array([[0., 0., 0.], [1., 0., 2.], [0., 1., 0.]])
        faces = np.tile([0, 1, 2], (100, 1))
        coefficients = _gradient_weights(vertices[:, :2], faces)
        frames = np.tile(np.eye(2) / 5, (len(faces), 1, 1))
        frames[0] = np.eye(2)
        fixed = np.array([True, False, True])
        expected = np.array([0., 1., 0.])
        with patch("outshine.architecture.transport.road_grades.solve") as fit:
            fit.side_effect = [
                (np.zeros(3), {"solver_status": "AlmostSolved"}),
                (expected, {"solver_status": "Solved"}),
            ]
            heights = _patch_heights(faces, vertices, frames, coefficients, fixed, np.ones(3), {})
        self.assertEqual([len(call.args[0]) for call in fit.call_args_list], [1, 100])
        np.testing.assert_array_equal(heights, expected)

    def test_local_grade_updates_match_full_tile_with_repeated_constraints(self):
        vertices, quads = lattice(
            np.arange(30), np.arange(14), lambda xy: 0.03 * xy[:, 0] - 0.07 * xy[:, 1]
        )
        mesh = GradeMesh(vertices, quads)
        faces, xy = mesh.faces, vertices[:, :2]
        gradients = _face_gradients(xy, faces, vertices[:, 2])
        violations = np.zeros(len(quads), dtype=bool)
        violations[[0, 29 * 6 + 13, len(quads) - 1]] = True
        patches = list(_patches(vertices, quads, violations, (), support_m=2))
        self.assertEqual(len(patches), 3)
        border = ((xy == mesh.bounds[0]) | (xy == mesh.bounds[1])).any(axis=1)
        for region in patches:
            selected = region.contains(np.arange(len(faces)))
            np.testing.assert_array_equal(region.rows, np.flatnonzero(selected))
            expected = border.copy()
            expected[faces[~selected]] = True
            # Heading and crossfall constraints repeat the same triangles.
            rows = np.tile(faces[region.rows], (3, 1))
            nodes, local = np.unique(rows, return_inverse=True)
            fixed = region.pinned(mesh.incidence, nodes, local.reshape(-1, 3))
            np.testing.assert_array_equal(fixed, expected[nodes])
            self.assertTrue((~fixed).any())
            vertices[nodes[~fixed], 2] += 0.25
            region.refresh(vertices, faces, gradients)
            np.testing.assert_array_equal(gradients, _face_gradients(xy, faces, vertices[:, 2]))

    def test_pavement_strips_retain_bends_holes_and_tangent_faces(self):
        axis = np.arange(65) + 1e6
        mesh = GradeMesh(*lattice(axis, axis, np.zeros((65, 65))))
        origin = axis[0]
        angle = shapely.LineString(np.array([(0, 0), (20, 36), (64, 64)]) + origin)
        across = shapely.LineString(np.array([(0, 64), (64, 0)]) + origin)
        ring = shapely.box(origin, origin, origin + 64, origin + 64)
        bed = np.array([
            angle.buffer(1), across.buffer(2), ring.difference(ring.buffer(-2)),
            shapely.Polygon(), shapely.Point(origin, origin),
        ])
        expected = mesh.index.query(bed, "intersects")[1]

        def check():
            hits = pavement_faces(mesh.index, bed, mesh.triangles)
            np.testing.assert_array_equal(np.sort(hits), np.sort(expected))

        check()
        with patch("outshine.architecture.transport.grade_constraints.bounded_pairs", return_value=None):
            check()
        self.assertEqual(len(pavement_faces(mesh.index, bed[:0], mesh.triangles)), 0)

    def test_walk_filter_keeps_diagonals_tangencies_and_forks(self):
        axis = np.arange(33) + 1e7
        mesh = GradeMesh(*lattice(axis, axis, np.zeros((33, 33))))
        tags = {"class": "path", "subclass": "footway", "surface": "asphalt", "width": 2}
        width = at_grade_width(tags)
        paths = [
            [(-5, i), (37, i + 16)] for i in range(-12, 5)
        ] + [
            [(0, 0), (-10, 0)],
            [(0, 0), (0, -10)],
            [(0, 0), (10, 10)],
            [(10, 10), (0, 0)],
            [(20, 32 + width / 2), (30, 32 + width / 2)],
            [(40, 40), (41, 41)],
        ]
        line = shapely.multilinestrings(np.asarray(paths) + axis[0])
        features = [("transportation", line, tags)]
        expected = np.unique(corridor_faces(mesh.index, [line], width)[0])
        forks = mesh.index.query(shapely.Point(axis[0], axis[0]), predicate="intersects")

        def check():
            contacts, joints = _walk_contacts(mesh, features)
            np.testing.assert_array_equal(contacts, expected)
            np.testing.assert_array_equal(joints, forks)

        check()
        with patch(
            "outshine.architecture.transport.grade_constraints.bounded_pairs",
            return_value=None,
        ) as pairs:
            check()
            pairs.assert_called_once()

    def test_disjoint_walks_do_not_grade_the_gap_between_them(self):
        paths = (
            shapely.MultiLineString([[(0, 0), (2, 0)], [(8, 0), (8, 2)]]),
            shapely.LineString([(0, 5), (2, 5)]),
        )
        index = shapely.STRtree(
            shapely.points([(1, 0), (5, 0), (8, 1), (1, 6), (1, 1)])
        )
        faces, headings, owners = corridor_faces(index, paths, (1, 3))
        np.testing.assert_array_equal(faces, [0, 2, 3])
        np.testing.assert_array_equal(owners, [0, 0, 1])
        np.testing.assert_allclose(headings, [[1, 0], [0, 1], [1, 0]])

    def test_transition_releases_only_its_own_terrain_at_a_shared_node(self):
        ground = shapely.LineString([(0, 0), (10, 0)])
        route = shapely.LineString([(50, 0), (10, 0)])
        tags = {"class": "busway", "layer": 1}
        features = [
            ("transportation", ground, {"class": "busway"}),
            ("transportation", route, tags),
            ("transportation", route, tags | {"brunnel": "bridge"}),
            ("transportation", shapely.LineString([(5, -8), (5, 8)]), tags),
            ("water", shapely.box(11, -1, 15, 1), {}),
        ]
        ((owner, mask, (arm, _, _)),) = layered_grade_contacts(features, 4.0)
        self.assertEqual(owner, 1)
        self.assertEqual(arm.coords[0], (10, 0))
        approach, deck, crossing, water = _reservations(features, joints={owner: mask})
        self.assertTrue(approach.disjoint(shapely.Point(12, 0)))
        self.assertTrue(approach.covers(shapely.Point(40, 0)))
        self.assertTrue(deck.covers(shapely.Point(12, 0)))
        self.assertTrue(crossing.covers(shapely.Point(5, 0)))
        self.assertTrue(water.covers(shapely.Point(12, 0)))

    def test_road_alignment_keeps_room_for_the_opposing_lane_and_sidewalk(self):
        lane = shapely.LineString([(0, 0), (120, 0)])
        opposite = shapely.LineString([(120, 6.0), (0, 6.0)])
        footway = shapely.LineString([(35, 0.3), (80, 0.3)])
        fitted = fit_roadside_alignment(lane, opposite, ((footway, 1.8),), 3.0)
        self.assertIsNotNone(fitted)
        self.assertEqual(fitted.coords[0], lane.coords[0])
        self.assertEqual(fitted.coords[-1], lane.coords[-1])
        self.assertGreaterEqual(fitted.distance(opposite), 3.0)
        self.assertGreaterEqual(fitted.distance(footway), 2.4)
        narrow = shapely.LineString([(120, 3.2), (0, 3.2)])
        self.assertIsNone(fit_roadside_alignment(lane, narrow, ((footway, 1.8),), 3.0))

    def test_mapped_width_and_lane_roles_are_shared_by_ground_and_bridge(self):
        road = {"class": "minor", "oneway": 1}
        motorcycle = road | {"lanes": "2", "motorcar": "no", "motorcycle": "yes"}
        for tags, width in (
            (road | {"lanes": "1"}, 2.75),
            (motorcycle, 2.5),
            (motorcycle | {"width": "1 m"}, 1.0),
            (motorcycle | {"width": "nan"}, 2.5),
            (motorcycle | {"hgv": "yes"}, 5.5),
            (road | {"lanes": "2", "motorcycle": "yes"}, 5.5),
        ):
            self.assertEqual(at_grade_width(tags), width)
            self.assertEqual(carriageway_width(tags | {"brunnel": "bridge"}), width)

    def test_regional_seam_can_reconstruct_the_clipped_terrain_planes(self):
        vertices, _ = lattice(
            [-2.0, -0.2, 1.4, 2.4],
            [-3.0, -1.0, 0.6, 2.6],
            lambda xy: xy[:, 0] * xy[:, 1] + xy[:, 1] ** 2,
        )
        samples = np.linspace(-1.0, 1.0, 51)
        east, north = boundary_stations(vertices, 1.0)
        for edge in (-1.0, 1.0):
            for axis, stations in ((0, north), (1, east)):

                def points(positions, fixed=axis, seam=edge):
                    pair = np.full((len(positions), 2), seam)
                    pair[:, 1 - fixed] = positions
                    return pair

                reference = terrain_height(vertices, points(samples))
                fitted = np.interp(
                    samples, stations, terrain_height(vertices, points(stations))
                )
                np.testing.assert_allclose(fitted, reference, rtol=0, atol=1e-9)

    def test_reservation_cells_include_small_polygons_holes_and_linear_contacts(self):
        source = SimpleNamespace(height=lambda p: np.zeros(len(p)))
        vertices, quads = terrain_grid(source, 3)
        polygon = shapely.box(-2.5, -1.8, 2, 1.7).difference(shapely.box(-1, -1, 1, 1))
        tiny = shapely.box(0.12, 0.12, 0.13, 0.13)
        line = shapely.LineString([(2.1, -1.4), (2.9, 1.9)])
        cells = shapely.polygons(vertices[quads, :2])
        expected = shapely.intersects(shapely.union_all([polygon, tiny, line]), cells)
        np.testing.assert_array_equal(
            _reserved_cells(vertices, quads, (polygon, tiny, line)), expected
        )

    def test_grade_patch_keeps_boundary_points_and_nested_reservations(self):
        source = SimpleNamespace(height=lambda p: np.zeros(len(p)))
        vertices, quads = terrain_grid(source, 5)
        subset = quads[::3]
        xy = vertices[subset, :2]
        point = shapely.Point(xy.reshape(-1, 2)[xy.reshape(-1, 2)[:, 0].argmax()])
        remote = shapely.box(100, 100, 200, 200)
        window = shapely.box(-1, -1, 1, 1)
        ring = shapely.box(-20, -20, 20, 20).difference(window)
        parts = shapely.GeometryCollection([shapely.MultiPolygon([ring, remote]), point])
        cells = shapely.polygons(xy)
        for shape in (remote, point, parts, window, shapely.GeometryCollection()):
            np.testing.assert_array_equal(
                _reserved_cells(vertices, subset, (shape,)), shapely.intersects(shape, cells),
            )
        self.assertEqual(_reserved_cells(vertices, quads[:0], (parts,)).size, 0)

    def test_rendered_road_and_shoulders_meet_at_the_fitted_height(self):
        tags = {"class": "secondary"}
        lane = shapely.LineString([(-20, 0), (20, 0)])
        source = SimpleNamespace(
            height=lambda p: 2.0 * np.maximum(1.0 - (p[:, 0] / 7) ** 2, 0.0),
            features=[("transportation", lane, tags)],
        )
        vertices, quads = terrain_grid(source, 24)
        result = fit_road_grades(
            vertices,
            quads,
            {0.12: lane.buffer(ROAD_WIDTH["secondary"] / 2)},
            shapely.Polygon(),
        )
        source.road_terrain = SimpleNamespace(grid=lambda _: (result.vertices, quads))
        product = assemble(source, 16)
        self.assertLess(support_height(product["road"], (0, 0)).max(), 1.5)
        self.assertLessEqual(
            np.max(abs(np.asarray(product["ground"][0])[:, :2])), 16.000001
        )
        wider = assemble(source, 19)
        for x in (-5, 0, 5):
            for edge in (-ROAD_WIDTH["secondary"] / 2, ROAD_WIDTH["secondary"] / 2):
                road = support_height(product["road"], (x, edge))
                soil = support_height(product["ground"], (x, edge))
                self.assertAlmostEqual(road.max(), soil.max(), places=7)
                self.assertAlmostEqual(
                    road.max(), support_height(wider["road"], (x, edge)).max(), places=7
                )

    def test_landing_grades_the_straight_run_up_to_a_protected_crossing(self):
        axis = shapely.LineString([(-32, 0), (72, 0)])
        landing = SimpleNamespace(
            rim=np.array([0.0, -2.75]), direction=np.array([0.0, 1.0])
        )
        x = np.arange(-36, 78, 1.5)
        ground = BridgeGround(
            SimpleNamespace(), *lattice(x, x, lambda xy: xy[:, 1] * 0.3)
        )
        crossing = shapely.box(50, -4, 52, 4)
        for fixed, distance in (([], 49), ([crossing], 25)):
            bench = landing_bench(
                ground,
                landing,
                [(axis, 5.5, 0.16, None)],
                route_area(axis, 5.5),
                shapely.STRtree(fixed),
                (),
                ground.extent,
            )
            mesh = bench.mesh
            sample = indexed_surface_elevations((mesh.vertices, mesh.triangles))
            xy = np.column_stack((np.full(51, distance), np.linspace(-2.75, 2.75, 51)))
            z = sample(xy)
            self.assertAlmostEqual(z[0], -2.75 * 0.3)
            self.assertLessEqual(
                max(abs(np.diff(z))) / 0.11, ROAD_CROSSFALL_LIMIT + 1e-7
            )
            if fixed:
                self.assertTrue(bench.footprint.disjoint(crossing))

    def test_outer_corner_constrains_both_road_directions(self):
        axis = shapely.LineString([(-12, 0), (0, 0), (0, 12)])
        area = route_area(axis, 5.5)
        corner = shapely.Point(1, -1)
        for line in (axis, axis.reverse()):
            bands, directions = _road_bands(line, 5.5, area)
            frames = directions[shapely.contains(bands, corner)]
            self.assertEqual({tuple(abs(row)) for row in frames}, {(1, 0), (0, 1)})

    def test_landing_holds_the_entrance_and_grades_beyond_a_gentle_bend(self):
        x = np.arange(-42, 87, 1.5)
        ground = BridgeGround(
            SimpleNamespace(), *lattice(x, x, lambda xy: xy[:, 1] * 0.23)
        )
        landing = SimpleNamespace(
            rim=np.array([0.0, -2.75]), direction=np.array([0.0, 1.0])
        )
        for turn in (-4, 4):
            axis = shapely.LineString([(-24, 0), (34, 0), (65, turn)])
            pavement = route_area(axis, 5.5).buffer(PAVEMENT_EDGE_MARGIN_M)
            direction = np.array([31.0, turn])
            direction /= np.linalg.norm(direction)
            across = direction[::-1] * [1, -1]
            centre = np.array([34, 0]) + 4 * direction
            section = centre + np.linspace(-2.74, 2.74, 51)[:, None] * across
            for line in (axis, axis.reverse()):
                bench = landing_bench(
                    ground,
                    landing,
                    [(line, 5.5, 0.16, None)],
                    pavement,
                    shapely.STRtree([]),
                    (),
                    ground.extent,
                )
                mesh = bench.mesh
                sample = indexed_surface_elevations((mesh.vertices, mesh.triangles))
                entrance = landing.rim + np.array([[-1, 0], [0, 0], [1, 0]])
                np.testing.assert_allclose(sample(entrance), ground.height(entrance))
                crossfall = np.max(abs(np.diff(sample(section)))) * 50 / 5.48
                self.assertLessEqual(crossfall, ROAD_CROSSFALL_LIMIT + 1e-6)

    def test_street_landing_keeps_a_fixed_crossing_and_tram_clear(self):
        axis = shapely.LineString([(-40, 0), (40, 0)])
        street = route_area(axis, 5.5)
        landing = SimpleNamespace(
            rim=np.array([0.0, -2.75]), direction=np.array([0.0, 1.0])
        )
        x = np.arange(-45, 46, 1.5)
        data = lattice(x, x, lambda xy: xy[:, 1] * 0.3)
        ground = BridgeGround(SimpleNamespace(), *data)

        def fit(fixed=()):
            return landing_bench(
                ground,
                landing,
                [(axis, 5.5, 0.16, None)],
                street,
                shapely.STRtree(fixed),
                (),
                ground.extent,
            )

        self.assertIsNotNone(fit())
        self.assertIsNone(fit((shapely.box(2, -4, 4, 4),)))
        ground.source.street_tram_lines = (axis,)
        self.assertIsNone(fit())

    def test_road_bench_preserves_excluded_path_and_joins_the_native_slope(self):
        axis = shapely.LineString([(-20, 0), (20, 0)])
        path = shapely.LineString([(13, 6), (13, 15)])
        source = SimpleNamespace(
            height=lambda xy: 0.04 * xy[:, 0] + 0.24 * xy[:, 1],
            features=[
                ("transportation", axis, {"class": "minor"}),
                ("transportation", path, {"class": "path", "subclass": "footway"}),
            ],
        )
        vertices, quads = lattice(
            np.arange(-40, 42, 2), np.arange(-35, 37, 2), source.height
        )
        source.road_terrain = SimpleNamespace(grid=lambda _: (vertices, quads))
        product = assemble(source, 30)
        self.assertEqual(len(product.architecture.road_benches), 1)
        patch = product.architecture.road_benches[0]
        self.assertTrue(patch.footprint.intersects(axis))
        self.assertLessEqual(patch.footprint.intersection(path).length, 2e-6)
        pavement = indexed_surface_elevations(product.ground_pavement("road"))
        east = np.linspace(-18, 1, 20)
        left, right = (pavement(np.c_[east, np.full(len(east), y)]) for y in (-1, 1))
        self.assertTrue(np.isfinite(np.r_[left, right]).all())
        self.assertLessEqual(np.max(abs(left - right)) / 2, ROAD_CROSSFALL_LIMIT + 1e-6)
        edge = shapely.get_coordinates(patch.footprint.boundary)
        patch_height = indexed_surface_elevations(
            (patch.mesh.vertices, patch.mesh.triangles)
        )
        np.testing.assert_allclose(
            patch_height(edge), source.height(edge), atol=2e-6, rtol=0
        )

    def test_bench_clearance_keeps_openings_when_a_hole_collapses(self):
        frame = RoadFrame(np.array([20.0, 40.0]), np.ones(2))
        island = shapely.box(20, 40, 30, 50)
        opening = shapely.box(25, 45, 29, 49)
        tiny = shapely.box(21, 41, 21.0000001, 41.0000001)
        occupied = island.difference(opening).difference(tiny)
        self.assertTrue(occupied.is_valid)
        self.assertFalse(shapely.transform(occupied, frame.from_view).is_valid)
        local = frame.reservations(occupied)
        self.assertTrue(local.is_valid)
        expected = shapely.box(0, 0, 10, 10).difference(shapely.box(5, 5, 9, 9))
        with np.errstate(invalid="raise"):
            self.assertTrue(local.buffer(1.8).equals(expected.buffer(1.8)))

    def test_bench_clearance_keeps_a_collapsed_obstacle(self):
        frame = RoadFrame(np.zeros(2), np.ones(2))
        narrow = shapely.box(1, 1, 1.0000001, 4)
        obstacle = frame.reservations(narrow)
        self.assertTrue(obstacle.is_valid)
        self.assertTrue(obstacle.buffer(1).covers(shapely.box(0, 1, 2, 4)))

    def test_embedded_track_and_road_share_the_fitted_bench(self):
        road = shapely.LineString([(-20, 0), (20, 0)])
        routes = ((road, {"class": "minor"}),)
        pavement = route_area(road, ROAD_WIDTH["minor"])
        track = shapely.LineString([(-35, 1), (35, 1)])
        source = SimpleNamespace(
            height=lambda xy: 0.04 * xy[:, 0] + 0.24 * xy[:, 1],
            street_tram_lines=(track,),
        )
        ground = BridgeGround(
            source,
            *lattice(np.arange(-40, 42, 2), np.arange(-35, 37, 2), source.height),
        )
        [bench] = fit_road_benches(ground, routes, pavement, ())
        sample = indexed_surface_elevations((bench.mesh.vertices, bench.mesh.triangles))
        x = np.linspace(-14, 14, 113)

        def profile(y):
            return sample(np.c_[x, np.full_like(x, y)])

        left, right = (profile(1 + side * RAIL_HEAD_SPACING_M / 2) for side in (-1, 1))
        self.assertLessEqual(np.max(abs(left - right)), TRAM_CROSSLEVEL_M)
        for z in (left, right):
            self.assertLessEqual(np.max(abs(np.diff(z) / np.diff(x))), TRAM_GRADE_LIMIT)
        self.assertLessEqual(
            np.max(abs(profile(-2) - profile(2))) / 4, ROAD_CROSSFALL_LIMIT + 1e-6
        )
        edge = shapely.get_coordinates(bench.footprint.boundary)
        np.testing.assert_allclose(sample(edge), source.height(edge), atol=2e-6, rtol=0)
        source.street_tram_lines = (shapely.reverse(track),)
        [reverse] = fit_road_benches(ground, routes, pavement, ())
        np.testing.assert_allclose(
            reverse.mesh.vertices, bench.mesh.vertices, atol=1e-6, rtol=0
        )

    def test_both_hillside_streets_keep_their_grade_in_either_source_order(self):
        routes = [
            (shapely.LineString([(-20, y), (20, y)]), {"class": "minor"})
            for y in (-20, 20)
        ]
        pavement = shapely.union_all(
            [route_area(axis, ROAD_WIDTH["minor"]) for axis, _ in routes]
        )
        source = SimpleNamespace(height=lambda xy: 0.04 * xy[:, 0] + 0.24 * xy[:, 1])
        ground = BridgeGround(
            source,
            *lattice(np.arange(-40, 42, 2), np.arange(-60, 62, 2), source.height),
        )
        original = fit_road_benches(ground, routes, pavement, ())
        self.assertEqual(len(original), 2)
        repeated = fit_road_benches(ground, routes[::-1], pavement, ())
        for first, second in zip(original, repeated, strict=True):
            np.testing.assert_array_equal(first.mesh.vertices, second.mesh.vertices)

    def test_overhead_crossing_retains_previously_graded_road(self):
        axis = shapely.LineString([(-20, 0), (20, 0)])
        routes = ((axis, {"class": "minor"}),)
        pavement = route_area(axis, ROAD_WIDTH["minor"])
        source = SimpleNamespace(height=lambda xy: 0.04 * xy[:, 0] + 0.24 * xy[:, 1])
        vertices, quads = lattice(
            np.arange(-40, 42, 2), np.arange(-35, 37, 2), source.height
        )
        ground = BridgeGround(source, vertices, quads)
        (original,) = fit_road_benches(ground, routes, pavement, ())
        covered = original.footprint.intersection(pavement)
        contract = (RetainedRoadBench(original, covered),)
        overhead = shapely.box(-21, -10, 21, 10)
        self.assertEqual(fit_road_benches(ground, routes, pavement, (overhead,)), ())
        retained = available_road_benches(contract, pavement, ())
        (updated,) = fit_road_benches(
            ground, routes, pavement, (overhead,), retained=retained
        )
        self.assertIs(updated, original)
        pier = shapely.box(-1, -1, 1, 1)
        self.assertEqual(available_road_benches(contract, pavement, (pier,)), ())
        self.assertEqual(
            available_road_benches(contract, pavement.difference(pier), ()), ()
        )

    def test_road_bench_extends_through_the_steep_approach(self):
        def height(xy):
            x, y = xy.T
            bank = 0.13 * np.clip(1 - ((x - 14) / 37) ** 8, 0, 1)
            peak = 0.08 * np.exp(-(((x - 2) / 6) ** 2))
            return 0.03 * x + (0.04 + bank + peak) * y

        road = shapely.LineString([(-65, 0), (75, 0)])
        source = SimpleNamespace(
            height=height,
            features=[("transportation", road, {"class": "minor"})],
        )
        vertices, quads = lattice(np.arange(-90, 92, 2), np.arange(-65, 67, 2), height)
        source.road_terrain = SimpleNamespace(grid=lambda _: (vertices, quads))
        product = assemble(source, 80)
        sample = indexed_surface_elevations(product.ground_pavement("road"))
        east = np.arange(-30, 55)
        left, right = (np.c_[east, np.full(len(east), y)] for y in (-1, 1))
        self.assertGreater(np.max(abs(height(left) - height(right))) / 2, 0.2)
        self.assertLessEqual(
            np.max(abs(sample(left) - sample(right))) / 2, ROAD_CROSSFALL_LIMIT + 1e-6
        )

    def test_window_edge_keeps_the_same_embedded_track_height(self):
        def height(xy):
            x, y = xy.T
            return 0.04 * x + (0.04 + 0.18 * np.maximum(1 - (x / 20) ** 2, 0)) * y

        def grid(bounds):
            west, south, east, north = bounds
            return lattice(
                np.arange(np.floor(west), np.ceil(east) + 1),
                np.arange(np.floor(south), np.ceil(north) + 1),
                height,
            )

        axis = shapely.LineString([(-40, 0), (40, 0)])
        track = shapely.LineString([(-40, 1), (40, 1)])
        source = SimpleNamespace(
            height=height,
            street_tram_lines=(track,),
            road_terrain=SimpleNamespace(grid_for_bounds=grid),
        )
        road = route_area(axis, ROAD_WIDTH["minor"])
        x = np.linspace(-12, 5, 86)
        samples = np.c_[x, np.full_like(x, 1 + RAIL_HEAD_SPACING_M / 2)]

        def profile(east):
            ground = BridgeGround(source, *grid((-60, -20, east, 20)))
            window = shapely.box(-60, -20, east, 20)
            [patch] = fit_road_benches(
                ground,
                ((axis, {"class": "minor"}),),
                road.intersection(window),
                (),
                window=window,
            )
            mesh = patch.mesh
            self.assertLessEqual(mesh.vertices[:, 0].max(), east)
            return indexed_surface_elevations((mesh.vertices, mesh.triangles))(samples)

        complete = profile(60)
        self.assertTrue(np.isfinite(complete).all())
        self.assertGreater(np.max(abs(complete - height(samples))), 0.1)
        np.testing.assert_allclose(profile(5), complete, atol=1e-6, rtol=0)

    def test_road_bench_fits_where_a_connected_axis_runs_beyond_available_terrain(self):
        def height(xy):
            x, y = xy.T
            return (0.04 + 0.18 * np.maximum(1 - (x / 20) ** 2, 0)) * y

        def unavailable(_):
            raise ValueError("terrain outside the loaded window")

        vertices, quads = lattice(np.arange(-54, 55, 2), np.arange(-24, 25, 2), height)
        ground = BridgeGround(SimpleNamespace(height=unavailable), vertices, quads)
        axis = shapely.LineString([(-20, 0), (90, 0)])
        tags = {"class": "minor"}
        pavement = axis.buffer(ROAD_WIDTH["minor"] / 2).intersection(ground.extent)
        (bench,) = fit_road_benches(ground, ((axis, tags),), pavement, ())
        self.assertTrue(ground.extent.covers(bench.footprint))
        sample = indexed_surface_elevations((bench.mesh.vertices, bench.mesh.triangles))
        left, right = sample(np.array([(0.0, -1.0), (0.0, 1.0)]))
        self.assertLessEqual(abs(left - right) / 2, ROAD_CROSSFALL_LIMIT + 1e-6)

    def test_world_lattice_has_the_same_support_in_shifted_views(self):
        geo = np.array([[0.0009, 0.0012], [-0.0003, 0.0006], [0.0012, -0.0002]])
        world_height = lambda lat, lon: 300 + 2 * np.sin(lat * 500) + np.cos(lon * 600)
        observations = []
        for lon, lat, radius in (
            (0, 0, 155),
            (0.0002, 0.0003, 201),
            (0.001, 0.0005, 160),
        ):
            metres = metres_at(lat)
            project = partial(local_metric, origin=(lon, lat), metres=metres)
            keys = terrain_tiles(lat, lon, radius)
            source = SimpleNamespace(
                lat=lat,
                lon=lon,
                metres=metres,
                metric=project,
                datum=world_height(lat, lon),
                metric_features=lambda *args, **kwargs: (),
                dem=SimpleNamespace(
                    sample_with_zoom=lambda y, x, **options: (world_height(y, x), None)
                ),
            )
            terrain = RoadTerrain(
                source, {(14, x >> 2, y >> 2): {} for _, x, y in keys}
            )
            vertices, _ = terrain.grid(radius)
            observations.append(
                terrain_height(vertices, project(*geo.T)) + source.datum
            )
        for observed in observations[1:]:
            np.testing.assert_allclose(observed, observations[0], rtol=0, atol=1e-9)

    def test_world_lattice_joins_the_antimeridian(self):
        lon, lat = 179.9997, 0
        scale = metres_at(lat)
        project = partial(local_metric, origin=(lon, lat), metres=scale)

        def elevation(y, x, **options):
            self.assertTrue((np.abs(x) < 180.0).all())
            return 300 + 2 * np.sin(np.deg2rad(x)), None

        source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=scale,
            metric=project,
            datum=300,
            metric_features=lambda *args, **kwargs: (),
            dem=SimpleNamespace(sample_with_zoom=elevation),
        )
        keys = terrain_tiles(lat, lon, 80)
        terrain = RoadTerrain(source, {(14, x >> 2, y >> 2): {} for _, x, y in keys})
        vertices, _ = terrain.grid(80)
        xy = project(np.array([179.9998, 180.0, -179.9998]), np.zeros(3))
        expected = 2 * np.sin(np.deg2rad([179.9998, 180.0, -179.9998]))
        np.testing.assert_allclose(terrain_height(vertices, xy), expected, atol=1e-9)

        available = {key for key in keys if key[2] < 1 << (key[0] - 1)}
        fetch = terrain._tile
        with patch.object(
            terrain,
            "_tile",
            side_effect=lambda key: fetch(key) if key in available else None,
        ) as request:
            self.assertIsNone(terrain.grid(80))
            request.reset_mock()
            corridor, _ = terrain.grid_for_bounds((10, 5, 65, 20))
        self.assertEqual({args[0] for args, _ in request.call_args_list}, available)
        self.assertEqual(len(request.call_args_list), 2)
        xy[:, 1] = 12
        np.testing.assert_array_equal(
            terrain_height(corridor, xy), terrain_height(vertices, xy)
        )

    def test_steep_connected_pavement_uses_one_surface_with_fixed_terrain_edges(self):
        vertices, quads = lattice(
            np.arange(-24, 25),
            np.arange(-16, 17),
            lambda p: 2.0 * np.maximum(1.0 - (p[:, 0] / 7) ** 2, 0.0),
        )
        road = shapely.box(-12, -2.5, 12, 2.5).union(shapely.box(-2.5, -8, 2.5, 8))
        result = fit_road_grades(vertices, quads, {0.12: road}, shapely.Polygon())
        self.assertGreater(np.max(abs(result.vertices[:, 2] - vertices[:, 2])), 0.5)
        self.assertGreater(len(result.faces), 0)
        self.assertEqual(result.unresolved_faces, 0)
        xy = vertices[:, :2]
        boundary = (abs(xy) == [24, 16]).any(axis=1)
        np.testing.assert_array_equal(result.vertices[boundary], vertices[boundary])
        np.testing.assert_array_equal(result.vertices[:, :2], xy)
        grades = _face_gradients(xy, result.faces, result.vertices[:, 2])
        self.assertTrue(np.all(np.linalg.norm(grades, axis=1) <= result.limits + 1e-7))

    def test_grading_a_short_ridge_keeps_the_uphill_road_monotone(self):
        vertices, quads = lattice(
            np.arange(-32, 33, 2),
            np.arange(-18, 19, 2),
            lambda p: 0.04 * p[:, 0] + np.maximum(1 - abs(p[:, 0]) / 4, 0),
        )
        road = shapely.box(-18, -3, 18, 3)
        fit = fit_road_grades(vertices, quads, {0.12: road}, ())
        self.assertEqual(fit.unresolved_faces, 0)
        heights = fit.vertices[vertices[:, 1] == 0, 2]
        self.assertTrue(np.all(np.diff(heights) > 0))

    def test_road_axis_can_correct_crossfall_below_the_longitudinal_limit(self):
        vertices, quads = lattice(
            np.arange(-32, 33),
            np.arange(-18, 19),
            lambda xy: 0.02 * xy[:, 0] + 0.13 * xy[:, 1],
        )
        axis = shapely.LineString([(-12, 0), (12, 0)])
        pavement = axis.buffer(3)
        limit = 0.16
        prior = fit_road_grades(vertices, quads, {limit: pavement}, ())
        self.assertIs(prior.vertices, vertices)
        fitted = fit_road_grades(
            vertices, quads, {limit: pavement}, (), axes=((axis, 6, limit),)
        )
        self.assertEqual(fitted.unresolved_faces, 0)
        self.assertGreater(len(fitted.faces), 0)
        gradients = _face_gradients(
            vertices[:, :2], fitted.faces, fitted.vertices[:, 2]
        )
        self.assertLessEqual(abs(gradients[:, 0]).max(), limit + 1e-7)
        self.assertLessEqual(abs(gradients[:, 1]).max(), ROAD_CROSSFALL_LIMIT + 1e-7)

    def test_junction_sheds_crossfall_without_flattening_the_whole_approach(self):
        vertices, quads = lattice(
            np.arange(-36, 37, 2),
            np.arange(-36, 37, 2),
            lambda xy: 0.07 * xy[:, 0],
        )
        streets = (
            shapely.LineString([(-36, 0), (36, 0)]),
            shapely.LineString([(0, -36), (0, -0.5)]),
            shapely.LineString([(-20, -20), (0, 0)]),
        )
        road = shapely.union_all(shapely.buffer(streets, 3))
        fitted = []
        for lines in (streets, tuple(line.reverse() for line in streets[::-1])):
            fit = fit_road_grades(
                vertices,
                quads,
                {0.12: road},
                (),
                axes=tuple((line, 6, 0.12) for line in lines),
            )
            self.assertEqual(fit.unresolved_faces, 0)
            height = indexed_surface_elevations(
                (fit.vertices, terrain_triangles(quads))
            )
            z = height(np.array([[-1, 0], [1, 0], [28, 0], [30, 0]]))
            self.assertLess(abs(z[1] - z[0]) / 2, 0.026)
            self.assertAlmostEqual((z[3] - z[2]) / 2, 0.07, places=3)
            fitted.append(fit.vertices)
        np.testing.assert_allclose(*fitted, atol=1e-6)

    def test_sidehill_cut_keeps_a_walk_fork_off_the_road_bank(self):
        vertices, quads = lattice(
            np.arange(-32, 33, 2),
            np.arange(-24, 25, 2),
            lambda xy: 0.35 * np.minimum(xy[:, 1], 6),
        )
        axis = shapely.LineString([(-32, 0), (32, 0)])
        road = axis.buffer(3)
        path = shapely.MultiLineString(
            [[(-16, 7), (0, 7)], [(0, 7), (16, 7)], [(0, 7), (0, 17)]]
        )
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        args = (vertices, quads, {0.12: road}, ())
        axes = ((axis, 6, 0.12),)
        before = fit_road_grades(*args, axes=axes)
        after = fit_road_grades(
            *args, axes=axes, features=(("transportation", path, tags),)
        )
        faces = terrain_triangles(quads)
        xy = vertices[:, :2]
        panels = shapely.polygons(xy[faces])
        fixed = faces[shapely.intersects(panels, road)]
        np.testing.assert_array_equal(before.vertices[fixed], after.vertices[fixed])
        turn = shapely.box(-2, 6.1, 2, 7.9)
        walk = faces[shapely.intersects(panels, turn)]
        grades = _face_gradients(xy, walk, after.vertices[:, 2])
        self.assertLessEqual(np.linalg.norm(grades, axis=1).max(), 0.08 + 1e-7)

    def test_junction_earthworks_do_not_turn_a_cycleway_into_a_bank(self):
        vertices, quads = lattice(
            np.arange(-36, 37, 2),
            np.arange(-36, 37, 2),
            lambda xy: 0.07 * xy[:, 0],
        )
        streets = (
            shapely.LineString([(-36, 0), (36, 0)]),
            shapely.LineString([(0, -36), (0, -0.5)]),
        )
        path = shapely.LineString([(-24, -8), (24, -8)])
        tags = {"class": "path", "subclass": "cycleway", "surface": "paved"}
        fit = fit_road_grades(
            vertices,
            quads,
            {0.12: shapely.union_all(shapely.buffer(streets, 3))},
            (),
            axes=tuple((line, 6, 0.12) for line in streets),
            features=(("transportation", path, tags),),
        )
        self.assertEqual(fit.unresolved_faces, 0)
        faces = terrain_triangles(quads)
        panels = shapely.polygons(vertices[faces, :2])
        grades = np.linalg.norm(
            _face_gradients(vertices[:, :2], faces, fit.vertices[:, 2]), axis=1
        )
        self.assertLessEqual(
            grades[shapely.intersects(panels, path.buffer(0.9))].max(), 0.08 + 1e-7
        )
        self.assertLessEqual(
            grades[shapely.intersects(panels, shapely.Point(0, 0))].max(), 0.025 + 1e-7
        )

    def test_disconnected_roads_sharing_coarse_triangles_keep_their_grades(self):
        vertices, quads = lattice(
            np.arange(-40, 41, 8), np.arange(-40, 41, 8), lambda xy: 0.07 * xy[:, 0]
        )
        roads = (
            shapely.LineString([(-24, 1), (24, 1)]),
            shapely.LineString([(0, 7), (0, 24)]),
        )
        fit = fit_road_grades(
            vertices,
            quads,
            {0.12: shapely.union_all(shapely.buffer(roads, 2))},
            (),
            axes=tuple((line, 4, 0.12) for line in roads),
        )
        self.assertIs(fit.vertices, vertices)

    def test_lateral_ramp_grade_improves_despite_fixed_cross_street_ends(self):
        vertices, quads = lattice(
            np.arange(-36, 37, 4),
            np.arange(-36, 37, 4),
            lambda xy: 0.2 * np.clip(xy[:, 1], -16, 4),
        )
        ramp = shapely.LineString([(-36, 0), (36, 0)])
        street = shapely.LineString([(0, -36), (0, 36)])
        fit = fit_road_grades(
            vertices,
            quads,
            {0.085: ramp.buffer(3.5), 0.1: street.buffer(3.5)},
            (),
            axes=((ramp, 7, 0.085), (street, 7, 0.1)),
        )
        height = indexed_surface_elevations((fit.vertices, terrain_triangles(quads)))
        stations = np.arange(-24, 25, 4)
        samples = np.array([(x, y) for x in stations for y in (-1.75, 1.75)])
        lanes = height(samples).reshape(-1, 2)
        self.assertTrue(np.isfinite(lanes).all())
        crossfall = np.abs(lanes[:, 1] - lanes[:, 0]) / 3.5
        self.assertLessEqual(crossfall.max(), ROAD_CROSSFALL_LIMIT + 1e-7)
        pinned = (np.abs(vertices[:, :2]) == 36).any(axis=1)
        np.testing.assert_array_equal(fit.vertices[pinned], vertices[pinned])
        self.assertGreater(fit.unresolved_faces, 0)

    def test_steep_sidehill_moves_crossfall_into_banks_with_fixed_tile_edges(self):
        vertices, quads = lattice(
            np.arange(-60, 61, 4),
            np.arange(-28, 29, 4),
            lambda xy: 0.04 * xy[:, 0] + 0.95 * xy[:, 1],
        )
        axis = shapely.LineString([(-60, 0), (60, 0)])
        road = axis.buffer(3)
        fit = fit_road_grades(
            vertices, quads, {0.12: road}, (), axes=((axis, 6, 0.12),)
        )
        xy = vertices[:, :2]
        border = (abs(xy) == [60, 28]).any(axis=1)
        np.testing.assert_array_equal(vertices[border], fit.vertices[border])
        self.assertGreater(fit.unresolved_faces, 0)
        faces = terrain_triangles(quads)
        interior = np.max(abs(xy[faces, 0]), axis=1) <= 20
        interior &= shapely.intersects(shapely.polygons(xy[faces]), road)
        grades = _face_gradients(xy, faces[interior], fit.vertices[:, 2])
        self.assertLessEqual(abs(grades[:, 1]).max(), ROAD_CROSSFALL_LIMIT + 1e-7)
        self.assertLessEqual(abs(grades[:, 0]).max(), 0.12 + 1e-7)
        movement = fit.vertices[:, 2] - vertices[:, 2]
        self.assertGreater(movement.max(), 1)
        self.assertLess(movement.min(), -1)

    def test_steep_through_road_improves_even_when_boundary_grades_cannot_fit(self):
        vertices, quads = lattice(
            np.arange(-32, 33),
            np.arange(-10, 11),
            lambda xy: 0.18 * xy[:, 0] + 1.1 * np.sin(xy[:, 0] * np.pi / 11),
        )
        road = shapely.box(-32, -2.5, 32, 2.5)
        limit = 0.12
        result = fit_road_grades(vertices, quads, {limit: road}, ())
        xy = vertices[:, :2]
        boundary = (abs(xy) == [32, 10]).any(axis=1)
        np.testing.assert_array_equal(result.vertices[boundary], vertices[boundary])
        panels = terrain_triangles(quads)
        panels = panels[shapely.intersects(shapely.polygons(xy[panels]), road)]
        before, after = (
            np.linalg.norm(_face_gradients(xy, panels, points[:, 2]), axis=1)
            for points in (vertices, result.vertices)
        )
        self.assertGreater(result.unresolved_faces, 0)
        self.assertLess(result.unresolved_faces, (before > limit + 1e-7).sum())
        self.assertTrue(np.all(after <= np.maximum(before, limit) + 1e-7))
        self.assertLess(
            np.maximum(after - limit, 0).sum(), np.maximum(before - limit, 0).sum()
        )

    def test_existing_structure_contacts_keep_their_elevation(self):
        terrain = SimpleNamespace(height=lambda p: p[:, 0] * 0.32)
        vertices, quads = terrain_grid(terrain, 24)
        road = shapely.box(-20, -3, 20, 3)
        result = fit_road_grades(vertices, quads, {0.1: road}, road.buffer(2))
        np.testing.assert_array_equal(result.vertices, vertices)
        self.assertEqual(len(result.faces), 0)
        self.assertGreater(result.unresolved_faces, 0)
