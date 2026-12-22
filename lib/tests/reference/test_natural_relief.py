from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.triangulation import (
    _paired_edges,
    improve_terrain_diagonals,
    minimum_angle,
    split_edges,
    split_indexed_edges,
    triangle_edge_index,
)
from outshine.sources.elevation import Elevation
from outshine.terrain import surface_relief
from outshine.terrain.basalt_relief import MAX_RELIEF_M, basalt_bank_relief
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice
from outshine.terrain.microrelief import terrain_microrelief
from outshine.terrain.natural_relief import (
    BEACH_RELIEF,
    DRY_RELIEF,
    FOREST_RELIEF,
    dry_relief_field,
    dry_relief_prior,
    grade_difference,
    natural_surface_relief,
    natural_surface_reliefs,
    relief_contacts,
    relief_reaches,
    resample_fitted_ground,
    terrain_roughness,
)
from outshine.terrain.slab_lava import (
    SLAB_LAVA_RELIEF,
    SlabLavaExposure,
    slab_lava_field,
)
from outshine.terrain.support_products import SupportProducts, SuspendedRouteDeck
from outshine.terrain.surface_relief import (
    adaptive_relief_cuts,
    grid_cuts,
    indexed_boundary_distance,
    refine_surface_relief,
    refine_surface_reliefs,
)
from outshine.terrain.volcanic import BASALT_BANK_FORM, basalt_bank_weights
from outshine.world.geometry_products import LocalGeometry
from outshine.world.scene import SurfaceDraw, shade_continuous_ground


def plane(left, bottom, right, top):
    xy = np.array([[left, bottom], [right, bottom], [right, top], [left, top]])
    return np.column_stack((xy, 0.14 * xy[:, 0])), np.array([[0, 1, 2], [0, 2, 3]])


