import unittest
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.entrance_canopies import (
    SILL_CLEARANCE_M,
    fit_entrance_canopy,
    plan_entrance_canopies,
)
from outshine.architecture.buildings.entrance_walks import (
    _exceeds_walk_grade,
    _steep_tie,
    fit_entrance_walk,
)
from outshine.architecture.buildings.entrances import (
    APPROACH_DEPTH_M,
    APPROACH_WIDTH_M,
    DOOR_HEIGHT_M,
    WALK_WIDTH_M,
    Frontage,
    _direct_sills,
    _entry_ground,
    _entry_strip,
    _entry_use,
    _flare_landing,
    _flight_depth,
    _landing_depths,
    _public_frontages,
    _street_reservations,
    _walk_outlines,
    _walk_reservation,
    door_opening,
    edge_frame,
    frontages,
    pave_entrances,
)
from outshine.architecture.buildings.facade_layout import PORTRAIT, RIBBON, FacadeView
from outshine.architecture.buildings.facade_openings import opening_parts
from outshine.architecture.buildings.interiors.entrance_lighting import (
    FIXTURE_DEPTH_M,
    install_entrance_luminaires,
)
from outshine.architecture.buildings.interiors.window_views import draw_window_rooms
from outshine.architecture.buildings.stair_approaches import (
    fit_paved_apron,
    fit_stair_turn,
)
from outshine.architecture.buildings.street_facade import (
    draw_low_front,
    entrance_steps,
)
from outshine.architecture.transport.bus_platforms import PEDESTRIAN_HEADROOM_M
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.normals import vertex_normals
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.materials.palette import (
    ENTRANCE_LIGHT_LENS,
    EXTERIOR_ENTRANCE_LIGHT_LENS,
)
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    surface_elevations,
)
from outshine.terrain.wall_ground import WallGround


