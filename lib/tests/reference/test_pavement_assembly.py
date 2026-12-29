import unittest
from dataclasses import replace
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport import pavement_junction_fit as junction_fit
from outshine.architecture.transport import retained_bends, service_walks
from outshine.architecture.transport.bridge_junctions import BridgeJunction, patch_mesh
from outshine.architecture.transport.bridge_passages import Passage
from outshine.architecture.transport.crossing_approaches import _close_pavement_contacts
from outshine.architecture.transport.crossing_corridor import (
    has_short_observed_approach,
    observed_crossing_approaches,
)
from outshine.architecture.transport.crossing_drainage import (
    constrain_drainage,
    drain_walk,
)
from outshine.architecture.transport.crossing_grades import walking_grade_bands
from outshine.architecture.transport.graded_footways import _fit_profile, _fit_walk_lead
from outshine.architecture.transport.ground_crosswalks import (
    GroundCrosswalk,
    ground_crosswalks,
)
from outshine.architecture.transport.heights import (
    _face_gradients,
    _gradient_weights,
    surface_bends,
)
from outshine.architecture.transport.junction_grade_constraints import (
    GradeSubdivision,
    _vehicle_rows,
    junction_grade_constraints,
)
from outshine.architecture.transport.passage_approaches import _layouts, _side_links
from outshine.architecture.transport.passage_side_walks import (
    _apron,
    side_opening,
    side_return,
)
from outshine.architecture.transport.paved_walk_routes import (
    PavedWalkSurface,
    _continuous_panels,
    find_paved_walk,
    sparse_walk_sites,
)
from outshine.architecture.transport.pavement_assembly import join_profiled_pavement
from outshine.architecture.transport.pavement_junction_fit import (
    _solve as solve_junction_correction,
)
from outshine.architecture.transport.pavement_junction_fit import (
    _subdivision,
    fit_junction_crossing,
)
from outshine.architecture.transport.pavement_link_layouts import (
    _receiver_seats,
    pavement_link_layouts,
    restricted_walk_pavement,
)
from outshine.architecture.transport.pavement_links import (
    fit_pavement_link,
    minimum_tie_length,
)
from outshine.architecture.transport.pavement_paint import painted_carriageway
from outshine.architecture.transport.profile_junction_surface import (
    ProfileJunctionWindow,
)
from outshine.architecture.transport.ramp_grade_contacts import refit_ramp
from outshine.architecture.transport.receiving_walks import (
    ReceivingWalkLayout,
    _receiving_ports,
    _receiving_turn,
    fit_receiving_floor,
    receiving_fork,
    receiving_walk_layouts,
)
from outshine.architecture.transport.retained_bends import _bend_grid, _peak_projection
from outshine.architecture.transport.return_walks import (
    return_walk_sides,
    return_walks,
    transverse_returns,
)
from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    pavement_route_profile,
    pavement_seam_step,
    profile_grade,
    surface_index,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, SHOULDER_GRADE
from outshine.architecture.transport.service_walks import (
    _blocked_reach,
    _direct_walk,
    _next_seams,
    _terminal_layouts,
    service_walk_courses,
    service_walk_fits,
)
from outshine.architecture.transport.walk_approach_grades import approach_regrade
from outshine.architecture.transport.walk_end_alignment import realigned_walk_layouts
from outshine.architecture.transport.walk_runoff import fit_apron_runoff
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.route_sections import route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.drainage import (
    DrainagePath,
    added_ponding_depth,
    retained_drainage_outlet,
    retained_drainage_paths,
)
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    indexed_surface_elevations,
    replace_terrain_patch,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice
from outshine.terrain.wall_ground import WallGround
from outshine.world.crossing_contacts import install_service_walks
from outshine.world.geometry_products import LocalGeometry
from outshine.world.mesh import assemble
from scipy.sparse import csr_matrix, eye

from lib.tests.fixtures.infrastructure.grade_certificates import (
    audit_ties,
    contradiction,
    endpoint_change_mm,
    perpendicular_floor_bound,
    pinned_cut_bound,
    strip_expansion_mm2,
    transverse_run_bound,
    walk_run_bound,
)


def pavement(west, south, east, north, intercept=0.0):
    area = shapely.box(west, south, east, north)
    xy = shapely.get_coordinates(area)[:-1]
    return BridgeJunction(
        area, Mesh(np.c_[xy, intercept + 0.03 * xy[:, 0]], [[0, 1, 2], [0, 2, 3]])
    )


def road_finish(world, material):
    surfaces = [
        indexed_surface_elevations((vertices, faces))
        for name, vertices, faces in world.material_surfaces()
        if name == material
    ]
    return lambda xy: np.maximum.reduce([sample(xy) for sample in surfaces])


def retained_walk_crossing(rotation, *, neighbouring_crossing=False, cache=None):
    def height(xy):
        x, y = (xy @ rotation).T
        return 0.11 * x + 0.011 * y + 0.35 * np.clip((abs(y) - 5.5) / 2, 0, 1)

    def course(a, b):
        return shapely.LineString(np.asarray([a, b]) @ rotation.T)

    def walk(start, end, **tags):
        return (
            "transportation",
            course((0, start), (0, end)),
            {"class": "path", "subclass": "footway", "surface": "paved", **tags},
        )

    road = (
        "transportation",
        course((-32, 0), (32, 0)),
        {"class": "minor", "surface": "paved", "width": "5.5", "id": 10},
    )
    features = [road, walk(-23, 23, layer=-1, id=21), walk(-30, -23), walk(23, 30)]
    if neighbouring_crossing:
        features.extend(
            (
                (
                    "transportation",
                    course((1.5, -24.5), (29, -24.5)),
                    {"class": "minor", "surface": "paved", "width": "3.4", "id": 101},
                ),
                (
                    "transportation",
                    course((3.4, -30), (3.4, -18)),
                    {
                        "class": "path",
                        "subclass": "footway",
                        "surface": "paved",
                        "footway": "crossing",
                        "crossing": "marked",
                        "id": 102,
                    },
                ),
            )
        )
    return assemble(SimpleNamespace(height=height, features=features, partition_cache=cache), 34)