class NaturalReliefTest(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            lon=55.827, lat=-4.37, datum=6.0, metres=np.array([110999.0, 110585.0])
        )
        self.ground = plane(-13, -14, 13, 14)
        self.path = plane(-0.85, -14, 0.85, 14)

    def test_diagonal_candidates_keep_edge_order_and_exclude_triple_contacts(self):
        vertices = np.zeros((7, 3))
        faces = np.array([[3, 1, 2], [1, 3, 0], [3, 1, 4], [5, 2, 1], [2, 3, 6]], dtype=np.int32)
        adjacent, sides = _paired_edges(vertices, faces)
        np.testing.assert_array_equal(adjacent, [[0, 3], [0, 4]])
        np.testing.assert_array_equal(sides, [[1, 1], [2, 0]])
        self.assertEqual(_paired_edges(vertices, faces[:0])[0].shape, (0, 2))

    def test_indexed_splits_preserve_midpoints_diagonals_and_parent_order(self):
        vertices, faces = self.ground
        index = triangle_edge_index(vertices, faces)
        # Exercise every split pattern, including the shared diagonal.
        for mask in range(1 << len(index.pairs)):
            selected = (mask & (1 << np.arange(len(index.pairs)))) != 0
            expected = split_edges(
                vertices, faces, selected[index.edges], return_parents=True, prefer_compact=True,
            )
            actual = split_indexed_edges(vertices, faces, index, selected, return_parents=True)
            for result, reference in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(result, reference)

            probes = surface_relief._ReliefProbes(index)
            probes.edges[:] = np.arange(len(index.pairs))
            probes.centres[:] = np.arange(len(faces))
            points, triangles, parents = actual
            child_index = triangle_edge_index(points, triangles)
            child = probes.refined(child_index, triangles, parents, selected, len(vertices))
            for old, new, values in (
                (index.pairs, child_index.pairs, child.edges),
                (faces, triangles, child.centres),
            ):
                lookup = {tuple(row): i for i, row in enumerate(old)}
                np.testing.assert_array_equal(values, [lookup.get(tuple(row), np.nan) for row in new])

    def test_local_refinement_samples_unchanged_patch_only_once(self):
        axis = np.arange(-6, 7, 2, dtype=float)
        vertices, quads = lattice(axis, axis, lambda xy: np.zeros(len(xy)))
        faces = terrain_triangles(quads)
        samples = []

        def displacement(points, *_):
            samples.extend(map(tuple, points[points[:, 0] < -2, :2]))
            return 0.3 * np.exp(-np.sum((points[:, :2] - [3, 1]) ** 2, axis=1))

        _, refined = refine_surface_relief(
            (vertices, faces), np.zeros(2), displacement, reach_m=10, step_m=None,
            clearance_m=0, retain_coarse=True, coarse_error_m=0.01, coarse_levels=3,
        )
        self.assertGreater(len(refined), len(faces))
        self.assertTrue(samples)
        self.assertEqual(len(samples), len(set(samples)))

    def test_mixed_overlay_keeps_the_contact_distance_to_reserved_ground(self):
        # A collapsed sliver can leave a line in an otherwise areal difference.
        mixed = shapely.GeometryCollection([
            shapely.box(-13, -14, -.85, 14), shapely.LineString([(1, 0), (2, 0)]),
        ])
        with patch.object(shapely, "difference", return_value=mixed):
            area = surface_relief.relief_footprint(self.ground, self.path, None)
        clearance = indexed_boundary_distance(area.boundary)
        np.testing.assert_allclose(clearance(np.array([[-1., 0.]]), 1.), [.15])

    def test_relief_reuse_requires_unchanged_supports_contacts_and_elevation(self):
        with TemporaryDirectory() as directory:
            source = self.source
            source.relief_cache = Path(directory)
            source.dem = Elevation([])
            source.covered_height = lambda xy: 0.14 * xy[:, 0]
            protection = SimpleNamespace(footprint=shapely.box(10, 10, 12, 12))
            local = LocalGeometry(
                geometry=MeshBuffers(ground=self.ground),
                support=SupportProducts(
                    terrain_lattice=self.ground[0][[0, 1, 3, 2]],
                    shore=SimpleNamespace(protection=protection),
                ),
            )
            def solve():
                return resample_fitted_ground(local, source, 16)["ground"]

            with patch("outshine.terrain.natural_relief.refine_surface_reliefs",
                       wraps=refine_surface_reliefs) as refine:
                for cold, warm in zip(solve(), solve(), strict=True):
                    np.testing.assert_array_equal(cold, warm, strict=True)
                self.assertEqual(refine.call_count, 1)
                local.geometry["unpaved path"] = self.path
                solve()
                protection.footprint = shapely.box(6, 6, 8, 8)
                solve()
                self.ground[0][0, 2] += 0.01
                solve()
                source.dem.receipts[(12, 0, 0)] = {"sha256": "changed"}
                solve()
                self.assertEqual(refine.call_count, 5)
                source.dem.detail = object()
                solve()
                solve()
                self.assertEqual(refine.call_count, 7)

    def test_default_recovers_source_curvature_across_materials_and_pins_contacts(self):
        def source_height(xy):
            x, y = xy.T
            return 0.14 * x + 0.28 * np.sin(np.pi * y / 16)

        def mesh(east):
            points, cells = lattice(east, [-16, 0, 16], source_height)
            return points, terrain_triangles(cells)

        ground = mesh([-24, -16, -8, 0])
        meadow = mesh([0, 8, 16, 24])
        shore = shapely.box(15, -16, 24, 16)
        support = SupportProducts(
            terrain_lattice=mesh(np.arange(-24, 25, 8))[0],
            shore=SimpleNamespace(protection=SimpleNamespace(footprint=shore)),
        )
        local = LocalGeometry(
            geometry=MeshBuffers(ground=ground, meadow=meadow),
            support=support,
        )
        local.geometry["unpaved path"] = mesh([-24, -16])
        source = SimpleNamespace(**vars(self.source), height=source_height, covered_height=source_height)
        refined = resample_fitted_ground(local, source, 24)
        west = indexed_surface_elevations(refined["ground"])
        east = indexed_surface_elevations(refined["meadow"])
        stations = np.column_stack((np.zeros(41), np.linspace(-12, 12, 41)))
        np.testing.assert_allclose(west(stations), east(stations), atol=1e-8)
        relief = terrain_microrelief(source, np.array([[0, 8]]))[0]
        self.assertAlmostEqual(west([[0, 8]])[0], 0.28 + relief)
        np.testing.assert_allclose(west([[-16, 8]]), [-16 * 0.14])
        np.testing.assert_allclose(east([[16, 8], [20, 8]]), [16 * 0.14, 20 * 0.14])
        self.assertNotIn("unpaved path", refined)

    def test_native_residual_fades_to_the_default_and_preserves_the_shore(self):
        def height(xy):
            return 2 * np.sin(np.pi * xy[:, 1] / 16)

        points, cells = lattice(np.arange(-24, 25, 8), [-16, 0, 16], height)
        shore = SimpleNamespace(protection=SimpleNamespace(footprint=shapely.box(16, -16, 24, 16)))
        local = LocalGeometry(
            geometry=MeshBuffers(ground=(points, terrain_triangles(cells))),
            support=SupportProducts(terrain_lattice=points, shore=shore),
        )
        source = SimpleNamespace(
            **vars(self.source),
            height=height,
            covered_height=height,
            terrain_detail=SimpleNamespace(max_native_relief_m=1.25),
            raster_coverage=lambda xy: np.clip(xy[:, 0] / 16, 0, 1),
        )
        sample = indexed_surface_elevations(resample_fitted_ground(local, source, 24)["ground"])
        stations = np.array([[-8, 8], [8, 8], [8, -8], [16, 8]])
        residual = terrain_microrelief(source, stations) * (1 - source.raster_coverage(stations))
        np.testing.assert_allclose(sample(stations), [0.35, 0.8, -0.8, 0] + residual, atol=1e-12)

        source.terrain_detail = SimpleNamespace(coverage=source.raster_coverage)
        sample = indexed_surface_elevations(resample_fitted_ground(local, source, 24)["ground"])
        np.testing.assert_allclose(sample(stations), [0.35, 0.35, -0.35, 0] + residual, atol=1e-12)

    def test_coarse_relief_keeps_separate_terrain_levels_at_a_retained_cut(self):
        upper, upper_faces = plane(-8, -8, 0, 8)
        lower, lower_faces = plane(0, -8, 8, 8)
        upper[:, 2] = 2.0
        lower[:, 2] = 0.0
        meshes = {"grass": (upper, upper_faces), "ground": (lower, lower_faces)}
        refined = refine_surface_reliefs(
            meshes,
            np.zeros(2),
            lambda xyz, *_: np.full(len(xyz), 0.15),
            reach_m=12,
            step_m=None,
            clearance_m=0,
            retain_coarse=True,
            coarse_error_m=0.02,
            coarse_levels=2,
        )
        seam = np.column_stack((np.zeros(17), np.linspace(-8, 8, 17)))
        for name, height, centre in (("grass", 2, -4), ("ground", 0, 4)):
            with self.subTest(material=name):
                sample = indexed_surface_elevations(refined[name])
                np.testing.assert_allclose(sample(seam), height, atol=1e-9)
                self.assertAlmostEqual(sample([[centre, 0]])[0], height + 0.15)

    def test_native_grid_spacing_recovers_a_narrow_ridge_between_fitted_vertices(self):
        def height(xy):
            return 2.5 * np.maximum(0, 1 - abs(xy[:, 0] - 3) / 2.4)

        points, cells = lattice(np.arange(-24, 25, 8), np.arange(-16, 17, 8), height)
        path = shapely.box(-2, -16, 0, 16)
        local = LocalGeometry(
            geometry=MeshBuffers(ground=(points, terrain_triangles(cells))),
            support=SupportProducts(
                terrain_lattice=points, shore=SimpleNamespace(protection=SimpleNamespace(footprint=path)),
            ),
        )
        detail = SimpleNamespace(max_native_relief_m=5)
        source = SimpleNamespace(
            **vars(self.source), height=height, covered_height=height, terrain_detail=detail,
            raster_coverage=lambda xy: np.ones(len(xy)),
        )
        default = indexed_surface_elevations(resample_fitted_ground(local, source, 24)["ground"])
        detail.spacing = (1, 1)
        native = indexed_surface_elevations(resample_fitted_ground(local, source, 24)["ground"])
        x, y = np.meshgrid(np.linspace(2.5, 7, 40), [-7, -3, 1, 5])
        stations = np.column_stack((x.ravel(), y.ravel()))
        target = height(stations)
        self.assertLess(np.mean(abs(native(stations) - target)), 0.5 * np.mean(abs(default(stations) - target)))
        np.testing.assert_array_equal(native([[-1, -5], [0, 3]]), 0)

    def test_fine_raster_recovers_a_ledge_without_a_capture_specific_limit(self):
        def height(xy):
            return 1.9 * np.maximum(0, 1 - abs(xy[:, 0] - 4) / 3.5)

        points, cells = lattice(np.arange(-24, 25, 8), np.arange(-16, 17, 8), height)
        protected = shapely.box(-3, -16, 0, 16)
        local = LocalGeometry(
            geometry=MeshBuffers(ground=(points, terrain_triangles(cells))),
            support=SupportProducts(
                terrain_lattice=points,
                shore=SimpleNamespace(protection=SimpleNamespace(footprint=protected)),
            ),
        )
        detail = SimpleNamespace(spacing=(6, 6), coverage=lambda xy: np.ones(len(xy)))
        source = SimpleNamespace(
            **vars(self.source), height=height, covered_height=height, terrain_detail=detail,
            raster_coverage=detail.coverage,
        )
        coarse = indexed_surface_elevations(resample_fitted_ground(local, source, 24)["ground"])
        detail.spacing = (1, 1)
        fine = indexed_surface_elevations(resample_fitted_ground(local, source, 24)["ground"])
        stations = np.array([[4, -6], [4, 0], [4, 6]])
        expected = height(stations)
        self.assertLess(np.mean(abs(fine(stations) - expected)), 0.20)
        self.assertGreater(np.mean(abs(coarse(stations) - expected)), 1.0)
        np.testing.assert_array_equal(fine([[-2, -3], [-1, 5], [0, 8]]), 0)

    def test_roughness_prefers_broken_slopes_and_rebases_with_the_world_grid(self):
        def height(xy):
            x, y = xy.T
            broken = 1.6 * np.tanh((x - 2) / 1.3) + 1.35 * np.cos(0.66 * (y - 13))
            return 0.28 * x + np.where(y < 0, 0, broken)

        source = SimpleNamespace(**vars(self.source), covered_height=height)
        offset = np.array([7.0, 1.1])
        shifted = SimpleNamespace(**(vars(source) | {
            "lon": source.lon + offset[0] / source.metres[0],
            "lat": source.lat + offset[1] / source.metres[1],
            "covered_height": lambda xy: height(xy + offset),
        }))
        xy = np.column_stack((np.arange(-6, 10, 0.1), np.full(160, 13)))
        fixed = terrain_roughness(source, 36)
        self.assertGreater(fixed.sample(xy).max(), 0.45)
        np.testing.assert_allclose(
            fixed.sample(xy), terrain_roughness(shifted, 36).sample(xy - offset), atol=2e-8,
        )
        np.testing.assert_array_equal(fixed.sample(xy - [0, 24]), 0)

    def test_flat_coarse_surface_is_tessellated_to_resolve_microrelief(self):
        height = lambda xy: np.zeros(len(xy))
        points, cells = lattice(np.arange(-24, 25, 8), np.arange(-24, 25, 8), height)
        faces = terrain_triangles(cells)
        protection = SimpleNamespace(footprint=shapely.box(0, -24, 8, 24))
        local = LocalGeometry(
            geometry=MeshBuffers(ground=(points, faces)),
            support=SupportProducts(terrain_lattice=points, shore=SimpleNamespace(protection=protection)),
        )
        source = SimpleNamespace(**vars(self.source), height=height, covered_height=height)
        vertices, refined = resample_fitted_ground(local, source, 24)["ground"]
        self.assertGreater(len(refined), len(faces))
        self.assertGreater(np.ptp(vertices[:, 2]), 0.03)
        sample = indexed_surface_elevations((vertices, refined))
        np.testing.assert_array_equal(sample([[0, 4], [4, 4], [8, 4]]), 0)

    def test_inferred_bedrock_shapes_a_coarse_face_and_respects_fitted_support(self):
        def height(xy):
            return 0.8 * xy[:, 0] + 0.1 * xy[:, 1]

        points, cells = lattice(np.arange(-24, 25, 8), np.arange(-24, 25, 8), height)
        protection = SimpleNamespace(footprint=shapely.box(-1, -24, 4, 24))
        local = LocalGeometry(
            geometry=MeshBuffers(ground=(points, terrain_triangles(cells))),
            support=SupportProducts(terrain_lattice=points, shore=SimpleNamespace(protection=protection)),
        )
        source = SimpleNamespace(**vars(self.source), height=height, covered_height=height)
        minerals = SimpleNamespace(sample=lambda lat, lon: np.column_stack((
            np.where(lon < source.lon, 0.9, 0.1), np.zeros(len(lat)),
        )))
        before = indexed_surface_elevations(resample_fitted_ground(local, source, 24)["ground"])
        rock = indexed_surface_elevations(
            resample_fitted_ground(local, source, 24, substrate=minerals)["ground"]
        )
        y = np.arange(-14, 15)
        exposed = np.column_stack((np.full(len(y), -9), y))
        soil = exposed + [20, 0]
        shore = exposed + [9, 0]
        self.assertGreater(np.std(rock(exposed) - before(exposed)), 0.035)
        np.testing.assert_allclose(rock(soil), before(soil), atol=0.025)
        np.testing.assert_allclose(rock(shore), height(shore), atol=1e-9)

        source.terrain_detail = SimpleNamespace(coverage=lambda xy: np.ones(len(xy)))
        source.raster_coverage = source.terrain_detail.coverage
        measured = indexed_surface_elevations(
            resample_fitted_ground(local, source, 24, substrate=minerals)["ground"]
        )
        np.testing.assert_allclose(measured(exposed), height(exposed), atol=1e-9)

    def test_default_normals_match_across_ground_materials_and_keep_vertical_faces(self):
        left, left_faces = plane(-2, -1, 0, 1)
        right, right_faces = plane(0, -1, 2, 1)
        right[:, 2] *= 3
        right = np.vstack((right, [2, 1, 3]))
        right_faces = np.vstack((right_faces, [1, 2, 4]))
        draws = [
            SurfaceDraw("ground", left, left_faces, None, (1, 0)),
            SurfaceDraw("grass", right, right_faces, None, (1, 0)),
            SurfaceDraw("road", left, left_faces, None, (1, 0)),
        ]
        ground, meadow, rock, road = shade_continuous_ground(draws, {"ground", "grass"})
        np.testing.assert_allclose(ground.normals[[1, 2]], meadow.normals[[0, 3]])
        self.assertLess(ground.normals[1, 0], ground.normals[0, 0])
        np.testing.assert_array_equal(rock.faces, [[1, 2, 4]])
        self.assertIsNone(rock.normals)
        self.assertIs(road, draws[-1])

    def test_colonized_steep_rock_welds_to_ground_without_smoothing_a_wall(self):
        floor, floor_faces = plane(-2, -1, 0, 1)
        rock, rock_faces = plane(0, -1, 2, 1)
        rock[:, 2] = 2.6 * rock[:, 0]
        rock = np.vstack((rock, [2, 1, 7]))
        rock_faces = np.vstack((rock_faces, [1, 2, 4]))
        draws = [
            SurfaceDraw("ground", floor, floor_faces, None, (1, 0)),
            SurfaceDraw("bare rock with lichen", rock, rock_faces, None, (1, 0)),
            SurfaceDraw("retaining wall with lichen", rock, rock_faces, None, (1, 0)),
        ]
        ground, colonized, vertical, wall = shade_continuous_ground(
            draws, {"ground", "bare rock"}, steep_rock={"bare rock"},
        )
        np.testing.assert_allclose(ground.normals[[1, 2]], colonized.normals[[0, 3]])
        np.testing.assert_array_equal(vertical.faces, [[1, 2, 4]])
        self.assertIsNone(vertical.normals)
        self.assertIs(wall, draws[-1])

    def test_slab_lava_keeps_the_tread_and_mapped_flow_boundary(self):
        habitat = shapely.box(-10, -9, 10, 9)
        mesh = natural_surface_relief(
            self.ground, self.source, np.zeros(2), 770, 1.65, 2083,
            SLAB_LAVA_RELIEF, reserve=self.path, habitat=habitat, field=slab_lava_field,
        )
        points = np.array([
            (x, y) for x in np.arange(-12, 13, 0.25) for y in np.arange(-12, 13, 0.25)
        ])
        outside = ~shapely.contains_xy(habitat, *points.T) | (abs(points[:, 0]) <= 0.85)
        displacement = indexed_surface_elevations(mesh)(points) - 0.14 * points[:, 0]
        np.testing.assert_allclose(displacement[outside], 0, atol=1e-7)
        self.assertGreater(np.ptp(displacement[~outside]), 0.5)
        weight = SlabLavaExposure(habitat, self.source, 2083).sample(points)
        self.assertTrue(np.all(weight[~shapely.contains_xy(habitat, *points.T)] == 0))
        self.assertGreater(np.ptp(weight), 0.6)

    def test_grade_keeps_the_supported_slope_when_a_probe_crosses_a_cut(self):
        xy = np.array([[0.799, 0], [0.801, 0]])
        boundary = indexed_boundary_distance(shapely.box(0, -9, 9, 9).boundary)
        edge = xy[:, 0]

        def heights(xy, curvature):
            x, y = xy.T
            return 0.14 * x - 0.02 * y + curvature * x**2

        def on_support(xy, curvature):
            return np.where(xy[:, 0] >= 0, heights(xy, curvature), -np.inf)

        linear = np.column_stack((xy, heights(xy, 0)))
        grade = grade_difference(linear, lambda xy: on_support(xy, 0), boundary, edge)
        np.testing.assert_allclose(grade, [[0.224, -0.032]] * 2, atol=1e-8)

        curved = np.column_stack((xy, heights(xy, 0.06)))
        grade = grade_difference(curved, lambda xy: on_support(xy, 0.06), boundary, edge)
        self.assertLess(abs(grade[1, 0] - grade[0, 0]), 0.0005)

    def test_adaptive_grid_samples_curvature_and_keeps_planar_cells_coarse(self):
        area = shapely.box(-16, -16, 16, 16)
        bounds = np.array([[-16, -16], [16, 16]])
        centre = np.zeros(2)
        scale = (800.0, 1.65, 0.75, 4)
        fixed = grid_cuts(area, bounds, np.full(2, 2.44), centre)
        plane_cuts = adaptive_relief_cuts(
            area, centre, bounds, 2.44, None, lambda xy: 0.12 * xy[:, 0], scale,
        )
        self.assertEqual(len(plane_cuts), len(fixed))

        occupied = set()

        def relief(xy):
            stations = {tuple(point) for point in xy}
            self.assertTrue(occupied.isdisjoint(stations))
            occupied.update(stations)
            return 0.28 * np.exp(-np.sum((xy - [3.2, 1.4]) ** 2, axis=1) / 1.22)

        cuts = adaptive_relief_cuts(area, centre, bounds, 2.44, None, relief, scale)
        detail = shapely.union_all(cuts[len(fixed):])
        self.assertGreater(detail.length, 1.0)
        self.assertTrue(shapely.box(-1, -4, 8, 7).covers(detail))
        occupied.clear()
        aerial = adaptive_relief_cuts(
            area, centre, bounds, 2.44, None, relief, (800.0, 90.0, 0.75, 4),
        )
        self.assertLess(len(aerial), len(cuts))

    def test_adaptive_grid_detects_a_hollow_between_the_coarse_midpoints(self):
        step = 2.44
        centre = np.zeros(2)
        bounds = np.array([[0, 0], [step, step]])
        area = shapely.box(*bounds.ravel())
        hollow = np.full(2, step / 4)

        def relief(xy):
            return -0.16 * np.exp(-np.sum((xy - hollow) ** 2, axis=1) / 0.15**2)

        fixed = grid_cuts(area, bounds, np.full(2, step), centre)
        cuts = adaptive_relief_cuts(
            area, centre, bounds, step, None, relief, (800.0, 1.65, 0.75, 4),
        )
        detail = shapely.union_all(cuts[len(fixed):])
        self.assertLess(detail.distance(shapely.Point(hollow)), 1e-7)

    def test_preserves_fit_at_the_path_and_pins_the_world_lattice(self):
        source = self.source
        params = (844, 1.65, 2699, BEACH_RELIEF)
        scene = natural_surface_relief(
            self.ground,
            source,
            np.zeros(2),
            *params,
            reserve=self.path,
        )
        before = indexed_surface_elevations(self.ground)
        after = indexed_surface_elevations(scene)
        stations = np.column_stack((np.zeros(29), np.linspace(-13.7, 13.7, 29)))
        np.testing.assert_allclose(after(stations), before(stations), atol=1e-6)
        patches = np.stack(
            np.meshgrid(np.linspace(2.6, 8.5, 21), np.linspace(-4, 5, 23)), axis=-1
        )
        xy = patches.reshape(-1, 2)
        self.assertGreater(np.ptp(after(xy) - before(xy)), 0.08)

        shift = np.array([3.7, -8.1])
        moved = SimpleNamespace(**vars(source))
        moved.lon, moved.lat = (source.lon, source.lat) + shift / source.metres
        shift_xyz = np.r_[shift, 0]
        shifted = natural_surface_relief(
            (self.ground[0] - shift_xyz, self.ground[1]),
            moved,
            -shift,
            *params,
            reserve=(self.path[0] - shift_xyz, self.path[1]),
        )
        repeat = indexed_surface_elevations(shifted)
        np.testing.assert_allclose(after(xy), repeat(xy - shift), atol=1e-5)

    def test_forest_relief_matches_in_overlapping_camera_windows(self):
        shift = np.array([8.7, -6.5, 4.1])
        source = self.source
        moved = SimpleNamespace(**vars(source))
        moved.lon, moved.lat = np.array([source.lon, source.lat]) + shift[:2] / source.metres
        moved.datum += shift[2]
        centre = np.zeros(2)
        params = (844, 1.65, 2699, FOREST_RELIEF)
        first = natural_surface_relief(
            self.ground, source, centre, *params, reserve=self.path,
        )
        second = natural_surface_relief(
            (self.ground[0] - shift, self.ground[1]),
            moved,
            centre,
            *params,
            reserve=(self.path[0] - shift, self.path[1]),
        )
        after, repeat = map(indexed_surface_elevations, (first, second))
        stations = np.stack(
            np.meshgrid(np.linspace(2.6, 8.5, 21), np.linspace(-4, 5, 23)), axis=-1
        ).reshape(-1, 2)
        before = indexed_surface_elevations(self.ground)
        self.assertGreater(np.ptp(after(stations) - before(stations)), 0.08)
        np.testing.assert_allclose(
            after(stations), repeat(stations - shift[:2]) + shift[2], rtol=0, atol=1e-5,
        )
        aerial = natural_surface_relief(
            self.ground, source, centre, 844, 85, 2699, FOREST_RELIEF, reserve=self.path,
        )
        self.assertLess(len(aerial[1]), len(first[1]))

    def test_fine_relief_fades_into_the_same_coarse_surface(self):
        axis = np.arange(-8, 9, dtype=float)
        vertices, quads = lattice(axis, axis, lambda xy: np.zeros(len(xy)))
        mesh = vertices, terrain_triangles(quads)
        protected = plane(-5.4, -6, -4.6, 6)
        near_protected = plane(0.8, -1, 1.2, 1)
        fine_reserve = (
            np.vstack((protected[0], near_protected[0])),
            np.vstack((protected[1], near_protected[1] + len(protected[0]))),
        )

        def displacement(points, distance_to_boundary, _):
            x, y = points[:, :2].T
            clearance = distance_to_boundary(points[:, :2], 0.5)
            ripple = np.sin(2 * np.pi * x) * np.sin(2 * np.pi * y)
            return (0.12 + 0.015 * ripple) * np.clip(clearance / 0.5, 0, 1)

        def window(centre_x):
            centre = np.array([centre_x, 0])
            return refine_surface_relief(
                mesh, centre, displacement, reach_m=2.75, step_m=0.25,
                clearance_m=0.05, reserve=fine_reserve, retain_coarse=True,
                coarse_contacts=(protected, None),
                taper=lambda xy: np.clip(2.75 - np.linalg.norm(xy - centre, axis=1), 0, 1),
            )

        first, moved = map(indexed_surface_elevations, (window(0), window(1.75)))
        centres = np.array([[0.25, 0.25], [2.75, 0.25], [6.25, 0.25], [-5, 0], [1, 0]])
        np.testing.assert_allclose(first(centres), [0.135, 0.12, 0.12, 0.0, 0.0], atol=1e-6)
        np.testing.assert_allclose(moved(centres), [0.135, 0.105, 0.12, 0.0, 0.0], atol=1e-6)

    def test_fine_relief_resolves_the_height_field_with_fewer_faces(self):
        axis = np.arange(-4, 5, 2, dtype=float)
        vertices, quads = lattice(axis, axis, lambda xy: np.zeros(len(xy)))
        mesh = vertices, terrain_triangles(quads)

        def ripple(xy):
            return 0.14 * np.sin(np.pi * xy / 2).prod(axis=1)

        def displacement(points, _boundary, _sample):
            return ripple(points[:, :2])

        points, faces = refine_surface_relief(
            mesh, np.zeros(2), displacement, reach_m=4, step_m=1.7, clearance_m=0,
            retain_coarse=True, adaptive_projection=(600., 1.6, 0.75, 3),
            height_error_m=0.012,
        )
        grid = np.linspace(-3.9, 3.9, 41)
        probes = np.column_stack([part.ravel() for part in np.meshgrid(grid, grid)])
        height = indexed_surface_elevations((points, faces))
        np.testing.assert_allclose(height(probes), ripple(probes), atol=0.012, rtol=0)
        self.assertLess(len(faces), 2000)

    def test_coarse_relief_splits_an_underresolved_shared_edge(self):
        def patch(east, height):
            vertices, quads = lattice(
                east, np.arange(-4, 5, 2, dtype=float), lambda xy: np.full(len(xy), height),
            )
            return vertices, terrain_triangles(quads)

        # Earlier projected cuts can evaluate a shared vertex on different planes.
        meshes = {
            "ground": patch(np.arange(-4, 1, 2, dtype=float), 0.0),
            "forest floor": patch(np.arange(0, 5, 2, dtype=float), 1e-10),
        }

        def displacement(points, _distance, _sample):
            distance = np.linalg.norm(points[:, :2] - [0, 1], axis=1)
            return 0.12 * np.maximum(1 - distance, 0)

        refined = refine_surface_reliefs(
            meshes, np.array([20, 20]), displacement,
            reach_m=2.75, step_m=0.25, clearance_m=0.05,
            reserve=plane(-0.3, -1.5, 0.3, -0.5),
            retain_coarse=True, coarse_error_m=0.028,
        )
        for name in meshes:
            surface = indexed_surface_elevations(refined[name])
            np.testing.assert_allclose(
                surface(np.array([[0, 1], [0, -1], [0, -3]])), [0.12, 0.0, 0.0], atol=1e-9,
            )
            self.assertGreater(len(refined[name][1]), len(meshes[name][1]))
            self.assertLess(len(refined[name][1]), 2 * len(meshes[name][1]))

    def test_only_split_contact_faces_need_new_coverage_queries(self):
        # The small isolated triangle crosses the same reservation as the
        # large patch but has no shared edges that can be bisected.
        vertices, faces = plane(0., 0., 6., 6.)
        vertices = np.vstack((vertices, [[0, 8, 0], [0.5, 8, 0], [0, 8.5, 0]]))
        faces = np.vstack((faces, [4, 5, 6]))
        coverage = surface_relief.coarse_face_coverage
        with (
            patch.object(surface_relief, "coarse_face_coverage", wraps=coverage) as queries,
            patch.object(surface_relief, "indexed_surface_elevations", side_effect=AssertionError),
        ):
            refine_surface_relief(
                (vertices, faces), np.array([3, 3]), lambda p, *_: np.zeros(len(p)),
                reach_m=10, step_m=None, clearance_m=0, reserve=plane(-1, -1, 0.2, 9),
                retain_coarse=True, coarse_error_m=0.005, coarse_levels=2,
            )
        first, *later = queries.call_args_list
        self.assertTrue(np.any(first.args[0][first.args[1], 1] > 7))
        self.assertTrue(later)
        for query in later:
            self.assertTrue(np.all(query.args[0][query.args[1], 1] <= 6))
        self.assertFalse(later[-1].kwargs["split_contacts"])

    def test_coarse_displacement_shares_one_support_index_on_demand(self):
        def displacement(points, _distance, sample):
            xy = points[:, :2]
            np.testing.assert_allclose(sample(xy), 0.14 * xy[:, 0], atol=1e-9)
            self.assertTrue(np.isneginf(sample(xy, ceiling=-5)).all())
            return np.zeros(len(points))

        with patch.object(
            surface_relief, "indexed_surface_elevations", wraps=indexed_surface_elevations,
        ) as index:
            refine_surface_relief(
                self.ground, np.zeros(2), displacement, reach_m=30, step_m=None,
                clearance_m=0, retain_coarse=True, coarse_error_m=0.005, coarse_levels=2,
            )
        index.assert_called_once()

    def test_coarse_contact_refinement_keeps_unsplit_route_edge(self):
        vertices, quads = lattice(
            np.arange(0, 7, 3, dtype=float), np.arange(0, 7, 3, dtype=float),
            lambda xy: np.zeros(len(xy)),
        )
        faces = terrain_triangles(quads)
        reserve = plane(-1, 0.5, 1, 3.5)

        def displacement(points, _distance, _sample):
            x, y = points[:, :2].T
            return 0.2 * np.exp(-0.25 * ((x - 2) ** 2 + (y - 2) ** 2))

        points, refined = refine_surface_relief(
            (vertices, faces), np.array([3, 3]), displacement, reach_m=10, step_m=None,
            clearance_m=0, reserve=reserve, retain_coarse=True,
            coarse_error_m=0.005, coarse_levels=2,
        )
        used = points[np.unique(refined)]
        np.testing.assert_array_equal(np.sort(used[used[:, 0] == 0, 1]), [0, 3, 6])
        self.assertGreater(len(refined), len(faces))
        self.assertGreater(used[:, 2].max(), 0)

    def test_terrain_diagonal_uses_displaced_angles_and_preserves_height_bounds(self):
        xy = np.array([[0., 0.], [2., 2.], [-0.2, 2.4], [2.7, 0.2]])
        fitted = np.c_[xy, np.zeros(len(xy))]
        surface = np.c_[xy, xy @ [0.5, 1.75]]
        faces = np.array([[0, 1, 2], [1, 0, 3]])
        alternate = np.array([[2, 0, 3], [2, 3, 1]])
        material = np.zeros(2, dtype=int)
        interior = np.ones(2, dtype=bool)
        self.assertGreater(
            minimum_angle(fitted[faces]).min(), minimum_angle(fitted[alternate]).min(),
        )
        self.assertLess(minimum_angle(surface[faces]).min(), np.deg2rad(30))
        chosen = improve_terrain_diagonals(fitted, surface, faces, material, interior, 0.05)
        np.testing.assert_array_equal(chosen, alternate)
        self.assertGreater(minimum_angle(surface[chosen]).min(), np.deg2rad(30))

        for groups, movable in (([0, 1], interior), (material, [True, False])):
            kept = improve_terrain_diagonals(
                fitted, surface, faces, np.asarray(groups), np.asarray(movable), 0.05,
            )
            np.testing.assert_array_equal(kept, faces)

        uneven_fit, uneven_surface = fitted.copy(), surface.copy()
        uneven_fit[3, 2] += 0.20
        uneven_surface[3, 2] += 0.20
        for first, last in ((fitted, uneven_surface), (uneven_fit, surface)):
            kept = improve_terrain_diagonals(first, last, faces, material, interior, 0.05)
            allowed = improve_terrain_diagonals(first, last, faces, material, interior, 0.20)
            np.testing.assert_array_equal(kept, faces)
            np.testing.assert_array_equal(allowed, alternate)

    def test_coarse_short_edge_refinement_retains_compact_triangles(self):
        axis = np.arange(-4, 5, 2, dtype=float)
        vertices, quads = lattice(axis, axis, lambda xy: np.zeros(len(xy)))
        mesh = vertices, terrain_triangles(quads)

        def displacement(points, _boundary, _sample):
            distance = np.linalg.norm(points[:, :2] - (1, 0), axis=1)
            return 0.12 * np.maximum(1 - distance, 0)

        points, faces = refine_surface_relief(
            mesh, np.zeros(2), displacement, reach_m=4.0, step_m=None,
            clearance_m=0, retain_coarse=True, coarse_error_m=0.028,
        )

        height = indexed_surface_elevations((points, faces))
        np.testing.assert_allclose(height(np.array([[1., 0.], [0., 0.]])), [0.12, 0])
        self.assertGreaterEqual(minimum_angle(points[faces]).min(), np.deg2rad(30))

    def test_coarse_relief_ignores_micron_footprint_rounding(self):
        mesh = (
            np.array([[0., 0., 0.], [4., 0., 0.], [4., 4., 0.], [0., 4., 0.]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )

        def displacement(points, boundary, _sample):
            clearance = boundary(points[:, :2], 0.5)
            return 0.2 * np.clip((clearance - 0.01) / 0.49, 0, 1)

        def height(boundary_y):
            refined = refine_surface_relief(
                mesh, np.array([20, 20]), displacement,
                reach_m=2.75, step_m=0.25, clearance_m=0.05,
                exclusion=shapely.box(-1, -1, 5, boundary_y),
                retain_coarse=True, coarse_error_m=0.028,
            )
            return indexed_surface_elevations(refined)(np.array([[2., 2.], [1., 0.]]))

        baseline = height(-4e-7)
        self.assertGreater(baseline[0], 0.15)
        np.testing.assert_allclose(height(4e-7), baseline, atol=1e-6)
        np.testing.assert_allclose(height(0.10), [0.0, 0.0])

    def test_dry_relief_shares_a_material_edge_and_keeps_a_protected_route(self):
        left = plane(-13, -14, 0, 14)
        right = plane(0, -14, 13, 14)
        across = (np.vstack((left[0], right[0])), np.vstack((left[1], right[1] + 4)))
        route = plane(4.4, -14, 5.6, 14)
        settings = (self.source, np.zeros(2), 844, 1.65, 2699, DRY_RELIEF)
        with patch.object(
            surface_relief, "refine_fine_faces", wraps=surface_relief.refine_fine_faces,
        ) as detail:
            refined = natural_surface_reliefs(
                {"sand": left, "grass": right}, *settings,
                reference_ground=across, reserve=route, field=dry_relief_field,
            )
        detail.assert_called_once()
        west = indexed_surface_elevations(refined["sand"])
        east = indexed_surface_elevations(refined["grass"])
        stations = np.linspace(-12, 12, 57)
        seam = np.column_stack((np.zeros_like(stations), stations))
        np.testing.assert_allclose(west(seam), east(seam), atol=1e-7)
        self.assertGreater(np.ptp(west(seam)), 0.09)
        centreline = np.column_stack((np.full_like(stations, 5.0), stations))
        np.testing.assert_allclose(east(centreline), 0.70, atol=1e-7)

    def test_dry_land_retains_its_coarse_shape_as_the_camera_moves(self):
        axis = np.arange(-36, 37, 3.0)
        vertices, quads = lattice(axis, axis, lambda xy: xy @ [0.09, 0.05])
        mesh = vertices, terrain_triangles(quads)
        shift = np.array([8.4, -4.])
        cameras = ((np.zeros(2), 1.65), (shift, 1.65), (np.array([27., -30.]), 90.))
        with patch.object(
            surface_relief, "refine_fine_faces", wraps=surface_relief.refine_fine_faces,
        ) as detail:
            near, moved, aerial = (
                natural_surface_relief(
                    mesh, self.source, centre, 844, altitude, 2699, DRY_RELIEF,
                    reserve=self.path, field=dry_relief_field,
                )
                for centre, altitude in cameras
            )
        self.assertEqual(detail.call_count, 2)
        x, y = np.meshgrid(np.linspace(-16, 16, 43), np.linspace(-15, 15, 41))
        xy = np.column_stack((x.ravel(), y.ravel()))
        near_height, moved_height, aerial_height = map(
            indexed_surface_elevations, (near, moved, aerial),
        )
        close, far = near_height(xy), aerial_height(xy)
        self.assertGreater(np.ptp(far - xy @ [0.09, 0.05]), 0.10)
        # Include complete lattice cells in the shared full-strength region.
        shared = np.linalg.norm(xy - shift, axis=1) < 24
        np.testing.assert_allclose(close[shared], moved_height(xy[shared]), atol=1e-5, rtol=0)
        np.testing.assert_allclose(close, far, atol=0.035, rtol=0)
        route_y = np.linspace(-13.5, 13.5, 55)
        path = np.column_stack((np.zeros_like(route_y), route_y))
        for height in (near_height, moved_height, aerial_height):
            np.testing.assert_allclose(height(path), 0.05 * route_y, atol=1e-7)
        self.assertLess(len(aerial[1]), len(near[1]))

    def test_beach_relief_crosses_the_material_seam_and_pins_the_water_contact(self):
        left = plane(-13, -14, 0, 14)
        right = plane(0, -14, 13, 14)
        habitat = shapely.box(-13, -14, 13, 10)
        protected = plane(-13, -14, 13, -11)
        outside = plane(60, -14, 72, 14)
        settings = (self.source, np.zeros(2), 844, 1.65, 2699, BEACH_RELIEF)
        refined = natural_surface_reliefs(
            {"ground": left, "sand": right, "outside": outside}, *settings,
            habitat=habitat, reserve=protected,
        )
        self.assertIs(refined["outside"], outside)
        west = indexed_surface_elevations(refined["ground"])
        east = indexed_surface_elevations(refined["sand"])
        seam = np.column_stack((np.zeros(31), np.linspace(-9, 8, 31)))
        np.testing.assert_allclose(west(seam), east(seam), atol=1e-7)
        self.assertGreater(np.ptp(west(seam)), 0.09)

        x = np.linspace(0, 12, 25)
        for edge in (-11, 10):
            np.testing.assert_allclose(
                east(np.column_stack((x, np.full_like(x, edge)))), 0.14 * x, atol=1e-7,
            )

    def test_basalt_bank_forms_ledges_and_preserves_fitted_contacts(self):
        def bank(xy):
            return 1.18 * xy[:, 1]

        def mesh(east):
            points, cells = lattice(east, [0, 3, 6, 9], bank)
            return points, terrain_triangles(cells)

        atlas = SimpleNamespace(
            geology_forms={BASALT_BANK_FORM: (1,)},
            geology_cells=lambda lat, lon: np.ones_like(lat),
        )
        water = SimpleNamespace(water_class="lake", heights=lambda source, xy: np.zeros(len(xy)))
        shore = SimpleNamespace(
            bodies=(water,), contacts=(shapely.LineString([(-14, 0), (14, 0)]),),
            protection=SimpleNamespace(footprint=shapely.box(7, 1, 10, 5)),
        )
        path = mesh([-7.0, -6.0])
        local = LocalGeometry(
            geometry=MeshBuffers(ground=mesh([-13, 0]), grass=mesh([0, 13]), **{"unpaved path": path}),
            support=SupportProducts(shore=shore),
        )
        result = basalt_bank_relief(atlas, self.source, local, np.zeros(2), 844, 1.7, 2699)
        self.assertEqual(result.keys(), {"ground", "grass"})
        west = indexed_surface_elevations(result["ground"])
        east = indexed_surface_elevations(result["grass"])
        seam = np.column_stack((np.zeros(47), np.linspace(0, 9, 47)))
        np.testing.assert_allclose(west(seam), east(seam), atol=1e-8)
        marks = np.column_stack((np.full(50, 3.0), np.linspace(1.1, 6.5, 50)))
        self.assertLess(np.max(np.abs(east(marks) - bank(marks))), MAX_RELIEF_M + 1e-8)
        grade = np.abs(east(marks + [0, 0.13]) - east(marks - [0, 0.13])) / 0.26
        self.assertGreater(np.count_nonzero(grade < 0.58), 5)
        water_and_protected = np.array([[3.0, 0.0], [8.0, 3.0], [4.0, 8.0]])
        np.testing.assert_allclose(east(water_and_protected), bank(water_and_protected), atol=1e-8)
        tread = np.array([[-6.8, 1.3], [-6.2, 4.1]])
        np.testing.assert_allclose(west(tread), bank(tread), atol=1e-8)

        shelf, triangles = plane(1, 2, 4, 3)
        shelf[:, 2] = 2.32
        coast = shapely.STRtree(shore.contacts)
        np.testing.assert_array_equal(
            basalt_bank_weights(atlas, self.source, shelf, triangles, coast), 0,
        )
        inherited = basalt_bank_weights(
            atlas, self.source, shelf, triangles, coast, parent_height=bank,
        )
        self.assertGreater(inherited.min(), 0.99)

    def test_releases_a_separate_deck_and_keeps_pavement_contacts_and_low_soffits(self):
        ground = self.ground
        high = shapely.box(-5, -2, 5, 2)
        low = shapely.box(-5, 4, 5, 7)
        bearing = shapely.box(3.25, -0.8, 4.15, 0.8)
        carriageway = shapely.box(-0.8, -2, 0.8, 2)
        geometry = MeshBuffers(ground=ground)
        for area, offset in ((high, 4.0), (low, 0.6), (carriageway, 0.0)):
            vertices, indices = plane(*area.bounds)
            geometry.add("sidewalk", vertices + [0, 0, offset], indices)
        support = SupportProducts(suspended_route_decks=(
            SuspendedRouteDeck("sidewalk", slice(0, 2), high, 3.0, (bearing, carriageway)),
            SuspendedRouteDeck("sidewalk", slice(2, 4), low, 0.15, ()),
        ))
        local = LocalGeometry(geometry=geometry, support=support)
        centre = np.zeros(2)
        reserve, exclusion = relief_contacts(
            local, centre, DRY_RELIEF.reach_m, ("ground",),
            DRY_RELIEF.broad_m + DRY_RELIEF.narrow_m,
        )
        refined = natural_surface_relief(
            ground, self.source, centre, 844, 1.65, 2699, DRY_RELIEF,
            reserve=reserve, exclusion=exclusion, field=dry_relief_field,
        )
        height = indexed_surface_elevations(refined)
        open_xy = np.column_stack((np.linspace(-4.5, -2, 19), np.zeros(19)))
        self.assertGreater(np.ptp(height(open_xy) - 0.14 * open_xy[:, 0]), 0.01)
        pinned = np.array([[0, 0], [3.7, 0], [-3, 5], [4, 6]])
        np.testing.assert_allclose(height(pinned), 0.14 * pinned[:, 0], atol=1e-7)

    def test_dry_relief_prior_interpolates_regional_weights_in_world_space(self):
        source = self.source

        def land_cells(latitude, longitude):
            _, longitude = np.broadcast_arrays(latitude, longitude)
            regions = np.where(longitude < source.lon - 0.0002, 1,
                               np.where(longitude < source.lon, 732, 2))
            return np.zeros_like(regions), regions

        atlas = SimpleNamespace(land_cells=land_cells, manifest={
            "ecoregions": {"1": ["desert", 13], "732": ["steppe", 8], "2": ["forest", 1]}
        })
        prior = dry_relief_prior(atlas, source, np.zeros(2))
        xy = np.array([[-37.0, 0.0], [-11.0, 0.0], [0.0, 0.0], [11.0, 0.0]])
        np.testing.assert_allclose(prior.sample(xy), [1, 2 / 3, 1 / 3, 0], atol=1e-7)
        shift = np.array([7.2, -6.3])
        moved = SimpleNamespace(**vars(source))
        moved.lon, moved.lat = np.array([source.lon, source.lat]) + shift / source.metres
        other = dry_relief_prior(atlas, moved, -shift)
        np.testing.assert_allclose(prior.sample(xy), other.sample(xy - shift), atol=1e-7)

    def test_keeps_the_habitat_edge_and_uses_fewer_triangles_from_the_air(self):
        water_bank = shapely.box(-13, -14, 11, 14)
        near = natural_surface_relief(
            self.ground,
            self.source,
            np.zeros(2),
            844,
            1.65,
            2699,
            BEACH_RELIEF,
            habitat=water_bank,
        )
        aerial = natural_surface_relief(
            self.ground,
            self.source,
            np.zeros(2),
            844,
            85,
            2699,
            BEACH_RELIEF,
            habitat=water_bank,
        )
        self.assertEqual(relief_reaches(BEACH_RELIEF, 844, 85), ())
        self.assertGreater(len(near[1]), len(aerial[1]))
        boundary = np.column_stack((np.full(21, 11.0), np.linspace(-13.7, 13.7, 21)))
        unmodified = indexed_surface_elevations(self.ground)(boundary)
        for mesh in (near, aerial):
            np.testing.assert_allclose(
                indexed_surface_elevations(mesh)(boundary), unmodified, atol=1e-6
            )
