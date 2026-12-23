import unittest
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.balanced_cantilever import (
    PAINTED_STEEL,
    BalancedCantilever,
)
from outshine.architecture.transport.bridge_approaches import (
    BridgeApproach,
    BridgeFeeder,
)
from outshine.architecture.transport.bridge_junctions import (
    BridgeJunction,
    _walk_bank_contacts,
    bank_ground_cut,
    bank_walk_openings,
    bridge_junctions,
    deck_bank_contacts,
    graded_patch,
    junction_pavement,
    patch_mesh,
    pave_tram_approaches,
)
from outshine.architecture.transport.bridges import (
    STAIR_SOFFIT_THICKNESS,
    WaterCrossing,
    _guard_water,
    draw_water_crossings,
    guard_segments,
    pier_footprints,
    plan_water_crossings,
)
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.heights import _gradient_matrix, _gradient_weights
from outshine.architecture.transport.rail_hardware import RailRecipe
from outshine.architecture.transport.rail_parameters import TRAM_GRADE_LIMIT
from outshine.architecture.transport.rail_turnouts import TrackLayout, Turnout
from outshine.architecture.transport.road_bridge_networks import fit_road_deck_landings
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_grade_contacts import GRADE_CHANGE_PER_M
from outshine.architecture.transport.road_landing_grades import (
    LandingGrade,
    landing_grade_candidates,
    smooth_landing_shoulders,
)
from outshine.architecture.transport.tram_grades import TRAM_CROSSLEVEL_M
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_DEPTH_M,
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_SPACING_M,
    RAIL_HEAD_WIDTH_M,
)
from outshine.architecture.transport.tram_routes import water_tram_links
from outshine.architecture.transport.viaduct_excavation import pavement_excavation
from outshine.architecture.transport.viaducts import Viaduct, local_viaducts
from outshine.architecture.transport.water_span import (
    DECK_PROFILE_ERROR_M,
    WaterBridgeProfile,
    WaterSpan,
    water_bridge_profiles_by_outline,
)
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import (
    at_grade_routes,
    cut_terrain,
    indexed_surface_elevations,
    partition_ground,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice
from outshine.water.water_surface import WaterBody
from outshine.world.mesh import assemble
from outshine.world.regional import TerrainSeam
from outshine.world.view import support_height
from shapely.affinity import rotate, scale
from shapely.geometry import LineString, MultiLineString, Polygon, box


def stepped_bridge_source():
    water = box(-10, -80, 10, 80)
    walking = {"class": "path", "subclass": "footway", "surface": "paved"}
    bridge = {"brunnel": "bridge", "layer": 1}
    steps = walking | bridge | {"subclass": "steps"}
    outline = Polygon([(-22.06, -2), (21.94, -2), (22.06, 2), (-21.94, 2)])
    source = SimpleNamespace(
        height=lambda xy: np.zeros(len(xy)),
        datum=0,
        lat=0,
        lon=0,
        metres=np.full(2, 111000.0),
        features=[
            ("water", water, {}),
            ("transportation", outline, bridge | {"class": "bridge", "id": 72}),
            (
                "transportation",
                LineString([(-3, 0), (-22, 0)]),
                steps | {"ramp": 1},
            ),
            ("transportation", LineString([(-3, 0), (3, 0)]), walking | bridge),
            ("transportation", LineString([(3, 0), (22, 0)]), steps),
            ("transportation", LineString([(-40, 0), (-22, 0)]), walking),
            ("transportation", LineString([(22, 0), (40, 0)]), walking),
        ],
    )
    return source, water


class TramApproachPavingTest(unittest.TestCase):
    def setUp(self):
        self.axis = shapely.LineString([(0, -20), (0, 20)])
        self.junction = shapely.box(-8, -18, 8, 18)

    def pave(self, gap, *reserved):
        roads = {
            "road": shapely.box(-8, -20, 8, 20).difference(gap),
            "unpaved road": gap,
        }
        pave_tram_approaches(
            roads,
            self.axis.buffer(1.05, cap_style="flat"),
            self.junction,
            [(None, self.axis)],
            reserved,
        )
        return roads

    def test_tram_clearance_leaves_no_room_for_an_isolated_footway(self):
        gap = shapely.box(1, 0, 3, 2)
        roads = self.pave(gap)
        self.assertTrue(roads["road"].covers(gap))
        self.assertTrue(roads["unpaved road"].is_empty)

    def test_keep_platform_and_water_contacts(self):
        gap = shapely.box(1, 0, 3, 2)
        for reserve in (gap, shapely.box(2.8, 1, 4, 2)):
            with self.subTest(reserve=reserve):
                self.assertFalse(self.pave(gap, reserve)["road"].covers(gap.centroid))

    def test_keep_refuge_median_and_unrelated_gaps(self):
        for gap in (
            shapely.box(1, 0, 3.6, 2.5),
            shapely.box(1, -10, 1.6, 10),
            shapely.box(2, 0, 2.5, 1),
            shapely.box(1, 17, 2, 19),
            shapely.box(1, -1, 9, 1),
        ):
            with self.subTest(gap=gap):
                self.assertFalse(self.pave(gap)["road"].covers(gap.centroid))


class BridgeJunctionTest(unittest.TestCase):
    def _east_bridge_exit(self, height, vertices, *branches, walkway=None, island=None):
        road = {"class": "primary"}
        axis = LineString([(-6, 0), (6, 0)])
        ends = [(LineString([(6 * i, 0), (40 * i, 0)]), road) for i in (-1, 1)]
        ends.extend(branches)
        features = [
            ("transportation", axis, road | {"brunnel": "bridge", "layer": 1}),
            *(("transportation", line, tags) for line, tags in ends),
        ]
        span = WaterSpan(np.array([-6, 0]), np.array([1.0, 0.0]), 12, 0, 0)
        deck = WaterCrossing(
            box(-6, -4, 6, 4), span, route_area(axis, 7), 1, outline_id=2
        )
        if walkway is not None:
            deck = replace(deck, footprint=box(-6, -4, 6, 7), pedestrian_paving=walkway)
        domain = box(-24, -18, 24, 18)
        water = box(-6, -22, 6, 22)
        if island is not None:
            water = water.difference(island)

        patches, _ = bridge_junctions(
            features,
            (deck,),
            domain,
            water,
            at_grade_routes(ends, domain),
            vertices,
            height,
            crop=domain.buffer(-5),
        )
        east = next(p.mesh for p in patches if p.footprint.centroid.x > 0)
        return indexed_surface_elevations((east.vertices, east.triangles))

    def test_island_touching_deck_side_cannot_cancel_a_road_landing(self):
        def height(xy):
            return np.full(len(xy), 0.8)

        vertices, _ = lattice(np.arange(-26, 27), np.arange(-20, 21), height)
        sample = self._east_bridge_exit(height, vertices, island=box(3, 4, 5, 6))
        np.testing.assert_allclose(sample([[6, -2], [6, 0], [6, 2]]), 0, atol=1e-6)

    def test_walk_joining_on_deck_still_meets_the_opposite_bank(self):
        def height(xy):
            return np.maximum(xy[:, 1] - 3, 0) / 20

        vertices, _ = lattice(np.arange(-26, 27), np.arange(-20, 21), height)
        path = {"class": "path", "subclass": "footway"}
        sample = self._east_bridge_exit(
            height,
            vertices,
            (LineString([(-4, 4), (-4, 6)]), path),
            (LineString([(-4, 6), (5, 6)]), path | {"brunnel": "bridge"}),
            (LineString([(5, 6), (15, 6)]), path),
            walkway=box(-6, 5, 6, 7),
        )
        np.testing.assert_allclose(sample([[6, 5.6], [6, 6], [6, 6.4]]), 0, atol=1e-6)

    def test_cycleway_crossing_the_road_bank_keeps_a_rideable_grade(self):
        def height(xy):
            return np.where(abs(xy[:, 1]) > 5, 2.0, 0.0)

        vertices, _ = lattice(np.arange(-26, 27), np.arange(-20, 21), height)
        branch = (
            LineString([(12, 0), (12, 12)]),
            {"class": "path", "subclass": "cycleway"},
        )
        sample = self._east_bridge_exit(height, vertices, branch)
        for x in (11.6, 12, 12.4):
            points = np.array([[x, y] for y in np.arange(0, 12.1, 0.25)])
            grades = np.abs(np.diff(sample(points))) / 0.25
            self.assertLessEqual(grades.max(), 0.085 + 1e-6)

    def test_bridge_exit_keeps_the_same_camber_across_shifted_terrain_windows(self):
        def height(xy):
            return 0.04 * np.abs(xy[:, 1])

        for south in (-22.5, -20):
            vertices, _ = lattice(
                np.arange(-26, 27, 2), np.arange(south, 23, 2.5), height
            )
            sample = self._east_bridge_exit(height, vertices)
            points = np.array([[12, 0], [12, 0.5], [12, 1.25]])
            np.testing.assert_allclose(sample(points), height(points), atol=1e-6)

    def test_rounded_bank_cut_leaves_no_terrain_strip_at_the_deck(self):
        deck = box(0, -5, 30, 5)
        for rounding in (-0.5e-6, 0.5e-6):
            bank = box(-10, -4, rounding, 4)
            cut = bank_ground_cut(bank, [deck])
            self.assertTrue(cut.covers(LineString([(-1, 0), (0, 0)])))
            self.assertFalse(cut.intersects(box(0.001, -4, 29, 4)))
            self.assertTrue(cut.covers(bank))

    def test_walk_seam_limits_crossfall_without_moving_bank_or_outer_rim(self):
        vertices, quads = lattice(
            np.arange(17), np.arange(-5, 6), lambda xy: 0.06 * xy[:, 0]
        )
        faces = quads[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3)
        bank = box(0, -5, 16, 5)
        edge = LineString([(0, -5), (0, 5)])
        span = WaterSpan(np.zeros(2), np.array([-1.0, 0.0]), 20, 0, 0)
        seam = LineString([(6.8, -0.3), (9.2, 0.3)])
        direction = np.subtract(*seam.coords) / seam.length
        hit = shapely.intersects(shapely.polygons(vertices[faces, :2]), seam)
        weights = _gradient_weights(vertices[:, :2], faces[hit])
        # A seam across the entire width would contradict the fixed 0.96 m rise.
        impossible = LineString([(0, 0), (16, 0)])
        for edges in ((), (seam,), (seam.reverse(),), (impossible,)):
            fitted = graded_patch(
                Mesh(vertices, faces),
                footprint=bank,
                exterior=LineString([(16, -5), (16, 5)]),
                core=bank,
                bank_edges=[(edge, span)],
                road=bank,
                track=Polygon(),
                carried_track=Polygon(),
                shoulder=10,
                walkways=bank,
                profiles=[],
                walk_edges=edges,
            )
            z = fitted.vertices[:, 2]
            np.testing.assert_allclose(z[vertices[:, 0] == 0], 0, atol=1e-6)
            np.testing.assert_allclose(z[vertices[:, 0] == 16], 0.96, atol=1e-6)
            gradients = np.einsum("fij,fj->fi", weights, z[faces[hit]])
            crossfall = np.max(abs(gradients @ direction))
            if edges and impossible not in edges:
                self.assertLessEqual(crossfall, 0.020001)
            else:
                self.assertGreater(crossfall, 0.05)

    def test_bank_shoulder_preserves_parallel_and_crossing_tram_tracks(self):
        vertices, quads = lattice(
            np.arange(13), np.arange(-6, 7), lambda xy: np.zeros(len(xy))
        )
        faces = quads[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3)
        span = WaterSpan(np.zeros(2), np.array([-1.0, 0.0]), 20, 0.5, 0)
        edge = LineString([(0, -6), (0, 6)])
        road = box(0, -6, 12, 6)
        for line, limit in (
            (LineString([(0, 0), (12, 0)]), TRAM_GRADE_LIMIT),
            (LineString([(2, -6), (2, 6)]), TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M),
        ):
            fitted = graded_patch(
                Mesh(vertices, faces),
                footprint=road,
                exterior=LineString([(12, -6), (12, 6)]),
                core=edge,
                bank_edges=[(edge, span)],
                road=road,
                track=line.buffer(1.5),
                carried_track=Polygon(),
                shoulder=10,
                walkways=Polygon(),
                profiles=[],
                track_lines=[line],
            )
            z = fitted.vertices[:, 2]
            np.testing.assert_allclose(z[vertices[:, 0] == 0], 0.5, atol=1e-6)
            row = vertices[:, 1] == 0
            heights = z[row][np.argsort(vertices[row, 0])]
            self.assertLessEqual(np.max(abs(np.diff(heights)[1:3])), limit + 1e-6)

    def test_tram_bank_rounds_a_sag_even_when_both_slopes_are_drivable(self):
        vertices, quads = lattice(
            np.arange(21), np.arange(-4, 5), lambda xy: 0.05 * abs(xy[:, 0] - 10)
        )
        faces = quads[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3)
        bank = box(0, -4, 20, 4)
        edge = LineString([(0, -4), (0, 4)])
        span = WaterSpan(np.zeros(2), np.array([-1.0, 0.0]), 20, 0.5, 0)
        line = LineString([(0, 0), (20, 0)])
        bed = line.buffer(1.5)
        fitted = graded_patch(
            Mesh(vertices, faces),
            footprint=bank,
            exterior=LineString([(20, -4), (20, 4)]),
            core=bank,
            bank_edges=[(edge, span)],
            road=bank,
            track=bed,
            carried_track=bed,
            shoulder=10,
            walkways=Polygon(),
            profiles=[],
            track_lines=[line],
        )
        sample = indexed_surface_elevations((fitted.vertices, fitted.triangles))
        for side in (-1, 1):
            z = sample([[x, side * RAIL_HEAD_SPACING_M / 2] for x in range(21)])
            np.testing.assert_allclose(z[[0, -1]], 0.5, atol=1e-6)
            self.assertLessEqual(max(abs(np.diff(z, n=2))), GRADE_CHANGE_PER_M + 1e-6)

    def test_extending_the_crop_past_a_rise_preserves_a_flat_bridge_exit(self):
        span = WaterSpan(np.zeros(2), np.array([-1.0, 0.0]), 20, 0, 0)
        edge = LineString([(0, -3), (0, 3)])
        empty = Polygon()
        for length in (12, 24):
            vertices, quads = lattice(
                np.arange(length + 1),
                np.arange(-3, 4),
                lambda xy: np.where(xy[:, 0] > 18, 2.0, 0.0),
            )
            triangles = quads[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3)
            road = box(0, -3, length, 3)
            fitted = graded_patch(
                Mesh(vertices, triangles),
                footprint=road,
                exterior=empty,
                core=road,
                bank_edges=[(edge, span)],
                road=road,
                track=empty,
                carried_track=empty,
                shoulder=20,
                walkways=empty,
                profiles=[],
            )
            np.testing.assert_allclose(
                fitted.vertices[vertices[:, 0] <= 6, 2], 0, atol=1e-5
            )

    def test_subresolution_patch_rejects_crossing_without_sampling_terrain(self):
        from outshine.architecture.transport.pavement_junction_fit import (
            _crossing_lattice,
        )

        remnant = box(0.2, 0.2, 0.2000001, 0.2000001)
        self.assertGreater(remnant.area, 0)
        mesh = patch_mesh(remnant, self.fail, np.zeros(2), 1.0)
        self.assertEqual(mesh.vertices.shape, (0, 3))
        self.assertEqual(mesh.triangles.shape, (0, 3))
        self.assertTrue(np.issubdtype(mesh.triangles.dtype, np.integer))
        local = {"road": (np.eye(3), np.array([[0, 1, 2]]), None)}
        self.assertIsNone(_crossing_lattice(remnant, local, (), 1.0))

    def test_patch_snapping_keeps_sorted_vertices_and_drops_collapsed_corners(self):
        xy = np.array([[2., 1.], [-1., 0.], [0., 1.], [2.0000001, 1.], [-3., 2.]])
        faces = np.array([[0, 2, 1], [3, 0, 4], [1, 2, 3]])
        with patch(
            "outshine.architecture.transport.bridge_junctions.partition_ground",
            return_value=[("head", xy, faces)],
        ):
            mesh = patch_mesh(box(-3, 0, 3, 3), lambda p: p[:, 0], np.zeros(2), 1.)
        np.testing.assert_array_equal(mesh.vertices, [[-1, 0, -1], [0, 1, 0], [2, 1, 2]])
        np.testing.assert_array_equal(mesh.triangles, [[2, 1, 0], [0, 1, 2]])

    def test_diagonal_patch_preserves_the_dense_mesh_with_fewer_ground_samples(self):
        centre = LineString([(0, 0), (170, 159)])
        footprint = centre.buffer(5, cap_style="flat").difference(box(71, 66, 72, 67))
        breaks = (centre, LineString([(0, 0.2), (220, 88.2)]))
        references = []

        def height(xy):
            references.append(len(xy))
            return 0.01 * xy[:, 0] + 0.025 * np.maximum(
                0.0, xy[:, 1] - 0.4 * xy[:, 0] - 0.2
            )

        def rectangular_lattice(east, north, _footprint, elevation):
            vertices, quads = lattice(east, north, elevation)
            return vertices, quads, None

        args = (footprint, height, [0.75, -1.25], 4.0)
        with patch(
            "outshine.architecture.transport.bridge_junctions.partition_ground",
            wraps=partition_ground,
        ) as partitions:
            with patch(
                "outshine.architecture.transport.bridge_junctions.corridor_lattice",
                side_effect=rectangular_lattice,
            ):
                full = patch_mesh(*args, breaks=breaks)
            selected = patch_mesh(*args, breaks=breaks)
        rectangular, corridor = (call.args[1] for call in partitions.call_args_list)
        self.assertLess(len(corridor), len(rectangular) / 4)
        self.assertEqual(references, [len(full.vertices), len(selected.vertices)])
        np.testing.assert_array_equal(full.vertices, selected.vertices)
        np.testing.assert_array_equal(full.triangles, selected.triangles)

    def test_layered_walk_area_joins_the_fitted_bank_at_its_ground_exit(self):
        outline = box(-10, -6, 10, 6)
        span = WaterSpan(np.array([-10.0, 0.0]), np.array([1.0, 0.0]), 20, 2.0, 0.0)
        deck_walks = shapely.union_all([box(-10, 2, 10, 4), box(-10, -6, 10, -2)])
        crossing = WaterCrossing(
            outline, span, box(-10, -2, 10, 2), 1, pedestrian_paving=deck_walks
        )
        bank = BridgeJunction(box(10, -8, 22, 8), None)
        independent_bank = BridgeJunction(box(23, -8, 30, 8), None)
        joined = box(9, 2, 27, 6)
        detached = box(9, -6, 27, -2)
        ground_link = LineString([(17, 4), (25, 4)])
        walking = {"class": "path", "subclass": "footway"}
        layered = walking | {"layer": 1}
        carriageway = box(12, 0, 13, 8)
        roads = {
            "road": carriageway,
            "unpaved road": Polygon(),
            "sidewalk": Polygon(),
        }

        carried, (fitted,) = junction_pavement(
            [(joined, layered), (detached, layered), (ground_link, walking)],
            (crossing,),
            (bank, independent_bank),
            (span,),
            roads,
        )
        self.assertEqual(set(carried), {id(joined)})
        grounded = joined.intersection(bank.footprint)
        self.assertTrue(
            carried[id(joined)].equals(grounded.union(joined.intersection(outline)))
        )
        self.assertTrue(roads["sidewalk"].equals(grounded.difference(carriageway)))
        self.assertIs(fitted.span, span)
        (material, deck_walk) = fitted.walk_surfaces[0]
        self.assertEqual(material, "sidewalk")
        self.assertTrue(deck_walk.equals(box(9, 4, 10, 6)))

    def test_landing_shoulders_round_the_cut_with_road_and_terrain_edges_fixed(self):
        def ground(xy):
            return 0.08 * xy[:, 0]

        def cut(xy):
            return ground(xy) + np.maximum(
                0, 0.9 - 0.45 * np.maximum(abs(xy[:, 1]) - 2, 0)
            )

        vertices, quads = lattice(np.arange(-12, 13), np.arange(-12, 13), cut)
        faces = terrain_triangles(quads)
        xy = vertices[:, :2]
        edges = np.flatnonzero((abs(xy) == 12).any(axis=1))
        gradients = _gradient_matrix(faces, _gradient_weights(xy, faces), len(xy))[
            :, : len(xy)
        ]
        grade = LandingGrade(
            gradients, np.full(2 * len(faces), 0.55), edges, np.ones(len(xy))
        )
        original = Mesh(vertices, faces)
        fitted = smooth_landing_shoulders(
            original, ground, grade, [box(-12, -2, 12, 2)]
        )
        fixed = (abs(xy[:, 1]) <= 2) | (abs(xy) == 12).any(axis=1)
        np.testing.assert_array_equal(original.vertices[fixed], fitted.vertices[fixed])
        self.assertLessEqual(
            np.max(abs(gradients @ fitted.vertices[:, 2])), 0.55 + 1e-7
        )
        across = (xy[:, 0] == 0) & (xy[:, 1] >= 2)
        before, after = (m.vertices[across, 2] for m in (original, fitted))
        self.assertLess(
            np.linalg.norm(np.diff(after, n=2)),
            0.8 * np.linalg.norm(np.diff(before, n=2)),
        )

    def test_one_way_merge_grades_the_pavement_across_its_connected_arms(self):
        highway = {"class": "motorway", "oneway": 1, "surface": "paved"}
        ramp = highway | {"class": "minor"}
        receiving = LineString([(0, 0), (20, 0)])
        roads = [
            (receiving, highway),
            (LineString([(20, 0), (57, 0)]), highway),
            (LineString([(8, 12), (35, 6), (57, 0)]), ramp),
            (LineString([(57, 0), (110, 0)]), highway),
        ]
        source = SimpleNamespace(height=lambda xy: 0.23 * xy[:, 1])
        vertices, quads = lattice(
            np.arange(-40, 146, 2), np.arange(-40, 46, 2), source.height
        )
        ground = BridgeGround(source, vertices, quads)
        link = SimpleNamespace(
            ground_axis=receiving,
            ground_width=7.5,
            tags=highway,
            footprint=box(-5, -3.75, 0, 3.75),
        )
        _, patch, _ = next(
            landing_grade_candidates((link,), roads, lambda _: ground, ())
        )
        fitted = BridgeGround(source, vertices, quads, patch)
        across = np.linspace(-3.5, 3.5, 29)
        for station in (38.0, 49.0, 57.0, 67.0):
            sites = np.c_[np.full(len(across), station), across]
            crossfall = np.abs(np.diff(fitted.height(sites)) / np.diff(across))
            self.assertLessEqual(crossfall.max(), 0.045 + 1e-6)
        adjacent = np.array([[57.0, 32.0], [70.0, 32.0]])
        np.testing.assert_array_equal(fitted.height(adjacent), ground.height(adjacent))

    def test_cut_removes_terrain_across_a_sloped_triangle_boundary(self):
        vertices, _ = lattice([-2, 2], [-2, 2], lambda xy: 2 * xy[:, 0] + xy[:, 1])
        faces = np.array([[0, 1, 3], [0, 3, 2]])
        area = box(-1, -0.5, 1, 0.5)
        points, triangles = cut_terrain(vertices, faces, area)
        self.assertAlmostEqual(
            shapely.area(shapely.polygons(points[triangles, :2])).sum(), 14
        )
        height = indexed_surface_elevations((points, triangles))
        self.assertEqual(height([[0, 0]])[0], -np.inf)
        np.testing.assert_allclose(height([[-1.5, 0], [0, 1.5]]), [-3, 1.5])

    def test_distant_excavations_keep_mesh_order_and_closed_edge_contacts(self):
        from outshine.terrain import ground_surface

        axis = np.arange(81.)
        vertices, quads = lattice(axis, axis, lambda xy: xy[:, 0] - .25 * xy[:, 1])
        faces = terrain_triangles(quads)[::-1]
        cuts = shapely.MultiPolygon([
            box(1, 1, 3, 3), box(39.2, 40.1, 39.3, 40.15), box(77, 78, 79, 79),
        ])
        with patch.object(ground_surface, "face_window_filter", return_value=lambda v, f: np.ones(len(f), bool)):
            expected = cut_terrain(vertices, faces, cuts)
        with patch.object(ground_surface, "face_polygons", wraps=ground_surface.face_polygons) as polygons:
            actual = cut_terrain(vertices, faces, cuts)
        self.assertLess(len(polygons.call_args.args[0]), len(faces) // 10)
        for a, b in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(a, b)

    def test_bank_contact_exposes_the_exact_pavement_surface(self):
        pavement, _ = lattice([-2, 2], [-1, 1], lambda xy: np.zeros(len(xy)))
        terrain, _ = lattice([-2, 2], [-1, 1], lambda xy: 0.003 * xy[:, 0])
        road = Mesh(pavement, np.array([[0, 1, 3], [0, 3, 2]]))
        ground = np.array([[0, 1, 2], [1, 3, 2]])
        contact = box(-1, -1, 1, 1)
        cut = pavement_excavation(road, terrain, ground, contact)
        self.assertTrue(cut.equals(box(0, -1, 1, 1)))
        touching = pavement_excavation(
            road, terrain, ground, contact, contact_margin_m=0.002
        )
        self.assertAlmostEqual(touching.area, 10 / 3, places=6)
        self.assertTrue(touching.covers(box(-0.5, -1, 0, 1)))
        self.assertTrue(touching.disjoint(box(-1, -1, -0.75, 1)))
        mixed = shapely.GeometryCollection([contact, LineString([(1.5, -1), (1.5, 1)])])
        self.assertTrue(pavement_excavation(road, terrain, ground, mixed).equals(cut))

    def test_deck_link_seats_both_ends_and_preserves_crossing_rail_clearance(self):
        parent = LineString([(-50, 0), (0, 0)])
        link = LineString([(0, 0), (150, 0)])
        ground_axis = LineString([(150, 0), (175, 0)])
        highway = {"class": "motorway", "surface": "paved", "oneway": 1}
        bridge = highway | {"brunnel": "bridge"}
        area = box(-50, -5, 0, 5)
        deck_height = 10.0
        deck = Viaduct(
            area,
            box(-50, -3.75, 0, 3.75),
            3,
            frozenset({id(parent)}),
            Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            50.0,
            deck_height,
            0.0,
            stack_spacing=6.0,
            prescribed_profile=True,
        )
        source = SimpleNamespace(
            features=[
                ("transportation", parent, bridge | {"layer": 3}),
                ("transportation", link, bridge | {"layer": 4}),
            ],
            road_bridge_context=({}, [(ground_axis, highway)]),
            height=lambda xy: np.full(len(xy), 2.0),
        )
        points, quads = lattice(
            np.arange(-55, 180, 5), np.arange(-20, 25, 5), source.height
        )
        ground = BridgeGround(source, points, quads)
        crossing = SimpleNamespace(
            bore=SimpleNamespace(
                footprint=box(49, -12, 51, 12),
                points=np.array(
                    [[[49, -12, 1], [51, -12, 1]], [[49, 12, 1], [51, 12, 1]]]
                ),
                faces=np.array([[0, 1, 2], [1, 3, 2]]),
                clearance=4.7,
            )
        )
        args = ((deck,), lambda _: ground, ground.extent, (area,), (), (crossing,))
        (fitted,), paint_contacts, revised_ground = fit_road_deck_landings(
            source, *args
        )
        self.assertIsNone(revised_ground)
        xx = np.linspace(0.01, 149.99, 501)
        heights = fitted.height(np.c_[xx, np.zeros_like(xx)])
        self.assertTrue(np.isfinite(heights).all())
        self.assertLessEqual(np.max(abs(np.diff(heights) / np.diff(xx))), 0.07 + 1e-6)
        np.testing.assert_allclose(
            fitted.height(np.array([[0, 0], [150, 0]])), [deck_height, 2]
        )
        join = np.linspace(-2, 2, 161)[:, None] + [-2, 0, 2]
        for lateral in np.linspace(-3.375, 3.375, 21):
            xy = np.c_[join.ravel(), np.full(join.size, lateral)]
            height = np.where(
                join.ravel() < 0, deck.height(xy), fitted.height(xy)
            ).reshape(join.shape)
            self.assertLessEqual(
                np.max(abs(np.diff(height, n=2, axis=1))) / 4, 0.006001
            )
        self.assertGreaterEqual(
            fitted.height(np.array([[50, 0]]))[0] - SLAB_DEPTH - 1, 4.7
        )
        self.assertTrue(fitted.pier_exclusions.intersects(crossing.bore.footprint))
        self.assertFalse(paint_contacts[id(deck)].is_empty)
        self.assertTrue(fitted.lane_dividers.covers(shapely.Point(149.5, 0)))
        self.assertTrue(fitted.ground_paint.covers(shapely.Point(150.5, 0)))
        self.assertFalse(fitted.ground_paint.covers(shapely.Point(152, 0)))
        source.road_bridge_context[1][0] = (
            ground_axis,
            highway | {"lane_markings": "no"},
        )
        (unmarked,), _, _ = fit_road_deck_landings(source, *args)
        self.assertTrue(unmarked.ground_paint.is_empty)
        self.assertTrue(unmarked.lane_dividers.equals(fitted.lane_dividers))
        source.road_bridge_context[1][0] = ground_axis, highway

        neighbour = LineString([(145, 16), (175, 16)])
        source.road_bridge_context[1].append((neighbour, {"class": "minor"}))

        def hillside(xy):
            x = xy[:, 0]
            return (
                2
                - 0.025 * np.clip(x - 150, 0, 19)
                + 1.5 * np.maximum(1 - abs(x - 168) / 6, 0)
            )

        hills, faces = lattice(
            np.arange(-56, 200, 2),
            np.arange(-24, 26, 2),
            hillside,
        )
        original_ground = BridgeGround(source, hills, faces)
        (fitted,), _, revised_ground = fit_road_deck_landings(
            source,
            (deck,),
            lambda _: original_ground,
            ground.extent,
            (area,),
            (),
            (crossing,),
        )
        self.assertIsNotNone(revised_ground)
        self.assertIsNotNone(revised_ground.patch)
        stations = np.arange(150.0, 171.0)
        drive = np.c_[stations, stations * 0]
        self.assertGreater(np.max(abs(np.diff(original_ground.height(drive)))), 0.07)
        for offset in (-3.5, 0, 3.5):
            self.assertLessEqual(
                np.max(abs(np.diff(revised_ground.height(drive + [0, offset])))),
                0.07 + 1e-6,
            )
        self.assertAlmostEqual(
            fitted.height(drive[:1])[0], revised_ground.height(drive[:1])[0]
        )
        cross = 150 + np.linspace(-2, 2, 161)[:, None] + [-2, 0, 2]
        for lateral in np.linspace(-3.375, 3.375, 5):
            positions = np.c_[cross.ravel(), np.full(cross.size, lateral)]
            elevations = np.where(
                cross.ravel() < 150,
                fitted.height(positions),
                revised_ground.height(positions),
            ).reshape(cross.shape)
            grade_change = np.abs(np.diff(elevations, n=2, axis=1)) / 4
            self.assertLessEqual(grade_change.max(), 0.006 + 1e-6)
        side = drive + [0, 16]
        np.testing.assert_array_equal(
            revised_ground.height(side), original_ground.height(side)
        )

        source.features[-1] = (
            "transportation",
            link,
            bridge | {"layer": 4, "oneway": -1},
        )
        self.assertEqual(fit_road_deck_landings(source, *args), ((), {}, None))

    def test_fragmented_carriageway_sets_the_water_span_and_joins_its_pavement(self):
        water = box(-43, -40, 43, 40).union(box(43, 3, 88, 40))
        outline = box(-50, -8, 50, 8)
        bridge = {"brunnel": "bridge", "layer": 1}
        road = {"class": "trunk", "oneway": 1, "surface": "paved"}
        routes = [
            LineString([(-50, 0), (-12, 0)]),
            LineString([(-12, 0), (15, 0)]),
            LineString([(15, 0), (50, 0)]),
        ]
        source = SimpleNamespace(
            height=lambda xy: 5 + xy[:, 0] * 0.01,
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", outline, bridge | {"class": "bridge", "id": 72}),
                *(("transportation", line, bridge | road) for line in routes),
                ("transportation", LineString([(-86, 0), (-50, 0)]), road),
                ("transportation", LineString([(50, 0), (86, 0)]), road),
                (
                    "transportation",
                    LineString([(27, -24), (27, 24)]),
                    {"class": "minor"},
                ),
                (
                    "transportation",
                    LineString([(-34, -4), (34, 5)]),
                    bridge | {"class": "path", "subclass": "footway"},
                ),
            ],
        )
        extent = box(-90, -90, 90, 90)
        self.assertEqual(local_viaducts(source.features, extent, source.height), [])
        (span,) = plan_water_crossings(source.features, extent, water, source.height)
        world = assemble(
            source, 90, crossings=(span,), water_plan=(WaterBody(water, 0),)
        )
        pavement = indexed_surface_elevations(world["road"])
        stations = np.linspace(-49.9, 49.9, 1000)
        for side in (-3.4, 0, 3.4):
            xy = np.stack((stations, np.full(len(stations), side)), axis=1)
            heights = pavement(xy)
            self.assertTrue(np.isfinite(heights).all())
            np.testing.assert_allclose(heights, source.height(xy), atol=0.001)

    def test_wet_piers_clear_the_flow_axis_without_overextending_a_bay(self):
        river = box(-23, -40, 23, 40)
        channel = LineString([(0, -40), (0, 40)])
        bridge = {"brunnel": "bridge", "layer": 1}
        extent = box(-80, -80, 80, 80)

        def height(xy):
            return 5 + xy[:, 0] * 0.01

        def plan(length, river, **tags):
            end = length / 2
            features = [
                ("water", river, {"class": "river"}),
                ("waterway", channel, {"class": "river"} | tags),
                ("transportation", box(-end, -4, end, 4), bridge | {"class": "bridge"}),
                (
                    "transportation",
                    LineString([(-end, 0), (end, 0)]),
                    bridge | {"class": "minor"},
                ),
            ]
            (crossing,) = plan_water_crossings(features, extent, river, height)
            return crossing

        for length, count in ((54, 1), (66, 1), (70, 2)):
            with self.subTest(length=length):
                crossing = plan(length, river)
                piers = list(pier_footprints(crossing))
                self.assertEqual(len(piers), count)
                self.assertLessEqual(
                    np.diff([0, *crossing.pier_stations, length]).max(), 35
                )
                for _, pier in piers:
                    self.assertTrue(river.covers(pier))
                    self.assertTrue(crossing.footprint.covers(pier))
                    self.assertTrue(channel.disjoint(pier))

                meshes = MeshBuffers()
                draw_water_crossings(
                    meshes,
                    [crossing],
                    river,
                    height,
                    footing_height=lambda xy: np.full(len(xy), -2.0),
                )
                v, t = map(np.asarray, meshes["bridge deck"])
                faces = v[t]
                floor = faces[faces[:, :, 2].max(axis=1) < -4]
                footprint = shapely.union_all(shapely.polygons(floor[:, :, :2]))
                self.assertTrue(
                    footprint.equals(shapely.union_all([pier for _, pier in piers]))
                )
                self.assertLessEqual(floor[:, :, 2].max(), -5 + 1e-7)

        # No wet alternative or a buried channel must not erase a bearing.
        for crossing in (
            plan(54, box(-3, -40, 3, 40)),
            plan(54, river, brunnel="tunnel"),
        ):
            ((xy, _),) = pier_footprints(crossing)
            np.testing.assert_allclose(xy, [0, 0])

    def test_elevated_span_keeps_its_mapped_navigation_opening(self):
        river = box(-83, -75, 83, 75)
        outline = box(-96, -4, 96, 4)
        bridge = {"brunnel": "bridge", "layer": 2}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", river, {}),
                ("waterway", LineString([(0, -75), (0, 75)]), {"id": 82}),
                ("transportation", outline, bridge | {"class": "bridge", "id": 72}),
                (
                    "transportation",
                    LineString([(-96, 0), (96, 0)]),
                    bridge | {"class": "primary"},
                ),
            ],
            water_bridge_profiles=water_bridge_profiles_by_outline(
                [
                    {
                        "osm_way": {"id": 7, "tags": {"man_made": "bridge"}},
                        "navigation": {
                            "waterway_id": 8,
                            "width_m": 16,
                            "headroom_m": 12,
                        },
                        "references": ["fixture"],
                    }
                ]
            ),
        )
        model = assemble(source, 110, water_plan=[WaterBody(river, 0.5)])
        vertices, faces = map(np.asarray, model["bridge deck"])
        vertices[:, 2] *= -1
        bottom = indexed_surface_elevations((vertices, faces))
        points = np.stack(
            np.meshgrid(np.linspace(-7.9, 7.9, 31), np.linspace(-3.9, 3.9, 17)), axis=-1
        ).reshape(-1, 2)
        water = indexed_surface_elevations(model["water"])(points)
        clearance = -bottom(points) - water
        self.assertTrue(np.isfinite(clearance).all())
        self.assertGreaterEqual(clearance.min(), 12.0 - 2e-6)
        self.assertLessEqual(clearance.max(), 12.0 + DECK_PROFILE_ERROR_M)

    def test_curved_deck_guards_join_at_corners_and_leave_bank_access_open(self):
        axis = LineString([(-20, 0), (5, 0), (-5, 14), (20, 14)])
        outline = shapely.orient_polygons(
            axis.buffer(2.0, cap_style="flat", join_style="mitre"),
            exterior_cw=True,
        )
        entries = MultiLineString([[(-20, -2), (-20, 2)], [(20, 12), (20, 16)]])
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 4, 0.02)
        deck = WaterCrossing(
            outline, span, Polygon(), 1, bank_contact=entries, axis=axis
        )
        meshes = MeshBuffers()
        draw_water_crossings(
            meshes, (deck,), box(-19, -20, 19, 30), lambda xy: np.zeros(len(xy))
        )
        vertices, faces = map(np.asarray, meshes["bridge metal"])
        steel = vertices[faces]
        top = np.isclose(steel[:, :, 2] - span.height(steel[:, :, :2]), 1.05)
        caps = shapely.polygons(steel[top.all(axis=1), :, :2])
        guards = shapely.union_all(caps[shapely.area(caps) > 1e-8], grid_size=1e-6)
        corridor = axis.buffer(1.8 / 2, cap_style="flat", join_style="mitre")
        self.assertTrue(guards.disjoint(corridor))
        sides = shapely.get_parts(guards)
        self.assertEqual(len(sides), 2)
        for side in sides:
            self.assertLess(side.bounds[0], -19.9)
            self.assertGreater(side.bounds[2], 19.9)

    def test_canal_profile_preserves_clearance_at_the_low_edge_of_a_sloping_deck(self):
        water = box(-14, -72, 14, 72)
        outline = box(-19, -4, 19, 4)
        road = {"class": "minor"}
        bridge = {"brunnel": "bridge", "layer": 1}
        profiles = water_bridge_profiles_by_outline(
            [
                {
                    "osm_way": {"id": 7, "tags": {"man_made": "bridge"}},
                    "navigation": {"waterway_id": 8, "width_m": 10, "headroom_m": 2.4},
                    "references": ["fixture"],
                }
            ]
        )
        source = SimpleNamespace(
            height=lambda xy: 3.3 + xy[:, 0] * 0.04,
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            water_bridge_profiles=profiles,
            features=[
                ("water", water, {}),
                ("waterway", LineString([(0, -24), (0, 24)]), {"id": 82}),
                ("transportation", outline, bridge | {"class": "bridge", "id": 72}),
                ("transportation", LineString([(-19, 0), (19, 0)]), road | bridge),
                ("transportation", LineString([(-65, 0), (-19, 0)]), road),
                ("transportation", LineString([(19, 0), (65, 0)]), road),
            ],
        )
        model = assemble(source, 70, water_plan=[WaterBody(water, 0.3)])
        floor = indexed_surface_elevations(model["water"])
        deck = indexed_surface_elevations(model["bridge deck"])
        xy = np.array([[-5, -3.5], [-5, 3.5], [0, 0], [5, 0]])
        headroom = deck(xy, ceiling=3.45 + xy[:, 0] * 0.04) - floor(xy)
        self.assertTrue(np.isfinite(headroom).all())
        self.assertGreaterEqual(headroom.min(), 2.4 - 1e-7)
        self.assertLess(headroom.min(), 2.401)
        self.assertGreater(headroom[2], 2.4)

    def test_side_truss_and_guards_keep_the_sloped_deck_clear_to_its_edges(self):
        outline = box(-21, -6, 21, 6)
        span = WaterSpan(np.array([-21, 0]), np.array([1, 0]), 42, 4, 0.04)
        water = box(-16, -30, 16, 30)
        deck = WaterCrossing(outline, span, box(-21, -2.75, 21, 2.75), 1)
        meshes = MeshBuffers()
        records = []
        draw_water_crossings(
            meshes, (deck,), water, lambda xy: np.zeros(len(xy)), deck_faces=records
        )
        (record,) = records
        self.assertEqual(record.layer, deck.layer)
        self.assertTrue(record.footprint.equals(outline))
        self.assertIn("road", record.faces)
        self.assertNotIn("bridge deck", record.faces)
        points, faces = map(np.asarray, meshes["bridge metal"])
        steel = points[faces]
        above = steel[:, :, 2] - span.height(steel[:, :, :2]) > 1e-7
        exposed = steel[above.any(axis=1)]
        self.assertGreater(exposed[:, :, 2].max(), 7.0)
        self.assertTrue(
            np.all(
                (exposed[:, :, 1].max(axis=1) <= -6 + 1e-7)
                | (exposed[:, :, 1].min(axis=1) >= 6 - 1e-7)
            )
        )
        beams = steel[
            (steel[:, :, 1].min(axis=1) < -6) & (steel[:, :, 1].max(axis=1) > 6)
        ]
        self.assertGreater(len(beams), 0)
        depth = span.height(beams[:, :, :2]) - beams[:, :, 2]
        self.assertTrue(np.all((depth > 0) & (depth < deck.thickness)))
        for side in (-6, 6):
            mounts = exposed[(abs(exposed[:, :, 1] - side) < 1e-7).any(axis=1)]
            self.assertGreater(len(mounts), 0)

    def test_deck_widening_keeps_its_waterfront_edge_guarded(self):
        outline = box(-21, -6, 21, 6)
        span = WaterSpan(np.array([-21, 0]), np.array([1, 0]), 42, 4, 0)
        water = box(-19, -30, 19, 30)
        deck = WaterCrossing(outline, span, shapely.Polygon(), 1)
        walk = {"class": "path", "subclass": "footway"}
        transport = [
            ("transportation", LineString([(a, 5.6), (b, 5.6)]), walk | status)
            for a, b, status in (
                (-30, -21, {}),
                (-21, 21, {"brunnel": "bridge", "layer": 1}),
                (21, 30, {}),
            )
        ]
        [widened] = deck_bank_contacts(transport, [deck], water)
        self.assertTrue(widened.footprint.covers(shapely.Point(0, 6.5)))
        meshes = MeshBuffers()
        draw_water_crossings(meshes, (widened,), water, lambda xy: np.zeros(len(xy)))
        points, faces = map(np.asarray, meshes["bridge metal"])
        guard = indexed_surface_elevations((points, faces))
        self.assertAlmostEqual(guard([[0, 6.515]])[0], 5.05)

    def test_bank_extension_requires_wet_and_dry_area_beyond_snap_uncertainty(self):
        outline = box(-10, -2, 10, 2)
        span = WaterSpan(np.array([-10, 0]), np.array([1, 0]), 20, 4, 0)
        crossing = WaterCrossing(outline, span, Polygon(), 1)
        walk = {"class": "path", "subclass": "footway"}
        transport = [
            ("transportation", LineString([(a, 0), (b, 0)]), walk | status)
            for a, b, status in (
                (-25, -10, {}),
                (-10, 10, {"brunnel": "bridge", "layer": 1}),
                (10, 25, {}),
            )
        ]

        [dry] = deck_bank_contacts(transport, (crossing,), box(-8, -6, 10 + 0.2e-6, 6))
        self.assertIs(dry, crossing)
        [wet] = deck_bank_contacts(transport, (crossing,), box(-8, -6, 10.25, 6))
        self.assertTrue(wet.footprint.covers(shapely.Point(10.5, 0)))
        edge = wet.footprint.bounds[2]
        [covered] = deck_bank_contacts(
            transport, (crossing,), box(-8, -6, edge - 0.2e-6, 6)
        )
        self.assertIs(covered, crossing)

    def test_cantilever_keeps_circulation_clear_of_the_steel_and_piers(self):
        deck = box(-150, -9, 150, 9)
        river = box(-125, -100, 125, 100)
        tags = {"brunnel": "bridge", "layer": 1}
        features = [
            ("transportation", deck, tags | {"class": "bridge", "id": 72}),
            (
                "transportation",
                LineString([(-150, 0), (150, 0)]),
                tags | {"class": "primary"},
            ),
        ]
        design = BalancedCantilever(
            main_span_m=210,
            suspended_span_m=80,
            tower_height_m=50,
            tower_top_spacing_m=13,
            carriageway_m=12,
            footway_m=3,
            headroom_m=5.8,
            foundation_length_m=16,
            foundation_width_m=30,
            hanger_pairs=19,
        )
        height = lambda xy: np.full(len(xy), 9.0)
        domain = box(-180, -110, 180, 110)
        profiles = {72: WaterBridgeProfile(0.025, 500, design)}
        [crossing] = plan_water_crossings(
            features, domain, river, height, profiles=profiles
        )
        self.assertEqual(crossing.cantilever, design)
        for x in (-149, -105, 0, 105, 149):
            probe = LineString([(x, -20), (x, 20)])
            self.assertAlmostEqual(probe.intersection(crossing.pavement).length, 12)
            walks = shapely.get_parts(probe.intersection(crossing.pedestrian_paving))
            np.testing.assert_allclose(shapely.length(walks), [3, 3])

        mesh = MeshBuffers()
        draw_water_crossings(mesh, (crossing,), domain, lambda xy: height(xy) - 8)
        vertices, faces = map(np.asarray, mesh["bridge metal"])
        relief = vertices[:, 2] - crossing.span.height(vertices[:, :2])
        low = (relief[faces].min(axis=1) < 5.8) & (relief[faces].max(axis=1) > 0)
        across = vertices[faces, 1][low]
        self.assertFalse(((across.min(axis=1) < 6) & (across.max(axis=1) > -6)).any())
        inner = design.footway_inset
        for left, right in ((inner, inner + 3), (-inner - 3, -inner)):
            near = vertices[faces, 1][
                (relief[faces].min(axis=1) < 2.1) & (relief[faces].max(axis=1) > 0)
            ]
            self.assertFalse(
                ((near.min(axis=1) < right) & (near.max(axis=1) > left)).any()
            )
        vertices, faces = map(np.asarray, mesh["bridge deck"])
        depth = vertices[:, 2] - crossing.span.height(vertices[:, :2])
        piers = vertices[
            faces[np.min(depth[faces], axis=1) < -crossing.thickness - 0.05]
        ]
        self.assertTrue(len(piers))
        self.assertGreaterEqual(np.min(abs(piers[:, :, 0])), 97)

        obstruction = ("building", box(-4, 9.2, 4, 12), {})
        [blocked] = plan_water_crossings(
            [*features, obstruction], domain, river, height, profiles=profiles
        )
        self.assertIsNone(blocked.cantilever)
        self.assertTrue(blocked.footprint.equals(deck))

    def test_mapped_cantilever_preserves_roads_and_paths_on_both_levels(self):
        domain = box(-180, -110, 180, 110)
        river = box(-80, -100, 80, 100)
        deck = box(-150, -14, 150, 14)
        bridge = {"brunnel": "bridge", "layer": 1}
        walking = {"class": "path", "subclass": "footway", "surface": "paved"}
        features = [
            ("transportation", deck, bridge | {"class": "bridge", "id": 72}),
            ("transportation", LineString([(-125, 0), (-88, 0)]), walking),
            (
                "transportation",
                LineString([(-150, 0), (150, 0)]),
                bridge | {"class": "primary"},
            ),
            *(
                (
                    "transportation",
                    LineString([(-150, y), (150, y)]),
                    bridge | walking | {"subclass": "cycleway"},
                )
                for y in (-11.5, 11.5)
            ),
        ]
        height = lambda xy: 12 + 0.03 * np.asarray(xy)[:, 0]
        design = BalancedCantilever(210, 80, 44, 16, 16, 3, 5.5, 4, 20, 24, True)
        profiles = water_bridge_profiles_by_outline(
            [
                {
                    "osm_way": {"id": 7, "tags": {"man_made": "bridge"}},
                    "deck_grade": 0.0,
                    "approach_grade": 0.04,
                    "vertical_radius_m": 600.0,
                    "balanced_cantilever": asdict(design),
                    "references": ["fixture"],
                }
            ]
        )
        [baseline] = plan_water_crossings(features, domain, river, height)
        [crossing] = plan_water_crossings(
            features, domain, river, height, profiles=profiles
        )
        self.assertEqual(crossing.cantilever, design)
        self.assertTrue(crossing.footprint.equals(deck))
        self.assertTrue(crossing.pavement.equals(baseline.pavement))
        self.assertTrue(crossing.pedestrian_paving.equals(baseline.pedestrian_paving))
        self.assertEqual(len(shapely.get_parts(crossing.pedestrian_paving)), 2)
        probes = crossing.span.origin + np.outer([0, 150, 300], crossing.span.direction)
        levels = crossing.span.height(probes)
        self.assertAlmostEqual(levels[0], levels[-1])
        self.assertGreater(levels[1], levels[0])
        np.testing.assert_allclose(crossing.span.grade_at(probes), [0.04, 0, -0.04])
        mesh = MeshBuffers()
        draw_water_crossings(mesh, (crossing,), river, height)
        vertices, faces = map(np.asarray, mesh[PAINTED_STEEL])
        relief = vertices[:, 2] - crossing.span.height(vertices[:, :2])
        obstruction = (relief[faces].min(axis=1) < 5.5) & (
            relief[faces].max(axis=1) > 0
        )
        projected = shapely.polygons(vertices[faces[obstruction], :2])
        self.assertFalse(shapely.intersects(projected, crossing.pavement).any())

        lower_walk = ("transportation", LineString([(-105, -16), (-105, 16)]), walking)
        [blocked] = plan_water_crossings(
            [*features, lower_walk], domain, river, height, profiles=profiles
        )
        self.assertIsNone(blocked.cantilever)
        self.assertTrue(blocked.pedestrian_paving.equals(crossing.pedestrian_paving))

        deck_walk = (
            "transportation",
            LineString([(-150, 8.7), (150, 8.7)]),
            bridge | walking,
        )
        [blocked] = plan_water_crossings(
            [*features, deck_walk], domain, river, height, profiles=profiles
        )
        self.assertIsNone(blocked.cantilever)

    def test_evidenced_lane_count_fits_and_marks_the_documented_carriageway(self):
        deck = box(-150, -14, 150, 14)
        water = box(-80, -100, 80, 100)
        domain = box(-170, -108, 170, 108)
        bridge = {"brunnel": "bridge", "layer": 1}
        trunk = bridge | {"class": "trunk", "oneway": 1, "lanes": "3"}
        features = [
            ("transportation", deck, bridge | {"class": "bridge", "id": 72}),
            ("transportation", LineString([(-150, -4.5), (150, -4.5)]), trunk),
            ("transportation", LineString([(150, 4.5), (-150, 4.5)]), trunk),
        ]
        base = lambda xy: np.zeros(len(xy))
        design = BalancedCantilever(210, 80, 44, 16, 18, 3, 5.5, 4, 22, 24, True)
        profiles = water_bridge_profiles_by_outline(
            [
                {
                    "osm_way": {"id": 7, "tags": {"man_made": "bridge"}},
                    "balanced_cantilever": asdict(design),
                    "references": ["fixture"],
                }
            ]
        )
        (crossing,) = plan_water_crossings(
            features, domain, water, base, profiles=profiles
        )
        self.assertEqual(crossing.cantilever, design)
        self.assertAlmostEqual(crossing.pavement.area, 18 * 300)
        meshes = MeshBuffers()
        draw_water_crossings(meshes, (crossing,), water, base)
        paint = indexed_surface_elevations(meshes["pavement paint"])
        road = indexed_surface_elevations(meshes["road"])
        span = crossing.span
        across = span.direction[::-1] * [-1, 1]
        edges = np.array([-8.8, -6, -3, -0.10, 0.10, 3, 6, 8.8])
        dash = span.origin + 10 * span.direction + edges[:, None] * across
        gaps = (
            span.origin
            + 15 * span.direction
            + np.array([-6, -3, 3, 6])[:, None] * across
        )
        np.testing.assert_allclose(paint(dash) - road(dash), 0.008, atol=1e-8)
        self.assertFalse(np.isfinite(paint(gaps)).any())
        self.assertFalse(
            np.isfinite(road([span.origin + 10 * span.direction + 9.5 * across])).any()
        )

    def test_fragmented_one_way_deck_marks_its_fitted_carriageway(self):
        water = box(-43, -45, 43, 45)
        outline = box(-60, -7, 60, 13)
        domain = box(-85, -50, 85, 50)
        bridge = {"brunnel": "bridge", "layer": 1}
        trunk = bridge | {"class": "trunk", "oneway": 1, "surface": "paved"}
        start = [(-60, 0), (0, 0)]
        end = [(0, 0), (60, 6)]
        base = lambda xy: 1.4 + 0.007 * xy[:, 0]
        deck = ("transportation", outline, bridge | {"class": "bridge"})
        for properties in ({}, {"lanes": "1"}, {"lane_markings": "no"}):
            with self.subTest(properties=properties):
                source = [
                    deck,
                    ("transportation", LineString(start), trunk | properties),
                    ("transportation", LineString(end), trunk | properties),
                ]
                (crossing,) = plan_water_crossings(source, domain, water, base)
                meshes = MeshBuffers()
                draw_water_crossings(meshes, (crossing,), water, base)
                if properties.get("lane_markings") == "no":
                    self.assertNotIn("pavement paint", meshes)
                    continue
                paint = indexed_surface_elevations(meshes["pavement paint"])
                road = indexed_surface_elevations(meshes["road"])
                edges = np.array([[-50, -3.3], [-50, 3.3], [-45, 3.3]])
                np.testing.assert_allclose(paint(edges) - road(edges), 0.008)
                self.assertFalse(np.isfinite(paint([[-45, 0], [-50, 5]])).any())
                if properties.get("lanes") == "1":
                    self.assertFalse(np.isfinite(paint([[-50, 0]])).any())
                else:
                    probes = [[-50, 0], [30.35, 3.035]]
                    np.testing.assert_allclose(paint(probes) - road(probes), 0.008)

    def test_markings_cross_the_deck_joint_and_stop_at_the_approach_fork(self):
        water = box(-44, -70, 44, 70)
        trunk = {"class": "trunk", "oneway": 1, "surface": "paved"}
        bridge = {"brunnel": "bridge", "layer": 1}
        outline = box(-60, -6, 60, 6)
        for incoming in (1, -1):
            with self.subTest(incoming=incoming):
                source = SimpleNamespace(
                    height=lambda xy: 3.8 + xy[:, 0] * 0.005,
                    datum=0,
                    lat=0,
                    lon=0,
                    metres=np.full(2, 111000.0),
                    features=[
                        ("water", water, {}),
                        ("transportation", outline, bridge | {"class": "bridge"}),
                        *(
                            ("transportation", LineString(points), tags)
                            for points, tags in (
                                ([(-110, 0), (-72, 0)], trunk),
                                ([(-72, 0), (-61, 0)], trunk | {"oneway": incoming}),
                                ([(-61, 0), (62, 0)], trunk | bridge),
                                ([(62, 0), (78, 0), (100, 0)], trunk),
                                ([(78, 0), (100, 9)], trunk),
                            )
                        ),
                    ],
                )
                world = assemble(source, 105, water_plan=[WaterBody(water, 0)])
                paint = indexed_surface_elevations(world["pavement paint"])
                road = indexed_surface_elevations(world["road"])
                probes = [
                    [-60.01, 0],
                    [-59.99, 0],
                    [59.99, 3.3],
                    [60.01, 3.3],
                    [66, 0],
                    [75, -3.3],
                ]
                np.testing.assert_allclose(paint(probes) - road(probes), 0.008)
                self.assertFalse(np.isfinite(paint([[82, -3.3], [69, 0]])).any())
                self.assertEqual(np.isfinite(paint([[-75, -3.3]])[0]), incoming == 1)

    def test_profiled_bridge_emits_camber_between_unchanged_bank_seats(self):
        outline, axis, river = (
            rotate(geometry, 27, origin=(0, 0))
            for geometry in (
                box(-50, -7, 50, 7),
                LineString([(-50, 0), (50, 0)]),
                box(-40, -60, 40, 60),
            )
        )
        direction = np.asarray(axis.coords)[1] / 50
        tags = {"brunnel": "bridge", "layer": 1}
        features = [
            ("transportation", outline, tags | {"class": "bridge", "id": 72}),
            ("transportation", axis, tags | {"class": "primary"}),
        ]
        height = lambda xy: 8.0 + 0.006 * (xy @ direction)
        domain = box(-80, -80, 80, 80)
        [crossing] = plan_water_crossings(
            features,
            domain,
            river,
            height,
            profiles={72: WaterBridgeProfile(0.05, 150)},
        )
        span = crossing.span
        ends = np.asarray(axis.coords)
        np.testing.assert_allclose(span.height(ends), height(ends))
        self.assertGreater(span.height(np.zeros(2)), 10.0)
        self.assertAlmostEqual(span.grade_at(span.origin), 0.05)
        self.assertAlmostEqual(
            span.grade_at(span.origin + span.direction * span.length), -0.05
        )

        mesh = MeshBuffers()
        draw_water_crossings(mesh, (crossing,), river, height)
        xy = np.linspace(-49.99, 49.99, 801)[:, None] * direction
        road = indexed_surface_elevations(mesh["road"])(xy)
        vertices, faces = map(np.asarray, mesh["bridge deck"])
        depth = span.height(vertices[:, :2]) - vertices[:, 2]
        soffit = np.isclose(depth[faces], crossing.thickness, rtol=0, atol=1e-8).all(
            axis=1
        )
        underside = indexed_surface_elevations((vertices, faces[soffit]))(xy)
        np.testing.assert_allclose(road, span.height(xy), rtol=0, atol=0.00501)
        np.testing.assert_allclose(road - underside, crossing.thickness)

        recess = rotate(box(-46, -3, -42, 3), 27, origin=(0, 0))
        mesh = MeshBuffers()
        draw_water_crossings(
            mesh, (replace(crossing, stair_recess=recess),), river, height
        )
        vertices, faces = map(np.asarray, mesh["bridge deck"])
        gap = span.height(vertices[:, :2]) - vertices[:, 2]
        depth = np.where(
            shapely.covers(recess, shapely.points(xy)),
            STAIR_SOFFIT_THICKNESS,
            crossing.thickness,
        )
        soffit = np.isclose(gap[faces], crossing.thickness, atol=1e-8).all(
            axis=1
        ) | np.isclose(gap[faces], STAIR_SOFFIT_THICKNESS, atol=1e-8).all(axis=1)
        vertices[:, 2] *= -1
        underside = -indexed_surface_elevations((vertices, faces[soffit]))(xy)
        np.testing.assert_allclose(road - underside, depth, rtol=0, atol=0.00501)

    def test_mapped_stair_flights_raise_the_central_landing_over_water(self):
        source, water = stepped_bridge_source()
        model = assemble(source, 48, water_plan=[WaterBody(water, 0.0)])
        samples = np.column_stack((np.linspace(-21.9, 21.9, 112), np.full(112, 0.3)))
        treads = indexed_surface_elevations(model["paving"])(samples)
        self.assertTrue(np.isfinite(treads).all())
        np.testing.assert_allclose(treads[[0, -1]], 0, atol=1e-5)
        terminal = np.array([[-21.99, 0.6], [21.99, -0.6]])
        floors = [
            indexed_surface_elevations(model[name])(terminal)
            for name in ("ground", "paving", "sidewalk")
            if name in model
        ]
        np.testing.assert_allclose(np.maximum.reduce(floors), 0, atol=1e-5)
        self.assertGreater(treads[55], 2.8)
        self.assertLessEqual(np.abs(np.diff(treads)).max(), 0.20)
        self.assertGreater(support_height(model["bridge deck"], (0.7, 0.3)).min(), 2.39)
        self.assertGreater(support_height(model["bridge deck"], (9.9, 0.3)).min(), 0.05)
        self.assertLess(support_height(model["bridge deck"], (13.0, 0.3)).min(), 0.0)

        paving = indexed_surface_elevations(model["paving"])
        along = np.linspace(-21.0, -4.0, 101)
        sides = (-1.4, 1.4)
        heights = [
            paving(np.column_stack((along, np.full(len(along), side))))
            for side in sides
        ]
        self.assertTrue(np.isfinite(heights).all())
        variation = np.std(np.diff(heights, axis=1), axis=1)
        self.assertLess(variation.min(), 1e-5)
        self.assertGreater(variation.max(), 0.03)
        other = paving(
            np.column_stack((-along, np.full(len(along), sides[variation.argmin()])))
        )
        self.assertTrue(np.isfinite(other).all())
        self.assertGreater(np.std(np.diff(other)), 0.03)

        source.features[1] = (
            "transportation",
            box(-22, -0.7, 22, 0.7),
            source.features[1][2],
        )
        narrow = assemble(source, 48, water_plan=[WaterBody(water, 0.0)])
        offsets = np.array([-0.55, 0.0, 0.55])
        xy = np.stack(np.meshgrid(along, offsets), axis=-1).reshape(-1, 2)
        profile = indexed_surface_elevations(narrow["paving"])(xy).reshape(3, -1)
        self.assertTrue(np.isfinite(profile).all())
        self.assertGreater(np.std(np.diff(profile, axis=1), axis=1).min(), 0.03)

        source.features.pop()
        domain = box(-48, -48, 48, 48)
        [unconnected] = plan_water_crossings(
            source.features, domain, water, source.height
        )
        self.assertIsNone(unconnected.stair_route)

    def test_stone_arch_keeps_the_channel_open_across_the_raised_landing(self):
        for centres in (1, 3):
            with self.subTest(centres=centres):
                source, water = stepped_bridge_source()
                source.water_bridge_profiles = water_bridge_profiles_by_outline(
                    [
                        {
                            "osm_way": {"id": 7, "tags": {"man_made": "bridge"}},
                            "stone_faced_arch": True,
                            "arch_centres": centres,
                            "references": ["fixture"],
                        }
                    ]
                )
                world = assemble(source, 48, water_plan=[WaterBody(water, 0.0)])
                stone, indices = map(np.asarray, world["bridge limestone"])
                stone[:, 2] *= -1
                underside = indexed_surface_elevations((stone, indices))
                water_z = indexed_surface_elevations(world["water"])
                deck = indexed_surface_elevations(world["paving"])
                p, q = np.meshgrid(
                    np.linspace(-2.9, 2.9, 31), np.linspace(-1.8, 1.8, 17)
                )
                opening = np.c_[p.ravel(), q.ravel()]
                headroom = -underside(opening) - water_z(opening)
                self.assertTrue(np.isfinite(headroom).all())
                self.assertGreaterEqual(headroom.min(), 2.40 - 2e-6)
                self.assertGreater(-underside([[0.0, 0.0]])[0], 2.40)
                self.assertGreaterEqual(
                    (deck(opening) + underside(opening)).min(), 0.25 - 2e-6
                )
                shoulder = -underside([[9.8, 0]])[0]
                if centres == 1:
                    self.assertGreater(-underside([[0.0, 0.0]])[0], 2.55)
                    self.assertLess(shoulder, 0.12)
                else:
                    self.assertGreater(shoulder, 0.3)

    def test_retrofit_emits_walkable_plates_and_rails_on_the_mapped_flight(self):
        source, water = stepped_bridge_source()
        source.water_bridge_profiles = water_bridge_profiles_by_outline(
            [
                {
                    "osm_way": {"id": 7, "tags": {"man_made": "bridge"}},
                    "stone_balustrade": True,
                    "stair_retrofit": {
                        "width_m": 1.25,
                        "risers_per_flight": 12,
                        "tread_grade": 0.07,
                        "plate_grade": 0.20,
                    },
                    "references": ["fixture"],
                }
            ]
        )
        source.features[1] = (
            "transportation",
            scale(source.features[1][1], yfact=1.15),
            source.features[1][2],
        )
        retrofitted = assemble(source, 48, water_plan=[WaterBody(water, 0.0)])
        vertices, faces = map(np.asarray, retrofitted["non-slip steel plate"])
        plates = shapely.union_all(
            shapely.polygons(vertices[faces, :2]), grid_size=1e-6
        )
        panels = shapely.get_parts(plates)
        self.assertEqual(len(panels), 12)
        self.assertTrue(all(panel.centroid.x < -3 for panel in panels))
        np.testing.assert_allclose(
            shapely.bounds(panels)[:, 3] - shapely.bounds(panels)[:, 1],
            1.25,
            atol=0.01,
            rtol=0,
        )
        metal = indexed_surface_elevations((vertices, faces))
        tread = indexed_surface_elevations(retrofitted["paving"])
        centre = shapely.get_coordinates(shapely.centroid(panels))
        np.testing.assert_allclose(
            (metal(centre + [0.01, 0]) - metal(centre - [0.01, 0])) / 0.02,
            0.20,
            atol=1e-5,
            rtol=0,
        )
        order = centre[:, 0].argsort()
        seams = shapely.bounds(panels)[order]
        rests = np.c_[0.5 * (seams[:-1, 2] + seams[1:, 0]), centre[order[:-1], 1]]
        np.testing.assert_allclose(
            (tread(rests + [0.01, 0]) - tread(rests - [0.01, 0])) / 0.02,
            0.07,
            atol=1e-5,
            rtol=0,
        )
        rail = indexed_surface_elevations(retrofitted["stainless steel"])
        self.assertFalse(np.isfinite(rail(centre)).any())
        self.assertTrue(np.isfinite(rail(centre + [0, -0.645])).all())
        self.assertTrue(np.isfinite(rail(centre + [0, 0.645])).all())

        guard_points, guard_faces = map(np.asarray, retrofitted["balustrade limestone"])
        projected = shapely.polygons(guard_points[guard_faces, :2])
        guards = shapely.union_all(
            projected[shapely.area(projected) > 1e-9], grid_size=1e-6
        )
        sides = shapely.get_parts(guards)
        self.assertEqual(len(sides), 2)
        self.assertTrue(guards.disjoint(plates))
        for side in sides:
            self.assertLess(side.bounds[0], -21.8)
            self.assertGreater(side.bounds[2], 21.8)

        lane_y = centre[order[0], 1]
        self.assertFalse(np.isfinite(tread([[-23, lane_y]])[0]))
        source.features.append(
            (
                "transportation",
                LineString([(-24, -4), (-24, 0), (-24, 4)]),
                source.features[5][2],
            )
        )
        connected = assemble(source, 48, water_plan=[WaterBody(water, 0.0)])
        distances, offsets = np.meshgrid(
            np.linspace(-24, -22.05, 137), lane_y + np.linspace(-0.55, 0.55, 5)
        )
        approach = np.c_[distances.ravel(), offsets.ravel()]
        walking = np.maximum.reduce(
            [
                indexed_surface_elevations(connected[material])(approach)
                for material in ("paving", "sidewalk")
            ]
        )
        np.testing.assert_allclose(walking, 0.0, atol=1e-6, rtol=0)

    def test_curved_mapped_footbridge_preserves_the_full_walkable_deck(self):
        water = box(-42, -100, 42, 100)
        path = LineString([(-43, 0), (-21, 13), (0, 20), (21, 13), (43, 0)])
        outline = path.buffer(2.7, cap_style="flat", join_style="mitre")
        walking = {"class": "path", "subclass": "pedestrian", "surface": "paved"}
        bridge = {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.full(len(xy), 1.5),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", outline, bridge | {"class": "bridge", "id": 1}),
                ("transportation", path, walking | bridge),
                ("transportation", LineString([(-77, -20), (-43, 0)]), walking),
                ("transportation", LineString([(43, 0), (77, -20)]), walking),
            ],
        )
        model = assemble(source, 76, water_plan=[WaterBody(water, 0.5)])
        floor = np.max(
            [
                indexed_surface_elevations(model[material])(
                    np.array([[-43.1, -0.06], [0, 18], [0, 20], [43.1, -0.06]])
                )
                for material in ("sidewalk", "paving")
                if material in model
            ],
            axis=0,
        )
        np.testing.assert_allclose(floor, 1.5, atol=0.01)
        soffit = support_height(model["bridge deck"], (0, 18)).min()
        self.assertGreater(soffit, 0.5)
        self.assertEqual(support_height(model["paving"], (0, 0)).size, 0)

        domain = box(-76, -76, 76, 76)
        source.features.append(
            ("transportation", path, bridge | {"class": "rail", "subclass": "rail"})
        )
        self.assertEqual(
            list(plan_water_crossings(source.features, domain, water, source.height)),
            [],
        )
        source.features.pop()
        source.features.pop()
        self.assertEqual(
            list(plan_water_crossings(source.features, domain, water, source.height)),
            [],
        )

    def test_footbridge_fits_both_banks_with_a_pedestrian_area_at_one_end(self):
        water = box(-12, -100, 12, 100)
        footway = {"class": "path", "subclass": "footway"}
        bridge = {"class": "path", "subclass": "pedestrian", "brunnel": "bridge"}
        area = {"class": "path", "subclass": "pedestrian"}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", LineString([(-95, 0), (-12, 0)]), footway),
                ("transportation", LineString([(-12, 0), (11.8, 0)]), bridge),
                ("transportation", box(12, -9, 90, 9), area),
            ],
        )
        model = assemble(source, 95, water_plan=[WaterBody(water, 0.35)])
        floor = [
            indexed_surface_elevations(model[material])
            for material in ("sidewalk", "paving", "bridge deck")
        ]
        x, y = np.meshgrid(np.linspace(-16, 16, 321), [-0.7, 0, 0.7])
        heights = np.max(
            [sample(np.c_[x.ravel(), y.ravel()]) for sample in floor], axis=0
        )
        self.assertTrue(np.isfinite(heights).all())
        self.assertLessEqual(
            np.max(abs(np.diff(heights.reshape(x.shape)))) / 0.1, 0.08001
        )
        under = support_height(model["bridge deck"], (0, 0)).min()
        level = support_height(model["water"], (0, 0)).max()
        self.assertGreaterEqual(under - level, 0.0499)
        source.features[-1] = (
            "transportation",
            box(12, -9, 90, 9),
            area | {"access": "private"},
        )
        domain = box(-95, -95, 95, 95)
        self.assertEqual(
            list(plan_water_crossings(source.features, domain, water, source.height)),
            [],
        )

    def test_walk_lands_before_a_distant_hillside_on_the_projected_axis(self):
        water = box(-12, -160, 12, 160)
        plaza = {"class": "path", "subclass": "pedestrian"}
        footway = plaza | {"subclass": "footway"}
        bridge = plaza | {"brunnel": "bridge"}
        source = SimpleNamespace(
            height=lambda xy: 0.85 * np.maximum(xy[:, 0] - 60, 0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", LineString([(-70, 0), (-12, 0)]), footway),
                ("transportation", LineString([(-12, 0), (11.8, 0)]), bridge),
                ("transportation", box(12, -18, 55, 18), plaza),
            ],
        )
        model = assemble(source, 145, water_plan=[WaterBody(water, 0.35)])
        x, y = np.meshgrid(np.linspace(-18, 18, 721), [-0.4, 0, 0.4])
        xy = np.c_[x.ravel(), y.ravel()]
        z = np.maximum.reduce(
            [
                indexed_surface_elevations(model[name])(xy)
                for name in ("sidewalk", "paving")
            ]
        )
        self.assertTrue(np.isfinite(z).all())
        self.assertLessEqual(abs(np.diff(z.reshape(x.shape))).max(), 0.05 * 0.08001)
        self.assertTrue(
            any(
                deck.footprint.covers(shapely.Point(0, 0))
                for deck in model.support.deck_faces
            )
        )
        underside = support_height(model["bridge deck"], (0, 0)).min()
        self.assertGreaterEqual(
            underside - support_height(model["water"], (0, 0)).max(), 0.0499
        )

    def test_short_walk_fit_needs_a_continuous_opening_on_each_bank(self):
        route = LineString([(-10, 0), (10, 0)])
        span = WaterSpan(np.array([-10, 0]), np.array([1, 0]), 20, 1, 0)
        deck = WaterCrossing(box(-10, -1, 10, 1), span, shapely.Polygon(), 1)
        endpoints = {
            "pedestrian": {
                (x, 0): [LineString([(x, 0), (2 * x, 0)])] for x in (-10, 10)
            }
        }
        routes = {1: [(route, "pedestrian", 2, "path")]}
        dry = box(-20, -1, -10, 1).union(box(10, -1, 20, 1))
        self.assertTrue(_walk_bank_contacts(deck, dry, endpoints, routes))
        interrupted = dry.difference(box(9, -0.4, 21, 0.4))
        self.assertFalse(_walk_bank_contacts(deck, interrupted, endpoints, routes))
        offset = dry.difference(box(9, -1.1, 21, -0.2))
        self.assertFalse(_walk_bank_contacts(deck, offset, endpoints, routes))

    def test_wide_deck_joins_the_road_without_lifting_the_flanking_bank(self):
        water = box(-12, -110, 12, 110)
        deck = box(-20, -15, 20, 15)
        road = {"class": "primary"}
        axis = LineString([(-17.5, 0), (31, 0)])
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 3, 0)
        pavement = axis.buffer(3.5, cap_style="flat").intersection(deck)
        crossing = WaterCrossing(deck, span, pavement, 1)
        source = SimpleNamespace(
            height=lambda xy: 1.5 - 3.5 * np.clip((9 - abs(xy[:, 0])) / 6, 0, 1),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", axis, road | {"brunnel": "bridge", "layer": 1}),
                ("transportation", LineString([(-105, 0), (-17.5, 0)]), road),
                ("transportation", LineString([(31, 0), (105, 0)]), road),
            ],
        )
        model = assemble(source, 105, crossings=[crossing])
        pavement = indexed_surface_elevations(model["road"])
        stations = np.linspace(17, 36, 191)
        x, y = np.meshgrid(stations, np.linspace(-3.3, 3.3, 7))
        for sign in (-1, 1):
            heights = pavement(np.c_[sign * x.ravel(), y.ravel()]).reshape(x.shape)
            self.assertTrue(np.isfinite(heights).all())
            self.assertLessEqual(np.max(np.abs(np.diff(heights))) / 0.1, 0.08501)
        ground = indexed_surface_elevations(model["ground"])
        self.assertLess(ground([[20.1, 13]])[0], 2.75)

    def test_one_ground_mouth_can_join_when_the_road_continues_elevated(self):
        water = box(-16, -90, 7, 90)
        deck = box(-24, -12, 16, 12)
        bridge = {"class": "trunk", "brunnel": "bridge", "layer": 2, "oneway": 1}
        ground_road = {"class": "trunk", "oneway": 1}
        axes = tuple(LineString([(-23.8, y), (90, y)]) for y in (-5, 5))
        footprint = shapely.union_all(shapely.buffer(axes, 3.5)).intersection(deck)
        span = WaterSpan(np.array([-24, 0]), np.array([1, 0]), 40, 3, 0)
        crossing = WaterCrossing(deck, span, footprint, 2)
        independent = LineString([(26, -20), (26, 20)])
        source = SimpleNamespace(
            height=lambda xy: np.full(len(xy), 1.8),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("transportation", independent, {"class": "minor"}),
                *(
                    ("transportation", geometry, tags)
                    for axis in axes
                    for geometry, tags in (
                        (axis, bridge),
                        (
                            LineString([(-132, axis.coords[0][1]), axis.coords[0]]),
                            ground_road,
                        ),
                    )
                ),
            ],
        )
        world = assemble(
            source, 130, crossings=[crossing], water_plan=[WaterBody(water, 0)]
        )
        elevation = indexed_surface_elevations(world["road"])
        x, y = np.meshgrid(np.linspace(-36, -23, 131), [-7.9, -5, -2.1, 2.1, 5, 7.9])
        result = elevation(np.c_[x.ravel(), y.ravel()]).reshape(x.shape)
        self.assertTrue(np.isfinite(result).all())
        self.assertLessEqual(np.max(abs(np.diff(result))) / 0.1, 0.08501)
        self.assertAlmostEqual(elevation([[26, 5]])[0], 1.8)

    def test_carriageway_continues_from_water_bridge_to_its_mapped_ground_exit(self):
        water = box(-15, -80, 10, 80)
        deck = box(-20, -7, 20, 7)
        elevated = LineString([(-20, 0), (18, 0), (122, 0)])
        lower = LineString([(56, -30), (56, 30)])
        tail = LineString([(122, 0), (181, 0)])
        road = {"class": "trunk", "oneway": 1}
        minor = {"class": "minor"}
        bridge = road | {"brunnel": "bridge", "layer": 2}
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 7, 0)
        crossing = WaterCrossing(deck, span, box(-20, -3.5, 20, 3.5), 2, outline_id=72)
        branch = BridgeFeeder(
            axis=LineString([(122, 0), (18, 0)]),
            width=7,
            grade=0.085,
            ground=BridgeApproach(np.asarray(tail.coords), entry=False, exit=True),
            owned_axes=((2, elevated),),
            outbound=True,
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            road_bridge_context=({}, [(lower, minor), (tail, road)]),
            road_bridge_feeders=lambda layer, outline, *, include_single: ((branch,),),
            features=[
                ("transportation", elevated, bridge),
                ("transportation", lower, minor),
                ("transportation", tail, road),
                (
                    "building",
                    box(44, -2, 47, 2),
                    {"class": "building", "render_height": 7},
                ),
            ],
        )
        model = assemble(
            source, 180, crossings=[crossing], water_plan=[WaterBody(water, 0)]
        )
        at = indexed_surface_elevations(model["road"])
        for y in (-3.3, 0, 3.3):
            locations = np.c_[np.linspace(18, 180, 1621), np.full(1621, y)]
            profile = at(locations)
            self.assertTrue(np.isfinite(profile).all())
            self.assertLessEqual(abs(np.diff(profile)).max() / 0.1, 0.08501)
            self.assertGreater(at([[56, y]])[0], 5)
        np.testing.assert_allclose(at([[56, -7], [56, 7]]), 0)
        roof = indexed_surface_elevations(model["roof"])
        probes = [[44.2, 0], [45.5, -1], [46.8, 1]]
        self.assertTrue(np.isfinite(roof(probes)).all())
        self.assertGreaterEqual((at(probes) - roof(probes)).min(), 0.64)

    def test_shared_path_from_water_bridge_leaves_the_crossing_road_open(self):
        water = box(-15, -80, 10, 80)
        deck = box(-20, -7, 20, 7)
        elevated = LineString([(-22, 0), (84, 0)])
        intermediate = LineString([(84, 0), (122, 0)])
        lower = LineString([(44, -30), (44, 30)])
        roof = box(49.3, -4, 96.8, 4)
        tail = LineString([(122, 0), (157, 0), (181, 0)])
        side_path = LineString([(157, 0), (157, 20)])
        path = {"class": "path", "subclass": "cycleway", "surface": "paving_stones"}
        minor = {"class": "minor"}
        bridge = path | {"brunnel": "bridge", "layer": 2}
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 7, 0)
        crossing = WaterCrossing(
            deck,
            span,
            Polygon(),
            2,
            pedestrian_paving=box(-20, -0.9, 20, 0.9),
            outline_id=72,
        )
        branch = BridgeFeeder(
            axis=LineString([(122, 0), (84, 0), (19.1, 0)]),
            width=1.8,
            grade=0.08,
            ground=BridgeApproach(np.asarray(tail.coords), entry=True, exit=True),
            owned_axes=((1, intermediate), (2, elevated)),
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            road_bridge_context=({}, [(lower, minor), (tail, path), (side_path, path)]),
            shared_bridge_feeders=lambda layer, outline: ((branch,),),
            features=[
                ("transportation", elevated, bridge),
                ("transportation", intermediate, path | {"layer": 1}),
                ("transportation", lower, minor),
                ("transportation", tail, path),
                ("transportation", side_path, path),
                ("building", roof, {"class": "building", "render_height": 1.4}),
            ],
        )
        model = assemble(
            source, 180, crossings=[crossing], water_plan=[WaterBody(water, 0)]
        )
        at = indexed_surface_elevations(model["paving"])
        for y in (-0.75, 0, 0.75):
            locations = np.c_[np.linspace(18, 180, 1621), np.full(1621, y)]
            profile = at(locations)
            self.assertTrue(np.isfinite(profile).all())
            self.assertLessEqual(abs(np.diff(profile)).max() / 0.1, 0.08001)
            self.assertGreaterEqual(at([[44, y]])[0], 5.4)
        road = indexed_surface_elevations(model["road"])
        np.testing.assert_allclose(road([[44, 0], [44, 7]]), 0)
        (feeder,) = model.architecture.water_bridge_feeders
        self.assertTrue(feeder.supports)
        nearest_pier = min(pier.distance(lower) for _, pier in feeder.supports)
        self.assertGreaterEqual(nearest_pier, 2.75)
        self.assertLess(nearest_pier, 5)
        self.assertFalse(any(roof.intersects(column) for _, column in feeder.supports))
        (truss,) = feeder.trusses
        self.assertGreater(truss.length, 36)
        self.assertIn("painted bridge steel", model)
        if "sidewalk" in model:
            raw_path = indexed_surface_elevations(model["sidewalk"])
            self.assertFalse(np.isfinite(raw_path([[100, 0]])[0]))
        side_y = np.linspace(0, 19, 191)
        side_profile = at(np.c_[np.full(len(side_y), 157.0), side_y])
        self.assertTrue(np.isfinite(side_profile).all())
        self.assertLessEqual(abs(np.diff(side_profile)).max() / 0.1, 0.08001)

    def test_primary_bridge_joins_two_source_fragments_to_both_banks(self):
        water = box(-13, -70, 13, 70)
        primary = {"class": "primary"}
        bridge = {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", water, {}),
                ("transportation", box(-16, -5, 16, 5), bridge | {"class": "bridge"}),
                *(
                    ("transportation", LineString([(a, 0), (b, 0)]), tags)
                    for a, b, tags in (
                        (-100, -16, primary),
                        (-16, 0, primary | bridge),
                        (16, 0, primary | bridge),
                        (16, 100, primary),
                    )
                ),
            ],
        )
        world = assemble(source, 100, water_plan=[WaterBody(water, 0.9)])
        road = indexed_surface_elevations(world["road"])
        soffit = support_height(world["bridge deck"], (0, 0)).max()
        self.assertGreaterEqual(soffit, 0.949)
        for end in (-16, 16):
            xy = np.array([[end - 0.01, 0], [end + 0.01, 0]])
            z = road(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLess(abs(z[1] - z[0]), 0.003)

    def test_mapped_bridge_joins_a_short_access_road_at_the_bank(self):
        deck = box(-60, -8, 60, 8)
        water = box(-48, -70, 48, 70)
        span = WaterSpan(np.array([-60, 0]), np.array([1, 0]), 120, 2.0, 0)
        road = {"class": "primary", "oneway": 1}
        bridge = road | {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.ones(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                *(
                    ("transportation", LineString(points), tags)
                    for points, tags in (
                        ([(-115, -2), (-56, -2)], road),
                        ([(-56, -2), (-36, -2)], bridge),
                        ([(5, -25), (5, -5)], road),
                        ([(5, -5), (5, 4)], bridge),
                    )
                ),
            ],
        )
        crossing = WaterCrossing(deck, span, box(-56, -5.5, -36, 1.5), 1, outline_id=42)
        world = assemble(
            source, 130, crossings=[crossing], water_plan=[WaterBody(water, 0.2)]
        )
        height = indexed_surface_elevations(world["road"])
        z = height(np.array([[-60.01, -2], [-59.99, -2], [-56, -2]]))
        self.assertTrue(np.isfinite(z).all())
        self.assertLess(abs(z[0] - z[1]), 0.003)
        np.testing.assert_allclose(z, span.elevation, atol=0.003)
        self.assertFalse(np.isfinite(height(np.array([[5, 0]])))[0])

    def test_raceway_branch_uses_the_same_ground_as_the_bridge_approach(self):
        water = box(-12, -55, 12, 55)
        deck = box(-16, -5, 16, 5)
        span = WaterSpan(np.array([-16, 0]), np.array([1, 0]), 32, 1.6, 0)
        crossing = WaterCrossing(deck, span, box(-16, -3.5, 16, 3.5), 1)
        trunk = {"class": "trunk", "surface": "paved"}
        bridge = {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: 0.6 + xy[:, 0] * 0.008,
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                *(
                    ("transportation", LineString(points), tags)
                    for points, tags in (
                        ([(-80, 0), (-16, 0)], trunk),
                        ([(-16, 0), (19, 0)], trunk | bridge),
                        ([(19, 0), (85, 2)], trunk),
                        ([(19, 0), (85, 26)], {"class": "raceway", "surface": "paved"}),
                    )
                ),
            ],
        )
        world = assemble(
            source, 90, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        road = indexed_surface_elevations(world["road"])
        for lateral in (-2.0, 0.2, 2.0):
            xy = np.array([[18.99, lateral], [19.01, lateral]])
            z = road(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLess(abs(z[1] - z[0]), 0.003)
            self.assertLess(np.ptp(support_height(world["road"], xy[1])), 1e-6)
        remote_branch = np.array([[81, 26 * (81 - 19) / (85 - 19)]])
        np.testing.assert_allclose(
            road(remote_branch), source.height(remote_branch), atol=0.001
        )

    def test_construction_road_and_its_open_walkway_join_the_mapped_deck(self):
        water = box(-12, -65, 12, 65)
        bridge = {"brunnel": "bridge", "layer": 1}
        construction = {"class": "minor_construction", "surface": "paved"}
        footway = {"class": "path", "subclass": "footway", "surface": "paved"}
        cycleway = footway | {"subclass": "cycleway", "bicycle": "designated"}
        source = SimpleNamespace(
            height=lambda xy: 1.8 + 0.018 * xy[:, 0],
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", box(-16, -5, 16, 5), bridge | {"class": "bridge"}),
                *(
                    ("transportation", LineString([(a, y), (b, y)]), tags | status)
                    for y, tags in ((0, construction), (3.8, footway), (-3.8, cycleway))
                    for a, b, status in (
                        (-31, -16, {}),
                        (-16, 16, bridge),
                        (16, 31, {}),
                    )
                ),
            ],
        )
        model = assemble(source, 40, water_plan=[WaterBody(water, 0.0)])
        x = np.linspace(-19, 19, 381)
        for materials, lateral in (
            (("road",), [-2.7, 0, 2.7]),
            (("sidewalk",), [3, 3.8, 4.6]),
            (("sidewalk", "paving"), [-4.6, -3.8, -3]),
        ):
            points = np.stack(np.meshgrid(x, lateral), axis=-1)
            heights = np.maximum.reduce(
                [
                    indexed_surface_elevations(model[material])(points.reshape(-1, 2))
                    for material in materials
                ]
            )
            self.assertTrue(np.isfinite(heights).all())
            self.assertLessEqual(
                abs(np.diff(heights.reshape(points.shape[:2]))).max(), 0.00851
            )

    def test_curved_cycleway_joins_deck_and_ground_across_its_width(self):
        water = box(-40, -95, 40, 95)
        cycleway = {"class": "path", "subclass": "cycleway", "surface": "paved"}
        bridge = {"brunnel": "bridge", "layer": 2}
        turn = LineString([(-50, 6), (-61, 6), (-74, 12), (-132, 14)])
        source = SimpleNamespace(
            features=[
                ("water", water, {}),
                ("transportation", box(-50, -9, 50, 9), bridge | {"class": "bridge"}),
                (
                    "transportation",
                    LineString([(-50, 0), (50, 0)]),
                    bridge | {"class": "trunk"},
                ),
                ("transportation", LineString([(-50, 6), (50, 6)]), cycleway | bridge),
                ("transportation", turn, cycleway),
            ],
            height=lambda xy: np.where(xy[:, 1] >= 5, 4.0, 5.0),
            datum=0.0,
            lat=0.0,
            lon=0.0,
            metres=np.full(2, 111000.0),
        )
        meshes = assemble(source, 135, water_plan=[WaterBody(water, -4.0)])
        paving = indexed_surface_elevations(meshes["paving"])
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(turn, np.linspace(0, 8, 81))
        )
        stations = (
            xy[:, None, :] + np.c_[np.zeros(7), np.linspace(-0.85, 0.85, 7)]
        ).reshape(-1, 2)
        z = paving(stations).reshape(-1, 7)
        np.testing.assert_allclose(z[0], 5.0, atol=2e-6)
        self.assertTrue(np.isfinite(z).all())
        self.assertLessEqual(np.max(abs(np.diff(z, axis=0))) / 0.1, 0.08001)
        self.assertLess(z[-1, 3], 5.0)
        self.assertTrue(
            np.isfinite(
                indexed_surface_elevations(meshes["sidewalk"])([[-131, 13.96]])
            ).all()
        )

    def test_adjacent_outline_keeps_the_river_span_at_both_crop_sizes(self):
        water = box(-40, -80, 40, 80)
        bridge = {"brunnel": "bridge", "layer": 2}
        outline = bridge | {"class": "bridge"}
        river_axis = LineString([(-50, 0), (50, 0)])
        road = bridge | {"class": "trunk"}
        features = [
            ("transportation", box(-50, -8, 5, 8), outline | {"id": 71}),
            ("transportation", box(-5, -8, 50, 8), outline | {"id": 71}),
            ("transportation", box(50, -8, 160, 8), outline | {"id": 83}),
            ("transportation", river_axis, road),
            ("transportation", LineString([(50, 0), (160, 0)]), road),
        ]
        height = lambda xy: np.full(len(xy), 5.0)
        for radius in (35, 65):
            domain = box(-radius, -radius, radius, radius)
            (span,) = plan_water_crossings(features, domain, water, height)
            self.assertTrue(span.footprint.equals(box(-50, -8, 50, 8)))
            self.assertAlmostEqual(span.span.length, 100.0)
            self.assertTrue(span.pavement.covers(river_axis))

    def test_cropped_outline_carries_its_cycleway_at_the_same_deck_height(self):
        water = box(-40, -90, 40, 90)
        outline = box(-50, -8, 50, 8)
        bridge = {"brunnel": "bridge", "layer": 2}
        cycleway = LineString([(-50, 6), (50, 6)])
        source = SimpleNamespace(
            height=lambda xy: np.where(abs(xy[:, 0]) <= 40, -2.0, 6.0),
            datum=0.0,
            lat=0.0,
            lon=0.0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", outline, bridge | {"class": "bridge"}),
                (
                    "transportation",
                    LineString([(-50, 0), (50, 0)]),
                    bridge | {"class": "trunk"},
                ),
                (
                    "transportation",
                    cycleway,
                    bridge | {"class": "path", "subclass": "cycleway"},
                ),
            ],
        )
        for radius in (20, 60):
            meshes = assemble(source, radius, water_plan=[WaterBody(water, 0.0)])
            for x in (-18, 0, 18):
                for y in (5.15, 6, 6.85):
                    np.testing.assert_allclose(
                        support_height(meshes["paving"], (x, y)), 6.0
                    )
                self.assertAlmostEqual(
                    support_height(meshes["road"], (x, 0)).max(), 6.0
                )
            if "sidewalk" in meshes:
                self.assertEqual(support_height(meshes["sidewalk"], (0, 6)).size, 0)

        (owned,) = plan_water_crossings(
            source.features, box(-20, -20, 20, 20), water, source.height
        )
        self.assertFalse(
            list(
                plan_water_crossings(
                    source.features,
                    box(-60, -60, 60, 60),
                    water,
                    source.height,
                    exclude=box(-20, -20, 20, 20),
                    owned=(owned,),
                )
            )
        )
        self.assertFalse(
            list(
                plan_water_crossings(
                    source.features,
                    box(-20, -20, 20, 20),
                    water,
                    lambda xy: np.full(len(xy), np.nan),
                )
            )
        )

    def test_bent_footbridge_follows_the_mapped_landing_to_dry_pier(self):
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        pier = box(16, -3, 45, 3)
        water = box(-12, -50, 50, 50).difference(pier)
        source = SimpleNamespace(
            height=lambda xy: np.full(len(xy), 1.4),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", water, {}),
                ("transportation", pier, {"class": "pier"}),
                ("transportation", LineString([(-45, 0), (-15, 0)]), tags),
                (
                    "transportation",
                    LineString([(-15, 0), (0, 6), (14, 0)]),
                    tags | {"brunnel": "bridge"},
                ),
                ("transportation", LineString([(14, 0), (45, 0)]), tags),
            ],
        )
        meshes = assemble(source, 50, water_plan=[WaterBody(water, 0.0)])
        sidewalk = meshes["sidewalk"]
        self.assertAlmostEqual(support_height(sidewalk, (0, 6)).max(), 1.4)
        self.assertEqual(support_height(meshes["bridge deck"], (0, 0)).size, 0)
        self.assertAlmostEqual(support_height(sidewalk, (15.9, 0)).max(), 1.4)
        self.assertAlmostEqual(support_height(sidewalk, (18, 0)).max(), 1.4)
        if "road" in meshes:
            self.assertEqual(support_height(meshes["road"], (18, 0)).size, 0)

    def test_wet_deck_is_lifted_with_its_two_mapped_landings(self):
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        wet = box(-12, -55, 12, 55)
        source = SimpleNamespace(
            height=lambda xy: 1.4 - 0.25 * np.maximum(9 - abs(xy[:, 0]), 0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", wet, {}),
                ("transportation", LineString([(-55, 0), (-15, 0)]), tags),
                (
                    "transportation",
                    LineString([(-15, 0), (15, 0)]),
                    tags | {"brunnel": "bridge"},
                ),
                ("transportation", LineString([(15, 0), (55, 0)]), tags),
            ],
        )
        span = WaterSpan(np.array([-15, 0]), np.array([1, 0]), 30, 1.4, 0)
        crossing = WaterCrossing(box(-15, -0.9, 15, 0.9), span, shapely.Polygon(), 1)
        meshes = assemble(
            source, 55, crossings=[crossing], water_plan=[WaterBody(wet, 1.1)]
        )
        deck = support_height(meshes["bridge deck"], (0, 0))
        water = support_height(meshes["water"], (0, 0)).max()
        self.assertAlmostEqual(deck.min() - water, 0.05, places=6)
        for x in (-15.01, 15.01):
            bank = support_height(meshes["sidewalk"], (x, 0)).max()
            self.assertAlmostEqual(bank, deck.max(), delta=0.002)

    def test_bridgehead_matches_the_region_with_or_without_outer_terrain(self):
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        height = lambda xy: 1.0 - 0.25 * np.maximum(12 - abs(xy[:, 0] - 26), 0)

        def grid(radius):
            axis = np.arange(-np.ceil(radius), np.ceil(radius) + 1)
            return lattice(axis, axis, height)

        source = SimpleNamespace(
            height=height,
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            road_terrain=SimpleNamespace(grid=grid),
            features=[
                ("water", box(10, -80, 43, 80), {}),
                ("transportation", LineString([(-70, 0), (9, 0)]), tags),
                (
                    "transportation",
                    LineString([(9, 0), (47, 0)]),
                    tags | {"brunnel": "bridge"},
                ),
                ("transportation", LineString([(47, 0), (80, 0)]), tags),
            ],
        )
        span = WaterSpan(np.array([9, 0]), np.array([1, 0]), 38, 1.6, 0)
        crossing = WaterCrossing(box(9, -0.9, 47, 0.9), span, shapely.Polygon(), 1)
        for outer_grid in (grid, lambda radius: grid(radius) if radius <= 50 else None):
            with self.subTest(outer_grid=outer_grid):
                source.road_terrain.grid = outer_grid
                meshes = assemble(source, 50, crossings=[crossing])
                path = meshes["sidewalk"]
                self.assertAlmostEqual(
                    support_height(path, (47.01, 0)).max(), 1.6, delta=0.002
                )
                self.assertGreater(support_height(path, (49.9, 0)).max(), 1.35)
                self.assertEqual(support_height(path, (50.01, 0)).size, 0)
                seam = TerrainSeam(
                    meshes.support.terrain_lattice, 50, meshes.support.bank_boundary
                )
                at_edge = support_height(path, (50, 0)).max()
                self.assertGreater(at_edge, 1.35)
                self.assertAlmostEqual(seam.height(np.array([[50, 0]]))[0], at_edge)

    def test_mapped_walking_route_opens_the_actual_side_exit(self):
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        water = box(-9, -50, 9, 50)
        landing = LineString([(10, 0), (10, 4), (26, 15)])
        source = SimpleNamespace(
            height=lambda xy: 1.3 - 0.3 * np.maximum(6 - abs(xy[:, 0]), 0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", water, {}),
                ("transportation", LineString([(-45, 0), (-12, 0)]), tags),
                (
                    "transportation",
                    LineString([(-12, 0), (10, 0)]),
                    tags | {"brunnel": "bridge"},
                ),
                ("transportation", landing, tags),
            ],
        )
        span = WaterSpan(np.array([-12, 0]), np.array([1, 0]), 24, 1.3, 0.0)
        crossing = WaterCrossing(box(-12, -0.9, 12, 0.9), span, shapely.Polygon(), 1)
        meshes = assemble(source, 50, crossings=[crossing])
        points, faces = meshes["bridge metal"]
        panels = shapely.polygons(np.asarray(points)[np.asarray(faces), :2])
        guards = shapely.union_all(panels[shapely.area(panels) > 0])
        walking_strip = box(9.3, 0.4, 10.7, 1.4)
        self.assertTrue(guards.disjoint(walking_strip))
        self.assertTrue(guards.intersects(box(-1, 0.7, 1, 0.9)))
        bank = support_height(meshes["sidewalk"], (10, 0.91)).max()
        deck = support_height(meshes["bridge deck"], (10, 0.89)).max()
        self.assertAlmostEqual(bank, deck, delta=0.002)

    def test_an_infeasible_bridgehead_leaves_independent_bank_connections_intact(self):
        water = box(-9, -80, 9, 80)
        tags = {"class": "path", "subclass": "footway", "surface": "paved"}
        features = [("water", water, {})]
        crossings = []
        for y, elevation in ((-50, 1.6), (50, 40.0)):
            features.extend(
                ("transportation", LineString([(start, y), (end, y)]), properties)
                for start, end, properties in (
                    (-75, -10, tags),
                    (-10, 10, tags | {"brunnel": "bridge"}),
                    (10, 75, tags),
                )
            )
            deck = box(-10, y - 0.9, 10, y + 0.9)
            span = WaterSpan(np.array([-10, y]), np.array([1, 0]), 20, elevation, 0)
            crossings.append(WaterCrossing(deck, span, shapely.Polygon(), 1))
        source = SimpleNamespace(
            height=lambda xy: np.ones(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=features,
        )
        meshes = assemble(source, 80, crossings=crossings)
        for x in (-10.01, 10.01):
            joined = support_height(meshes["sidewalk"], (x, -50)).max()
            self.assertAlmostEqual(joined, 1.6, delta=0.002)
            unchanged = support_height(meshes["sidewalk"], (x, 50)).max()
            self.assertAlmostEqual(unchanged, 1.0)

    def test_connected_footbridge_without_outline_has_its_own_deck(self):
        tags = {
            "class": "path",
            "subclass": "footway",
            "surface": "cobblestone",
            "width": "1.2",
        }
        route = LineString([(-16, 0), (16, 0)])
        water = box(-16.4, -50, 16.4, 50)
        height = lambda xy: 2 - 0.3 * np.maximum(14 - abs(xy[:, 0]), 0)
        features = [
            ("water", water, {}),
            ("transportation", route, tags | {"brunnel": "bridge"}),
            ("transportation", LineString([(-55, 0), (-16, 0)]), tags),
            ("transportation", LineString([(16, 0), (55, 0)]), tags),
        ]
        extent = box(-50, -50, 50, 50)
        self.assertEqual(
            list(plan_water_crossings(features[:-1], extent, water, height)), []
        )
        source = SimpleNamespace(
            height=height,
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=features,
        )
        meshes = assemble(source, 50)
        for x in (-17.01, -16.55, -16.2, -15.99, 0, 15.99, 16.2, 16.55, 17.01):
            self.assertAlmostEqual(support_height(meshes["paving"], (x, 0)).max(), 2)
            self.assertAlmostEqual(support_height(meshes["paving"], (x, 0.55)).max(), 2)
            self.assertEqual(len(support_height(meshes["paving"], (x, 0.8))), 0)
        # Both landings extend a metre to dry ground, giving a 34 m span.
        for x in (-16.2, 0, 16.2):
            self.assertAlmostEqual(
                support_height(meshes["bridge deck"], (x, 0)).max(), 2 - 34 / 40
            )

    def test_cropped_bridge_recovers_only_the_matching_far_bank(self):
        water = box(-10, -20, 10, 20)
        crop = box(-25, -20, 2, 20)
        road = {"class": "minor"}
        walk = {"class": "path", "subclass": "footway"}

        def leg(start, end, tags):
            return ("transportation", LineString([(start, 0), (end, 0)]), tags)

        def plan(tags, context):
            return list(
                plan_water_crossings(
                    [leg(-30, -12, tags), leg(-12, 12, tags | {"brunnel": "bridge"})],
                    crop,
                    water,
                    lambda xy: np.ones(len(xy)),
                    bank_context=lambda: context,
                )
            )

        for tags, other in ((road, walk), (walk, road)):
            with self.subTest(mode=tags["class"]):
                unrelated = [
                    leg(12, 30, other),
                    leg(13, 30, tags),
                    leg(12, 30, tags | {"brunnel": "tunnel"}),
                ]
                self.assertEqual(plan(tags, unrelated), [])
                bank = leg(12, 30, tags)
                (crossing,) = plan(tags, [*unrelated, bank])
                self.assertEqual(crossing.route_context, (bank,))

    def test_guard_leaves_oblique_walk_exit_open_on_the_joined_bank(self):
        tags = {"class": "path", "subclass": "footway"}
        water = box(-5, -20, 5, 20)
        exit_path = LineString([(4, 0), (12, 4)])
        features = [
            ("transportation", LineString([(-12, 0), (-6, 0)]), tags),
            (
                "transportation",
                LineString([(-6, 0), (4, 0)]),
                tags | {"brunnel": "bridge"},
            ),
            ("transportation", exit_path, tags),
        ]
        (deck,) = plan_water_crossings(
            features, box(-10, -10, 10, 10), water, lambda xy: np.zeros(len(xy))
        )
        bank = BridgeJunction(box(5, -10, 10, 10), None)
        (opened,) = bank_walk_openings(features, [deck], [bank], {id(deck.span)})
        guards = list(
            guard_segments(deck.footprint, None, [opened.bank_contact], water)
        )
        self.assertTrue(guards)
        self.assertGreater(shapely.union_all(guards).distance(exit_path), 0.6)

    def _tram_crossing(self, roads=(), *, covered=False):
        water = box(-20, -60, 20, 60).union(box(20, -4, 22.5, -2))
        tram = {"class": "transit", "subclass": "tram"}
        river = {"class": "river"}
        if covered:
            river["brunnel"] = "tunnel"
        features = [("water", water, river)]
        for y, tags in ((0, {"class": "service"}), (-1.5, tram), (1.5, tram), *roads):
            for a, b in ((-60, -22), (-22, 22), (22, 60)):
                features.append(
                    (
                        "transportation",
                        LineString([(a, y), (b, y)]),
                        tags | {"brunnel": "bridge"} if a == -22 else tags,
                    )
                )
        source = SimpleNamespace(
            height=lambda xy: np.full(len(xy), 2.0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=features,
        )
        return assemble(
            source, 60, water_plan=None if covered else [WaterBody(water, 1.2)]
        )

    def test_covered_river_keeps_trams_at_street_level_without_surface_water(self):
        meshes = self._tram_crossing(covered=True)
        self.assertNotIn("water", meshes)
        heads = indexed_surface_elevations(meshes["rail head"])
        run = np.arange(-25, 25, 0.1)
        for y in (-1.5, 1.5):
            for side in (-1, 1):
                offset = y + side * RAIL_HEAD_SPACING_M / 2
                z = heads(np.c_[run, np.full_like(run, offset)])
                np.testing.assert_allclose(z, 2 + RAIL_HEAD_RISE_M, atol=0.002)

    def test_inferred_service_bridge_carries_both_tram_tracks_between_banks(self):
        meshes = self._tram_crossing()
        heads = indexed_surface_elevations(meshes["rail head"])
        x = np.linspace(-26, 26, 521)
        for y in (-1.5, 1.5):
            for side in (-1, 1):
                offset = y + side * RAIL_HEAD_SPACING_M / 2
                self.assertTrue(
                    np.isfinite(heads(np.c_[x, np.full_like(x, offset)])).all()
                )

    def test_parallel_carriageways_share_tram_span_without_interior_guards(self):
        road = {"class": "tertiary"}
        meshes = self._tram_crossing(((-5, road), (5, road)))
        surface = indexed_surface_elevations(meshes["road"])
        x = np.linspace(-26, 26, 521)
        for y in (-7, -5, -3, 3, 5, 7):
            z = surface(np.c_[x, np.full_like(x, y)])
            self.assertTrue(np.isfinite(z).all())
        guards, faces = meshes["bridge metal"]
        deck = support_height(meshes["road"], (0, 5)).max()
        above = faces[guards[faces, 2].max(axis=1) > deck]
        panels = shapely.polygons(guards[above, :2])
        self.assertFalse(shapely.intersects(panels, box(-25, -7, 25, 7)).any())

    def test_road_axis_spans_offset_shore_with_paved_contacts_and_clearance(self):
        water = box(-20, -140, 22.25, 140)
        service = {"class": "service"}
        route = LineString([(-22, 0), (22, 0)])
        source = SimpleNamespace(
            height=lambda xy: np.where(np.abs(xy[:, 0]) > 20, 1.0, -2.0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", water, {}),
                ("transportation", route, service | {"brunnel": "bridge"}),
                ("transportation", LineString([(-140, 0), (-22, 0)]), service),
                ("transportation", LineString([(22, 0), (140, 0)]), service),
            ],
        )
        lake = WaterBody(water, 1.2)
        meshes = assemble(source, 140, water_plan=[lake])
        road = indexed_surface_elevations(meshes["road"])
        x = np.linspace(-29, 29, 233)
        y = np.linspace(-1.65, 1.65, 7)
        xy = np.stack(np.meshgrid(x, y), axis=-1)
        z = road(xy.reshape(-1, 2)).reshape(len(y), len(x))
        self.assertTrue(np.isfinite(z).all())
        self.assertLess(np.max(abs(np.diff(z, axis=1))) / (x[1] - x[0]), 0.09)
        mid = (0.0, 0.0)
        soffit = support_height(meshes["bridge deck"], mid).max()
        self.assertAlmostEqual(
            soffit - support_height(meshes["water"], mid).max(), 0.6, delta=1e-5
        )
        guards, faces = meshes["bridge metal"]
        panels = shapely.polygons(np.asarray(guards)[faces, :2])
        self.assertEqual(
            shapely.area(shapely.intersection(panels, box(-15, -1.7, 15, 1.7))).sum(), 0
        )

        ferry = (
            "transportation",
            LineString([(0, -130), (0, 130)]),
            {"class": "ferry"},
        )
        blocked = plan_water_crossings(
            [*source.features, ferry], box(-140, -140, 140, 140), water, source.height
        )
        self.assertEqual(list(blocked), [])

        source.features.pop()
        disconnected = assemble(source, 140, water_plan=[lake])
        self.assertNotIn("bridge deck", disconnected)
        self.assertEqual(support_height(disconnected["road"], mid).size, 0)

    def test_axis_only_raceway_can_carry_explicit_lane_markings(self):
        water = box(-13, -55, 13, 55)
        road = {"class": "raceway", "oneway": 1, "lanes": "2", "surface": "paved"}
        features = [
            ("transportation", LineString([(a, 0), (b, 0)]), tags)
            for a, b, tags in (
                (-85, -18, road),
                (-18, 18, road | {"brunnel": "bridge"}),
                (18, 85, road),
            )
        ]
        base = lambda xy: np.full(len(xy), 2.0)
        (span,) = plan_water_crossings(features, box(-90, -90, 90, 90), water, base)
        meshes = MeshBuffers()
        draw_water_crossings(meshes, (span,), water, base)
        paint = indexed_surface_elevations(meshes["pavement paint"])
        asphalt = indexed_surface_elevations(meshes["road"])
        probes = [[-8, 0], [-5, -2.55], [-5, 2.55]]
        np.testing.assert_allclose(paint(probes) - asphalt(probes), 0.008)
        self.assertFalse(np.isfinite(paint([[-5, 0]])).any())

    def test_axis_bridge_keeps_both_lane_edges_level_at_an_oblique_approach(self):
        water = Polygon([(-35, -100), (34, -100), (30, 100), (-32, 100)])
        road = {"class": "service"}
        axis = LineString([(-34, 0), (34, 0)])
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", axis, road | {"brunnel": "bridge"}),
                ("transportation", LineString([(-98, -15), (-45, -2), (-34, 0)]), road),
                ("transportation", LineString([(34, 0), (48, -0.5), (98, -4)]), road),
            ],
        )
        scene = assemble(source, 100, water_plan=[WaterBody(water, 0.35)])
        pavement = indexed_surface_elevations(scene["road"])
        x, y = np.meshgrid(np.linspace(-35.5, -31.5, 81), np.linspace(-1.35, 1.35, 9))
        heights = pavement(np.c_[x.ravel(), y.ravel()]).reshape(x.shape)
        self.assertTrue(np.isfinite(heights).all())
        self.assertLessEqual(np.max(np.abs(np.diff(heights))) / 0.05, 0.171)

    def test_guard_water_keeps_holes_near_contacts_and_input_order(self):
        deck = box(-10, -4, 10, 4)
        east = box(10.000001, -2, 12, 2)
        west = box(-15, -7, -5, 7).difference(box(-11, -1, -9, 1))
        remote = [box(x, 0, x + 1, 1) for x in range(30, 64, 2)]
        water = shapely.MultiPolygon([east, *remote, west])
        select = _guard_water(water)
        nearby = select(deck)
        self.assertEqual(list(nearby.geoms), [east, west])
        self.assertIsNone(select(box(0, 30, 2, 32)))
        self.assertEqual(select(remote[0]), remote[0])
        self.assertIs(select(shapely.set_precision(deck, .1)), water)
        fixed = shapely.set_precision(water, .1)
        self.assertIs(_guard_water(fixed)(deck), fixed)
        for lane in (None, box(-11, -1.5, 11, 1.5)):
            def rails(area, lane=lane):
                return list(guard_segments(deck, (1, 0), (), area, carriageway=lane))

            self.assertEqual(rails(nearby), rails(water))

    def test_wet_transverse_deck_edge_keeps_the_mapped_gate_open(self):
        deck = shapely.orient_polygons(box(-10, -4, 10, 4))
        water = box(-1, -7, 17, 7)
        entrance = box(9, -0.9, 11, 0.9)
        guards = shapely.union_all(
            list(guard_segments(deck, (1, 0), [entrance], water))
        )
        self.assertAlmostEqual(
            guards.intersection(LineString([(10, -4), (10, 4)])).length, 6.2, places=4
        )
        self.assertTrue(guards.intersection(entrance).is_empty)
        self.assertEqual(
            guards.intersection(LineString([(-10, -4), (-10, 4)])).length, 0
        )
        lane = box(-10, -2.5, 10, 2.5)
        road_guards = shapely.union_all(
            list(guard_segments(deck, (1, 0), [entrance], water, carriageway=lane))
        )
        self.assertTrue(road_guards.intersection(lane).is_empty)

    def test_mapped_road_bridge_carries_both_sidewalks_to_their_landings(self):
        water = box(-16, -30, 16, 30)
        bridge = {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.full(len(xy), 2.0),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", box(-20, -7, 20, 7), bridge | {"class": "bridge"}),
            ],
        )
        footway = {"class": "path", "subclass": "footway"}
        routes = [
            (0, 20, {"class": "primary"}),
            (-5, 21, footway | {"width": "2.4 m"}),
            (5, 21, footway | {"width": "1.0"}),
        ]
        routes.append((6.3, 21, footway | {"foot": "private"}))
        for offset, mouth, tags in routes:
            for start, end, extra in (
                (-mouth, mouth, bridge),
                (-36, -mouth, {}),
                (mouth, 36, {}),
            ):
                source.features.append(
                    (
                        "transportation",
                        LineString([(start, offset), (end, offset)]),
                        tags | extra,
                    )
                )
        model = assemble(source, 42, water_plan=[WaterBody(water, 0.0)])
        x = np.linspace(-22.8, 22.8, 191)
        sidewalk = indexed_surface_elevations(model["sidewalk"])
        for side, lateral in ((-5, 1.1), (5, 0.4)):
            xy = np.stack(
                np.meshgrid(x, [side - lateral, side, side + lateral]), axis=-1
            )
            heights = sidewalk(xy.reshape(-1, 2)).reshape(3, -1)
            np.testing.assert_allclose(heights, 2.0, atol=1e-6)
        self.assertFalse(np.isfinite(sidewalk(np.c_[x, np.full(len(x), 4.25)])).any())
        self.assertFalse(np.isfinite(sidewalk([[0, 0], [0, 6.3]])).any())
        road = indexed_surface_elevations(model["road"])
        np.testing.assert_allclose(road(np.c_[x, np.zeros(len(x))]), 2.0, atol=1e-6)

    def test_sidewalk_grade_limit_follows_the_mapped_turn_at_a_bridgehead(self):
        water = box(-16, -30, 16, 30)
        bridge = {"brunnel": "bridge", "layer": 1}
        footway = {"class": "path", "subclass": "footway"}
        road = {"class": "primary"}
        approach = LineString([(21, 5), (27, 19), (39, 24)])
        source = SimpleNamespace(
            height=lambda xy: (
                2.0
                + 0.20
                * np.clip(xy[:, 1] - 11, 0, 8)
                * np.clip((xy[:, 0] - 21) / 4, 0, 1)
            ),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                ("water", water, {}),
                ("transportation", box(-20, -7, 20, 7), bridge | {"class": "bridge"}),
                ("transportation", LineString([(-20, 0), (20, 0)]), road | bridge),
                ("transportation", LineString([(-36, 0), (-20, 0)]), road),
                ("transportation", LineString([(20, 0), (36, 0)]), road),
                ("transportation", LineString([(-21, 5), (21, 5)]), footway | bridge),
                ("transportation", LineString([(-36, 5), (-21, 5)]), footway),
                ("transportation", approach, footway),
            ],
        )
        model = assemble(source, 45, water_plan=[WaterBody(water, 0.0)])
        sidewalk = indexed_surface_elevations(model["sidewalk"])
        distance = np.linspace(3, 14, 111)
        for offset in (-0.6, 0, 0.6):
            trace = shapely.offset_curve(approach, offset)
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(trace, distance)
            )
            z = sidewalk(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(np.abs(np.diff(z)).max() / 0.10, 0.08001)

    def test_pedestrian_polygons_keep_their_deck_without_using_a_lower_plaza(self):
        deck = box(-10, -4, 10, 4)
        path = LineString([(-10, 0), (10, 0)])
        paved = box(-10, -4, 10, -1)
        lower = box(-15, -1, 15, 4)
        tags = {"class": "path", "subclass": "pedestrian"}
        features = [
            (
                "transportation",
                deck,
                {"class": "bridge", "brunnel": "bridge", "layer": 1},
            ),
            ("transportation", path, tags | {"brunnel": "bridge", "layer": 1}),
            ("transportation", paved, tags),
            ("transportation", lower, tags | {"layer": 0}),
        ]
        (crossing,) = plan_water_crossings(
            features,
            box(-20, -20, 20, 20),
            box(-8, -20, 8, 20),
            lambda xy: np.zeros(len(xy)),
        )
        self.assertTrue(crossing.pedestrian_paving.equals(paved))
        self.assertTrue(crossing.pavement.is_empty)

    def test_unfitted_lower_walk_does_not_cover_the_upper_carriageway(self):
        deck = box(-20, -5, 20, 5)
        road = box(-20, -3, 20, 3)
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 1, 0)
        source = SimpleNamespace(
            height=lambda xy: np.ones(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", box(-16, -10, 16, 10), {}),
                (
                    "transportation",
                    LineString([(0, -25), (0, 25)]),
                    {"class": "path", "brunnel": "bridge", "layer": 1},
                ),
            ],
        )
        meshes = assemble(source, 40, crossings=[WaterCrossing(deck, span, road, 2)])
        self.assertAlmostEqual(support_height(meshes["road"], (0, 0)).max(), 1)
        self.assertEqual(support_height(meshes["sidewalk"], (0, 0)).size, 0)
        self.assertGreater(support_height(meshes["sidewalk"], (0, 15)).size, 0)

    def test_mapped_transport_crosses_a_short_gap_between_deck_and_bank(self):
        deck = box(-20, -5, 20, 5)
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 1.2, 0)
        line = LineString([(-20.4, 0), (20.3, 0)])
        unrelated = LineString([(65, 35), (130, 35)])
        roles = (
            (
                {"class": "path", "subclass": "pedestrian", "surface": "paved"},
                0.9,
                "bridge deck",
                "paving",
            ),
            ({"class": "secondary"}, 3.25, "road", "road"),
        )
        for tags, half_width, deck_material, approach_material in roles:
            with self.subTest(kind=tags["class"]):
                pavement = (
                    deck.difference(deck)
                    if tags["class"] == "path"
                    else line.buffer(half_width, cap_style="flat").intersection(deck)
                )
                crossing = WaterCrossing(deck, span, pavement, 1)
                source = SimpleNamespace(
                    height=lambda xy: np.where(abs(xy[:, 0]) < 12, -2, 0.4),
                    datum=0,
                    lat=0,
                    lon=0,
                    metres=np.array([111000.0, 111000.0]),
                    features=[
                        ("water", box(-12, -150, 20.25, 150), {}),
                        (
                            "transportation",
                            MultiLineString([unrelated, line]),
                            tags | {"brunnel": "bridge", "layer": 1},
                        ),
                        (
                            "transportation",
                            LineString([(-120, 0), (-20.4, 0)]),
                            tags,
                        ),
                        ("transportation", LineString([(20.3, 0), (120, 0)]), tags),
                    ],
                )
                # The bank and deck use the same metal. Bound the deck
                # separately and check the entire opening after both draws.
                deck_metal = []

                def draw(meshes, *args, vertices=deck_metal, **kwargs):
                    start = len(meshes.get("bridge metal", ((), ()))[0])
                    result = draw_water_crossings(meshes, *args, **kwargs)
                    vertices.extend(meshes["bridge metal"][0][start:])
                    return result

                with patch("outshine.world.mesh.draw_water_crossings", draw):
                    mesh = assemble(source, 150, crossings=[crossing])
                width = half_width - 0.1
                for edge, sign in ((-20.0, -1), (20.0 + half_width, 1)):
                    surface = deck_material if sign < 0 else approach_material
                    for y in np.linspace(-width, width, 9):
                        deck_top = support_height(
                            mesh[surface], (edge - sign * 0.02, y)
                        ).max()
                        xy = edge + sign * 0.02, y
                        bank = support_height(mesh[approach_material], xy)
                        self.assertLess(abs(deck_top - bank.max()), 0.005)
                        if deck_material == "road":
                            self.assertLess(np.ptp(bank), 0.005)
                fallback = "sidewalk" if tags["class"] == "path" else "road"
                far = support_height(mesh[fallback], (80, 35))
                self.assertGreater(far.size, 0)
                self.assertLess(np.asarray(deck_metal)[:, 0].max(), 20.05)
                rails, faces = mesh["bridge metal"]
                metal = shapely.convex_hull(shapely.multipoints(rails[faces, :2]))
                opening = box(20.0, -width, 20.3, width)
                self.assertFalse(shapely.intersects(metal, opening).any())

    def test_unfitted_road_bridge_does_not_join_the_road_below(self):
        crossing = LineString([(0, -24), (0, 24)])
        separate = LineString([(14, -24), (14, -12)])
        bridge = {"brunnel": "bridge", "layer": 1}
        source = SimpleNamespace(
            height=lambda xy: np.ones(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[
                (
                    "transportation",
                    LineString([(-36, 0), (36, 0)]),
                    {"class": "primary"},
                ),
                (
                    "transportation",
                    MultiLineString([crossing, separate]),
                    bridge | {"class": "secondary"},
                ),
                ("transportation", box(-6, -23, 6, 23), bridge | {"class": "bridge"}),
            ],
        )
        model = assemble(source, 42)
        road = indexed_surface_elevations(model["road"])
        self.assertTrue(np.isfinite(road([[-12, 0], [0, 0], [12, 0], [14, -18]])).all())
        self.assertFalse(np.isfinite(road([[0, -12], [0, 12], [5, 12]])).any())
        [gap] = model.architecture.road_crossing_gaps
        self.assertEqual(gap.layer, 1)
        self.assertTrue(gap.axis.equals(crossing))
        self.assertEqual(gap.crossings, shapely.Point(0, 0))

    def test_tagged_road_fragment_uses_the_fitted_bank_surface(self):
        deck = box(-20, -5, 20, 5)
        carriageway = LineString([(-20.4, 0), (20.3, 0)])
        water = box(-16, -150, 16, 150)
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 1.2, 0.01)
        crossing = WaterCrossing(
            deck, span, carriageway.buffer(2).intersection(deck), 1
        )
        source = SimpleNamespace(
            height=lambda xy: 1.60 + 0.012 * xy[:, 0] + 0.002 * xy[:, 1],
            datum=0,
            lat=0,
            lon=0,
            metres=np.array([111000.0, 111000.0]),
            features=[
                ("water", water, {}),
                (
                    "transportation",
                    carriageway,
                    {"class": "secondary", "brunnel": "bridge", "layer": 1},
                ),
                (
                    "transportation",
                    LineString([(-20.4, 0), (-130, 0)]),
                    {"class": "secondary"},
                ),
                (
                    "transportation",
                    LineString([(20.3, 0), (130, 0)]),
                    {"class": "secondary"},
                ),
                (
                    "transportation",
                    LineString([(-20, -1), (20, -1)]),
                    {
                        "class": "transit",
                        "subclass": "tram",
                        "brunnel": "bridge",
                        "layer": 1,
                    },
                ),
            ],
        )
        for points in ([(-130, -1), (-20, -1)], [(20, -1), (130, -1)]):
            source.features.append(
                (
                    "transportation",
                    LineString(points),
                    {"class": "transit", "subclass": "tram"},
                )
            )
        mesh = assemble(
            source, 150, crossings=[crossing], water_plan=[WaterBody(water, 0.1)]
        )
        vertices, faces = mesh["bridge deck"]
        triangles = np.asarray(vertices)[faces]
        for x in (-20.0, 20.0):
            left = support_height(mesh["road"], (x - 0.02, 0)).max()
            right = support_height(mesh["road"], (x + 0.02, 0)).max()
            self.assertLess(abs(left - right), 0.005)
            self.assertAlmostEqual(
                (left + right) / 2, span.height(np.array([x, 0])), places=2
            )
            mouth = triangles[np.isclose(triangles[:, :, 0], x, atol=1e-6).all(axis=1)]
            self.assertGreater(len(mouth), 0)
            self.assertLessEqual(
                mouth[:, :, 2].max(), span.height(np.array([x, 0])) + 1e-6
            )
            centre = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
            for y in (-1 - centre, -1 + centre):
                for sample in (x - 0.02, x + 0.02):
                    xy = (sample, y)
                    rail = support_height(mesh["rail head"], xy).max()
                    road = support_height(mesh["road"], xy).max()
                    self.assertAlmostEqual(rail - road, RAIL_HEAD_RISE_M, places=5)

    def test_curved_tram_bridge_carries_both_tracks_and_side_paths(self):
        course = LineString([(-78, 0), (-34, 29), (35, 29), (78, 0)])
        outline = course.buffer(6.2, cap_style="flat", quad_segs=2)
        water = box(-24, -100, 24, 100)
        bridge = {"brunnel": "bridge", "layer": 1}
        tram = {"class": "transit", "subclass": "tram"}
        walk = {"class": "path", "subclass": "footway", "surface": "paved"}
        cycle = {"class": "path", "subclass": "cycleway", "surface": "paving_stones"}
        features = [
            ("water", water, {}),
            ("transportation", outline, bridge | {"class": "bridge", "id": 71}),
        ]
        approaches = []
        for offset, tags in ((-4.5, cycle), (-1.6, tram), (1.6, tram), (4.5, walk)):
            path = course.offset_curve(offset, quad_segs=2)
            features.append(("transportation", path, bridge | tags))
            xy = np.asarray(path.coords)
            for end, near in ((xy[0], xy[1]), (xy[-1], xy[-2])):
                direction = end - near
                outside = end + direction * (70 / np.linalg.norm(direction))
                approaches.append(("transportation", LineString([end, outside]), tags))
        elevation = lambda xy: 4.9 + 0.003 * xy[:, 0]
        source = SimpleNamespace(
            height=elevation,
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[*features, *approaches],
        )
        extent = box(-155, -155, 155, 155)
        (crossing,) = plan_water_crossings(source.features, extent, water, elevation)
        self.assertIsNotNone(crossing.axis)
        self.assertEqual(crossing.outline_id, 71)
        world = assemble(source, 155, water_plan=[WaterBody(water, 0)])
        rail = indexed_surface_elevations(world["rail head"])
        z = rail(
            [
                [0, 29 + offset + side * RAIL_HEAD_SPACING_M / 2]
                for offset in (-1.6, 1.6)
                for side in (-1, 1)
            ]
        )
        self.assertTrue(np.isfinite(z).all())
        sidewalk = indexed_surface_elevations(world["sidewalk"])
        paving = indexed_surface_elevations(world["paving"])
        np.testing.assert_allclose(
            sidewalk([[0, 33.5]]), z.mean() - RAIL_HEAD_RISE_M, atol=0.01
        )
        np.testing.assert_allclose(
            paving([[0, 24.5]]), z.mean() - RAIL_HEAD_RISE_M, atol=0.01
        )
        unconnected = [*features, *(row for row in approaches if row[2] != tram)]
        self.assertEqual(
            list(plan_water_crossings(unconnected, extent, water, elevation)), []
        )
        (recovered,) = plan_water_crossings(
            unconnected, extent, water, elevation, tram_context=lambda: approaches
        )
        self.assertEqual(recovered.axis, crossing.axis)
        np.testing.assert_allclose(
            recovered.span.height(recovered.axis.coords),
            crossing.span.height(crossing.axis.coords),
        )

    def mixed_tram_bridge(self):
        radius = 165
        water = box(-15, -radius, 15, radius)
        deck = box(-20, -6, 20, 9)
        span = WaterSpan(np.array([-20, 0]), np.array([1, 0]), 40, 2.5, 0)
        crossing = WaterCrossing(deck, span, box(-20, -3.25, 20, 3.25), 1)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            datum=0,
            lat=0,
            lon=0,
            metres=np.full(2, 111000.0),
            features=[("water", water, {})],
        )
        for y, tags in (
            (0, {"class": "secondary"}),
            (6, {"class": "transit", "subclass": "tram"}),
        ):
            source.features.extend(
                ("transportation", LineString([(a, y), (b, y)]), properties)
                for a, b, properties in (
                    (-radius, -20, tags),
                    (-20, 20, tags | {"brunnel": "bridge", "layer": 1}),
                    (20, radius, tags),
                )
            )
        source.street_tram_lines = tuple(
            line
            for _, line, tags in source.features
            if tags.get("subclass") == "tram" and not tags.get("brunnel")
        )
        return source, radius, crossing, water

    def test_unfitted_deck_cannot_cover_the_fitted_tram_approach(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        for identity, y in ((1, 6), (2, 13)):
            source.features.append(
                (
                    "transportation",
                    box(22, y - 1, 25, y + 1),
                    {
                        "class": "bridge",
                        "brunnel": "bridge",
                        "layer": 1,
                        "id": identity,
                    },
                )
            )
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        self.assertEqual(
            {cap.source_id for cap in world.architecture.rejected_bridge_caps}, {1}
        )

    def test_street_journey_has_both_wheel_grooves_up_to_the_bridge(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        source.street_tram_formation = TrackLayout(source.street_tram_lines, ())
        source.street_tram_route = ((40, 6), (20, 6))
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        stations = np.arange(20.01, 22, 0.01)
        for name, spacing in (
            ("rail head", RAIL_HEAD_SPACING_M),
            ("tram flangeway", RailRecipe().gauge_m - FLANGEWAY_WIDTH_M),
        ):
            elevation = indexed_surface_elevations(world[name])
            for side in (-1, 1):
                xy = np.column_stack(
                    (stations, np.full_like(stations, 6 + side * spacing / 2))
                )
                self.assertTrue(np.isfinite(elevation(xy)).all(), name)

    def test_journey_crosses_both_banks_with_open_grooves_and_raised_lead(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        west, _ = source.street_tram_lines
        east = LineString([(30, 6), (radius, 6)])
        tags = source.features.pop()[2]
        source.features.extend(
            [
                ("transportation", LineString([(20, 6), (30, 6)]), tags | {"layer": 1}),
                ("transportation", east, tags),
            ]
        )
        source.street_tram_formation = TrackLayout((west, east), ())
        source.street_tram_route = ((-40, 6), (40, 6))
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        heads = indexed_surface_elevations(world["rail head"])
        grooves = indexed_surface_elevations(world["tram flangeway"])
        road = indexed_surface_elevations(world["road"])
        stations = np.arange(-39.995, 40, 0.01)
        deck = abs(stations) < 20
        for side in (-1, 1):
            head = 6 + side * RAIL_HEAD_SPACING_M / 2
            slot = 6 + side * (RailRecipe().gauge_m - FLANGEWAY_WIDTH_M) / 2
            xy = np.c_[stations, np.full_like(stations, slot)]
            self.assertTrue(
                np.isfinite(heads(np.c_[stations, np.full_like(stations, head)])).all()
            )
            self.assertTrue(np.isfinite(grooves(xy)).all())
            np.testing.assert_allclose(
                grooves(xy[deck]), 2.5 - FLANGEWAY_DEPTH_M, atol=1e-6
            )
            self.assertFalse(np.isfinite(road(xy[deck])).any())
            # Vertical end walls are invisible to a height probe.
            rim = np.array(
                [[-20.01, -0.01], [20.01, -0.01], [20.01, 0.01], [-20.01, 0.01]]
            )
            floor = np.column_stack(
                (rim + [0, slot], np.full(4, 2.5 - FLANGEWAY_DEPTH_M / 2))
            )
            flange = ClearanceCut(floor[[[0, 1, 2], [0, 2, 3]]], FLANGEWAY_DEPTH_M)
            for name in ("bridge deck", "tram flangeway", "road", "rail head"):
                self.assertFalse(flange.intersects_surface(*world[name]), name)

    def test_oblique_street_joins_the_deck_on_a_routable_curve(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        west, _ = source.street_tram_lines
        east = LineString([(20, 6), (40, 3), (radius, 3)])
        source.features[-1] = ("transportation", east, source.features[-1][2])
        source.street_tram_formation = TrackLayout((west, east), ())
        source.street_tram_route = ((-30, 6), (30, 4.5))
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        ((_, course, link),) = water_tram_links(source.features, [crossing])
        self.assertGreater(link.length, 40)
        for name, spacing in (
            ("rail head", RAIL_HEAD_SPACING_M),
            ("tram flangeway", RailRecipe().gauge_m - FLANGEWAY_WIDTH_M),
        ):
            elevation = indexed_surface_elevations(world[name])
            for side in (-1, 1):
                axis = course.offset_curve(side * spacing / 2)
                start = axis.project(shapely.Point(20, 6))
                xy = shapely.get_coordinates(
                    axis.interpolate(start + np.arange(-12, 8, 0.01))
                )
                self.assertTrue(np.isfinite(elevation(xy)).all(), name)

    def test_tile_cut_on_a_bank_is_not_a_second_tram_exit(self):
        source, radius, crossing, _ = self.mixed_tram_bridge()
        tags = source.features.pop()[2]
        lead = [(20, 6), (30, 6), (40, 6)]
        whole = ("transportation", LineString([*lead, (radius, 6)]), tags)
        cut = ("transportation", LineString([*lead, (60, 6.18)]).reverse(), tags)
        for ends in ([cut, whole], [whole, cut]):
            ((_, course, _),) = water_tram_links(source.features + ends, [crossing])
            self.assertEqual(course.coords[-1], (radius, 6))
        branch = ("transportation", LineString([*lead, (60, 9)]), tags)
        self.assertFalse(
            list(water_tram_links(source.features + [whole, branch], [crossing]))
        )

    def test_bridge_curve_keeps_the_neighbouring_track_clear_in_either_order(self):
        source, radius, crossing, _ = self.mixed_tram_bridge()
        _, _, tags = source.features[-1]
        source.features[-1] = ("transportation", LineString([(20, 6), (40, 9)]), tags)
        neighbour = [
            ("transportation", LineString([(a, 3.9), (b, 3.9)]), properties)
            for a, b, properties in (
                (-radius, -20, tags),
                (-20, 20, tags | {"brunnel": "bridge", "layer": 1}),
                (20, radius, tags),
            )
        ]
        for features in (source.features + neighbour, neighbour + source.features):
            links = [line for _, _, line in water_tram_links(features, [crossing])]
            self.assertEqual(len(links), 2)
            self.assertAlmostEqual(links[0].distance(links[1]), 2.1)

    def test_bridge_spline_retains_exact_street_ports_after_rounding(self):
        source, _, crossing, _ = self.mixed_tram_bridge()
        rounded = LineString(
            [(np.nextafter(-20.0, 0), 6), (0, 6.1), (20, np.nextafter(6.0, 0))]
        )
        with patch(
            "outshine.architecture.transport.road_connection.spline_road_connection",
            return_value=rounded,
        ):
            ((_, course, link),) = water_tram_links(source.features, [crossing])
        self.assertEqual(link.coords[:], [(-20, 6), (0, 6.1), (20, 6)])
        self.assertEqual(course.coords[1:-1], link.coords[:])

    def test_bridge_course_follows_fitted_rails_in_both_bank_directions(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        east = LineString([(20, 6), (26, 6), (28, 6.15), (32, 6), (radius, 6)])
        west = LineString([(-x, y) for x, y in east.coords])
        axes = (east.reverse(), west)
        source.street_tram_formation = TrackLayout(axes, ())
        with patch(
            "outshine.world.mesh.draw_water_crossings", wraps=draw_water_crossings
        ) as draw:
            world = assemble(
                source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
            )
        (deck,) = draw.call_args.args[1]
        (course,) = deck.tram_courses
        self.assertEqual(course.coords[: len(west.coords)], west.reverse().coords[:])
        self.assertEqual(course.coords[-len(east.coords) :], east.coords[:])
        rails = indexed_surface_elevations(world["rail head"])
        for side in (-1, 1):
            line = course.offset_curve(side * RAIL_HEAD_SPACING_M / 2)
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    line, np.arange(radius - 34, radius + 34, 0.05)
                )
            )
            self.assertTrue(np.isfinite(rails(xy)).all())

    def test_bridge_lead_follows_only_a_complete_chain_through_turnouts(self):
        source, radius, crossing, _ = self.mixed_tram_bridge()
        stem = LineString([(20, 6), (26, 6), (32, 6.2)])
        through = LineString([(32, 6.2), (38, 6), (radius, 6)])
        branch = LineString([(32, 6.2), (40, 8), (radius, 20)])
        other = LineString([(32, 6.2), (40, 6.3), (radius, 6)])
        for axes, expected in (
            ((stem, through.reverse(), branch), stem.coords[:] + through.coords[1:]),
            (
                (branch.reverse(), through, stem.reverse()),
                stem.coords[:] + through.coords[1:],
            ),
            ((stem, branch), [(20, 6), (radius, 6)]),
            ((stem, through, other), [(20, 6), (radius, 6)]),
        ):
            ((_, course, _),) = water_tram_links(
                source.features, [crossing], street_axes=axes
            )
            self.assertEqual(course.coords[-len(expected) :], expected)

    def test_bridge_lead_rejects_ambiguous_or_unrelated_street_axes(self):
        source, radius, crossing, _ = self.mixed_tram_bridge()

        def bend(shift, end=radius):
            return LineString([(20, 6), (28, 6 + shift), (end, 6)])

        for axes in ((bend(0.1), bend(-0.1)), (bend(2),), (bend(0.1, 42),)):
            ((_, course, _),) = water_tram_links(
                source.features, [crossing], street_axes=axes
            )
            self.assertEqual(course.coords[-2:], [(20, 6), (radius, 6)])

    def test_fitted_street_bend_replaces_the_raw_bridge_approach(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        east = LineString(
            [(20, 6), (32, 6), (46, 6.5), (60, 6.5), (74, 6), (radius, 6)]
        )
        source.street_tram_lines = (source.street_tram_lines[0], east)
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        rails = indexed_surface_elevations(world["rail head"])
        for side in (-1, 1):
            offset = side * RAIL_HEAD_SPACING_M / 2
            self.assertFalse(np.isfinite(rails([[52, 6 + offset]])[0]))
            course = east.offset_curve(offset)
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(course, np.arange(0, 60, 0.05))
            )
            self.assertTrue(np.isfinite(rails(xy)).all())

    def test_tram_grade_follows_the_bend_out_of_the_bridge_approach(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        approach = LineString(
            [(20, 6), (28, 7), (35, 10), (41, 15), (46, 22), (49, 31), (49, 140)]
        )
        source.features[-1] = ("transportation", approach, source.features[-1][2])
        source.street_tram_lines = (source.street_tram_lines[0], approach)
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        rails = indexed_surface_elevations(world["rail head"])
        for side in (-1, 1):
            path = approach.offset_curve(side * RAIL_HEAD_SPACING_M / 2)
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(path, np.arange(2, 90, 0.05))
            )
            heights = rails(xy)
            self.assertTrue(np.isfinite(heights).all())
            self.assertLessEqual(
                abs(np.diff(heights)).max() / 0.05, TRAM_GRADE_LIMIT + 1e-6
            )

    def test_turnout_can_leave_the_tram_lane_inside_the_bridge_approach(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        west, east = source.street_tram_lines
        exit_track = LineString([west.coords[0], (-50, 6), (-41, 5), (-25, -3)])
        source.street_tram_formation = TrackLayout(
            (east,), (Turnout((0, 1, 2), west, exit_track),)
        )
        source.street_tram_route = (exit_track.coords[0], exit_track.coords[-1])
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        rails = indexed_surface_elevations(world["rail head"])
        outer = exit_track.offset_curve(-RAIL_HEAD_SPACING_M / 2)
        points = shapely.line_interpolate_point(outer, np.arange(110, 130, 0.01))
        self.assertTrue(np.isfinite(rails(shapely.get_coordinates(points))).all())

    def test_straight_road_deck_carries_tram_from_outside_the_crop(self):
        source, _, crossing, water = self.mixed_tram_bridge()
        source.features.append(
            (
                "transportation",
                crossing.footprint,
                {"class": "bridge", "layer": 1, "brunnel": "bridge"},
            )
        )
        west, east = source.street_tram_lines
        source.features = [row for row in source.features if row[1] != east]
        source.street_tram_lines = (west,)
        context = [("transportation", east, {"class": "transit", "subclass": "tram"})]
        (deck,) = plan_water_crossings(
            source.features,
            box(-50, -50, 10, 50),
            water,
            source.height,
            tram_context=lambda: context,
        )
        world = assemble(
            source, 50, crossings=[deck], water_plan=[WaterBody(water, -2)]
        )
        rails = indexed_surface_elevations(world["rail head"])
        for side in (-1, 1):
            run = np.arange(-21, 10, 0.1)
            samples = np.c_[run, np.full_like(run, 6 + side * RAIL_HEAD_SPACING_M / 2)]
            self.assertTrue(np.isfinite(rails(samples)).all())

    def test_separate_tram_lane_joins_both_mixed_deck_approaches(self):
        source, radius, crossing, water = self.mixed_tram_bridge()
        world = assemble(
            source, radius, crossings=[crossing], water_plan=[WaterBody(water, -1)]
        )
        rails = indexed_surface_elevations(world["rail head"])
        offset = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
        run = np.arange(1 - radius, radius, 0.1)
        for side in (-1, 1):
            samples = np.c_[run, np.full_like(run, 6 + side * offset)]
            self.assertTrue(np.isfinite(rails(samples)).all())
        x, y = np.meshgrid([-20.02, -19.98, 19.98, 20.02], [6 - offset, 6 + offset])
        head = rails(np.c_[x.ravel(), y.ravel()])
        np.testing.assert_allclose(head, 2.5 + RAIL_HEAD_RISE_M, atol=0.002)