class LowFacadeTest(unittest.TestCase):
    def test_low_canopy_fits_below_the_built_upper_sill(self):
        polygon = shapely.Polygon([(-5, 0), (5, 0), (5, 12), (-5, 12)])
        stairs = shapely.box(-APPROACH_WIDTH_M / 2, -6, APPROACH_WIDTH_M / 2, 0)
        front = Frontage(0, 5, -2.3, stairs, True, stairs=stairs)
        for family in (RIBBON, PORTRAIT):
            form = SimpleNamespace(polygon=polygon, bottom=0, top=5, windows=family)
            canopy = plan_entrance_canopies(
                [form], {0: front}, [5], [()], [{}], [], (), None
            )[polygon]
            mesh = MeshBuffers()
            draw_low_front(
                mesh,
                np.array([-5.0, 0]),
                np.array([5.0, 0]),
                0,
                5,
                "wall",
                FacadeView((0, -8)),
                front,
                windows=family,
            )
            sills = np.asarray(mesh["window sill"][0])
            underside = sills[sills[:, 2] > 2.5, 2].min()
            gap = underside - canopy.mesh.vertices[:, 2].max()
            self.assertGreater(gap, 0)
            self.assertEqual(bool(canopy.lining), family == RIBBON)
            if canopy.lining:
                self.assertAlmostEqual(gap, SILL_CLEARANCE_M)
                beam = dict(canopy.lining)["painted iron"]
                self.assertAlmostEqual(beam.vertices[:, 2].min(), PEDESTRIAN_HEADROOM_M)

        # A full-height street room has no upper sill above the entrance.
        form.polygon = shapely.Polygon([(-5, 0), (5, 0), (5, 8), (-5, 8)])
        canopy = plan_entrance_canopies(
            [form], {0: front}, [5], [()], [{}], [], (), None
        )[form.polygon]
        self.assertTrue(canopy.lining)

    def test_stair_canopy_shelters_the_approach_and_clears_its_lamp(self):
        form = SimpleNamespace(
            polygon=shapely.Polygon([(-4, 0), (4, 0), (4, 8), (-4, 8)]),
            bottom=0,
        )
        stairs = shapely.box(-APPROACH_WIDTH_M / 2, -6, APPROACH_WIDTH_M / 2, 0)
        front = Frontage(0, 4, -2.3, stairs, True, stairs=stairs)
        empty = shapely.STRtree([])
        canopy = fit_entrance_canopy(form, front, 3.35, (), empty, ())
        self.assertTrue(canopy.footprint.covers(shapely.Point(0, -2.5)))
        lining = dict(canopy.lining)
        self.assertEqual(set(lining), {"painted iron", "timber louvre"})
        lens = shapely.Polygon(canopy.lens.vertices[:, :2])
        for mesh in lining.values():
            self.assertGreaterEqual(
                mesh.vertices[:, 2].min(), PEDESTRIAN_HEADROOM_M - 1e-9
            )
            self.assertFalse(
                shapely.intersects(
                    lens, shapely.polygons(mesh.vertices[mesh.triangles, :2])
                ).any()
            )
        beam = lining["painted iron"].vertices
        self.assertGreater(beam[:, 1].max(), 0)
        self.assertGreater(
            np.ptp(beam[beam[:, 1] > 0, 2]), np.ptp(beam[beam[:, 1] < -2, 2])
        )

        # The protected volume reaches only the right bracket, below the sloping deck.
        points = np.array([[0.87, -1.6, 0], [0.94, -1.6, 0], [0.90, -1.7, 0]])
        protected = ClearanceCut(points[None], 2.86)
        self.assertFalse(
            protected.intersects_surface(canopy.mesh.vertices, canopy.mesh.triangles)
        )
        compact = fit_entrance_canopy(form, front, 3.35, (), empty, (protected,))
        self.assertFalse(compact.lining)
        self.assertTrue(compact.footprint.disjoint(shapely.Polygon(points[:, :2])))

    def test_landing_accepts_local_grade_noise_but_not_a_sustained_steep_section(self):
        approach = SimpleNamespace(
            point=np.array([-2.0, 0]),
            normal=np.array([1.0, 0]),
            axis=np.array([0.0, 1]),
            depth=2.0,
            tie=np.array([6.0, 0]),
        )

        def landing(sign, run):
            def profile(points):
                x = points[:, 0]
                return sign * (MAXIMUM_GRADE + 0.01) * np.clip(x - 1.5, 0, run)

            return _entry_ground(approach, [profile])

        for sign in (-1, 1):
            self.assertEqual(landing(sign, 0.25), 0)
            self.assertIsNone(landing(sign, 3.0))

    def test_door_facing_leaves_room_to_grip_the_handle(self):
        door = door_opening(3.7, 0.4)
        for glazed in (False, True):
            mesh = MeshBuffers()
            parts = list(
                opening_parts(door, "entrance door", True, glazed_entry=glazed)
            )
            for part in parts:
                mesh.add(*part)
            self.assertEqual(WINDOW_GLAZING in mesh, glazed)
            self.assertEqual("timber louvre" in mesh, not glazed)
            metal = np.asarray(mesh["stainless steel"][0]).reshape(-1, 8, 3)
            kick = metal[0]
            backing = np.asarray(mesh["entrance door"][0])[:, 2].max()
            self.assertAlmostEqual(kick[:, 2].min(), backing)
            face = np.asarray(mesh[WINDOW_GLAZING if glazed else "timber louvre"][0])
            self.assertLess(kick[:, 1].max(), face[:, 1].min())
            if glazed:
                mounts = metal[1:]
                self.assertEqual(len(mounts), 2)
                (grip,) = [
                    v
                    for name, v, _ in parts
                    if name == "ivory enamel" and v[:, 2].min() >= metal[:, :, 2].max()
                ]
                self.assertAlmostEqual(np.ptp(grip[:, 1]), 0.90)
                for mount in mounts:
                    self.assertAlmostEqual(mount[:, 2].min(), backing)
                    self.assertAlmostEqual(mount[:, 2].max(), grip[:, 2].min())
                    self.assertLess(face[:, 0].max(), mount[:, 0].min())
                    for direction in (0, 1):
                        self.assertGreaterEqual(
                            mount[:, direction].min(), grip[:, direction].min()
                        )
                        self.assertLessEqual(
                            mount[:, direction].max(), grip[:, direction].max()
                        )
            else:
                _, plate, spindle, grip = metal
                self.assertAlmostEqual(plate[:, 2].min(), backing)
                self.assertAlmostEqual(spindle[:, 2].max(), grip[:, 2].min())
                self.assertLess(face[:, 0].max(), plate[:, 0].min())
            self.assertLess(grip[:, 2].max(), 0)
            self.assertGreater(grip[:, 2].min() - face[:, 2].max(), 0.05)

    def test_glass_markings_follow_the_threshold_and_stay_on_the_pane(self):
        for sill in (0, 0.4):
            parts = list(
                opening_parts(
                    door_opening(3.7, sill), "entrance door", True, glazed_entry=True
                )
            )
            (pane,) = [v for name, v, _ in parts if name == WINDOW_GLAZING]
            for finish in ("ivory enamel", "green enamel"):
                (marks,) = [
                    v for name, v, _ in parts if name == finish and np.ptp(v[:, 2]) == 0
                ]
                self.assertGreater(marks[:, 2].min(), pane[:, 2].max())
                for axis in (0, 1):
                    self.assertGreater(marks[:, axis].min(), pane[:, axis].min())
                    self.assertLess(marks[:, axis].max(), pane[:, axis].max())
                heights = marks.reshape(-1, 4, 3)[:, :, 1].mean(axis=1) - sill
                self.assertTrue(np.any(heights < 1))
                self.assertTrue(np.any(heights > 1.3))

    def test_distant_entry_is_one_panel(self):
        parts = list(opening_parts(door_opening(1, 0), "entrance door", False))
        self.assertEqual(len(parts), 1)
        self.assertEqual(len(parts[0][2]), 2)

    def test_entry_preserves_non_overlapping_bays_and_other_walls(self):
        polygon = shapely.orient_polygons(shapely.box(-8, 0, 8, 9))
        corners = shapely.get_coordinates(polygon.exterior)
        view = FacadeView((-15, -14))
        baseline = MeshBuffers()
        building_walls(
            baseline, polygon, 0.5, 5.9, view, (), grounded=True, wall="wall"
        )

        def panes(meshes, origin, axis):
            glass = np.concatenate(
                [
                    np.asarray(vertices)[np.asarray(faces)]
                    for material, (vertices, faces) in meshes.items()
                    if material.partition(" #")[0] in ("glass", WINDOW_GLAZING)
                ]
            )
            xy = glass[..., :2] - origin
            normal = axis[::-1] * [1, -1]
            belongs = np.all(abs(xy @ normal) < 0.3, axis=1)
            panel = shapely.polygons(
                np.stack((xy[belongs] @ axis, glass[belongs, :, 2]), axis=2)
            )
            return shapely.union_all(panel[shapely.area(panel) > 1e-9], grid_size=1e-7)

        for side in (1, 3):
            with self.subTest(side=side):
                front = Frontage(side, 4.8, 0.0, shapely.Polygon(), low=True)
                changed = MeshBuffers()
                building_walls(
                    changed,
                    polygon,
                    0.5,
                    5.9,
                    view,
                    (),
                    grounded=True,
                    wall="wall",
                    front=front,
                )
                self.assertIn("entrance door", changed)
                door = shapely.box(*door_opening(front.station, 0.5))
                for index, (start, stop) in enumerate(pairwise(corners)):
                    direction = (stop - start) / np.linalg.norm(stop - start)
                    before = panes(baseline, start, direction)
                    after = panes(changed, start, direction)
                    expected = before
                    if index == side:
                        parts = shapely.get_parts(before)
                        expected = shapely.union_all(
                            parts[~shapely.intersects(parts, door)]
                        )
                        self.assertGreater(before.area, after.area)
                    self.assertLess(expected.symmetric_difference(after).area, 1e-6)

    def test_local_street_contact_ends_at_the_public_road_edge(self):
        model = SimpleNamespace(
            polygon=shapely.box(-4, 0, 4, 7),
            foundation=SimpleNamespace(apron_m=0),
            bottom=0.5,
            top=4.5,
            passages=(),
            group=None,
        )

        def slab(south, north):
            return (
                [(-8, south, 0), (8, south, 0), (8, north, 0), (-8, north, 0)],
                [[0, 1, 2], [0, 2, 3]],
            )

        terrain = {"ground": slab(-4, 0)}
        pavement = {"road": slab(-8, -4)}
        street = shapely.LineString([(-8, -6), (8, -6)])

        def solve(**tags):
            ground = WallGround(terrain | pavement)
            features = [
                ("transportation", street, {"class": "minor", "width": 4} | tags)
            ]
            return frontages(
                [model], [()], features, shapely.Polygon(), terrain, pavement, ground
            )

        entry = solve()[0]
        self.assertAlmostEqual(entry.approach.bounds[1], -4)
        self.assertEqual(solve(access="private"), {})
        self.assertEqual(solve(foot="no"), {})
        self.assertEqual(solve(brunnel="bridge"), {})
        self.assertEqual(solve(**{"class": "primary"}), {})

        # A walk at the opposite wall competes only if its level works.
        vertices, faces = slab(7, 9)
        pavement["sidewalk"] = np.asarray(vertices) + [0, 0, 1], faces
        self.assertTrue(solve()[0].approach.equals(entry.approach))
        self.assertEqual(solve(access="private"), {})
        pavement["sidewalk"] = np.asarray(vertices) + [0, 0, model.bottom], faces
        self.assertEqual(solve()[0].sill, model.bottom)
        del pavement["sidewalk"]

        def split_road(gap):
            road = shapely.box(-8, -8, 8, -4)
            for x in (-2, 0, 2):
                road = road.difference(shapely.box(x - 0.1, -4.2, x + 0.1, -4.2 + gap))
            cells = shapely.get_parts(shapely.constrained_delaunay_triangles(road))
            xy = shapely.get_coordinates(cells).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
            return np.c_[xy, np.zeros(len(xy))], np.arange(len(xy)).reshape(-1, 3)

        pavement["road"] = split_road(1e-6)
        self.assertTrue(solve()[0].approach.equals(entry.approach))
        pavement["road"] = split_road(0.05)
        self.assertEqual(solve(), {})
        pavement["road"] = slab(-8, -4)

        model.bottom = 1.0
        model.top = 5.0
        tall = solve()[0]
        treads = [core[0] for core, _ in entrance_steps(tall, model.bottom)]
        self.assertEqual(len(treads), 7)
        self.assertAlmostEqual(treads[0][2, 2], 0.72)
        self.assertAlmostEqual(treads[-1][2, 2], 2.52)
        self.assertGreater(4 - treads[-1][2, 2], 1)
        model.bottom = 1.6
        model.top = 5.6
        self.assertEqual(solve(), {})

        model.bottom = 0.13
        model.top = 4.13
        self.assertIsNone(solve()[0].walk)

    def test_oblique_stair_walk_tapers_only_into_free_space(self):
        half = WALK_WIDTH_M / 2
        turn = np.zeros(2)
        axis, normal = np.eye(2)
        landing = shapely.box(-half, -half, half, half)
        for side in (-1, 1):
            with self.subTest(side=side):
                tie = np.array([side * 3.0, 4.0])
                line = shapely.LineString([turn, tie])
                walk = line.buffer(half, cap_style="flat")
                original = landing.union(walk)
                args = original, turn, tie, axis, normal
                empty = shapely.Polygon()
                free = shapely.STRtree([])
                fitted = _flare_landing(*args, empty, free)
                self.assertTrue(fitted.is_valid)
                self.assertLess(original.difference(fitted).area, 1e-10)
                extension = fitted.difference(original, grid_size=1e-6)
                self.assertGreater(extension.area, 0.01)
                self.assertGreater(extension.distance(shapely.Point(tie)), half)
                obstacle = extension.representative_point().buffer(0.01)
                self.assertIs(_flare_landing(*args, obstacle, free), original)
                blocked = shapely.STRtree([obstacle])
                self.assertIs(_flare_landing(*args, empty, blocked), original)

    def test_rotated_approach_shares_a_single_vertex_at_the_landing_corner(self):
        half = WALK_WIDTH_M / 2
        end = np.array([-40.0, 118.0])
        for angle in np.arange(0, 360, 15):
            with self.subTest(angle=angle):
                axis = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
                normal = axis[::-1] * [-1, 1]
                turn = end + half * normal
                tie = turn + 3 * axis + 4 * normal
                landing = _entry_strip(
                    end, axis, normal, -0.3, WALK_WIDTH_M, WALK_WIDTH_M
                )
                walk = shapely.LineString([turn, tie]).buffer(half, cap_style="flat")
                fitted = _flare_landing(
                    landing.union(walk),
                    turn,
                    tie,
                    axis,
                    normal,
                    shapely.Polygon(),
                    shapely.STRtree([]),
                )
                self.assertEqual(fitted.geom_type, "Polygon")
                edges = np.diff(shapely.get_coordinates(fitted), axis=0)
                self.assertGreater(np.linalg.norm(edges, axis=1).min(), 1e-7)

    def test_step_free_turn_follows_the_walk_width_within_the_reserved_apron(self):
        half = WALK_WIDTH_M / 2
        landing = shapely.box(-half, 0, half, 1.5)
        turn = np.array([0.0, 2.4])
        for side in (-1, 1):
            with self.subTest(side=side):
                tie = np.array([side * 5.0, 2.4])
                candidate = SimpleNamespace(point=np.zeros(2), turn=turn, tie=tie)
                apron = shapely.box(
                    -APPROACH_WIDTH_M / 2, 0, APPROACH_WIDTH_M / 2, 1.62
                )
                corner = shapely.box(-half, 1.32, half, 2.4 + half)
                branch = shapely.box(0, 2.4 - half, tie[0], 2.4 + half)
                reserved = shapely.union_all([apron, corner, branch])
                walk, fallback = _walk_outlines(candidate, landing, reserved)
                self.assertTrue(walk.covers(landing))
                self.assertTrue(reserved.covers(walk))
                self.assertEqual(fallback, reserved)
                section = shapely.LineString([(-2, 1), (2, 1)])
                self.assertAlmostEqual(walk.intersection(section).length, WALK_WIDTH_M)
                self.assertFalse(walk.covers(shapely.Point(-side * 0.7, 3.1)))
                self.assertTrue(walk.covers(shapely.Point(turn).buffer(half - 0.002)))

    def test_street_window_preserves_the_turn_and_an_island_in_the_road(self):
        approach = shapely.LineString([(0, 0), (0, 3), (6, 3)]).buffer(WALK_WIDTH_M / 2)
        road = shapely.box(5, -100, 10, 100).segmentize(0.5)
        island = shapely.box(5.3, 2.8, 5.6, 3.2)
        barrier = shapely.box(-1, 2.5, -0.5, 4)
        reserved = road.difference(island).union(barrier)
        window, local = _street_reservations(reserved, shapely.box(-4, -8, 4, 0))

        self.assertTrue(window.contains_properly(approach))
        self.assertLess(
            shapely.get_num_coordinates(local), shapely.get_num_coordinates(reserved)
        )
        self.assertTrue(
            approach.intersection(local).equals(approach.intersection(reserved))
        )
        self.assertTrue(
            approach.difference(local).equals(approach.difference(reserved))
        )

    def test_clipped_street_tie_keeps_its_edge_without_stair_cheeks(self):
        half = WALK_WIDTH_M / 2
        candidate = SimpleNamespace(
            point=np.zeros(2),
            axis=np.array([1, 0]),
            normal=np.array([0, 1]),
            depth=APPROACH_DEPTH_M,
            turn=np.array([0.0, 2.4]),
            tie=np.array([5.0, 2.4]),
        )
        area = shapely.union_all(
            [
                shapely.box(
                    -APPROACH_WIDTH_M / 2, 0, APPROACH_WIDTH_M / 2, APPROACH_DEPTH_M
                ),
                shapely.box(-half, 0, half, 2.4 + half),
                shapely.box(0, 2.4 - half, 4.55, 2.4 + half),
            ]
        )
        candidate.approach = area.union(shapely.box(4.5, 2, 4.9, 2.0000001))
        landing, reserved = _walk_reservation(candidate)
        self.assertTrue(reserved.equals(shapely.set_precision(area, 1e-6)))
        walk, fallback = _walk_outlines(candidate, landing, reserved)
        self.assertTrue(walk.covers(landing))
        self.assertTrue(
            walk.boundary.covers(shapely.LineString([(4.55, 1.625), (4.55, 3.175)]))
        )
        self.assertAlmostEqual(
            fallback.area - walk.area,
            (APPROACH_WIDTH_M - WALK_WIDTH_M) * APPROACH_DEPTH_M,
        )

    def test_grade_bounds_follow_connected_edges_and_allow_contact_motion(self):
        mesh = Mesh(
            np.array([
                [0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [2, 0, 0],
                [2.1, 0, 0], [3, 0, 0], [3, 1, 0],
            ]),
            np.array([[0, 1, 2], [1, 3, 2], [1, 4, 3], [5, 6, 7]]),
        )
        rise = 2 * MAXIMUM_GRADE
        for start, end in ((0, 4), (4, 0)):
            pins = {start: 0., end: rise + 1e-6, 5: 10.}
            self.assertFalse(_exceeds_walk_grade(mesh, pins, MAXIMUM_GRADE))
            pins[end] = rise + 0.01
            self.assertTrue(_exceeds_walk_grade(mesh, pins, MAXIMUM_GRADE))

    def test_impossible_entrance_rise_skips_meshing(self):
        def plane(south, height):
            points = [(-2, south, height), (2, south, height), (2, 8, height), (-2, 8, height)]
            return WallGround({"ground": (points, [[0, 1, 2], [0, 2, 3]])})

        with (
            patch("outshine.architecture.buildings.entrance_walks.patch_mesh", side_effect=AssertionError),
            patch.object(WallGround, "height_range", side_effect=AssertionError),
        ):
            walk = fit_entrance_walk(
                shapely.box(-1, 0, 1, 6),
                shapely.box(-1, 0, 1, 1),
                shapely.LineString([(-1, 0), (1, 0)]),
                0, WALK_WIDTH_M, plane(-2, 0), plane(4, 1),
            )
        self.assertIsNone(walk)

    def test_sill_batch_preserves_each_depth_and_rejects_only_unsupported_or_steep_doors(self):
        def door(x, depth):
            return SimpleNamespace(
                point=np.array([x, 0.]), axis=np.array([1., 0.]),
                normal=np.array([0., 1.]), tie=np.array([x, depth]),
            )

        def heights(xy):
            x, y = xy.T
            z = np.where(x < 5, 0., 0.01)
            z[(x > 5) & (y > 1)] = -np.inf
            z[x > 25] = 0.5 * y[x > 25]
            return z

        doors = [door(0, 1.2), door(10, 1.2), door(20, 0.72), door(30, 0.72)]
        self.assertEqual(_direct_sills(doors, [heights], np.zeros(4)), [0., None, 0.01, None])

    def test_landing_probes_resolve_mixed_flights_in_door_order(self):
        probes = []

        def heights(xy):
            doors = np.rint(xy[:, 0] / 10).astype(int)
            probes.append(np.unique(doors).tolist())
            return np.array([0., -2., np.nan])[doors]

        depths = _landing_depths(
            np.array([[0., 0.], [10., 0.], [20., 0.]]),
            np.array([1., 0.]), np.array([0., 1.]), 0., SimpleNamespace(heights=heights),
        )
        np.testing.assert_array_equal(depths, [APPROACH_DEPTH_M, _flight_depth(13), APPROACH_DEPTH_M])
        self.assertEqual(probes, [[0, 1, 2], [1, 2], [1, 2]])

    def test_entrance_screen_keeps_detours_and_pairs_seam_levels_with_runs(self):
        landing = shapely.box(-1, -1, 1, 1)
        footprint = shapely.box(-1, -1, 8, 5)
        profile = shapely.LineString([(3, 4), (8, 0)])

        def blocked(area, first, second):
            walk = SimpleNamespace(heights=lambda xy: np.array([first, second]))
            return _steep_tie(area, landing, 0., walk, [profile], .08)

        # Five and eight metre runs. Allow seam motion at the limiting grade.
        self.assertFalse(blocked(footprint, .400001, .64))
        self.assertTrue(blocked(footprint, .41, .64))
        self.assertTrue(blocked(footprint, .4, -.65))
        detour = footprint.difference(shapely.box(1.5, 1.5, 2.5, 3.5))
        self.assertFalse(blocked(detour, .41, .64))

    def test_entrance_grade_follows_the_run_to_each_side_of_a_skew_path(self):
        for angle, skew in ((0, 0.5), (6, 0), (9, -0.25), (22, 0.5)):
            t = np.deg2rad(angle)
            axes = np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]])

            def rotate(shape, axes=axes):
                return shapely.transform(shape, lambda xy: xy @ axes)

            def plane(y, slope, axes=axes, skew=skew):
                xy = np.array([[-2, y - 2 * skew], [2, y + 2 * skew], [2, 8], [-2, 8]])
                vertices = np.c_[xy @ axes, (xy[:, 1] - 1) * slope]
                return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

            for slope in (-0.07, 0.07, 0.09):
                with self.subTest(angle=angle, slope=slope):
                    walk = fit_entrance_walk(
                        rotate(shapely.box(-1, 0, 1, 6)),
                        rotate(shapely.box(-1, 0, 1, 1)),
                        rotate(shapely.LineString([(-1, 0), (1, 0)])),
                        0,
                        WALK_WIDTH_M,
                        plane(-2, slope),
                        plane(3, slope),
                    )
                    if slope > MAXIMUM_GRADE:
                        self.assertIsNone(walk)
                        continue
                    self.assertIsNotNone(walk)
                    self.assertAlmostEqual(
                        walk.contact.length, 2 * np.hypot(1, skew), delta=3e-6
                    )
                    faces = walk.mesh.vertices[walk.mesh.triangles]
                    edges = np.diff(faces, axis=1)
                    grade = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])
                    self.assertLessEqual(
                        np.linalg.norm(grade, axis=1).max(), MAXIMUM_GRADE + 1e-7
                    )

    def test_walk_crossfall_follows_travel_and_preserves_a_sloping_public_edge(self):
        for angle in (0, 31, 93):
            t = np.deg2rad(angle)
            axes = np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]])

            def rotate(shape, axes=axes):
                return shapely.transform(shape, lambda xy: xy @ axes)

            def plane(y, slope, axes=axes):
                xy = np.array([[-2, y], [2, y], [2, 9], [-2, 9]])
                vertices = np.c_[xy @ axes, xy[:, 0] * slope]
                return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

            for slope in (0, 0.035):
                with self.subTest(angle=angle, slope=slope):
                    walk = fit_entrance_walk(
                        rotate(shapely.box(-1, 0, 1, 6)),
                        rotate(shapely.box(-1, 0, 1, 1)),
                        rotate(shapely.LineString([(-1, 0), (1, 0)])),
                        0,
                        2,
                        plane(-2, 0.065),
                        plane(5, slope),
                        course=rotate(shapely.LineString([(0, 0), (0, 5)])),
                    )
                    self.assertIsNotNone(walk)
                    points = walk.mesh.vertices
                    x, y = (points[:, :2] @ axes.T).T
                    tie = np.isclose(y, 5)
                    self.assertGreaterEqual(tie.sum(), 2)
                    np.testing.assert_allclose(
                        points[tie, 2], x[tie] * slope, atol=1e-6
                    )
                    edges = np.diff(points[walk.mesh.triangles], axis=1)
                    grades = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])[:, :, 0]
                    self.assertLessEqual(
                        np.linalg.norm(grades, axis=1).max(), MAXIMUM_GRADE + 1e-7
                    )
                    if angle == 0:
                        interior = y[walk.mesh.triangles].max(axis=1) <= 4
                        self.assertLessEqual(
                            abs(grades[interior, 0]).max(), 0.02 + 1e-7
                        )
                    if slope == 0:
                        self.assertLessEqual(abs(grades @ axes[0]).max(), 0.02 + 1e-7)

    def test_parallel_entries_limit_crossfall_without_a_diagonal_between_them(self):
        def plane(y, slope):
            xy = np.array([[-4, y], [4, y], [4, 8], [-4, 8]])
            vertices = np.c_[xy, xy[:, 0] * slope]
            return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

        walk = fit_entrance_walk(
            shapely.box(-2, 0, 2, 6),
            shapely.box(-2, 0, 0, 1),
            shapely.LineString([(-2, 0), (2, 0)]),
            0,
            2,
            plane(-2, 0.06),
            plane(5, 0),
            course=shapely.MultiLineString([[(x, 0), (x, 5)] for x in (-1, 1)]),
            additional_landings=((shapely.box(0, 0, 2, 1), 0),),
        )
        self.assertIsNotNone(walk)
        panels = walk.mesh.vertices[walk.mesh.triangles]
        slopes = WallGround.from_triangles(panels).slopes
        self.assertLessEqual(abs(slopes[:, 0]).max(), 0.02 + 1e-7)
        self.assertLessEqual(abs(slopes[:, 1]).max(), MAXIMUM_GRADE + 1e-7)

    def test_steep_court_uses_the_rise_between_landings_and_street(self):
        def flat(y, level):
            vertices = [(-4, y, level), (4, y, level), (4, 8, level), (-4, 8, level)]
            return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

        walk = fit_entrance_walk(
            shapely.box(-2, 0, 2, 6),
            shapely.box(-2, 0, 0, 1),
            shapely.LineString([(-2, 0), (2, 0)]),
            0.4,
            2,
            flat(-1, 0.3),
            flat(5, 0),
            grade=0.2,
            course=shapely.MultiLineString([[(x, 0), (x, 5)] for x in (-1, 1)]),
            additional_landings=((shapely.box(0, 0, 2, 1), 0.4),),
        )
        self.assertIsNotNone(walk)
        surface = WallGround.from_triangles(walk.mesh.vertices[walk.mesh.triangles])
        # A 40 cm drop in four metres requires at least ten percent.
        self.assertLessEqual(np.linalg.norm(surface.slopes, axis=1).max(), 0.105001)
        np.testing.assert_allclose(surface.height_range(walk.contact), 0, atol=1e-6)
        np.testing.assert_allclose(
            surface.heights(np.array([[-1, 1], [1, 1]])), 0.4, atol=1e-6
        )

    def test_transverse_grade_turns_with_the_entrance_walk(self):
        def plane(x, slope):
            xy = np.array([[x, -2], [10, -2], [10, 8], [x, 8]])
            vertices = np.c_[xy, xy[:, 1] * slope]
            return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

        course = shapely.LineString([(0, 0), (0, 3), (5, 3)])
        walk = fit_entrance_walk(
            course.buffer(1, cap_style="flat", join_style="mitre"),
            shapely.box(-1, 0, 1, 1),
            shapely.LineString([(-1, 0), (1, 0)]),
            0,
            2,
            plane(-2, 0.048),
            plane(4, 0),
            course=course,
        )
        self.assertIsNotNone(walk)
        panels = walk.mesh.vertices[walk.mesh.triangles]
        edges = np.diff(panels, axis=1)
        grades = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])[:, :, 0]
        faces = shapely.polygons(panels[:, :, :2])
        legs = shapely.box(-1, 0, 1, 4), shapely.box(-1, 2, 4, 4)
        for axis, leg in enumerate(legs):
            inside = shapely.area(shapely.intersection(faces, leg)) > 1e-7
            self.assertLessEqual(abs(grades[inside, axis]).max(), 0.02 + 1e-7)

    def test_clipped_apron_ignores_a_line_touching_the_next_bay(self):
        def flat(south):
            vertices = [(-5, south, 0), (5, south, 0), (5, 10, 0), (-5, 10, 0)]
            return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

        bays = shapely.union_all([shapely.box(-1, 0, 1, 6), shapely.box(3, 2, 4, 6)])
        apron = bays.intersection(shapely.box(-2, 0, 3, 6))
        self.assertEqual(apron.geom_type, "GeometryCollection")
        walk = fit_entrance_walk(
            apron,
            shapely.box(-1, 0, 1, 1),
            shapely.LineString([(-1, 0), (1, 0)]),
            0,
            WALK_WIDTH_M,
            flat(0),
            flat(5),
        )
        self.assertIsNotNone(walk)
        self.assertTrue(walk.footprint.equals(shapely.box(-1, 0, 1, 5)))
        self.assertAlmostEqual(walk.contact.length, 2)

    def test_rounded_street_edge_rejoins_only_when_the_snapped_surfaces_touch(self):
        def flat(south):
            vertices = [(-4, south, 0), (4, south, 0), (4, 8, 0), (-4, 8, 0)]
            return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

        for gap in (0.4e-6, 1.5e-6, 0.01):
            with self.subTest(gap=gap):
                walk = fit_entrance_walk(
                    shapely.box(-1, 0, 1, 5),
                    shapely.box(-1, 0, 1, 1),
                    shapely.LineString([(-1, 0), (1, 0)]),
                    0,
                    WALK_WIDTH_M,
                    flat(0),
                    flat(5 + gap),
                )
                if gap == 0.4e-6:
                    self.assertIsNotNone(walk)
                    self.assertAlmostEqual(walk.contact.length, 2)
                else:
                    self.assertIsNone(walk)

    def test_oblique_walk_closes_both_sides_but_leaves_its_landings_open(self):
        def flat(south):
            vertices = [(-10, south, 0), (10, south, 0), (10, 12, 0), (-10, 12, 0)]
            return WallGround({"ground": (vertices, [[0, 1, 2], [0, 2, 3]])})

        area = shapely.Polygon([(-1, 0), (1, 0), (2.37, 10), (0.37, 10)])
        doorway = shapely.LineString([(-1, 0), (1, 0)])
        walk = fit_entrance_walk(
            area,
            area.intersection(shapely.box(-2, -1, 3, 1)),
            doorway,
            0.3,
            WALK_WIDTH_M,
            flat(0),
            flat(9),
        )
        edges, levels = walk.retaining
        sides = shapely.union_all(shapely.linestrings(edges[:, :, :2]))
        self.assertTrue(sides.disjoint(doorway))
        self.assertTrue(sides.disjoint(walk.contact))
        for x in (-1, 1):
            side = shapely.LineString([(x, 0), (x + 1.233, 9)])
            self.assertLess(side.difference(sides.buffer(1e-5)).length, 1e-4)
        np.testing.assert_allclose(levels, 0, atol=2e-6)

    def test_paved_apron_regrades_the_seam_and_keeps_the_stair_toe(self):
        def plane(south, north, slope=0.035):
            xy = np.array([[-4, south], [4, south], [4, north], [-4, north]])
            return np.c_[xy, xy[:, 0] * slope], np.array([[0, 1, 2], [0, 2, 3]])

        front = SimpleNamespace(
            stairs=shapely.Polygon([(-1, -2), (1, -2), (1, 0), (-1, 0)]),
            approach=shapely.box(-1, 0, 1, 2.98),
        )
        surfaces = {
            "sidewalk": plane(2, 6),
            "paving": plane(-2, 2),
            "road": plane(7, 9),
        }
        course = shapely.LineString([(0, 3), (5, 3)])
        empty = shapely.STRtree([])
        fit = fit_paved_apron(front, course, surfaces, empty)
        self.assertEqual(set(fit.surface), {"sidewalk", "paving"})
        ground = WallGround(
            {k: (m.vertices, m.triangles) for k, m in fit.surface.items()}
        )
        np.testing.assert_allclose(
            ground.heights(np.array([[-0.4, 0], [0.4, 0]])), [-0.014, 0.014], atol=2e-6
        )
        for y in np.linspace(1, 3, 21):
            left, right = ground.heights(np.array([[-0.4, y], [0.4, y]]))
            self.assertLessEqual(abs(right - left), 0.02 * 0.8)
        occupied = shapely.STRtree([shapely.Point(0, 2)])
        self.assertIsNone(fit_paved_apron(front, course, surfaces, occupied))
        for paving in (plane(-2, 1.9), plane(-2, 2, 0)):
            flat = surfaces | {"paving": paving, "sidewalk": plane(2, 6, 0)}
            self.assertIsNone(fit_paved_apron(front, course, flat, empty))

    def test_stair_turn_preserves_the_riser_and_respects_reserved_pavement(self):
        def plane(south):
            xy = np.array([[-8.0, south], [8.0, south], [8.0, 9.0], [-8.0, 9.0]])
            return np.c_[xy, xy[:, 0] * 0.04], np.array([[0, 1, 2], [0, 2, 3]])

        ground = WallGround({"ground": plane(-1.0)})
        side = plane(5.0)
        area = shapely.Polygon([(-0.85, 0), (0.85, 0), (1.95, 5.5), (0.25, 5.5)])
        walk = fit_entrance_walk(
            area,
            area.intersection(shapely.box(-1, 0, 1, 0.2)),
            shapely.LineString([(-1, 0), (1, 0)]),
            0.08,
            1.55,
            ground,
            WallGround({"sidewalk": side}),
        )
        front = SimpleNamespace(
            walk=walk, stairs=shapely.Polygon([(-1, -2), (1, -2), (1, 0), (-1, 0)])
        )
        result = fit_stair_turn(front, side, ground, shapely.STRtree([]))

        self.assertIsNotNone(result)
        fitted, pavement, patch = result
        self.assertEqual(len(fitted.courses), 2)
        levels = WallGround({"sidewalk": pavement})
        landing = WallGround.from_triangles(fitted.mesh.vertices[fitted.mesh.triangles])
        edge = np.array(
            [
                walk.contact.interpolate(fraction, normalized=True).coords[0]
                for fraction in np.linspace(0, 1, 41)
            ]
        )
        np.testing.assert_allclose(
            landing.heights(edge), levels.heights(edge), atol=2e-6
        )
        toe = np.column_stack((np.linspace(-0.8, 0.8, 17), np.zeros(17)))
        np.testing.assert_allclose(landing.heights(toe), 0.08, atol=2e-6)
        self.assertIsNone(
            fit_stair_turn(front, side, ground, shapely.STRtree([patch.centroid]))
        )
        self.assertIsNone(
            fit_stair_turn(front, plane(5.5), ground, shapely.STRtree([]))
        )

        # A short transition on either side must leave the entire checked
        # through route and the opposite transition in place.
        def shortened(direction, reach):
            xy = side[0][:, :2].copy()
            centre = walk.contact.centroid.x
            xy[direction * (xy[:, 0] - centre) > 0, 0] = centre + direction * reach
            slab = np.c_[xy, xy[:, 0] * 0.04], side[1]
            return fit_stair_turn(front, slab, ground, shapely.STRtree([]))

        for direction, reach in ((1, 2.8), (-1, 2.45)):
            turn, _, region = shortened(direction, reach)
            self.assertEqual(turn.courses, fitted.courses)
            self.assertLess(region.area, patch.area)
            kept = 0 if direction > 0 else 2
            self.assertAlmostEqual(region.bounds[kept], patch.bounds[kept])
            self.assertIsNone(shortened(direction, 2.2))

            # A neighbouring entrance can consume the same transition.
            def neighbour(distance, direction=direction):
                x = walk.contact.centroid.x + direction * distance
                return shapely.box(x - 0.01, 5, x + 0.01, 7)

            entry = neighbour(reach)
            turn, _, free = fit_stair_turn(
                front, side, ground, shapely.STRtree([entry])
            )
            self.assertEqual(turn.courses, fitted.courses)
            self.assertTrue(free.disjoint(entry))
            self.assertAlmostEqual(free.area, region.area)
            self.assertIsNone(
                fit_stair_turn(front, side, ground, shapely.STRtree([neighbour(2.2)]))
            )

    def test_sloping_street_keeps_the_last_riser_level_across_the_walk(self):
        model = SimpleNamespace(
            polygon=shapely.box(-4, 0, 4, 7),
            foundation=SimpleNamespace(apron_m=0),
            bottom=1.0,
            top=5,
            passages=(),
            group=None,
        )

        def slope(south, north):
            return (
                [
                    (x, y, 0.05 * x)
                    for x, y in [(-8, south), (8, south), (8, north), (-8, north)]
                ],
                [[0, 1, 2], [0, 2, 3]],
            )

        terrain = {"ground": slope(-7, 0)}
        pavement = {"sidewalk": slope(-9, -7)}
        ground = WallGround(terrain | pavement)
        front = frontages(
            [model], [()], [], shapely.Polygon(), terrain, pavement, ground
        )[0]
        treads = [core[0] for core, _ in entrance_steps(front, model.bottom)]
        foot = treads[-1][2, 2]
        meshes = MeshBuffers()
        meshes.add("ground", *terrain["ground"])
        pave_entrances(meshes, {0: front})
        corners = np.asarray(shapely.orient_polygons(model.polygon).exterior.coords)
        a, b = corners[front.side : front.side + 2]
        _, axis, normal = edge_frame(a, b)
        under_steps = (
            a
            + front.station * axis
            + np.outer(np.linspace(0.1, foot - 0.1, 10), normal)
        )
        self.assertTrue(
            np.isfinite(surface_elevations(meshes["paving"], under_steps)).all()
        )
        self.assertFalse(
            np.isfinite(surface_elevations(meshes["ground"], under_steps)).any()
        )
        mesh = front.walk.mesh
        contact = mesh.vertices[np.isclose(mesh.vertices[:, 1], -foot)]
        self.assertGreaterEqual(np.ptp(contact[:, 0]), WALK_WIDTH_M - 1e-6)
        rise = (model.bottom - front.ground) / len(treads)
        np.testing.assert_allclose(
            model.bottom + treads[-1][2, 1] - contact[:, 2], rise, atol=1e-6
        )
        street = mesh.vertices[np.isclose(mesh.vertices[:, 1], -7)]
        self.assertGreaterEqual(len(street), 2)
        np.testing.assert_allclose(street[:, 2], street[:, 0] * 0.05, atol=1e-6)

    def test_unserved_home_grades_over_a_hump_to_the_public_walk(self):
        home = SimpleNamespace(
            polygon=shapely.box(-3, 0, 3, 8),
            foundation=True,
            bottom=0.0,
            top=5.0,
            group=None,
            passages=(),
        )

        def strip(rows):
            vertices = [(x, y, z) for y, z in rows for x in (-9, 9)]
            faces = [
                face
                for i in range(0, len(vertices) - 2, 2)
                for face in ([i, i + 1, i + 2], [i + 1, i + 3, i + 2])
            ]
            return vertices, faces

        def fit(height):
            ground = {"ground": strip([(-6, height), (-3, 0.24), (-1, 0), (0, 0)])}
            street = {"sidewalk": strip([(-8, height), (-6, height)])}
            return frontages(
                [home],
                [()],
                [],
                shapely.Polygon(),
                ground,
                street,
                WallGround(ground | street),
            )

        for height in (-0.12, 0.16):
            front = fit(height)[0]
            self.assertIsNone(front.stairs)
            self.assertEqual(front.sill, home.bottom)
            mesh = front.walk.mesh
            samples = WallGround.from_triangles(mesh.vertices[mesh.triangles])
            self.assertLessEqual(np.linalg.norm(samples.slopes, axis=1).max(), 0.080001)
            np.testing.assert_allclose(
                samples.heights(np.array([[0, 0], [0, -1.5], [0, -6]])),
                [0, 0, height],
                atol=1e-6,
            )
        self.assertFalse(fit(0.8))

    def test_compact_homes_keep_access_across_storey_transitions(self):
        def slab(south, north):
            return (
                [(-8, south, 0), (8, south, 0), (8, north, 0), (-8, north, 0)],
                [[0, 1, 2], [0, 2, 3]],
            )

        ground = {"ground": slab(-8, 0)}
        pavement = {"sidewalk": slab(-5, -3)}
        support = WallGround(ground)
        home = SimpleNamespace(
            polygon=shapely.box(-3, 0, 3, 7),
            foundation=SimpleNamespace(apron_m=0),
            bottom=0.5,
            passages=(),
            group=None,
        )

        def solve(water):
            return frontages([home], [()], [], water, ground, pavement, support)

        for height in (5.4, 5.6, 6.0, 6.4, 9.0):
            with self.subTest(height=height):
                home.top = home.bottom + height
                front = solve(shapely.Polygon())[0]
                self.assertTrue(front.stairs.is_valid)
                self.assertGreater(
                    front.approach.intersection(shapely.box(-8, -5, 8, -3)).area, 0
                )
                self.assertFalse(solve(shapely.box(-8, -2, 8, -1)))

        home.polygon = shapely.box(-3, 0, 3, 1)
        self.assertFalse(solve(shapely.Polygon()))

    def test_small_building_gets_grounded_stoop_where_the_full_apron_fits(self):
        model = SimpleNamespace(
            polygon=shapely.box(-4, 0, 4, 7),
            foundation=SimpleNamespace(apron_m=0),
            bottom=0.5,
            top=4.5,
            passages=(),
            group=None,
        )
        faces = [[0, 1, 2], [0, 2, 3]]

        def slab(south, north):
            return [(-8, south, 0), (8, south, 0), (8, north, 0), (-8, north, 0)]

        pavement = {"sidewalk": (slab(-4.9, -3.1), faces)}
        terrain = {"ground": (slab(-8, 0), faces)}
        result = frontages(
            [model], [()], [], shapely.Polygon(), terrain, pavement, WallGround(terrain)
        )
        front = result[0]
        self.assertIsNone(front.sill)
        self.assertTrue(front.needs_paving)
        stairs = list(entrance_steps(front, model.bottom))
        self.assertEqual(len(stairs), 4)
        self.assertAlmostEqual(front.stairs.area, APPROACH_DEPTH_M * APPROACH_WIDTH_M)
        levels = [core[0, 0, 1] for core, _ in stairs]
        np.testing.assert_allclose(levels, [0, -0.125, -0.25, -0.375])
        for i, (core, stone) in enumerate(stairs):
            tread, left, right, riser = core
            self.assertLess(left[:, 1].min(), -0.5)
            self.assertLess(right[:, 1].min(), -0.5)
            np.testing.assert_allclose(stone[-1, [0, 3]], tread[[1, 2]])
            np.testing.assert_allclose(stone[-1, [1, 2]], riser[[0, 3]])
            if i + 1 < len(stairs):
                next_tread = stairs[i + 1][0][0]
                np.testing.assert_allclose(riser[[1, 2]], next_tread[[0, 3]])
            else:
                self.assertLess(riser[:, 1].min(), -0.5)
            panels = np.concatenate([core, stone])
            normals = np.cross(panels[:, 1] - panels[:, 0], panels[:, 2] - panels[:, 0])
            np.testing.assert_array_equal(
                np.sign(normals),
                [
                    [0, 1, 0],
                    [-1, 0, 0],
                    [1, 0, 0],
                    [0, 0, 1],
                    [-1, 0, 0],
                    [1, 0, 0],
                    [0, 0, 1],
                ],
            )

        corners = shapely.get_coordinates(
            shapely.orient_polygons(model.polygon).exterior
        )
        a, b = corners[front.side : front.side + 2]
        _, axis, _ = edge_frame(a, b)
        meshes = MeshBuffers()
        fixtures = []
        draw_low_front(
            meshes,
            a,
            b,
            model.bottom,
            model.top,
            "wall",
            FacadeView((0, -9)),
            replace(front, public_use="library"),
            lights=fixtures,
        )
        rail = np.asarray(meshes["painted iron"][0])
        across = (rail[:, :2] - a) @ axis - front.station
        self.assertGreaterEqual(2 * np.min(abs(across)), WALK_WIDTH_M)
        self.assertEqual(set(np.sign(across)), {-1.0, 1.0})
        tread_height = indexed_surface_elevations(meshes["foundation"])
        edge_height = indexed_surface_elevations(meshes["balustrade limestone"])
        seating = rail[:, 2] - np.fmax(
            tread_height(rail[:, :2]), edge_height(rail[:, :2])
        )
        self.assertTrue(np.isfinite(seating).all())
        np.testing.assert_allclose(seating[seating < 0], np.full(16, -0.004))
        (light,) = fixtures
        lens = np.asarray(meshes[EXTERIOR_ENTRANCE_LIGHT_LENS][0])
        self.assertEqual(len(lens), 4)
        self.assertGreater(light.position[2], light.target[2])
        self.assertTrue(front.approach.covers(shapely.Point(light.target[:2])))
        self.assertGreaterEqual(
            2 * np.min(abs((lens[:, :2] - a) @ axis - front.station)), WALK_WIDTH_M
        )

        top = model.bottom + 3.35
        canopy = fit_entrance_canopy(
            model, front, top, (), shapely.STRtree([]), (), WallGround(terrain)
        )
        self.assertIsNotNone(canopy)
        self.assertAlmostEqual(
            canopy.mesh.vertices[:, 2].min() - model.bottom, PEDESTRIAN_HEADROOM_M
        )
        lens = canopy.lens
        self.assertTrue(
            shapely.covers(canopy.footprint, shapely.points(lens.vertices[:, :2])).all()
        )
        self.assertGreater(lens.vertices[:, 2].min(), canopy.mesh.vertices[:, 2].min())
        self.assertLess(canopy.light_position[2], lens.vertices[:, 2].min())
        self.assertTrue((vertex_normals(lens.vertices, lens.triangles)[:, 2] < 0).all())
        self.assertIsNone(
            fit_entrance_canopy(
                model,
                front,
                model.bottom + PEDESTRIAN_HEADROOM_M,
                (),
                shapely.STRtree([]),
                (),
            )
        )

        hole = {
            "ground": (
                [*slab(-8, -1.3), *slab(-0.8, 0)],
                [*faces, *[[i + 4 for i in face] for face in faces]],
            )
        }
        self.assertFalse(
            frontages(
                [model], [()], [], shapely.Polygon(), hole, pavement, WallGround(hole)
            )
        )

    def test_compact_frontage_joins_full_width_pavement_on_a_supported_landing(self):
        polygon = shapely.orient_polygons(shapely.box(-4, 0, 4, 7))
        model = SimpleNamespace(
            foundation=SimpleNamespace(apron_m=0),
            bottom=0,
            top=4,
            polygon=polygon,
            passages=(),
            group=None,
        )
        faces = [[0, 1, 2], [0, 2, 3]]
        soil = ([(-7, -0.55, 0), (7, -0.55, 0), (7, 0, 0), (-7, 0, 0)], faces)
        walk = ([(-8, -2.4, 0), (8, -2.4, 0), (8, -0.55, 0), (-8, -0.55, 0)], faces)
        terrain, pavement = {"ground": soil}, {"sidewalk": walk}
        fronts = frontages(
            [model], [()], [], shapely.Polygon(), terrain, pavement, WallGround(terrain)
        )
        front = fronts[0]
        self.assertTrue(front.pave_landing)
        self.assertEqual(front.sill, 0)
        meshes = MeshBuffers()
        meshes.add("ground", *soil)
        meshes.add("sidewalk", *walk)
        pave_entrances(meshes, fronts)
        samples = np.column_stack((np.zeros(101), np.linspace(-1.5, -1e-4, 101)))
        heights = np.maximum(
            surface_elevations(meshes["sidewalk"], samples),
            surface_elevations(meshes["paving"], samples),
        )
        np.testing.assert_allclose(heights, 0, atol=2e-6)
        a, b = np.asarray(polygon.exterior.coords)[front.side : front.side + 2]
        draw_low_front(
            meshes, a, b, model.bottom, model.top, "wall", FacadeView((0, -6)), front
        )
        self.assertTrue(len(meshes["entrance door"][1]))

        gap = {
            "ground": (
                [(x, y + 0.03 if y < -0.5 else y, z) for x, y, z in soil[0]],
                faces,
            )
        }
        step = {"sidewalk": ([(x, y, z + 0.045) for x, y, z in walk[0]], faces)}
        road = {"road": soil, **pavement}
        for land, routes in ((gap, pavement), (terrain, step), (terrain, road)):
            self.assertFalse(
                frontages(
                    [model], [()], [], shapely.Polygon(), land, routes, WallGround(land)
                )
            )

    def test_long_supported_stoop_becomes_a_step_free_frontage(self):
        model = SimpleNamespace(
            bottom=0.50,
            top=4.50,
            polygon=shapely.box(-8, 0, 8, 11),
            foundation=SimpleNamespace(apron_m=4),
            passages=(),
            group=None,
        )
        faces = [[0, 1, 2], [0, 2, 3]]
        ground = {
            "ground": ([(-12, -14, 0), (12, -14, 0), (12, 0, 0), (-12, 0, 0)], faces)
        }
        pavement = {
            "sidewalk": (
                [(-12, -12, 0), (12, -12, 0), (12, -10, 0), (-12, -10, 0)],
                faces,
            )
        }
        surfaces = ground | pavement
        fronts = frontages(
            [model], [()], [], shapely.Polygon(), ground, pavement, WallGround(surfaces)
        )
        front = fronts[0]
        self.assertEqual(front.sill, model.bottom)
        self.assertIsNotNone(front.walk)
        self.assertAlmostEqual(front.walk.contact.length, 1.55)
        # Both triangles span the entry without a vertex in the walk strip.
        # An unrelated paved island must leave the fitted contact untouched.
        vertices, triangles = map(np.asarray, pavement["sidewalk"])
        expanded = {"sidewalk": (
            np.vstack((vertices, vertices + [100, 0, 3])),
            np.vstack((triangles, triangles + len(vertices))),
        )}
        other = frontages(
            [model], [()], [], shapely.Polygon(), ground, expanded, WallGround(ground | expanded)
        )[0]
        self.assertEqual(other.walk.contact, front.walk.contact)
        np.testing.assert_array_equal(other.walk.mesh.vertices, front.walk.mesh.vertices)
        canopy = fit_entrance_canopy(
            model, front, model.top, (), shapely.STRtree([]), (), WallGround(surfaces)
        )
        self.assertIsNotNone(canopy)
        self.assertGreater(canopy.footprint.difference(front.walk.footprint).area, 0)
        faces = front.walk.mesh.vertices[front.walk.mesh.triangles]
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        gradient = np.linalg.norm(normals[:, :2] / normals[:, 2, None], axis=1)
        self.assertLessEqual(gradient.max(), MAXIMUM_GRADE + 1e-7)
        meshes = MeshBuffers()
        for material, mesh in surfaces.items():
            meshes.add(material, *mesh)
        excavation, _ = pave_entrances(meshes, fronts)
        self.assertFalse(excavation.is_empty)
        seam = np.c_[np.linspace(-0.77, 0.77, 11), np.full(11, -10.0)]
        np.testing.assert_allclose(
            surface_elevations(meshes["paving"], seam), 0, atol=2e-6
        )
        x, y = np.meshgrid(np.linspace(-0.75, 0.75, 9), np.linspace(-1.49, -0.01, 9))
        landing = np.c_[x.ravel(), y.ravel()]
        np.testing.assert_allclose(
            surface_elevations(meshes["paving"], landing), model.bottom, atol=2e-6
        )
        self.assertFalse(
            np.isfinite(surface_elevations(meshes["ground"], landing)).any()
        )

    def test_public_entrance_can_move_to_a_step_free_bay_for_the_same_tenant(self):
        model = SimpleNamespace(
            bottom=0.5,
            top=4.5,
            polygon=shapely.box(-8, 0, 8, 11),
            foundation=SimpleNamespace(apron_m=4),
            passages=(),
            group=None,
        )

        def strip(south, north):
            return [(-12, south, 0), (12, south, 0), (12, north, 0), (-12, north, 0)]

        faces = np.array([[0, 1, 2], [0, 2, 3]])
        ground = {"ground": (strip(-6, 23), faces)}
        pavement = {
            "sidewalk": (strip(-5, -3) + strip(21, 23), np.vstack((faces, faces + 4)))
        }
        support = WallGround(ground | pavement)
        store = ("poi", shapely.Point(0, 1), {"class": "shop"})
        other = ("poi", shapely.Point(0, 10), {"class": "shop"})
        for tenants in ([store], [store, other], []):
            with self.subTest(tenants=tenants):
                front = frontages(
                    [model], [()], tenants, shapely.Polygon(), ground, pavement, support
                )[0]
                if tenants == [store]:
                    self.assertEqual(front.public_use, "shop")
                    self.assertEqual(front.sill, model.bottom)
                    self.assertIsNone(front.stairs)
                    self.assertAlmostEqual(front.walk.contact.centroid.y, 21)
                else:
                    self.assertIsNotNone(front.stairs)
                    self.assertLess(front.stairs.centroid.y, 0)

    def test_rising_sidewalk_can_meet_a_door_above_a_lower_forecourt(self):
        model = SimpleNamespace(
            bottom=0.42,
            top=4.5,
            polygon=shapely.box(-8, 0, 8, 11),
            foundation=SimpleNamespace(apron_m=4),
            passages=(),
            group=None,
        )
        faces = [[0, 1, 2], [0, 2, 3]]
        for level in (0.21, 0.0):
            with self.subTest(sidewalk=level):
                ground = {
                    "ground": (
                        [(-12, -5, level), (12, -5, level), (12, 0, 0), (-12, 0, 0)],
                        faces,
                    )
                }
                paving = {
                    "sidewalk": (
                        [
                            (-12, -7, level),
                            (12, -7, level),
                            (12, -5, level),
                            (-12, -5, level),
                        ],
                        faces,
                    )
                }
                front = frontages(
                    [model],
                    [()],
                    [],
                    shapely.Polygon(),
                    ground,
                    paving,
                    WallGround(ground | paving),
                )[0]
                if level == 0:
                    self.assertIsNone(front.sill)
                    self.assertIsNotNone(front.stairs)
                    continue
                self.assertEqual(front.sill, model.bottom)
                self.assertIsNone(front.stairs)
                seam = np.c_[np.linspace(-0.75, 0.75, 9), np.full(9, -5.0)]
                mesh = front.walk.mesh
                np.testing.assert_allclose(
                    surface_elevations((mesh.vertices, mesh.triangles), seam),
                    level,
                    atol=2e-6,
                )

    def test_step_free_entrance_joins_a_separate_sidewalk_on_supported_ground(self):
        polygon = shapely.orient_polygons(shapely.box(-7, 0, 7, 15))
        model = SimpleNamespace(
            foundation=SimpleNamespace(apron_m=6),
            bottom=0.05,
            top=4.05,
            polygon=polygon,
            passages=(),
            group=None,
        )
        faces = [[0, 1, 2], [0, 2, 3]]
        soil = ([(-12, -10, 0), (12, -10, 0), (12, 0, 0), (-12, 0, 0)], faces)
        walk = ([(-8, -8.9, 0), (8, -8.9, 0), (8, -7.1, 0), (-8, -7.1, 0)], faces)
        paving = {"sidewalk": walk}
        ground = {"ground": soil}
        front = frontages(
            [model], [[]], [], shapely.Polygon(), ground, paving, WallGround(ground)
        )[0]
        self.assertTrue(front.ramp)
        self.assertAlmostEqual(front.sill, model.bottom)
        self.assertTrue(front.needs_paving)
        a, b = np.asarray(polygon.exterior.coords)[front.side : front.side + 2]
        meshes = MeshBuffers()
        meshes.add("ground", *soil)
        meshes.add("sidewalk", *walk)
        pave_entrances(meshes, {0: front})
        draw_low_front(
            meshes, a, b, model.bottom, model.top, "wall", FacadeView((0, -9)), front
        )
        stations = np.linspace(-8, 0, 161)
        points = np.column_stack((np.zeros(len(stations)), stations))
        levels = np.maximum(
            surface_elevations(meshes["sidewalk"], points),
            surface_elevations(meshes["paving"], points),
        )
        self.assertTrue(np.isfinite(levels).all())
        self.assertAlmostEqual(levels[0], 0)
        self.assertAlmostEqual(levels[-1], front.sill)
        self.assertLessEqual(
            np.max(np.abs(np.diff(levels) / np.diff(stations))), MAXIMUM_GRADE + 1e-7
        )
        canopy = fit_entrance_canopy(
            model, front, model.top, (), shapely.STRtree([]), ()
        )
        self.assertIsNotNone(canopy)
        self.assertAlmostEqual(
            canopy.mesh.vertices[:, 2].min() - front.sill, PEDESTRIAN_HEADROOM_M
        )
        self.assertIsNone(
            fit_entrance_canopy(
                model, front, model.top, (), shapely.STRtree([canopy.footprint]), ()
            )
        )
        points = np.column_stack(
            (np.asarray(canopy.footprint.exterior.coords)[:4], np.zeros(4))
        )
        clearance = ClearanceCut(points[np.asarray(faces)], 3.1)
        self.assertIsNone(
            fit_entrance_canopy(
                model, front, model.top, (), shapely.STRtree([]), (clearance,)
            )
        )

        cut = {
            "ground": (
                [(-12, -10, 0), (12, -10, 0), (12, -0.3, 0), (-12, -0.3, 0)],
                faces,
            )
        }
        self.assertFalse(
            frontages(
                [model], [[]], [], shapely.Polygon(), cut, paving, WallGround(cut)
            )
        )

        above_floor = [
            (-2, 0.03, 0.11),
            (2, 0.03, 0.11),
            (2, 0.085, 0.11),
            (-2, 0.085, 0.11),
        ]
        raised_soil = (
            [*soil[0], *above_floor],
            [*faces, *[[i + 4 for i in face] for face in faces]],
        )
        terrain = {"ground": raised_soil}
        with_cut = frontages(
            [model], [[]], [], shapely.Polygon(), terrain, paving, WallGround(terrain)
        )[0]
        self.assertTrue(any(section.excavated for section in with_cut.floor))
        surfaces = MeshBuffers()
        surfaces.add("ground", *raised_soil)
        excavation, _ = pave_entrances(surfaces, {0: with_cut})
        self.assertFalse(excavation.is_empty)
        self.assertFalse(
            np.isfinite(surface_elevations(surfaces["ground"], [[0, 0.05]])[0])
        )
        self.assertAlmostEqual(
            surface_elevations(surfaces["ground"], [[1.7, 0.05]])[0], 0.11
        )

    def test_curtain_clearance_and_draw_are_stable_in_the_room_frame(self):
        window = (1.1, 0.9, 2.4, 2.3)

        def room(offset, storey, doorway=None):
            mesh = MeshBuffers()
            draw_window_rooms(
                mesh,
                [window] if doorway is None else [window, doorway],
                offset,
                np.array([1.0, 0.0]),
                np.array([0.0, -1.0]),
                0.0,
                3.35,
                shapely.box(*offset, *(offset + [7, 6])),
                storey=storey,
                doorway=doorway,
            )
            return mesh

        mesh = room(np.zeros(2), 0)
        points, triangles = map(np.asarray, mesh["linen curtain"])
        track = np.asarray(mesh["frame"][0])
        self.assertAlmostEqual(points[:, 2].max(), track[:, 2].min())
        self.assertGreater(
            points[:, 2].min(), np.asarray(mesh["interior floor"][0])[:, 2].max()
        )
        self.assertGreater(points[:, 1].min(), 0.135)
        self.assertLess(
            points[:, 1].max(), np.asarray(mesh["interior joinery"][0])[:, 1].min()
        )
        opening = points[triangles, 0]
        centre = (window[0] + window[2]) / 2
        self.assertTrue(
            ((opening.max(axis=1) < centre) | (opening.min(axis=1) > centre)).all()
        )
        offset = np.array([312.5, -204.2])
        moved = np.asarray(room(offset, 0)["linen curtain"][0])
        np.testing.assert_allclose(moved, points + [*offset, 0])
        self.assertFalse(np.allclose(room(np.zeros(2), 1)["linen curtain"][0], points))
        lobby = room(np.zeros(2), 0, (4.4, 0.0, 5.7, 2.25))
        self.assertIn("interior floor", lobby)
        self.assertNotIn("linen curtain", lobby)

    def test_wide_shades_leave_a_view_below_the_hem(self):
        window = (1.0, 0.9, 3.5, 2.3)
        left, sill, right, head = window
        hems = set()
        for storey in range(6):
            mesh = MeshBuffers()
            draw_window_rooms(
                mesh,
                [window],
                np.zeros(2),
                np.array([1.0, 0.0]),
                np.array([0.0, -1.0]),
                0.0,
                3.35,
                shapely.box(0, 0, 8, 6),
                storey=storey,
            )
            if "linen curtain" not in mesh:
                continue
            panel = np.asarray(mesh["linen curtain"][0])
            fittings = np.asarray(mesh["frame"][0])
            hem = panel[:, 2].min()
            hems.add(hem)
            self.assertGreater(hem, sill)
            self.assertLess(hem, head)
            self.assertGreater(panel[:, 2].max(), head)
            self.assertGreater(panel[:, 1].min(), 0.135)
            np.testing.assert_allclose(np.unique(panel[:, 0]), [left, right])
            for edge in (hem, panel[:, 2].max()):
                self.assertTrue(np.isclose(fittings[:, 2], edge).any())
        self.assertGreater(len(hems), 1)

    def test_neighboring_panes_share_an_enclosed_room(self):
        first = (1.1, 0.9, 2.4, 2.3)
        second = (4.5, 0.9, 5.8, 2.3)
        wall = (np.zeros(2), np.array([1.0, 0.0]), np.array([0.0, -1.0]))
        recipe = MeshBuffers()
        glazed = draw_window_rooms(
            recipe, [first, second], *wall, 0.0, 3.35, shapely.box(0, 0, 7, 6)
        )
        self.assertEqual(glazed, {first, second})
        points, triangles = map(np.asarray, recipe["interior plaster"])
        faces = points[triangles]
        separators = (np.ptp(faces[:, :, 0], axis=1) < 1e-8) & (
            np.ptp(faces[:, :, 1], axis=1) > 1.0
        )
        self.assertTrue(separators.any())
        self.assertFalse(
            (
                (faces[separators, 0, 0] > first[2])
                & (faces[separators, 0, 0] < second[0])
            ).any()
        )
        wall_near = faces[
            (np.ptp(faces[:, :, 1], axis=1) < 1e-8) & (faces[:, 0, 1] < 0.2)
        ]
        projected = shapely.union_all(shapely.polygons(wall_near[:, :, [0, 2]]))
        self.assertTrue(projected.covers(shapely.Point(3.5, 1.5)))
        for opening in (first, second):
            self.assertTrue(projected.disjoint(shapely.box(*opening).buffer(-0.01)))

    def test_shop_subclass_only_describes_retail_occupants(self):
        footprints = shapely.STRtree([shapely.box(0, 0, 20, 10)])
        for subtype, use in (
            ("sports", "sports"),
            ("pottery", "gift"),
            ("supermarket", "grocery"),
            ("other", "shop"),
        ):
            features = [
                ("poi", shapely.Point(1, 1), {"class": "sports"}),
                ("poi", shapely.Point(3, 2), {"class": "shop", "subclass": subtype}),
                (
                    "poi",
                    shapely.Point(18, 1),
                    {"class": "pharmacy", "subclass": "sports"},
                ),
            ]
            matches = _public_frontages(footprints, features)
            self.assertEqual(_entry_use(matches[0], (1, 0)), use)
            self.assertEqual(_entry_use(matches[0], (18, 0)), "pharmacy")

    def test_entry_use_follows_the_nearest_unambiguous_ground_floor_poi(self):
        footprints = shapely.STRtree(
            [shapely.box(0, 0, 20, 10), shapely.box(8, 0, 12, 6)]
        )
        observations = [
            ("poi", shapely.Point(10, 1), {"class": "shop"}),
            ("poi", shapely.Point(2, 1), {"class": "library", "level": 1}),
            ("poi", shapely.Point(18, 2), {"class": "cafe"}),
            ("poi", shapely.Point(3, 2), {"class": "grocery"}),
        ]
        for features in (observations, reversed(observations)):
            matches = _public_frontages(footprints, features)
            self.assertEqual(set(matches), {0})
            self.assertEqual(_entry_use(matches[0], (10, 0)), "grocery")
            self.assertEqual(_entry_use(matches[0], (18, 0)), "cafe")

    def test_ground_floor_public_use_gets_a_glazed_entry_and_a_room(self):
        polygon = shapely.box(-5, 0, 5, 7)
        model = SimpleNamespace(
            polygon=polygon,
            foundation=SimpleNamespace(apron_m=0),
            bottom=0.0,
            top=4.5,
            passages=(),
            group=None,
        )
        faces = [[0, 1, 2], [0, 2, 3]]
        walk = {"sidewalk": ([(-6, -2, 0), (6, -2, 0), (6, 0, 0), (-6, 0, 0)], faces)}
        ground = WallGround(walk)
        for observation, backed in (
            ({"level": 0}, True),
            ({"level": 1}, False),
            ({"access": "private"}, False),
        ):
            facilities = [
                ("poi", shapely.Point(1.5, 2.5), {"class": "restaurant", **observation})
            ]
            front = frontages(
                [model], [()], facilities, shapely.Polygon(), {}, walk, ground
            )[0]
            self.assertEqual(front.public_entry, backed)
            self.assertEqual(front.public_use, "restaurant" if backed else None)
            a, b = np.asarray(shapely.orient_polygons(polygon).exterior.coords)[
                front.side : front.side + 2
            ]
            drawn = MeshBuffers()
            rooms = []
            draw_low_front(
                drawn,
                a,
                b,
                model.bottom,
                model.top,
                "wall",
                FacadeView((0, -6)),
                front,
                footprint=polygon,
                bays=False,
                lights=rooms,
            )
            self.assertIn("entrance door", drawn)
            lamps = install_entrance_luminaires(drawn, rooms, ())
            if backed:
                pane, _ = drawn[WINDOW_GLAZING]
                floor, _ = drawn["interior floor"]
                self.assertGreater(np.asarray(pane)[:, 2].max(), 2.0)
                np.testing.assert_allclose(np.asarray(floor)[:, 2], front.sill)
                self.assertTrue(
                    shapely.covers(
                        polygon, shapely.points(np.asarray(floor)[:, :2])
                    ).all()
                )
                (room,) = rooms
                (lamp,) = lamps
                lens = np.asarray(drawn[ENTRANCE_LIGHT_LENS][0])
                self.assertTrue(
                    shapely.covers(polygon, shapely.points(lens[:, :2])).all()
                )
                self.assertLess(lamp[2], float(lens[:, 2].min()))
                self.assertAlmostEqual(
                    room.ceiling_seat[2] - lens[0, 2], FIXTURE_DEPTH_M + 0.002
                )
                clear_span = np.array([[[-2, 0, 0], [2, 0, 0], [0, 4, 0]]], float)
                blocked = install_entrance_luminaires(
                    MeshBuffers(), rooms, (ClearanceCut(clear_span, model.top),)
                )
                self.assertFalse(blocked)
            else:
                self.assertNotIn(WINDOW_GLAZING, drawn)
                self.assertFalse(lamps)

    def test_frontage_uses_a_clear_path_and_lands_on_the_solved_pad(self):
        polygon = shapely.orient_polygons(shapely.box(-7, 0, 7, 15))
        model = SimpleNamespace(
            foundation=SimpleNamespace(apron_m=6),
            bottom=0.50,
            top=4.50,
            polygon=polygon,
            passages=(),
            group=None,
        )
        path = [
            (
                "transportation",
                shapely.LineString([(-8, -8), (8, -8)]),
                {"class": "path"},
            )
        ]
        ground = {
            "ground": (
                [(-12, -10, 0), (12, -10, 0), (12, 0, 0), (-12, 0, 0)],
                [[0, 1, 2], [0, 2, 3]],
            )
        }
        walkways = {
            "sidewalk": (
                [(-8, -8.9, 0), (8, -8.9, 0), (8, -7.1, 0), (-8, -7.1, 0)],
                [[0, 1, 2], [0, 2, 3]],
            )
        }
        self.assertFalse(frontages([model], [[]], path, shapely.Polygon(), ground, {}))
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            self.assertFalse(
                frontages(
                    [model], [[]], path, shapely.box(-10, -6, 10, -3), ground, walkways, cache=cache,
                )
            )
            (front,) = frontages(
                [model], [[]], path, shapely.Polygon(), ground, walkways, cache=cache,
            ).values()
        reverse = SimpleNamespace(
            **(vars(model) | {"polygon": shapely.reverse(polygon)})
        )
        (reversed_front,) = frontages(
            [reverse], [[]], path, shapely.Polygon(), ground, walkways
        ).values()
        self.assertTrue(reversed_front.approach.equals(front.approach))
        raised = ground | {
            "sidewalk": (
                [(-0.08, -0.15, 0), (0.08, -0.15, 0), (0, -0.12, 0.9)],
                [[0, 1, 2]],
            )
        }
        (alternate,) = frontages(
            [model], [[]], path, shapely.Polygon(), raised, walkways, WallGround(raised)
        ).values()
        self.assertGreater(abs(alternate.station - front.station), 1.0)
        self.assertFalse(alternate.approach.covers(shapely.Point(0, -0.15)))
        corners = np.array(polygon.exterior.coords)
        a, b = corners[front.side : front.side + 2]
        meshes = MeshBuffers()
        draw_low_front(meshes, a, b, 0.50, 4.50, "wall", FacadeView((0, -9)), front)
        door = np.asarray(meshes["entrance door"][0])
        stairs = np.asarray(meshes["foundation"][0])
        hardware = np.asarray(meshes["stainless steel"][0])
        np.testing.assert_allclose(
            [door[:, 2].min(), door[:, 2].max()], [0.50, 0.50 + DOOR_HEIGHT_M]
        )
        self.assertGreater(door[:, 1].min(), 0)
        self.assertLess(hardware[:, 1].min(), door[:, 1].min())
        self.assertAlmostEqual(float(stairs[:, 1].min()), -APPROACH_DEPTH_M)
        self.assertAlmostEqual(float(stairs[:, 2].max()), 0.50)
        self.assertLess(stairs[:, 2].min(), front.ground)
        windows = np.asarray(meshes["glass"][0])
        self.assertTrue(np.any(windows[:, 2] < door[:, 2].max()))
        self.assertFalse(
            np.any(
                (windows[:, 0] > door[:, 0].min())
                & (windows[:, 0] < door[:, 0].max())
                & (windows[:, 2] < door[:, 2].max())
            )
        )
        meshes.add("ground", *ground["ground"])
        pave_entrances(meshes, {0: front})
        self.assertEqual(surface_elevations(meshes["paving"], [[0, -5]])[0], 0)
        self.assertEqual(surface_elevations(meshes["ground"], [[0, -5]])[0], -np.inf)

        detailed = MeshBuffers()
        draw_low_front(
            detailed,
            a,
            b,
            0.50,
            4.50,
            "wall",
            FacadeView((0, -9)),
            front,
            footprint=polygon,
        )
        pane = np.asarray(detailed[WINDOW_GLAZING][0])
        room = np.asarray(detailed["interior plaster"][0])
        floor = np.asarray(detailed["interior floor"][0])
        self.assertTrue(shapely.contains_xy(polygon, *room[:, :2].T).all())
        self.assertGreater(room[:, 1].max() - pane[:, 1].min(), 2.0)
        self.assertLess(floor[:, 2].max(), pane[:, 2].min())
        self.assertGreater(room[:, 2].max(), pane[:, 2].max())
        self.assertIn("interior joinery", detailed)

        shallow = MeshBuffers()
        draw_low_front(
            shallow,
            a,
            b,
            0.50,
            4.50,
            "wall",
            FacadeView((0, -9)),
            front,
            footprint=shapely.box(-7, 0, 7, 1),
        )
        self.assertIn("glass", shallow)
        self.assertNotIn(WINDOW_GLAZING, shallow)
        self.assertNotIn("interior plaster", shallow)