class PavementAssemblyTest(unittest.TestCase):
    def test_skew_side_return_receives_a_level_edge_on_a_sloping_walk(self):
        course = shapely.LineString([(-8, 8), (-8, 0), (8, 0)])
        link = shapely.LineString([(0, 0), (0.4, -10)])
        width = 1.8
        area = course.buffer(width / 2, cap_style="flat", join_style="mitre")
        xy = shapely.get_coordinates(shapely.box(-20, -20, 20, 20))[:-1]
        ground = Mesh(np.c_[xy, 0.017 * xy[:, 0]], np.array([[0, 1, 2], [0, 2, 3]]))
        walk = retained_bends.fit_retained_bend(
            course,
            area,
            width,
            course,
            shapely.LineString(course.coords[1:]),
            ground,
            ground,
            SHOULDER_GRADE,
            full_width=True,
            side_links=(link,),
        )
        self.assertIsNotNone(walk)
        seam = side_opening(link, area, width)
        self.assertGreater(seam.length, width)
        profile = pavement_edge_profile(walk, surface_index(walk), seam)
        self.assertGreater(len(profile.coords), 2)
        np.testing.assert_allclose(np.asarray(profile.coords)[:, 2], 0, atol=1e-10)

    def test_skew_walk_join_retains_the_full_width_at_an_off_centre_split(self):
        profile = np.array([[0.8, -0.9, -0.02], [0.9, 0, 0], [1, 0.9, 0.025]])
        edge = np.array([[1.8, -0.9], [1.8, 0.9]])
        floor = _apron(profile, edge, np.array([1, 0]), 1.0)
        self.assertIsNotNone(floor)
        v, f = floor.vertices, floor.triangles
        np.testing.assert_array_equal(v[:3], profile)
        np.testing.assert_array_equal(v[3:, :2], edge)
        self.assertEqual(v[3, 2], v[4, 2])
        self.assertAlmostEqual(shapely.area(shapely.polygons(v[f, :2])).sum(), 1.62)
        slopes = _face_gradients(v[:, :2], f, v[:, 2])
        self.assertLessEqual(abs(slopes[:, 0]).max(), 0.08)
        self.assertLessEqual(abs(slopes[:, 1]).max(), 0.02)

    def test_side_return_only_narrows_after_trying_both_sides(self):
        link = shapely.LineString([(0, 0), (10, 0)])
        area = shapely.box(-0.6, -4, 0.6, 4)
        faces = np.array([[0, 1, 2], [2, 3, 0]])
        xy = shapely.get_coordinates(area)[:-1]
        main = Mesh(np.c_[xy, xy[:, 1] * 0.01], faces)
        upper = Mesh(main.vertices + [10, 0, 3], faces)
        # Allow a 1.15 m pair, two 0.15 m guard strips and a wall clearance.
        wall = shapely.box(3.955, 1, 12, 30)
        road = shapely.box(-1, -30, 12, -1)

        def fit(reserved, surfaces=None):
            return side_return(link, area, main, 1.2, upper, reserved, surfaces or {})

        full = fit(wall)
        self.assertEqual(full.width_m, 1.2)
        self.assertLess(full.course.coords[2][1], 0)
        xy = shapely.get_coordinates(road)[:-1]
        surface = {"road": (np.c_[xy, np.zeros(4)], faces)}
        narrow = fit(wall, surface)
        self.assertAlmostEqual(narrow.width_m, 1.15)
        self.assertGreater(narrow.course.coords[2][1], 0)
        self.assertAlmostEqual(narrow.seam.length, 1.2)
        self.assertAlmostEqual(pavement_seam_step(main, narrow.floor, narrow.seam), 0)
        for option in (full, narrow):
            floor = option.floor
            faces = floor.triangles
            edges = np.vstack([faces[:, [i, i - 1]] for i in range(3)])
            unique, counts = np.unique(
                np.sort(edges, axis=1), axis=0, return_counts=True
            )
            rim = floor.vertices[unique[counts == 1], :2]
            self.assertAlmostEqual(
                shapely.length(shapely.linestrings(rim)).sum(), option.footprint.length
            )
        self.assertIsNone(fit(shapely.box(-2, -30, 14, 30)))
        self.assertIsNone(
            side_return(
                link,
                area,
                main,
                1.2,
                Mesh(upper.vertices - [0, 0, 3], upper.triangles),
                wall,
                {},
            )
        )

    def test_transverse_returns_keep_level_turns_and_minimal_reach(self):
        axis = shapely.LineString([(1, 2), (7, 10)])
        for levels in [(-3, 0), (2, -0.5)]:
            options = list(transverse_returns(axis, levels, 1.8))
            self.assertEqual(len(options), 2)
            for plan in options:
                self.assertTrue(plan.course.is_simple)
                self.assertTrue(plan.footprint.is_valid)
                self.assertTrue(
                    plan.footprint.buffer(1e-8).covers(
                        plan.course.buffer(0.4, cap_style="flat")
                    )
                )
                v, f = plan.floor.vertices, plan.floor.triangles
                edges = v[f[:, 1:]] - v[f[:, :1]]
                self.assertTrue((np.cross(edges[:, 0], edges[:, 1])[:, 2] > 0).all())
                self.assertAlmostEqual(
                    shapely.area(shapely.polygons(v[f, :2])).sum(), plan.footprint.area
                )
                sample = WallGround.from_triangles(v[f]).heights
                np.testing.assert_allclose(
                    sample(np.asarray(axis.coords)), levels, atol=1e-8
                )
                for corner in plan.course.coords[1:-1]:
                    ring = shapely.Point(corner).buffer(0.4).exterior
                    self.assertLess(np.ptp(sample(np.array(ring.coords))), 1e-8)
                self.assertAlmostEqual(0.0798 * plan.run_m, abs(levels[1] - levels[0]))
                self.assertAlmostEqual(plan.run_m, 2 * (plan.reach_m - 2.7) + 5.2)
        for levels in [(0, 0.8), (0, np.nan)]:
            self.assertFalse(list(transverse_returns(axis, levels, 1.8)))
        self.assertFalse(list(transverse_returns(axis, (0, 3), 4.0)))

    def test_return_walk_sides_leave_gates_open_and_require_ground(self):
        axis = shapely.LineString([(0, 0), (14, 0)])
        extent = shapely.box(-10, -10, 20, 10)
        plan = next(return_walks(axis, (-1, 2), 1.8, extent, shapely.Polygon()))
        corners = shapely.get_coordinates(extent)[:-1]
        ground = Mesh(np.c_[corners, np.zeros(4)], np.array([[0, 1, 2], [2, 3, 0]]))
        edges, heights = return_walk_sides(plan, ground)
        np.testing.assert_allclose(heights, 0, atol=1e-8)
        segments = shapely.linestrings(edges[:, :, :2])
        self.assertAlmostEqual(
            shapely.length(segments).sum(), plan.footprint.length - 3.6
        )
        for end in axis.coords:
            self.assertAlmostEqual(
                shapely.distance(segments, shapely.Point(end)).min(), 0.9
            )
        self.assertIsNone(
            return_walk_sides(plan, Mesh(ground.vertices, ground.triangles[:1]))
        )

    def test_return_walk_keeps_centre_levels_and_uses_minimum_setback(self):
        extent = shapely.box(-10, -10, 30, 30)
        axis = shapely.LineString([(1, 2), (9.4, 13.2)])
        for rise in [2.0, -2.9]:
            options = list(
                return_walks(axis, (1, 1 + rise), 1.8, extent, shapely.Polygon())
            )
            self.assertEqual(len(options), 2)
            for plan in options:
                self.assertTrue(plan.course.is_simple)
                self.assertTrue(plan.footprint.is_valid)
                self.assertTrue(
                    plan.footprint.buffer(1e-8).covers(
                        plan.course.buffer(0.4, cap_style="flat")
                    )
                )
                v, f = plan.floor.vertices, plan.floor.triangles
                e = v[f[:, 1:]] - v[f[:, :1]]
                self.assertTrue((np.cross(e[:, 0], e[:, 1])[:, 2] > 0).all())
                self.assertAlmostEqual(
                    shapely.area(shapely.polygons(v[f, :2])).sum(), plan.footprint.area
                )
                heights = WallGround.from_triangles(v[f]).heights(
                    np.asarray(axis.coords)
                )
                np.testing.assert_allclose(heights, [1, 1 + rise], atol=1e-8)
                if rise < 0:
                    self.assertGreater(plan.setback_m, 0)
                    self.assertAlmostEqual(plan.run_m * 0.0798, abs(rise))
                    self.assertLess((plan.run_m - 2e-6) * 0.0798, abs(rise))
                else:
                    self.assertEqual(plan.setback_m, 0)

    def test_return_walk_offsets_the_landing_around_a_neighbouring_walk(self):
        axis = shapely.LineString([(0, 0), (14, 0)])
        extent = shapely.box(-10, -10, 20, 10)
        blocked = shapely.box(-10, -10, 20, -1)
        levels = (0, 3)
        (compact,) = return_walks(axis, levels, 1.8, extent, blocked)
        x = compact.footprint.bounds[0]
        neighbour = shapely.box(x - 1, 1, x + 0.5, 1.8)
        self.assertTrue(compact.footprint.intersects(neighbour))
        (wider,) = return_walks(
            axis, levels, 1.8, extent, blocked, clear=neighbour.disjoint
        )
        self.assertTrue(wider.footprint.disjoint(neighbour))
        self.assertEqual(wider.run_m, compact.run_m)
        self.assertEqual(wider.setback_m, compact.setback_m)
        self.assertGreater(wider.course.length, compact.course.length)
        self.assertTrue(
            wider.footprint.covers(wider.course.buffer(0.4, cap_style="flat"))
        )
        self.assertEqual(wider.course.boundary, compact.course.boundary)

        # A wider neighbouring path reaches just into the shifted landing.
        path = shapely.box(x - 1, 1, x + 0.5, 2.15)
        self.assertTrue(wider.footprint.intersects(path))
        (offset,) = return_walks(
            axis, levels, 1.8, extent, blocked, clear=path.disjoint
        )
        self.assertTrue(offset.footprint.disjoint(path))
        self.assertEqual(offset.run_m, compact.run_m)
        self.assertEqual(offset.course.boundary, compact.course.boundary)
        self.assertTrue(
            offset.footprint.covers(offset.course.buffer(0.4, cap_style="flat"))
        )

    def test_return_walk_keeps_direct_path_and_reservations(self):
        axis = shapely.LineString([(0, 0), (14, 0)])
        extent = shapely.box(-10, -10, 20, 10)
        obstacle = shapely.box(3, 2, 4, 3)
        self.assertFalse(list(return_walks(axis, (0, 1), 1.8, extent, obstacle)))
        self.assertFalse(list(return_walks(axis, (0, np.nan), 1.8, extent, obstacle)))
        self.assertFalse(
            list(return_walks(axis, (0, 3), 1.8, shapely.box(0, -10, 20, 10), obstacle))
        )
        (plan,) = return_walks(axis, (0, 3), 1.8, extent, obstacle)
        self.assertLess(plan.footprint.centroid.y, 0)
        self.assertFalse(
            list(
                return_walks(
                    axis, (0, 3), 1.8, extent, obstacle.union(shapely.box(3, -3, 4, -2))
                )
            )
        )

    def test_passage_options_shorten_the_return_between_identical_contacts(self):
        axis = shapely.LineString([(0, 0), (14, 0)])
        extent = shapely.box(-12, -10, 40, 10)
        plan = next(return_walks(axis, (0, 3), 1.8, extent, shapely.Polygon()))
        courses = list(_layouts(plan, (38, 1), 1.8))
        self.assertGreater(len(courses), 2)
        self.assertTrue(np.all(np.diff(shapely.length(courses)) > 0))
        for course in courses:
            self.assertEqual(course.coords[0], (0.9, 0.0))
            self.assertEqual(course.coords[-2:], [(14.0, 0.0), (38.0, 1.0)])
        self.assertEqual(courses[-1].coords[1:-1], plan.course.coords[1:])

    def test_passage_landing_keeps_only_outgoing_public_side_contacts(self):
        leg = shapely.LineString([(0, 0), (12, 0)])
        side = shapely.LineString([(6, 4), (6, 0.1)])
        tags = {"class": "path", "subclass": "footway", "level": 0}
        routes = [
            (leg, tags),
            (side, tags),
            (side, tags | {"access": "private"}),
            (shapely.LineString([(0, 0), (0, 4)]), tags),
        ]
        self.assertEqual(list(_side_links(routes, leg, 1.8)), [side.reverse()])

    def test_fixed_contact_bound_counts_the_turn_and_allows_crossfall(self):
        xyz = np.array([[0, 0, 0], [3, 0, 0], [3, 4, 2], [0, 4, 2]], float)
        mesh = Mesh(xyz, np.array([[0, 1, 2], [0, 2, 3]]))
        path = shapely.LineString(xyz[:3, :2])
        self.assertEqual(endpoint_change_mm(mesh, path, 0.125, 0), 1125)
        self.assertEqual(endpoint_change_mm(mesh, path.reverse(), 0.125, 0), 1125)
        self.assertLess(endpoint_change_mm(mesh, path, 0.125, 0.125), 1125)
        self.assertEqual(endpoint_change_mm(mesh, path, 0.5, 0), 0)
        missing = shapely.LineString([(0, 0), (4, 4)])
        self.assertIsNone(endpoint_change_mm(mesh, missing, 0.125, 0))

    def test_failed_strict_bend_needs_a_contradiction_to_exclude_it(self):
        xy = np.array([[0, 0], [1, 0], [0, 1]], float)
        area = shapely.Polygon(xy)
        with (
            patch.object(retained_bends, "fit_walk_grades", return_value=None),
            audit_ties() as attempts,
        ):
            for rise in (0, 1):
                mesh = Mesh(np.c_[xy, [0, rise, 0]], np.array([[0, 1, 2]]))
                retained_bends.fit_walk_grades(
                    mesh,
                    area,
                    [(area, np.eye(2))],
                    np.array([True, False, False]),
                    0.1,
                    0.08,
                    0.02,
                    strict_ties=True,
                    surface_grade=0.55,
                )
        self.assertEqual(attempts[0]["status"], "unresolved")
        self.assertEqual(attempts[1]["status"], "infeasible mesh")
        self.assertIn("margin", attempts[1])

    def test_pinned_cut_detects_a_ridge_between_equal_height_endpoints(self):
        xyz = np.array(
            [[x, y, z] for x, z in ((0, 0), (1, 1), (3, 0)) for y in (0, 1)], float
        )
        mesh = Mesh(xyz, np.array([[0, 1, 2], [2, 1, 3], [2, 3, 4], [4, 3, 5]]))
        path = [[0, 0.5], [3, 0.5]]
        self.assertEqual(pinned_cut_bound(mesh, path, 0.25), 750)
        self.assertEqual(pinned_cut_bound(mesh, path[::-1], 0.25), 500)
        self.assertEqual(
            pinned_cut_bound(mesh, [[0, 0], [0, 0.5], *path[1:]], 0.25), 625
        )
        self.assertEqual(pinned_cut_bound(mesh, path, 1), 0)
        self.assertIsNone(pinned_cut_bound(mesh, [[-1, 0], *path], 1))

    def test_regular_strip_expansion_rounds_available_area_up(self):
        axis = shapely.LineString([(0, 0), (3, 4)])
        self.assertEqual(strip_expansion_mm2(axis, 2, 0.5, 22000), 1000000)
        self.assertEqual(strip_expansion_mm2(axis.reverse(), 2, 0.5, 19000), 0)
        short = shapely.LineString([(0, 0), (1, 1)])
        self.assertEqual(strip_expansion_mm2(short, 1, 1, 1500), 85000)
        with self.assertRaises(ValueError):
            strip_expansion_mm2(short, 1, 0, 1500)

    def test_walk_bound_uses_interior_gate_extrema_and_both_windings(self):
        # Only the middle of the lower gate reaches elevation 1. Using
        # its ends alone would double the required climb.
        vertices = np.array(
            [[0.0, 0, 0], [0, 1, 1], [0, 2, 0], [3, 0, 2], [3, 1, 2], [3, 2, 2]]
        )
        mesh = Mesh(
            vertices, np.array([[0, 1, 3], [1, 3, 4], [1, 2, 4], [2, 4, 5], [0, 0, 0]])
        )
        low = np.array([[0.0, 0], [0, 2]])
        high = low + [3, 0]
        bound = walk_run_bound(mesh, low, high, 0.25, 0.125)
        self.assertEqual(
            bound,
            {
                "minimum_rise_mm": 1000,
                "minimum_run_mm": 4000,
                "maximum_chord_mm": 3606,
                "straight_endpoint_change_mm": 98,
                "continuous_tread_endpoint_change_mm": 0,
            },
        )
        self.assertEqual(bound, walk_run_bound(mesh, high[::-1], low, 0.25, 0.125))
        raised = Mesh(vertices + [0, 0, 1], mesh.triangles)
        separate = walk_run_bound(mesh, low, high, 0.25, 0.125, last_mesh=raised)
        self.assertEqual(separate["minimum_run_mm"], 8000)
        self.assertEqual(
            separate, walk_run_bound(raised, high, low, 0.25, 0.125, last_mesh=mesh)
        )
        self.assertIsNone(
            walk_run_bound(
                mesh,
                low,
                high,
                0.25,
                0.125,
                last_mesh=Mesh(vertices + [5, 0, 0], mesh.triangles),
            )
        )
        strict = walk_run_bound(mesh, low, high, 0.125, 0.125)
        self.assertEqual(strict["continuous_tread_endpoint_change_mm"], 362)
        with self.assertRaises(ValueError):
            walk_run_bound(mesh, low, high, 0, 0)
        self.assertIsNone(walk_run_bound(mesh, low, high + [1, 0], 0.25, 0.125))

    def test_transverse_bound_keeps_only_eligible_face_intervals(self):
        # The near half of the axis is too steep. The remote half is
        # exactly at the limit and must still contribute both endpoints.
        vertices = np.array(
            [[0.0, 0, 0], [0, 1, 0], [3, 0, 0], [3, 1, 1], [3, 2, 1.125]]
        )
        mesh = Mesh(vertices, np.array([[0, 1, 2], [1, 2, 3], [1, 3, 4]]))
        first = vertices[:2, :2]
        axis = vertices[[2, 4], :2]
        expected = walk_run_bound(mesh, first, vertices[3:, :2], 0.25, 0.125)
        self.assertEqual(expected["minimum_run_mm"], 4000)
        for direction in (axis, axis[::-1]):
            bound = transverse_run_bound(mesh, first, direction, 0.25, 0.125)
            self.assertEqual(bound, expected)
            ring = [(0, 0), (1, 1), (0, 10)]
            self.assertEqual(
                perpendicular_floor_bound(mesh, ring, 0, direction, 0.25, 0.125),
                {"minimum_run_mm": 4000, "maximum_normal_mm": 3000},
            )
            self.assertIsNone(
                perpendicular_floor_bound(mesh, ring, 0, direction, 0.25, 0.12)
            )
            self.assertIsNone(
                transverse_run_bound(
                    mesh, first, direction, 0.25, np.nextafter(0.125, 0)
                )
            )

    def test_walk_bound_allows_contact_and_does_not_round_up_the_rise(self):
        mesh = Mesh(
            np.array([[0.0, 0, 0], [2, 0, 0.25], [0, 2, 0]]), np.array([[0, 1, 2]])
        )
        a = np.array([[0.0, -1], [0, 3]])
        b = np.array([[1.0, -1], [1, 2]])
        bound = walk_run_bound(mesh, a, b, 0.125, 0.0)
        self.assertEqual(bound["minimum_run_mm"], 1000)
        self.assertEqual(bound["straight_endpoint_change_mm"], 0)
        vertices = mesh.vertices.copy()
        vertices[1, 2] = np.nextafter(0.25, 0)
        mesh = Mesh(vertices, mesh.triangles)
        self.assertEqual(walk_run_bound(mesh, a, b, 0.125, 0.0)["minimum_run_mm"], 999)
        self.assertEqual(
            walk_run_bound(mesh, a, b[::-1] * [0, 1], 0.125, 0.0)["minimum_run_mm"], 0
        )

    def test_grade_contradiction_needs_a_strict_gap_after_box_residuals(self):
        # The two rows together require x <= 0.25 and x >= 0.5.
        pair = csr_matrix([[1.0], [-1.0]])
        self.assertEqual(contradiction(pair, np.array([0.25, -0.5]), 1.0), 0.125)
        self.assertIsNone(contradiction(pair, np.array([0.5, -0.5]), 1.0))
        # A single upper bound requires the correction box to prove anything.
        row = csr_matrix([[1.0]])
        self.assertIsNone(contradiction(row, np.array([-0.5]), 0.5))
        self.assertEqual(contradiction(row, np.array([-0.75]), 0.5), 0.25)

    def test_receiving_turn_preserves_both_levels_before_shortening(self):
        axis = shapely.LineString([(0, 0), (3, 0), (3, 3)])
        layout = ReceivingWalkLayout(
            axis,
            axis.buffer(0.9, cap_style="flat", join_style="mitre"),
            shapely.LineString([(0, -0.9), (0, 0.9)]),
            shapely.LineString(),
            1.8,
        )
        mesh = Mesh(
            np.array([[-1, -0.9, 0], [-1, 0.9, 0], [0, 0.9, 0], [0, -0.9, 0]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        ramp = SimpleNamespace(
            footprint=shapely.box(-1, -0.9, 0, 0.9),
            surface=SimpleNamespace(
                mesh=mesh,
                partition_heights=lambda xy: np.where(xy[:, 0] <= 0, 0, np.nan),
            ),
        )
        retained = shapely.box(1, 2.6, 5, 5)
        for rise in (0.39, 0.8):
            ground = SimpleNamespace(heights=lambda xy, z=rise: np.full(len(xy), z))
            floor = fit_receiving_floor(layout, ramp, ground, retained)
            if rise == 0.8:
                # Six metres along the axes, then across half the passage
                # and the shoulder to the pinned outer corner.
                self.assertGreater(rise, 6 * 0.08 + 0.4 * 0.02 + 0.5 * 0.55)
                self.assertIsNone(floor)
                continue
            self.assertIsNotNone(floor)
            x, y, z = floor.vertices.T
            np.testing.assert_allclose(z[np.isclose(x, 0)], 0, atol=1e-8)
            np.testing.assert_allclose(z[np.isclose(y, 3)], rise, atol=1e-8)
            xy = floor.vertices[:, :2]
            faces = floor.triangles
            slopes = np.einsum("ijk,ik->ij", _gradient_weights(xy, faces), z[faces])
            panels = shapely.polygons(xy[faces])
            for i, leg in enumerate(shapely.get_segments(axis)):
                overlap = shapely.intersection(panels, leg.buffer(0.4))
                grade = abs(slopes[shapely.area(overlap) > 1e-10])
                self.assertLessEqual(grade[:, i].max(), 0.08)
                self.assertLessEqual(grade[:, 1 - i].max(), 0.02)

        branch = shapely.LineString([(3, 0), (3, -3)])
        fork = replace(
            layout,
            footprint=layout.footprint.union(branch.buffer(0.9, cap_style="flat")),
            branch=branch,
        )
        ground = SimpleNamespace(heights=lambda xy: 0.06 * xy[:, 1])
        both = retained.union(shapely.box(1, -5, 5, -2.6))
        floor = fit_receiving_floor(fork, ramp, ground, both)
        self.assertIsNotNone(floor)
        x, y, z = floor.vertices.T
        for end in (-3, 3):
            np.testing.assert_allclose(z[np.isclose(y, end)], 0.06 * end, atol=1e-8)
        np.testing.assert_allclose(z[np.isclose(x, 0)], 0, atol=1e-8)

    def test_crossing_preserves_reserved_area_with_a_dangling_edge(self):
        def strip(rows):
            vertices, quads = lattice(
                [-60, 60], rows, lambda xy: 0.14 * np.clip(xy[:, 1], -0.5, 0.5)
            )
            return vertices, terrain_triangles(quads)

        surfaces = {
            "road": strip([-1.7, -0.5, 0.5, 1.7]),
            "sidewalk": strip([-60, -1.7]),
            "paving": strip([1.7, 60]),
        }
        line = shapely.LineString([(0, -3), (0, 3)])
        crossing = SimpleNamespace(
            marked=True, road=1, span=line, course=line, width=1.8
        )
        axis = shapely.LineString([(-60, 0), (60, 0)])
        routes = [(axis, {"class": "service", "id": 1})]
        args = crossing, routes, surfaces, shapely.box(-60, -60, 60, 60)
        edge = shapely.LineString([(4, 1), (2, 0)])
        clear = shapely.GeometryCollection([shapely.box(4, 1, 6, 2), edge])
        blocked = shapely.GeometryCollection([shapely.box(-2, -1, 2, 1), edge])
        self.assertIsNotNone(fit_junction_crossing(*args, clear))
        self.assertIsNone(fit_junction_crossing(*args, blocked))

    def test_receiver_turn_uses_the_forward_intersection_of_both_walks(self):
        toe = np.array([1.25, 0.0])
        direction = np.array([1.0, 0.0])
        forward = np.array([0.0, 1.0])
        goal = np.array([0.0, 3.0])
        turn = _receiving_turn(toe, direction, goal, forward, 1.8)
        np.testing.assert_allclose(turn, [0, 0])
        for axis, heading in (
            (direction, direction),
            (direction, -forward),
            (-direction, forward),
        ):
            self.assertIsNone(_receiving_turn(toe, axis, goal, heading, 1.8))
        self.assertIsNone(_receiving_turn(toe, direction, goal, forward, 1.0))

    def test_ramp_receiver_ports_respect_walk_access(self):
        receiving = shapely.box(-8, -2, 8, 2)
        line = shapely.LineString([(-8, 0), (8, 0)])
        origin = shapely.Point(0, 0)
        tags = {"class": "path", "subclass": "footway"}
        for access, count in (("yes", 2), ("private", 0)):
            routes = ((line, tags | {"access": access}),)
            self.assertEqual(
                len(_receiving_ports(origin, receiving, routes, 1.8, 4)), count
            )

    def test_displaced_ramp_rejoins_the_original_public_walk(self):
        width = 1.8
        ramp = shapely.LineString([(0.9, 0), (36, 0)])
        walk = shapely.LineString([(0, -12), (0, 15)])
        source = shapely.LineString([(0.25, -4), (36, -1)])
        tags = {"class": "path", "subclass": "footway"}

        def layouts(reverse=False, access="yes", blocked=None):
            line = ramp.reverse() if reverse else ramp
            station, sections, _, area = route_sections(line, width)
            route = SimpleNamespace(
                line=line, sections=sections, station=station, level_intervals=()
            )
            proposals = receiving_walk_layouts(
                SimpleNamespace(route=route, footprint=area),
                [(walk.reverse() if reverse else walk, tags | {"access": access})],
                walk.buffer(width / 2),
                shapely.Polygon() if blocked is None else blocked,
                reverse,
                mapped_axis=source.reverse() if reverse else source,
            )
            return list(proposals)

        for reverse in (False, True):
            options = layouts(reverse)
            self.assertTrue(options)
            for option in options:
                self.assertTrue(option.axis.is_simple)
                np.testing.assert_allclose(option.axis.coords[-2], [0, -4])
                self.assertGreater(option.axis.coords[-1][1], 0)
        self.assertFalse(layouts(access="private"))
        self.assertFalse(layouts(blocked=shapely.box(-1, -3, 1, -2)))

    def test_receiving_fork_stays_on_clear_pavement(self):
        turn = shapely.LineString([(0, 0), (4, 0), (4, 4)])
        layout = ReceivingWalkLayout(
            turn, turn.buffer(0.9), shapely.LineString(), shapely.LineString(), 1.8
        )
        pavement = shapely.box(3.1, -10, 4.9, 4)
        closed = shapely.box(3, -4, 5, -1)
        self.assertIsNone(receiving_fork(layout, pavement, closed))
        self.assertIsNone(receiving_fork(layout, turn.buffer(0.9), shapely.Polygon()))
        fork = receiving_fork(layout, pavement, shapely.Polygon())
        self.assertEqual(fork.axis, turn)
        self.assertEqual(fork.branch.coords[0], (4, 0))
        self.assertTrue(fork.footprint.covers(fork.branch.buffer(0.4)))
        self.assertTrue(pavement.covers(fork.branch.buffer(0.4)))

    def test_receiver_centres_the_full_width_across_a_rounding_seam(self):
        origin = shapely.Point(0, 0)
        line = shapely.LineString([(0, 0), (8, 0)])
        routes = ((line, {"class": "path", "subclass": "footway"}),)

        def ports(gap):
            pavement = shapely.MultiPolygon(
                [shapely.box(0, -0.9, 8, 0), shapely.box(0, gap, 8, 0.9)]
            )
            return [
                goal
                for _, goal, _ in _receiving_ports(origin, pavement, routes, 1.8, 4)
            ]

        np.testing.assert_allclose(ports(0.5e-6), [(4, 0)], atol=1e-12)
        np.testing.assert_allclose(sorted(ports(0.02)), [(4, -0.45), (4, 0.46)])

    def test_public_walk_groups_closed_services_only_on_the_same_leg(self):
        path = shapely.MultiLineString([[(0, -25), (0, 25)], [(2, 30), (2, 40)]])
        footway = {"class": "path", "subclass": "footway"}
        roads = [
            (shapely.LineString([(-8, y), (8, y)]), {"class": "service", **tags})
            for y, tags in (
                (-12, {"access": "no"}),
                (0, {"access": "no"}),
                (7, {"access": "no", "bus": "yes"}),
                (14, {"access": "no", "brunnel": "bridge"}),
                (20, {}),
            )
        ]
        extent = shapely.box(-30, -30, 30, 30)
        for tags in ({"foot": "no"}, {"access": "private"}, {"layer": 1}):
            routes = [(path, footway | tags), *roads]
            self.assertFalse(list(service_walk_courses(routes, extent)))
        routes = [(path, footway), *roads]
        (joined, width), (first, _), (last, _) = service_walk_courses(routes, extent)
        self.assertEqual(width, 1.8)
        self.assertTrue(joined.covers(first) and joined.covers(last))
        self.assertTrue(joined.crosses(roads[0][0]) and joined.crosses(roads[1][0]))
        self.assertFalse(any(joined.intersects(axis) for axis, _ in roads[2:]))

    def test_service_walk_keeps_grade_contacts_and_rejects_failed_drainage(self):
        course = shapely.LineString([(0, -4), (0, 4)])
        mesh = pavement(-0.9, -10, 0.9, 10).mesh
        meshes = {"sidewalk": (mesh.vertices, mesh.triangles)}
        ground = {"sidewalk": [slice(None)]}
        empty = shapely.Polygon()
        plinths = SimpleNamespace(
            reserved=empty, water=empty, accepts=lambda *args: False
        )
        courses = [(course, 1.8)]
        install_service_walks(courses, meshes, ground, empty, plinths)
        self.assertIs(meshes["sidewalk"][0], mesh.vertices)
        plinths.accepts = lambda *args: True
        install_service_walks(
            courses, meshes, ground, shapely.box(-1, -1, 1, 1), plinths
        )
        self.assertIs(meshes["sidewalk"][0], mesh.vertices)
        install_service_walks(courses, meshes, ground, empty, plinths)
        meshes["paving"] = (np.empty((0, 3)), np.empty((0, 3), dtype=int))
        self.assertTrue(_direct_walk(course, meshes))
        self.assertFalse(list(service_walk_fits(course, 1.8, meshes, empty)))
        x, _, z = meshes["sidewalk"][0].T
        side = np.isclose(abs(x), 0.9)
        np.testing.assert_allclose(z[side], 0.03 * x[side], atol=1e-6)

    def test_service_walk_blends_into_soil_without_widening_the_pavement(self):
        def panels(*intervals):
            vertices, faces = [], []
            for a, b in intervals:
                mesh = pavement(a, -10, b, 10).mesh
                faces.append(mesh.triangles + 4 * len(vertices))
                vertices.append(mesh.vertices)
            xyz = np.concatenate(vertices)
            xyz[:, 2] = 0.16 * xyz[:, 0]
            return xyz, np.concatenate(faces)

        surfaces = {
            name: (np.empty((0, 3)), np.empty((0, 3), dtype=int))
            for name in ("road", "paving", *SOIL_MATERIALS)
        }
        course = shapely.LineString([(0, -4), (0, 4)])
        surfaces["sidewalk"] = panels((-0.9, 0.9))
        self.assertFalse(
            list(service_walk_fits(course, 1.8, surfaces, shapely.Polygon()))
        )
        surfaces["ground"] = panels((-4, -0.9), (0.9, 4))
        staged, _, walls = next(
            service_walk_fits(course, 1.8, surfaces, shapely.Polygon())
        )
        self.assertIsNone(walls)
        self.assertEqual(set(staged), {"sidewalk", "ground"})
        self.assertTrue(_direct_walk(course, surfaces | staged))
        for name, (v, faces) in staged.items():
            slopes = np.einsum(
                "ijk,ik->ij", _gradient_weights(v[:, :2], faces), v[faces, 2]
            )
            self.assertLessEqual(np.linalg.norm(slopes, axis=1).max(), 1 / 3 + 1e-6)
            area = shapely.union_all(shapely.polygons(v[faces, :2]))
            expected = surfaces[name]
            original = shapely.union_all(shapely.polygons(expected[0][expected[1], :2]))
            self.assertLess(area.symmetric_difference(original).area, 1e-5)

    def test_steep_walk_uses_retaining_faces_only_after_site_acceptance(self):
        for angle in (0, np.pi / 4):
            frame = np.array(
                [[np.cos(angle), np.sin(angle)], [-np.sin(angle), np.cos(angle)]]
            )

            def strip(low, high, frame=frame):
                xy = shapely.get_coordinates(shapely.box(-14, low, 14, high))[:-1]
                return np.c_[xy @ frame, 0.30 * xy[:, 1]]

            faces = np.array([[0, 1, 2], [0, 2, 3]])
            walk = strip(-0.9, 0.9)
            roads = np.vstack([strip(-3, -0.9), strip(0.9, 3)])
            meshes = MeshBuffers(
                sidewalk=(walk, faces),
                road=(roads, np.vstack([faces, faces + 4])),
            )
            ground = {name: [slice(None)] for name in meshes}
            empty = shapely.Polygon()
            checks = SimpleNamespace(
                reserved=empty, water=empty, accepts=lambda *args: False
            )
            course = shapely.LineString(np.array([[-8, 0], [8, 0]]) @ frame)
            args = [(course, 1.8)], meshes, ground, empty, checks
            install_service_walks(*args)
            self.assertNotIn("retaining wall", meshes)
            self.assertIs(meshes["sidewalk"][0], walk)
            checks.accepts = lambda *args: True
            install_service_walks(*args)
            self.assertIs(meshes["road"][0], roads)
            edges = np.asarray(meshes["retaining wall"][0]).reshape(-1, 4, 3)
            self.assertGreater(len(edges), 0)
            np.testing.assert_allclose(
                edges[:, 2:, 2], 0.30 * (edges[:, 2:, :2] @ frame[1]), atol=2e-6
            )
            self.assertLess(abs(edges[:, :2, 2] - edges[:, 2:, 2]).max(), 0.55)
            v, f = meshes["sidewalk"]
            xy = v[:, :2] @ frame.T
            slopes = np.einsum("ijk,ik->ij", _gradient_weights(xy, f), v[f, 2])
            inside = np.abs(xy[f, 0].mean(axis=1)) < 13.4
            self.assertLessEqual(
                np.linalg.norm(slopes[inside], axis=1).max(), 1 / 3 + 1e-6
            )
            # At the short ties the 0.54 m rise would require at least
            # (0.54 - 0.036) / (2 * 2.7) > 8%. Both ends need more room.
            self.assertLessEqual(abs(slopes[inside, 0]).max(), 0.08)
            core = np.abs(xy[f, 0].mean(axis=1)) < 9.35
            self.assertLessEqual(abs(slopes[core, 0]).max(), 0.08)
            self.assertLessEqual(abs(slopes[core, 1]).max(), 0.02)
            seams = np.isclose(abs(xy[:, 0]), 13.4)
            self.assertTrue(seams.any())
            np.testing.assert_allclose(v[seams, 2], 0.30 * xy[seams, 1], atol=2e-6)
            sample = indexed_surface_elevations((v, f))
            across = np.linspace(-0.899, 0.899, 301)
            for station in (-13.4, 13.4):
                points = station * frame[0] + across[:, None] * frame[1]
                np.testing.assert_allclose(sample(points), 0.30 * across, atol=2e-6)

    def _hillside_walk(self, end, slope):
        xy = shapely.get_coordinates(shapely.box(-14, -0.9, end, 0.9))[:-1]
        surfaces = {
            name: (np.empty((0, 3)), np.empty((0, 3), dtype=int))
            for name in ("road", "paving", *SOIL_MATERIALS)
        }
        surfaces["sidewalk"] = (
            np.c_[xy, slope * xy[:, 1]],
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        course = shapely.LineString([(-8, 0), (8, 0)])
        sides = np.vstack([xy + [0, -1.8], xy + [0, 1.8]])
        faces = surfaces["sidewalk"][1]
        surfaces["road"] = (
            np.c_[sides, slope * sides[:, 1]],
            np.vstack([faces, faces + 4]),
        )
        return course, surfaces

    def test_rotated_walk_keeps_crossfall_breaks_at_both_end_seams(self):
        course, surfaces = self._hillside_walk(14, 0.15)
        xy = np.array(
            [[x, y] for y in (-0.9, -0.12, 0.11, 0.34, 0.9) for x in (-14, 14)]
        )
        faces = np.array([[0, 1, 3], [0, 3, 2]])

        def level(y):
            return 0.15 * y + 0.04 * abs(y + 0.12)

        surfaces["sidewalk"] = (
            np.c_[xy, level(xy[:, 1])],
            np.vstack([faces + i for i in range(0, 8, 2)]),
        )
        c, s = np.cos(0.5), np.sin(0.5)

        def rotate(points):
            return points @ np.array([[c, s], [-s, c]]) + [66, -110]

        for vertices, _ in surfaces.values():
            vertices[:, :2] = rotate(vertices[:, :2])
        result = service_walks._retained_service_walk(
            shapely.transform(course, rotate), 1.8, surfaces, shapely.Polygon(), (1, 1)
        )
        self.assertIsNotNone(result)
        sample = indexed_surface_elevations(result[0]["sidewalk"])
        y = np.array([-0.8, -0.12, 0.0, 0.8])
        for end in (-10.7, 10.7):
            points = rotate(np.c_[np.full_like(y, end), y])
            np.testing.assert_allclose(sample(points), level(y), atol=2e-6)

    def test_retained_walk_is_independent_of_elapsed_time(self):
        course, surfaces = self._hillside_walk(24, 0.25)
        args = course, 1.8, surfaces, shapely.Polygon()
        for factors, extra in (((1, 1), (0, 4)), (None, (0, 0))):
            with patch.object(junction_fit, "monotonic", return_value=0):
                reference = service_walks._retained_service_walk(*args, factors, extra)
            with (
                patch.object(junction_fit, "monotonic", side_effect=range(0, 100, 5)),
                patch.object(junction_fit, "linprog", wraps=junction_fit.linprog) as lp,
                patch.object(
                    junction_fit,
                    "fit_height_adjustment",
                    wraps=junction_fit.fit_height_adjustment,
                ) as smooth,
            ):
                delayed = service_walks._retained_service_walk(*args, factors, extra)
            self.assertEqual(lp.call_count, 2 if factors is None else 1)
            for call in lp.call_args_list:
                options = call.kwargs["options"]
                self.assertNotIn("time_limit", options)
                self.assertGreater(options["maxiter"], 0)
            smooth.assert_called_once()
            self.assertTrue(np.isinf(smooth.call_args.args[-1].time_limit_s))
            np.testing.assert_array_equal(
                delayed[0]["sidewalk"][0], reference[0]["sidewalk"][0]
            )

    def test_retained_walk_iteration_stop_leaves_feasible_mesh_unresolved(self):
        course, surfaces = self._hillside_walk(24, 0.25)
        args = course, 1.8, surfaces, shapely.Polygon(), (1, 1), (0, 4)
        with (
            audit_ties() as attempts,
            patch.object(junction_fit, "_linear_options", return_value={"maxiter": 1}),
        ):
            self.assertIsNone(service_walks._retained_service_walk(*args))
        self.assertEqual(attempts[0]["status"], "unresolved")
        self.assertIsNotNone(service_walks._retained_service_walk(*args))

    def test_turn_checks_intermediate_headings_and_reverse_gradients(self):
        c, s = np.cos(0.2), np.sin(0.2)
        first, last = np.array([c, -s]), np.array([c, s])
        gradients = np.array([[0.081, 0], [-0.081, 0], [0, 0.06]])
        self.assertLess(abs(gradients @ first).max(), 0.08)
        self.assertLess(abs(gradients @ last).max(), 0.08)
        for start, end in ((first, last), (last, first)):
            np.testing.assert_allclose(
                _peak_projection(gradients, start, end), [0.081, 0.081, 0.06 * s]
            )

    def test_bend_grid_diagonals_follow_the_leg_across_windows(self):
        points = np.array([[x, y] for x in range(5) for y in range(4)]) * 0.3

        def topology(angle, offset):
            c, s = np.cos(angle), np.sin(angle)
            axes = np.array([[c, s], [-s, c]])
            world = points @ axes + offset
            area = shapely.Polygon(world[[0, 16, 19, 3]])
            xy, faces = _bend_grid(area, [world], offset, axes)
            # The tie break may choose edges but cannot move knots.
            ids = np.argmin(np.linalg.norm(xy[:, None] - world, axis=2), axis=1)
            np.testing.assert_array_equal(xy, world[ids])
            return {tuple(sorted(face)) for face in ids[faces]}

        reference = topology(0, [0, 0])
        self.assertEqual(len(reference), 24)
        self.assertEqual(topology(0.72, [-45, 120]), reference)
        self.assertEqual(topology(-1.51, [84, -71]), reference)

    @staticmethod
    def _sloped_patch(polygon):
        faces = shapely.constrained_delaunay_triangles(polygon)
        xy = shapely.get_coordinates(faces).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
        return np.c_[xy, 0.15 * xy[:, 1]], np.arange(len(xy)).reshape(-1, 3)

    def test_recover_tilted_seam_on_first_possible_row(self):
        _, surfaces = self._hillside_walk(14, 0.15)
        surfaces["road"] = surfaces["paving"]

        empty = shapely.Polygon()

        def options(tip=14, reserved=empty):
            return [
                p[0]
                for p in _next_seams(
                    np.array([-5.0, 0.0]),
                    np.zeros(2),
                    np.array([tip, 0.0]),
                    1.8,
                    surfaces,
                    reserved,
                )
            ]

        # A 15% seam needs (0.15 - 0.02) * 1.8 / 0.16 = 1.4625 m.
        with audit_ties() as rows:
            np.testing.assert_allclose(options(), [1.60, 1.92, 2.24, 2.56])
        np.testing.assert_allclose(
            [r["seam_extension_m"] for r in rows], np.arange(5) * 0.32
        )
        for row in rows:
            self.assertEqual(row["status"], "rise bound exceeded")
            self.assertEqual(len(row["knots_m"]), 2)
        self.assertEqual(options(tip=3.3), [])
        access = shapely.box(1.8, 0.6, 2, 1.5)
        np.testing.assert_allclose(options(reserved=access), [1.60])
        surfaces["road"] = self._sloped_patch(access)
        np.testing.assert_allclose(options(), [1.60])
        surfaces["road"] = surfaces["paving"]
        surfaces["sidewalk"][0][:, 2] = 0
        self.assertEqual(options(), [])

    def test_retained_grid_removes_only_surplus_rows(self):
        # Enumerate every uniform subdivision up to the nominal density.
        for legs in (2, 3):
            for lengths in product((0.13, 0.32, 0.65, 0.97, 1.54, 2.54), repeat=legs):
                sizes = np.asarray(lengths)
                nominal = np.ceil(sizes / retained_bends.LINK_SPACING_M).astype(int) - 1
                best = {}
                for rows in product(*(range(n + 1) for n in nominal)):
                    peak = max(sizes / (np.asarray(rows) + 1))
                    total = sum(rows)
                    best[total] = min(best.get(total, np.inf), peak)
                for budget in range(sum(nominal) + 3):
                    counts = retained_bends._interior_rows(sizes, budget)
                    used = min(budget, sum(nominal))
                    self.assertEqual(sum(counts), used)
                    self.assertTrue(((counts >= 0) & (counts <= nominal)).all())
                    self.assertEqual(max(sizes / (counts + 1)), best[used])

    def test_deep_cut_needs_continuous_unreserved_guard_seats(self):
        from outshine.architecture.transport.walk_wall_guards import service_cut_guards

        edge = np.array([[[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]]])
        walls = edge, np.full((1, 2), 0.62)
        area = shapely.box(0, 0, 4, 1.8)
        empty = shapely.Polygon()
        ground = shapely.box(-2, -2, 6, 0)

        def soil(area):
            xy = np.asarray(area.exterior.coords)[:4]
            return {
                next(iter(SOIL_MATERIALS)): (
                    np.c_[xy, np.full(4, 0.62)],
                    np.array([[0, 1, 2], [0, 2, 3]]),
                )
            }

        surfaces = soil(ground)
        ((band, guard),) = service_cut_guards(walls, area, surfaces, empty)
        np.testing.assert_allclose(guard[1][:, 2], 0.62)
        np.testing.assert_allclose(guard[0][[0, -1]], [0.0, 4.0])
        blocked = shapely.box(2, -1, 3, 0)
        self.assertIsNone(service_cut_guards(walls, area, surfaces, band))
        self.assertIsNone(service_cut_guards(walls, area, surfaces, blocked))
        low = soil(ground)
        next(iter(low.values()))[0][:, 2] -= 0.5
        self.assertIsNone(service_cut_guards(walls, area, low, empty))
        partial = soil(shapely.box(-2, -2, 3, 0))
        self.assertIsNone(service_cut_guards(walls, area, partial, empty))
        self.assertEqual(
            service_cut_guards((edge, walls[1] * 0.5), area, {}, empty), []
        )

    def test_retained_walk_turns_both_ways_on_a_shared_t(self):
        course, surfaces = self._hillside_walk(14, 0.15)
        path = shapely.LineString([(-30, -1.5), (-18, 0), (18, 0), (30, 1.5)])
        tip, corner = np.asarray(path.coords[:2])
        node = tip + 0.4 * (corner - tip) / np.linalg.norm(corner - tip)
        branch = shapely.LineString([node - [0, 6.7], node + [0, 6.7]])
        area = route_area(path, 1.8).union(route_area(branch, 1.8))
        ground = shapely.box(-42, -10, 42, 10).difference(area)
        for name, region in [("sidewalk", area), (next(iter(SOIL_MATERIALS)), ground)]:
            v, f = self._sloped_patch(region)
            v[:, 2] = np.clip(v[:, 2], -0.55, 0.55)
            surfaces[name] = v, f
        tags = {"class": "path", "subclass": "footway"}
        routes = [(path, tags), (branch, tags)]
        empty = shapely.Polygon()
        outlet = DrainagePath(np.array([node, node + [0, 0.2]]), np.zeros(2), 0.01)
        fits = service_walk_fits(
            course,
            1.8,
            surfaces,
            empty,
            routes=routes,
            drainage_paths=lambda *_: (outlet,),
        )
        with audit_ties() as attempts:
            _, initial, _ = next(fits)
            # Simulate a site rejection and preserve all three outlets.
            staged, patch, _ = next(fits)
        self.assertTrue(patch.equals(initial))
        certificate = attempts[-1]
        self.assertAlmostEqual(
            sum(certificate["exit_excesses"]) - certificate["excluded_total_excess"],
            1e-6,
        )
        self.assertAlmostEqual(
            certificate["fitted_grade_cap"] - certificate["excluded_grade_cap"], 1e-6
        )
        self.assertTrue(patch.buffer(2e-6).covers(shapely.Point(node).buffer(0.9)))
        for end in [corner, node + [0, 1.8], node - [0, 1.8]]:
            leg = shapely.LineString([node, end])
            self.assertTrue(_direct_walk(leg, surfaces | staged))
        # Exact terminal contact works as well as a short overlap.
        self.assertEqual(
            len(_terminal_layouts(routes, corner, node, 1.8, surfaces, empty)[0]), 2
        )
        # A reservation at one exit must prevent the entire joint fit.
        blocked = shapely.Point(node + [0, 1.2]).buffer(0.2)
        self.assertFalse(_terminal_layouts(routes, corner, tip, 1.8, surfaces, blocked))
        surfaces["sidewalk"][0][:, 2] = 0
        self.assertFalse(_terminal_layouts(routes, corner, tip, 1.8, surfaces, empty))

    def test_strict_full_width_ties_attain_minimum_peak_change(self):
        # A 2 m run admits 16 cm of the 50 cm rise. Both ends must move
        # 17 cm to attain the minimum peak, even with every vertex free.
        mesh = Mesh(
            [[0, 0, 0], [2, 0, 0.5], [2, 1, 0.5], [0, 1, 0]],
            [[0, 1, 2], [0, 2, 3]],
        )
        area = shapely.box(0, 0, 2, 1)

        def fit(limit):
            return junction_fit.fit_walk_grades(
                mesh,
                area,
                [(area, np.eye(2))],
                np.zeros(4, bool),
                limit,
                0.08,
                0.02,
                surface_grade=0.25,
                tie_bands=[(area, np.eye(2), True, 0.02)],
                strict_ties=True,
                minimize_peak=True,
            )

        self.assertIsNone(fit(0.169))
        np.testing.assert_allclose(fit(0.5), [0.17, -0.17, -0.17, 0.17], atol=2e-6)

    def test_one_fixed_steep_exit_does_not_relax_the_other(self):
        # A pinned 12% descent forces the common peak. The second arm
        # starts at 10% but can reach 8% by moving its free corner 2 cm.
        mesh = Mesh(
            [[0, 0, 0], [1, 0, -0.12], [0, 1, 0], [-1, 0, 0.10]],
            [[0, 1, 2], [0, 2, 3]],
        )
        ties = tuple(
            (shapely.Polygon(mesh.vertices[face, :2]), np.eye(2), True, 0.02)
            for face in mesh.triangles
        )
        for order in (ties, ties[::-1]):
            change = junction_fit.fit_walk_grades(
                mesh,
                shapely.box(-1, 0, 1, 1),
                [(shapely.Polygon(), np.eye(2))],
                np.array([True, True, True, False]),
                0.5,
                0.08,
                0.02,
                surface_grade=0.25,
                tie_bands=order,
                minimize_peak=True,
            )
            np.testing.assert_allclose(change, [0, 0, 0, -0.02], atol=1e-7)

    def test_fixed_edge_grade_uses_every_interval(self):
        flat = shapely.LineString([(0, 0, 0), (1, 0, 0.25), (2, 0, 0)])
        steep = shapely.LineString([(0, 0, 0), (1, 0, 0.5), (2, 0, 0)])
        with audit_ties() as rows:
            self.assertTrue(service_walks._seam_within_grade(flat))
            self.assertFalse(service_walks._seam_within_grade(steep))
        self.assertEqual(
            rows, [{"status": "seam grade exceeded", "knots_m": list(steep.coords[:2])}]
        )

    def test_walk_arm_meets_fitted_crossing_between_regular_rows(self):
        _, surfaces = self._hillside_walk(14, 0.15)
        surfaces["road"] = surfaces["paving"]
        node, end = np.array([[0.0, 0.0], [12.0, 0.0]])
        start = 4.875
        line = shapely.LineString([(start, 0), end])
        span = shapely.LineString([(7, 0), (10, 0)])
        crossing = GroundCrosswalk(
            1,
            2,
            line,
            span,
            1.8,
            span.buffer(0.9),
            line,
            "mapped",
            (),
            connected_course=line,
        )
        for path in (line, line.reverse()):
            fitted = replace(crossing, connected_course=path)
            leg, _ = service_walks._clear_arm(
                node, end, 1.8, surfaces, fitted.walk_reservation
            )
            self.assertAlmostEqual(leg.length, start, places=5)
            self.assertTrue(leg.disjoint(fitted.walk_reservation))
            self.assertTrue(leg.intersects(fitted.grade_reservation))

    def test_arm_extends_only_over_unusable_pavement_and_keeps_its_tie(self):
        _, surfaces = self._hillside_walk(14, 0.15)
        surfaces["road"] = surfaces["paving"]
        node, end = np.array([[0.0, 0.0], [12.0, 0.0]])
        empty = shapely.Polygon()
        arm = service_walks._clear_arm(node, end, 1.8, surfaces, empty)
        leg, walk = arm
        self.assertAlmostEqual(leg.length, 5.4)
        self.assertAlmostEqual(walk.length, 1.8)

        def extend(reserved=empty):
            return service_walks._clear_arm(
                node, end, 1.8, surfaces, reserved, extend=arm
            )

        longer, port = extend(shapely.box(6.65, -1, 7, 1))
        self.assertAlmostEqual(longer.length, 6.6)
        self.assertAlmostEqual(longer.length - port.length, leg.length - walk.length)
        self.assertEqual(extend(shapely.box(5.41, -1, 7, 1)), arm)
        # A new face may admit a walking direction even when the original
        # approach cannot. Preserve that exit and any gap in pavement.
        for start in (5.4, 5.5):
            left, right = (
                shapely.box(-14, -0.9, 5.4, 0.9),
                shapely.box(start, -0.9, 14, 0.9),
            )
            v, f = self._sloped_patch(left)
            w, g = self._sloped_patch(right)
            if start == 5.4:
                w[:, 2] = 0
            surfaces["sidewalk"] = np.vstack([v, w]), np.vstack([f, g + len(v)])
            self.assertEqual(extend(), arm)

    def test_connected_arms_keep_available_exits_before_shortening(self):
        _, surfaces = self._hillside_walk(14, 0)
        east = shapely.LineString([(0, 0), (5, 0)])
        west = shapely.LineString([(0, 0), (-5, 0)])
        internal = shapely.LineString([(0, 0), (2, 0)])
        missing = shapely.LineString([(0, 0), (0, 5)])
        arms = (
            (internal, internal),
            (east, internal),
            (west, internal),
            (missing, internal),
        )
        self.assertEqual(
            list(service_walks._connected_arms(arms, surfaces)),
            [(east, west), (east,), (west,), ()],
        )
        shorter = shapely.LineString([(0, 0), (4, 0)])
        fallback = (arms[0], (shorter, internal), *arms[2:])
        choices = service_walks._connection_choices((arms, fallback), surfaces)
        self.assertEqual(
            choices[:2], [(arms, (east, west)), (fallback, (shorter, west))]
        )
        self.assertEqual([len(pair[1]) for pair in choices], [2, 2, 1, 1, 1, 1, 0, 0])
        surfaces["sidewalk"][0][:, 2] = 0.1 * surfaces["sidewalk"][0][:, 1]
        self.assertEqual(list(service_walks._connected_arms(arms, surfaces)), [()])

    def _linked_walks(self, *, rounded=False):
        course, surfaces = self._hillside_walk(14, 0.15)
        path = shapely.LineString([(-30, -1.5), (-18, 0), (18, 0), (30, 1.5)])
        tip, corner = np.asarray(path.coords[:2])
        node = tip + 0.4 * (corner - tip) / np.linalg.norm(corner - tip)
        fork = node + [0, 3.6]
        side = shapely.LineString([node - [0, 6.7], fork, node + [0, 10.3]])
        spur = shapely.LineString([fork, fork - [6.7, 0]])
        area = (
            route_area(path, 1.8)
            .union(route_area(side, 1.8))
            .union(route_area(spur, 1.8))
        )
        if rounded:
            # The curved return occupies every place where the short link
            # could terminate in an isolated, straight pavement seam.
            centre = fork - [2.5, 2.5]
            square = shapely.box(*centre, *(fork - [0.9, 0.9]))
            area = area.union(square.difference(shapely.Point(centre).buffer(1.6)))
        ground = shapely.box(-42, -10, 42, 15).difference(area)
        for name, region in [("sidewalk", area), (next(iter(SOIL_MATERIALS)), ground)]:
            v, f = self._sloped_patch(region)
            v[:, 2] = np.clip(v[:, 2], -0.7, 0.9)
            surfaces[name] = v, f
        routes = [
            (line, {"class": "path", "subclass": "footway"})
            for line in (path, side, spur)
        ]
        return course, surfaces, routes, node, fork

    def test_linked_fork_keeps_both_exits_or_stops_before_the_fork(self):
        course, surfaces, routes, node, fork = self._linked_walks()
        tip, corner = np.asarray(routes[0][0].coords[:2])
        empty = shapely.Polygon()
        staged, patch, _ = next(
            service_walk_fits(course, 1.8, surfaces, empty, routes=routes)
        )
        for start, end in [
            (node, fork),
            (node, node - [0, 1.8]),
            (fork, fork + [0, 1.8]),
            (fork, fork - [1.8, 0]),
        ]:
            walk = shapely.LineString([start, end])
            self.assertTrue(patch.buffer(2e-6).covers(route_area(walk, 1.8)))
            self.assertTrue(_direct_walk(walk, surfaces | staged))
        # Blocking only the new spur preserves both shorter arms of the T.
        blocked = shapely.Point(fork - [1.2, 0]).buffer(0.1)
        (shorter,) = _terminal_layouts(routes, corner, tip, 1.8, surfaces, blocked)
        self.assertEqual(len(shorter), 2)
        self.assertTrue(all(not leg.intersects(blocked) for leg, _ in shorter))

    def test_linked_forks_keep_the_rounded_return_without_an_internal_seam(self):
        course, surfaces, routes, node, fork = self._linked_walks(rounded=True)
        staged, area, _ = next(
            service_walk_fits(course, 1.8, surfaces, shapely.Polygon(), routes=routes)
        )
        corner = shapely.Point(fork - [1.1, 1.1])
        self.assertTrue(area.contains(corner))
        for end in (fork + [0, 1.8], fork - [1.8, 0]):
            for leg in shapely.get_segments(shapely.LineString([node, fork, end])):
                self.assertTrue(_direct_walk(leg, surfaces | staged))

    def test_corner_fill_must_not_close_an_island_or_a_side_access(self):
        legs = [shapely.LineString([(0, 0), end]) for end in [(5, 0), (0, 5)]]
        arms = [(leg, leg) for leg in legs]
        area = route_area(shapely.multilinestrings(legs), 2.0)
        collar = route_area(shapely.multilinestrings(legs), 4.0)
        landing = area.union(shapely.box(0.6, 0.6, 1.7, 1.7))

        def fit(paving):
            return service_walks._rounded_fork(
                area, collar, paving.intersection(collar), arms, 2.0, {}
            )

        point = shapely.Point(1.35, 1.35)
        sliver = shapely.box(1.2, 1.35, 1.5, 1.35 + 1e-12)
        self.assertTrue(fit(landing.difference(sliver)).covers(point))
        self.assertIsNone(fit(landing.difference(point.buffer(0.25))))
        self.assertIsNone(fit(landing.union(shapely.box(2, 0.6, 3, 5))))

    def test_shorter_walk_ties_only_retry_bends_they_change(self):
        course, surfaces, routes, _, _ = self._linked_walks()
        bends = service_walks._BendSearch(
            course, 1.8, surfaces, shapely.Polygon(), routes, None
        )
        straight = np.array([[-15.3, 0], [15.3, 0]])
        with patch.object(service_walks, "fit_retained_bend", return_value=None) as fit:
            for length, expected in ((1.35, {True, False}), (0.9, {False})):
                ports = straight + [[length, 0], [-length, 0]]
                self.assertFalse(list(bends.fits(straight, ports)))
                kinds = {call.kwargs["full_width"] for call in fit.call_args_list}
                self.assertEqual(kinds, expected)
                fit.reset_mock()

    def test_both_bends_share_one_retained_walk_until_an_access_blocks_it(self):
        course, surfaces = self._hillside_walk(14, 0.15)
        path = shapely.LineString([(-30, -1.5), (-18, 0), (18, 0), (30, 1.5)])
        tags = {"class": "path", "subclass": "footway"}
        area = route_area(path, 1.8)
        surfaces["sidewalk"] = self._sloped_patch(area)
        ground = shapely.box(-40, -8, 40, 8).difference(area)
        surfaces[next(iter(SOIL_MATERIALS))] = self._sloped_patch(ground)

        def first_fit(routes, reserved):
            return next(
                service_walk_fits(course, 1.8, surfaces, reserved, routes=routes)
            )

        routes = [(path, tags)]
        # The nominal 0.32 m grid with nine samples per row needs over
        # 1,500 vertices. Exercise the shared row budget without moving ports.
        budget = SimpleNamespace(max_vertices=1200)
        with (
            patch.object(retained_bends, "JUNCTION_BUDGET", budget),
            audit_ties() as attempts,
        ):
            staged, footprint, _ = first_fit(routes, shapely.Polygon())
        certificate = attempts[-1]
        self.assertAlmostEqual(
            certificate["peak_change_m"] - certificate["excluded_change_m"], 2e-6
        )
        walk = shapely.LineString(
            [
                path.interpolate(4.5).coords[0],
                (-18, 0),
                (18, 0),
                path.interpolate(-7).coords[0],
            ]
        )
        for leg in shapely.get_segments(walk):
            self.assertTrue(_direct_walk(leg, surfaces | staged))
        # Inspect every emitted triangle across both shoulders. The two
        # fixed seam profiles force a steep transverse slope at the ends.
        v, f = staged["sidewalk"]
        panels = shapely.polygons(v[f, :2])
        for leg in (
            shapely.get_segments(walk)[0],
            shapely.get_segments(walk)[-1].reverse(),
        ):
            a, b = np.asarray(leg.coords)
            along = (b - a) / leg.length
            across = along[::-1] * [-1, 1]
            for extra, limit in ((0.0, 0.02), (2.7, 0.15 * abs(across[1]))):
                axis = shapely.LineString([a - extra * along, b])
                region = axis.buffer(0.9, cap_style="flat").buffer(-1e-5)
                hit = shapely.area(shapely.intersection(panels, region)) > 1e-10
                self.assertTrue(
                    shapely.union_all(panels[hit]).buffer(1e-6).covers(region)
                )
                slopes = _face_gradients(v[:, :2], f[hit], v[:, 2])
                self.assertLessEqual(abs(slopes @ across).max(), limit + 1e-6)
                self.assertLessEqual(abs(slopes @ along).max(), 0.08)
        branch = shapely.box(20, -1, 21, 2)
        self.assertTrue(footprint.intersects(branch))
        _, shorter, _ = first_fit(routes, branch)
        self.assertFalse(shorter.intersects(branch))
        self.assertTrue(shorter.covers(shapely.Point(-22, -0.5)))
        # Separate paths sharing the straight segment cannot imply a pair.
        halves = [shapely.LineString(path.coords[i : i + 3]) for i in (0, 1)]
        _, separate, _ = first_fit([(line, tags) for line in halves], shapely.Polygon())
        self.assertTrue(shorter.equals(separate))

    def test_retained_bend_keeps_both_legs_and_respects_side_access(self):
        course, surfaces = self._hillside_walk(14, 0.15)
        path = shapely.LineString([(-30, -1.5), (-18, 0), (14, 0)])
        tags = {"class": "path", "subclass": "footway"}
        routes = [(path, tags)]
        area = route_area(path, 1.8)

        slope = self._sloped_patch
        surfaces["sidewalk"] = slope(area)
        surfaces["road"] = slope(shapely.box(-40, -8, 25, 8).difference(area))
        empty = shapely.Polygon()
        fits = service_walk_fits(course, 1.8, surfaces, empty, routes=routes)
        with audit_ties() as attempts:
            staged, footprint, walls = next(fits)
        self.assertTrue(attempts[-1]["bend"])
        self.assertEqual(attempts[-1]["status"], "fitted mesh")
        fallback, smaller, _ = next(fits)
        self.assertTrue(footprint.buffer(2e-6).covers(smaller))
        self.assertLess(abs(walls[0][:, :, 2] - walls[1]).max(), 0.55)
        turn = shapely.LineString([path.interpolate(4.5).coords[0], (-18, 0), (8, 0)])
        first, last = shapely.get_segments(turn)
        self.assertFalse(_direct_walk(first, surfaces | fallback))
        for leg in (first, last, course):
            self.assertTrue(_direct_walk(leg, surfaces | staged))
        # A reserved crossing or an unmarked side branch must keep its access.
        branch = shapely.box(-24, -4, -23, 0)
        reserved = next(service_walk_fits(course, 1.8, surfaces, branch, routes=routes))
        self.assertTrue(reserved[1].equals(smaller))
        surfaces["sidewalk"] = slope(area.union(branch))
        retained = next(service_walk_fits(course, 1.8, surfaces, empty, routes=routes))
        self.assertTrue(retained[1].equals(smaller))

    def test_tie_bound_detects_interior_rise_in_both_directions(self):
        # The outer heights agree. The two inner knots are 0.5 m apart.
        profile = shapely.LineString(
            [(0, 0, 0), (0.3, 0.4, -0.1), (0.6, 0.8, 0.2), (1.2, 1.6, 0)]
        )
        expected = (0.3 - 0.02 * 0.5 - 4e-6) / (2 * 0.08)
        for seam in (profile, profile.reverse()):
            self.assertAlmostEqual(minimum_tie_length(seam), expected)
        gentle = shapely.LineString([(0, 0, 0), (0, 1, 0.01)])
        self.assertEqual(minimum_tie_length(gentle), 0)

    def test_shorter_ties_preserve_footprint_and_original_fallback(self):
        course, surfaces = self._hillside_walk(24, 0.15)
        with audit_ties() as attempts:
            choices = service_walk_fits(course, 1.8, surfaces, shapely.Polygon())
            extended, area, _ = next(choices)
            np.testing.assert_allclose(attempts[-1]["ties_m"], [2.7, 1.6])
            # A site check may reject the longer walk. Keep the original
            # candidate at the same seams available before retreating.
            for fallback, footprint, _ in choices:
                self.assertTrue(area.equals(footprint))
                if attempts[-1]["ties_m"] is None:
                    break
            else:
                self.fail("Missing original tie lengths")
        longer = shapely.LineString([(-8, 0), (19.9, 0)])
        self.assertTrue(_direct_walk(longer, surfaces | extended))
        self.assertFalse(_direct_walk(longer, surfaces | fallback))
        self.assertTrue(_direct_walk(course, surfaces | fallback))

    def test_retained_walk_extends_over_blocked_surface_before_short_fallback(self):
        _, surfaces = self._hillside_walk(24, 0.25)
        # A fractional millimetre at the far end must survive lattice rounding.
        course = shapely.LineString([(-8, 0), (8.0000002, 0)])
        choices = service_walk_fits(course, 1.8, surfaces, shapely.Polygon())
        extended, area, _ = next(choices)
        short, base, _ = next(choices)
        np.testing.assert_allclose(area.bounds, [-10.7, -0.9, 21.5, 0.9])
        np.testing.assert_allclose(base.bounds, [-10.7, -0.9, 10.7, 0.9])
        height = indexed_surface_elevations(extended["sidewalk"])
        samples = np.array([[21.5000001, y] for y in (-0.7, 0, 0.7)])
        self.assertTrue(np.isfinite(height(samples)).all())
        through = shapely.LineString([(-8, 0), (18.8, 0)])
        self.assertTrue(_direct_walk(through, surfaces | extended))
        self.assertFalse(_direct_walk(through, surfaces | short))
        self.assertTrue(_direct_walk(course, surfaces | short))

    def test_retained_ties_keep_reservations_and_minimize_excess_when_boxed_in(self):
        course, surfaces = self._hillside_walk(14, 0.30)
        reserved = shapely.box(-15, -2, 15, 2).difference(shapely.box(-11, -2, 11, 2))
        staged, area, walls = next(service_walk_fits(course, 1.8, surfaces, reserved))
        self.assertFalse(area.intersects(reserved))
        self.assertIsNotNone(walls)
        v, f = staged["sidewalk"]
        slopes = np.einsum("ijk,ik->ij", _gradient_weights(v[:, :2], f), v[f, 2])
        peak = abs(slopes[:, 0]).max()
        self.assertGreaterEqual(peak, (0.54 - 0.036) / (2 * 2.7) - 1e-6)
        self.assertLess(peak, 0.10)

    def test_blocked_continuation_checks_every_bearing_and_stops_before_exits(self):
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        start = np.zeros(2)
        empty = shapely.Polygon()
        for angle in (0.0, 0.73):
            u = np.array([np.cos(angle), np.sin(angle)])
            frame = np.stack([u, u[::-1] * [-1, 1]])

            def panel(box, gradient, frame=frame):
                xy = shapely.get_coordinates(shapely.box(*box))[:-1]
                return np.c_[xy @ frame, xy @ gradient], faces

            surfaces = {
                "sidewalk": panel((-1, -0.9, 11, 0.9), [0.08, 0.03]),
                "paving": (np.empty((0, 3)), np.empty((0, 3), dtype=int)),
            }
            self.assertEqual(_blocked_reach(start, u, 1.8, surfaces, empty), 3)
            stop = shapely.Point(6 * u).buffer(0.1)
            self.assertEqual(_blocked_reach(start, u, 1.8, surfaces, stop), 1)
            surfaces["road"] = panel((5, -2, 6, 2), [0, 0])
            self.assertEqual(_blocked_reach(start, u, 1.8, surfaces, empty), 1)
            del surfaces["road"]
            # An off-axis patch with a possible walking bearing interrupts
            # the inference even if the centreline stays too steep.
            surfaces["paving"] = panel((5, 0.5, 6, 0.8), [0.0, 0.081])
            self.assertEqual(_blocked_reach(start, u, 1.8, surfaces, empty), 1)

            def toward_bend(distance, u=u, surfaces=surfaces):
                return _blocked_reach(start, u, 1.8, surfaces, empty, to_bend=distance)

            self.assertEqual(toward_bend(11), 1)
            surfaces["paving"] = np.empty((0, 3)), np.empty((0, 3), dtype=int)
            # A 5% crossfall is walkable in some direction but not along the leg.
            surfaces["sidewalk"] = panel((-1, -0.9, 11, 0.9), [0, 0.05])
            self.assertEqual(toward_bend(11), 3)
            self.assertEqual(toward_bend(8), 2)
            surfaces["sidewalk"] = panel((-1, -0.9, 11, 0.9), [0.05, 0])
            self.assertEqual(toward_bend(11), 0)

    def test_retaining_walk_does_not_sever_a_side_path(self):
        def panel(a, b, c, d):
            xy = shapely.get_coordinates(shapely.box(a, b, c, d))[:-1]
            return np.c_[xy, 0.2 * xy[:, 1]]

        faces = np.array([[0, 1, 2], [0, 2, 3]])
        sidewalk = np.vstack([panel(-14, -0.9, 14, 0.9), panel(-1, 0.9, 1, 3)])
        roads = np.vstack(
            [panel(-14, -3, 14, -0.9), panel(-14, 0.9, -1, 3), panel(1, 0.9, 14, 3)]
        )
        meshes = MeshBuffers(
            sidewalk=(sidewalk, np.vstack([faces, faces + 4])),
            road=(roads, np.vstack([faces, faces + 4, faces + 8])),
        )
        ground = {name: [slice(None)] for name in meshes}
        empty = shapely.Polygon()
        checks = SimpleNamespace(
            reserved=empty, water=empty, accepts=lambda *args: True
        )
        course = shapely.LineString([(-8, 0), (8, 0)])
        install_service_walks([(course, 1.8)], meshes, ground, empty, checks)
        self.assertNotIn("retaining wall", meshes)
        self.assertIs(meshes["sidewalk"][0], sidewalk)

    def test_pavement_link_rejects_unreachable_contact_heights_before_meshing(self):
        entry = pavement(-1, -1, 1, 1).mesh
        receiver = pavement(9, -1, 11, 1, intercept=0.8).mesh
        surfaces = {
            name: (np.empty((0, 3)), np.empty((0, 3), dtype=int))
            for name in PAVED_WALK_MATERIALS
        }
        surfaces["sidewalk"] = (
            np.concatenate((entry.vertices, receiver.vertices)),
            np.concatenate((entry.triangles, len(entry.vertices) + receiver.triangles)),
        )
        course = shapely.LineString([(0, 0), (10, 0)])
        width = 0.84
        area = course.buffer(width / 2, cap_style="flat")
        with patch("outshine.architecture.transport.pavement_links.patch_mesh") as mesh:
            self.assertIsNone(
                fit_pavement_link(course, area, width, surfaces, maximum_change_m=0.5)
            )
        mesh.assert_not_called()

    def test_diagonal_receivers_use_only_sites_inside_their_footprint(self):
        corridor = shapely.LineString([(1, 1), (21, 21)]).buffer(0.6)
        low, high = np.array([0, 0]), np.array([110, 110])
        budget = 4096
        _, sites = sparse_walk_sites(corridor, low, high, 0.2, budget)
        lattice = np.arange(111) * 0.2
        points = np.stack(np.meshgrid(lattice, lattice), axis=-1).reshape(-1, 2)
        expected = points[shapely.intersects_xy(corridor, *points.T)]
        np.testing.assert_array_equal(sites, expected)
        self.assertIsNone(
            sparse_walk_sites(shapely.box(0, 0, 22, 22), low, high, 0.2, budget)
        )

    def test_vehicle_grade_envelope_samples_where_reference_crosses_the_cap(self):
        region = shapely.box(1, -1, 3, 1)
        field = pavement(*region.bounds).mesh
        road = pavement(0, -1, 4, 1).footprint
        centre = shapely.LineString([(0, 0), (4, 0)])
        native = shapely.STRtree([shapely.box(0, -1, 2, 1), shapely.box(2, -1, 4, 1)])
        _, samples = _vehicle_rows(
            surface_index(field),
            field,
            centre,
            2,
            road,
            region,
            reference=native,
            reference_height=lambda xy: np.maximum(0, xy[:, 0] - 2) * 0.03,
            grade_change_limit=0.006,
        )
        checked = samples.reshape(-1, 3, 2)[:, 1, 0]
        self.assertTrue(np.isclose(checked, 1.2).any())
        self.assertTrue(np.isclose(checked, 2.8).any())

    def test_partial_receiving_strip_checks_only_supported_heights(self):
        strip = shapely.box(-1.5, -0.75, 1.5, 0.75)
        surface = pavement(*strip.bounds).mesh
        with np.errstate(invalid="raise"):
            seats = _receiver_seats(strip, strip, surface, np.zeros(2))
        self.assertTrue(seats)

    def test_inferred_walk_links_use_public_pavement_on_the_same_island(self):
        def triangles(*boxes):
            meshes = [pavement(*bounds).mesh for bounds in boxes]
            xyz = np.concatenate([mesh.vertices[mesh.triangles] for mesh in meshes])
            return xyz.reshape(-1, 3), np.arange(xyz.size // 3).reshape(-1, 3)

        surfaces = {
            name: (np.empty((0, 3)), np.empty((0, 3), int))
            for name in (*CARRIAGEWAY_MATERIALS, *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
        }
        surfaces["road"] = triangles((-1, -4, 1, 4))
        surfaces["sidewalk"] = triangles((-3, -1, -1, 1), (1, -1, 3, 1), (7, -1, 10, 1))
        surfaces["ground"] = triangles((-4, -4, 11, 4))
        crossing = SimpleNamespace(
            course=shapely.LineString([(-2, 0), (2, 0)]),
            span=shapely.LineString([(-1, 0), (1, 0)]),
        )
        extent = shapely.box(-4, -4, 11, 4)
        axis = shapely.LineString([(7, 0), (10, 0)])
        path = {"class": "path", "subclass": "footway", "width": 2}
        permitted = restricted_walk_pavement(((axis, path | {"foot": "yes"}),))
        link = next(pavement_link_layouts(crossing, surfaces, extent, permitted))
        self.assertGreaterEqual(link.traversal.coords[-1][0], 7)
        denied = restricted_walk_pavement(((axis, path | {"foot": "no"}),))
        self.assertIsNone(
            next(pavement_link_layouts(crossing, surfaces, extent, denied), None)
        )
        surfaces["unpaved road"] = triangles((4, -4, 6, 4))
        self.assertIsNone(
            next(pavement_link_layouts(crossing, surfaces, extent, permitted), None)
        )

    def test_observed_receivers_follow_one_member_of_the_vector_feature(self):
        crossing = SimpleNamespace(
            course=shapely.LineString([(-2, 0), (2, 0)]), source=21, width=1.8
        )
        spanning = [(-12, 0), (12, 0)]
        short = [(-3, 0), (3, 0)]
        detached = [(5, 0), (12, 0)]
        tags = {"id": 21, "class": "path", "subclass": "footway"}

        upper = shapely.MultiLineString([spanning, detached])
        approaches = observed_crossing_approaches(crossing, ((upper, tags),))
        self.assertFalse(has_short_observed_approach(crossing, ((upper, tags),)))
        self.assertEqual(len(approaches), 2)
        self.assertEqual(
            [item.course.coords[0] for item in approaches], [(-2, 0), (2, 0)]
        )
        np.testing.assert_allclose(
            [item.course.coords[-1][0] for item in approaches], [-8.9, 8.9]
        )

        lower = shapely.MultiLineString([short, detached])
        self.assertFalse(observed_crossing_approaches(crossing, ((lower, tags),)))
        self.assertTrue(has_short_observed_approach(crossing, ((lower, tags),)))
        denied = tags | {"foot": "no"}
        self.assertFalse(observed_crossing_approaches(crossing, ((upper, denied),)))
        self.assertFalse(has_short_observed_approach(crossing, ((lower, denied),)))

    def test_observed_receivers_use_a_near_terminal_and_retain_the_other_port(self):
        crossing = SimpleNamespace(
            course=shapely.LineString([(2, 0), (-2, 0)]), source=21, width=1.8
        )
        axis = shapely.LineString([(-130, 0), (12, 0)])
        tags = {"id": 21, "class": "path", "subclass": "footway"}
        approaches = observed_crossing_approaches(
            crossing, ((axis, tags),), include_terminals=True
        )
        np.testing.assert_allclose(
            [item.course.coords[-1] for item in approaches], [(12, 0), (-8.9, 0)]
        )

    def test_pavement_contact_seals_a_sliver_and_preserves_an_opening(self):
        floor = shapely.box(0, 0, 10, 2)
        gap = shapely.box(1, 0.5, 9, 0.500001)
        opening = shapely.box(3, 1, 7, 1.02)
        paving = shapely.box(0, 0, 1, 2)
        walks = {
            "sidewalk": floor.difference(shapely.union_all([gap, opening, paving])),
            "paving": paving,
        }
        sealed = _close_pavement_contacts(walks)
        self.assertTrue(sealed.equals(floor.difference(opening)))
        self.assertTrue(walks["paving"].equals(paving))
        self.assertTrue(walks["sidewalk"].covers(gap))

    def test_ponding_grid_fits_a_diagonal_corridor_without_losing_its_pit(self):
        area = shapely.LineString([(-25, -25), (25, 25)]).buffer(1, cap_style="flat")

        def before(xy):
            self.assertLessEqual(len(xy), 550)
            return np.ones(len(xy))

        def after(xy):
            return before(xy) - 0.25 * (np.linalg.norm(xy, axis=1) < 0.9)

        depth = added_ponding_depth(
            before,
            after,
            area,
            shapely.Polygon(),
            pitch_m=1,
            margin_m=2,
            max_samples=550,
        )
        self.assertEqual(depth, 0.25)

    def test_fixed_level_landing_can_drain_across_its_edge_to_a_lower_gate(self):
        floor = Mesh(
            [[0, 0, 0], [1, 0, 0.03], [1, 1, 0.03], [2, 0, 0.03], [2, 1, 0.01]],
            [[0, 1, 2], [1, 3, 2], [3, 4, 2]],
        )
        fixed = np.array([True, True, True, True, False])
        change = drain_walk(
            floor,
            np.zeros(5),
            fixed,
            [0],
            eye(5, format="csc"),
            np.full(5, 0.025),
            0.03,
            {},
        )
        np.testing.assert_array_equal(change[fixed], 0)
        self.assertGreater(change[4], 0.02)

    def test_drain_walk_removes_a_sag_only_when_fixed_gates_allow_it(self):
        floor = Mesh(
            np.array(
                [[0.0, 0.0, 0.0], [1.0, 0.0, 0.03], [1.0, 1.0, 0.01], [0.0, 1.0, 0.04]]
            ),
            np.array([[0, 1, 3], [1, 2, 3]]),
        )
        fixed = np.array([True, True, False, True])
        change = np.zeros(4)

        def fit(limit):
            return drain_walk(
                floor,
                change,
                fixed,
                [0],
                eye(4, format="csc"),
                np.full(4, 0.025),
                limit,
                {},
            )

        corrected = fit(0.03)
        np.testing.assert_array_equal(corrected[fixed], 0)
        self.assertAlmostEqual(corrected[2], 0.025)
        np.testing.assert_array_equal(fit(0.01), change)

    def test_drainage_on_a_correction_grid_keeps_the_original_spill_heights(self):
        mesh = Mesh([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
        grid = shapely.polygons(mesh.vertices[mesh.triangles, :2])
        # The outlet at x=1 is already 6 cm higher. Only 1 cm remains
        # before the new spill depth exceeds the allowed 7 cm.
        path = DrainagePath(
            np.array([[0.0, 0.0], [1.0, 0.0], [2.0, 0.0]]),
            np.array([3.0, 3.06, 3.02]),
            0.07,
        )
        system, rhs, _ = constrain_drainage(
            mesh, grid, eye(4), np.zeros(4), np.ones(4), [path], correction_only=True
        )
        np.testing.assert_allclose(rhs[-3:], [0.07, 0.01, 0.05])
        # A common lift preserves relative elevations inside the grid.
        # The final sample outside the grid stays at the original height.
        lift = system @ np.array([0.1, 0.1, 0.1, 0.0])
        np.testing.assert_allclose(lift[-3:], [0, 0, -0.1])
        np.testing.assert_array_equal(path.heights, [3.0, 3.06, 3.02])

    def test_raised_crossing_keeps_an_existing_drainage_outlet(self):
        area = shapely.box(0, -1, 4, 1)
        obstacles = shapely.Polygon()
        grid = {"pitch_m": 1, "margin_m": 1, "max_samples": 64}

        def before(xy):
            x, y = xy.T
            return 0.1 * x + abs(y)

        def after(xy):
            return before(xy) + 0.5 * np.all(xy == [2, 0], axis=1)

        limit = 0.1
        self.assertGreater(
            added_ponding_depth(before, after, area, obstacles, **grid), limit
        )
        samples, ceiling = retained_drainage_outlet(
            before, after, area, obstacles, maximum_depth_change=limit, **grid
        )
        self.assertTrue(np.any(np.all(samples == [2, 0], axis=1)))
        self.assertTrue(shapely.intersects_xy(area, *samples.T).all())

        def corrected(xy):
            retained = (xy[:, None, :] == samples[None, :, :]).all(axis=2).any(axis=1)
            proposed = after(xy)
            proposed[retained] = np.minimum(proposed[retained], ceiling)
            return proposed

        self.assertLess(
            added_ponding_depth(before, corrected, area, obstacles, **grid), limit
        )

    def test_joint_grading_keeps_outlets_for_both_lowered_floors(self):
        pits = np.array([[1, 1], [3, 3]])

        def before(xy):
            return np.zeros(len(xy))

        def after(xy):
            lowered = (xy[:, None] == pits).all(axis=2).any(axis=1)
            return -0.25 * lowered

        paths = retained_drainage_paths(
            before,
            after,
            shapely.box(0, 0, 4, 4),
            shapely.Polygon(),
            pitch_m=1,
            margin_m=1,
            max_samples=49,
            maximum_depth_change=0.1,
        )
        np.testing.assert_array_equal([path.points[0] for path in paths], pits)
        for path in paths:
            self.assertTrue(np.any((path.points[-1] == -1) | (path.points[-1] == 5)))
            np.testing.assert_array_equal(path.heights, 0)
            self.assertAlmostEqual(path.depth_m, 0.1 - 8e-6)

    def test_vehicle_grade_grid_resolves_a_pavement_edge_contact(self):
        mesh = pavement(0, 0, 2, 2).mesh
        faces = shapely.polygons(mesh.vertices[mesh.triangles, :2])
        grid, _ = _subdivision(faces, {"road": (mesh.vertices, mesh.triangles, faces)})
        heights = grid.sample_height(np.array([[-0.2e-6, 1.0], [0.5, 1.0]]))
        np.testing.assert_allclose(heights, [-6e-9, 0.015], atol=1e-12)
        with self.assertRaisesRegex(ValueError, "missing contact"):
            grid.sample_height(np.array([[-0.02, 1.0]]))

    def test_runoff_bank_keeps_protected_ground_intact(self):
        walk = pavement(-0.9, 0, 0.9, 8).mesh
        ground = pavement(-4, -1, 4, 9).mesh
        xyz = ground.vertices.copy()
        xyz[:, 2] = 0.1 + 0.11 * (xyz[:, 0] + 0.9)
        apron = SimpleNamespace(
            footprint=shapely.box(-0.9, 0, 0.9, 8),
            outer_sections=np.array([[[-0.9, 0], [0.9, 0]], [[-0.9, 8], [0.9, 8]]]),
            pavement=(walk.vertices, walk.triangles),
        )
        surfaces = {"sidewalk": apron.pavement, "ground": (xyz, ground.triangles)}
        extent = shapely.box(-4, -1, 4, 9)
        aprons = ((apron, "sidewalk"),)
        patches, area = fit_apron_runoff(aprons, surfaces, shapely.Polygon(), extent)
        self.assertIn("ground", patches)
        self.assertFalse(area.is_empty)
        reserved = shapely.box(-1.3, 0, -1.1, 8)
        patches, area = fit_apron_runoff(aprons, surfaces, reserved, extent)
        self.assertFalse(patches)
        self.assertTrue(area.is_empty)

    def test_pavement_seam_rejects_an_unsupported_interval(self):
        seam = shapely.LineString([(0, 0), (6, 0)])
        left = pavement(-1, -1, 3, 1).mesh
        for gap, covered in ((1e-6, True), (0.02, False)):
            with self.subTest(gap=gap):
                right = pavement(3 + gap, -1, 7, 1).mesh
                surface = Mesh(
                    np.vstack((left.vertices, right.vertices)),
                    np.vstack((left.triangles, right.triangles + len(left.vertices))),
                )
                profile = pavement_edge_profile(surface, surface_index(surface), seam)
                self.assertEqual(profile is not None, covered)

    def test_walk_ignores_a_step_or_excess_slope_only_outside_its_width(self):
        width = 0.8
        radius = width / (2 * np.cos(np.pi / 64))
        for overlap in (0.0, 1e-5):
            seam = radius - overlap
            lower = pavement(-3, -1, 3, seam).mesh
            for step, slope in ((0.1, 0.0), (0.0, 0.2)):
                with self.subTest(overlap=overlap, step=step, slope=slope):
                    upper = pavement(-3, seam, 3, 1, step).mesh
                    vertices = np.vstack((lower.vertices, upper.vertices))
                    vertices[4:, 2] += slope * (vertices[4:, 1] - seam)
                    faces = np.vstack((lower.triangles, upper.triangles + 4))
                    walk = find_paved_walk(
                        Mesh(vertices, faces), shapely.box(-3, -1, 3, 1),
                        (-2, 0), (2, 0), width=width,
                        maximum_grade=0.08, maximum_crossfall=0.02,
                        maximum_sites=64, maximum_traces=1,
                    )
                    self.assertEqual(walk is not None, overlap == 0)

    def test_rotated_walk_rejects_a_real_slot_beside_the_centreline(self):
        angle = 1.57
        c, s = np.cos(angle), np.sin(angle)
        rotation = np.array([[c, -s], [s, c]])
        ends = np.array([[-2.0, 0.0], [2.0, 0.0]]) @ rotation.T
        panels = (pavement(-3, -1, 3, 0.25).mesh, pavement(-3, 0.25001, 3, 1).mesh)
        vertices = np.vstack([panel.vertices for panel in panels])
        vertices[:, :2] = vertices[:, :2] @ rotation.T
        faces = np.vstack(
            (panels[0].triangles, panels[1].triangles + len(panels[0].vertices))
        )
        for width, supported in ((0.4, True), (0.8, False)):
            with self.subTest(width=width):
                route = find_paved_walk(
                    Mesh(vertices, faces),
                    shapely.box(-4, -4, 4, 4),
                    *ends,
                    width=width,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                    maximum_sites=64,
                    maximum_traces=1,
                )
                self.assertEqual(route is not None, supported)

    def test_walk_profile_resolves_grade_across_a_sub_tolerance_seam(self):
        start, finish = (0.5, 0.1), (2.5, 0.1)
        for step, accepted in ((0.0000007, True), (0.000004, False)):
            with self.subTest(step=step):
                panels = ((0, 1, 0), (1, 1.00005, step), (1.00005, 3, step))
                vertices = np.array(
                    [
                        [x, y, 0.07 * x + rise]
                        for left, right, rise in panels
                        for x, y in ((left, -1), (right, -1), (right, 1), (left, 1))
                    ]
                )
                faces = (
                    np.array([[0, 1, 2], [0, 2, 3]]) + np.arange(3)[:, None, None] * 4
                )
                mesh = Mesh(vertices, faces.reshape(-1, 3))
                route = find_paved_walk(
                    mesh,
                    shapely.box(0, -1, 3, 1),
                    start,
                    finish,
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                    maximum_sites=64,
                    maximum_traces=1,
                )
                self.assertEqual(route is not None, accepted)
                if accepted:
                    raw = pavement_edge_profile(
                        mesh, surface_index(mesh), shapely.LineString((start, finish))
                    )
                    self.assertGreater(profile_grade(raw), 0.08)
                    self.assertLessEqual(profile_grade(route), 0.08 + 1e-7)
                    np.testing.assert_array_equal(
                        np.asarray(route.coords)[[0, -1]],
                        np.asarray(raw.coords)[[0, -1]],
                    )
                    np.testing.assert_allclose(
                        np.asarray(route.coords)[:, 2],
                        np.asarray(raw.coords)[:, 2],
                        rtol=0,
                        atol=0.000002,
                    )

    def test_walk_turns_follow_the_ports_across_translated_windows(self):
        options = {
            "width": 1.0,
            "maximum_grade": 0.08,
            "maximum_crossfall": 0.04,
            "maximum_sites": 2048,
            "maximum_traces": 256,
        }
        for radius in (1.25, 0.53):
            # The narrower bend leaves only 6 cm for the centreline. Neither
            # leg coincides with a row or column of the half-width lattice.
            reference = None
            for shift in (0.0, 0.2, 0.37):
                points = np.array([[0, 0], [8.23, 0], [8.23, 5.32]]) + shift
                domain = shapely.LineString(points).buffer(radius)
                road = pavement(*domain.bounds).mesh
                walk = find_paved_walk(road, domain, *points[::2], **options)
                self.assertIsNotNone(walk)
                self.assertTrue(domain.covers(walk.buffer(0.5, quad_segs=32)))
                self.assertLess(walk.length, 13.55)
                local = shapely.get_coordinates(walk.simplify(1e-6)) - shift
                if reference is None:
                    reference = local
                np.testing.assert_allclose(local, reference, atol=1e-7)

    def test_walk_portals_pass_a_hole_without_cutting_its_corners(self):
        # Both free strips miss the lattice rows at multiples of half a metre.
        domain = shapely.box(-5, -2.26, 5, 2.26) - shapely.box(-2, -1.2, 2, 1.2)
        walk = find_paved_walk(
            pavement(*domain.bounds).mesh,
            domain,
            (-4, 0),
            (4, 0),
            width=1,
            maximum_grade=0.08,
            maximum_crossfall=0.04,
            maximum_sites=2048,
            maximum_traces=256,
        )
        self.assertIsNotNone(walk)
        self.assertTrue(domain.covers(walk.buffer(0.5, quad_segs=32)))

    def test_walk_portals_preserve_strip_limits_and_search_budgets(self):
        points = np.array([[0, 0], [8.23, 0], [8.23, 5.32]])
        course = shapely.LineString(points)
        surface = pavement(*course.buffer(1).bounds).mesh
        options = {
            "width": 1.0,
            "maximum_grade": 0.08,
            "maximum_crossfall": 0.04,
            "maximum_sites": 2048,
            "maximum_traces": 256,
        }
        for changes in (
            {"maximum_traces": 2},
            {"maximum_sites": 4},
            {"maximum_crossfall": 0.02},
        ):
            self.assertIsNone(
                find_paved_walk(
                    surface, course.buffer(0.53), *points[::2], **(options | changes)
                )
            )
        gap = shapely.box(4, -1, 4.05, 1)
        self.assertIsNone(
            find_paved_walk(surface, course.buffer(0.53) - gap, *points[::2], **options)
        )

    def test_walk_search_adds_bearings_when_neighbour_steps_exceed_crossfall(self):
        start, finish = (0, 0), (36, 15)
        course = shapely.LineString([start, (18, 6), finish])
        domain = course.buffer(0.9)
        xy = np.asarray(shapely.box(*domain.bounds).exterior.coords)[:-1]
        surface = Mesh(np.c_[xy, xy @ np.array([0.075, 0.025])], [[0, 1, 2], [0, 2, 3]])
        options = {
            "width": 0.8,
            "maximum_grade": 0.08,
            "maximum_crossfall": 0.02,
            "maximum_sites": 512,
            "maximum_traces": 1536,
        }
        route = find_paved_walk(surface, domain, start, finish, **options)
        self.assertIsNotNone(route)
        self.assertTrue(domain.covers(shapely.force_2d(route).buffer(0.4)))
        self.assertLessEqual(profile_grade(route), 0.08 + 1e-7)
        self.assertIsNone(
            find_paved_walk(
                surface, domain, start, finish, **(options | {"maximum_traces": 1})
            )
        )

    def test_sparse_walk_search_counts_sites_inside_a_long_corridor(self):
        for end in ((44, 15.5), (15.5, 44)):
            start = (0, 0)
            guide = shapely.LineString([start, (22, 22), end])
            corridor = guide.buffer(0.95)
            road = pavement(*corridor.bounds).mesh
            limits = {
                "width": 0.8,
                "maximum_grade": 0.08,
                "maximum_crossfall": 0.08,
                "maximum_traces": 2048,
            }
            self.assertIsNone(
                find_paved_walk(road, corridor, start, end, maximum_sites=64, **limits)
            )
            trace = find_paved_walk(
                road, corridor, start, end, maximum_sites=512, **limits
            )
            self.assertIsNotNone(trace)
            self.assertTrue(corridor.covers(shapely.force_2d(trace).buffer(0.4)))
            self.assertAlmostEqual(trace.length, guide.length, delta=4)

    def test_guided_walk_enters_off_axis_ports_without_a_transverse_step(self):
        guide = shapely.LineString([(0, 0), (10, 0), (24, 2), (36, 2)])
        corridor = guide.buffer(0.53)
        start, finish = (1, 0.005), (35, 2.005)
        trace = find_paved_walk(
            pavement(*corridor.bounds).mesh,
            corridor,
            start,
            finish,
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
            maximum_sites=16,
            maximum_traces=8,
            guides=(guide,),
        )
        self.assertIsNotNone(trace)
        self.assertEqual(trace.coords[0][:2], start)
        self.assertEqual(trace.coords[-1][:2], finish)
        self.assertTrue(corridor.covers(shapely.force_2d(trace).buffer(0.4)))

    def test_wide_walk_rejects_a_step_beside_its_centreline(self):
        main = pavement(0, -0.6, 6, 0.2).mesh
        raised = pavement(0, 0.2, 6, 0.6, intercept=0.05).mesh
        vertices = np.vstack((main.vertices, raised.vertices))
        faces = np.vstack((main.triangles, raised.triangles + len(main.vertices)))
        domain = shapely.box(0, -0.5, 6, 0.5)
        start, end = (0.5, 0), (5.5, 0)
        bounds = {
            "maximum_grade": 0.08,
            "maximum_crossfall": 0.02,
            "maximum_sites": 2048,
            "maximum_traces": 128,
        }
        self.assertIsNone(
            find_paved_walk(
                Mesh(vertices, faces), domain, start, end, width=0.8, **bounds
            )
        )
        self.assertIsNotNone(
            find_paved_walk(
                Mesh(vertices, faces), domain, start, end, width=0.3, **bounds
            )
        )
        vertices[len(main.vertices) :, 2] -= 0.05
        self.assertIsNotNone(
            find_paved_walk(
                Mesh(vertices, faces), domain, start, end, width=0.8, **bounds
            )
        )

    def test_realigning_a_ramp_retains_the_rest_landing_on_its_shared_tail(self):
        existing = pavement(-3, -4, 42, 4).mesh
        receiver = shapely.box(-3, -4, 0, 4)
        ramp = shapely.LineString([(1, 0), (10, 0), (42, 0)])
        rest = (22.0, 23.8)
        alternatives = tuple(
            realigned_walk_layouts(
                ramp,
                np.array([0.0, 0.75]),
                1.8,
                existing,
                surface_index(existing),
                receiver,
                receiver,
                landings=(rest,),
            )
        )
        self.assertTrue(alternatives)
        for line, (stations, _, _, footprint), (interval,), _ in alternatives:
            self.assertLess(footprint.intersection(receiver).area, 1e-6)
            self.assertAlmostEqual(line.coords[0][0], 0)
            np.testing.assert_allclose(
                shapely.get_coordinates(shapely.line_interpolate_point(line, interval)),
                shapely.get_coordinates(shapely.line_interpolate_point(ramp, rest)),
                atol=2e-6,
                rtol=0,
            )
            self.assertTrue(np.isin(interval, stations).all())
        index = surface_index(existing)
        height = SurfaceSampler(existing, xy_tolerance_m=2e-6).partition_heights
        approach = SimpleNamespace(width=1.8, material="sidewalk")
        layout = route_sections(ramp, approach.width, fixed_stations=rest)
        before = _fit_profile(approach, ramp, layout, existing, index, height, (rest,))
        self.assertIsNotNone(before)
        rebuilt = None
        for line, _, intervals, merge in alternatives:
            rebuilt = _fit_walk_lead(
                approach, line, before, True, merge, existing, index, height, intervals
            )
            if rebuilt is not None:
                break
        self.assertIsNotNone(rebuilt)
        shared_tail = np.array(
            [(s, t) for s in np.linspace(21.0, 42, 42) for t in (-0.75, 0, 0.75)]
        )
        np.testing.assert_allclose(
            rebuilt.surface.partition_heights(shared_tail),
            before.surface.partition_heights(shared_tail),
            atol=2e-6,
            rtol=0,
        )

    def test_apron_regrade_keeps_the_native_edge_projections(self):
        x = [0, 0.35, 1, 1.5, 4, 7, 8, 10, 12]
        y = [-1, -0.4, 0, 0.4, 1]
        xx, yy = np.meshgrid(x, y, indexing="ij")
        crossfalls = np.array([0, 0, 0.08, 0.16, 0.12, 0.024, 0, 0, 0])
        points = np.stack((xx, yy, 0.04 * xx + crossfalls[:, None] * yy), axis=-1)
        vertices = points.reshape(-1, 3)
        corners = (
            len(y) * np.arange(len(x) - 1)[:, None] + np.arange(len(y) - 1)
        ).reshape(-1, 1)
        faces = np.vstack((corners + [0, 5, 6], corners + [0, 6, 1]))
        original = Mesh(vertices, faces)
        course = shapely.LineString([(0, 0), (12, 0)])
        approach = SimpleNamespace(width=1.8, material="sidewalk")
        apron = approach_regrade(approach, course, original)
        domain, stop = apron.footprint, apron.stop
        edited = replace_terrain_patch(
            vertices, faces, *apron.pavement, footprint=domain
        )
        check = {
            "width": 0.8,
            "maximum_grade": 0.08,
            "maximum_crossfall": 0.02,
            "maximum_sites": 1024,
            "maximum_traces": 128,
        }
        route = (shapely.box(0, -1, 12, 1), (0.5, 0), (7, 0))
        self.assertIsNone(find_paved_walk(original, *route, **check))
        self.assertIsNotNone(find_paved_walk(Mesh(*edited), *route, **check))
        start = approach.width / 6
        sides = np.asarray(
            [(s, t) for s in np.linspace(start, stop, 100) for t in (-0.9, 0.9)]
        )
        ends = np.asarray(
            [(s, t) for s in (start, stop) for t in np.linspace(-0.9, 0.9, 21)]
        )
        seam = np.vstack((sides, ends))
        np.testing.assert_allclose(
            indexed_surface_elevations(edited)(seam),
            indexed_surface_elevations((vertices, faces))(seam),
            atol=2e-6,
            rtol=0,
        )

    def test_planned_walk_keeps_its_bearing_between_grid_directions(self):
        heading = np.deg2rad([12.5, 32.5])
        coordinates = np.vstack(
            (
                np.zeros(2),
                np.cumsum(12 * np.c_[np.cos(heading), np.sin(heading)], axis=0),
            )
        )
        guide = shapely.LineString(coordinates)
        domain = guide.buffer(0.55)
        xy = np.asarray(shapely.box(*domain.bounds).exterior.coords)[:-1]
        slope = 0.079 * np.array([np.cos(np.pi / 8), np.sin(np.pi / 8)])
        surface = Mesh(np.c_[xy, xy @ slope], [[0, 1, 2], [0, 2, 3]])
        bounds = {
            "width": 0.8,
            "maximum_grade": 0.08,
            "maximum_crossfall": 0.02,
            "maximum_sites": 10_000,
            "maximum_traces": 3,
        }
        endpoints = coordinates[[0, -1]]
        self.assertIsNone(find_paved_walk(surface, domain, *endpoints, **bounds))
        guides = tuple(shapely.LineString(coordinates[i : i + 2]) for i in (0, 1))
        path = find_paved_walk(surface, domain, *endpoints, guides=guides, **bounds)
        self.assertIsNotNone(path)
        self.assertAlmostEqual(path.length, 24, delta=2e-6)
        junction = coordinates[1]
        branch = shapely.LineString([junction, junction + (0, 4)])
        branched = find_paved_walk(
            surface, domain, *endpoints, guides=(*guides, branch), **bounds
        )
        self.assertIsNotNone(branched)
        self.assertAlmostEqual(branched.length, 24, delta=2e-6)
        tighter = bounds | {"maximum_crossfall": 0.01}
        self.assertIsNone(
            find_paved_walk(surface, domain, *endpoints, guides=guides, **tighter)
        )

    def test_rotated_surface_bounds_keep_oblique_grades_inside_the_limit(self):
        mesh = Mesh([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
        area = shapely.Polygon(mesh.vertices[:, :2])
        bands = ((shapely.box(-2, -2, -1, -1), np.eye(2)),)

        def accepts(frames, grade, angle):
            system, rhs, _, _ = junction_grade_constraints(
                mesh,
                area,
                (),
                area,
                bands,
                0.08,
                0.02,
                surface_grade=0.08,
                surface_frames=frames,
            )
            change = [0, grade * np.cos(angle), grade * np.sin(angle), 0]
            return np.all(system @ change <= rhs + 1e-10)

        self.assertFalse(accepts(1, 0.07, 0))
        self.assertTrue(accepts(4, 0.07, 0))
        self.assertTrue(accepts(4, 0.08, np.pi / 16))
        self.assertFalse(accepts(4, 0.08001, np.pi / 16))

    def test_bent_crossing_limits_crossfall_along_both_legs(self):
        mesh = Mesh([[0, 0, 0], [2, 0, 0.16], [0, 2, 0]], [[0, 1, 2]])
        area = shapely.Polygon(mesh.vertices[:, :2])
        course = shapely.LineString([(0, 0), (1, 0.35), (2, 0)])
        walk = route_area(course, 0.8)
        bands = walking_grade_bands(course, walk, 0.8)
        chord, chord_limit, _, _ = junction_grade_constraints(
            mesh, area, (), area, bands[:1], 0.08, 0.02
        )
        system, limits, _, _ = junction_grade_constraints(
            mesh, area, (), area, bands, 0.08, 0.02
        )
        flat_chord = np.zeros(4)
        self.assertTrue(np.all(chord @ flat_chord <= chord_limit + 1e-9))
        self.assertTrue(np.any(system @ flat_chord > limits + 1e-9))
        self.assertTrue(np.all(system @ [0, -0.06, 0, 0] <= limits + 1e-9))

    def test_finished_walk_bounds_a_steep_face_outside_the_swept_route(self):
        mesh = Mesh([[0, 0, 0], [1, 0, 1], [0, 1, 0]], [[0, 1, 2]])
        area = shapely.Polygon(mesh.vertices[:, :2])
        bands = ((shapely.box(-2, -2, -1, -1), np.eye(2)),)
        baseline, reference, _, _ = junction_grade_constraints(
            mesh, area, (), shapely.Polygon(), bands, 0.08, 0.02
        )
        finished, limits, _, _ = junction_grade_constraints(
            mesh, area, (), shapely.Polygon(), bands, 0.08, 0.02, surface_grade=0.55
        )
        unchanged = np.zeros(4)
        self.assertTrue(np.all(baseline @ unchanged <= reference))
        self.assertTrue(np.any(finished @ unchanged > limits))
        self.assertTrue(np.all(finished @ [0, -0.7, 0, 0] <= limits))

    def test_ramp_and_retaining_edges_share_the_noded_ground_correction(self):
        area = shapely.box(0, -1, 4, 1)
        ramp = pavement(*area.bounds)
        floor = Passage(
            SimpleNamespace(footprint=area), SurfaceSampler(ramp.mesh), np.empty(0)
        )
        contact = np.array([[[0.0, -1, 0.0], [4.0, -1, 0.12]]])
        patch = shapely.box(0, -1, 2, 1)
        field = patch_mesh(
            patch, lambda xy: -0.04 * (1 - abs(xy[:, 0] - 1)), np.zeros(2), 1
        )
        built, ((edge, bank),) = refit_ramp(
            floor, ((contact, contact[..., 2] - 0.4),), field, patch
        )
        nodes = edge[..., :2].reshape(-1, 2)
        self.assertTrue(np.any(nodes[:, 0] == 1))
        np.testing.assert_allclose(edge[..., 2] - bank, 0.4, atol=1e-9)
        np.testing.assert_allclose(
            built.surface.partition_heights(nodes), edge[..., 2].ravel(), atol=2e-6
        )
        np.testing.assert_allclose(
            built.surface.partition_heights(np.array([[1, 0], [3, 0]])),
            [-0.01, 0.09],
            atol=2e-6,
        )

    def test_steep_walk_rejoins_the_same_pavement_off_axis(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}

        def height(xy):
            x, y = xy.T
            return 0.025 * x + 0.32 * np.maximum(
                0, 1 - abs(x + 13.5) / 1.6
            ) * np.maximum(0, 1 - abs(y) / 3.5)

        world = assemble(
            SimpleNamespace(
                height=height,
                features=[
                    ("transportation", shapely.LineString([(-15, -9), (-15, 9)]), foot),
                    ("transportation", shapely.LineString([(10, 0), (16, 0)]), foot),
                    (
                        "transportation",
                        shapely.LineString([(-15, 0), (10, 0)]),
                        foot | {"layer": -1, "id": 22},
                    ),
                ],
            ),
            28,
        )
        (approach,) = world.architecture.relative_walk_approaches
        (ramp,) = world.architecture.relative_walk_ramps
        x, y = approach.course.coords[0]
        self.assertAlmostEqual(x, -14.1)
        self.assertGreater(abs(y), approach.width)
        self.assertEqual(approach.course.coords[-1], (10, 0))
        self.assertLessEqual(approach.centreline_grade, 0.080001)
        walk_height = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        for edge in ramp.route.sections[[0, -1]]:
            self.assertAlmostEqual(np.linalg.norm(edge[1] - edge[0]), approach.width)
            seam = np.linspace(edge[0], edge[1], 9)
            np.testing.assert_allclose(walk_height(seam), height(seam), atol=2e-6)
        self.assertFalse(np.isfinite(walk_height(np.array([[-13.75, 0.0]]))).any())

    def test_walk_panel_continuity_requires_matching_seams_and_no_overlap(self):
        def continuous(second, swept):
            vertices = [(0, 0, 0), (4, 0, 0), (0, 4, .4), *second]
            mesh = Mesh(vertices, [[0, 1, 2], [3, 4, 5]])
            return _continuous_panels(mesh, surface_index(mesh), np.arange(2), swept)

        full = shapely.box(-5, -5, 5, 5)
        shared = [(4, 0, 0), (0, 0, 0), (0, -4, -.1)]
        with patch("outshine.architecture.transport.paved_walk_routes._pair_batches", side_effect=AssertionError):
            self.assertTrue(continuous(shared, full))
        raised = [(4, 0, .01), *shared[1:]]
        self.assertFalse(continuous(raised, full))
        self.assertTrue(continuous(raised, shapely.box(-1, -1, .0001, 1)))
        # A T-junction or an interior overlap can have no repeated XY coordinates.
        self.assertFalse(continuous([(2, 0, .1), (1, -2, .1), (3, -2, .1)], full))
        self.assertFalse(continuous([(1, 1, .4), (2, 1, .4), (1, 2, .4)], full))

    def test_reused_walk_surface_keeps_route_limits_and_domains_independent(self):
        mesh = Mesh(
            [[-4, -2, 0], [4, -2, 0], [4, 2, .2], [-4, 2, .2]],
            [[0, 1, 2], [2, 3, 0]],
        )
        support = PavedWalkSurface(mesh)
        domain = shapely.box(-4, -2, 4, 2)

        def route(area, crossfall):
            return find_paved_walk(
                support, area, (-2, 0), (2, 0), width=1, maximum_grade=.01,
                maximum_crossfall=crossfall, maximum_sites=100, maximum_traces=1,
            )

        first = route(domain, .06)
        self.assertIsNotNone(first)
        with patch("outshine.architecture.transport.paved_walk_routes.surface_index", side_effect=AssertionError):
            self.assertIsNone(route(domain, .02))
            self.assertIsNone(route(domain.difference(shapely.box(-1, -2, 1, 2)), .06))
            self.assertEqual(route(domain, .06), first)

    def test_paved_walk_takes_a_supported_detour_under_a_grade_limit(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}

        def height(xy):
            x, y = xy.T
            return 0.7 * np.maximum(0, 1 - abs(x) / 2) * np.maximum(0, 1 - y / 3)

        start, end = (-7, 0), (7, 0)
        source = SimpleNamespace(
            height=height,
            features=[
                ("transportation", shapely.LineString([(-8, 0), (8, 0)]), foot),
                (
                    "transportation",
                    shapely.LineString([start, (-7, 4), (7, 4), end]),
                    foot,
                ),
            ],
        )
        world = assemble(source, 12)
        window = shapely.box(-9, -2, 9, 6)
        direct = world.paved_walk_route(
            start, end, window, width=1.0, maximum_grade=0.8
        )
        self.assertAlmostEqual(direct.length, 14)
        self.assertGreater(profile_grade(direct), 0.08)
        detour = world.paved_walk_route(
            start, end, window, width=1.0, maximum_grade=0.08
        )
        self.assertIsNotNone(detour)
        self.assertGreater(detour.bounds[3], 2.5)
        self.assertLessEqual(profile_grade(detour), 0.080001)
        self.assertEqual(detour.coords[0][:2], start)
        self.assertEqual(detour.coords[-1][:2], end)

    def test_walk_checks_the_crossfall_outside_its_flat_centreline(self):
        xy = np.array(
            [
                [-3, -2],
                [3, -2],
                [-3, 0.25],
                [3, 0.25],
                [-3, 2],
                [3, 2],
            ]
        )
        surface = Mesh(
            np.c_[xy, 0.12 * np.maximum(0, xy[:, 1] - 0.25)],
            [[0, 1, 2], [1, 3, 2], [2, 3, 4], [3, 5, 4]],
        )
        domain = shapely.box(-3, -2, 3, 2)
        search = {"maximum_grade": 0.08, "maximum_sites": 1024, "maximum_traces": 64}
        wide = find_paved_walk(surface, domain, (-2, 0), (2, 0), width=1, **search)
        self.assertEqual(profile_grade(wide), 0)
        self.assertIsNone(
            find_paved_walk(
                surface,
                domain,
                (-2, 0),
                (2, 0),
                width=1,
                maximum_crossfall=0.02,
                **search,
            )
        )
        narrow = find_paved_walk(
            surface,
            domain,
            (-2, 0),
            (2, 0),
            width=0.4,
            maximum_crossfall=0.02,
            **search,
        )
        self.assertEqual(narrow.length, 4)

    def test_long_walk_fits_full_width_rest_landings_in_the_built_surface(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}

        def height(xy):
            x, y = xy.T
            return 0.03 * x + 0.42 * np.clip((x - 5) / 3, 0, 1) + 0.025 * y

        source = SimpleNamespace(
            height=height,
            features=[
                ("transportation", shapely.LineString([(-41, 0), (-35, 0)]), foot),
                ("transportation", shapely.LineString([(37, 0), (43, 0)]), foot),
                (
                    "transportation",
                    shapely.LineString([(-35, 0), (37, 0)]),
                    foot | {"layer": -1, "id": 22},
                ),
            ],
        )
        world = assemble(source, 45)
        (ramp,) = world.architecture.relative_walk_ramps
        self.assertEqual(len(ramp.route.level_intervals), 2)
        walk_height = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        for low, high in ramp.route.level_intervals:
            self.assertAlmostEqual(high - low, 1.8)
            row = np.searchsorted(ramp.route.station, [low, high])
            spans = ramp.route.sections[row]
            points = np.linspace(spans[0], spans[1], 9)
            across = np.linspace(points[:, 0], points[:, 1], 5)[1:-1].reshape(-1, 2)
            heights = walk_height(across)
            self.assertTrue(np.isfinite(heights).all())
            self.assertLess(np.ptp(heights), 2e-6)
        for edge in ramp.route.sections[[0, -1]]:
            np.testing.assert_allclose(walk_height(edge), height(edge), atol=2e-6)

    def test_inferred_steep_walk_gets_a_retained_grade_with_fixed_contacts(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}

        def height(xy):
            x, y = xy.T
            return 0.035 * x + 0.45 * np.clip((x - 5) / 3, 0, 1) + 0.04 * y

        source = SimpleNamespace(
            height=height,
            features=[
                ("transportation", shapely.LineString([(-20, 0), (-9.5, 0)]), foot),
                ("transportation", shapely.LineString([(12.6, 0), (20, 0)]), foot),
                (
                    "transportation",
                    shapely.LineString([(-10, 0), (13, 0)]),
                    foot | {"layer": -1, "id": 22},
                ),
            ],
        )
        world = assemble(source, 24)
        (ramp,) = world.architecture.relative_walk_ramps
        np.testing.assert_allclose(
            np.asarray(ramp.route.line.coords)[[0, -1]],
            [(-9.5, 0), (12.6, 0)],
            atol=5e-6,
        )
        ground_z = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        stations = np.linspace(0, ramp.route.line.length, 201)
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(ramp.route.line, stations)
        )
        elevation = ground_z(xy)
        self.assertTrue(np.isfinite(elevation).all())
        self.assertLessEqual(
            np.max(abs(np.diff(elevation) / np.diff(stations))), 0.0801
        )
        self.assertGreater(float(np.max(elevation - height(xy))), 0.10)
        for edge in ramp.route.sections[[0, -1]]:
            np.testing.assert_allclose(ground_z(edge), height(edge), atol=2e-6)
        self.assertGreater(len(world["retaining wall"][1]), 0)

    def test_walk_grade_resolves_short_faces_and_rejects_a_gap(self):
        stations = np.array([0.0, 1.05, 1.10, 2.0])
        xy = np.column_stack((np.repeat(stations, 2), np.tile([-1, 1], 4)))
        points = np.c_[xy, np.repeat([0.0, 0.0, 0.02, 0.02], 2)]
        faces = np.vstack([[[i, i + 2, i + 3], [i, i + 3, i + 1]] for i in (0, 2, 4)])
        course = shapely.LineString([(0.01, 0), (1.09, 0), (1.99, 0)])
        continuous = Mesh(points, faces)
        profile = pavement_route_profile(continuous, surface_index(continuous), course)
        self.assertAlmostEqual(profile_grade(profile), 0.4)
        gap = Mesh(points, faces[[0, 1, 4, 5]])
        self.assertIsNone(pavement_route_profile(gap, surface_index(gap), course))

    def test_relative_walk_uses_ground_from_an_observed_contact_to_an_obstruction(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}
        source = SimpleNamespace(
            height=lambda xy: 0.03 * xy[:, 0],
            features=[
                ("transportation", shapely.LineString([(-10, 0.5), (1, 0.5)]), foot),
                (
                    "transportation",
                    shapely.LineString([(0, 0), (14, 0)]),
                    foot | {"layer": -1, "id": 22},
                ),
                (
                    "transportation",
                    shapely.LineString([(8, -12), (8, 12)]),
                    {"class": "service"},
                ),
                (
                    "transportation",
                    shapely.LineString([(1, 6), (5, 6)]),
                    foot | {"layer": -1, "id": 23},
                ),
            ],
        )
        world = assemble(source, 20)
        (approach,) = world.architecture.relative_walk_approaches
        self.assertEqual((approach.source, approach.source_layer), (22, -1))
        self.assertAlmostEqual(approach.course.length, 5.4, delta=0.002)
        self.assertAlmostEqual(approach.centreline_grade, 0.03, delta=2e-6)
        self.assertEqual(
            tuple(shapely.force_2d(approach.walking_profile).coords)[-1],
            tuple(approach.course.coords)[-1],
        )
        ground_z = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        np.testing.assert_allclose(ground_z([[0, 0], [3, 0]]), [0, 0.09], atol=2e-6)
        walk_z = indexed_surface_elevations(world["sidewalk"])
        self.assertFalse(np.isfinite(walk_z([[8, 0], [13, 0], [3, 6]])).any())
        layer, axis, tags = source.features[0]
        source.features[0] = layer, axis, tags | {"surface": "paving_stones"}
        mixed = assemble(source, 20)
        (mixed_approach,) = mixed.architecture.relative_walk_approaches
        self.assertEqual(mixed_approach.material, "sidewalk")
        self.assertAlmostEqual(mixed_approach.centreline_grade, 0.03, delta=2e-6)
        paving_z = indexed_surface_elevations(mixed.ground_pavement("paving"))
        self.assertAlmostEqual(paving_z([[0, 0]])[0], 0, delta=2e-6)
        source.features[0] = layer, axis, tags | {"access": "private"}
        private = assemble(source, 20)
        self.assertFalse(private.architecture.relative_walk_approaches)

    def test_relative_walk_bypasses_a_building_edge_at_its_planned_width(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}
        building = shapely.box(5, 0.35, 13, 6)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", building, {"render_height": 8, "render_min_height": 0}),
                ("transportation", shapely.LineString([(-10, 0), (1, 0)]), foot),
                (
                    "transportation",
                    shapely.LineString([(0, 0), (24, 0)]),
                    foot | {"layer": -1, "id": 22},
                ),
                (
                    "transportation",
                    shapely.LineString([(20, -10), (20, 10)]),
                    {"class": "service"},
                ),
            ],
        )
        world = assemble(source, 28)
        (approach,) = world.architecture.relative_walk_approaches
        west, south, east, _ = approach.course.bounds
        self.assertEqual(west, 0)
        self.assertLess(south, -0.55)
        self.assertAlmostEqual(east, 17.4, delta=0.002)
        self.assertLess(approach.footprint.intersection(building).area, 1e-9)
        self.assertLess(
            approach.course.buffer(0.9, cap_style="flat")
            .difference(approach.footprint)
            .area,
            5e-6,
        )
        ground_z = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        along = np.linspace(0.01, approach.course.length - 0.01, 201)
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(approach.course, along)
        )
        np.testing.assert_allclose(ground_z(xy), 0, atol=2e-6)

    def test_relative_walk_crossing_requires_both_paved_landings(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}
        road = shapely.LineString([(10, -20), (10, 20)])
        features = [
            ("transportation", shapely.LineString([(-8, 0), (1, 0)]), foot),
            ("transportation", shapely.LineString([(18, 0), (26, 0)]), foot),
            (
                "transportation",
                shapely.LineString([(0, 0), (20, 0)]),
                foot | {"layer": -1, "id": 22},
            ),
            ("transportation", road, {"class": "service", "id": 11}),
        ]
        height = lambda xy: 0.03 * xy[:, 0]
        source = SimpleNamespace(height=height, features=features)
        world = assemble(source, 32)
        (crossing,) = world.architecture.ground_crosswalks
        window = shapely.box(3, -2, 17, 2)
        walk = world.paved_walk_route(
            (5, 0), (15, 0), window, width=0.9, maximum_grade=0.08
        )
        self.assertIsNotNone(walk)
        self.assertAlmostEqual(profile_grade(walk), 0.03)
        self.assertIsNone(
            world.paved_walk_route(
                (5, 0), (15, 0), window, width=2.0, maximum_grade=0.08
            )
        )
        self.assertEqual((crossing.source, crossing.road), (22, 11))
        self.assertEqual(len(crossing.landings), 2)
        self.assertAlmostEqual(crossing.centreline_grade, 0.03)
        xyz = shapely.get_coordinates(crossing.walking_profile, include_z=True)
        np.testing.assert_allclose(xyz[:, 2], height(xyz[:, :2]), atol=2e-6)
        landing_samples = [[8, 0], [12, 0]]
        road_z = indexed_surface_elevations(world.ground_pavement("road"))
        walk_z = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        soil_z = indexed_surface_elevations(world["ground"])
        np.testing.assert_allclose(walk_z(landing_samples), [0.24, 0.36], atol=2e-6)
        self.assertFalse(np.isfinite(soil_z(landing_samples)).any())
        self.assertAlmostEqual(road_z([[10, 0]])[0], 0.3)
        reordered = [
            (layer, axis.reverse(), tags) for layer, axis, tags in reversed(features)
        ]
        (replayed,) = assemble(
            SimpleNamespace(height=height, features=reordered), 32
        ).architecture.ground_crosswalks
        self.assertEqual((replayed.source, replayed.road), (22, 11))
        self.assertEqual(replayed.course, crossing.course)
        self.assertAlmostEqual(
            shapely.union_all(replayed.landings)
            .symmetric_difference(shapely.union_all(crossing.landings))
            .area,
            0,
        )
        layer, axis, tags = features[2]
        without_id = [*features]
        without_id[2] = layer, axis, {k: v for k, v in tags.items() if k != "id"}
        (anonymous,) = assemble(
            SimpleNamespace(height=height, features=without_id), 32
        ).architecture.ground_crosswalks
        self.assertEqual(anonymous.source, shapely.normalize(axis))

        for label, routes, grade in (
            ("missing anchor", [features[0], *features[2:]], height),
            (
                "pedestrian access prohibited",
                [
                    *features[:3],
                    ("transportation", road, {"class": "service", "foot": "no"}),
                ],
                height,
            ),
            (
                "second road touches the corridor",
                [
                    *features,
                    (
                        "transportation",
                        shapely.LineString([(10, 2.3), (25, 2.3)]),
                        {"class": "service"},
                    ),
                ],
                height,
            ),
            ("steep pavement", features, lambda xy: 0.14 * xy[:, 0]),
        ):
            with self.subTest(label=label):
                sample = assemble(SimpleNamespace(height=grade, features=routes), 32)
                self.assertEqual(sample.architecture.ground_crosswalks, ())
                blocked = indexed_surface_elevations(sample.ground_pavement("sidewalk"))
                self.assertFalse(np.isfinite(blocked(landing_samples)).any())
                self.assertIsNone(
                    sample.paved_walk_route(
                        (5, 0), (15, 0), window, width=0.9, maximum_grade=0.3
                    )
                )

    def test_relative_walk_crossing_moves_both_landings_away_from_a_tight_turn(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}
        incoming = shapely.LineString([(0, -22), (0, 0)])
        outgoing = shapely.LineString([(0, 0), (22, 0)])

        def fit(y, direction, *, occupied=False):
            features = [
                ("transportation", shapely.LineString([(-14, y), (-8, y)]), foot),
                ("transportation", shapely.LineString([(8, y), (14, y)]), foot),
                (
                    "transportation",
                    shapely.LineString([(-9, y), (9, y)]),
                    foot | {"layer": -1, "id": 22},
                ),
                (
                    "transportation",
                    incoming,
                    {"class": "service", "oneway": 1, "id": 11},
                ),
                (
                    "transportation",
                    outgoing,
                    {"class": "service", "oneway": direction, "id": 12},
                ),
            ]
            if occupied:
                features.append(
                    (
                        "building",
                        shapely.box(1.8, -10, 5, -4.25),
                        {"id": 41, "render_height": 8, "render_min_height": 0},
                    )
                )
            return assemble(
                SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=features),
                30,
            )

        shifted = fit(-3.2, 1)
        self.assertEqual(len(shifted.architecture.relative_walk_approaches), 2)
        (crossing,) = shifted.architecture.ground_crosswalks
        self.assertEqual((crossing.source, crossing.road), (22, 11))
        self.assertAlmostEqual(crossing.span.centroid.y, -4.05)
        np.testing.assert_allclose(
            shapely.get_coordinates(crossing.course)[[0, -1], 1], -3.2
        )
        self.assertEqual(len(crossing.landings), 2)
        self.assertEqual(len(crossing.warning_pavers), 2)
        self.assertEqual(crossing.centreline_grade, 0)
        walk_mesh = shifted.ground_pavement_mesh(("sidewalk", "paving"))
        walked = indexed_surface_elevations((walk_mesh.vertices, walk_mesh.triangles))
        walked_xy = shapely.get_coordinates(
            shapely.line_interpolate_point(
                crossing.course, np.linspace(0, 1, 101), normalized=True
            )
        )
        on_land = np.abs(walked_xy[:, 0]) > 1.7
        self.assertTrue(np.isfinite(walked(walked_xy[on_land])).all())
        self.assertFalse(np.isfinite(walked([[-2, -2.5], [2, -2.5]])).any())

        blocked = fit(-3.2, 1, occupied=True)
        self.assertEqual(len(blocked.architecture.relative_walk_approaches), 2)
        self.assertEqual(blocked.architecture.ground_crosswalks, ())
        paved = indexed_surface_elevations(blocked.ground_pavement("sidewalk"))
        self.assertFalse(np.isfinite(paved([[-2.1, -3.2], [2.1, -3.2]])).any())
        for y, direction in ((-3.2, -1), (-8, 1)):
            with self.subTest(y=y, direction=direction):
                (crossing,) = fit(y, direction).architecture.ground_crosswalks
                self.assertEqual((crossing.source, crossing.road), (22, 11))
                self.assertAlmostEqual(crossing.span.centroid.y, y)
                self.assertEqual(len(crossing.landings), 2)

    def test_walk_frontage_reserves_width_between_a_road_and_a_building(self):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}
        lot = shapely.box(5, 0.3, 13, 6)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                (
                    "building",
                    lot,
                    {"id": 41, "render_height": 8, "render_min_height": 0},
                ),
                ("transportation", shapely.LineString([(-10, 0), (1, 0)]), foot),
                (
                    "transportation",
                    shapely.LineString([(0, 0), (24, 0)]),
                    foot | {"layer": -1, "id": 22},
                ),
                (
                    "transportation",
                    shapely.LineString([(3, -2.1), (16, -2.1)]),
                    {"class": "service"},
                ),
            ],
        )
        world = assemble(source, 28)
        (approach,) = world.architecture.relative_walk_approaches
        self.assertGreater(approach.course.length, 24)
        change = next(
            a
            for a in world.architecture.building_adjustments
            if a.reason == "walk frontage route:22"
        )
        self.assertTrue(change.original.geometry.equals(lot))
        (new_lot,) = change.adjusted
        self.assertTrue(new_lot.geometry.covers(shapely.box(5, 1.5, 13, 6)))
        self.assertLess(approach.footprint.intersection(new_lot.geometry).area, 1e-8)
        ground_z = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        along = np.linspace(0.01, approach.course.length - 0.01, 201)
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(approach.course, along)
        )
        np.testing.assert_allclose(ground_z(xy), 0, atol=2e-6)

    def test_closed_driveway_inside_public_crossing_adds_no_second_span(self):
        street = (
            "transportation",
            shapely.LineString([(-30, 0), (30, 0)]),
            {"class": "primary", "oneway": 1, "surface": "paved", "id": 1},
        )
        walk = (
            "transportation",
            shapely.LineString([(0, -18), (0, 18)]),
            {"class": "path", "subclass": "footway", "surface": "paved", "id": 3},
        )
        driveway_axis = shapely.LineString([(-15, -9), (6, 0)])
        for grade, extra in (
            (0, {}),
            (0.04, {}),
            (0, {"foot": "no"}),
            (0, {"crossing": "no"}),
            (0, {"bus": "yes"}),
        ):
            with self.subTest(grade=grade, extra=extra):
                driveway = (
                    "transportation",
                    driveway_axis,
                    {"class": "service", "access": "no", "id": 2, **extra},
                )
                source = SimpleNamespace(
                    height=lambda xy, slope=grade: xy[:, 0] * slope,
                    features=[street, driveway, walk],
                )
                world = assemble(source, 25)
                crossings = world.architecture.ground_crosswalks
                if extra:
                    self.assertFalse(crossings)
                    continue
                (crossing,) = crossings
                self.assertEqual(crossing.road, 1)
                self.assertFalse(crossing.additional_roads)
                self.assertEqual(len(crossing.warning_pavers), 2)
                for band in crossing.warning_pavers:
                    self.assertAlmostEqual(band.area, 0.45 * crossing.width)
                if grade:
                    self.assertGreater(crossing.profile_change_m, 0)
                reach = crossing.course.length / 2 if grade else 8
                for y in (-reach, reach):
                    route = world.paved_walk_route(
                        (0, y),
                        (0, -y),
                        shapely.box(-3, -9, 3, 9),
                        width=0.9,
                        maximum_grade=0.08,
                        maximum_crossfall=0.02,
                    )
                    self.assertIsNotNone(route)

        skew = (walk[0], shapely.LineString([(-1.4, -18), (1.4, 18)]), walk[2])
        closed = ("transportation", driveway_axis, {"class": "service", "access": "no"})
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)), features=[street, closed, skew]
        )
        (crossing,) = assemble(source, 25).architecture.ground_crosswalks
        self.assertEqual(len(crossing.warning_pavers), 2)
        for band in crossing.warning_pavers:
            self.assertAlmostEqual(band.area, band.convex_hull.area)

    def test_divided_road_keeps_a_continuous_grade_across_the_refuge(self):
        roads = [
            (
                "transportation",
                shapely.LineString([(-30, y), (30, y)]),
                {"class": "minor", "oneway": 1, "surface": "paved", "id": index},
            )
            for index, y in enumerate((-5, 5), 1)
        ]
        walk = (
            "transportation",
            shapely.LineString([(0, -18), (0, 18)]),
            {"class": "path", "subclass": "cycleway", "foot": "designated", "id": 3},
        )
        service = (
            "transportation",
            shapely.LineString([(-30, -12.25), (30, -12.25)]),
            {"class": "service", "access": "no", "surface": "paved", "id": 4},
        )
        source = SimpleNamespace(
            height=lambda xy: 0.05 * xy[:, 0] - 0.01 * xy[:, 1],
            features=[*roads, walk, service],
        )
        world = assemble(source, 25)
        first, second = world.architecture.ground_crosswalks
        refuge = shapely.Point(0, 0).buffer(0.45)
        for crossing in (first, second):
            self.assertFalse(crossing.footprint.intersects(refuge))
            self.assertTrue(crossing.grade_reservation.covers(refuge))
        route = world.paved_walk_route(
            (0, -15.75),
            second.course.coords[-1],
            shapely.box(-3, -17, 3, 11),
            width=0.9,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(route)

    def test_refuge_connects_to_a_skew_crossing_on_a_side_branch(self):
        roads = [
            (
                "transportation",
                shapely.LineString([(-32, y), (32, y)]),
                {"class": kind, "oneway": 1, "surface": "paved", "id": index},
            )
            for index, (y, kind) in enumerate(
                ((-10, "minor"), (0, "minor"), (12, "primary")), 1
            )
        ]
        walks = [
            (
                "transportation",
                shapely.LineString(points),
                {
                    "class": "path",
                    "subclass": "cycleway",
                    "foot": "designated",
                    "id": index,
                },
            )
            for index, points in enumerate(
                ([(0, -24), (0, 6), (15, 6)], [(0, 6), (0, 7), (5, 17), (6, 24)]), 4
            )
        ]
        source = SimpleNamespace(
            height=lambda xy: 0.05 * xy[:, 0] - 0.01 * xy[:, 1],
            features=[*roads, *walks],
        )
        world = assemble(source, 30)
        self.assertEqual(sum(c.marked for c in world.architecture.ground_crosswalks), 2)
        for start, end in (
            ((0, -13.65), (5, 17)),
            ((5, 17), (0, -13.65)),
            ((0, -13.2), (5.006, 17)),
            ((5.006, 17), (0, -13.2)),
        ):
            trace = world.paved_walk_route(
                start,
                end,
                shapely.box(-3, -16, 9, 20),
                width=0.9,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
                maximum_traces=8,
            )
            self.assertIsNotNone(trace)
            self.assertTrue(trace.dwithin(shapely.Point(0, 7), 0.01))

    def test_unmarked_shared_path_keeps_a_level_strip_across_a_sloping_road(self):
        def height(xy):
            return 0.05 * xy[:, 0] - 0.01 * xy[:, 1]

        source = SimpleNamespace(
            height=height,
            features=[
                (
                    "transportation",
                    shapely.LineString([(-30, 0), (30, 0)]),
                    {"class": "primary", "surface": "paved", "id": 11},
                ),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {
                        "class": "path",
                        "subclass": "cycleway",
                        "foot": "designated",
                        "crossing": "unmarked",
                    },
                ),
            ],
        )
        world = assemble(source, 25)
        (crossing,) = world.architecture.ground_crosswalks
        self.assertFalse(crossing.stripes())
        route = world.paved_walk_route(
            crossing.course.coords[0],
            crossing.course.coords[-1],
            shapely.box(-3, -9, 3, 9),
            width=0.9,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(route)
        outer = np.asarray([[-18, 0], [18, 0]])
        pavement = indexed_surface_elevations(world.ground_pavement("road"))
        np.testing.assert_allclose(pavement(outer), height(outer), atol=2e-6)

    def test_local_crossing_reprofiles_pavement_and_preserves_outer_contacts(self):
        def height(xy):
            return 0.05 * xy[:, 0] - 0.01 * xy[:, 1]

        source = SimpleNamespace(
            height=height,
            features=[
                (
                    "transportation",
                    shapely.LineString([(-30, 0), (30, 0)]),
                    {"class": "minor", "surface": "paved", "id": 11},
                ),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {"class": "path", "subclass": "footway", "footway": "crossing"},
                ),
            ],
        )
        world = assemble(source, 25)
        (crossing,) = world.architecture.ground_crosswalks
        self.assertGreater(crossing.profile_change_m, 0.02)
        self.assertLess(crossing.profile_change_m, 0.05)
        trace = world.paved_walk_route(
            (0, -3),
            (0, 3),
            shapely.box(-3, -6, 3, 6),
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(trace)
        stations = np.asarray([[-18, 2], [18, -2], [-18, 0], [18, 0]])
        pavement = indexed_surface_elevations(world.ground_pavement("road"))
        np.testing.assert_allclose(pavement(stations), height(stations), atol=2e-6)
        stripe_centres = shapely.get_coordinates(
            [s.centroid for s in crossing.stripes()]
        )
        np.testing.assert_allclose(
            road_finish(world, "pavement paint")(stripe_centres),
            pavement(stripe_centres),
            atol=2e-6,
        )

    def test_fork_crossing_keeps_both_landings_inside_a_clipped_road(self):
        def height(xy):
            return 0.065 * xy[:, 0] - grade * xy[:, 1]

        axis = shapely.LineString([(1, -22), (0, -10), (0, 20)])
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        road = shapely.LineString([(-25, 3), (25, 3)])
        side = shapely.LineString([(-10, -6), (0.3, -6)])
        for grade, walk in product((0.04, 0.065), (axis, axis.reverse())):
            source = SimpleNamespace(
                height=height,
                features=[
                    (
                        "transportation",
                        road,
                        {
                            "class": "secondary",
                            "surface": "paved",
                            "id": 11,
                            "oneway": 1,
                        },
                    ),
                    ("transportation", walk, tags | {"id": 2}),
                    ("transportation", side, tags | {"id": 3}),
                ],
            )
            with audit_ties() as rows:
                world = assemble(source, 12)
            (entry,) = (row for row in rows if row.get("fork_landing"))
            if grade == 0.04:
                self.assertEqual(entry["extra_rise_m"], 0)
            else:
                self.assertGreater(entry["excluded_rise_m"], 0)
                self.assertAlmostEqual(
                    entry["extra_rise_m"] - entry["excluded_rise_m"], 1e-6
                )
                self.assertIn("margin", entry)
            (crossing,) = world.architecture.ground_crosswalks
            self.assertGreater(crossing.profile_change_m, 0)
            path = crossing.connected_course
            self.assertIsNotNone(path)
            np.testing.assert_allclose(path.coords, [(0, -2.05), (0, 7.15)], atol=2e-6)
            for guide in (path, path.reverse()):
                route = world.paved_walk_route(
                    *guide.coords,
                    guide.buffer(2),
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                    maximum_traces=1,
                )
                self.assertIsNotNone(route)
                self.assertAlmostEqual(route.length, path.length)
            # Retain the scene boundary on the carriageway.
            pavement = indexed_surface_elevations(world.ground_pavement("road"))
            xy = np.array([[-12.0, 3.0], [12.0, 3.0]])
            np.testing.assert_allclose(pavement(xy), height(xy), atol=2e-6)

    def test_junction_grade_intersects_both_native_limits_on_one_grid_face(self):
        vertices = np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0]])
        mesh = Mesh(vertices, [[0, 1, 2]])
        area = shapely.Polygon(vertices[:, :2])
        halves = shapely.intersection(
            area, [shapely.box(0, 0, 1, 2), shapely.box(1, 0, 2, 2)]
        )
        subdivision = GradeSubdivision(
            halves, np.zeros(2, dtype=int), np.array([[0, 0.03], [0, 0.06]]), None
        )
        constraints, bounds, _, _ = junction_grade_constraints(
            mesh,
            area,
            (),
            area,
            ((area, np.eye(2)),),
            0.08,
            0.02,
            subdivision=subdivision,
        )
        self.assertEqual(constraints.shape, (8, 4))
        for slope, permitted in ((-0.055, False), (-0.045, True), (-0.035, False)):
            change = np.array([0, 0, 2 * slope, 0.0])
            self.assertEqual(
                bool(np.all(constraints @ change <= bounds + 1e-9)), permitted
            )

    def test_crossfall_fit_respects_fill_only_ground_and_fixed_edges(self):
        # A 14 cm rise across 1 m needs 12 cm of correction to reach 2%.
        mesh = Mesh(np.array([[0, 0, 0.14], [1, 0, 0], [0, 1, 0]]), [[0, 1, 2]])
        grid = shapely.polygons(mesh.vertices[mesh.triangles, :2])
        slope = csr_matrix([[1.0, -1.0, 0.0, 0.0]])
        fixed = np.array([False, False, True])
        args = mesh, grid, slope, np.array([-0.12]), np.ones(1), fixed
        fit = solve_junction_correction(*args, 0.06)
        np.testing.assert_allclose(fit, [-0.06, 0.06, 0], atol=1e-7)
        self.assertIsNone(solve_junction_correction(*args, 0.06, allow_lowering=False))
        raised = solve_junction_correction(*args, 0.12, allow_lowering=False)
        np.testing.assert_allclose(raised, [0, 0.12, 0], atol=1e-7)

    def test_junction_softens_the_correction_at_fixed_boundary(self):
        area = shapely.box(-2, -2, 2, 2)
        mesh = patch_mesh(area, lambda xy: np.zeros(len(xy)), np.zeros(2), 1.0)
        xy, faces = mesh.vertices[:, :2], mesh.triangles
        grid = shapely.polygons(xy[faces])
        pinned = shapely.intersects(area.boundary, shapely.points(xy))
        minimum = np.where(pinned, 0.0, 0.02)
        minimum[(xy == 0).all(axis=1)] = 0.2
        system = -eye(len(xy), len(xy) + 1, format="csc")
        fit = solve_junction_correction(
            mesh, grid, system, -minimum, np.ones(len(xy)), pinned, 0.3
        )
        self.assertIsNotNone(fit)
        np.testing.assert_array_equal(fit[pinned], 0)
        self.assertTrue(np.all((fit >= minimum - 1e-7) & (fit <= 0.3)))
        bend = surface_bends(
            xy, faces, xy[faces].mean(axis=1), _gradient_weights(xy, faces)
        )
        self.assertLess(np.linalg.norm(bend @ fit), np.linalg.norm(bend @ minimum))

    def test_crossing_fits_next_to_retained_walk_approaches(self):
        world = retained_walk_crossing(np.eye(2), neighbouring_crossing=True)
        self.assertEqual(len(world.architecture.relative_walk_ramps), 2)
        by_road = {part.road: part for part in world.architecture.ground_crosswalks}
        crossing = by_road[10]
        nearby = by_road[101]
        self.assertTrue(nearby.marked)
        self.assertTrue(nearby.footprint.dwithin(shapely.Point(0, -23), 3.6))
        self.assertGreater(crossing.profile_change_m, 0.1)
        route = world.paved_walk_route(
            (0, -4.1),
            (0, 4.1),
            crossing.course.buffer(0.95),
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(route)
        self.assertAlmostEqual(route.length, 8.2)
        end_to_end = world.paved_walk_route(
            (0, -25.25),
            (0, 25.25),
            shapely.box(-2, -27, 2, 27),
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(end_to_end)
        self.assertAlmostEqual(end_to_end.length, 50.5)

    def test_rotated_crossing_joins_both_outer_receivers(self):
        for angle in (0.363, 1.57):
            with self.subTest(angle=angle):
                c, s = np.cos(angle), np.sin(angle)
                rotation = np.array([[c, -s], [s, c]])
                world = retained_walk_crossing(rotation)
                (crossing,) = world.architecture.ground_crosswalks
                self.assertTrue(crossing.marked)
                self.assertEqual(len(crossing.landings), 2)
                start, finish = np.array([[0, -4.1], [0, 4.1]]) @ rotation.T
                route = world.paved_walk_route(
                    start,
                    finish,
                    crossing.course.buffer(0.95),
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                )
                self.assertIsNotNone(route)
                self.assertAlmostEqual(route.length, 8.2)
                start, finish = np.array([[0, -25.25], [0, 25.25]]) @ rotation.T
                corridor = shapely.LineString((start, finish)).buffer(2)
                full = world.paved_walk_route(
                    start,
                    finish,
                    corridor,
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                )
                self.assertIsNotNone(full)
                self.assertAlmostEqual(full.length, 50.5)

    def test_crossing_grade_can_fit_both_legs_of_a_nearby_junction(self):
        road = {"class": "minor", "surface": "paved", "width": "5.0"}
        source = SimpleNamespace(
            height=lambda xy: 0.05 * xy[:, 0] - 0.005 * xy[:, 1],
            features=[
                (
                    "transportation",
                    shapely.LineString([(-30, 0), (30, 0)]),
                    road | {"id": 11},
                ),
                (
                    "transportation",
                    shapely.LineString([(4.5, 0), (4.5, 30)]),
                    road | {"id": 12},
                ),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {"class": "path", "subclass": "footway", "footway": "crossing"},
                ),
            ],
        )
        world = assemble(source, 26)
        (crossing,) = world.architecture.ground_crosswalks
        self.assertEqual(crossing.road, 11)
        self.assertGreater(crossing.profile_change_m, 0.01)
        route = world.paved_walk_route(
            (0, -3),
            (0, 3),
            shapely.box(-4, -6, 4, 6),
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
        )
        self.assertIsNotNone(route)
        stations = np.array([[-21, 0], [21, 0], [4.5, 22]])
        pavement = indexed_surface_elevations(world.ground_pavement("road"))
        np.testing.assert_allclose(
            pavement(stations), source.height(stations), atol=2e-6
        )

    def test_crosswalk_joins_two_walks_and_owns_its_pavement_markings(self):
        road = shapely.LineString([(-30, 0), (30, 0)])
        walk = shapely.LineString([(0, -12), (0, 12)])
        road_tags = {"class": "secondary", "surface": "paved", "id": 11}
        walk_tags = {
            "class": "path",
            "subclass": "footway",
            "footway": "crossing",
            "id": 21,
        }
        source = SimpleNamespace(
            height=lambda xy: 0.03 * xy[:, 0] - 0.04 * xy[:, 1],
            features=[
                ("transportation", road, road_tags),
                ("transportation", walk, walk_tags),
            ],
        )
        world = assemble(source, 25)
        (crossing,) = world.architecture.ground_crosswalks
        self.assertEqual(
            (crossing.source, crossing.road, crossing.marked), (21, 11, True)
        )
        self.assertEqual(crossing.marking_evidence, "inferred")
        self.assertAlmostEqual(crossing.centreline_grade, 0.04)
        xyz = shapely.get_coordinates(crossing.walking_profile, include_z=True)
        np.testing.assert_allclose(xyz[:, 2], source.height(xyz[:, :2]), atol=2e-6)
        paint = road_finish(world, "pavement paint")
        asphalt = road_finish(world, "road")
        road_z = indexed_surface_elevations(world.ground_pavement("road"))
        stations = shapely.get_coordinates(
            [stripe.centroid for stripe in crossing.stripes()]
        )
        self.assertGreater(len(stations), 4)
        np.testing.assert_allclose(paint(stations), road_z(stations), atol=2e-6)
        self.assertFalse(np.isfinite(asphalt(stations)).any())
        material_faces = [
            shapely.polygons(vertices[faces, :2])
            for name, vertices, faces in world.material_surfaces()
            if name in {"road", "pavement paint"}
        ]
        vertices, faces = world.ground_pavement("road")
        fitted = shapely.polygons(vertices[faces, :2])
        finished = np.concatenate(material_faces)
        self.assertAlmostEqual(shapely.area(finished).sum(), shapely.area(fitted).sum())
        self.assertLess(
            shapely.union_all(finished)
            .symmetric_difference(shapely.union_all(fitted))
            .area,
            1e-8,
        )
        self.assertEqual(len(crossing.warning_pavers), 2)
        warnings = shapely.get_coordinates(
            [band.centroid for band in crossing.warning_pavers]
        )
        np.testing.assert_allclose(warnings[:, 1], [-3.595, 3.595], atol=2e-6)
        tactile_z = indexed_surface_elevations(world["crossing tactile"])
        sidewalk_z = indexed_surface_elevations(world.ground_pavement("sidewalk"))
        np.testing.assert_allclose(tactile_z(warnings) - sidewalk_z(warnings), 0.002)
        self.assertFalse(np.isfinite(tactile_z([[0, 0]])).any())
        source.features[1] = (
            "transportation",
            walk,
            walk_tags | {"crossing:markings": "zebra", "tactile_paving": "no"},
        )
        (mapped,) = assemble(source, 25).architecture.ground_crosswalks
        self.assertEqual(mapped.marking_evidence, "mapped")
        self.assertEqual(mapped.warning_pavers, ())
        source.features[1] = (
            "transportation",
            walk,
            walk_tags | {"crossing": "unmarked"},
        )
        (unmarked,) = assemble(source, 25).architecture.ground_crosswalks
        self.assertFalse(unmarked.marked)
        self.assertEqual(unmarked.stripes(), ())
        source.features[1] = (
            "transportation",
            shapely.LineString([(0, -2), (0, 12)]),
            walk_tags,
        )
        self.assertEqual(assemble(source, 25).architecture.ground_crosswalks, ())

    def test_public_crossing_requires_a_permitted_walk_and_street(self):
        path = {"class": "path", "subclass": "cycleway", "surface": "paved"}
        street = {"class": "minor", "surface": "paved"}
        shared = {"foot": "designated", "bicycle": "designated"}
        footway = {"subclass": "footway"}
        restricted = {"class": "busway", "access": "no"}
        for access, road, allowed in (
            (shared, {}, True),
            ({"foot": "yes"}, {}, True),
            ({}, {}, False),
            ({"foot": "no"}, {}, False),
            (shared | {"crossing": "no"}, {}, False),
            (shared, {"foot": "no"}, False),
            (shared, {"class": "motorway"}, False),
            (footway, restricted, True),
            (footway, restricted | {"foot": "no"}, False),
            (footway, restricted | {"crossing": "no"}, False),
            (footway, restricted | {"access": "private"}, False),
            (footway | {"access": "no"}, restricted, False),
            (footway, {"access": "no"}, False),
            (shared, restricted, False),
            (shared, {"class": "busway"}, True),
            (shared, {"class": "busway", "foot": "no"}, False),
            (shared, {"class": "busway", "crossing": "no"}, False),
        ):
            with self.subTest(access=access, road=road):
                source = SimpleNamespace(
                    height=lambda xy: np.zeros(len(xy)),
                    features=[
                        (
                            "transportation",
                            shapely.LineString([(-20, 0), (20, 0)]),
                            street | road,
                        ),
                        (
                            "transportation",
                            shapely.LineString([(0, -15), (0, 15)]),
                            path | access,
                        ),
                    ],
                )
                world = assemble(source, 20)
                trace = world.paved_walk_route(
                    (0, -9),
                    (0, 9),
                    shapely.box(-2, -10, 2, 10),
                    width=0.9,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                )
                self.assertEqual(trace is not None, allowed)
                self.assertEqual(bool(world.architecture.ground_crosswalks), allowed)

    def test_short_crossing_ends_need_existing_public_sidewalks(self):
        road = shapely.LineString([(-30, 0), (30, 0)])
        walk = shapely.LineString([(0, -3.6), (0, 3.75)])
        tags = {"class": "path", "subclass": "footway"}
        source = SimpleNamespace(
            height=lambda xy: 0.01 * xy[:, 0] - 0.025 * xy[:, 1],
            features=[
                ("transportation", road, {"class": "secondary", "id": 11}),
                ("transportation", walk, tags | {"id": 21}),
            ],
        )
        self.assertFalse(assemble(source, 25).architecture.ground_crosswalks)
        for y in (-4.15, 4.15):
            sidewalk = shapely.LineString([(-12, y), (12, y)])
            source.features.append(("transportation", sidewalk, tags))
        for axis in (walk, walk.reverse()):
            source.features[1] = ("transportation", axis, tags | {"id": 21})
            world = assemble(source, 25)
            (crossing,) = world.architecture.ground_crosswalks
            self.assertEqual((crossing.source, crossing.road), (21, 11))
            self.assertAlmostEqual(crossing.course.length, 8.3)
            self.assertEqual(len(crossing.warning_pavers), 2)
            centres = shapely.get_coordinates(
                [bar.centroid for bar in crossing.stripes()]
            )
            self.assertEqual(len(centres), 7)
            np.testing.assert_allclose(
                road_finish(world, "pavement paint")(centres),
                source.height(centres),
                atol=2e-6,
            )
        source.features[1] = ("transportation", walk, tags | {"crossing": "unmarked"})
        world = assemble(source, 25)
        (unmarked,) = world.architecture.ground_crosswalks
        self.assertFalse(unmarked.marked)
        self.assertEqual(unmarked.stripes(), ())
        self.assertEqual(len(unmarked.warning_pavers), 2)
        tactile = indexed_surface_elevations(world["crossing tactile"])
        centres = shapely.get_coordinates([p.centroid for p in unmarked.warning_pavers])
        np.testing.assert_allclose(tactile(centres), source.height(centres) + 0.002)
        self.assertFalse(np.isfinite(tactile([[0, 0]])).any())
        for y in (3.25, 3.0):
            unfinished = shapely.LineString([(0, -3.6), (0, y)])
            source.features[1] = ("transportation", unfinished, tags)
            self.assertFalse(assemble(source, 25).architecture.ground_crosswalks)
        source.features[1] = ("transportation", walk, tags)
        source.features[-1] = ("transportation", sidewalk, tags | {"foot": "no"})
        self.assertFalse(assemble(source, 25).architecture.ground_crosswalks)

    def test_joint_crossing_requires_distinct_public_axes_and_orders_them_along_walk(
        self,
    ):
        road = pavement(-10, -5, 10, 5)
        approaches = (pavement(-0.9, -10, 0.9, -5), pavement(-0.9, 5, 0.9, 10))

        def contacts(*, enable=True, reverse=False, offset=2, walk_tags=None, **props):
            walk = shapely.LineString([(0, -10), (0, 10)])
            routes = (
                (
                    shapely.LineString([(-10, offset), (10, offset)]),
                    {"class": "minor", "id": 2} | props,
                ),
                (
                    shapely.LineString([(-10, -2), (10, -2)]),
                    {"class": "primary", "id": 1},
                ),
                (
                    walk.reverse() if reverse else walk,
                    {"class": "path", "subclass": "footway", "id": 3}
                    | (walk_tags or {}),
                ),
            )
            return ground_crosswalks(
                routes,
                road.footprint,
                shapely.union_all([a.footprint for a in approaches]),
                shapely.Polygon(),
                (road.mesh.vertices, road.mesh.triangles),
                tuple((a.mesh.vertices, a.mesh.triangles) for a in approaches),
                include_joint=enable,
            )

        for reverse, expected in ((False, (1, 2)), (True, (2, 1))):
            (item,) = contacts(reverse=reverse)
            self.assertEqual((item.road, *item.additional_roads), expected)
            self.assertFalse(item.marked)
            self.assertFalse(item.stripes())
            connected = replace(item, connected_course=item.course)
            self.assertEqual(connected.marking_evidence, "inferred")
            self.assertTrue(connected.stripes())
            for stripe in connected.stripes():
                self.assertTrue(connected.footprint.covers(stripe))
            self.assertEqual(len(item.warning_pavers), 2)
            for band, approach in zip(
                item.warning_pavers,
                approaches[::-1] if reverse else approaches,
                strict=True,
            ):
                self.assertTrue(approach.footprint.covers(band))
                self.assertTrue(band.disjoint(road.footprint))
        for tags in ({"crossing": "unmarked"}, {"crossing:markings": "no"}):
            (item,) = contacts(walk_tags=tags)
            self.assertFalse(replace(item, connected_course=item.course).stripes())
        self.assertFalse(contacts(enable=False))
        self.assertFalse(contacts(access="private"))
        self.assertFalse(contacts(foot="no"))
        self.assertFalse(contacts(id=1))
        self.assertFalse(contacts(offset=-2))
        self.assertFalse(contacts(**{"class": "motorway"}))

    def test_two_public_roads_share_a_walk_without_station_access(self):
        def build(crossfall):
            source = SimpleNamespace(
                height=lambda xy: crossfall * xy[:, 0],
                features=[
                    (
                        "transportation",
                        shapely.LineString([(-30, y), (30, y)]),
                        {"class": kind, "id": key, "oneway": 1},
                    )
                    for y, kind, key in ((-2, "primary", 1), (2, "minor", 2))
                ]
                + [
                    (
                        "transportation",
                        shapely.LineString([(0, -15), (0, 15)]),
                        {"class": "path", "subclass": "footway", "id": 3},
                    )
                ],
            )
            world = assemble(source, 25)
            route = world.paved_walk_route(
                (0, -9),
                (0, 9),
                shapely.box(-2, -11, 2, 11),
                width=0.8,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
            )
            return world, route

        world, route = build(0.01)
        (crossing,) = world.architecture.ground_crosswalks
        self.assertEqual(crossing.profile_change_m, 0)
        self.assertEqual((crossing.road, *crossing.additional_roads), (1, 2))
        self.assertTrue(crossing.stripes())
        self.assertAlmostEqual(route.length, 18)

        world, route = build(0.03)
        (crossing,) = world.architecture.ground_crosswalks
        self.assertGreater(crossing.profile_change_m, 0)
        self.assertIsNotNone(route)
        height = indexed_surface_elevations(world.ground_pavement("road"))
        x = np.linspace(-6, 6, 121)
        for y, kind in ((-2, "primary"), (2, "minor")):
            z = height(np.column_stack((x, np.full_like(x, y))))
            np.testing.assert_allclose(z[[0, -1]], 0.03 * x[[0, -1]])
            self.assertLessEqual(
                np.max(abs(np.diff(z) / np.diff(x))), GRADE_LIMITS[kind]
            )

        world, route = build(0.12)
        self.assertFalse(world.architecture.ground_crosswalks)
        self.assertIsNone(route)

    def test_walk_uses_clear_headroom_and_detours_around_thin_walls(self):
        floor = pavement(-6, -3, 6, 3)
        vertices, faces = floor.mesh.vertices, floor.mesh.triangles
        world = LocalGeometry(geometry={"paving": (vertices, faces)})
        world.support.ground_pavement_faces = {"paving": [slice(None)]}

        def trace(height=2.1):
            return world.paved_walk_route(
                (-5, 0),
                (5, 0),
                floor.footprint,
                width=1.2,
                maximum_grade=0.08,
                maximum_crossfall=0.04,
                headroom=height,
            )

        world.geometry["pavement paint"] = (vertices + [0, 0, 0.008], faces)
        world.geometry["bridge deck"] = (vertices + [0, 0, 2.2], faces)
        self.assertAlmostEqual(trace().length, 10)
        self.assertIsNone(trace(2.3))
        with self.assertRaises(ValueError):
            trace(np.nan)

        # A vertical panel has zero area in plan. The body still needs
        # the full width at both ends of that panel.
        wall = np.array([[0, -1, 0], [0, 1, 0], [0, 1, 1], [0, -1, 1]], float)
        world.geometry["railing"] = (wall, faces)
        path = trace()
        self.assertIsNotNone(path)
        self.assertGreaterEqual(path.distance(shapely.LineString(wall[:2, :2])), 0.60)
        wall[:, 1] *= 3
        self.assertIsNone(trace())

    def test_walk_clips_overhead_faces_to_the_sloped_floor(self):
        floor = pavement(-6, -3, 6, 3)
        vertices, faces = floor.mesh.vertices, floor.mesh.triangles
        world = LocalGeometry(geometry={"paving": (vertices, faces)})
        world.support.ground_pavement_faces = {"paving": [slice(None)]}
        # The same continuous sloping slab is high enough on one side.
        upper = vertices.copy()
        upper[:, 2] += 2.1 + upper[:, 1] * 0.2
        world.geometry["deck"] = upper, faces

        def trace(y):
            return world.paved_walk_route(
                (-5, y),
                (5, y),
                floor.footprint,
                width=1.2,
                maximum_grade=0.08,
                maximum_crossfall=0.04,
                headroom=2.1,
            )

        self.assertIsNone(trace(0.55))
        self.assertAlmostEqual(trace(0.7).length, 10)

    def test_stair_support_cannot_be_used_as_level_pavement(self):
        floor = pavement(-6, -1, 6, 1)
        world = LocalGeometry(
            geometry={"paving": (floor.mesh.vertices, floor.mesh.triangles)}
        )
        world.support.ground_pavement_faces = {"paving": [slice(None)]}

        def trace():
            return world.paved_walk_route(
                (-5, 0),
                (5, 0),
                floor.footprint,
                width=0.8,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
            )

        self.assertIsNotNone(trace())
        world.architecture.building_entrances = {
            shapely.box(-1, 1, 1, 4): SimpleNamespace(
                walk=None,
                approach=shapely.box(-1, -1, 1, 1),
                stairs=shapely.box(-1, -0.6, 1, 1),
            )
        }
        self.assertIsNone(trace())

    def test_crosswalk_ignores_only_boundary_roundoff_at_the_walk_sides(self):
        road = pavement(-10, -3, 10, 3)
        walks = (pavement(-1, -9, 1, -3), pavement(-1, 3, 1, 9))
        routes = (
            (shapely.LineString([(-10, 0), (10, 0)]), {"class": "secondary"}),
            (
                shapely.LineString([(0, -9), (0, 9)]),
                {"class": "path", "subclass": "footway"},
            ),
        )
        for overlap, count in ((0.5e-6, 1), (0.01, 0)):
            edge = shapely.box(0.9 - overlap, 3.1, 2, 3.6)
            crossings = ground_crosswalks(
                routes,
                road.footprint.union(edge),
                shapely.union_all([walk.footprint for walk in walks]),
                shapely.Polygon(),
                (road.mesh.vertices, road.mesh.triangles),
                tuple((walk.mesh.vertices, walk.mesh.triangles) for walk in walks),
            )
            self.assertEqual(len(crossings), count)

    def test_crosswalk_keeps_small_road_faces_at_the_landing_seam(self):
        road = pavement(-10, -3, 10, 3)
        walks = (pavement(-1, -9, 1, -3), pavement(-1, 3, 1, 9))
        routes = (
            (shapely.LineString([(-10, 0), (10, 0)]), {"class": "secondary"}),
            (
                shapely.LineString([(0, -9), (0, 9)]),
                {"class": "path", "subclass": "footway"},
            ),
        )
        # An 8 micrometre notch touches the seam away from the centreline.
        x, d = 0.5, 8e-6
        xy = np.array(
            [
                [-10, -3],
                [10, -3],
                [10, 3],
                [x + d, 3],
                [x, 3 - d],
                [x - d, 3],
                [-10, 3],
            ]
        )
        vertices = np.c_[xy, 0.03 * xy[:, 0]]
        faces = np.array(
            [[0, 1, 4], [1, 2, 4], [2, 3, 4], [4, 5, 6], [4, 6, 0], [3, 5, 4]]
        )

        def crossings(triangles):
            return ground_crosswalks(
                routes,
                road.footprint,
                shapely.union_all([walk.footprint for walk in walks]),
                shapely.Polygon(),
                (vertices, triangles),
                tuple((walk.mesh.vertices, walk.mesh.triangles) for walk in walks),
            )

        self.assertFalse(crossings(faces[:-1]))
        self.assertEqual(len(crossings(faces)), 1)

    def test_crosswalk_rejects_steps_at_the_road_edge_or_within_a_walk(self):
        road = pavement(-10, -3.25, 10, 3.25)
        near = pavement(-0.9, -10, 0.9, -3.25)
        routes = (
            (shapely.LineString([(-10, 0), (10, 0)]), {"class": "secondary"}),
            (
                shapely.LineString([(0, -10), (0, 10)]),
                {"class": "path", "subclass": "footway"},
            ),
        )
        for seam in (3.25, 3.7):
            with self.subTest(seam=seam):
                end = pavement(-0.9, seam, 0.9, 10, intercept=0.12)
                positive = (
                    (pavement(-0.9, 3.25, 0.9, seam), end) if seam > 3.25 else (end,)
                )
                approaches = (near, *positive)
                fit = ground_crosswalks(
                    routes,
                    road.footprint,
                    shapely.union_all([approach.footprint for approach in approaches]),
                    shapely.Polygon(),
                    (road.mesh.vertices, road.mesh.triangles),
                    tuple(
                        (approach.mesh.vertices, approach.mesh.triangles)
                        for approach in approaches
                    ),
                )
                self.assertEqual(fit, ())

    def test_zebra_bars_share_an_axis_across_a_bend_in_the_walking_course(self):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                (
                    "transportation",
                    shapely.LineString([(-30, 0), (30, 0)]),
                    {"class": "secondary"},
                ),
                (
                    "transportation",
                    shapely.LineString(
                        [(0, -12), (0, -1.75), (0.6, 0), (0, 1.75), (0, 12)]
                    ),
                    {"class": "path", "subclass": "footway"},
                ),
            ],
        )
        (crossing,) = assemble(source, 25).architecture.ground_crosswalks
        self.assertAlmostEqual(
            crossing.walking_profile.interpolate(0.5, normalized=True).x, 0.6
        )
        bars = crossing.stripes()
        self.assertGreater(len(bars), 4)
        self.assertAlmostEqual(
            sum(bar.area for bar in bars), shapely.union_all(bars).area
        )
        for bar in bars:
            self.assertTrue(crossing.footprint.buffer(1e-9).covers(bar))
            self.assertAlmostEqual(bar.bounds[3] - bar.bounds[1], 0.45)

    def test_turn_on_a_paved_landing_does_not_notch_the_warning_strip(self):
        road = pavement(-20, -3.5, 20, 3.5)
        walks = (pavement(-10, -9, 10, -3.5), pavement(-10, 3.5, 10, 9))

        def strips(approach, reserved=None):
            routes = (
                (shapely.LineString([(-20, 0), (20, 0)]), {"class": "primary"}),
                (
                    shapely.LineString([*approach, (-7.2, 12)]),
                    {"class": "path", "subclass": "cycleway", "foot": "designated"},
                ),
            )
            (crossing,) = ground_crosswalks(
                routes,
                road.footprint,
                shapely.union_all([walk.footprint for walk in walks]),
                shapely.Polygon() if reserved is None else reserved,
                (road.mesh.vertices, road.mesh.triangles),
                tuple((walk.mesh.vertices, walk.mesh.triangles) for walk in walks),
            )
            return crossing.warning_pavers

        turn = [(12, -3.27), (2.562, -4.27)]
        straight = strips([(7.2, -12)])
        self.assertEqual(len(straight), 2)
        for expected, actual in zip(straight, strips(turn), strict=True):
            self.assertLess(expected.symmetric_difference(actual).area, 1e-8)
        obstacle = shapely.Point(2.63, -3.93).buffer(0.02)
        self.assertTrue(straight[0].covers(obstacle))
        self.assertFalse(
            any(band.intersects(obstacle) for band in strips(turn, obstacle))
        )

    def test_warning_pavers_follow_the_carriageway_at_skew_crossings(self):
        road = shapely.LineString([(-30, 0), (30, 0)])
        walk = shapely.LineString([(-6, -12), (6, 12)])
        source = SimpleNamespace(
            height=lambda xy: 0.03 * xy[:, 0] - 0.04 * xy[:, 1],
            features=[
                ("transportation", road, {"class": "secondary", "surface": "paved"}),
                ("transportation", walk, {"class": "path", "subclass": "footway"}),
            ],
        )
        world = assemble(source, 25)
        (crossing,) = world.architecture.ground_crosswalks
        self.assertEqual(len(crossing.warning_pavers), 2)
        vertices, faces = world.ground_pavement("road")
        road_area = shapely.union_all(shapely.polygons(vertices[faces, :2]))
        for band in crossing.warning_pavers:
            distances_from_edge = shapely.distance(
                shapely.points(shapely.get_coordinates(band)), road_area
            )
            np.testing.assert_allclose(
                [distances_from_edge.min(), distances_from_edge.max()],
                [0.12, 0.57],
                atol=2e-4,
            )

        layer, axis, tags = source.features[1]
        source.features[1] = layer, axis, tags | {"width": "1"}
        (narrow,) = assemble(source, 25).architecture.ground_crosswalks
        self.assertEqual(narrow.warning_pavers, ())

    def test_ground_lane_markings_follow_the_road_and_leave_a_junction_clear(self):
        main = shapely.LineString([(-43, 0), (43, 0)])
        crossing = shapely.LineString([(0, -40), (0, 40)])
        unmarked = shapely.LineString([(-43, 14), (43, 14)])
        tags = {"class": "secondary", "surface": "paved"}
        source = SimpleNamespace(
            height=lambda xy: 0.03 * xy[:, 0] - 0.04 * xy[:, 1],
            features=[
                ("transportation", main, tags),
                ("transportation", crossing, {"class": "minor", "surface": "paved"}),
                ("transportation", unmarked, tags | {"lane_markings": "no"}),
            ],
        )
        for radius in (21, 40):
            world = assemble(source, radius)
            paint = road_finish(world, "pavement paint")
            road = indexed_surface_elevations(world.ground_pavement("road"))
            active = [[-15, 0], [12, 0]]
            np.testing.assert_allclose(paint(active), road(active), atol=2e-6)
            self.assertFalse(np.isfinite(paint([[-20, 0], [2.5, 0], [12, 14]])).any())

    def test_finish_partitions_overlapping_paint_on_the_ground_level_only(self):
        top = pavement(-5, -2, 5, 2)
        vertices = top.mesh.vertices.copy()
        vertices[0, 2] += 0.6
        faces = top.mesh.triangles
        road_vertices = np.vstack((vertices, vertices + [0, 0, 4]))
        road_faces = np.vstack((faces, faces + len(vertices)))
        strips = (shapely.box(-3, -1, 1, 1), shapely.box(-1, -1, 3, 1))
        untouched, bare, painted = painted_carriageway(
            road_vertices, road_faces, [slice(0, 2)], strips
        )
        self.assertEqual(untouched[0], "road")
        np.testing.assert_array_equal(untouched[2], road_faces[2:])
        self.assertEqual(painted[0], "pavement paint")
        base_z = indexed_surface_elevations((vertices, faces))
        for _, points, triangles in (bare, painted):
            np.testing.assert_allclose(points[:, 2], base_z(points[:, :2]), atol=1e-9)
        paint_xy = shapely.polygons(painted[1][painted[2], :2])
        self.assertAlmostEqual(shapely.area(paint_xy).sum(), 12)

    def test_route_keeps_both_junctions_in_one_continuous_mesh(self):
        road = pavement(-25, -2, 25, 2)
        west = pavement(-18, -4, -7, 4)
        east = pavement(7, -4, 18, 4)
        windows = (
            (ProfileJunctionWindow((0,), west.footprint, 0.08), west),
            (ProfileJunctionWindow((0,), east.footprint, 0.08), east),
        )
        result = join_profiled_pavement({0: road.mesh}, windows)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.footprint.area, 288)
        xy = np.c_[np.linspace(-25.0, 25.0, 201), np.zeros(201)]
        heights = SurfaceSampler(result.mesh, xy_tolerance_m=2e-6).partition_heights(xy)
        self.assertTrue(np.isfinite(heights).all())
        np.testing.assert_allclose(heights, 0.03 * xy[:, 0], atol=2e-6)

    def test_rejects_a_discontinuous_patch_or_unowned_overlap(self):
        road = pavement(-20, -2, 20, 2)
        raised = pavement(-6, -5, 6, 5, intercept=0.15)
        window = ProfileJunctionWindow((0,), raised.footprint, 0.08)
        self.assertIsNone(join_profiled_pavement({0: road.mesh}, ((window, raised),)))
        other_road = pavement(-2, -20, 2, 20)
        self.assertIsNone(
            join_profiled_pavement({0: road.mesh, 1: other_road.mesh}, ())
        )

    def test_checks_inserted_seam_vertices_against_both_original_faces(self):
        left = pavement(-5, -2, 0, 2)
        xy = np.array([(0, -2), (5, -2), (5, 0), (0, 0), (5, 2), (0, 2)])
        faces = [[0, 1, 2], [0, 2, 3], [3, 2, 4], [3, 4, 5]]
        z = 0.03 * xy[:, 0]
        joined = join_profiled_pavement(
            {0: left.mesh, 1: Mesh(np.c_[xy, z], faces)}, ()
        )
        self.assertIsNotNone(joined)
        z[3] = 0.15
        self.assertIsNone(
            join_profiled_pavement({0: left.mesh, 1: Mesh(np.c_[xy, z], faces)}, ())
        )
