import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.geodesy import local_metric, metres_at
from outshine.materials.detail_coordinates import DetailFrame
from outshine.terrain.bedrock_face import (
    MAX_ROCK_RECESS_M,
    rock_face_exposure,
    rock_face_recess,
)
from outshine.terrain.coastal_granite_relief import (
    coastal_granite_relief,
    granite_displacement,
)
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice
from outshine.terrain.regional_tessellation import (
    EDGE_TARGET_PX,
    HEIGHT_ERROR_PX,
    TerrainProjection,
    block_distances,
    compact_grid,
    minimum_angle,
    refine_regional_triangles,
)
from outshine.water.shore_grade import (
    REVETMENT_TRANSITION_M,
    SHORE_QUERY_M,
    join_revetments,
    paved_revetments,
    shore_grade,
)
from outshine.water.water_surface import WaterBody
from outshine.world.regional import (
    TerrainSeam,
    _grid_heights,
    _tile_water,
    _wet_patch,
    beyond_region,
    regional_tile_grid,
    tile_surface,
)
from outshine.world.scene import SurfaceDraw, subdivide_ground_draw
from outshine.world.view import Projection, direction


class RegionalTessellationTest(unittest.TestCase):
    def test_block_range_covers_the_whole_camera_window_and_small_earthworks(self):
        x = np.arange(-600., 601., 10.)
        y = -x
        radius, focal = 50., 100.
        ranges = block_distances(x, y, radius, focal, ())
        # The nearest eye is at the edge of the window, not its centre.
        self.assertEqual(ranges[30, 37], 0.)
        self.assertEqual(ranges[30, 38], 110.)
        self.assertEqual(ranges[0, 0], np.hypot(530., 530.))
        # A narrow approach between grid vertices must still keep both
        # parent planes, including blocks touched only at the boundary.
        approach = (179., -6., 180., -5.)
        protected = block_distances(x, y, radius, focal, [approach])
        np.testing.assert_array_equal(np.argwhere(protected != ranges), [[30, 38], [30, 39]])

    def test_partial_tile_compaction_keeps_the_local_hole_and_odd_fringe(self):
        radius = 25.
        x = np.unique(np.r_[np.arange(-320., 321., 10.), -radius, radius])
        y = -x[1:]
        gx, gy = np.meshgrid(x, y)
        z = .02 * gx - .04 * gy + .05 * np.sin(gx + gy)
        vertices = np.column_stack((gx.ravel(), gy.ravel(), z.ravel()))
        nw = np.arange(gx.size).reshape(gx.shape)[:-1, :-1]
        cells = np.stack((nw, nw + len(x), nw + len(x) + 1, nw + 1), axis=-1)
        outside = (abs(x[:-1] + x[1:])[None, :] > 2 * radius) | (
            abs(y[:-1] + y[1:])[:, None] > 2 * radius
        )
        labels = np.zeros_like(nw)
        distances = block_distances(x, y, radius, 70., ())
        points, faces, _ = compact_grid(
            vertices, cells, labels, np.zeros_like(outside), SimpleNamespace(contacts=()),
            distances, 70., (), outside=outside,
        )
        self.assertLess(len(faces), 1.5 * outside.sum())
        domain = shapely.box(x[0], y[-1], x[-1], y[0]) - shapely.box(-radius, -radius, radius, radius)
        triangles = shapely.polygons(points[faces, :2])
        self.assertTrue(shapely.coverage_is_valid(triangles))
        self.assertTrue(shapely.coverage_union_all(triangles).equals(domain))
        fine = terrain_triangles(cells[outside])
        edge = shapely.intersects_xy(domain.boundary, *vertices[:, :2].T)
        np.testing.assert_array_equal(
            np.intersect1d(faces, np.flatnonzero(edge)), np.intersect1d(fine, np.flatnonzero(edge)),
        )
        sample = indexed_surface_elevations((points, faces))
        used = vertices[np.unique(fine)]
        np.testing.assert_allclose(sample(used[:, :2]), used[:, 2], atol=.1)

    def test_distant_blocks_keep_contacts_heights_and_shared_edges(self):
        size = 64
        axis = np.arange(size + 1) * 10.
        x, y = np.meshgrid(axis, -axis)
        z = .1 * x - .2 * y + .12 * np.sin(x + y)
        z[9, 9] += 2.
        vertices = np.column_stack((x.ravel(), y.ravel(), z.ravel()))
        a = np.arange(len(vertices)).reshape(x.shape)[:-1, :-1]
        cells = np.stack((a, a + size + 1, a + size + 2, a + 1), axis=-1)
        labels = np.zeros(a.shape, dtype=int)
        labels[20, 20] = 7
        protected = np.zeros(a.shape, dtype=bool)
        protected[30, 30] = True
        tile = shapely.box(0, -640, 640, 0)
        water = WaterBody(shapely.box(400, -470, 450, -400), 0.)
        shore = shore_grade((water,), tile, shapely.Polygon())
        stations = np.linspace(-640., 0., 2 * size + 1)
        edge = (0, 0, 0., stations, np.interp(stations, -axis[::-1], z[::-1, 0]))
        points, triangles, materials = compact_grid(
            vertices, cells, labels, protected, shore, 1000., 1000., [edge],
        )
        self.assertLess(len(triangles), size * size)
        np.testing.assert_array_equal(triangles[materials == 7], terrain_triangles(cells[20, 20][None]))
        for row in (8, 30, 38):
            # Spike, structure and shore grading halo retain their centre.
            self.assertIn(cells[row, row, 2], triangles)
        sample = indexed_surface_elevations((points, triangles))
        np.testing.assert_allclose(sample(vertices[:, :2]), vertices[:, 2], atol=HEIGHT_ERROR_PX)

        sides = np.stack((triangles, np.roll(triangles, -1, axis=1)), axis=-1).reshape(-1, 2)
        unique, counts = np.unique(np.sort(sides, axis=1), axis=0, return_counts=True)
        self.assertEqual(np.count_nonzero(counts == 1), 5 * size)
        self.assertEqual(counts.max(), 2)
        boundary = points[unique[counts == 1], :2]
        np.testing.assert_allclose(shapely.distance(shapely.points(boundary), tile.boundary), 0.)
        p, q, r = points[triangles, :2].transpose(1, 0, 2)
        areas = np.linalg.det(np.stack((q - p, r - p), axis=1)) / 2
        self.assertTrue((areas > 0).all())
        self.assertAlmostEqual(areas.sum(), tile.area)

    def test_horizon_clipping_preserves_face_order_holes_and_heights(self):
        domain = shapely.box(0, 0, 10, 10) - shapely.box(4, 4, 5, 5)
        # Full runs inside and outside, then a partial run containing a
        # hole with no triangle vertex in it, a grazing edge and a crossing.
        xy = np.array([
            [1, 1], [2, 1], [1, 2],
            [-3, 0], [-2, 0], [-3, 1],
            [2, 2], [9, 2], [2, 9],
            [-1, 0], [0, 0], [0, 1],
            [9, 1], [11, 1], [9, 3],
        ], dtype=float)
        vertices = np.c_[xy, xy @ [2, -3] + 7]
        faces = np.repeat(np.arange(15).reshape(-1, 3), [64, 64, 1, 1, 1], axis=0)
        points, triangles = beyond_region(vertices, faces, domain)
        np.testing.assert_array_equal(triangles[:64], faces[64:128])
        np.testing.assert_allclose(points[:, 2], points[:, :2] @ [2, -3] + 7)
        clipped = shapely.polygons(points[triangles[64:], :2])
        expected = shapely.polygons(xy[faces[-3:]]) - domain
        self.assertTrue(shapely.union_all(clipped).equals(shapely.union_all(expected)))
        self.assertAlmostEqual(shapely.area(clipped).sum(), 2.0)

    def test_refinement_checks_the_whole_padded_frame_and_near_plane(self):
        view = TerrainProjection(np.zeros(3), np.eye(3), 1.)
        # Edges on the padded frame count. A face spanning the frame can
        # have every corner outside. A single near-plane corner vetoes it.
        xyz = np.array([
            [-800., 0., 1.], [-801., -1., 1.], [-801., 1., 1.],
            [801., 0., 1.], [0., 451., 1.], [0., -451., 1.],
            [-802., 0., 1.], [0., 0., .05], [0., 450., 1.],
        ])
        faces = np.array([[0, 1, 2], [1, 3, 4], [1, 2, 6], [0, 3, 7], [0, 5, 8]])
        eligible = np.array([True, True, True, True, False])
        probes = []

        def movable(points):
            probes.append(points)
            return np.ones(len(points), dtype=bool)

        labels = np.zeros(len(faces), dtype=int)
        refine_regional_triangles(
            xyz, faces, labels, eligible, lambda xy: np.ones(len(xy)), view,
            movable=movable,
        )
        # Only the first two faces qualify. They share one vertex.
        self.assertEqual(len(probes), 1)
        np.testing.assert_array_equal(probes[0], xyz[:5, :2])
        refine_regional_triangles(
            xyz, faces[2:], labels[2:], eligible[2:], lambda xy: np.ones(len(xy)), view,
            movable=movable,
        )
        self.assertEqual(len(probes), 1)

    def test_rock_face_field_matches_between_geographic_windows(self):
        points = np.random.default_rng(2699).uniform(-60, 60, (768, 2))
        origin = np.array([179.9998, 59.1])
        geographic = origin + points / metres_at(origin[1])
        absolute_height = 800.0 + points[:, 0] * 0.92 + points[:, 1] * 0.15

        def cover(lat, lon):
            east = local_metric(lon, lat, origin, metres_at(origin[1]))[:, 0]
            return np.column_stack((np.clip(east / 85 + 0.75, 0, 1), np.zeros(len(lat))))

        fields = []
        for lon, lat, datum, reach in ((179.9996, 59.1, 0., 100.), (-179.9994, 59.1002, 14., 150.)):
            source = SimpleNamespace(lon=lon, lat=lat, metres=metres_at(lat), datum=datum)
            xy = local_metric(*geographic.T, [lon, lat], source.metres)
            face = rock_face_exposure(source, (-reach, -reach, reach, reach), SimpleNamespace(sample=cover))
            fields.append(rock_face_recess(source, xy, absolute_height - datum, face))
        np.testing.assert_allclose(fields[0], fields[1], atol=1e-8, rtol=0)
        self.assertLess(fields[0].min(), -0.55)
        self.assertGreaterEqual(fields[0].min(), -MAX_ROCK_RECESS_M)
        self.assertEqual(fields[0].max(), 0)
        np.testing.assert_array_equal(fields[0][points[:, 0] < -45], 0)
        coverage = np.linspace(0.0, 1.0, len(xy))
        order = np.argsort(xy[:, 0])
        source.terrain_detail = SimpleNamespace(coverage=lambda *_: coverage)
        source.raster_coverage = lambda query: np.interp(query[:, 0], xy[order, 0], coverage[order])
        np.testing.assert_allclose(
            rock_face_recess(source, xy, absolute_height - datum, face),
            (1.0 - coverage) * fields[1],
        )

    def test_refinement_keeps_obstacles_between_sparse_rock_samples(self):
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: np.zeros_like(lat))
        bounds = np.array([[500., 100.], [700., -100.]])
        building = shapely.box(650, -5, 660, 5)
        probes = np.array([[550., 0.], [655., 0.]])

        def recess(source, points, elevation, exposure):
            return np.where(points[:, 0] == 550, -1., 0.)

        def refine(vertices, faces, labels, eligible, height, view, *, movable):
            np.testing.assert_array_equal(movable(probes), [True, False])
            return vertices, faces, labels

        with (
            patch("outshine.world.regional.tile_rect", return_value=bounds),
            patch("outshine.world.regional.regional_tile_grid", return_value=(16, ())),
            patch("outshine.world.regional.rock_face_exposure", return_value=object()),
            patch("outshine.world.regional.rock_face_recess", recess),
            patch("outshine.world.regional.repaired_footprints", return_value=[building]),
            patch("outshine.world.regional.refine_regional_triangles", side_effect=refine) as refine_tile,
        ):
            tile_surface(
                source, {"tile": (14, 0, 0)}, dem, 100, 20, {}, (), (), water_plan=(),
                natural_terrain_relief=True, natural_substrate=object(), terrain_projection=object(),
            )
        refine_tile.assert_called_once()

    def test_rock_faces_refine_across_regional_tiles_without_opening_contacts(self):
        source = SimpleNamespace(lat=44., lon=11., datum=0., metres=metres_at(44.))

        def height(lat, lon):
            points = local_metric(lon, lat, [source.lon, source.lat], source.metres)
            return 190.0 + 0.84 * points[:, 0] + 0.12 * points[:, 1]

        dem = SimpleNamespace(sample=height)
        exposed = SimpleNamespace(sample=lambda lat, lon: np.column_stack((
            np.ones(len(lat)), np.zeros(len(lat)),
        )))
        bounds = (
            np.array([[180., 95.], [356., -95.]]),
            np.array([[356., 95.], [548., -95.]]),
        )
        road = {"transportation": {"extent": 1000, "features": [{
            "geometry": {"type": "LineString", "coordinates": [(500, 0), (500, 1000)]},
            "properties": {"class": "tertiary"},
        }]}}
        samples = []
        for index, corners in enumerate(bounds):
            with (
                patch("outshine.world.regional.tile_rect", return_value=corners),
                patch("outshine.world.regional.regional_tile_grid", return_value=(32 * (index + 1), ())),
            ):
                samples.append([
                    tile_surface(
                        source, {"tile": (14, index, 0)}, dem, 300, 24, road, (), (),
                        water_plan=(), natural_terrain_relief=True, natural_substrate=substrate,
                    )[0]
                    for substrate in (None, exposed)
                ])

        def sample(products, material, xy):
            return np.maximum.reduce([
                indexed_surface_elevations((vertices, cells))(xy)
                for role, vertices, cells in products if role == material
            ])

        y = np.linspace(-70, 70, 113)
        edge = np.column_stack((np.full(len(y), 356.0), y))
        seam = [sample(tile[1], "regional soil", edge) for tile in samples]
        self.assertTrue(np.isfinite(seam).all())
        np.testing.assert_allclose(*seam, atol=3e-5, rtol=0)
        for index, (before, after) in enumerate(samples):
            x0, x1 = bounds[index][:, 0]
            yy, xx = np.meshgrid(y, np.linspace(x0 + 28, x1 - 28, 80))
            xyz = np.column_stack((xx.ravel(), yy.ravel()))
            a, b = (sample(parts, "regional soil", xyz) for parts in (before, after))
            np.testing.assert_array_equal(np.isfinite(a), np.isfinite(b))
            covered = np.isfinite(a)
            self.assertGreater(np.count_nonzero(b[covered] < a[covered] - 0.30), 60)
            on_road = np.column_stack((np.full(len(y), (x0 + x1) / 2), y))
            route = [sample(parts, "road", on_road) for parts in (before, after)]
            self.assertTrue(np.isfinite(route).all())
            np.testing.assert_allclose(*route, atol=1e-9, rtol=0)

    def test_coastal_granite_joints_follow_world_coordinates(self):
        origin = np.array([146.3, -39.0])
        metres = metres_at(origin[1])
        xy = np.random.default_rng(2699).uniform(-40, 40, (512, 2))
        absolute_z = 12.0 + xy[:, 0] * 0.18
        geographic = origin + xy / metres
        fields = []
        for offset, datum in (([0, 0], 6.0), ([19.3, -7.2], 8.9)):
            lon, lat = origin + offset / metres
            source = SimpleNamespace(lon=lon, lat=lat, metres=metres_at(lat), datum=datum)
            relative = (geographic - [lon, lat]) * source.metres
            fields.append(granite_displacement(
                np.column_stack((relative, absolute_z - datum)), source,
                DetailFrame.from_source(source), 2699,
            ))
        np.testing.assert_allclose(fields[0], fields[1], atol=1e-8, rtol=0)
        self.assertGreater(np.ptp(fields[0]), 0.8)
        self.assertLessEqual(abs(fields[0]).max(), 2.45)

    def test_regional_granite_refines_dry_ground_and_preserves_fitted_contacts(self):
        source = SimpleNamespace(lat=-39., lon=146.3, datum=5., metres=metres_at(-39.))

        def height(xy):
            return 0.17 * (64. - xy[:, 0]) + 0.023 * xy[:, 1] + 2.4

        dem = SimpleNamespace(sample=lambda lat, lon: source.datum + height(
            (np.column_stack((lon, lat)) - [source.lon, source.lat]) * source.metres,
        ))
        water = WaterBody(shapely.box(64, -72, 100, 70), 0., water_class="ocean")
        sand = shapely.box(28, -9, 57, -1)
        rocky = SimpleNamespace(footprint=shapely.box(-19, -25, 85, 51))
        relief = coastal_granite_relief(source, rocky, (sand,), (water,), 2699)
        self.assertIsNotNone(relief)
        radius = 26.0
        axis = np.linspace(-radius, radius, 19)
        seam = TerrainSeam(lattice(axis, axis, height)[0], radius, ())
        data = {"transportation": {"extent": 1000, "features": [{
            "geometry": {"type": "LineString", "coordinates": [(750, 0), (750, 1000)]},
            "properties": {"class": "tertiary"},
        }]}}
        bounds = np.array([[-14., 46.], [66., -22.]])
        with patch("outshine.world.regional.tile_rect", return_value=bounds):
            products = [
                tile_surface(
                    source, {"tile": (14, 0, 0)}, dem, 315, radius, data, (), (),
                    seam, water_plan=(water,), coastal_granite=field,
                )[0]
                for field in (None, relief)
            ]

        def sample(material, xy):
            return [
                np.maximum.reduce([
                    indexed_surface_elevations((verts, faces))(xy)
                    for name, verts, faces in batch if name == material
                ])
                for batch in products
            ]

        start, end = np.meshgrid(np.linspace(28, 62, 74), np.linspace(28, 43, 31))
        land = np.column_stack((start.ravel(), end.ravel()))
        base, refined = sample("regional soil", land)
        np.testing.assert_array_equal(np.isfinite(base), np.isfinite(refined))
        self.assertGreater(np.count_nonzero(refined < base - 0.22), 60)
        self.assertFalse(np.any(refined > base + 2e-6))
        self.assertGreater(refined[np.isfinite(refined)].min(), 0.0)

        for constant_x, material, stations in (
            (radius, "regional soil", np.linspace(-19, 24, 97)),
            (64., "regional soil", np.linspace(-20, 45, 103)),
            (63.7, "regional soil", np.linspace(-20, 45, 103)),
            (46., "road", np.linspace(-19, 45, 91)),
            (64.5, "regional water", np.linspace(-20, 45, 103)),
            (38., "regional soil", np.linspace(-8.8, -1.2, 27)),
        ):
            xy = np.column_stack((np.full(len(stations), constant_x), stations))
            base, refined = sample(material, xy)
            np.testing.assert_allclose(base, refined, rtol=0, atol=2e-6)
            self.assertTrue(np.isfinite(base).all())

    def test_projected_edge_spans_clip_at_image_and_near_plane(self):
        view = TerrainProjection(np.zeros(3), np.eye(3), 320)
        edges = np.array([
            [[0, 0, 10], [1, 0, 10]],
            [[-100, 0, 10], [100, 0, 10]],
            [[-1, 0, -1], [1, 0, 1]],
            [[0, 14, 10], [1, 15, 10]],
            [[0, 0, -2], [1, 0, -1]],
            [[0, 0, -1], [1, 0, 1]],
        ])
        np.testing.assert_allclose(view.edge_spans(edges), (32, 1280, 0, 0, 0, 320))

    def test_draw_subdivision_preserves_fitted_planes_and_vertex_fields(self):
        vertices, quads = lattice(np.arange(-3., 4.), np.arange(8., 13.), lambda xy: 0.09 * xy[:, 0])
        blend = 0.2 + 0.06 * vertices[:, :2]
        normals = np.column_stack((0.03 * vertices[:, :2], np.ones(len(vertices))))
        draw = SurfaceDraw("forest floor", vertices, quads, blend, (0., 0.), normals)
        view = TerrainProjection.from_view(np.array([0., 0., 1.3]), np.array([0., 1., 0.]), 480)
        refined = subdivide_ground_draw(draw, view)
        self.assertGreater(len(refined.vertices), len(draw.vertices))
        np.testing.assert_array_equal(refined.vertices[:len(vertices)], vertices)
        np.testing.assert_allclose(refined.vertices[:, 2], 0.09 * refined.vertices[:, 0], atol=1e-14)
        np.testing.assert_allclose(refined.blend, 0.2 + 0.06 * refined.vertices[:, :2], atol=1e-14)
        np.testing.assert_allclose(refined.normals[:, :2], 0.03 * refined.vertices[:, :2], atol=1e-14)
        np.testing.assert_array_equal(refined.normals[:, 2], 1.)

        def boundary(faces):
            edges, counts = np.unique(
                np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1),
                return_counts=True, axis=0,
            )
            return edges[counts == 1]

        np.testing.assert_array_equal(boundary(refined.faces), boundary(terrain_triangles(quads)))
        corners = refined.vertices[refined.faces, :2]
        interior = ((abs(corners[..., 0]) < 3) & (corners[..., 1] > 8) & (corners[..., 1] < 12)).all(axis=1)
        edges = refined.faces[interior][:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
        self.assertGreater(len(edges), 0)
        self.assertLessEqual(view.edge_spans(refined.vertices[edges]).max(), EDGE_TARGET_PX)

    def test_pinned_projection_keeps_regional_height_mesh_identical_during_replay(self):
        pin = {
            "eye_m": [0.0, 0.0, 80.0], "heading_deg": 0.0,
            "pitch_deg": -12.0, "vertical_fov_deg": 20.0,
        }
        config = {"vertical_fov_deg": 20.0}
        moved = {
            "regional_terrain_camera": pin, "heading_deg": 4.0,
            "pitch_deg": -8.0, "vertical_fov_deg": 23.0,
        }
        start = Projection.from_camera(pin, config).terrain_projection(pin, np.array(pin["eye_m"]))
        end = Projection.from_camera(moved, config).terrain_projection(moved, np.array([9, 2, 81]))
        np.testing.assert_array_equal(end.eye, start.eye)
        np.testing.assert_array_equal(end.basis, start.basis)
        self.assertEqual(end.focal, start.focal)
        vertices, quads = lattice(
            [-20, 0, 20], [310, 330, 350], lambda xy: np.zeros(len(xy)),
        )
        faces = terrain_triangles(quads)
        labels = np.zeros(len(faces), dtype=int)
        meshes = [
            refine_regional_triangles(
                vertices, faces, labels, np.ones(len(faces), dtype=bool),
                lambda xy: 3.5 * np.sin(np.pi * xy[:, 0] / 20), projection,
            ) for projection in (start, end)
        ]
        self.assertGreater(len(meshes[0][0]), len(vertices))
        for before, after in zip(*meshes, strict=True):
            np.testing.assert_array_equal(before, after)

    def test_subdivision_uses_projected_size_and_keeps_the_outer_edge_conforming(self):
        east = np.arange(-70.0, 71.0, 10.0)
        north = np.arange(260.0, 431.0, 10.0)
        vertices, quads = lattice(east, north, lambda xy: np.zeros(len(xy)))
        triangles = terrain_triangles(quads)
        boundary = (
            (np.abs(vertices[:, 0]) == 70.0)
            | np.isin(vertices[:, 1], north[[0, -1]])
        )
        eligible = ~boundary[triangles].any(axis=1)
        far_view = TerrainProjection.from_view(np.array([0, -1600, 80]), direction(0, -5), 2000)
        actual = refine_regional_triangles(
            vertices, triangles, np.zeros(len(triangles), dtype=int), eligible,
            lambda xy: np.zeros(len(xy)), far_view,
        )
        np.testing.assert_array_equal(actual[1], triangles)
        view = TerrainProjection.from_view(np.array([0, 0, 80]), direction(0, -12), 2000)
        refined, cells, _ = refine_regional_triangles(
            vertices, triangles, np.zeros(len(triangles), dtype=int), eligible,
            lambda xy: np.zeros(len(xy)), view,
        )
        self.assertGreater(len(cells), 2 * len(triangles))
        np.testing.assert_allclose(minimum_angle(refined[cells]), np.pi / 4)
        outer = np.pad(boundary, (0, len(refined) - len(vertices)))
        np.testing.assert_array_equal(cells[outer[cells].any(axis=1)], triangles[~eligible])
        added = refined[len(vertices):]
        self.assertTrue(((added[:, 0] > -70) & (added[:, 0] < 70)).all())

    def test_projected_height_error_recovers_relief_within_small_triangles(self):
        def target(xy):
            return 3.5 * np.sin(np.pi * xy[:, 0] / 20) * np.sin(np.pi * (xy[:, 1] - 310) / 20)

        vertices, quads = lattice([-20, 0, 20], [310, 330, 350], target)
        faces = terrain_triangles(quads)
        labels = np.zeros(len(faces), dtype=int)
        view = TerrainProjection.from_view(np.array([0, 0, 80]), direction(0, -13), 320)
        refined, _, _ = refine_regional_triangles(
            vertices, faces, labels, np.ones(len(faces), dtype=bool), target, view,
        )
        self.assertGreater(len(refined), len(vertices))
        self.assertGreater(np.abs(refined[:, 2]).max(), 3)

    def test_height_correction_starts_smoothly_at_the_split_threshold(self):
        vertices, quads = lattice([-4, 4], [100, 108], lambda xy: np.zeros(len(xy)))
        faces = terrain_triangles(quads)
        labels = np.zeros(len(faces), dtype=int)
        focal_at_threshold = 100.0
        eye = np.array([0, 0, 3])
        look = direction(0, 0)
        samples = []
        for factor in (0.999, 1.001):
            view = TerrainProjection.from_view(eye, look, focal_at_threshold * factor)
            refined, _, _ = refine_regional_triangles(
                vertices, faces, labels, np.ones(len(faces), dtype=bool),
                lambda xy: np.full(len(xy), 0.78), view,
            )
            samples.append(refined)
        self.assertEqual(len(samples[0]), len(vertices))
        self.assertEqual(len(samples[1]), len(vertices) + 1)
        self.assertGreater(samples[1][-1, 2], 0)
        self.assertLess(samples[1][-1, 2], 0.0001)

    def test_channel_across_shorter_edges_is_resolved_with_compact_triangles(self):
        def channel(xy):
            east, north = xy.T
            return -1.25 * np.exp(-((north - 290) / 3.5) ** 2) * np.sin(np.pi * east / 10) ** 2

        vertices, quads = lattice(np.arange(-20, 21, 10), np.arange(270, 311, 10), channel)
        faces = terrain_triangles(quads)
        view = TerrainProjection.from_view(np.array([0, 0, 20]), direction(0, -4), 480)
        probes = []

        def sample(xy):
            probes.append(xy.copy())
            return channel(xy)

        refined, cells, _ = refine_regional_triangles(
            vertices, faces, np.zeros(len(faces), dtype=int), np.ones(len(faces), dtype=bool),
            sample, view,
        )
        points = np.column_stack((np.arange(-15, 16, 10), np.full(4, 290.0)))
        height = indexed_surface_elevations((refined, cells))
        np.testing.assert_allclose(height(points), channel(points), atol=1e-8)
        # The short edges across the channel become longest edges after
        # bisection. Their physical heights were already sampled in look-ahead.
        for point in points:
            self.assertEqual(np.all(np.concatenate(probes) == point, axis=1).sum(), 1)
        # The first split opens the way for the channel without moving a
        # midpoint that is still within the direct error tolerance.
        np.testing.assert_allclose(height(np.array([[5., 285.]])), 0.0, atol=1e-8)
        self.assertGreaterEqual(minimum_angle(refined[cells]).min(), np.deg2rad(30))

    def test_tile_refinement_retains_water_banks_and_road_contacts(self):
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.full(2, 111132.0))
        dem = SimpleNamespace(sample=lambda lat, lon: 18 + 1.8 * np.sin(lon * 9000))
        water = WaterBody(shapely.box(74, 198, 103, 302), 0)
        road = {
            "extent": 100,
            "features": [{
                "geometry": {"type": "LineString", "coordinates": [(50, 0), (50, 100)]},
                "properties": {"class": "tertiary"},
            }],
        }
        eye = np.array([40., 0., 30.])
        focal = 24_000
        view = TerrainProjection.from_view(eye, direction(0, -4), focal)
        rows = []
        with patch(
            "outshine.world.regional.tile_rect",
            return_value=np.array([[0., 300.], [100., 200.]]),
        ):
            for projection in (None, view):
                products, _ = tile_surface(
                    source, {"tile": (14, 0, 0)}, dem, focal, 20,
                    {"transportation": road}, (), (), water_plan=(water,),
                    natural_terrain_relief=True, terrain_projection=projection,
                )
                rows.append(products)
        ground = [
            sum(len(indices) for name, _, indices in row if name == "regional soil")
            for row in rows
        ]
        self.assertGreater(ground[1], ground[0])
        points = np.column_stack((
            np.repeat([50., 73.8, 90.], 15), np.tile(np.linspace(204, 296, 15), 3),
        ))
        heights = [np.maximum.reduce([
            indexed_surface_elevations((vertices, faces))(points)
            for name, vertices, faces in row if name in ("road", "regional soil", "regional water")
        ]) for row in rows]
        self.assertTrue(np.isfinite(heights).all())
        np.testing.assert_allclose(*heights, atol=2e-6)

    def test_cutout_and_finer_edges_share_one_height_query(self):
        x = np.array([0., 1., 1.25, 2.])
        y = np.array([2., 1., 0.75, 0.5, 0.])
        xy = np.stack(np.meshgrid(x, y), axis=-1)
        fine = np.linspace(0., 2., 5)
        coarse = fine[::2]
        edges = [(0, 0, 0., coarse), (1, 1, 0., fine), (2, 0, 2., fine), (3, 1, 2., coarse)]
        queries = []

        def sample(points):
            queries.append(len(points))
            return points[:, 0] ** 2 + 3 * points[:, 1] ** 2

        z, extra = _grid_heights(xy, 2, edges, sample)
        self.assertEqual(queries, [2 * 3 + 2 * 3 + 2 * 5])
        expected = x**2 + 3 * y[:, None]**2
        expected[:, 0] = 3 * np.interp(y, coarse, coarse**2)
        expected[:, -1] = 4 + 3 * np.interp(y, fine, fine**2)
        expected[0] = 12 + np.interp(x, coarse, coarse**2)
        expected[-1] = np.interp(x, fine, fine**2)
        np.testing.assert_array_equal(z, expected)
        self.assertEqual([edge[0] for edge in extra], [1, 2])
        np.testing.assert_array_equal(extra[0][-1], fine**2)
        np.testing.assert_array_equal(extra[1][-1], 4 + 3 * fine**2)

    def test_visual_grid_levels_share_the_height_profile_across_a_tile_edge(self):
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.ones(2))
        dem = SimpleNamespace(sample=lambda lat, lon: 90 + 9 * np.sin(lat / 12 + lon / 60))

        def tile_bounds(source, tile):
            _, x, y = tile
            return np.array([[1000.0 * x, 900.0 - 1000.0 * y],
                             [1000.0 * (x + 1), -100.0 - 1000.0 * y]])

        meshes = []
        with patch("outshine.world.regional.tile_rect", side_effect=tile_bounds):
            for x in (0, 1):
                products, _ = tile_surface(
                    source, {"tile": (14, x, 0)}, dem, 128, 250, {}, (), (), water_plan=(),
                )
                meshes.append(next((v, f) for name, v, f in products if name == "regional soil"))
        self.assertGreater(len(meshes[0][1]), 2 * len(meshes[1][1]))
        stations = np.linspace(-100, 900, 129)
        for vertices, faces in meshes:
            used = vertices[np.unique(faces)]
            self.assertTrue(np.isin(stations, used[used[:, 0] == 1000., 1]).all())
        coarse_vertices, coarse_faces = meshes[1]
        coarse_triangles = coarse_vertices[coarse_faces]
        border = (coarse_triangles[:, :, 0] == 1000.).sum(axis=1) == 2
        self.assertGreaterEqual(minimum_angle(coarse_triangles[border]).min(), np.deg2rad(30))
        probes = np.column_stack((np.full(2001, 1000.), np.linspace(-100, 900, 2001)))
        heights = [indexed_surface_elevations(mesh)(probes) for mesh in meshes]
        self.assertTrue(np.isfinite(heights).all())
        np.testing.assert_allclose(*heights, atol=1e-9, rtol=0)

    def test_regional_water_and_banks_survive_a_longitude_wrap(self):
        def surfaces(longitude, column):
            source = SimpleNamespace(
                lat=0., lon=longitude, datum=0., metres=np.full(2, 111132.),
            )
            dem = SimpleNamespace(sample=lambda lat, lon: 5 + 1.5 * np.sin(lat * 6600))
            water = WaterBody(shapely.box(169, -5, 200, 82), 1.)
            road = {
                "extent": 100,
                "features": [{
                    "geometry": {"type": "LineString", "coordinates": [(55, 0), (55, 100)]},
                    "properties": {"class": "tertiary"},
                }],
            }
            rows, _ = tile_surface(
                source, {"tile": (19, column, 2**18 - 1)}, dem, 300, 20,
                {"transportation": road}, (), (), water_plan=(water,),
                woodland_prior=shapely.box(115, 10, 144, 70), procedural_open=True,
            )
            return [(name, vertices[faces]) for name, vertices, faces in rows if len(faces)]

        reference = surfaces(-0.001, 2**18)
        wrapped = surfaces(179.999, 0)
        self.assertEqual(
            {name for name, _ in reference},
            {"regional water", "regional soil", "regional wood", "road"},
        )
        for (name, expected), (actual, triangles) in zip(reference, wrapped, strict=True):
            self.assertEqual(name, actual)
            np.testing.assert_allclose(triangles, expected, rtol=0, atol=1e-7)

    def test_tile_water_keeps_neighbouring_shores_and_plan_order(self):
        tile = shapely.box(0, 0, 100, 100)
        bodies = [
            WaterBody(shapely.box(114, 5, 120, 8), 1.),
            WaterBody(shapely.box(-200, 10, -110, 15), 3.),
            WaterBody(shapely.box(-10, -5, 12, 4), 2.),
        ]
        index = shapely.STRtree([body.footprint for body in bodies])
        selected = _tile_water(bodies, index, tile)
        self.assertEqual(selected, (bodies[0], bodies[2]))
        expected = shore_grade(bodies, tile, shapely.Polygon())
        actual = shore_grade(selected, tile, shapely.Polygon())
        self.assertEqual(actual.bodies, expected.bodies)
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            self.assertEqual(actual.breaks(shapely.Polygon(), shapely.Polygon()), [])
        np.testing.assert_array_equal(shapely.to_wkb(actual.contacts), shapely.to_wkb(expected.contacts))

    def test_isolated_basins_keep_contact_order_alongside_overlays_and_tile_edges(self):
        tile = shapely.box(0, 0, 100, 100)
        boundary = tile.buffer(SHORE_QUERY_M, quad_segs=2)
        isolated = [shapely.box(i, 1, i + .1234567, 2) for i in range(40)]
        complex_banks = [
            shapely.box(2, 10, 7, 16), shapely.box(5, 12, 9, 20),
            shapely.box(9, 12, 10, 20), shapely.box(10.000001, 12, 12, 20),
            shapely.box(11, 30, 20, 50).difference(shapely.box(12, 31, 16, 33)),
            shapely.box(-20, 5, 5, 7), shapely.box(-20, 8, -SHORE_QUERY_M, 9),
            shapely.box(21, 31, 21.000001, 36),
        ]
        shapes = isolated[:20] + complex_banks + isolated[20:]
        bodies = [WaterBody(shape, float(i)) for i, shape in enumerate(shapes)]
        clipped = shapely.intersection(shapes, boundary, grid_size=1e-6)
        clipped[shapely.get_dimensions(clipped) < 2] = shapely.Polygon()
        wet = shapely.union_all(clipped, grid_size=1e-6)
        coast = wet.boundary.difference(boundary.boundary, grid_size=1e-6)
        reference = shapely.intersection(shapely.boundary(clipped), coast, grid_size=1e-6)
        active = np.flatnonzero(shapely.length(reference) > 0)
        with patch.object(shapely, "union_all", wraps=shapely.union_all) as dissolve:
            actual = shore_grade(bodies, tile, shapely.Polygon())
        self.assertLessEqual(len(dissolve.call_args.args[0]), len(complex_banks))
        self.assertEqual(actual.bodies, tuple(bodies[i] for i in active))
        np.testing.assert_array_equal(shapely.to_wkb(actual.contacts), shapely.to_wkb(reference[active]))

    def test_disjoint_basins_need_no_overlay_and_stacked_basins_retry_together(self):
        tile = shapely.box(0, 0, 100, 100)
        bodies = [WaterBody(shapely.box(i, 2, i + .25, 3), 1.) for i in range(40)]
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            actual = shore_grade(bodies, tile, shapely.Polygon())
        self.assertEqual(actual.bodies, tuple(bodies))
        stacked = shore_grade([bodies[0]] * 40, tile, shapely.Polygon())
        self.assertEqual(stacked.contacts, (actual.contacts[0],) * 40)

    def test_uncut_water_keeps_the_same_rings_and_triangulation_order(self):
        axis = np.arange(25.)
        vertices, quads = lattice(axis, axis, np.zeros(25**2))
        x, y = vertices[quads[:, 0], :2].T
        for name, wet in (
            ("basin", x >= 0),
            ("islands", ~(((x == 5) | (x == 15)) & (y == 7))),
            ("separate basins", x != 10),
            ("point contact", (x < 12) == (y < 12)),
            ("thin channels", (x % 2) == 0),
            ("small pond", (x < 3) & (y < 3)),
        ):
            with self.subTest(name=name):
                triangles = terrain_triangles(quads[wet]).astype(np.int32)
                if name == "basin":
                    # Begin with a corner triangle exposing two consecutive edges.
                    triangles[[0, 46]] = triangles[[46, 0]]
                expected = shapely.coverage_union_all(shapely.polygons(vertices[triangles, :2]))
                actual = _wet_patch(vertices, triangles)
                self.assertTrue(shapely.equals_exact(actual, expected, tolerance=0))

    def test_regional_water_reuses_terrain_edges_and_keeps_each_basin_level(self):
        source = SimpleNamespace(lat=48., lon=16., datum=150., metres=np.array([74000., 111200.]))
        dem = SimpleNamespace(sample=lambda lat, lon: np.full(len(lat), 156.0))
        bounds = np.array([[300., 100.], [400., 0.]])
        shore = 337.123456
        basins = (
            WaterBody(shapely.box(shore, 17., 385., 47.), 3.0),
            WaterBody(shapely.box(shore, 47., 385., 83.), 4.0),
        )
        with patch("outshine.world.regional.tile_rect", return_value=bounds):
            products, _ = tile_surface(
                source, {"tile": (14, 10, 10)}, dem, 250, 250, {}, (), (), water_plan=basins,
            )

        def coast_edges(vertices, faces):
            segments = vertices[faces[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
            along = (segments[:, :, 0] == shore).all(axis=1)
            return segments[along]

        dry = np.concatenate([
            coast_edges(vertices, faces) for name, vertices, faces in products
            if name == "regional soil"
        ])
        for body in basins:
            lo, hi = body.footprint.bounds[1::2]
            water = []
            panels = []
            for name, vertices, faces in products:
                if name == "regional water" and ((vertices[:, 1] >= lo) & (vertices[:, 1] <= hi)).all():
                    np.testing.assert_array_equal(vertices[:, 2], body.heights(source, vertices[:, :2]))
                    water.append(coast_edges(vertices, faces))
                    panels.append(shapely.polygons(vertices[faces, :2]))
            panels = np.concatenate(panels)
            self.assertTrue(shapely.coverage_is_valid(panels))
            self.assertAlmostEqual(shapely.area(panels).sum(), body.footprint.area, places=6)
            wet = np.concatenate(water)
            interior = (wet[:, :, 1] > lo + 1.) & (wet[:, :, 1] < hi - 1.)
            wet = wet[interior.all(axis=1)]
            self.assertGreater(len(wet), 10)
            span = (dry[:, :, 1] > lo + 1.) & (dry[:, :, 1] < hi - 1.)
            np.testing.assert_array_equal(
                np.unique(dry[span.all(axis=1)].reshape(-1, 3), axis=0),
                np.unique(wet.reshape(-1, 3), axis=0),
            )

    def test_regional_bank_stays_joined_to_paving_beyond_local_protection(self):
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.full(2, 111_000.0))
        dem = SimpleNamespace(sample=lambda lat, lon: np.full(len(lat), 3.0))
        vertices, _ = lattice([-250, 0, 250], [-250, 0, 250], np.full(9, 3.0))
        seam = TerrainSeam(vertices, 250, ())
        water = WaterBody(shapely.box(-30, 230, 0, 280), 0.0)
        sidewalk = {
            "extent": 100,
            "features": [{
                "geometry": {"type": "LineString", "coordinates": [(65, 10), (65, 100)]},
                "properties": {
                    "class": "path", "subclass": "footway", "surface": "asphalt", "width": "1.8",
                },
            }],
        }
        local_shore = shore_grade(
            (water,), shapely.box(-250, -250, 250, 250), shapely.box(5.1, 235, 6.9, 250)
        )
        with patch(
            "outshine.world.regional.tile_rect",
            return_value=np.array([[-20., 270.], [20., 240.]]),
        ):
            products, _ = tile_surface(
                source, {"tile": (14, 10, 10)}, dem, 250, 250,
                {"transportation": sidewalk}, (), (), seam,
                water_plan=(water,), local_shore=local_shore,
            )

        def height(material, points):
            return np.maximum.reduce([
                indexed_surface_elevations((vertices, faces))(points)
                for name, vertices, faces in products if name == material
            ])

        stations = np.linspace(251, 262, 67)
        for edge in (5.1, 6.9):
            points = np.column_stack((np.full(len(stations), edge), stations))
            land, paved = height("regional soil", points), height("sidewalk", points)
            self.assertTrue(np.isfinite(land).all() and np.isfinite(paved).all())
            np.testing.assert_allclose(land, paved, rtol=0, atol=2e-6)
        self.assertLess(height("regional soil", [[2., 257.]])[0], 2.9)

    def test_retained_walk_and_wall_share_the_local_crest_and_ease_into_regional_heights(self):
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.full(2, 111_000.0))
        dem = SimpleNamespace(sample=lambda lat, lon: np.full(len(lat), 3.0))
        vertices, _ = lattice([-250, 0, 250], [-250, 0, 250], np.full(9, 4.0))
        seam = TerrainSeam(vertices, 250, ())
        water = WaterBody(shapely.box(-30, 230, 0, 290), 0.0, water_class="pond")
        sidewalk = {
            "extent": 100,
            "features": [{
                "geometry": {"type": "LineString", "coordinates": [(55, 0), (55, 100)]},
                "properties": {
                    "class": "path", "subclass": "footway", "surface": "asphalt", "width": "1.8",
                },
            }],
        }
        local = shapely.box(-250, -250, 250, 250)
        paving = shapely.box(1.1, 235, 2.9, 250)
        shore = shore_grade((water,), local, paving)
        walls = paved_revetments(shore, source, (), paving, seam.height)
        shore = replace(shore, revetments=walls)
        with patch(
            "outshine.world.regional.tile_rect",
            return_value=np.array([[-20., 270.], [20., 240.]]),
        ):
            products, _ = tile_surface(
                source, {"tile": (14, 10, 10)}, dem, 250, 250,
                {"transportation": sidewalk}, (), (), seam,
                water_plan=(water,), local_shore=shore,
            )

        def points(material):
            return np.concatenate([
                v[np.unique(f)] for name, v, f in products if name == material
            ])

        wall = points("retaining wall")
        np.testing.assert_allclose(wall[:, 0], 0)
        self.assertAlmostEqual(wall[:, 1].min(), 250)
        self.assertAlmostEqual(wall[:, 1].max(), 270)
        self.assertLessEqual(points("bridge metal")[:, 0].max(), 0)
        rim = points("regional soil")
        rim = np.unique(rim[rim[:, 0] == 0], axis=0)
        self.assertGreater(len(rim), 10)
        level = water.heights(source, rim[:, :2])
        for (_, y, z), stage in zip(rim, level, strict=True):
            column = wall[wall[:, 1] == y, 2]
            self.assertAlmostEqual(column.max(), z)
            self.assertAlmostEqual(column.min(), stage - 0.005)
        for x, vertices in ((0, rim), (1.1, points("sidewalk")), (2.9, points("sidewalk"))):
            section = np.unique(vertices[np.isclose(vertices[:, 0], x), 1:], axis=0)
            y, z = section.T
            self.assertAlmostEqual(y[0], 250)
            self.assertAlmostEqual(z[0], 4)
            self.assertAlmostEqual(z[-1], 3, delta=0.01)
            self.assertTrue((abs(np.diff(z)) <= 0.12 * np.diff(y) + 1e-6).all())

        # An adjacent tile can start inside the blend without touching the local box.
        with patch(
            "outshine.world.regional.tile_rect",
            return_value=np.array([[-20., 270.], [20., 255.]]),
        ):
            products, _ = tile_surface(
                source, {"tile": (14, 10, 10)}, dem, 250, 250,
                {"transportation": sidewalk}, (), (), seam,
                water_plan=(water,), local_shore=shore,
            )
        adjacent = points("retaining wall")
        crest = adjacent[adjacent[:, 1] == 255, 2].max()
        self.assertAlmostEqual(crest, np.interp(255, rim[:, 1], rim[:, 2]), delta=0.002)

    def test_indexed_wall_fade_respects_gaps_and_opposite_bank(self):
        local = shapely.box(-250, -250, 250, 250)
        water = WaterBody(shapely.box(0, 0, 1, 100), 0., water_class="pond")
        shore = shore_grade((water,), local, shapely.Polygon())
        walls = shapely.MultiLineString([
            [(0, y) for y in range(5, 42)], [(0, y) for y in range(59, 96)],
        ])
        shore = replace(shore, revetments=walls)
        feet = shapely.points([(x, y) for x in (0, 1) for y in np.arange(0, 100, 0.25)])
        for samples in (feet, feet[::-1], feet[:0]):
            reference = shore.revetment_distance(samples)
            actual = shore.revetment_distance(samples, transition_only=True)
            np.testing.assert_array_equal(
                np.minimum(actual, REVETMENT_TRANSITION_M),
                np.minimum(reference, REVETMENT_TRANSITION_M),
            )

    def test_regional_wall_start_cannot_lift_a_natural_local_contact(self):
        local = shapely.box(-250, -250, 250, 250)
        water = WaterBody(shapely.box(-30, 230, 0, 290), 0., water_class="pond")
        shore = shore_grade((water,), local, shapely.Polygon())
        wall = shapely.LineString([(0, 240), (0, 280)])
        regional = replace(shore, revetments=join_revetments(wall, shore, local))
        feet = shapely.points([(0, 250), (0, 251.5), (0, 253)])
        np.testing.assert_allclose(regional.revetment_distance(feet), [3., 1.5, 0.])

    def test_adjacent_tiles_use_an_intermediate_grid_when_two_levels_apart(self):
        def tile_bounds(_source, tile):
            _, x, y = tile
            west, north = 800.0 + 1000.0 * x, 900.0 - 1000.0 * y
            return np.array([[west, north], [west + 1000., north - 1000.]])

        with patch("outshine.world.regional.tile_rect", side_effect=tile_bounds):
            left, left_edges = regional_tile_grid(None, (14, 0, 0), (800., -100., 1800., 900.), 315)
            right, right_edges = regional_tile_grid(None, (14, 1, 0), (1800., -100., 2800., 900.), 315)
        self.assertEqual((left, right), (256, 128))
        np.testing.assert_array_equal(left_edges[2][3], right_edges[0][3])
