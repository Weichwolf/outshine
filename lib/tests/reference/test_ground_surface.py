import unittest
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import patch
from weakref import ref

import numpy as np
import shapely
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers, SurfaceDraw
from outshine.geometry.segment_crossings import (
    crossing_mask,
    segment_clearance,
    segment_distance,
    surface_part_kernel,
    triangle_parents,
)
from outshine.materials.aeolian_sand import (
    SAND_DETAIL,
    SAND_PROFILES,
    SAND_RUT_MATERIALS,
    SAND_WEAR_MATERIALS,
    SAND_WHEEL_WEAR,
)
from outshine.materials.detail_coordinates import DetailFrame
from outshine.materials.ground_detail import SURFACE_DETAIL, surface_detail_scale
from outshine.materials.palette import (
    GROUND_BLENDS,
    SECONDARY_GROUND_BLENDS,
    surface_properties,
)
from outshine.terrain.bank_cover import GRASS_BANK, draw_bank_cover
from outshine.terrain.coastal_granite import SHEETED_GRANITE
from outshine.terrain.coastal_stack import CoastalStack
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.forest_roadside import (
    FOREST_ROADSIDE,
    OCHRE_AGGREGATE,
    OCHRE_PAVEMENT_MARGIN,
    OCHRE_ROADSIDE,
    PAVEMENT_MARGIN,
    PAVEMENT_MARGIN_M,
    ROADSIDE_AGGREGATE,
    SHOULDER_WIDTH_M,
    WALK_DUST_FRACTION,
    WALK_DUST_MARGIN_M,
    WalkMargin,
    junction_margins,
    roadside_contacts,
)
from outshine.terrain.ground_surface import (
    DIRT_ROAD_SHOULDER_M,
    MEADOW_MARGIN_M,
    ROAD_WIDTH,
    TRAIL_SHOULDER_M,
    _crossing_cuts,
    _crossing_faces,
    _cut_boundaries,
    _face_components,
    _fixed_labels,
    _label_centres,
    _route_nodes,
    _terminal_cuts,
    _walk_crossing,
    _walk_cut_unions,
    at_grade_routes,
    at_grade_width,
    carriageway_footprint,
    dirt_road_weights,
    forest_trail_edges,
    ground_heights,
    indexed_surface_elevations,
    margin_weights,
    partition_ground,
    partition_triangles,
    stair_soil_edges,
    surface_elevations,
    surface_labels,
    trim_walk_terrain_edges,
)
from outshine.terrain.land_cover import cover_material
from outshine.terrain.lattice import corridor_lattice, lattice, terrain_height
from outshine.terrain.native_tracks import (
    DRY_ROAD_MATERIALS,
    NATIVE_ROAD,
    NATIVE_TREAD,
    TYRE_OFFSET_M,
    NativeTracks,
    native_tracks,
)
from outshine.terrain.natural_substrate import SUBSTRATE_SURFACES
from outshine.terrain.open_trails import (
    OBSERVED_GRAVEL_TRAIL,
    OPEN_SOIL_FOOTPATH,
    ROCKY_TRAIL_SURFACES,
    TRAIL_BLEND_TARGETS,
    TRAIL_TREAD_OFFSET_M,
    TrailObservation,
    gravel_trail_draws,
    observed_trail_finishes,
    paired_trails,
)
from outshine.terrain.sand_erosion import exposed_clay_weights, sand_scarp_relief
from outshine.terrain.sandstone import (
    PENINSULA_SANDSTONE_UNIT,
    TAMALA_UNIT,
    TUMBLAGOODA_UNIT,
)
from outshine.terrain.sandstone_relief import (
    CLIFF_LIMIT_M,
    SandstoneCliffs,
    bed_recess,
    bedding_relief,
    cliff_displacement,
    coastal_bluff_rise,
    coastal_cliff_displacement,
    coastal_strata,
    peninsula_sandstone_relief,
)
from outshine.terrain.stone_treads import tread_sediment_weight
from outshine.terrain.support_products import SupportProducts
from outshine.terrain.surface_relief import indexed_boundary_distance
from outshine.terrain.volcanic import (
    BASALT_FORM,
    BASALT_GROUND,
    PAHOEHOE_FORM,
    PAHOEHOE_GROUND,
    VOLCANIC_SURFACES,
)
from outshine.terrain.window_join import (
    join_ground_window,
    snap_stations,
    split_candidates,
)
from outshine.vegetation.woodland import woodland_surface
from outshine.water.shore_grade import CONTACT_TOLERANCE_M, shore_grade
from outshine.water.shore_mesh import dry_shore_edges, join_water_window
from outshine.water.water_surface import WaterBody
from outshine.world.geometry_products import LocalGeometry
from outshine.world.ground_contacts import _grade_terrain
from outshine.world.mesh import assemble
from outshine.world.regional import (
    REGIONAL_CODES,
    REGIONAL_LAND,
    _compact_decks,
    batch_regional_water,
    class_fields,
    join_horizon_ground,
    join_regional_tiles,
    partition_bank_cover,
    tile_surface,
)
from outshine.world.scene import SceneView
from outshine.world.view import support_height
from shapely.affinity import translate
from shapely.geometry import LineString, Point, Polygon, box


class GroundSurfaceTest(unittest.TestCase):
    def test_sparse_floor_batches_keep_corner_fields_and_draw_order(self):
        view = object.__new__(SceneView)
        view.local = None
        view.source = SimpleNamespace(metres=np.ones(2), lon=0., lat=0.)
        calls = []

        def light(xy):
            calls.append((len(xy), xy.dtype))
            return xy[:, 0]

        view.open_ground_habitat = SimpleNamespace(field_key=None, canopy_light=light)
        substrate = SimpleNamespace(sample=lambda lat, lon: np.column_stack((lat, lon)))
        vertices = np.arange(300, dtype=float).reshape(-1, 3) / 300
        faces = np.array([[91, 2, 7], [2, 91, 5]])
        sparse = SurfaceDraw("ground", vertices, faces)
        smooth = sparse._replace(normals=np.ones_like(vertices))
        coated = sparse._replace(blend=vertices[:, 0])
        wood = SurfaceDraw("regional wood", vertices.astype("f4"), faces)
        draws = [sparse, coated, wood, smooth, sparse]
        result = list(view.shared_floor_draws(iter(draws), substrate))
        self.assertEqual(calls, [(100, np.float64), (4, np.float32)])
        self.assertEqual(len(result[0].vertices), 4)
        self.assertIs(result[1], coated)
        self.assertIs(result[3].normals, smooth.normals)
        for draw, actual in zip(draws, result, strict=True):
            expected = view.inferred_substrate_draw(draw, substrate, shared_floor=True)
            self.assertEqual(actual.material, expected.material)
            for field in ("vertices", "blend"):
                np.testing.assert_array_equal(
                    getattr(actual, field)[actual.faces], getattr(expected, field)[expected.faces], strict=True,
                )

    def test_floor_batches_bound_small_patches_and_keep_large_cache_keys(self):
        view = object.__new__(SceneView)
        view.source = view.open_ground_habitat = object()
        faces = np.arange(2046).reshape(-1, 3)
        small = SurfaceDraw("forest floor", np.zeros((2047, 3)), faces)
        large = small._replace(vertices=np.zeros((2048, 3)))
        with (
            patch("outshine.world.scene.surface_weights") as large_sample,
            patch("outshine.vegetation.open_ground.surface_weights") as sample,
        ):
            sample.side_effect = large_sample.side_effect = lambda source, xy, *args: np.zeros((len(xy), 3))
            result = list(view.shared_floor_draws([small] * 9 + [large], object()))
        self.assertEqual([len(call.args[1]) for call in sample.call_args_list], [8 * 2047, 2047])
        self.assertEqual(len(large_sample.call_args.args[1]), 2048)
        self.assertIs(result[-1].vertices, large.vertices)

    def test_deferred_floor_preserves_eager_material_and_skips_preblended_draws(self):
        view = object.__new__(SceneView)
        view.local = None
        view.source = SimpleNamespace(metres=np.ones(2), lon=0., lat=0.)
        view.open_ground_habitat = SimpleNamespace(field_key=None, canopy_light=lambda xy: xy[:, 0])
        substrate = SimpleNamespace(sample=lambda lat, lon: np.column_stack((lat, lon)))
        vertices = np.arange(6300, dtype=float).reshape(-1, 3) / 6300
        faces = np.arange(len(vertices)).reshape(-1, 3)
        floor = SurfaceDraw("regional wood", vertices, faces)
        road = floor._replace(material="road")
        coated = floor._replace(blend=vertices[:, 0])
        small = floor._replace(vertices=vertices[:3], faces=faces[:1])
        draws = [road, small, floor, coated, floor._replace(material="ground")]
        expected = list(view.shared_floor_draws(draws, substrate))
        pending = {}
        view.natural_substrate = substrate
        with (
            patch("outshine.world.scene.surface_weights", side_effect=AssertionError),
            patch("outshine.world.scene.small_surface_weights", side_effect=AssertionError),
        ):
            actual = list(view.shared_floor_draws(draws, substrate, deferred_floor=pending))
        self.assertEqual(list(pending), [1, 2, 4])
        weights = dict(view.visible_floor_weights(pending))
        for i, (before, after) in enumerate(zip(expected, actual, strict=True)):
            self.assertEqual(after.material, before.material)
            self.assertIs(after.vertices, before.vertices)
            self.assertIs(after.faces, before.faces)
            if i in pending:
                self.assertIsNone(after.blend)
                np.testing.assert_array_equal(weights[i], before.blend, strict=True)
            elif before.blend is not None:
                np.testing.assert_array_equal(after.blend, before.blend, strict=True)

    def test_shared_bank_queries_keep_ties_misses_and_distinct_heights(self):
        water = (WaterBody(box(-10, -10, -1, 10), 1.), WaterBody(box(1, -10, 10, 10), 4.))
        shore = shore_grade(water, box(-20, -20, 20, 20), Polygon())
        source = SimpleNamespace(lon=0., lat=0., datum=0., metres=np.full(2, 111000.))
        corners = np.array([
            [0., 1., 8.], [60., 0., 3.], [.5, 3., 2.], [0., 1., 3.], [-1., 0., 8.],
        ])
        expected = shore.heights(source, corners)
        self.assertEqual(expected[1], 3.)
        self.assertNotEqual(expected[0], expected[3])
        order = np.random.default_rng(716).integers(len(corners), size=513)
        index, _ = shore.coast_segments
        with patch.object(index, "query_nearest", wraps=index.query_nearest) as query:
            actual = shore.heights(source, corners[order])
        self.assertEqual(len(query.call_args.args[0]), 4)
        np.testing.assert_allclose(actual, expected[order], atol=1e-12, rtol=0.)

    def test_sparse_ground_queries_keep_seam_probes_long_faces_and_stacked_supports(self):
        x, y = np.meshgrid(np.arange(66), np.arange(66))
        vertices = np.column_stack((x.ravel(), y.ravel(), (x + y).ravel())).astype(float)
        cells = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        cells = cells[~np.isin(cells % 66, [31, 32])]
        faces = cells[:, None] + [0, 1, 67, 66]
        gap = 4 * np.spacing(32.0)
        panels = [
            (0, 32 - gap, 100), (32 + gap, 64, 100), (0, 16, 80),
        ]
        extra = np.vstack([
            np.c_[shapely.get_coordinates(shapely.box(lo, 0, hi, 40))[:-1], np.full(4, z)]
            for lo, hi, z in panels
        ])
        faces = np.vstack((faces, len(vertices) + np.arange(len(extra)).reshape(-1, 4)))
        vertices = np.vstack((vertices, extra))
        probes = np.array([[0, 0], [32, 23], [44, 51], [64, 64], [32, 23], [12, -1]])
        mesh = vertices, faces
        triangles = faces[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        reference = indexed_surface_elevations((vertices, triangles))
        for xy in (probes, probes[1:2], probes[:0]):
            expected = reference(xy)
            np.testing.assert_array_equal(ground_heights([mesh], xy), expected)
            np.testing.assert_array_equal(surface_elevations((vertices, triangles), xy), expected)
        self.assertEqual(ground_heights([mesh], probes)[1], 100)
        # Larger stands use a point grid. Revisit the same edges and voids
        # among strict interiors and verify the original sample order.
        sites = np.vstack((probes, np.random.default_rng(19).uniform(-1., 66., (2048, 2)), probes))
        np.testing.assert_array_equal(ground_heights([mesh], sites), reference(sites))

    def test_stand_grid_keeps_highest_support_in_both_windings_with_tiny_slivers(self):
        x, y = np.meshgrid(np.arange(25), np.arange(25))
        points = np.column_stack((x.ravel(), y.ravel(), (x - y).ravel())).astype(float)
        cells = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = cells[:, None] + [0, 1, 25]
        sliver = np.array([[0., 0., 50.], [1., 0., 50.], [0., 1e-10, 50.]])
        upper = np.vstack((points + [0, 0, 3], sliver))
        top = np.vstack((faces[:, ::-1], len(points) + np.arange(3)))
        sites = np.random.default_rng(99).uniform(-1., 25., (3000, 2))
        sites[:3] = [[0.1, 1e-11], [0.6, 0.6], [0.75, 0.25]]
        expected = indexed_surface_elevations((upper, top))(sites)
        self.assertLess(expected[0], 4)
        self.assertTrue(np.isneginf(expected[1]))
        actual = ground_heights([(upper, top), (points, faces)], sites)
        np.testing.assert_array_equal(actual, expected)

    def test_stand_grid_uses_direct_interiors_and_bounds_dense_overlaps(self):
        x, y = np.meshgrid(np.arange(25), np.arange(25))
        vertices = np.column_stack((x.ravel(), y.ravel(), (x + y).ravel())).astype(float)
        cells = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = cells[:, None] + [0, 1, 25]
        sites = vertices[cells, :2] + [.25, .5]
        with patch(
            "outshine.terrain.ground_surface.indexed_surface_elevations",
            wraps=indexed_surface_elevations,
        ) as indexed:
            heights = ground_heights([(vertices, faces)], sites)
            np.testing.assert_array_equal(heights, sites.sum(axis=1))
            indexed.assert_not_called()
            # Every face spans the same point. Bound candidate expansion
            # before falling back to an exact triangle index.
            stack = np.repeat(faces[:1], 1024, axis=0)
            probes = np.repeat(sites[:1], 513, axis=0)
            result = ground_heights([(vertices, stack)], probes)
            np.testing.assert_array_equal(result, np.full(len(probes), .75))
            indexed.assert_called_once()

    def test_fitted_paving_requires_opposite_support_at_the_same_level(self):
        points = np.array([[0, -0.5], [0, 0], [0, 0.5]])
        faces = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]])

        def crossing(gap, step=0):
            left = shapely.get_coordinates(shapely.box(-1, -1, -gap / 2, 1))[:-1]
            right = shapely.get_coordinates(shapely.box(gap / 2, -1, 1, 1))[:-1]
            xy = np.vstack((left, right))
            z = 2 + 0.04 * xy[:, 0] + step * (xy[:, 0] > 0)
            return np.c_[xy, z], faces

        snapped = crossing(1e-6)
        self.assertTrue(np.isneginf(indexed_surface_elevations(snapped)(points)).all())
        fit = indexed_surface_elevations(snapped, fitted_seams=True)
        np.testing.assert_allclose(fit(points), 2)
        self.assertTrue(np.isneginf(fit(points, ceiling=1)).all())
        # Neither cardinal axis reaches both panels after rotating this joint.
        vertices, _ = crossing(1.8e-6)
        rotation = np.array([[1, 1], [-1, 1]]) / np.sqrt(2)
        vertices[:, :2] = vertices[:, :2] @ rotation
        oblique = indexed_surface_elevations((vertices, faces), fitted_seams=True)
        np.testing.assert_allclose(oblique(points @ rotation), 2)
        edge = snapped[0], faces[:2]
        for mesh in (edge, crossing(1e-6, 0.01), crossing(3e-6)):
            sample = indexed_surface_elevations(mesh, fitted_seams=True)
            self.assertTrue(np.isneginf(sample(points)).all())

    def test_roundoff_seam_requires_two_matching_sides_below_ceiling(self):
        def panel(lo, hi, z):
            xy = shapely.get_coordinates(shapely.box(lo, -1, hi, 1))[:-1]
            return np.c_[xy, z + 0.05 * (xy[:, 0] - 100)]

        def sample(*panels, local_probes=False):
            vertices = np.vstack(panels)
            faces = np.vstack([
                np.array([[0, 1, 2], [0, 2, 3]]) + 4 * i for i in range(len(panels))
            ])
            return indexed_surface_elevations((vertices, faces), local_probes=local_probes)

        delta = 4 * np.spacing(100.0)
        left = panel(99, 100 - delta, 2)
        right = panel(100 + delta, 101, 2)
        points = [[100, -0.5], [100, 0], [100, 0.5]]
        stacked = sample(left, right, panel(99, 101, 6))
        np.testing.assert_allclose(stacked(points, ceiling=[7, 3, 1]), [6, 2, -np.inf])
        np.testing.assert_allclose(sample(left, right)(points), 2)
        self.assertTrue(np.isneginf(stacked(points, ceiling=1)).all())
        np.testing.assert_allclose(stacked(points), 6)
        self.assertTrue(np.isneginf(sample(left)(points)).all())
        for other in (panel(100 + delta, 101, 3), panel(100 + 1e-8, 101, 2), left):
            self.assertTrue(np.isneginf(sample(left, other)(points)).all())
        # The entire probe window lies between the two rounded edges.
        strip = np.tile(points, (8, 1))
        local = sample(left, right, local_probes=True)
        np.testing.assert_allclose(local(strip), 2)
        levels = np.tile([7, 3, 1], 8)
        layered = sample(left, right, panel(99, 101, 6), local_probes=True)
        np.testing.assert_array_equal(layered(strip, ceiling=levels), stacked(strip, ceiling=levels))
        with patch("outshine.terrain.ground_surface.shapely.points", side_effect=AssertionError):
            self.assertTrue(np.isneginf(local(strip + 50)).all())

    def test_surface_upload_releases_consumed_arrays_and_preserves_the_crowns(self):
        scene = object.__new__(SceneView)
        builds = []

        def generate(*, crown_sites):
            builds.append(crown_sites)
            crown_sites.append(("crown", np.zeros((1, 5))))
            faces = np.array([[0, 1, 2]])
            for name in ("sidewalk", "regional wood", "distant terrain"):
                yield SurfaceDraw(name, np.zeros((3, 3)), faces)

        scene.surface_draws = generate
        crown_sites = scene.rendered_crown_sites
        draws = scene.take_surface_draws()
        sidewalk = next(draws)
        vertices = ref(sidewalk.vertices)
        del sidewalk
        self.assertIsNone(vertices())
        self.assertEqual(
            [draw.material for draw in draws], ["regional wood", "distant terrain"]
        )
        self.assertIs(scene.rendered_crown_sites, crown_sites)
        self.assertEqual(len(builds), 1)
        next_draws = scene.take_surface_draws()
        self.assertEqual(len(builds), 2)
        self.assertEqual(len(list(next_draws)), 3)

    def test_segment_contacts_keep_boundary_hits_winding_and_face_order(self):
        x, y = np.indices((97, 89)).reshape(2, -1)
        xy = np.column_stack((x, y))[:, None, :] + np.array([[0., 0.], [1., 0.], [0., 1.]])
        xy[::2] = xy[::2, ::-1]
        rng = np.random.default_rng(25)
        lines = rng.uniform(3, 85, (512, 1, 2)) + rng.uniform(-2, 2, (512, 2, 2))
        lines[:5] = [
            [(0, 0), (0, 1)], [(0, 1), (1, 0)], [(97, 88), (98, 88)],
            [(0, np.nextafter(1., 0.)), (1, 0)], [(0, np.nextafter(1., 2.)), (1, 0)],
        ]
        segments = shapely.linestrings(lines)
        areas = shapely.polygons(xy)
        _, rows = shapely.STRtree(areas).query(segments, predicate="intersects")
        expected = np.zeros(len(xy), dtype=bool)
        expected[rows] = True
        np.testing.assert_array_equal(crossing_mask(xy, lines, segments), expected)
        actual, source = _crossing_faces(xy, shapely.multilinestrings(segments))
        np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(shapely.to_wkb(source), shapely.to_wkb(areas[expected]))

    def test_scattered_face_blocks_fall_back_to_the_triangle_index(self):
        xy = np.tile(np.array([[[0., 0.], [1., 0.], [0., 1.]]]), (8193, 1, 1))
        xy[::2] += 100
        lines = np.array([[[2., i], [3., i]] for i in range(2, 200)])
        lines[0] = [[0., 0.], [1., 0.]]
        segments = shapely.linestrings(lines)
        self.assertIsNone(crossing_mask(xy, lines, segments))
        actual, _ = _crossing_faces(xy, shapely.multilinestrings(segments))
        np.testing.assert_array_equal(actual, np.arange(len(xy)) % 2 == 1)

    def test_segment_contacts_resolve_one_ulp_on_either_side_of_a_diagonal(self):
        xy = np.array([[[0., 0.], [1., 0.], [0., 1.]]])
        for y, expected in ((np.nextafter(0.5, 0.), True), (0.5, True), (np.nextafter(0.5, 1.), False)):
            lines = np.array([[[0.5, y], [1., 1.]]])
            hits = crossing_mask(xy, lines, shapely.linestrings(lines))
            self.assertEqual(hits.tolist(), [expected])

    def test_cell_parents_keep_strict_contacts_and_order_across_batches(self):
        triangle = np.array([[0., 0.], [1., 0.], [0., 1.]])
        faces = np.array([triangle, triangle[::-1], 1 - triangle, triangle[[0, 0, 1]]])
        xy = np.random.default_rng(3491).uniform(-.25, 1.25, (16400, 2))
        xy[-6:] = [
            [0., 0.], [.5, 0.], [.5, .5], [.5, np.nextafter(.5, 0.)],
            [.5, np.nextafter(.5, 1.)], [.25, .25],
        ]
        samples = shapely.points(xy)
        source = shapely.polygons(faces)
        expected = shapely.STRtree(source).query(samples, predicate="within")
        np.testing.assert_array_equal(triangle_parents(faces, source, samples), expected)
        np.testing.assert_array_equal(triangle_parents(faces, None, samples), expected)

    def test_dense_cell_overlap_falls_back_without_losing_previous_matches(self):
        faces = np.repeat([[[0., 0.], [1., 0.], [0., 1.]]], 12, axis=0)
        faces[0] += 2
        xy = np.full((16500, 2), 2.25)
        xy[16384:] = .25
        samples = shapely.points(xy)
        source = shapely.polygons(faces)
        expected = shapely.STRtree(source).query(samples, predicate="within")
        np.testing.assert_array_equal(triangle_parents(faces, source, samples), expected)

    def test_shared_cut_edges_keep_snapped_line_and_polygon_order(self):
        rng = np.random.default_rng(3491)
        x, y = np.meshgrid(np.arange(35), np.arange(21))
        xy = np.column_stack((x.ravel(), y.ravel())) + rng.uniform(-1e-6, 1e-6, (x.size, 2))
        vertices = np.column_stack((xy, np.sin(xy[:, 0])))
        starts = np.arange(x.size, dtype=np.int32).reshape(x.shape)[:-1, :-1]
        faces = (starts[..., None] + [0, 1, 36, 0, 36, 35]).reshape(-1, 3).astype(np.int32)
        rng.shuffle(faces)
        faces[::3] = faces[::3, ::-1]
        source = shapely.polygons(vertices[faces, :2])
        cuts = shapely.linestrings([[[0., 0.], [34., 20.]], [[0., 7.], [31., 7.]]])
        runs = _cut_boundaries(vertices[faces], faces, len(vertices))
        rings = runs.lines()
        self.assertLess(shapely.get_num_coordinates(rings).sum(), 4 * len(faces))
        expected = shapely.union_all(np.r_[shapely.boundary(source), cuts], grid_size=1e-6)
        actual = shapely.union_all(np.r_[rings, cuts], grid_size=1e-6)
        self.assertEqual(actual, expected)
        self.assertEqual(shapely.polygonize([actual]), shapely.polygonize([expected]))

    def test_uncut_fans_connect_through_vertices_independently_of_winding(self):
        faces = np.array([[0, 1, 2], [5, 6, 7], [4, 3, 2], [10, 5, 11], [4, 8, 9]])
        rows, groups = _face_components(faces, 12)
        self.assertEqual(len(rows), 2)
        np.testing.assert_array_equal(groups[rows], np.arange(2))
        np.testing.assert_array_equal(groups == groups[0], [True, False, True, False, True])

    def test_dense_uncut_cover_shares_corners_and_rechecks_uncertain_membership(self):
        # Leave one empty column so no triangle touches the cover boundary.
        x, y = np.meshgrid(np.arange(258), np.arange(129))
        vertices = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
        starts = np.arange(x.size).reshape(x.shape)[:-1, :-1]
        starts = np.delete(starts, 128, axis=1)
        faces = (starts[..., None] + [0, 1, 259, 0, 259, 258]).reshape(-1, 3)
        base = (np.arange(len(faces)) % 5 < 2).astype(int)
        area = box(-1, -1, 128.5, 130)
        expected = (vertices[faces[:, 0], 0] < 128.5) & (base == 0)

        def classify(xy, *args):
            np.testing.assert_array_equal(xy, vertices[np.unique(faces[base == 0, 0]), :2])
            result = np.where(xy[:, 0] < 128.5, 0, -1)
            result[::3] = -2
            return result

        token = surface_part_kernel.set(classify)
        try:
            with patch("outshine.terrain.ground_surface._face_components", side_effect=AssertionError):
                labels = _fixed_labels(vertices, faces, base.copy(), {2: area}, 0, area.boundary)
        finally:
            surface_part_kernel.reset(token)
        np.testing.assert_array_equal(labels, np.where(expected, 2, base))

    def test_uncut_components_keep_priority_holes_and_mixed_base_materials(self):
        x, y = np.meshgrid(np.arange(65), np.arange(49))
        vertices = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
        starts = np.arange(x.size).reshape(x.shape)[:-1, :-1]
        faces = (starts[..., None] + [0, 1, 66, 0, 66, 65]).reshape(-1, 3)
        np.random.default_rng(19).shuffle(faces)
        base = (np.arange(len(faces)) % 5 == 0).astype(int)
        ring = box(5, 3, 50, 45).difference(box(12, 12, 30, 30))
        names = {i: i for i in (-1, 0, 1, 2)}
        for footprints in ({-1: ring}, {-1: ring, 2: box(18, 8, 56, 34)}):
            edges = shapely.union_all(shapely.boundary(list(footprints.values())))
            crossing, _ = _crossing_faces(vertices[faces, :2], edges)
            uncut = faces[~crossing]
            points = shapely.points(vertices[uncut, :2].mean(axis=1))
            for eligible in (None, 0):
                expected = surface_labels(points, base[~crossing], footprints, cover_base=eligible)
                parts = partition_triangles(vertices, faces, base, names, footprints, cover_base=eligible)
                fixed = {name: rows for name, mesh, rows in parts if mesh is vertices}
                self.assertEqual(set(fixed), set(expected))
                for name, rows in fixed.items():
                    np.testing.assert_array_equal(rows, uncut[expected == name])

    def test_sparse_bank_preserves_paving_and_cuts_the_last_strip(self):
        x = np.arange(258)
        vertices = np.column_stack(
            (np.repeat(x, 2), np.tile([0, 1], len(x)), np.zeros(516))
        )
        faces = (2 * x[:-1, None] + [0, 2, 1, 1, 2, 3]).reshape(-1, 3)
        base = np.zeros(len(faces), dtype=int)
        base[256:258] = 1
        draws = partition_triangles(
            vertices,
            faces,
            base,
            ("soil", "paving", "bank"),
            {2: box(64.5, -1, 256.5, 2)},
            cover_base=0,
        )
        areas = dict.fromkeys(("soil", "paving", "bank"), 0.0)
        for name, points, panels in draws:
            areas[name] += shapely.area(shapely.polygons(points[panels, :2])).sum()
        self.assertEqual(areas, {"soil": 65, "paving": 1, "bank": 191})

    def test_partition_preserves_the_exact_corners_along_uncut_faces(self):
        x, y = -101.890727626, -250.76052935
        vertices = np.array([
            [x, y, -77.236825013], [x + 6, y, -74.],
            [x, y + 5, -76.], [x, y - 5, -78.],
        ])
        faces = np.array([[0, 1, 2], [1, 0, 3]])
        draws = list(partition_triangles(
            vertices, faces, np.zeros(2, dtype=int), ("wood", "meadow"),
            {1: box(x + 1, y + 1, x + 4, y + 2)},
        ))
        uncut, cut = [points[panels] for name, points, panels in draws if name == "wood"]
        np.testing.assert_array_equal(uncut, vertices[faces[1:]])
        for corner in vertices[:2]:
            near = cut[np.max(abs(cut - corner), axis=2) < 1e-5]
            self.assertGreater(len(near), 0)
            np.testing.assert_array_equal(near, np.broadcast_to(corner, near.shape))

    def test_rim_candidates_preserve_face_order_across_opposite_sides(self):
        side = (0, 0., 0., 6.)
        vertices = np.array([[0., i, 0.] for i in range(7)])
        stations = {side: (vertices[[0, 2, 4, 6]], vertices[[0, 1, 3, 5, 6]])}
        edges = [
            (side, True, 7, 0, 6, 4),
            (side, False, 5, 2, 1, 3),
            (side, True, 6, 0, 0, 2),
            (side, False, 8, 1, 5, 6),
        ]
        cuts = list(split_candidates(vertices, edges, stations))
        self.assertEqual([edge for edge, _ in cuts], edges[:3])
        np.testing.assert_array_equal(np.vstack([points for _, points in cuts]), vertices[[5, 2, 1]])

    def test_rim_snap_respects_height_and_breaks_ties_at_stacked_stations(self):
        reference = np.array([[0., 1., 0.], [0., 2., 0.], [0., 3., 1.], [0., 3., 2.]])
        points = np.array([[0., 1.000001, 0.], [0., 2., 1.], [0., 3., 1.99999], [0., 4., 0.]])
        expected = points.copy()
        expected[[0, 2]] = reference[[0, 3]]
        np.testing.assert_array_equal(snap_stations(points, reference, 1), expected)

    def test_water_batches_preserve_levels_face_order_and_intervening_decks(self):
        xyz = np.arange(120, dtype=float).reshape(-1, 3)
        faces = np.array([[5, 6, 9], [5, 9, 7]])
        panels = np.array([[0, 1, 2]])
        water = ("regional water", xyz[:3], panels)
        upper = ("regional water", xyz[:3] + [0, 0, 1], panels)
        deck = ("regional deck", xyz, faces)
        original = [water, upper, deck, water]
        products = original.copy()
        _compact_decks(products)
        packed = list(batch_regional_water(iter(products)))
        self.assertEqual([name for name, _, _ in packed], ["regional water", "regional deck", "regional water"])
        self.assertEqual(len(packed[1][1]), 4)
        self.assertIs(packed[2][1], water[1])
        np.testing.assert_array_equal(
            np.concatenate([v[f] for _, v, f in packed]),
            np.concatenate([v[f] for _, v, f in original]),
        )

    def test_regional_tiles_share_the_new_cut_stations_on_a_fitted_plane(self):
        x = 1284.46838927
        west = np.array([[x, 0., 8.], [x, 4., 4.], [x - 3, 0., 7.]])
        east = np.array([
            [round(x, 6), 0., 8.], [round(x, 6), 1., 7.],
            [round(x, 6), 4., 4.], [x + 3, 0., 9.],
        ])
        west_faces = np.array([[0, 1, 2]])
        east_faces = np.array([[0, 3, 1], [1, 3, 2]])
        deck = east + [0., 0., 3.]
        left, right = list(join_regional_tiles([
            ([("regional wood", west, west_faces)], box(x - 4, 0, x, 4)),
            ([("meadow", east, east_faces), ("bridge deck", deck, east_faces)],
             box(x, 0, x + 4, 4)),
        ]))

        def rim(product):
            _, points, faces = product
            xyz = points[faces[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
            on_rim = (abs(xyz[:, :, 0] - x) < 1e-6).all(axis=1)
            return {tuple(sorted(map(tuple, edge))) for edge in xyz[on_rim]}

        self.assertEqual(rim(left[0][0]), rim(right[0][0]))
        self.assertEqual(len(rim(left[0][0])), 2)
        self.assertIs(right[0][1][1], deck)

    def test_regional_seam_aligns_a_partition_that_only_touches_at_a_corner(self):
        # The two positions straddle a float32 rounding boundary.
        x = 1000.0 + 2**-15 + 2e-7
        edge = x - 4e-7
        west = np.array([[x, 0., 3.], [x, 1., 3.], [x, 2., 3.], [x - 2., 1., 3.]])
        east = np.array([
            [edge, 0., 3.], [edge, 1., 3.], [edge, 2., 3.],
            [x + 2., 0., 3.], [x + 2., 2., 3.],
        ])
        corner = east[[1, 3, 4]]
        other_level = corner + [0., 0., 2.]
        triangle = np.array([[0, 1, 2]])
        _, (products, _) = list(join_regional_tiles([
            ([("regional soil", west, np.array([[0, 1, 3], [1, 2, 3]]))],
             box(x - 2., 0., x, 2.)),
            ([
                ("regional soil", east, np.array([[0, 3, 1], [1, 4, 2]])),
                ("meadow", corner, triangle),
                ("grass", other_level, triangle),
            ], box(x, 0., x + 2., 2.)),
        ]))
        soil, meadow, grass = (points for _, points, _ in products)
        self.assertNotEqual(np.float32(edge), np.float32(x))
        np.testing.assert_array_equal(soil[:3], west[:3])
        np.testing.assert_array_equal(meadow[0], soil[1])
        np.testing.assert_array_equal(meadow[1:], corner[1:])
        self.assertIs(grass, other_level)

    def test_window_corner_can_reach_a_second_rim_after_the_first_snap(self):
        triangle = np.array([[0, 1, 2]])
        vertical = np.array([[10., 4., 1.], [10., 10. - 1e-6, 1.], [7., 5., 1.]])
        horizontal = np.array([[4., 10., 1.], [10., 10., 1.], [5., 7., 1.]])
        corner = np.array([[10., 10. - 2.5e-6, 1.], [8., 8., 1.], [9., 7., 1.]])
        draws = [
            SurfaceDraw("grass", points, triangle)
            for points in (
                vertical, vertical * [-1, 1, 1] + [20, 0, 0],
                horizontal, horizontal * [1, -1, 1] + [0, 20, 0],
                corner,
            )
        ]
        joined = list(join_ground_window(draws, {"grass"}, 10))
        np.testing.assert_array_equal(joined[-1].vertices[0], [10., 10., 1.])
        np.testing.assert_array_equal(joined[-1].vertices[1:], corner[1:])
        self.assertEqual(corner[0, 1], 10. - 2.5e-6)

    def test_horizon_matches_fitted_ground_profile_and_stations(self):
        fitted = np.array([[10., 0., 12.], [10., 4., 6.], [10., 10., 8.], [5., 5., 4.]])
        horizon = np.array([
            [10., 0., 10.], [10., 7., 9.], [10., 10., 9.], [15., 5., 9.],
            [10., 7., 9.], [15., 10., 9.],
        ])
        inner_faces = np.array([[0, 1, 3], [1, 2, 3]])
        outer_faces = np.array([[0, 3, 1], [1, 5, 2], [4, 3, 5]])
        deck = fitted + [0., 0., 5.]
        tile = box(0., 0., 10., 10.)
        regions, distant = join_horizon_ground(
            [([("regional soil", fitted, inner_faces), ("bridge deck", deck, inner_faces)], tile)],
            tile, (horizon, outer_faces),
        )

        def rim(points, faces):
            edges = points[faces[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
            return {tuple(sorted(map(tuple, edge))) for edge in edges[(edges[:, :, 0] == 10.).all(1)]}

        ground, bridge = regions[0][0]
        expected = [(10., 0., 12.), (10., 4., 6.), (10., 7., 7.), (10., 10., 8.)]
        self.assertEqual(rim(*ground[1:]), set(pairwise(expected)))
        self.assertEqual(rim(*ground[1:]), rim(*distant))
        np.testing.assert_array_equal(distant[0][3], horizon[3])
        np.testing.assert_array_equal(distant[0][4], distant[0][1])
        self.assertIs(bridge[1], deck)

    def test_regional_bank_cover_shares_cut_stations_with_at_grade_road(self):
        vertices = np.array([
            [0., 0., 3.], [10., 0., 5.], [0., 4., 4.], [0., -4., 2.],
        ])
        parts = [
            ("regional soil", vertices, np.array([[0, 1, 2]])),
            ("road", vertices, np.array([[1, 0, 3]])),
        ]
        cover = {REGIONAL_CODES["meadow"]: box(4, -2, 8, 4)}
        by_material = {}
        for name, points, faces in partition_bank_cover(parts, (*REGIONAL_LAND, "road"), cover):
            corners = points[faces]
            np.testing.assert_allclose(
                corners[..., 2], 3 + 0.2 * corners[..., 0] + 0.25 * corners[..., 1],
            )
            edges = corners[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
            rim = edges[(edges[:, :, 1] == 0.).all(axis=1)]
            by_material.setdefault(name, set()).update(
                tuple(sorted(edge[:, 0])) for edge in rim
            )
        self.assertEqual(by_material["road"], {(0., 4.), (4., 8.), (8., 10.)})
        self.assertEqual(by_material["road"], by_material["meadow"] | by_material["regional soil"])
        self.assertEqual(by_material["meadow"], {(4., 8.)})

    def test_at_grade_routes_and_parcels_share_the_final_ground_window_stations(self):
        local = np.array([[0., -250., 2.], [10., -250., 7.], [2., -240., 3.]])
        regional = np.array([
            [0., -250., 2.], [6., -250., 5.], [10., -250., 7.], [4., -260., 4.],
        ])
        local_faces = np.array([[0, 1, 2]])
        regional_faces = np.array([[1, 0, 3], [2, 1, 3]])
        deck = local + [0., 0., 2.]
        for inner_material, outer_material in (("sidewalk", "regional wood"), ("ground", "dry crop")):
            with self.subTest(inner=inner_material, outer=outer_material):
                parts = (
                    (inner_material, local, local_faces),
                    (outer_material, regional, regional_faces),
                    ("bridge deck", deck, local_faces),
                )
                world = SimpleNamespace(
                    soil_surfaces={},
                    clay_badland=None,
                    floodplain_forest=None,
                    herbaceous_wetland=None,
                    weather_state=None,
                    local=None,
                    surfaces=lambda parts=parts, **_: iter(parts),
                    ground_blend=lambda *_: None,
                )
                inner, outer, bridge = SceneView.surface_draws(world, crown_sites=None)
                edges = inner.vertices[inner.faces[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
                rim = edges[(edges[:, :, 1] == -250.).all(axis=1)]
                np.testing.assert_array_equal(np.sort(rim[:, :, 0], axis=1), [[0., 6.], [6., 10.]])
                np.testing.assert_array_equal(np.unique(rim.reshape(-1, 3), axis=0), regional[:3])
                np.testing.assert_array_equal(outer.vertices[outer.faces], regional[regional_faces])
                self.assertIs(bridge.vertices, deck)

    def test_sheeted_granite_draw_shares_normals_between_faces(self):
        vertices = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])
        faces = np.array([[0, 1, 2], [0, 3, 1]])
        blend = np.array([[0., 0.], [.2, .4], [.5, .1], [.8, .6]])
        world = SimpleNamespace(
            soil_surfaces={},
            clay_badland=None,
            floodplain_forest=None,
            herbaceous_wetland=None,
            weather_state=None,
            local=None,
            surfaces=lambda **_: iter([(SHEETED_GRANITE, vertices, faces)]),
            ground_blend=lambda *_: blend,
        )

        draw, = SceneView.surface_draws(world, crown_sites=None)

        self.assertIs(draw.vertices, vertices)
        self.assertIs(draw.faces, faces)
        self.assertIs(draw.blend, blend)
        diagonal = np.sqrt(0.5)
        np.testing.assert_allclose(draw.normals, [
            [0., diagonal, diagonal], [0., diagonal, diagonal], [0., 0., 1.], [0., 1., 0.],
        ])

    def test_final_ground_window_shares_stations_without_joining_separate_levels(self):
        local = np.array([
            [0., -250., 2.], [4., -250., 4.], [10., -250., 7.], [2., -240., 3.],
        ])
        regional = np.array([
            [0., -250., 2. + 1e-7], [6., -250., 5.], [10., -250., 7.], [4., -260., 4.],
        ])
        independent = regional + [0., 0., 2.]
        inside = np.array([[0, 1, 3], [1, 2, 3]])
        outside = np.array([[1, 0, 3], [2, 1, 3]])
        normals = np.tile((0., 0., 1.), (4, 1))
        draws = [
            SurfaceDraw("forest floor", local, inside, local[:, :1] / 10, (1., 0.), normals),
            SurfaceDraw("regional wood", regional, outside, None, (1., 0.)),
            SurfaceDraw("bare rock", independent, outside, None, (1., 0.)),
        ]
        materials = {draw.material for draw in draws}
        left, right, above = join_ground_window(draws, materials, 250)

        def rim(draw):
            edges = draw.vertices[draw.faces[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
            return {
                tuple(sorted(map(tuple, edge))) for edge in edges[(edges[:, :, 1] == -250.).all(axis=1)]
            }

        self.assertNotEqual(rim(draws[0]), rim(draws[1]))
        self.assertEqual(rim(left), rim(right))
        self.assertEqual(len(rim(left)), 3)
        np.testing.assert_allclose(left.blend[:, 0], left.vertices[:, 0] / 10)
        np.testing.assert_array_equal(left.normals, np.tile(normals[0], (5, 1)))
        self.assertIs(above, draws[2])
        for before, after in zip(draws[:2], (left, right), strict=True):
            a = shapely.area(shapely.polygons(before.vertices[before.faces, :2])).sum()
            b = shapely.area(shapely.polygons(after.vertices[after.faces, :2])).sum()
            self.assertAlmostEqual(a, b)

    def test_water_window_shares_fitted_edges_at_a_corner(self):
        source = SimpleNamespace(
            lat=48., lon=16., datum=150., metres=np.array([74000., 111200.]),
        )
        body = WaterBody(box(-375, -375, -100, -100), 3.0)
        local = np.array([[-250., -250.], [-150., -250.], [-250., -150.], [-225., -250.]])
        regional = np.array([
            [-250., -250.], [-207., -250.], [-150., -250.], [-200., -300.],
            [-250., -193.], [-250., -150.], [-300., -200.],
        ])
        draws = [
            ("water", np.c_[local, body.heights(source, local)], np.array([[0, 3, 2], [3, 1, 2]])),
            ("regional water", np.c_[regional, body.heights(source, regional)],
             np.array([[1, 0, 3], [2, 1, 3], [0, 4, 6], [4, 5, 6]])),
        ]
        joined = list(join_water_window(draws, (body,), 250))

        def seam_edges(vertices, faces):
            sides = vertices[faces[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
            on_seam = np.any((sides[..., :2] == -250).all(axis=1), axis=1)
            return {tuple(sorted(map(tuple, side))) for side in sides[on_seam]}

        self.assertNotEqual(seam_edges(*draws[0][1:]), seam_edges(*draws[1][1:]))
        self.assertEqual(seam_edges(*joined[0][1:]), seam_edges(*joined[1][1:]))
        for (_, old, old_faces), (_, new, new_faces) in zip(draws, joined, strict=True):
            np.testing.assert_array_equal(new[:len(old)], old)
            self.assertAlmostEqual(
                shapely.area(shapely.polygons(old[old_faces, :2])).sum(),
                shapely.area(shapely.polygons(new[new_faces, :2])).sum(),
            )

    def test_water_window_preserves_a_water_level_boundary(self):
        local = np.array([[-250., -10., 2.], [-200., 0., 2.], [-250., 10., 2.]])
        regional = np.array([[-250., -10., 1.], [-250., 0., 1.], [-300., 0., 1.]])
        faces = np.array([[0, 1, 2]])
        draws = [("water", local, faces), ("regional water", regional, faces)]
        bodies = (WaterBody(box(-250, -25, -175, 25), 2.),
                  WaterBody(box(-325, -25, -250, 25), 1.))
        for original, joined in zip(draws, join_water_window(draws, bodies, 250), strict=True):
            np.testing.assert_array_equal(original[1], joined[1])
            np.testing.assert_array_equal(original[2], joined[2])

    def test_coastal_bluff_only_shortens_the_fitted_face_on_exposed_high_rock(self):
        source = SimpleNamespace(lon=114.1, lat=-27.8, datum=25., metres=np.array([98000., 111000.]))
        wet = box(-30, -80, 0, 80)
        region = box(-25, -55, 40, 55)
        ocean = WaterBody(wet, -25, water_class="ocean")
        shore = shore_grade((ocean,), region, Polygon())
        ground = np.array([[x, 0, 25.] for x in (0, 0.5, 5, 8, 15, 24)])
        fitted = shore.heights(source, ground)
        rise = coastal_bluff_rise(source, shore, ground, fitted, np.ones(len(ground)), 2226)
        np.testing.assert_array_equal(rise[[0, 1, -2, -1]], 0)
        self.assertGreater(rise[2], 8)
        self.assertGreater(rise[3], 8)
        self.assertTrue(np.all(fitted + rise <= ground[:, 2]))

        protected = shore_grade((ocean,), region, box(4, -3, 6, 3))
        protected_rise = coastal_bluff_rise(
            source, protected, ground, protected.heights(source, ground), np.ones(len(ground)), 2226,
        )
        self.assertEqual(protected_rise[2], 0)

        low = ground.copy()
        low[:, 2] = -17.
        np.testing.assert_array_equal(
            coastal_bluff_rise(source, shore, low, shore.heights(source, low), np.ones(len(low)), 2226), 0,
        )
        np.testing.assert_array_equal(
            coastal_bluff_rise(source, shore, ground, fitted, np.zeros(len(ground)), 2226), 0,
        )
        river = shore_grade((WaterBody(wet, -25, water_class="river"),), region, Polygon())
        np.testing.assert_array_equal(
            coastal_bluff_rise(source, river, ground, fitted, np.ones(len(ground)), 2226), 0,
        )

    def test_coastal_stack_replaces_land_at_one_height_across_the_tile_seam(self):
        source = SimpleNamespace(
            lon=114.1, lat=-27.8, datum=25., metres=np.array([98000., 111000.]),
            features=(), metric=lambda lon, lat: np.array([0., 0.]),
        )
        island = Polygon([(-16, -13), (18, -12), (14, 15), (-8, 18), (-17, 5)])
        body = SimpleNamespace(
            water_class="ocean", footprint=box(-60, -60, 60, 60).difference(island),
            heights=lambda source, xy: np.full(len(xy), -source.datum),
        )
        row = {
            "longitude": source.lon, "latitude": source.lat, "map_unit": TUMBLAGOODA_UNIT,
            "minimum_area_m2": 500, "maximum_area_m2": 1500, "rise_m": 30, "crest_setback_m": 7,
            "shoulder_azimuth_deg": 115, "shoulder_drop_m": 7,
        }
        stack = CoastalStack.from_evidence(source, [body], row, 2226)
        self.assertIsNotNone(stack)
        vertices, _ = stack.mesh
        edge = shapely.dwithin(shapely.points(vertices[:, :2]), island.boundary, 1e-6)
        np.testing.assert_allclose(vertices[edge, 2], -source.datum, atol=1e-9)
        self.assertGreater(vertices[:, 2].max(), 4.5)
        self.assertLess(vertices[:, 2].max(), 6.0)
        summit = indexed_surface_elevations(stack.mesh)
        high, shoulder = summit([[-3, 2], [8, -4]])
        self.assertGreater(high - shoulder, 2.0)

        old = lattice(np.arange(-30, 31, 5), np.arange(-30, 31, 5), lambda xy: np.full(len(xy), -19.))
        sides = (box(-30, -30, 0, 30), box(0, -30, 30, 30))
        chunks = [stack.replace([("ground", *old)], side) for side in sides]
        for i, product in enumerate(chunks):
            name, v, f = product[0]
            old_height = indexed_surface_elevations((v, f))
            self.assertEqual(name, "ground")
            self.assertEqual(old_height([[20 * (2 * i - 1), 0]])[0], -19)
            self.assertEqual(old_height([[6 * (2 * i - 1), 0]])[0], -np.inf)
        sample = [indexed_surface_elevations(product[-1][1:]) for product in chunks]
        seam_y = np.arange(-8, 13)
        np.testing.assert_allclose(
            sample[0](np.c_[np.full(len(seam_y), -1e-5), seam_y]),
            sample[1](np.c_[np.full(len(seam_y), 1e-5), seam_y]),
            atol=0.0004,
        )

    def test_cliff_uses_one_bedded_surface_across_materials_and_pins_contacts(self):
        source = SimpleNamespace(
            lon=35.41, lat=29.55, metres=np.array([96800., 110900.]), datum=1035.,
        )
        domain = box(-30, -30, 30, 30)
        weights = np.pad(np.ones((9, 7), dtype="f4"), ((0, 0), (2, 0)))
        exposure = TerrainExposure(weights, np.array([-40., -40.]), np.full(2, 10.))
        cliffs = SandstoneCliffs(source, exposure, domain, 2083)

        def build(start, stop):
            return lattice(
                np.arange(start, stop + 1, 5), np.arange(-30, 31, 5),
                lambda xy: xy @ [0.75, 0.03],
            )

        rock = build(-30, 0)
        soil = build(0, 30)
        path = box(12, -28, 16, 28)
        refined = cliffs.refine({"bare rock": rock, "regional soil": soil}, domain, exclusion=path)
        left = indexed_surface_elevations(refined["bare rock"])
        right = indexed_surface_elevations(refined["regional soil"])
        north = np.linspace(-30, 30, 81)
        seam = np.c_[np.zeros_like(north), north]
        np.testing.assert_allclose(left(seam), right(seam), atol=1e-7)
        east, along = np.meshgrid(np.arange(-28, -1), north[1:-1])
        interior = np.c_[east.ravel(), along.ravel()]
        self.assertGreater(np.ptp(left(interior) - interior @ [0.75, 0.03]), 2)
        protected_north = north[abs(north) <= 28]
        for sample, east, along in ((left, -30., north), (right, 14., protected_north), (right, 30., north)):
            stations = np.c_[np.full_like(along, east), along]
            np.testing.assert_allclose(sample(stations), stations @ [0.75, 0.03], atol=1e-7)

        points = rock[0]
        shift = np.array([5.5, -13.3, 32.])
        origin = np.array([source.lon, source.lat]) + shift[:2] / source.metres
        moved = SimpleNamespace(lon=origin[0], lat=origin[1], metres=source.metres, datum=1067.)
        original = cliff_displacement(points, source, DetailFrame.from_source(source), 2083)
        repeated = cliff_displacement(points - shift, moved, DetailFrame.from_source(moved), 2083)
        self.assertLessEqual(abs(original).max(), CLIFF_LIMIT_M)
        np.testing.assert_allclose(original, repeated, atol=1e-8, rtol=0)

    def test_cliff_bedding_keeps_the_fitted_grade_between_recesses(self):
        elevation = np.linspace(610, 1240, 63001)
        wear = np.full_like(elevation, 0.9)
        correction = bed_recess(elevation, wear, 22.4, 0.30, 2083)
        correction += bed_recess(elevation, wear, 7.1, 0.12, 2084)
        self.assertLess(correction.min(), -0.65)
        self.assertGreater(np.mean(correction == 0), 0.24)
        grade = np.diff(elevation + correction) / np.diff(elevation)
        self.assertGreaterEqual(grade.min(), 1 - 1.5 * (0.30 + 0.12))

    def test_coastal_strata_exposes_sandstone_below_a_mapped_limestone_cap(self):
        origin = np.array([114.11, -27.83])
        metres = np.array([98500., 110800.])
        source = SimpleNamespace(lon=origin[0], lat=origin[1], metres=metres, datum=27.)
        atlas = SimpleNamespace(
            geology_indices={TUMBLAGOODA_UNIT: 1, TAMALA_UNIT: 2},
            manifest={"sources": {"kalbarri_geology": {
                "bounds_wgs84": (114.085, -27.85, 114.145, -27.79),
            }}},
            geology_cells=lambda lat, lon: np.where(lon >= origin[0], 2, 0).astype("u2"),
        )
        dem = SimpleNamespace(sample_with_zoom=lambda lat, lon, **_: (
            np.clip(1.5 * metres[0] * (lon - origin[0]), 0, 62), None,
        ))
        ocean = WaterBody(box(-1000, -1000, 0, 1000), -source.datum, water_class="ocean")
        strata = coastal_strata(atlas, source, dem, [ocean])
        stations = np.array([[-20., 0.], [14., 0.], [39., 0.], [100., 0.]])
        sandstone, limestone = (strata[unit].sample(stations) for unit in (TUMBLAGOODA_UNIT, TAMALA_UNIT))
        np.testing.assert_array_equal(sandstone[[0, 3]], 0)
        np.testing.assert_array_equal(limestone[[0, 3]], 0)
        self.assertGreater(sandstone[1], 0.93)
        self.assertGreater(limestone[2], 0.75)
        self.assertEqual(coastal_strata(atlas, source, dem, []), {})

        xy = np.stack(np.meshgrid(np.linspace(10, 36, 20), np.linspace(-25, 25, 20)), axis=-1)
        points = np.c_[xy.reshape(-1, 2), 1.5 * xy[..., 0].ravel() - source.datum]
        shift = np.array([54., -31., 12.])
        lon, lat = origin + shift[:2] / metres
        moved = SimpleNamespace(lon=lon, lat=lat, metres=metres, datum=source.datum + shift[2])
        recesses = coastal_cliff_displacement(points, source, DetailFrame.from_source(source), 2226)
        repeated = coastal_cliff_displacement(points - shift, moved, DetailFrame.from_source(moved), 2226)
        self.assertLess(recesses.min(), -1.1)
        self.assertGreater(recesses.min(), -CLIFF_LIMIT_M)
        np.testing.assert_allclose(recesses, repeated, atol=1e-8, rtol=0)

    def test_sandstone_ledges_follow_steep_bedrock_and_preserve_contacts(self):
        source = SimpleNamespace(lon=18, lat=-34, metres=np.array([92000, 111132]), datum=443)
        atlas = SimpleNamespace(
            geology_indices={PENINSULA_SANDSTONE_UNIT: 1},
            geology_cells=lambda lat, lon: np.ones_like(lon),
            land_cells=lambda lat, lon: (np.full(len(lon), 20), None),
        )
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **_: (1.48 * 92000 * (lon - 18), None)
        )
        axis = np.arange(-40, 41, 5)
        height = lambda xy: 1.48 * xy[:, 0]
        vertices, quads = lattice(axis, axis, height)
        faces = np.concatenate((quads[:, :3], quads[:, (0, 2, 3)]))
        reserve = (
            np.array([[-3, -40, 0], [3, -40, 0], [3, 40, 0], [-3, 40, 0]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        rock = peninsula_sandstone_relief(
            (vertices, faces), atlas, source, dem, np.zeros(2), 2226, reserve=reserve
        )
        sample = indexed_surface_elevations(rock)
        xs = np.linspace(-40, 40, 760)
        xy = np.column_stack((xs, np.full(len(xs), 2.0)))
        difference = sample(xy) - height(xy)
        self.assertGreater(np.ptp(difference), 0.85)
        self.assertLessEqual(np.abs(difference).max(), 1.9)
        contact = (np.abs(xs) <= 3.9) | (np.abs(xs) >= 39)
        np.testing.assert_allclose(difference[contact], 0, atol=1e-9)
        shift = np.array([4.0, -18.0, 32.0])
        lon, lat = np.array([source.lon, source.lat]) + shift[:2] / source.metres
        rebased = SimpleNamespace(lon=lon, lat=lat, metres=source.metres, datum=source.datum + shift[2])
        np.testing.assert_allclose(
            bedding_relief(vertices, source, 2226),
            bedding_relief(vertices - shift, rebased, 2226),
            atol=1e-10,
        )

    def test_tread_fragments_follow_stones_and_fade_on_the_shoulder(self):
        source = SimpleNamespace(lon=18, lat=-34, metres=np.array([92000, 111132]))
        trail = TrailObservation(LineString([(-25, 0), (25, 0)]), Point(0, 0), 20)
        vertices = np.array([[0, 0, 0], [0, 0.74, 0], [4, 0, 0], [0, 0.9, 0], [23, 0, 0]])
        stones = SimpleNamespace(footprints=box(-0.4, -0.35, 0.4, 0.35))
        weights = tread_sediment_weight(source, vertices, trail, stones, 2226)
        self.assertGreater(weights[0], 0.75)
        self.assertLess(weights[1], 0.2)
        self.assertLess(weights[2], 0.1)
        np.testing.assert_allclose(weights[3:], 0, atol=1e-12)

    def test_sand_erosion_keeps_contacts_and_respects_grade(self):
        recipe = SAND_PROFILES["mungo-lunette"].erosion
        lon, lat = recipe.anchor_lonlat
        source = SimpleNamespace(lon=lon, lat=lat, metres=np.array([92_500, 110_900]))
        source.covered_height = lambda xy: 0.14 * xy[:, 0]
        axis = np.arange(-35, 36, 5)
        vertices, quads = lattice(axis, axis, source.covered_height)
        faces = np.concatenate((quads[:, :3], quads[:, (0, 2, 3)]))
        ground = vertices, faces
        sand = box(-13, -30, 31, 30)
        extent = box(-35, -35, 35, 35)
        reserve = (
            np.array([[-4, -35, 0], [4, -35, 0], [4, 35, 0], [-4, 35, 0]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        slope = sand_scarp_relief(ground, source, sand, extent, 2226, recipe, reserve)
        sample = indexed_surface_elevations(slope)
        y = np.linspace(-29, 29, 250)
        xy = np.column_stack((np.full_like(y, 19), y))
        self.assertLess((sample(xy) - source.covered_height(xy)).min(), -0.5)
        for x in (-15, -4, 0, 4, 31, 34):
            xy[:, 0] = x
            np.testing.assert_allclose(sample(xy), source.covered_height(xy), atol=1e-8)

        sites = np.array([[20, 0], [20, 0], [40, 0]])
        heights = source.covered_height(sites) - [0, 1.5, 1.5]
        weights = exposed_clay_weights(
            np.column_stack((sites, heights)), vertices, source, 2226
        )
        np.testing.assert_allclose(weights, [0, 0.86, 0], atol=1e-7)

        source.covered_height = lambda xy: np.zeros(len(xy))
        self.assertIs(
            sand_scarp_relief(ground, source, sand, extent, 2226, recipe, reserve),
            ground,
        )

    def test_rocky_footpath_blends_into_its_existing_shoulder(self):
        source = SimpleNamespace(metric=lambda lon, lat: (lon, lat))
        native = LineString([(-28, 0), (28, 0)])
        gravel = LineString([(-28, 1), (28, 1)])
        scene = object.__new__(SceneView)
        scene.rocky_trails = observed_trail_finishes(
            source,
            [
                (gravel, {"class": "path", "surface": "gravel"}),
                (native, {"class": "path", "surface": "unpaved"}),
            ],
            [{"latitude": 0.75, "longitude": 0, "reach_m": 20}],
            native_only=True,
        )
        self.assertEqual(scene.rocky_trails[0].axis, native)
        vertices = np.array(
            [
                [0, 0.9, 4],
                [0, 0, 4],
                [17, 0.3, 4],
                [20, 0.9, 4],
                [21, 0, 4],
                [22, 0.9, 4],
            ]
        )
        faces = np.array([[0, 1, 2], [3, 4, 5]])
        shoulder = np.array([1, 0, 0.25, 1, 0, 1], dtype="f4")
        scene.local = LocalGeometry(MeshBuffers({"unpaved path": (vertices, faces)}))
        scene.trail_blends = {OPEN_SOIL_FOOTPATH: shoulder}
        scene.rocky_trail_blends = {}
        rocky = ROCKY_TRAIL_SURFACES[OPEN_SOIL_FOOTPATH]
        draws = [(OPEN_SOIL_FOOTPATH, vertices, faces)]
        near, far = list(scene.rocky_trail_surfaces(draws))
        self.assertEqual((near[0], far[0]), (rocky, OPEN_SOIL_FOOTPATH))
        self.assertIs(near[1], vertices)
        self.assertIs(far[1], vertices)
        np.testing.assert_array_equal(near[2], faces[:1])
        np.testing.assert_array_equal(far[2], faces[1:])
        self.assertEqual(GROUND_BLENDS[rocky], "unpaved path")
        self.assertEqual(SECONDARY_GROUND_BLENDS[rocky][0], "ground")
        weights = scene.ground_blend(rocky, vertices)
        np.testing.assert_array_equal(weights[:, 1], shoulder)
        np.testing.assert_allclose(weights[:, 0], [0, 0, 0.501, 1, 1, 1], atol=1e-3)

    def test_observed_gravel_blend_belongs_to_its_vertex_buffer(self):
        scene = object.__new__(SceneView)
        scene.gravel_trails = (object(),)
        scene.sand = None
        scene.soil_surfaces = {}
        scene.local = LocalGeometry()
        vertices = np.zeros((3, 3))
        other = vertices.copy()
        weights = np.ones(len(vertices))
        scene.gravel_blends = {
            id(vertices): (ref(vertices), weights),
            id(other): (ref(vertices), weights),
        }
        self.assertIs(scene.ground_blend("unpaved path", vertices), weights)
        self.assertIsNone(scene.ground_blend("unpaved path", other))

    def test_observed_gravel_fades_without_moving_the_solved_path(self):
        source = SimpleNamespace(metric=lambda lon, lat: (lon, lat))
        path_tags = {"class": "path", "surface": "unpaved"}
        main = LineString([(-28, 0), (28, 0)])
        neighbour = LineString([(-28, 4), (28, 4)])
        trails = observed_trail_finishes(
            source,
            [(neighbour, path_tags), (main, path_tags)],
            [{"latitude": 0.0, "longitude": 0.0, "reach_m": 20.0}],
        )
        self.assertEqual(len(trails), 1)
        np.testing.assert_allclose(
            trails[0].weight([(0, 0), (17, 0), (20, 0), (0, 4)]),
            (1, 0.5, 0, 0),
        )
        points = np.array([[-25, -0.9], [25, -0.9], [25, 0.9], [-25, 0.9]])
        points = np.column_stack((points, points[:, 0] * 0.05))
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        batches = list(gravel_trail_draws(points, faces, trails))
        self.assertEqual(
            {name for name, _, _ in batches}, {"unpaved path", OBSERVED_GRAVEL_TRAIL}
        )
        walk = np.column_stack((np.linspace(-24, 24, 49), np.zeros(49)))
        np.testing.assert_allclose(
            np.maximum.reduce(
                [
                    indexed_surface_elevations((vertices, triangles))(walk)
                    for _, vertices, triangles in batches
                ]
            ),
            indexed_surface_elevations((points, faces))(walk),
            atol=1e-6,
        )

    def test_recorded_wear_relief_preserves_path_width_and_crossing(self):
        axis = LineString([(-38, 0), (0, 0), (38, 0)])
        paved = LineString([(11, -30), (11, 30)])
        origin = np.array([-43.59, -19.38])
        metres = np.array([105_000.0, 111_000.0])
        tags = {"class": "path", "subclass": "path", "surface": "unpaved"}
        source = SimpleNamespace(
            lon=origin[0],
            lat=origin[1],
            metres=metres,
            height=lambda xy: xy @ (0.03, 0.016),
            features=[
                ("transportation", axis, tags),
                (
                    "transportation",
                    paved,
                    {"class": "path", "subclass": "footway", "surface": "paved"},
                ),
            ],
        )
        observation = {"longitude": origin[0], "latitude": origin[1], "reach_m": 24}
        baseline = assemble(source, 33)
        site = assemble(source, 33, trail_track_observations=[observation])
        (wear,) = site.support.paired_trails
        lateral = TRAIL_TREAD_OFFSET_M
        samples = np.array(
            [[0, -lateral], [0, 0], [0, lateral], [0, 0.9], [29, lateral]]
        )
        expected = source.height(samples)
        sampled = indexed_surface_elevations(site["unpaved path"])(samples)
        np.testing.assert_allclose(
            sampled - expected, [-0.027, 0, -0.027, 0, 0], atol=1e-6
        )
        depth, turf, confidence = wear.fields(source, samples)
        np.testing.assert_array_equal(turf[[0, 1, 2]], [0, 1, 0])
        self.assertEqual(confidence[-1], 0)
        self.assertTrue(wear.regrowth().contains(Point(0, 0)))
        self.assertFalse(wear.regrowth().intersects(Point(0, lateral)))
        self.assertFalse(wear.footprint.intersects(Point(11, 0)))
        footway = np.array([[11, -lateral], [11, 0], [11, lateral]])
        np.testing.assert_allclose(
            indexed_surface_elevations(site["sidewalk"])(footway),
            indexed_surface_elevations(baseline["sidewalk"])(footway),
            atol=1e-6,
        )
        shift = np.array([-3.7, 5.2])
        lon, lat = origin + shift / metres
        relocated = SimpleNamespace(lon=lon, lat=lat, metres=metres)
        (same_wear,) = paired_trails(
            relocated,
            [(translate(axis, *(-shift)), tags)],
            translate(wear.footprint, *(-shift)),
            [observation],
            Polygon(),
        )
        interior = samples[:3]
        np.testing.assert_allclose(
            same_wear.fields(relocated, interior - shift),
            np.stack((depth, turf, confidence))[:, :3],
            atol=1e-8,
        )

    def test_clipped_roadside_uses_only_pavement_areas(self):
        pavement = shapely.box(-2, -1, 2, 1)
        trace = shapely.LineString([(4, 0), (6, 0)])
        ground = shapely.box(-10, -10, 10, 10)
        reserved = shapely.Polygon()
        mixed = shapely.GeometryCollection((pavement, trace))
        self.assertTrue(
            roadside_contacts(mixed, ground, reserved).equals(pavement.boundary)
        )
        self.assertTrue(roadside_contacts(trace, ground, reserved).is_empty)

    def test_paved_forest_margin_reuses_solved_terrain_and_respects_sidewalk(self):
        road = LineString([(-23, 0), (23, 0)])
        sidewalk = LineString([(-23, -4.15), (23, -4.15)])
        source = SimpleNamespace(
            lon=29.2,
            lat=-2.57,
            metres=np.array([111207.0, 111132.0]),
            height=lambda xy: xy @ (0.025, 0.08),
            features=[
                ("transportation", road, {"class": "secondary", "surface": "paved"}),
                (
                    "transportation", sidewalk,
                    {"class": "path", "subclass": "footway", "surface": "paved"},
                ),
                ("landcover", box(-22, -16, 22, 16), {"class": "wood"}),
            ],
        )
        meshes = assemble(source, 20)
        contacts = meshes.support.forest_road_contacts
        self.assertLess(contacts.distance(Point(0, 3.25)), 1e-5)
        self.assertGreater(contacts.distance(Point(0, -3.25)), SHOULDER_WIDTH_M)
        pavement = meshes.support.natural_pavement_edges
        self.assertLess(pavement.distance(Point(0, 3.25)), 1e-5)
        self.assertGreater(pavement.distance(Point(0, -3.25)), PAVEMENT_MARGIN_M)

        scene = object.__new__(SceneView)
        scene.local, scene.source, scene.canopy_seed = meshes, source, 2083
        scene.mineral_roadside = False
        road_points, road_faces = meshes["road"]
        edge_draws = list(scene.roadside_surfaces("road", road_points, road_faces))
        self.assertEqual([row[0] for row in edge_draws], [PAVEMENT_MARGIN, "road"])
        self.assertEqual(GROUND_BLENDS[PAVEMENT_MARGIN], ROADSIDE_AGGREGATE)
        self.assertEqual(SURFACE_DETAIL[PAVEMENT_MARGIN], SURFACE_DETAIL["road"])
        self.assertTrue(all(row[1] is road_points for row in edge_draws))
        self.assertEqual(sum(len(row[2]) for row in edge_draws), len(road_faces))
        edge_points = np.array([[0, 3.25, 0], [0, 3.1, 0], [0, 2.72, 0], [0, -3.25, 0]])
        edge_weights = scene.ground_blend(PAVEMENT_MARGIN, edge_points)
        self.assertGreater(edge_weights[0], edge_weights[1])
        self.assertGreater(edge_weights[1], 0)
        np.testing.assert_array_equal(edge_weights[2:], 0)

        points, faces = meshes["forest floor"]
        batches = list(scene.roadside_surfaces("forest floor", points, faces))
        self.assertEqual([row[0] for row in batches], [FOREST_ROADSIDE, "forest floor"])
        self.assertEqual(GROUND_BLENDS[FOREST_ROADSIDE], ROADSIDE_AGGREGATE)
        self.assertTrue(all(row[1] is points for row in batches))
        np.testing.assert_array_equal(
            np.unique(np.concatenate([row[2] for row in batches]), axis=0),
            np.unique(faces, axis=0),
        )
        weights = scene.ground_blend(FOREST_ROADSIDE, points)
        xy = np.asarray(points)[:, :2]
        distance = shapely.distance(shapely.points(xy), contacts)
        shared = distance < 1e-5
        self.assertLess(weights[shared].min(), 0.2)
        self.assertGreater(weights[shared].max(), 0.8)
        np.testing.assert_allclose(
            scene.pavement_blend(np.asarray(points)[shared]), weights[shared], atol=2e-5
        )
        np.testing.assert_array_equal(weights[distance >= SHOULDER_WIDTH_M], 0)
        self.assertTrue(np.any((distance > 0.20) & (distance < 0.65) & (weights > 0)))

        shift = np.array([12.0, -6.0])
        recentered = object.__new__(SceneView)
        recentered.local = LocalGeometry()
        recentered.local.geometry["forest floor"] = (
            np.asarray(points) - [*shift, 0.0],
            faces,
        )
        recentered.local.support.forest_road_contacts = translate(contacts, *(-shift))
        recentered.local.support.natural_pavement_edges = translate(pavement, *(-shift))
        lon, lat = shift / source.metres + [source.lon, source.lat]
        recentered.source = SimpleNamespace(lon=lon, lat=lat, metres=source.metres)
        recentered.canopy_seed = scene.canopy_seed
        np.testing.assert_allclose(recentered.forest_roadside_blend, weights, atol=2e-6)
        np.testing.assert_allclose(
            recentered.pavement_blend(edge_points - [*shift, 0.0]), edge_weights, atol=2e-6,
        )

    def test_indexed_plant_clearance_includes_holes_and_disjoint_patches(self):
        ring = shapely.box(-30, -30, 30, 30).difference(shapely.Point(0, 0).buffer(5))
        boundary = ring.union(shapely.box(40, 0, 45, 12)).boundary
        xy = np.random.default_rng(19).uniform(-50, 50, (1024, 2))
        distance = indexed_boundary_distance(boundary)
        expected = shapely.distance(boundary, shapely.points(xy))
        np.testing.assert_array_equal(distance(xy, None), expected)
        for reach in (4.8, 8.0):
            np.testing.assert_array_equal(
                np.minimum(distance(xy, reach), reach), np.minimum(expected, reach),
            )

    def test_clearance_uses_exact_edges_for_diagonal_and_overlapping_envelopes(self):
        diagonal = [(0, 0), (40, 40)]
        xy = np.random.default_rng(811).uniform(0, 40, (16000, 2))
        xy[:3] = [[10, 0], [30, 5], [40.5, 40]]
        for copies in (1, 32):
            boundary = shapely.MultiLineString([diagonal] * copies + [[(0, -1), (40, -1)]])
            distance = indexed_boundary_distance(boundary)
            expected = shapely.distance(boundary, shapely.points(xy))
            for reach in (0.5, 1.0, 24.0, None):
                wanted = expected if reach is None else np.where(expected <= reach, expected, np.inf)
                np.testing.assert_array_equal(distance(xy, reach), wanted)

    def test_sparse_clearance_reuses_edge_index_at_exact_reach(self):
        x = np.arange(1024, dtype=float) * 3
        lines = shapely.linestrings(np.stack((np.c_[x, x * 0], np.c_[x + 1, x * 0]), axis=1))
        index = shapely.STRtree(lines)
        xy = np.c_[x[::4] + .5, np.full(256, .75)]
        xy[::3, 1] = np.nextafter(.75, 1.)
        xy[1::3, 0] -= 1
        expected = shapely.distance(shapely.points(xy), lines[::4])
        with patch("outshine.geometry.segment_crossings.shapely.STRtree", side_effect=AssertionError):
            actual = segment_clearance(index)(xy, .75)
        np.testing.assert_array_equal(actual, np.where(expected <= .75, expected, np.inf))

    def test_clearance_resumes_sparse_queries_after_an_overlapping_block(self):
        dense = [[(-10., 0.), (-5., 0.)]] * 24
        sparse = [[(1., 0.), (5., 1.)], [(6., 0.), (6., 0.)]]
        boundary = shapely.MultiLineString(dense + sparse)
        x = np.r_[np.linspace(-10., -5., 8192), np.linspace(.5, 7., 2048)]
        xy = np.column_stack((x, .25 * np.sin(x)))
        expected = shapely.distance(shapely.points(xy), boundary)
        expected[expected > .75] = np.inf
        with patch("outshine.geometry.segment_crossings.segment_distance", wraps=segment_distance) as project:
            actual = indexed_boundary_distance(boundary)(xy, .75)
        project.assert_called_once()
        self.assertTrue(np.all(project.call_args.args[0] > 0))
        np.testing.assert_array_equal(actual, expected)

    def test_segment_owners_match_nearest_traversal_across_batches(self):
        lines = shapely.linestrings([
            [(-20, -1), (20, -1)], [(-20, 1), (20, 1)], [(0, 1), (0, 10)],
        ])
        owners = np.array([8, 3, 3])
        xy = np.tile([[0., 0.], [2., 0.], [5., -3.], [5., -3.000001],
                      [0., 10.], [0., 1.], [30., 1.]], (1200, 1))
        for copies in (1, 12):
            index = shapely.STRtree(np.tile(lines, copies))
            priority = np.tile(owners, copies)
            (rows, ids), distances = index.query_nearest(
                shapely.points(xy), max_distance=2., return_distance=True,
            )
            order = np.lexsort((priority[ids], distances, rows))
            _, first = np.unique(rows[order], return_index=True)
            chosen = order[first]
            expected = np.full(len(xy), -1)
            expected[rows[chosen]] = ids[chosen]
            gaps, nearest = segment_clearance(index, owners=priority)(xy, 2.)
            np.testing.assert_array_equal(nearest, expected)
            np.testing.assert_array_equal(gaps[rows[chosen]], distances[chosen])
            self.assertTrue(np.isinf(gaps[expected < 0]).all())

    def test_segment_distance_matches_original_edges_and_endpoints(self):
        rng = np.random.default_rng(925)
        a, b, xy = rng.uniform(-4000., 4000., (3, 4096, 2))
        b[:128] = a[:128]
        xy[128:256] = a[128:256]
        xy[256:384] = b[256:384]
        edges = shapely.linestrings(np.stack((a, b), axis=1))
        expected = shapely.distance(shapely.points(xy), edges)
        np.testing.assert_array_equal(segment_distance(*xy.T, *a.T, *b.T), expected)

    def test_repeated_corner_projections_keep_ties_misses_and_original_order(self):
        edge = shapely.MultiLineString([[(-4, 0), (4, 0)], [(0, -4), (0, 4)]])
        distance = indexed_boundary_distance(edge)
        xy = np.array([[4.5, 0], [9, 9], [1, 1], [-1, 1], [0, 0], [5, 0], [11, -5]])
        copies = 320
        for reach in (0.1, 1.0, None):
            rows, gaps, anchors = distance(xy, reach, project=True)
            actual = distance(np.tile(xy, (copies, 1)), reach, project=True)
            expected = (rows + np.arange(copies)[:, None] * len(xy)).ravel()
            np.testing.assert_array_equal(actual[0], expected)
            np.testing.assert_array_equal(actual[1], np.tile(gaps, copies))
            np.testing.assert_array_equal(actual[2], np.tile(anchors, (copies, 1)))

    def test_narrow_distance_matches_nearest_at_ties_limits_and_batch_edges(self):
        boundary = shapely.MultiLineString([
            [(-1, 0), (1, 0)], [(0, -1), (0, 1)], [(1, 0), (-1, 0)],
        ])
        xy = np.tile([[0, 0], [0.25, 0.25], [1.5, 0], [1.50001, 0], [0.3, -0.1]], (1700, 1))
        distance = indexed_boundary_distance(boundary)
        expected = shapely.distance(boundary, shapely.points(xy))
        expected[expected > 0.5] = np.inf
        np.testing.assert_array_equal(distance(xy, 0.5), expected)
        np.testing.assert_array_equal(distance(xy[:0], 0.5), expected[:0])
        empty = indexed_boundary_distance(shapely.LineString())
        self.assertTrue(np.isinf(empty(xy, 0.5)).all())

    def test_aggregate_fades_from_one_anchor_across_both_sides_of_the_edge(self):
        view = object.__new__(SceneView)
        view.roadside_exposure = lambda xy: np.clip(xy[:, 0] + xy[:, 1] * 5, 0, 1)
        boundary = indexed_boundary_distance(LineString([(0, 0), (1, 0)]))
        for asphalt, sign in ((True, 1), (False, -1)):
            xy = np.array(
                [[x, sign * d] for x in (0, 0.5, 1) for d in (0, 0.1, 0.2, 2)]
            )
            weights = view.roadside_weights(xy, boundary, asphalt=asphalt).reshape(3, 4)
            np.testing.assert_array_equal(weights[:, 0], [0, 0.5, 1])
            np.testing.assert_array_equal(weights[0], 0)
            np.testing.assert_array_equal(weights[:, -1], 0)
            self.assertTrue((np.diff(weights[1:], axis=1) < 0).all())

    def test_junction_dust_follows_exposed_corners_and_respects_built_contacts(self):
        road = box(-5, -2, 5, 2)
        walk = box(-1, -6, 1, -1)
        wall = box(1, -5, 2, -2)
        edges, shoulder = junction_margins(road, walk, (wall,))
        self.assertTrue(shoulder.covers(Point(-1, -2)))
        self.assertTrue(shoulder.disjoint(wall))
        self.assertTrue(road.boundary.covers(shoulder))
        self.assertTrue(shoulder.disjoint(Point(0, -2)))
        self.assertTrue(edges.covers(Point(-1, -2)))
        self.assertTrue(edges.disjoint(wall))
        self.assertTrue(edges.disjoint(Point(0, -2)))
        self.assertTrue(road.union(walk).boundary.covers(edges))
        rounded = box(-1, -6, 1, -2.0000001)
        self.assertTrue(junction_margins(road, rounded, ())[0].covers(Point(-1, -2)))
        separated = box(-1, -6, 1, -2.1)
        self.assertTrue(all(e.is_empty for e in junction_margins(road, separated, ())))

    def test_flush_and_overlapping_walks_leave_only_roadside_shoulders(self):
        road = box(-8, -2, 8, 2)
        walks = box(-5, -6, -3, -2).union(box(3, -6, 5, -1))
        _, shoulder = junction_margins(road, walks, ())
        self.assertTrue(road.boundary.covers(shoulder))
        self.assertEqual(shoulder.intersection(walks).length, 0)
        for x in (-5, -3, 3, 5):
            self.assertTrue(shoulder.covers(Point(x, -2)))

    def test_soil_and_pavement_meet_at_the_sidewalk_end(self):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", LineString([(-12, 0), (12, 0)]), {"class": "minor"}),
                (
                    "transportation",
                    LineString([(0, -12), (0, 0)]),
                    {"class": "path", "subclass": "footway", "surface": "paved"},
                ),
            ],
        )
        site = assemble(source, 10)
        asphalt = site.support.natural_pavement_edges
        soil = site.support.open_shoulder_edges
        approach = LineString([(0, -10), (0, -ROAD_WIDTH["minor"] / 2)])
        walk_radius = ROAD_WIDTH["path"] / 2
        self.assertAlmostEqual(asphalt.distance(approach), walk_radius)
        self.assertAlmostEqual(site.support.walk_terrain_edges.distance(approach), walk_radius)
        self.assertAlmostEqual(soil.distance(approach), walk_radius)
        self.assertTrue(soil.difference(asphalt).is_empty)
        source.features.append(("landcover", box(-10, -10, 10, 10), {"class": "wood"}))
        forest = assemble(source, 10).support.forest_road_contacts
        self.assertAlmostEqual(forest.distance(approach), walk_radius)

    def test_unmapped_open_ground_gets_the_pavement_margin(self):
        road = LineString([(-12, 0), (12, 0)])
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[("transportation", road, {"class": "minor"})],
        )
        meshes = assemble(source, 10)
        edges = meshes.support.natural_pavement_edges
        self.assertIsNone(meshes.support.forest_road_contacts)
        self.assertLess(edges.distance(Point(0, 2.75)), 1e-5)
        self.assertLess(edges.distance(Point(0, -2.75)), 1e-5)
        self.assertFalse(edges.intersects(LineString([(10, -3), (10, 3)])))

    def test_open_road_shoulder_blends_loose_ground_and_stops_at_the_sidewalk(self):
        source = SimpleNamespace(
            lon=50.0,
            lat=40.0,
            metres=np.array([85_400.0, 111_000.0]),
            height=lambda xy: xy @ (0.02, 0.05),
            features=[
                ("transportation", LineString([(-12, 0), (12, 0)]), {"class": "minor"}),
                (
                    "transportation",
                    LineString([(-12, -3.65), (12, -3.65)]),
                    {"class": "path", "subclass": "footway", "surface": "paved"},
                ),
            ],
        )
        site = assemble(source, 10)
        view = object.__new__(SceneView)
        view.local, view.source, view.canopy_seed = site, source, 2083
        vertices, faces = site["ground"]
        substrate = SimpleNamespace(
            sample=lambda lat, lon: np.broadcast_to([0.2, 0.1], (len(lat), 2))
        )
        draw = SurfaceDraw("ground", vertices, faces)
        result = view.inferred_substrate_draw(draw, substrate)
        self.assertEqual(result.material, SUBSTRATE_SURFACES["ground"])
        self.assertIs(result.vertices, vertices)
        self.assertIs(result.faces, faces)
        xy = np.asarray(vertices)[:, :2]
        central = abs(xy[:, 0]) < 3
        near = central & (xy[:, 1] > 2.90) & (xy[:, 1] < 3.15)
        reserved = central & (xy[:, 1] < -2.75) & (xy[:, 1] > -6)
        distant = central & (xy[:, 1] > 2.75 + SHOULDER_WIDTH_M + 1e-5)
        self.assertTrue(near.any() and reserved.any() and distant.any())
        deposit = result.blend[near, 1]
        self.assertTrue((deposit >= 0.1).all())
        self.assertGreater(np.ptp(deposit), 0.2)
        np.testing.assert_allclose(
            (1 - deposit) / 0.9, result.blend[near, 0] / 0.2, atol=1e-6
        )
        untouched = result.blend[reserved | distant]
        np.testing.assert_allclose(untouched, np.broadcast_to([0.2, 0.1], untouched.shape))
        ground = indexed_surface_elevations((vertices, faces))
        view.soil_surfaces = {}
        view.floodplain_forest = view.herbaceous_wetland = view.clay_badland = None
        view.weather_state = None
        view.natural_substrate = substrate
        view.surfaces = lambda **_: iter((("ground", vertices, faces),))
        view.ground_blend = lambda *_: None
        rendered = tuple(view.surface_draws(crown_sites=None))
        self.assertGreater(sum(len(part.faces) for part in rendered), len(faces))
        for part in rendered:
            centres = part.vertices[part.faces].mean(axis=1)
            np.testing.assert_allclose(
                ground(centres[:, :2]), centres[:, 2], rtol=0, atol=2e-6
            )

    def test_volcanic_footpaths_use_only_native_ribbons(self):
        scene = SimpleNamespace(
            local=LocalGeometry(support=SupportProducts(native_footpaths=box(-1, -1, 2, 2))),
            volcanic_exposures={
                BASALT_FORM: SimpleNamespace(sample=lambda points: np.ones(len(points)))
            },
            substrate_blends={},
        )
        vertices = np.array(
            [[0, 0, 0], [1, 0, 0], [0, 1, 0], [3, 0, 0], [4, 0, 0], [3, 1, 0]]
        )
        faces = np.array([[0, 1, 2], [3, 4, 5]])
        mixed, original = SceneView.volcanic_surfaces(
            scene, "unpaved path", vertices, faces
        )
        materials = VOLCANIC_SURFACES[BASALT_FORM]
        self.assertEqual(mixed[0], materials["unpaved path"])
        self.assertEqual(original[0], "unpaved path")
        np.testing.assert_array_equal(original[2], faces[1:])
        road = DRY_ROAD_MATERIALS["ground"]
        self.assertEqual(GROUND_BLENDS[materials[road]], BASALT_GROUND)
        self.assertEqual(GROUND_BLENDS[materials["ground"]], BASALT_GROUND)
        folded = VOLCANIC_SURFACES[PAHOEHOE_FORM]
        self.assertEqual(GROUND_BLENDS[folded["ground"]], PAHOEHOE_GROUND)
        self.assertEqual(GROUND_BLENDS[folded["unpaved path"]], PAHOEHOE_GROUND)

    def test_volcanic_paved_margin_uses_only_existing_shoulder_weights(self):
        scene = SimpleNamespace(
            volcanic_exposures={
                BASALT_FORM: SimpleNamespace(sample=lambda points: np.ones(len(points)))
            },
            ground_blend=lambda name, points: np.array([0.6, 0.2, 0, 0, 0, 0]),
            substrate_blends={},
        )
        points = np.array(
            [[0, 0, 0], [1, 0, 0], [0, 1, 0], [3, 0, 0], [4, 0, 0], [3, 1, 0]]
        )
        faces = np.array([[0, 1, 2], [3, 4, 5]])
        mixed, paved = SceneView.volcanic_surfaces(
            scene, "sidewalk", points, faces
        )
        self.assertEqual(GROUND_BLENDS[mixed[0]], BASALT_GROUND)
        np.testing.assert_array_equal(
            scene.substrate_blends[id(mixed[1])], [0.6, 0.2, 0]
        )
        np.testing.assert_array_equal(paved[2], faces[1:])

    def test_volcanic_contacts_select_dominant_crust_with_combined_coverage(self):
        scene = SimpleNamespace(
            volcanic_exposures={
                BASALT_FORM: SimpleNamespace(sample=lambda points: np.full(len(points), 0.2)),
                PAHOEHOE_FORM: SimpleNamespace(sample=lambda points: np.full(len(points), 0.8)),
            },
            substrate_blends={},
        )
        points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]])
        (material, vertices, _), = SceneView.volcanic_surfaces(
            scene, "ground", points, np.array([[0, 1, 2]])
        )
        self.assertEqual(GROUND_BLENDS[material], PAHOEHOE_GROUND)
        np.testing.assert_allclose(scene.substrate_blends[id(vertices)], 1)

    def test_track_wear_skips_pavement_and_keeps_imported_aggregate(self):
        features = [
            (LineString([(-10, y), (10, y)]), tags)
            for y, tags in enumerate((
                {"class": "track", "tracktype": "grade1"},
                {"class": "path", "surface": "ground"},
                {"class": "service", "surface": "asphalt"},
                {"class": "track", "tracktype": "grade2"},
                {"class": "track", "surface": "dirt"},
            ))
        ]
        with patch("outshine.terrain.native_tracks.at_grade_width", wraps=at_grade_width) as width:
            tracks = native_tracks(iter(features), box(-12, -5, 12, 10), tracks_only=True)
        self.assertEqual([call.args[0] for call in width.call_args_list], [tags for _, tags in features[3:]])
        self.assertFalse(tracks.footprint.covers(Point(0, 3)))
        self.assertTrue(tracks.footprint.covers(Point(0, 5)))

    def test_procedural_track_wear_matches_across_two_fitted_road_meshes(self):
        source = SimpleNamespace(lon=21., lat=45., metres=np.array([78800., 111132.]))
        extent = box(-16, -8, 16, 10)
        features = [
            (LineString([(-15, 0), (15, 0)]), {"class": "track"}),
            (LineString([(-15, 5), (15, 5)]), {"class": "track", "surface": "gravel"}),
            (LineString([(-15, -5), (15, -5)]), {"class": "service", "surface": "ground"}),
        ]
        tracks = native_tracks(features, extent, tracks_only=True)
        self.assertTrue(tracks.footprint.covers(Point(0, 0)))
        self.assertFalse(tracks.footprint.covers(Point(0, 5)))
        self.assertFalse(tracks.footprint.covers(Point(0, -5)))
        profiles = np.column_stack((np.zeros(65), np.linspace(-1.25, 1.25, 65)))
        pressure = np.linspace(0.15, 0.9, len(profiles))
        distances = (
            indexed_boundary_distance(tracks.tyres), indexed_boundary_distance(tracks.footprint.boundary),
        )
        np.testing.assert_allclose(
            tracks.vegetation_blend(profiles, pressure, distances=distances),
            tracks.vegetation_blend(profiles, pressure),
            atol=1e-7,
        )

        def road(left, right, y):
            xy = np.array([[left, y - 1.25], [right, y - 1.25], [right, y + 1.25], [left, y + 1.25]])
            return "unpaved road", np.c_[xy, 8 + xy @ (0.04, 0.08)], np.array([[0, 1, 2], [0, 2, 3]])

        scene = SimpleNamespace(source=source, eye=np.array([100., 0., 7.]), canopy_seed=2083, substrate_blends={})
        road_cells = [road(-14, 0, 0), road(0, 14, 0)]
        gravel = road(-14, 14, 5)
        seam_weights = []
        with patch("outshine.world.scene.track_pressure", side_effect=lambda source, xy, seed: np.full(len(xy), 0.65)):
            for fitted in road_cells:
                draws = list(SceneView.procedural_road_draws(scene, (fitted,), tracks))
                self.assertEqual({name for name, *_ in draws}, {NATIVE_ROAD})
                positions = np.concatenate([v for _, v, _ in draws])
                weights = np.concatenate([scene.substrate_blends[id(v)] for _, v, _ in draws])
                np.testing.assert_allclose(positions[:, 2], 8 + positions[:, :2] @ (0.04, 0.08), atol=1e-7)
                area = sum(shapely.area(shapely.polygons(v[f, :2])).sum() for _, v, f in draws)
                self.assertAlmostEqual(area, 35.0, places=5)
                seam = np.isclose(positions[:, 0], 0)
                tyre = seam & np.isclose(np.abs(positions[:, 1]), TYRE_OFFSET_M, atol=1e-6)
                centre = seam & np.isclose(positions[:, 1], 0.)
                self.assertTrue(tyre.any())
                self.assertTrue(centre.any())
                self.assertTrue((weights[tyre] > 0).all())
                self.assertTrue((weights[centre] < 0).all())
                seam_weights.append((weights[tyre].mean(), weights[centre].mean()))
        np.testing.assert_allclose(*seam_weights, atol=1e-6)
        [unchanged] = SceneView.procedural_road_draws(scene, (gravel,), tracks)
        self.assertEqual(unchanged[0], "unpaved road")
        self.assertIs(unchanged[1], gravel[1])
        paved = [("road", *gravel[1:]), ("paving", *road_cells[0][1:])]
        with patch.object(type(tracks), "partition_edges", side_effect=AssertionError):
            self.assertEqual(list(SceneView.procedural_road_draws(scene, iter(paved), tracks)), paved)

    def test_eager_wear_keeps_deferred_panels_and_skips_distant_tyres(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.array([111320., 111132.]))
        scene = SimpleNamespace(source=source, eye=np.array([0., 0., 2.]), canopy_seed=8, substrate_blends={})
        runs = [[(x, .2), (x + 1, .2)] for x in range(-10, 510, 5)]
        tracks = NativeTracks(
            box(-20, -2, 520, 2), shapely.MultiLineString(runs), LineString([(-20, 0), (520, 0)]),
        )

        def road(x):
            xy = np.array([[x, -1.], [x+2, -1.], [x+2, 1.], [x, 1.]])
            return "unpaved road", np.c_[xy, np.zeros(4)], np.array([[0, 1, 2], [0, 2, 3]])

        pending = {}
        with patch.object(NativeTracks, "partition_edges", autospec=True, side_effect=NativeTracks.partition_edges) as cut:
            local = list(SceneView.procedural_road_draws(scene, [road(0), road(400)], tracks, deferred_tracks=pending))
            self.assertTrue(any(name == NATIVE_ROAD for name, *_ in local))
            [finish] = pending.values()
            self.assertTrue(any(name == NATIVE_ROAD for name, *_ in finish()))
            cut.assert_called_once()
            tyres = cut.call_args.args[0].tyres.geoms
            self.assertIn(LineString([(0, .2), (1, .2)]), tyres)
            self.assertIn(LineString([(400, .2), (401, .2)]), tyres)
            self.assertNotIn(LineString([(200, .2), (201, .2)]), tyres)

    def test_only_remote_fitted_tracks_defer_wear_and_replay_exactly(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.array([111320., 111132.]))
        scene = SimpleNamespace(source=source, eye=np.array([0., 0., 2.]), canopy_seed=8, substrate_blends={})
        tracks = native_tracks(
            [(LineString([(220, 0), (450, 0)]), {"class": "track"})],
            box(200, -20, 460, 20), tracks_only=True,
        )
        faces = np.array([[0, 1, 2], [0, 2, 3]])

        def road(x):
            xy = np.array([[x, -1.], [x+20, -1.], [x+20, 1.], [x, 1.]])
            return "unpaved road", np.c_[xy, xy[:, 0] * .01], faces

        pending = {}
        remote = road(400)
        original = list(SceneView.procedural_road_draws(scene, [remote], tracks))
        [base] = SceneView.procedural_road_draws(scene, [remote], tracks, deferred_tracks=pending)
        self.assertTrue(np.shares_memory(base[2], faces))
        refined = list(pending.pop(id(base[2]))())
        for (name, v, f), (material, points, indices, blend) in zip(original, refined, strict=True):
            self.assertEqual(name, material)
            np.testing.assert_array_equal(points, v)
            np.testing.assert_array_equal(indices, f)
            np.testing.assert_array_equal(blend, scene.substrate_blends.get(id(v)))
        with (
            patch.object(type(tracks), "partition_edges", autospec=True, side_effect=type(tracks).partition_edges) as cut,
            patch("outshine.world.scene.indexed_boundary_distance", wraps=indexed_boundary_distance) as index,
        ):
            groups = list(SceneView.procedural_road_draws(scene, [road(360), remote], tracks, deferred_tracks=pending))
            self.assertEqual(set(pending), {id(f) for _, _, f in groups})
            self.assertEqual(len(pending), 2)
            cut.assert_not_called()
            index.assert_not_called()
            for finish in pending.values():
                self.assertTrue(any(name == NATIVE_ROAD for name, *_ in finish()))
            cut.assert_called_once()
            self.assertEqual(index.call_count, 2)
        pending.clear()
        for x, eye in ((240, 0), (400, 401)):
            scene.eye[0] = eye
            list(SceneView.procedural_road_draws(scene, [road(x)], tracks, deferred_tracks=pending))
            self.assertFalse(pending)

    def test_local_gravel_miss_leaves_contours_for_visible_tracks_only(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.array([111320., 111132.]))
        scene = SimpleNamespace(source=source, eye=np.array([0., 0., 2.]), canopy_seed=8, substrate_blends={})
        tracks = native_tracks(
            [(LineString([(x, 0), (x+30, 0)]), {"class": "track"}) for x in (300, 400, 500, 600)],
            box(290, -20, 640, 20), tracks_only=True,
        )
        faces = np.array([[0, 1, 2], [0, 2, 3]])

        def road(x):
            xy = np.array([[x, -1.], [x+20, -1.], [x+20, 1.], [x, 1.]])
            return "unpaved road", np.c_[xy, xy[:, 0] * .01], faces

        for x in (720, 400):
            pending = {}
            with patch.object(type(tracks), "partition_edges", autospec=True, side_effect=type(tracks).partition_edges) as cut:
                _local, active, hidden = SceneView.procedural_road_draws(
                    scene, [road(0), road(x), road(500)], tracks, deferred_tracks=pending,
                )
                self.assertEqual(set(pending), {id(active[2]), id(hidden[2])})
                cut.assert_not_called()
                refined = list(pending[id(active[2])](visible=[active[1:3]]))
                if x == 720:
                    cut.assert_not_called()
                    self.assertEqual(refined, [(*active, None)])
                else:
                    cut.assert_called_once()
                    self.assertTrue(any(name == NATIVE_ROAD for name, *_ in refined))
                    footprint = cut.call_args.args[0].footprint
                    self.assertTrue(footprint.intersects(box(405, -1, 410, 1)))
                    self.assertTrue(footprint.disjoint(box(505, -1, 510, 1)))

        # One fitted mesh can contain both the visible and occluded roads.
        vertices = np.vstack([road(x)[1] for x in (400, 500)])
        cells = np.vstack((faces, faces + 4))
        pending = {}
        [base] = SceneView.procedural_road_draws(
            scene, [("unpaved road", vertices, cells)], tracks, deferred_tracks=pending,
        )
        mask = np.array([False, False, True, True])
        shadow, *details = pending[id(base[2])](visible=[(vertices, cells[~mask])], hidden=mask)
        self.assertEqual(shadow[0], "unpaved road")
        self.assertIs(shadow[1], vertices)
        np.testing.assert_array_equal(shadow[2], cells[mask])
        self.assertTrue(any(name == NATIVE_ROAD for name, *_ in details))
        for _, points, indices, _ in details:
            self.assertLessEqual(points[indices, 0].max(), 420.)

    def test_gravel_at_window_seam_does_not_force_remote_track_cuts(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.array([111320., 111132.]))
        scene = SimpleNamespace(source=source, eye=np.array([0., 0., 2.]), canopy_seed=8, substrate_blends={})
        vertices = np.array([[x, y, 0.] for x in (250., 260., 400., 410.) for y in (-1., 1.)])
        faces = np.array([[0, 2, 3], [4, 6, 7], [0, 3, 1], [4, 7, 5]])
        road = ("unpaved road", vertices, faces)
        pending = {}
        for start in (400, 240):
            tracks = native_tracks(
                [(LineString([(start, 0), (420, 0)]), {"class": "track"})],
                box(230, -20, 430, 20), tracks_only=True,
            )
            groups = list(SceneView.procedural_road_draws(scene, [road], tracks, deferred_tracks=pending))
            if start == 400:
                local, remote = groups
                np.testing.assert_array_equal(local[2], faces[::2])
                np.testing.assert_array_equal(remote[2], faces[1::2])
                self.assertEqual(set(pending), {id(remote[2])})
                refined = pending.pop(id(remote[2]))()
                self.assertTrue(any(name == NATIVE_ROAD for name, *_ in refined))
            else:
                self.assertFalse(pending)
                self.assertTrue(any(name == NATIVE_ROAD for name, *_ in groups))

    def test_dryland_native_tracks_share_the_ground_and_preserve_mapped_surfaces(self):
        def route(offset, **tags):
            return "transportation", LineString([(-10, offset), (10, offset)]), tags

        source = SimpleNamespace(
            lon=-113.35,
            lat=31.89,
            metres=np.array([94500, 111132]),
            height=lambda xy: xy @ (0.02, 0.06),
            features=[
                route(0, **{"class": "track"}),
                route(5, **{"class": "track", "surface": "gravel"}),
                route(10, **{"class": "track", "tracktype": "grade2"}),
                route(-7, **{"class": "minor", "surface": "unpaved"}),
                route(-12, **{"class": "service", "surface": "dirt"}),
            ],
        )
        meshes = assemble(source, 14, dryland_tracks=True)
        tracks = meshes.support.native_tracks
        self.assertTrue(tracks.footprint.covers(Point(0, 0)))
        self.assertTrue(tracks.footprint.covers(Point(0, -12)))
        for offset in (-7, 5, 10):
            self.assertFalse(tracks.footprint.covers(Point(0, offset)))
        parent = "sonoran gravelly soil"
        material = DRY_ROAD_MATERIALS[parent]
        target = GROUND_BLENDS[material]
        for name in (material, target):
            _, colour, roughness = surface_properties(name)
            self.assertEqual((colour, roughness), surface_properties(parent)[1:])
            self.assertEqual(SURFACE_DETAIL[name], SURFACE_DETAIL[parent])
        self.assertEqual(
            surface_detail_scale(SURFACE_DETAIL[material], material),
            surface_detail_scale(SURFACE_DETAIL[parent], parent),
        )
        scene = SimpleNamespace(
            source=source,
            local=meshes,
            canopy_seed=2083,
            soil_surfaces={"ground": parent},
            native_road_material=material,
            sand_area=None,
            birch_atlas=None,
            mangrove_atlas=None,
            summit_atlas=None,
        )
        scene.native_route = lambda name: SceneView.native_route(scene, name)
        support = meshes["unpaved road"]
        batches = {
            name: (points, faces)
            for name, points, faces in SceneView.local_material(
                scene, "unpaved road", *support
            )
        }
        stations = np.array([(-4, TYRE_OFFSET_M), (-4, 0), (-4, 1.25)])
        heights = indexed_surface_elevations(support)(stations)
        np.testing.assert_allclose(heights, source.height(stations))
        relief = indexed_surface_elevations(batches[material])(stations) - heights
        self.assertLess(relief[0], -0.008)
        np.testing.assert_allclose(relief[1:], 0, atol=1e-8)
        points, _ = batches[material]
        wear = SceneView.ground_blend(scene, material, points)
        self.assertGreater(wear.max(), 0.5)
        self.assertTrue(np.all(wear[np.isclose(points[:, 1], 1.25)] == 0))
        self.assertIn("unpaved road", batches)

    def test_fitted_bank_preserves_cover_boundaries_and_fades_to_native_grass(self):
        xy = np.array([[0.0, 0], [4, 0], [4, 3], [0, 3]])
        slope = Mesh(np.c_[xy, 0.6 * xy[:, 0]], np.array([[0, 1, 2], [0, 2, 3]]))
        bank = SimpleNamespace(
            footprint=box(0, 0, 4, 3),
            exterior=LineString([(0, 0), (0, 3)]),
            surface=SimpleNamespace(mesh=slope),
        )
        scene = MeshBuffers()
        scene.add("grass", slope.vertices + [10, 0, 6], slope.triangles)
        grass_bank = draw_bank_cover(
            scene, [bank], {"grass": box(0, 0, 2.5, 3), "meadow": box(3, 0, 4, 3)}
        )
        for name, expected in (("grass", 7.5), ("ground", 1.5), ("meadow", 3)):
            vertices, faces = map(np.asarray, scene[name])
            if name == "grass":
                faces = next(
                    f
                    for label, _, f in grass_bank.surfaces(vertices, faces)
                    if label == GRASS_BANK
                )
            self.assertAlmostEqual(
                shapely.area(shapely.polygons(vertices[faces, :2])).sum(), expected
            )
            np.testing.assert_allclose(vertices[:, 2], 0.6 * vertices[:, 0], atol=1e-7)
        vertices, faces = map(np.asarray, scene["grass"])
        reference = SceneView.__new__(SceneView)
        reference.local = LocalGeometry(
            scene, support=SupportProducts(grass_bank=grass_bank)
        )
        reference.soil_surfaces = {}
        reference.birch_atlas = reference.mangrove_atlas = reference.sand_area = (
            reference.summit_atlas
        ) = None
        labelled = list(reference.local_material("grass", vertices, faces))
        self.assertEqual([name for name, _, _ in labelled], [GRASS_BANK, "grass"])
        np.testing.assert_array_equal(labelled[1][2], slope.triangles)
        weights = reference.ground_blend(GRASS_BANK, vertices)
        np.testing.assert_array_equal(weights[: len(slope.vertices)], 0)
        np.testing.assert_array_equal(weights[vertices[:, 0] == 0], 0)
        self.assertGreater(weights.max(), 0.5)
        values = grass_bank.density(np.array([[1.5, 1.5], [0, 1.5], [11, 1.5]]))
        self.assertLess(values[0], 0.8)
        np.testing.assert_allclose(values[1:], 1)
        # Retessellation may reorder vertices and place samples inside prior faces.
        face = labelled[0][2][0]
        remeshed = np.vstack((vertices[face], vertices[face].mean(axis=0)))
        triangles = np.array([[2, 0, 3], [1, 2, 3], [0, 1, 3]])
        [(label, _, faces)] = grass_bank.surfaces(remeshed, triangles)
        self.assertEqual(label, GRASS_BANK)
        np.testing.assert_array_equal(faces, triangles)
        np.testing.assert_allclose(
            grass_bank.weights(remeshed), np.r_[weights[face], weights[face].mean()]
        )

    def test_centre_blocks_preserve_priority_holes_edges_and_partial_last_block(self):
        x, y = np.meshgrid(np.arange(43), np.arange(25))
        xy = np.column_stack((x.ravel(), y.ravel())).astype(float)
        base = np.where(xy[:, 0] == 8, 1, 0)
        patch = box(1, 1, 18, 21).difference(box(4, 4, 9, 9))
        paving = shapely.MultiPolygon((patch, box(39, 19, 45, 29)))
        footprints = {3: paving, 2: box(6, 3, 25, 20), 4: shapely.Polygon()}
        for mask in (None, 0):
            expected = surface_labels(shapely.points(xy), base, footprints, cover_base=mask)
            actual = _label_centres(xy, base, footprints, mask)
            np.testing.assert_array_equal(actual, expected, strict=True)
        # Broad overlaps trigger the point index after some lower-priority writes.
        stacked = {i: box(-1, -1, 50, 50) for i in range(2, 14)}
        np.testing.assert_array_equal(_label_centres(xy, base, stacked, 0), np.where(base, 1, 2))

    def test_terrain_material_priority_keeps_polygon_boundaries_outside(self):
        paving = shapely.MultiPolygon((box(0, 0, 4, 4), box(8, 0, 10, 2)))
        road = box(2, -1, 6, 5)
        points = shapely.points([(3, 2), (4, 2), (9, 1), (8, 1), (5, 3)])
        labels = surface_labels(points, np.full(5, 7), {3: paving, 1: road})
        np.testing.assert_array_equal(labels, [3, 1, 3, 7, 1])

    def test_dry_ford_remains_connected_to_both_mapped_approaches(self):
        props = {"class": "path", "subclass": "footway", "surface": "paved"}
        axes = [
            LineString([(start, 0), (stop, 0)])
            for start, stop in ((-16, -4), (-4, 4), (4, 16))
        ]
        source = SimpleNamespace(
            height=lambda xy: 0.03 * xy[:, 0],
            features=[
                ("transportation", axes[0], props),
                ("transportation", axes[1], props | {"brunnel": "ford"}),
                ("transportation", axes[2], props),
            ],
        )
        meshes = assemble(source, 16)
        checks = np.column_stack((np.linspace(-15, 15, 61), np.zeros(61)))
        measured = indexed_surface_elevations(meshes["sidewalk"])(checks)
        np.testing.assert_allclose(measured, source.height(checks), atol=1e-6)
        self.assertNotIn("bridge deck", meshes)

    def test_native_wheel_ruts_leave_the_track_centre_and_solved_support_intact(self):
        self.assertEqual(
            surface_properties(NATIVE_ROAD)[1], surface_properties(NATIVE_TREAD)[1]
        )
        native = LineString([(-12, 0), (0, 0), (10, 0)])
        gravel = LineString([(10, 0), (14, 0)])
        source = SimpleNamespace(
            lon=105.9,
            lat=47.7,
            metres=np.array([75000, 111132]),
            height=lambda xy: 0.12 * xy[:, 0] + 0.15 * xy[:, 1],
            features=[
                ("transportation", native, {"class": "minor", "surface": "unpaved"}),
                ("transportation", gravel, {"class": "minor", "surface": "gravel"}),
            ],
        )
        meshes = assemble(source, 14, native_dirt=True)
        tracks = meshes.support.native_tracks
        points = np.array(
            [(-4, -TYRE_OFFSET_M), (-4, 0), (-4, TYRE_OFFSET_M), (-4, 2), (12, 0)]
        )
        np.testing.assert_allclose(tracks.wear(points), (1, 0, 1, 0, 0))
        self.assertFalse(tracks.footprint.covers(Point(12, 0)))
        weak = tracks.soil_relief(points, np.full(len(points), 0.25))
        strong = tracks.soil_relief(points, np.full(len(points), 0.8))
        self.assertLess(strong[0], -0.060)
        self.assertGreater(weak[0], -0.010)
        np.testing.assert_array_equal(strong[[1, 3, 4]], 0)
        np.testing.assert_array_equal(strong[[0, 2]], strong[0])

        scene = SimpleNamespace(
            source=source,
            local=meshes,
            canopy_seed=2083,
            sand_area=None,
            soil_surfaces={},
            eye=np.array([0.0, 0.0, 1.7]),
            substrate_blends={},
            native_route=lambda name: (NATIVE_ROAD, tracks.footprint),
            birch_atlas=None,
            mangrove_atlas=None,
            summit_atlas=None,
        )
        road = meshes["unpaved road"]
        batches = {
            name: (vertices, faces)
            for name, vertices, faces in SceneView.local_material(
                scene, "unpaved road", *road
            )
        }
        height = source.height(points)
        rendered = indexed_surface_elevations(batches[NATIVE_ROAD])(points[:4])
        self.assertTrue((rendered[[0, 2]] < height[[0, 2]] - 0.007).all())
        np.testing.assert_allclose(rendered[[1, 3]], height[[1, 3]])
        self.assertAlmostEqual(
            support_height(batches["unpaved road"], points[4]).max(), height[4]
        )
        np.testing.assert_allclose(indexed_surface_elevations(road)(points), height)

    def test_sand_ruts_reuse_the_ground_material_and_keep_the_solved_support(self):
        route = LineString([(-10, 0), (10, 0)])
        gravel = LineString([(-10, 4), (10, 4)])
        source = SimpleNamespace(
            lon=35.4,
            lat=29.5,
            metres=np.array([97000, 111132]),
            height=lambda xy: xy @ (0.12, 0.15),
            features=[
                ("landcover", box(-12, -5, 12, 8), {"class": "sand"}),
                ("landcover", box(5, -2, 12, 2), {"class": "rock"}),
                ("transportation", route, {"class": "track"}),
                ("transportation", gravel, {"class": "track", "surface": "gravel"}),
            ],
        )
        meshes = assemble(source, 12)
        tracks = meshes.support.sandy_tracks
        tyre = (-5, TYRE_OFFSET_M)
        rim = (-5, TYRE_OFFSET_M + 0.25)
        shoulder = (-5, ROAD_WIDTH["track"] / 2)
        points = np.array([tyre, rim, shoulder, (-5, 0), (7, TYRE_OFFSET_M), (-5, 4)])
        strengths = {0xB90F: 0.50, 0x93E5: 0.50, 0xBA37: 0.97, 0x5D91: 0.50, 0xDE41: 0.20}

        def strong_traffic(source, xy, seed, scale):
            return np.full(len(xy), strengths[seed ^ 2083])

        with patch("outshine.terrain.native_tracks.patch_density", side_effect=strong_traffic):
            displacements, wear = tracks.sand_surface(points, source, 2083)
        self.assertLess(displacements[0], -0.03)
        self.assertGreater(displacements[1], 0.01)
        np.testing.assert_array_equal(displacements[2:], 0)
        self.assertFalse(tracks.footprint.covers(Point(7, 0)))
        self.assertFalse(tracks.footprint.covers(Point(-5, 4)))
        self.assertGreater(wear[0], 0.9)
        self.assertGreater(wear[0], wear[1])
        np.testing.assert_array_equal(wear[2:], 0)

        scene = SimpleNamespace(
            source=source,
            local=meshes,
            canopy_seed=2083,
            sand_area=source.features[0][1],
            sand=None,
            observed_sand_surfaces=(),
            eye=np.array([0.0, 0.0, 1.7]),
            soil_surfaces={},
            substrate_blends={},
            native_route=lambda name: (None, None),
            birch_atlas=None,
            mangrove_atlas=None,
            summit_atlas=None,
        )
        road = meshes["unpaved road"]
        with patch("outshine.terrain.native_tracks.patch_density", side_effect=strong_traffic):
            batches = {
                name: (vertices, faces)
                for name, vertices, faces in SceneView.local_material(
                    scene, "unpaved road", *road
                )
            }
        np.testing.assert_allclose(
            indexed_surface_elevations(road)(points), source.height(points), atol=1e-10
        )
        rutted_sand = SAND_RUT_MATERIALS["sand"]
        surface = surface_properties(rutted_sand)
        self.assertEqual(surface, surface_properties("sand"))
        self.assertEqual(SURFACE_DETAIL[surface[0]], SAND_DETAIL)
        self.assertEqual(GROUND_BLENDS[rutted_sand], SAND_WHEEL_WEAR)
        self.assertEqual(surface_properties(SAND_WHEEL_WEAR)[1:], surface[1:])
        self.assertEqual(SURFACE_DETAIL[SAND_WHEEL_WEAR], SAND_DETAIL)
        self.assertLess(
            surface_detail_scale(SAND_DETAIL, SAND_WHEEL_WEAR)[2],
            surface_detail_scale(SAND_DETAIL, surface[0])[2],
        )
        rendered = indexed_surface_elevations(batches[rutted_sand])([tyre, shoulder])
        self.assertLess(rendered[0], source.height(np.array([tyre]))[0])
        self.assertAlmostEqual(rendered[1], source.height(np.array([shoulder]))[0])
        self.assertAlmostEqual(
            support_height(batches["unpaved road"], (-5, 4)).max(), 0.0
        )
        ground = list(SceneView.local_material(scene, "ground", *meshes["ground"]))
        self.assertIn("sand", [name for name, *_ in ground])
        scene.sand = SAND_PROFILES["wadi-valley"]
        profile_ruts = SAND_RUT_MATERIALS[scene.sand.sand]
        profile_wear = SAND_WEAR_MATERIALS[scene.sand.sand]
        self.assertEqual(GROUND_BLENDS[profile_ruts], profile_wear)
        self.assertEqual(surface_properties(profile_wear)[1:], surface_properties(profile_ruts)[1:])
        with patch("outshine.terrain.native_tracks.patch_density", side_effect=strong_traffic):
            np.testing.assert_array_equal(
                SceneView.ground_blend(scene, profile_ruts, points), wear
            )
        batches = {
            name: (vertices, faces)
            for name, vertices, faces in SceneView.local_material(
                scene, "unpaved road", *road
            )
        }
        self.assertIn(profile_ruts, batches)
        self.assertAlmostEqual(
            support_height(batches["unpaved road"], (-5, 4)).max(), 0.0
        )

    def test_wind_erases_a_sandy_trace_and_leaves_an_older_offset_trace(self):
        route = LineString([(-20, 0), (20, 0)])
        source = SimpleNamespace(
            lon=35.4,
            lat=29.5,
            metres=np.array([97000, 111132]),
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("landcover", box(-20, -5, 20, 5), {"class": "sand"}),
                ("transportation", route, {"class": "track"}),
            ],
        )
        tracks = assemble(source, 12).support.sandy_tracks
        sites = np.array([
            [-4, TYRE_OFFSET_M],
            [4, TYRE_OFFSET_M],
            [4, TYRE_OFFSET_M - 0.30],
            [4, -TYRE_OFFSET_M - 0.30],
            [4, -TYRE_OFFSET_M + 0.30],
        ])

        def field(source, feet, seed, scale):
            if seed == 2083 ^ 0xDE41:
                return np.where(feet[:, 0] > 0.0, 1.0, 0.0)
            strengths = {0xB90F: 0.5, 0x93E5: 0.0625}
            return np.full(len(feet), strengths.get(seed ^ 2083, 0.3))

        with patch("outshine.terrain.native_tracks.patch_density", side_effect=field):
            relief, wear = tracks.sand_surface(sites, source, 2083)
        self.assertEqual(relief[0], 0.0)
        np.testing.assert_array_equal(wear[:2], 0.0)
        self.assertLess(relief[2], -0.015)
        self.assertGreater(wear[2], 0.3)
        np.testing.assert_allclose(relief[2:4], relief[2])
        np.testing.assert_allclose(wear[2:4], wear[2])
        self.assertEqual(relief[4], 0.0)
        self.assertEqual(wear[4], 0.0)

    def test_sand_draw_refinement_resolves_a_gap_between_worn_sections(self):
        route = LineString([(-6, 0), (6, 0)])
        source = SimpleNamespace(
            lon=35.4,
            lat=29.5,
            metres=np.array([97000, 111132]),
            height=lambda xy: xy[:, 0] * 0.05,
            features=[
                ("landcover", box(-6, -3, 6, 3), {"class": "sand"}),
                ("transportation", route, {"class": "track"}),
            ],
        )
        tracks = assemble(source, 6).support.sandy_tracks
        xy = np.array(
            [(x, TYRE_OFFSET_M + y) for x in (-4, 4) for y in (-0.34, 0, 0.34)]
        )
        vertices = np.column_stack((xy, source.height(xy)))
        faces = np.array([[0, 3, 1], [1, 3, 4], [1, 4, 2], [2, 4, 5]])
        refined, indices = tracks.refine_sand_draw(vertices, faces, [0, 0, 1.7])
        stations = np.array([[-2, TYRE_OFFSET_M], [0, TYRE_OFFSET_M]])
        np.testing.assert_allclose(
            indexed_surface_elevations((refined, indices))(stations),
            source.height(stations),
            atol=1e-11,
        )

        def traffic(source, feet, seed, scale):
            if seed == 2083 ^ 0xBA37:
                return np.where(abs(feet[:, 0]) >= 1, 0.98, 0.2)
            return np.full(len(feet), 0.2)

        with patch("outshine.terrain.native_tracks.patch_density", side_effect=traffic):
            relief, _ = tracks.sand_surface(refined, source, 2083)
        refined[:, 2] += relief
        visible = indexed_surface_elevations((refined, indices))(stations)
        self.assertLess(visible[0] - source.height(stations)[0], -0.02)
        self.assertAlmostEqual(visible[1], 0.0)

    def test_mixed_paving_bend_closes_outer_wedge_without_extending_free_ends(self):
        stone = (LineString([(-4, 0), (0, 0)]), {"class": "path", "surface": "sett"})
        tags = {"class": "path", "surface": "concrete"}
        concrete = (LineString([(0, 0), (3, 3)]), tags)
        domain = box(-6, -6, 6, 6)
        routes = at_grade_routes([stone, concrete], domain)
        walk = routes["paving"].union(routes["sidewalk"])
        self.assertTrue(walk.covers(Point(0, 0).buffer(0.85)))
        self.assertTrue(routes["paving"].disjoint(Point(0.2, -0.7)))
        self.assertFalse(walk.covers(Point(-4.1, 0)))
        reversed_routes = at_grade_routes([(concrete[0].reverse(), tags), stone], domain)
        for material in ("paving", "sidewalk"):
            self.assertTrue(routes[material].equals(reversed_routes[material]))
        separate = (LineString([(0.2, 0), (3, 3)]), tags)
        detached = at_grade_routes([stone, separate], domain)
        self.assertFalse(detached["sidewalk"].covers(Point(0.2, -0.7)))

    def test_paved_bend_preserves_mapped_carriageway_area_at_the_outer_corner(self):
        tags = {"class": "path", "surface": "concrete"}
        carriageway = box(0.15, -2, 2, -0.1)
        routes = at_grade_routes(
            [
                (LineString([(-4, 0), (0, 0)]), tags),
                (LineString([(0, 0), (0, 4)]), tags),
                (carriageway, {"class": "service"}),
            ],
            box(-6, -6, 6, 6),
        )
        self.assertTrue(routes["road"].equals(carriageway))
        self.assertTrue(routes["sidewalk"].covers(Point(0.1, -0.5)))

    def test_landing_dust_stops_at_the_wall_and_requires_soil_at_both_ends(self):
        rim = np.array([[0, 0, 2], [1, 0, 2], [2, 0, 2], [3, 0, 2]], dtype=float)
        walls = [(rim[[[0, 1], [1, 2], [2, 3]]], 2.0)]
        walk = np.vstack((rim, [[1, 1, 2], [3.5, 0, 2]]))
        soil = np.vstack((rim, [[1, -1, 2], [3.5, 0, 2]]))
        faces = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 5, 4]])
        walks = [(walk, faces)]
        ground = [(soil, faces[:, ::-1])]
        edges = stair_soil_edges(walls, walks, ground)
        self.assertTrue(edges.equals(LineString([(0, 0), (3.5, 0)])))

        # A lower pavement continues under the raised middle of the landing.
        raised = [(rim[[[0, 1], [2, 3]]], 2.0), (rim[[[1, 2]]], 2.8)]
        soil[3, 2] -= 0.1
        for order in (raised, raised[::-1]):
            edges = stair_soil_edges(order, walks, ground)
            self.assertTrue(edges.equals(LineString([(0, 0), (1, 0)])))
        self.assertIsNone(stair_soil_edges(walls, walks, []))

    def test_walk_dust_changes_only_the_finish_of_the_fitted_plane(self):
        edge = LineString([(-2, 0), (6, 0)])
        points = np.array([[0, 0, 1], [4, 0, 1.2], [0, 2, 0.8]])
        vertices = np.vstack((points, points + [0, 0, 4]))
        faces = np.arange(6).reshape(2, 3)
        fields = np.column_stack(([WALK_DUST_FRACTION] * 2 + [0] * 4, vertices[:, 0]))
        draw = SurfaceDraw("sidewalk", vertices, faces, fields)
        for width in (0.18, 0.72):
            with patch("outshine.terrain.forest_roadside.WALK_DUST_MARGIN_M", width):
                cut, bridge = WalkMargin(edge).subdivide(draw, (slice(0, 1),))
            np.testing.assert_array_equal(bridge.faces, faces[1:])
            x, y, z = cut.vertices.T
            np.testing.assert_allclose(z, 1 + 0.05 * x - 0.1 * y)
            np.testing.assert_allclose(cut.blend[:, 1], x, atol=1e-6)
            np.testing.assert_allclose(
                cut.blend[:, 0],
                WALK_DUST_FRACTION * np.maximum(0, 1 - y / width),
                atol=1e-6,
            )
            self.assertTrue(np.isclose(y, width).any())
            self.assertAlmostEqual(
                shapely.area(shapely.polygons(cut.vertices[cut.faces, :2])).sum(), 4
            )
        np.testing.assert_array_equal(draw.vertices[:3], points)
        np.testing.assert_array_equal(draw.faces, np.arange(6).reshape(2, 3))

    def test_fitted_walk_removes_the_old_dust_line_across_the_join(self):
        old = shapely.LineString([(-3, 0), (3, 0)])
        rim = shapely.LineString([(-1, -2), (-1, 2)])
        ramps = [shapely.box(-1, -2, 1, 0), shapely.box(-1, 0, 1, 2)]
        edges = trim_walk_terrain_edges(old.union(rim), ramps)
        self.assertTrue(edges.covers(rim))
        self.assertTrue(edges.covers(shapely.Point(2, 0)))
        self.assertAlmostEqual(edges.distance(shapely.Point(0, 0)), 1, delta=1e-5)
        self.assertIsNone(
            trim_walk_terrain_edges(shapely.LineString([(0, -1), (0, 1)]), ramps)
        )

    def test_paved_entrance_interrupts_the_sidewalk_soil_margin(self):
        site = assemble(
            SimpleNamespace(
                datum=0,
                height=lambda xy: np.zeros(len(xy)),
                features=[
                    (
                        "building",
                        box(-4, 0, 4, 7),
                        {"class": "building", "render_height": 9},
                    ),
                    (
                        "transportation",
                        LineString([(-15, -4), (15, -4)]),
                        {"class": "path", "subclass": "footway", "surface": "concrete"},
                    ),
                ],
            ),
            14,
        )
        (front,) = site.architecture.building_entrances.values()
        edge = site.support.walk_terrain_edges
        rim = LineString(
            [(-10, -4 + ROAD_WIDTH["path"] / 2), (10, -4 + ROAD_WIDTH["path"] / 2)]
        )
        contact = rim.intersection(front.approach)
        self.assertGreater(contact.length, 1)
        self.assertGreater(edge.distance(contact.centroid), 0.5)
        self.assertLess(edge.distance(Point(6, rim.coords[0][1])), 1e-6)

    def test_walk_dust_continues_across_stone_and_concrete_only_at_the_soil_edge(self):
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", LineString([(start, 0), (end, 0)]),
                 {"class": "path", "subclass": "footway", "surface": finish})
                for start, end, finish in ((-10, 0, "paving_stones"), (0, 10, "concrete"))
            ],
        )
        meshes = assemble(source, 8)
        scene = SimpleNamespace(local=meshes, sand=None, soil_surfaces={})
        edge = meshes.support.walk_terrain_edges
        self.assertAlmostEqual(edge.distance(Point(0, 0)), ROAD_WIDTH["path"] / 2)
        for name in ("sidewalk", "paving"):
            vertices = meshes[name][0]
            weights = SceneView.ground_blend(scene, name, vertices)
            self.assertEqual(GROUND_BLENDS[name], "ground")
            self.assertAlmostEqual(weights.max(), WALK_DUST_FRACTION)
            self.assertEqual(weights.min(), 0)
            self.assertIsNone(SceneView.ground_blend(scene, name, np.copy(vertices)))

    def test_stair_landing_carries_the_walk_finish_on_its_exposed_edges(self):
        source = SimpleNamespace(
            height=lambda xy: 0.07 * xy[:, 0] + 0.08 * xy[:, 1],
            features=[
                ("transportation", LineString([(0, 0), (4, 0)]),
                 {"class": "path", "subclass": "steps"}),
                ("transportation", LineString([(-6, 0), (0, 0)]),
                 {"class": "path", "subclass": "footway"}),
            ],
        )
        meshes = assemble(source, 8)
        scene = SimpleNamespace(local=meshes, sand=None, soil_surfaces={})
        vertices = meshes["sidewalk"][0]
        weights = SceneView.ground_blend(scene, "sidewalk", vertices)
        x, y, _ = np.asarray(vertices).T
        landing = (x < -1) & (x > -5)
        for side in (-1, 1):
            edge = landing & np.isclose(y, side * ROAD_WIDTH["path"] / 2)
            self.assertTrue(edge.any())
            np.testing.assert_allclose(weights[edge], WALK_DUST_FRACTION)
        centre = landing & np.isclose(y, 0)
        self.assertTrue(centre.any())
        np.testing.assert_array_equal(weights[centre], 0)
        margin, panels = meshes.concrete_fields(vertices, weights).T
        np.testing.assert_array_equal(margin, weights)
        np.testing.assert_allclose(panels[landing], 0.25 + 2.5 * (x[landing] + 6) / 6, atol=1e-6)
        np.testing.assert_array_equal(panels[x > 0], 0)
        self.assertIsNone(meshes.concrete_fields(np.copy(vertices), None))

    def test_sidewalk_dust_follows_terrain_edges_and_stops_at_the_road(self):
        width = ROAD_WIDTH["path"] / 2
        footway = LineString([(-13, 0), (0, 0)])
        road = LineString([(0, -13), (0, 13)])
        source = SimpleNamespace(
            height=lambda xy: 0.12 * xy[:, 0] + 0.15 * xy[:, 1],
            features=[
                ("transportation", footway, {"class": "path", "subclass": "footway"}),
                ("transportation", road, {"class": "minor", "surface": "asphalt"}),
            ],
        )
        meshes = assemble(source, 12)
        shoulder = (-6, width)
        for name in ("ground", "sidewalk"):
            self.assertAlmostEqual(
                support_height(meshes[name], shoulder).max(), -0.72 + 0.15 * width
            )
        np.testing.assert_allclose(
            margin_weights(
                meshes.support.walk_terrain_edges,
                [
                    shoulder,
                    (-6, width - WALK_DUST_MARGIN_M / 2),
                    (-6, 0),
                    (-2.75, 0),
                    (-2.75, width),
                    (-2.75, -width),
                ],
                WALK_DUST_MARGIN_M,
            ),
            [1, 0.5, 0, 0, 1, 1],
        )
        scene = SimpleNamespace(local=meshes, sand=None, soil_surfaces={})
        weights = SceneView.ground_blend(scene, "sidewalk", meshes["sidewalk"][0])
        self.assertAlmostEqual(weights.max(), WALK_DUST_FRACTION)
        self.assertEqual(weights.min(), 0)

    def test_corridor_keeps_the_same_terrain_planes_on_diagonals_and_bends(self):
        east = np.r_[np.arange(-128, 0, 2), np.arange(129)]
        north = np.r_[np.arange(-128, 0), np.arange(0, 129, 3)]
        route = LineString([(-120, -112), (20, 72), (120, 105)])
        corridor = route.buffer(4)

        def relief(xy):
            x, y = xy.T
            return 7 * np.sin(x / 17) + 4 * np.cos(y / 11)

        full, _ = lattice(east, north, relief)
        _, _, sample = corridor_lattice(east, north, corridor, relief)
        stations = shapely.get_coordinates(
            shapely.line_interpolate_point(route, np.linspace(0, route.length, 513))
        )
        probes = np.vstack((stations, stations + [1, -1], stations + [-1, 1]))
        np.testing.assert_allclose(sample(probes), terrain_height(full, probes))
        self.assertTrue(np.isnan(sample([[100, -100]])[0]))

    def test_platform_bounds_the_ballast_without_cutting_the_rail_hardware(self):
        axis = LineString([(-32, 0), (32, 0)])
        platform = box(-22, 1.55, 22, 8)
        tags = {"class": "path", "subclass": "platform"}
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", axis, {"class": "rail", "subclass": "rail"}),
                ("transportation", platform, tags),
            ],
        )
        meshes = assemble(source, 38)
        for x in np.arange(-29, 30):
            self.assertAlmostEqual(
                support_height(meshes["rail ballast"], (x, 0)).max(), 0.18
            )
        self.assertEqual(support_height(meshes["rail ballast"], (0, 1.60)).size, 0)
        self.assertAlmostEqual(
            support_height(meshes["rail ballast"], (0, -1.60)).max(), 0.18
        )
        self.assertAlmostEqual(support_height(meshes["sidewalk"], (0, 1.60)).max(), 0)
        for material in ("rail head", "rail sleeper"):
            vertices = np.asarray(meshes[material][0])
            self.assertFalse(shapely.intersects_xy(platform, *vertices[:, :2].T).any())

        source.features[-1] = ("transportation", box(-22, 1.1, 22, 8), tags)
        narrow = assemble(source, 38)
        self.assertEqual(support_height(narrow["rail ballast"], (0, 0)).size, 0)

    def test_sleeper_clearance_keeps_the_clear_part_of_an_independent_track(self):
        rail = {"class": "rail", "subclass": "rail"}
        main = LineString([(-48, 0), (48, 0)])
        siding = LineString([(-40, 2.5), (-13, 2.5), (-3, 6), (38, 6)])
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[("transportation", axis, rail) for axis in (main, siding)],
        )
        meshes = assemble(source, 50)
        for x in np.linspace(-45, 45, 19):
            self.assertAlmostEqual(
                support_height(meshes["rail ballast"], (x, 0)).max(), 0.18
            )
        for x in np.linspace(0, 36, 19):
            self.assertAlmostEqual(
                support_height(meshes["rail ballast"], (x, 6)).max(), 0.18
            )
        self.assertEqual(support_height(meshes["rail ballast"], (-30, 2.5)).size, 0)

    def test_overlapping_ballast_shoulders_keep_both_tracks_continuous(self):
        rail = {"class": "rail", "subclass": "rail"}
        first = LineString([(-48, 0), (48, 0)])
        second = LineString([(-44, 4.5), (-16, 3), (16, 3), (44, 4.5)])
        source = SimpleNamespace(
            height=lambda xy: 0.01 * xy[:, 0],
            features=[("transportation", axis, rail) for axis in (first, second)],
        )
        world = assemble(source, 50)
        ballast = indexed_surface_elevations(world["rail ballast"])
        heads = indexed_surface_elevations(world["rail head"])
        x = np.linspace(-15.5, 15.5, 125)
        for y in (0.0, 3.0):
            z = ballast(np.c_[x, np.full_like(x, y)])
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(np.max(abs(np.diff(z)) / np.diff(x)), 0.030001)
            for side in (-0.75, 0.75):
                self.assertTrue(np.all(heads(np.c_[x, np.full_like(x, y + side)]) > z))

    def test_mapped_dirt_road_keeps_its_grade_and_blends_into_the_shoulder(self):
        dirt = LineString([(-15, 0), (15, 0)])
        paved = LineString([(5, -15), (5, 15)])
        transport = [
            (dirt, {"class": "minor", "surface": "unpaved"}),
            (paved, {"class": "minor", "surface": "asphalt"}),
        ]
        routes = at_grade_routes(transport, box(-10, -10, 10, 10))
        self.assertAlmostEqual(carriageway_footprint(routes).area, 189.75)
        self.assertEqual(routes["road"].intersection(routes["unpaved road"]).area, 0)
        source = SimpleNamespace(
            height=lambda xy: 0.12 * xy[:, 0] + 0.15 * xy[:, 1],
            features=[("transportation", geom, tags) for geom, tags in transport],
        )
        meshes = assemble(source, 10)
        shoulder = (-5, 2.75)
        for name in ("ground", "unpaved road"):
            self.assertAlmostEqual(
                support_height(meshes[name], shoulder).max(), -0.1875
            )
        positions = [
            shoulder,
            (-5, 2.75 - DIRT_ROAD_SHOULDER_M / 2),
            (-5, 1.55),
            (-5, 0),
        ]
        np.testing.assert_allclose(
            dirt_road_weights(meshes.support.dirt_road_edges, positions),
            [1, 0.5, 0, 0.64],
        )
        self.assertEqual(len(support_height(meshes["unpaved road"], (5, 0))), 0)
        self.assertAlmostEqual(support_height(meshes["road"], (5, 0)).max(), 0.60)

    def test_varying_litter_width_preserves_weights_across_separate_edges(self):
        edge = shapely.MultiLineString([
            [(i, np.sin(i)) for i in range(30)], [(60, 0), (61, 1)],
        ])
        rng = np.random.default_rng(872)
        xy = rng.uniform([0., -2.], [62., 2.], (3000, 2))
        widths = rng.uniform(.22, .68, len(xy))
        for shape in (edge, edge.buffer(.4)):
            distance = shapely.distance(shapely.points(xy), shape)
            expected = np.clip(1 - distance / widths, 0, 1).astype("f4")
            np.testing.assert_array_equal(margin_weights(shape, xy, widths), expected)

    def test_meadow_litter_follows_the_woodland_edge_through_a_path_cut(self):
        source = SimpleNamespace(
            height=lambda xy: 0.12 * xy[:, 0] + 0.15 * xy[:, 1],
            features=[
                ("landcover", box(-8, -8, 3, 8), {"class": "wood"}),
                (
                    "landcover",
                    box(0, -6, 8, 6),
                    {"class": "grass", "subclass": "meadow"},
                ),
                (
                    "transportation",
                    LineString([(-9, 0), (9, 0)]),
                    {"class": "path", "subclass": "path"},
                ),
            ],
        )
        meshes = assemble(source, 10)
        edge = meshes.support.meadow_woodland_edges
        self.assertFalse(edge.intersects(Point(0, 0)))
        positions = [(0, 3), (MEADOW_MARGIN_M / 2, 3), (4, 3), (8, 3)]
        np.testing.assert_allclose(
            margin_weights(edge, positions, MEADOW_MARGIN_M), [1, 0.5, 0, 0]
        )
        for x, y in positions[:-1]:
            self.assertAlmostEqual(
                support_height(meshes["meadow"], (x, y)).max(), 0.12 * x + 0.15 * y
            )
        self.assertEqual(len(support_height(meshes["meadow"], (1, 0))), 0)

    def test_meadow_without_a_woodland_contact_has_no_litter_edge(self):
        meadow = box(0, -6, 8, 6)
        for woodland in (meadow, box(-8, -6, -3, 6)):
            with self.subTest(woodland=woodland):
                source = SimpleNamespace(
                    height=lambda xy: np.zeros(len(xy)),
                    features=[
                        ("landcover", woodland, {"class": "wood"}),
                        (
                            "landcover",
                            meadow,
                            {"class": "grass", "subclass": "meadow"},
                        ),
                        (
                            "transportation",
                            LineString([(-9, 0), (9, 0)]),
                            {"class": "path", "subclass": "path"},
                        ),
                    ],
                )
                meshes = assemble(source, 10)
                self.assertIsNone(meshes.support.meadow_woodland_edges)
                self.assertEqual(support_height(meshes["meadow"], (1, 3)).max(), 0)

    def test_forest_floor_keeps_the_walk_clear_and_supports_plants(self):
        source = SimpleNamespace(
            height=lambda xy: 0.15 * xy[:, 0] + 0.2 * xy[:, 1],
            features=[
                ("landcover", box(-6, -6, 6, 6), {"class": "wood"}),
                (
                    "landcover",
                    box(2, 2, 5, 5),
                    {"class": "grass", "subclass": "meadow"},
                ),
                (
                    "transportation",
                    LineString([(-8, 0), (8, 0)]),
                    {"class": "path", "subclass": "path"},
                ),
            ],
        )
        meshes = assemble(source, 10)
        forest = meshes["forest floor"]
        self.assertAlmostEqual(support_height(forest, (-3, 4)).max(), 0.35)
        self.assertEqual(len(support_height(forest, (-3, 0))), 0)
        self.assertEqual(len(support_height(forest, (3, 3))), 0)
        self.assertAlmostEqual(
            support_height(meshes["unpaved path"], (-3, 0)).max(), -0.45
        )
        height = woodland_surface(meshes).sample([[-3, 4], [8, 4]]).points_enu_m[:, 2]
        np.testing.assert_allclose(height, [0.35, 2.0])

    def test_woodland_shoulders_stop_at_open_land_and_paved_crossings(self):
        path = box(-6, -0.9, 6, 0.9)
        woods = box(-4, -0.9, 4, 3)
        paving = box(-0.3, -1.5, 0.3, 1.5)
        edge = forest_trail_edges(path.difference(paving), woods, paving)
        positions = [
            (-2, 0.9, 0),
            (-2, 0.9 - TRAIL_SHOULDER_M / 2, 0),
            (-2, -0.9, 0),
            (-5, 0.9, 0),
            (0.35, 0.9, 0),
        ]
        np.testing.assert_allclose(
            margin_weights(edge, positions, TRAIL_SHOULDER_M), [1, 0.5, 0, 0, 0]
        )

    def test_open_footpath_blend_respects_tread_and_adjoining_surfaces(self):
        source = SimpleNamespace(
            height=lambda xy: xy @ (0.12, 0.15),
            features=[
                (
                    "transportation",
                    LineString([(-12, 0), (12, 0)]),
                    {
                        "class": "path",
                        "subclass": "path",
                    },
                ),
                (
                    "transportation",
                    LineString([(-12, 4), (12, 4)]),
                    {
                        "class": "path",
                        "surface": "gravel",
                    },
                ),
                (
                    "transportation",
                    LineString([(9, -12), (9, 12)]),
                    {
                        "class": "minor",
                        "surface": "asphalt",
                    },
                ),
                ("landcover", box(0, -2, 4, 2), {"class": "wood"}),
            ],
        )
        before = assemble(source, 12)
        after = assemble(source, 12, blend_open_trails=True)
        shoulders = after.support.trail_shoulders[OPEN_SOIL_FOOTPATH]
        points = np.array(
            [(-5, 0.9), (-5, 0.5), (-5, 4.9), (-5, 4.5), (2, 0.9), (5.9, 4.9)]
        )
        low = shoulders.weights(points, np.zeros(len(points)))
        high = shoulders.weights(points, np.ones(len(points)))
        np.testing.assert_allclose(low, [1, 1 - 0.4 / 0.52, 1, 0, 0, 0])
        self.assertGreater(high[1], low[1])
        self.assertEqual(GROUND_BLENDS[OPEN_SOIL_FOOTPATH], "ground")
        vertices, faces = after["unpaved path"]
        weights = shoulders.weights(vertices, np.zeros(len(vertices)))
        scene = SimpleNamespace(
            source=source,
            local=after,
            trail_blends={OPEN_SOIL_FOOTPATH: weights},
            gravel_trails=(),
            soil_surfaces={},
            native_route=lambda name: (None, None),
            birch_atlas=None,
            mangrove_atlas=None,
            sand_area=None,
            summit_atlas=None,
        )
        batches = list(
            SceneView.local_material(scene, "unpaved path", vertices, faces)
        )
        self.assertEqual(
            [name for name, *_ in batches], [OPEN_SOIL_FOOTPATH, "unpaved path"]
        )
        self.assertEqual(sum(len(triangles) for _, _, triangles in batches), len(faces))
        self.assertIs(
            SceneView.ground_blend(scene, OPEN_SOIL_FOOTPATH, vertices), weights
        )
        np.testing.assert_allclose(
            indexed_surface_elevations(after["unpaved path"])(points),
            indexed_surface_elevations(before["unpaved path"])(points),
        )
        self.assertTrue(
            np.isfinite(indexed_surface_elevations(after["road"])([(9, 4)])).all()
        )

    def test_footpath_blends_into_the_cover_touching_each_side(self):
        source = SimpleNamespace(
            height=lambda xy: xy @ (0.12, 0.15),
            features=[
                (
                    "transportation",
                    LineString([(-12, 0), (12, 0)]),
                    {"class": "path", "subclass": "path"},
                ),
                (
                    "transportation",
                    LineString([(9, -12), (9, 12)]),
                    {"class": "minor", "surface": "asphalt"},
                ),
                ("landcover", box(-12, 0, 12, 5), {"class": "grass"}),
                (
                    "landcover",
                    box(-12, -5, 12, 0),
                    {"class": "grass", "subclass": "meadow"},
                ),
            ],
        )
        before = assemble(source, 12)
        after = assemble(source, 12, blend_open_trails=True)
        shoulders = after.support.trail_shoulders
        self.assertEqual(
            {TRAIL_BLEND_TARGETS[name] for name in shoulders}, {"grass", "meadow"}
        )
        points = np.array(
            [(-5, 0.9), (-5, 0.5), (-5, 0), (-5, -0.5), (-5, -0.9), (5.9, 0.9)]
        )
        for material, shoulder in shoulders.items():
            middle = 1 - 0.4 / 0.52
            expected = (
                [1, middle, 0, 0, 0, 0]
                if GROUND_BLENDS[material] == "grass"
                else [0, 0, 0, middle, 1, 0]
            )
            np.testing.assert_allclose(
                shoulder.weights(points, np.zeros(len(points))), expected
            )
        np.testing.assert_allclose(
            indexed_surface_elevations(after["unpaved path"])(points),
            indexed_surface_elevations(before["unpaved path"])(points),
        )

    def test_diagonal_trail_retains_both_edges_across_the_woodland_cut(self):
        centreline = LineString([(-5, -1), (4, 3)])
        path = centreline.buffer(0.9, cap_style="flat")
        woods = box(-2, -4, 2, 4)
        edge = forest_trail_edges(path, woods, Polygon())
        self.assertEqual(len(shapely.get_parts(edge)), 2)
        expected = 2 * 4 * centreline.length / 9
        self.assertAlmostEqual(edge.length, expected, delta=0.001)

    def test_grass_and_soil_follow_the_same_grade_at_the_waterline(self):
        water = WaterBody(box(-40, -40, 0, 40), 0.0)
        source = SimpleNamespace(
            height=lambda xy: np.full(len(xy), 3.0),
            lon=16.4,
            lat=48.2,
            metres=np.array([74300, 111180]),
            datum=160,
            features=[("landcover", box(-8, -20, 8, 0), {"class": "grass"})],
        )
        meshes = assemble(source, 24, water_plan=(water,))
        for material, north in (("grass", -4), ("ground", 4)):
            point = (0, north)
            self.assertAlmostEqual(
                support_height(meshes[material], point).max(),
                support_height(meshes["water"], point).max(),
                delta=0.001,
            )
        for east in (0.8, 2.5, 6.0):
            a = support_height(meshes["grass"], (east, 0)).max()
            b = support_height(meshes["ground"], (east, 0)).max()
            self.assertAlmostEqual(a, b, places=6)

    def test_shared_soil_corners_keep_distinct_levels_and_panel_order(self):
        water = WaterBody(box(-20, -20, 20, 0), 0.)
        shore = shore_grade((water,), box(-25, -25, 25, 25), box(-1, 1, 1, 5))
        source = SimpleNamespace(lon=0., lat=0., datum=0., metres=np.full(2, 111000.))
        corners = np.array([[0., 2., 8.], [3., 6., 1.], [0., 2., 3.], [12., 8., 2.]])
        order = np.random.default_rng(403).integers(0, len(corners), size=4096)
        expected = corners[order]
        expected[:, 2] += 0.25
        expected = shore.deform(source, expected)
        stamps = SimpleNamespace(heights=lambda points: points[:, 2] + 0.25)
        with patch.object(stamps, "heights", wraps=stamps.heights) as heights:
            actual = _grade_terrain(shore, source, corners[order], stamps)
        self.assertEqual(len(heights.call_args.args[0]), len(corners))
        np.testing.assert_array_equal(actual, expected, strict=True)

    def test_dry_edge_grid_keeps_exact_contact_order_with_repeated_faces(self):
        water = WaterBody(box(-100, -100, 100, 0) - box(-3, -15, 3, -5), 0.)
        shore = shore_grade((water,), box(-150, -150, 150, 150), Polygon())
        tol = CONTACT_TOLERANCE_M
        offsets = np.array([0., -5., tol, -tol, 1.01 * tol, 10., -15., 120.])
        xyz = np.array([[-1., 0., 1.], [1., 0., 2.], [0., 0.5, 3.]])
        vertices = np.tile(xyz, (len(offsets), 1))
        vertices[:, 1] += np.repeat(offsets, 3)
        faces = np.tile(np.arange(len(vertices)).reshape(-1, 3), (150, 1))
        faces[::7] = faces[::7, ::-1]
        triangles = vertices[faces]
        upward = triangles[:, 0, 1] == triangles[:, 1, 1]
        sides = triangles[upward][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
        expected = sides[shapely.dwithin(
            shapely.points(sides[:, :, :2].mean(axis=1)), water.footprint.boundary, tol
        )]
        self.assertGreater(len(expected), 0)
        np.testing.assert_array_equal(dry_shore_edges(shore, vertices, faces), expected)

    def test_local_water_rim_uses_the_partitioned_bank_edges(self):
        water = WaterBody(Polygon([(-30, -30), (-2.3, -30), (4.7, 30), (-30, 30)]), 0.0)
        source = SimpleNamespace(
            height=lambda xy: np.full(len(xy), 1.5),
            lon=16.4,
            lat=48.2,
            metres=np.array([74300, 111180]),
            datum=160,
            features=[],
        )
        meshes = assemble(source, 12, water_plan=(water,))
        vertices, faces = map(np.asarray, meshes["ground"])
        bank = dry_shore_edges(meshes.support.shore, vertices, faces)
        wet, faces = map(np.asarray, meshes["water"])
        edges = wet[faces[:, [0, 1, 1, 2, 2, 0]], :2].reshape(-1, 2, 2)
        wet_pairs = {tuple(sorted(map(tuple, edge))) for edge in edges}
        # Exclude the local window's endpoints, shared with the regional mesh.
        bank = bank[(abs(bank[..., 1]) < 11.9).all(axis=1)]
        self.assertGreater(len(bank), 4)
        self.assertTrue(all(tuple(sorted(map(tuple, edge[:, :2]))) in wet_pairs for edge in bank))

    def test_regional_meadow_remains_distinct_under_wood_priority(self):
        def feature(geometry, **properties):
            return {
                "geometry": shapely.geometry.mapping(geometry),
                "properties": properties,
            }

        fields = {
            "landcover": {
                "extent": 16,
                "features": [
                    feature(
                        box(2, 0, 16, 16), **{"class": "grass", "subclass": "meadow"}
                    ),
                    feature(box(4, 0, 6, 16), **{"class": "wood"}),
                    feature(box(0, 0, 16, 16), **{"class": "grass"}),
                ],
            },
        }
        land, _ = class_fields(fields, 16, set(), False)
        self.assertEqual(
            [REGIONAL_LAND[land[8, x]] for x in (1, 3, 5)],
            ["grass", "meadow", "regional wood"],
        )
        procedural, _ = class_fields(fields, 16, set(), False, procedural_open=True)
        self.assertEqual(
            [REGIONAL_LAND[procedural[8, x]] for x in (1, 3, 5)],
            ["regional soil", "regional soil", "regional wood"],
        )

    def test_regional_field_retains_cover_inside_woodland_clearance(self):
        def feature(geometry, id, **tags):
            return {
                "geometry": shapely.geometry.mapping(geometry),
                "id": id,
                "properties": tags,
            }

        tags = {"class": "farmland"}
        crop = feature(box(0, 0, 16, 16), 6382, **tags)
        woodland = box(2, 2, 14, 14).difference(box(6, 5, 11, 12))
        data = {
            "landcover": {
                "extent": 16,
                "features": [feature(woodland, 12, **{"class": "wood"}), crop],
            },
            "landuse": {
                "extent": 16,
                "features": [
                    feature(box(0, 0, 16, 16), 24, **{"class": "residential"})
                ],
            },
        }
        land, _ = class_fields(data, 16, set(), False)
        field = cover_material("landcover", tags, crop["id"])
        self.assertEqual(
            [REGIONAL_LAND[land[8, x]] for x in (1, 4, 8)],
            [field, "regional wood", field],
        )

    def test_regional_deck_excludes_wood_across_inserted_local_rows(self):
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: np.zeros_like(lat))
        land = np.zeros((4, 4), dtype=int)
        land[1:3, :] = REGIONAL_CODES["regional deck"]
        land[0, 0] = land[3, 3] = REGIONAL_CODES["regional deck"]
        extent = box(-20, -20, 20, 20)
        with (
            patch("outshine.world.regional.tile_rect", return_value=np.array([[-20., 20.], [20., -20.]])),
            patch("outshine.world.regional.regional_tile_grid", return_value=(4, ())),
            patch("outshine.world.regional.class_fields", return_value=(land, np.zeros_like(land))),
        ):
            products, _ = tile_surface(
                source, {"tile": (14, 0, 0)}, dem, 700, 6, {}, (), (), water_plan=(),
                woodland_prior=extent,
            )
        deck = shapely.union_all([box(-20, -10, 20, 10), box(-20, 10, -10, 20), box(10, -20, 20, -10)])
        for material, expected in (
            ("regional deck", deck.difference(box(-6, -6, 6, 6))),
            ("regional wood", extent.difference(deck)),
        ):
            cells = [shapely.polygons(v[f, :2]) for name, v, f in products if name == material]
            actual = shapely.union_all(np.concatenate(cells))
            self.assertTrue(actual.equals(expected))

    def test_regional_rock_tracks_the_vector_edge_and_keeps_the_fitted_road(self):
        outline = Polygon(
            [(32, 12), (93, 29), (84, 86), (31, 65)],
            holes=[[(58, 40), (72, 40), (72, 54), (58, 54)]],
        )
        data = {
            "landcover": {
                "extent": 100,
                "features": [{
                    "geometry": shapely.geometry.mapping(outline),
                    "properties": {"class": "rock", "subclass": "bare_rock"},
                }],
            },
            "transportation": {
                "extent": 100,
                "features": [{
                    "geometry": shapely.geometry.mapping(LineString([(50, 0), (50, 100)])),
                    "properties": {"class": "tertiary"},
                }],
            },
        }
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: 0.015 * lon - 0.007 * lat)
        with patch("outshine.world.regional.tile_rect", return_value=np.array([[0., 50.], [100., -50.]])):
            products, _ = tile_surface(
                source, {"tile": (14, 0, 0)}, dem, 700, 25, data, (), (), water_plan=(),
            )

        rock = shapely.union_all([
            shapely.union_all(shapely.polygons(vertices[triangles, :2]))
            for name, vertices, triangles in products if name == "bare rock"
        ])
        domain = shapely.transform(outline, lambda xy: xy * [1, -1] + [0, 50])
        half = ROAD_WIDTH["tertiary"] / 2
        expected = domain.difference(box(50 - half, -50, 50 + half, 50))
        self.assertLess(rock.symmetric_difference(expected).area, 0.0001)
        self.assertFalse(rock.covers(Point(64, 3)))
        crossing = np.array([[50., 0.]])
        road = [
            indexed_surface_elevations((vertices, triangles))(crossing)[0]
            for name, vertices, triangles in products if name == "road"
        ]
        self.assertAlmostEqual(max(road), 0.75 - 50**2 / (2 * 6371000), delta=2e-7)

    def test_regional_cover_interpolates_the_already_fitted_bank(self):
        outline = Polygon([(26, 22), (76, 50), (23, 81)])
        data = {
            "landcover": {
                "extent": 100,
                "features": [{
                    "geometry": shapely.geometry.mapping(outline),
                    "properties": {"class": "grass"},
                }],
            },
        }
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: 8 + 0.025 * lon - 0.02 * lat)
        water = WaterBody(box(60, -52, 130, 51), 0)
        x, y = np.meshgrid(np.linspace(48.3, 59.8, 25), np.linspace(-18.4, 18.7, 39))
        probes = np.column_stack((x.ravel(), y.ravel()))
        elevations = []
        for fields in ({}, data):
            with patch("outshine.world.regional.tile_rect", return_value=np.array([[0., 50.], [100., -50.]])):
                products, _ = tile_surface(
                    source, {"tile": (14, 0, 0)}, dem, 700, 25, fields, (), (),
                    water_plan=(water,),
                )
            elevations.append(ground_heights(
                [(v, f) for name, v, f in products if name in ("regional soil", "grass")],
                probes,
            ))
        self.assertTrue(np.isfinite(elevations).all())
        np.testing.assert_allclose(elevations[0], elevations[1], atol=1e-8, rtol=0)

    def test_regional_ochre_shoulder_preserves_fitted_pavement_and_reserves_sidewalk(self):
        half = ROAD_WIDTH["tertiary"] / 2
        way = lambda x, **tags: {
            "geometry": shapely.geometry.mapping(LineString([(x, 0), (x, 100)])),
            "properties": tags,
        }
        data = {"transportation": {"extent": 100, "features": [
            way(50, **{"class": "tertiary", "surface": "paved"}),
            way(50 - half - 0.8, **{"class": "path", "subclass": "footway", "surface": "paved"}),
        ]}}
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: 8 + 0.025 * lon - 0.02 * lat)
        edges = {}
        with patch("outshine.world.regional.tile_rect", return_value=np.array([[0., 50.], [100., -50.]])):
            baseline, _ = tile_surface(
                source, {"tile": (14, 0, 0)}, dem, 700, 25, data, (), (), water_plan=(),
            )
            products, tile = tile_surface(
                source, {"tile": (14, 0, 0)}, dem, 700, 25, data, (), (), water_plan=(),
                roadside_edges=edges,
            )
        edge, shoulder = edges[tile.bounds]
        self.assertAlmostEqual(edge.distance(Point(50 + half, 0)), 0)
        self.assertGreater(edge.distance(Point(50 - half, 0)), SHOULDER_WIDTH_M)

        world = object.__new__(SceneView)
        world.source, world.canopy_seed, world.substrate_blends = source, 2083, {}
        pavement_distance = indexed_boundary_distance(edge)
        soil_distance = indexed_boundary_distance(shoulder)
        draws = [
            draw for part in products
            for draw in world.mineral_roadside_surfaces(
                *part, pavement_distance if part[0] == "road" else soil_distance
            )
        ]
        names = {name for name, *_ in draws}
        self.assertTrue({OCHRE_PAVEMENT_MARGIN, OCHRE_ROADSIDE, "road", "sidewalk"} <= names)
        for name, points, faces in draws:
            if name in (OCHRE_PAVEMENT_MARGIN, OCHRE_ROADSIDE):
                self.assertEqual(GROUND_BLENDS[name], OCHRE_AGGREGATE)
                weights = world.substrate_blends[id(points)]
                self.assertTrue(np.all((weights >= 0) & (weights <= 1)))
                self.assertTrue(np.any(weights > 0))

        locations = np.array([[50, 0], [50 + half - 0.25, 0], [50 + half + 0.5, 0]])
        before = ground_heights([(v, f) for name, v, f in baseline if name != "sidewalk"], locations)
        after = ground_heights([(v, f) for name, v, f in draws if name != "sidewalk"], locations)
        self.assertTrue(np.isfinite(before).all())
        np.testing.assert_allclose(before, after, rtol=0, atol=1e-8)

    def test_tagged_meadow_overrides_generic_grass_and_keeps_the_path(self):
        area = box(-8, -8, 8, 8)
        source = SimpleNamespace(
            height=lambda xy: 0.1 * xy[:, 0],
            features=[
                ("landcover", area, {"class": "grass"}),
                (
                    "landcover",
                    box(0, -8, 8, 8),
                    {"class": "grass", "subclass": "meadow"},
                ),
                (
                    "transportation",
                    LineString([(-8, 0), (8, 0)]),
                    {"class": "path", "subclass": "path"},
                ),
            ],
        )
        meshes = assemble(source, 12)
        self.assertAlmostEqual(support_height(meshes["meadow"], (5, 4)).max(), 0.5)
        self.assertEqual(len(support_height(meshes["grass"], (5, 4))), 0)
        self.assertAlmostEqual(support_height(meshes["grass"], (-5, 4)).max(), -0.5)
        self.assertEqual(len(support_height(meshes["meadow"], (5, 0))), 0)
        self.assertAlmostEqual(
            support_height(meshes["unpaved path"], (5, 0)).max(), 0.5
        )

    def test_mapped_grass_shares_the_slope_and_leaves_the_road_clear(self):
        source = SimpleNamespace(
            height=lambda xy: xy[:, 0] * 0.12 + xy[:, 1] * 0.08,
            features=[
                ("landcover", box(-6, -6, 6, 6), {"class": "grass"}),
                ("transportation", LineString([(-6, 0), (6, 0)]), {"class": "minor"}),
            ],
        )
        meshes = assemble(source, 12)
        self.assertAlmostEqual(support_height(meshes["grass"], (0, 4)).max(), 0.32)
        self.assertEqual(len(support_height(meshes["grass"], (0, 1))), 0)
        self.assertAlmostEqual(support_height(meshes["road"], (0, 1)).max(), 0.08)
        self.assertAlmostEqual(support_height(meshes["ground"], (0, 7)).max(), 0.56)

    def test_walk_cut_unions_preserve_arm_order_and_snap_grid(self):
        groups = [
            [box(i + j * 0.7, 0, i + j * 0.7 + 1.0000004, 2) for j in range(1 + i % 3)]
            for i in range(40)
        ]
        groups[7].extend([box(7, 1, 8, 3), shapely.LineString([(7, 3), (7, 5)])])
        groups[12] = [shapely.Polygon()]
        expected = [shapely.union_all(parts, grid_size=1e-6) for parts in groups]
        np.testing.assert_array_equal(shapely.to_wkb(_walk_cut_unions(groups)), shapely.to_wkb(expected))

    def test_crossing_reuses_clips_when_tracing_back_through_shared_tips(self):
        road = LineString([(-10, 0), (10, 0)])
        area = box(-10, -3, 10, 3)
        arms = [LineString([(0, a), (0, b)]) for a, b in pairwise((-5, 1, 2, 5))]
        paths = [("sidewalk", arm, 1.5, None) for arm in arms]
        clipped = arms[0].intersection(area)
        with patch.object(LineString, "intersection", autospec=True, side_effect=LineString.intersection) as clip:
            cuts = list(_walk_crossing(paths, _route_nodes(paths), 0, road, area, clipped=clipped))
        self.assertEqual([i for i, _ in cuts], [0, 1, 2])
        self.assertEqual(clip.call_count, 2)

    def test_crossing_fan_reuses_cuts_and_retains_depth_first_visits(self):
        axis = LineString([(-10, 0), (10, 0)])
        area = box(-10, -3, 10, 3)
        arms = [LineString([(0, 0), (x, 6)]) for x in range(-2, 3)]
        paths = [("sidewalk", arm, 1.5, None) for arm in arms]
        with patch.object(LineString, "buffer", autospec=True, side_effect=LineString.buffer) as buffer:
            cuts = list(_crossing_cuts(
                paths, _route_nodes(paths), np.asarray(arms), np.full(5, 1.5), (axis,), (area,),
            ))
        self.assertEqual(buffer.call_count, len(arms))
        expected = []
        for first in range(len(arms)):
            expected.append(first)
            expected.extend(j for j in reversed(range(len(arms))) if j != first)
        self.assertEqual([arm for arm, _ in cuts], expected)
        originals = dict(cuts)
        for arm, cut in cuts:
            self.assertIs(cut, originals[arm])

    def test_batched_walk_cuts_keep_split_arms_and_source_order(self):
        axes = (LineString([(-10, 0), (1600, 0)]),)
        areas = (box(-10, -3, 1600, 3),)
        walks = [LineString([(3 * i, -6), (3 * i, 6)]) for i in range(512)]
        walks.extend([
            LineString([(1540, -6), (1540, 1)]),
            LineString([(1540, 1), (1540, 6)]),
            LineString([(1540, 1), (1545, 1)]),
            LineString([(1550, -6), (1550, 6), (1555, 6), (1555, 1)]),
            LineString([(1560, -6), (1560, 6), (1565, 6), (1565, -6)]),
            LineString([(1570, -6), (1570, 3)]),
            LineString([(1570, 3), (1575, 6)]),
        ])
        widths = 1.2 + np.arange(len(walks)) % 4 * 0.2
        paths = [("sidewalk", line, width, None) for line, width in zip(walks, widths, strict=True)]
        nodes = _route_nodes(paths)
        expected = [
            (arm, cut.wkb)
            for i in range(len(walks)) if walks[i].intersects(axes[0])
            for arm, cut in _walk_crossing(paths, nodes, i, axes[0], areas[0])
        ]
        cuts = _crossing_cuts(paths, nodes, np.asarray(walks), widths, axes, areas)
        self.assertEqual([(arm, cut.wkb) for arm, cut in cuts], expected)

    def test_terminal_batches_keep_widths_order_and_restricted_street_rules(self):
        extent = box(-10, -3, 1600, 3)
        axis = LineString([(-10, 0), (1600, 0)])
        paths = [
            ("sidewalk", LineString([(3 * i, 6), (3 * i, 1)]), 1.2 + i % 3 * 0.2, None)
            for i in range(513)
        ]
        # Opposed arms at a side-street tip only cut through an open road.
        paths.extend([
            ("sidewalk", LineString([(1550, 0), (1551, y)]), 1.4, None) for y in (-6, 6)
        ])
        side = LineString([(1550, 0), (1550, 10)])
        roads = [(axis, extent)]
        junction = (side, box(1549, 0, 1551, 10))
        nodes = _route_nodes(paths)
        expected = [
            line.buffer(width / 2, cap_style="square").intersection(extent).wkb
            for _, line, width, _ in paths[:513]
        ]
        for open_road in (True, False):
            cuts = {}
            open_streets = [*roads, junction] if open_road else [junction]
            _terminal_cuts(paths, nodes, open_streets, [] if open_road else roads, cuts)
            self.assertEqual(list(cuts), list(range(515 if open_road else 513)))
            self.assertEqual([cuts[i][0].wkb for i in range(513)], expected)

    def test_regional_visibility_uses_the_retained_walk_before_splitting_parts(self):
        near = LineString([(0, 0), (4, 0)])
        far = LineString([(100, 0), (104, 0)])
        walk = shapely.MultiLineString([near, far])
        tags = {"class": "path", "subclass": "footway"}
        domain = box(-5, -5, 110, 5)

        def sidewalk(line, replaced=()):
            return at_grade_routes(
                [(line, tags)], domain, focal=10, replaced_paths=replaced,
            )["sidewalk"]

        self.assertTrue(sidewalk(far).is_empty)
        self.assertTrue(sidewalk(walk).covers(Point(102, 0)))
        self.assertTrue(sidewalk(walk, {shapely.normalize(near)}).is_empty)
        self.assertEqual(sidewalk(walk, {shapely.normalize(far)}).wkb, sidewalk(near).wkb)

    def test_oblique_crossing_trims_the_whole_walk_but_keeps_a_separate_parallel_leg(self):
        road = LineString([(-20, 0), (20, 0)])
        walk = LineString([(-12, -8), (4, 8), (10, 8), (10, 0.6), (18, 0.6)])
        surfaces = at_grade_routes(
            [(road, {"class": "minor"}), (walk, {"class": "path"})],
            box(-20, -10, 20, 10),
        )
        half = ROAD_WIDTH["minor"] / 2
        crossing = box(-12, -half, 3, half)
        self.assertAlmostEqual(surfaces["sidewalk"].intersection(crossing).area, 0, places=5)
        self.assertAlmostEqual(surfaces["road"].intersection(crossing).area, crossing.area, places=5)
        for point in (Point(-8, -4), Point(0, 4), Point(15, 0.6)):
            self.assertTrue(surfaces["sidewalk"].covers(point))

    def test_crossing_cut_ends_before_a_connected_sidewalk_running_along_the_road(self):
        road = LineString([(-20, 0), (20, 0)])
        walk = LineString([(0, -8), (0, 3.1), (18, 3.1)])
        surfaces = at_grade_routes(
            [(road, {"class": "minor"}), (walk, {"class": "path"})],
            box(-20, -10, 20, 10),
        )
        self.assertTrue(surfaces["sidewalk"].covers(Point(15, 2.5)))
        self.assertTrue(surfaces["road"].covers(Point(0, 2.5)))

    def test_mapped_footway_survives_inferred_road_width(self):
        road = LineString([(0, 0), (20, 0)])
        footway = LineString([(0, 2), (20, 2)])
        deck = LineString([(0, 8), (20, 8)])
        surfaces = at_grade_routes(
            [
                (road, {"class": "minor"}),
                (footway, {"class": "path"}),
                (deck, {"class": "primary", "brunnel": "bridge", "layer": 1}),
            ],
            box(0, -5, 20, 15),
        )
        self.assertTrue(surfaces["sidewalk"].covers(Point(10, 2)))
        self.assertFalse(surfaces["road"].covers(Point(10, 2)))
        self.assertTrue(surfaces["road"].covers(Point(10, 0)))
        self.assertFalse(surfaces["road"].covers(Point(10, 8)))

    def test_cycle_fork_at_offset_side_street_clears_the_through_lanes(self):
        junction = (0, 0.08)
        primary = (LineString([(-15, 0), (15, 0)]), {"class": "primary"})
        side = (LineString([(0, -10), junction]), {"class": "minor"})
        cycle = {"class": "path", "subclass": "cycleway"}
        arms = [
            (LineString([junction, (-12, 6)]), cycle),
            (LineString([(12, 6), junction]), cycle),
        ]
        domain = box(-15, -10, 15, 10)
        surfaces = at_grade_routes([primary, side, *arms], domain)
        self.assertTrue(surfaces["road"].covers(box(-9, -2, 9, 2)))
        for x in (-10, 10):
            self.assertTrue(surfaces["sidewalk"].covers(Point(x, 5)))
        joint = surfaces["road"].union(surfaces["sidewalk"])
        for axis, _ in arms:
            self.assertTrue(joint.covers(axis))

    def test_walk_ending_inside_a_lane_meets_the_edge_in_either_direction(self):
        lane = LineString([(-8, 0), (8, 0)])
        approach = LineString([(0, -4), (0.2, -0.8)])
        domain = box(-8, -5, 8, 5)
        for access in ("no", "yes"):
            road = (lane, {"class": "service", "access": access, "foot": "yes"})
            asphalt = at_grade_routes([road], domain)["road"]
            for walk in (approach, approach.reverse()):
                routes = at_grade_routes([(walk, {"class": "path"}), road], domain)
                self.assertTrue(routes["road"].equals(asphalt))
                self.assertTrue(routes["sidewalk"].covers(Point(0, -2)))
                self.assertAlmostEqual(routes["sidewalk"].intersection(asphalt).length, 1.8, places=2)

    def test_walk_finish_changes_inside_crossing_keep_both_lanes(self):
        lane = (LineString([(-10, 0), (10, 0)]), {"class": "minor"})
        domain = box(-10, -8, 10, 8)
        asphalt = at_grade_routes([lane], domain)["road"]
        for sign in (-1, 1):
            tip = (0, sign * 0.02)
            split = (0, sign * 1.4)
            walks = [
                (LineString([(0, -6 * sign), tip]), {"class": "path"}),
                (LineString([split, tip]), {"class": "path", "surface": "sett"}),
                (LineString([split, (0, sign * 6)]), {"class": "path"}),
            ]
            routes = at_grade_routes([lane, *walks], domain)
            self.assertAlmostEqual(routes["road"].symmetric_difference(asphalt).area, 0)
            for y in (-4, 4):
                self.assertTrue(routes["sidewalk"].covers(Point(0, y)))

    def test_walk_turning_along_a_lane_keeps_the_parallel_arm(self):
        routes = at_grade_routes(
            [
                (LineString([(-10, 0), (10, 0)]), {"class": "minor"}),
                (LineString([(0, -6), (0, 2)]), {"class": "path"}),
                (LineString([(0, 2), (9, 2)]), {"class": "path", "surface": "sett"}),
            ],
            box(-10, -8, 10, 8),
        )
        self.assertTrue(routes["paving"].covers(Point(5, 2)))

    def test_split_walk_across_restricted_lane_keeps_its_continuous_surface(self):
        road = (LineString([(-8, 0), (8, 0)]), {"class": "service", "access": "no"})
        paths = [
            (LineString([(0, -0.8), (0, y)]), {"class": "path"})
            for y in (-4, 4)
        ]
        routes = at_grade_routes([road, *paths], box(-8, -5, 8, 5))
        self.assertTrue(routes["sidewalk"].covers(LineString([(0, -4), (0, 4)])))

    def test_closed_service_paving_preserves_an_intersecting_footway(self):
        domain = box(-15, -10, 15, 10)
        walk = LineString([(-12, 0), (12, 0)])
        footway = {"class": "path", "subclass": "footway", "surface": "paved"}
        service = LineString([(-8, 4), (0, -1), (8, 4)])
        tags = {"class": "service", "access": "no"}
        for override in (
            {},
            {"emergency": "yes"},
            {"access:conditional": "yes @ (Mo)"},
            {"access": "private"},
        ):
            with self.subTest(override=override):
                roads = at_grade_routes(
                    [(walk, footway), (service, tags | override)], domain
                )
                self.assertEqual(roads["sidewalk"].covers(walk), not override)
                self.assertTrue(roads["road"].covers(Point(-7, 3.5)))
                self.assertAlmostEqual(roads["road"].intersection(roads["sidewalk"]).area, 0)

    def test_road_width_is_continuous_across_a_split_bend(self):
        road = {"class": "minor"}
        domain = box(-15, -10, 15, 12)
        before, bend, after = (-12, 0), (0, 0), (10, 8)
        whole = at_grade_routes([(LineString((before, bend, after)), road)], domain)
        split = at_grade_routes(
            [(LineString((after, bend)), road), (LineString((before, bend)), road)],
            domain,
        )
        self.assertLess(split["road"].symmetric_difference(whole["road"]).area, 1e-8)

    def test_narrower_aisle_accepts_a_turn_in_both_directions(self):
        from outshine.architecture.transport.service_maneuver import fit_service_turn

        junction = np.zeros(2)
        direction = np.array([1.0, 0.0])
        drive = np.array([0.8, 0.6])
        road = LineString([-12 * direction, junction])
        aisle = LineString([junction, 12 * drive])
        routes = [
            (road, {"class": "tertiary", "width": 6}),
            (aisle, {"class": "service", "width": 3.4}),
        ]
        domain = box(-15, -15, 15, 15)
        pavement = at_grade_routes(routes, domain)["road"]
        for approach, exit_axis in ((direction, drive), (-drive, -direction)):
            turn = fit_service_turn(approach, exit_axis, junction, 7 * exit_axis, 4.5)
            self.assertTrue(shapely.covers(pavement, turn.envelope()).all())
        reverse = [(shapely.reverse(axis), tags) for axis, tags in reversed(routes)]
        self.assertTrue(pavement.equals(at_grade_routes(reverse, domain)["road"]))

    def test_road_taper_preserves_walks_and_unconnected_endpoints(self):
        road = LineString([(-10, 0), (0, 0)])
        aisle = LineString([(0, 0), (10, 0)])
        walk = box(0, 2, 8, 3)
        routes = [
            (road, {"class": "tertiary", "width": 6}),
            (aisle, {"class": "service", "width": 3.4}),
            (walk, {"class": "path", "subclass": "pedestrian"}),
        ]
        domain = box(-15, -15, 15, 15)
        surfaces = at_grade_routes(routes, domain)
        self.assertTrue(surfaces["road"].covers(Point(1, -2.5)))
        self.assertTrue(surfaces["paving"].covers(walk))
        self.assertEqual(surfaces["road"].intersection(walk).area, 0)
        routes[1] = (translate(aisle, xoff=0.1), routes[1][1])
        separated = at_grade_routes(routes, domain)["road"]
        self.assertFalse(separated.covers(Point(0.05, 0)))

    def test_service_pavement_retains_a_bend_at_an_access_change(self):
        tags = {"class": "service"}
        domain = box(-15, -10, 15, 12)
        west, bend, east = (-12, 0), (0, 0), (10, 8)
        whole = at_grade_routes([(LineString((west, bend, east)), tags)], domain)
        split = at_grade_routes(
            [
                (LineString((west, bend)), tags | {"access": "no"}),
                (LineString((bend, east)), tags),
            ],
            domain,
        )
        self.assertTrue(split["road"].equals(whole["road"]))

    def test_footway_replaces_a_closed_bypass_of_the_same_carriageway(self):
        road = LineString([(-15, -5), (15, -5)])
        bypass = LineString([(-10, -5), (-6, 1), (6, 1), (10, -5)])
        walk = LineString([(-13, 0), (13, 0)])
        domain = box(-15, -10, 15, 7)
        open_road = (road, {"class": "primary", "width": 4})
        footway = (walk, {"class": "path", "subclass": "footway", "surface": "paved"})
        service = {"class": "service", "access": "no"}
        spur = LineString([(0, 1), (0, 4)])
        expected = at_grade_routes([open_road, footway], domain)
        fitted = at_grade_routes(
            [open_road, (bypass, service), (spur, service), footway], domain
        )
        self.assertEqual(fitted, expected)
        emergency = at_grade_routes(
            [open_road, (bypass, service | {"emergency": "yes"}), footway], domain
        )
        self.assertTrue(emergency["road"].covers(Point(0, 2)))
        self.assertFalse(emergency["sidewalk"].covers(walk))
        connected = at_grade_routes(
            [
                open_road,
                footway,
                (bypass, service),
                (LineString([(0, 2), (0, 6)]), {"class": "service"}),
            ],
            domain,
        )
        self.assertTrue(connected["road"].covers(Point(4, 2)))
        self.assertTrue(connected["sidewalk"].covers(walk))

    def test_untagged_footway_leaves_mapped_sand_on_the_ground_support(self):
        sand = box(-8, -5, 2, 5)
        footway = {"class": "path", "subclass": "footway"}
        route = [(-7, 0), (7, 0)]
        source = SimpleNamespace(
            lat=0, lon=0, datum=0, metres=np.array([111319.49, 111132.0]),
            height=lambda xy: 0.1 * xy[:, 0] + 0.2 * xy[:, 1],
            features=[
                ("transportation", LineString(route), footway),
                (
                    "transportation", translate(LineString(route), yoff=3),
                    footway | {"surface": "concrete"},
                ),
            ],
        )
        meshes = assemble(source, 10, sand_area=sand)
        points = np.array([[-4, -1], [-4, 0], [-4, 1]])
        np.testing.assert_allclose(
            indexed_surface_elevations(meshes["ground"])(points), source.height(points),
        )
        sidewalk = indexed_surface_elevations(meshes["sidewalk"])
        self.assertTrue(np.isneginf(sidewalk(points)).all())
        self.assertTrue(np.isfinite(sidewalk(np.array([[5, 0], [-4, 3]]))).all())

    def test_bridge_approach_ownership_preserves_the_footway_below(self):
        road = {"class": "minor"}
        walk = {"class": "path", "subclass": "footway", "surface": "paved"}
        products = at_grade_routes(
            [
                (LineString([(-12, 0), (12, 0)]), road),
                (LineString([(-12, 8), (12, 8)]), road),
                (LineString([(4, -5), (4, 4)]), road),
                (LineString([(0, -4), (0, 13)]), walk),
                (LineString([(9, -4), (9, 13)]), walk),
            ],
            box(-13, -6, 13, 14),
            carried_road_axes=LineString([(-5, -1e-6), (5, -1e-6)]),
        )
        self.assertTrue(products["sidewalk"].covers(Point(0, 0)))
        self.assertFalse(products["road"].covers(Point(0, 0)))
        for xy in ((0, 8), (4, 0), (9, 0)):
            self.assertTrue(products["road"].covers(Point(xy)))
            self.assertFalse(products["sidewalk"].covers(Point(xy)))

    def test_stone_surface_only_on_the_tagged_path(self):
        paved = LineString([(0, 0), (20, 0)])
        forest = LineString([(0, 3), (20, 3)])
        products = at_grade_routes(
            [
                (paved, {"class": "path", "surface": "sett", "width": "2.4 m"}),
                (forest, {"class": "path", "surface": "compacted", "width": "0.8"}),
            ],
            box(0, -5, 20, 8),
        )
        self.assertTrue(products["paving"].covers(Point(10, 0)))
        self.assertFalse(products["paving"].covers(Point(10, 3)))
        self.assertTrue(products["unpaved path"].covers(Point(10, 3)))
        self.assertAlmostEqual(products["paving"].area / paved.length, 2.4)
        self.assertAlmostEqual(products["unpaved path"].area / forest.length, 0.8)

    def test_track_surface_defaults_preserve_explicit_surfaces_and_firmness(self):
        routes = [
            {"class": "track"},
            {"class": "track", "surface": "concrete"},
            {"class": "track", "tracktype": "grade1"},
            {"class": "track", "tracktype": "grade2"},
            {"class": "track", "tracktype": "grade1", "surface": "earth"},
            {"class": "minor"},
        ]
        features = [
            (LineString([(0, dy), (20, dy)]), tags)
            for dy, tags in zip(range(0, 36, 6), routes, strict=True)
        ]
        products = at_grade_routes(features, box(0, -5, 20, 35))
        for dy in (0, 18, 24):
            self.assertTrue(products["unpaved road"].covers(Point(10, dy)))
        for dy in (6, 12, 30):
            self.assertTrue(products["road"].covers(Point(10, dy)))

    def test_overlapping_footway_copies_leave_both_kerbs_clear(self):
        road = (LineString([(-8, 0), (8, 0)]), {"class": "minor"})
        paths = [
            (LineString(points), {"class": "path", "subclass": "footway"})
            for points in (
                [(0, 6), (0, 1)],
                [(0, 1), (0, 7)],
                [(0, 0), (0, -1)],
                [(0, -1), (0, 0)],
                [(0, -1), (0, -6)],
                [(0, -8), (0, -1)],
            )
        ]
        domain = box(-8, -8, 8, 8)
        expected = at_grade_routes([road], domain)["road"]
        surfaces = at_grade_routes([road, *paths], domain)
        self.assertAlmostEqual(surfaces["road"].area, expected.area)
        for y in (-5, 5):
            self.assertTrue(surfaces["sidewalk"].covers(Point(0, y)))

    def test_crossing_and_terminating_footways_keep_the_carriageway(self):
        road = LineString([(-8, 0), (8, 0)])
        crossing = LineString([(-2, -5), (0.8, 5)])
        terminating = LineString([(4, -5), (5, 0.3)])
        products = at_grade_routes(
            [
                (road, {"class": "service"}),
                (crossing, {"class": "path", "subclass": "footway"}),
                (terminating, {"class": "path", "subclass": "footway"}),
            ],
            box(-9, -6, 9, 6),
        )
        self.assertTrue(products["road"].covers(road))
        self.assertTrue(products["sidewalk"].covers(Point(-2, -4.8)))
        self.assertTrue(products["sidewalk"].covers(Point(0.7, 4.8)))
        self.assertTrue(products["sidewalk"].covers(Point(4.1, -4.8)))
        self.assertEqual(products["road"].intersection(products["sidewalk"]).area, 0)

    def test_through_street_keeps_both_lanes_across_a_plaza(self):
        plaza = (box(-6, -6, 6, 6), {"class": "path", "subclass": "pedestrian"})
        street = {"class": "tertiary", "width": 5}
        routes = [
            (LineString([(-10, 0), (0, 0)]), street),
            (LineString([(10, 0), (0, 0)]), street),
            plaza,
        ]
        surfaces = at_grade_routes(routes, box(-8, -8, 8, 8))
        self.assertTrue(surfaces["road"].covers(box(-8, -2.5, 8, 2.5)))
        self.assertAlmostEqual(surfaces["paving"].area, 12 * 7)
        self.assertTrue(surfaces["paving"].union(surfaces["road"]).covers(plaza[0]))

    def test_plaza_retains_paving_over_access_and_terminal_streets(self):
        plaza = (box(-6, -6, 6, 6), {"class": "path", "subclass": "pedestrian"})
        for end, tags in (
            (0, {"class": "minor"}),
            (9, {"class": "service"}),
            (9, {"class": "minor", "access": "private"}),
            (9, {"class": "minor", "motor_vehicle": "no"}),
        ):
            street = (LineString([(-10, 0), (end, 0)]), tags)
            surfaces = at_grade_routes([plaza, street], box(-8, -8, 8, 8))
            self.assertTrue(surfaces["paving"].equals(plaza[0]))

    def test_pedestrian_area_takes_precedence_over_an_unpaved_path(self):
        trail = LineString([(0, 0), (20, 0)])
        square = box(8, -2, 12, 2)
        products = at_grade_routes(
            [
                (trail, {"class": "path", "subclass": "path"}),
                (square, {"class": "path", "subclass": "pedestrian"}),
            ],
            box(0, -5, 20, 5),
        )
        self.assertTrue(products["unpaved path"].covers(Point(6, 0)))
        self.assertFalse(products["unpaved path"].covers(Point(10, 0)))
        self.assertTrue(products["paving"].covers(Point(10, 0)))

    def test_path_touching_tile_boundary_contributes_no_surface(self):
        sidewalk = box(2, 2, 8, 3)
        touching = box(10, 5, 12, 6)
        tagged_sidewalk = {"class": "path", "subclass": "footway"}
        products = at_grade_routes(
            [(sidewalk, tagged_sidewalk), (touching, tagged_sidewalk)],
            box(0, 0, 10, 10),
        )
        self.assertTrue(products["sidewalk"].equals(sidewalk))
        self.assertTrue(products["unpaved path"].is_empty)
        self.assertTrue(products["road"].is_empty)

    def test_shoreline_and_road_partition_sloping_terrain_without_overlap(self):
        vertices = np.array(
            [[0, 0, 0], [10, 0, 1], [20, 0, 2], [0, 10, 2], [10, 10, 4], [20, 10, 6]]
        )
        quads = np.array([[0, 1, 4, 3], [1, 2, 5, 4]])
        water = Polygon([(0, 2), (20, 6), (20, 10), (0, 10)]).difference(
            box(11, 7, 14, 9)
        )
        road = box(3, 0, 5, 10).union(box(16, 0, 18, 10))
        products = partition_ground(
            vertices,
            quads,
            np.array([0, 1]),
            ("grass", "soil", "water", "road"),
            {2: water, 3: road},
        )
        expected = {
            "water": water,
            "road": road.difference(water),
            "grass": box(0, 0, 10, 10).difference(water.union(road)),
            "soil": box(10, 0, 20, 10).difference(water.union(road)),
        }
        areas = {name: [] for name in expected}
        for name, points, faces in products:
            areas[name].extend(shapely.polygons(points[faces][:, :, :2]))
            for x, y, z in points[faces].reshape(-1, 3):
                if x <= 10:
                    height = x / 10 + 0.3 * y if x >= y else 0.2 * (x + y)
                else:
                    height = x / 10 + 0.4 * y if x - 10 >= y else 0.2 * x + 0.3 * y - 1
                self.assertAlmostEqual(z, height)
        for name, parts in areas.items():
            self.assertAlmostEqual(shapely.area(parts).sum(), expected[name].area)
            self.assertAlmostEqual(
                shapely.union_all(parts).symmetric_difference(expected[name]).area, 0
            )
