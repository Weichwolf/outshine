import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.ground_detail import DETAIL_TINTS, SURFACE_DETAIL, ground_detail
from outshine.materials.leaf_litter import WOODLAND_RELIEF, WOODLAND_RELIEF_SPAN_M
from outshine.sources.tiles import covering_tiles
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.open_trails import TrailObservation
from outshine.terrain.woodland_floor import (
    conifer_floor_relief,
    trail_litter_weights,
    trail_shoulder_relief,
    woodland_floor_relief,
    woodland_relief_prior,
)
from outshine.vegetation.floor_litter import broadleaf_litter, rooted_trail_litter
from outshine.vegetation.open_cover import RegionalOpenCover
from outshine.vegetation.understory import woodland_low_cover


class LeafLitterTest(unittest.TestCase):
    def test_small_trail_leaves_can_rest_on_wood_and_stay_clear_of_reserves(self):
        corners = np.array([[-3, -4], [3, -4], [3, 4], [-3, 4]])
        floor = np.column_stack((corners, np.zeros(len(corners))))
        root = floor.copy()
        root[:, 1] *= 0.055
        root[:, 2] = 0.05
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        axis = shapely.LineString([(0, -4), (0, 4)])
        trail = TrailObservation(axis, shapely.Point(0, 0), 9)
        xy = np.array([[0.2, 0], [0.2, 1.2], [0.2, -1.2]])
        reserve = shapely.box(0, -1.4, 0.4, -1.0)
        source = SimpleNamespace(lon=8, lat=-40, metres=np.array([85600, 111132]))

        def sites(*_, footprint, **_kw):
            keep = shapely.intersects_xy(footprint, *xy.T)
            return [(xy[keep], np.tile([0.40, 0.36, 0], (keep.sum(), 1)))]

        with patch("outshine.vegetation.floor_litter.tile_sites", side_effect=sites):
            batches = rooted_trail_litter(
                source,
                {"unpaved path": (floor, faces)},
                (trail,),
                ((root, faces),),
                np.array([0, 0.0, 1.7]),
                775,
                exclusion=reserve,
            )
            points = np.concatenate([vertices for _, vertices, _ in batches])
        self.assertTrue((points[:, 1] < 0.1).any())
        self.assertTrue((points[:, 1] > 1.1).any())
        self.assertGreaterEqual(points[points[:, 1] < 0.1, 2].min(), 0.05149)
        self.assertLess(points[points[:, 1] > 1.1, 2].max(), 0.015)
        self.assertGreater(points[:, 1].min(), -0.03)

    def test_fallen_leaves_stay_on_solved_support_outside_walk_and_reserved_ground(
        self,
    ):
        slope = np.array([0.18, -0.08])

        def ground(x1, x2):
            xy = np.array([(x1, -12), (x2, -12), (x2, 12), (x1, 12)])
            return np.column_stack((xy, xy @ slope))

        faces = np.array([[0, 1, 2], [0, 2, 3]])
        local = MeshBuffers(
            {
                "forest floor": (
                    np.vstack((ground(-12, -1), ground(1, 12))),
                    np.vstack((faces, faces + 4)),
                ),
                "unpaved path": (ground(-1, 1), faces),
            }
        )
        trail_edges = shapely.MultiLineString(
            [
                [(-1, -12), (-1, 12)],
                [(1, -12), (1, 12)],
            ]
        )
        reservation = shapely.box(1.5, -2, 4, 2)
        source = SimpleNamespace(
            lon=-1.38,
            lat=5.35,
            metres=np.array([110834.0, 110585.0]),
            features=[],
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(5.35, -1.38, 25, 14)
            ],
        )
        atlas = SimpleNamespace(
            manifest={"ecoregions": {"1": ["Moist forest", 1]}},
            contains_ecoregions=lambda bounds, regions: 1 in regions,
            land_cells=lambda lat, lon: (
                np.full(len(lat), 10),
                np.ones(len(lat), dtype=int),
            ),
        )
        cover = RegionalOpenCover(
            atlas, source, datetime(2025, 7, 1), exclusion=reservation
        )
        woods = shapely.union(
            shapely.box(-12, -12, -1, 12), shapely.box(1, -12, 12, 12)
        )

        def sample(eye):
            draws = list(
                broadleaf_litter(
                    cover, local, woods, np.asarray(eye), 775, trail_edges=trail_edges
                )
            )
            return np.concatenate([points for _, points, _ in draws])

        points = sample((0, 0, 1.7))
        height = points[:, 2] - points[:, :2] @ slope
        self.assertGreater(len(points), 400)
        self.assertGreater(np.ptp(height), 0.025)
        self.assertGreaterEqual(height.min(), 0.00149)
        self.assertFalse(shapely.intersects_xy(reservation, *points[:, :2].T).any())
        self.assertGreater(np.abs(points[:, 0]).min(), 1 - 0.68)
        self.assertTrue((np.abs(points[:, 0]) < 1).any())

        def inner_vertices(vertices):
            shared = vertices[np.all(np.abs(vertices[:, :2]) < 4, axis=1)]
            return {tuple(row) for row in shared.round(8)}

        self.assertEqual(inner_vertices(points), inner_vertices(sample((0, 3, 1.7))))

    def test_tropical_floor_relief_requires_local_tree_cover(self):
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.array([111319.49, 111132.0])
        )

        def land_cells(latitude, longitude):
            north, east = np.broadcast_arrays(latitude, longitude)
            return np.where(north > 0, 10, 30), np.where(east > 0, 7, 1)

        atlas = SimpleNamespace(
            land_cells=land_cells,
            manifest={"ecoregions": {"1": ["Moist forest", 1], "7": ["Dry forest", 2]}},
        )
        prior = woodland_relief_prior(atlas, source, np.zeros(2))
        np.testing.assert_allclose(
            prior.sample([[-14, 14], [-14, -14], [14, 14]]), [0.8, 0, 0]
        )

    def test_litter_thins_toward_the_tread_and_keeps_world_position(self):
        source = SimpleNamespace(
            lon=-1.38, lat=5.35, metres=np.array([110834.0, 110585.0])
        )
        east = np.linspace(-12, 12, 65)
        xy = np.stack(np.meshgrid(east, (0, 0.20, 0.40, 0.69)), axis=-1)
        edge = shapely.LineString([(-14, 0), (14, 0)])
        weights = trail_litter_weights(edge, xy.reshape(-1, 2), source, 775).reshape(
            4, -1
        )
        np.testing.assert_array_equal(
            weights[[0, -1]], np.broadcast_to([[1], [0]], (2, len(east)))
        )
        self.assertTrue(np.all(np.diff(weights, axis=0) <= 0))
        self.assertGreater(np.ptp(weights[1]), 0.28)

        shift = np.array([3.0, -7.0])
        origin = np.array([source.lon, source.lat]) + shift / source.metres
        moved = SimpleNamespace(lon=origin[0], lat=origin[1], metres=source.metres)
        shifted_edge = shapely.LineString(np.asarray(edge.coords) - shift)
        shifted_weights = trail_litter_weights(
            shifted_edge, xy.reshape(-1, 2) - shift, moved, 775
        )
        np.testing.assert_allclose(shifted_weights.reshape(4, -1), weights, atol=1e-6)

    def test_montane_relief_uses_local_canopy_and_follows_geographic_cells(self):
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.array([111319.49, 111132.0])
        )

        def land_cells(latitude, longitude):
            north, east = np.broadcast_arrays(latitude, longitude)
            return np.where(north > 0, 10, 30), np.where(east > 0, 9, 2)

        atlas = SimpleNamespace(
            land_cells=land_cells,
            manifest={
                "ecoregions": {"2": ["Montane mosaic", 10], "9": ["Temperate", 4]}
            },
        )
        xy = np.array([[-14, -14], [-14, -2], [-14, 2], [-14, 14], [14, -14]])
        prior = woodland_relief_prior(atlas, source, np.zeros(2))
        weights = prior.sample(xy)
        np.testing.assert_allclose(weights[[0, 3, 4]], [0, 0.70, 1])
        self.assertTrue(np.all(np.diff(weights) > 0))

        shift = np.array([3.0, -7.0])
        origin = shift / source.metres
        moved = SimpleNamespace(lon=origin[0], lat=origin[1], metres=source.metres)
        same_cells = woodland_relief_prior(atlas, moved, np.zeros(2))
        np.testing.assert_allclose(same_cells.sample(xy - shift), weights, atol=1e-6)

    def test_conifer_relief_respects_open_and_wet_cells_in_both_climates(self):
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.array([111319.49, 111132.0])
        )

        def land_cells(latitude, longitude):
            north, east = np.broadcast_arrays(latitude, longitude)
            stray_tree = (abs(north + 0.000125) < 1e-6) & (abs(east - 0.000125) < 1e-6)
            cover = np.where((north > 0) | stray_tree, 10, np.where(east > 0, 90, 30))
            return cover, np.where(east > 0, 2, 1)

        atlas = SimpleNamespace(
            land_cells=land_cells,
            manifest={"ecoregions": {"1": ["Temperate conifer", 5], "2": ["Boreal", 6]}},
        )
        prior = woodland_relief_prior(atlas, source, np.zeros(2), conifers=True)
        stations = [[-18, 18], [18, 18], [-18, -18], [24, -24]]
        np.testing.assert_allclose(prior.sample(stations), [0.75, 0.65, 0.0, 0.0])
        isolated = np.array([[0.000125, -0.000125]]) * source.metres
        np.testing.assert_array_equal(prior.sample(isolated), [0.0])

    def test_conifer_relief_spans_the_ground_material_boundary(self):
        source = SimpleNamespace(
            lon=29.4, lat=66.26, datum=0.0, metres=np.array([44941.0, 111511.0])
        )
        prior = SimpleNamespace(sample=lambda xy: np.full(len(xy), 0.65))
        vertices = np.array([
            [-12, -12, 0], [0, -12, 0], [12, -12, 0],
            [-12, 12, 0], [0, 12, 0], [12, 12, 0],
        ])
        left = np.array([[0, 1, 4], [0, 4, 3]])
        right = np.array([[1, 2, 5], [1, 5, 4]])
        meshes = {"forest floor": (vertices, left), "ground": (vertices, right)}
        refined = conifer_floor_relief(
            meshes, source, np.zeros(2), 844, 1.7, 2083,
            reserve=None, prior=prior, exclusion=None, ground=(vertices, np.vstack((left, right))),
        )
        seam = np.column_stack((np.zeros(31), np.linspace(-8, 8, 31)))
        west, east = (indexed_surface_elevations(mesh)(seam) for mesh in refined.values())
        np.testing.assert_allclose(west, east, atol=1e-7)
        self.assertGreater(np.ptp(west), 0.06)

    def test_organic_relief_keeps_the_fitted_edge_and_is_fixed_during_a_walk(self):
        xy = np.array([[-32.0, 0], [32.0, 0], [32.0, 32], [-32.0, 32]])
        vertices = np.column_stack((xy, xy @ [0.02, -0.08]))
        mesh = (vertices, np.array([[0, 1, 2], [0, 2, 3]]))
        source = SimpleNamespace(
            lon=172.85, lat=-41.8, metres=np.array([83000.0, 111000.0])
        )
        route = vertices.copy()
        route[:, 1] = [11.0, 11.0, 12.8, 12.8]
        reserve = (route, mesh[1])
        first = woodland_floor_relief(
            mesh, source, np.array([0.0, 2.0]), 2083, reserve=reserve
        )
        later = woodland_floor_relief(
            mesh, source, np.array([6.0, 2.0]), 2083, reserve=reserve
        )
        before, after, moved = (
            indexed_surface_elevations(surface) for surface in (mesh, first, later)
        )
        east = np.linspace(-8, 10, 35)
        edge = np.column_stack((east, np.full_like(east, 0.05)))
        np.testing.assert_allclose(after(edge), before(edge), atol=1e-6)
        path = np.stack(np.meshgrid(east, (10.9, 11.8, 12.9)), axis=-1).reshape(-1, 2)
        np.testing.assert_allclose(after(path), before(path), atol=1e-6)
        bare = np.column_stack((east, np.full_like(east, -0.03)))
        self.assertTrue(np.all(np.isneginf(after(bare))))

        grid = np.stack(np.meshgrid(east, np.linspace(2, 8, 19)), axis=-1)
        points = grid.reshape(-1, 2)
        delta = after(points) - before(points)
        self.assertGreater(np.ptp(delta), 0.045)
        self.assertLess(np.max(np.abs(delta)), 0.0721)
        np.testing.assert_allclose(after(points), moved(points), atol=2e-6)

    def test_trail_shoulders_follow_crossfall_and_fade_outside_fitted_contacts(self):
        source = SimpleNamespace(lon=-1.38, lat=5.35, metres=np.array([110900.0, 111132.0]))
        edges = shapely.MultiLineString([[(-7, -1), (7, -1)], [(-7, 1), (7, 1)]])
        xy = np.array([[0, 1.65], [0, -1.85], [0, 1.1], [0, -2.76], [1, 1.65]])
        setback = np.array([0.65, 0.85, 0.10, 1.76, 0.05])

        def slope(points):
            return 0.29 * points[:, 1]

        shoulder = trail_shoulder_relief(edges, source, 2083)
        delta = shoulder(xy, slope, setback)
        self.assertLess(delta[0], -0.055)
        self.assertGreater(delta[1], 0.020)
        np.testing.assert_array_equal(delta[2:], 0)
        np.testing.assert_array_equal(shoulder(xy, lambda xy: np.zeros(len(xy)), setback), 0)
        np.testing.assert_array_equal(shoulder(xy, lambda xy: np.full(len(xy), -np.inf), setback), 0)
        np.testing.assert_array_less(shoulder(xy, lambda xy: 0.20 * xy[:, 0], setback)[:2], -0.04)

        shift = np.array([8.0, -2.0])
        moved = SimpleNamespace(
            lon=source.lon + shift[0] / source.metres[0],
            lat=source.lat + shift[1] / source.metres[1],
            metres=source.metres,
        )
        moved_edges = shapely.transform(edges, lambda points: points - shift)
        relief = trail_shoulder_relief(moved_edges, moved, 2083)
        np.testing.assert_allclose(relief(xy - shift, lambda xy: slope(xy + shift), setback), delta)

    def test_humus_keeps_metre_scale_height_under_filtered_leaf_litter(self):
        height = ground_detail(WOODLAND_RELIEF)[..., 0]
        expected_range = np.percentile(height, (10, 90))
        self.assertGreater(expected_range[1] - expected_range[0], 0.065)
        self.assertLess(np.max(np.abs(height)), 0.075)
        self.assertAlmostEqual(float(height.mean()), 0.0, delta=0.012)

        pitch = WOODLAND_RELIEF_SPAN_M / len(height)
        size = len(height) // 4
        filtered = height.reshape(size, 4, size, 4).mean(axis=(1, 3))
        east, north = (
            (np.roll(filtered, -1, axis=axis) - np.roll(filtered, 1, axis=axis))
            / (8 * pitch)
            for axis in (0, 1)
        )
        self.assertGreater(np.percentile(np.hypot(east, north), 90), 0.075)

    def test_atlas_has_raised_dry_leaves_and_exposed_moss(self):
        detail = SURFACE_DETAIL["forest floor"]
        tint, roughness, relief, moss = ground_detail(detail).transpose(2, 0, 1)
        leaves = (relief > 0.58) & (tint > 0.53) & (roughness < 0.84)
        moss_covered = (moss > 0.65) & (relief < 0.60)
        self.assertTrue(leaves.any())
        self.assertTrue(moss_covered.any())
        self.assertLess(float(moss[leaves].mean()), float(moss[moss_covered].mean()))
        self.assertEqual(len(DETAIL_TINTS[detail]), 3)
        self.assertTrue(np.isfinite(ground_detail(detail)).all())

    def test_low_cover_is_rooted_with_its_entire_footprint_off_the_walk(self):
        indices = np.array([[0, 1, 2], [0, 2, 3]])
        ground = np.array([[0, -4, 0], [4, -4, 0], [4, 4, 0], [0, 4, 0]])
        candidates = np.array([[0.02, 0], [0.27, 0], [1, 1]])
        marks = np.array([[0.9, 1.0, 0.05]] * len(candidates))
        habitat = shapely.box(0, -4, 4, 4)
        with (
            patch(
                "outshine.vegetation.understory.tile_sites",
                return_value=[(candidates, marks)],
            ),
            patch(
                "outshine.vegetation.understory.patch_density",
                return_value=np.array([1.0, 1.0]),
            ),
        ):
            outputs = list(
                woodland_low_cover(
                    (ground, indices),
                    SimpleNamespace(),
                    habitat,
                    np.array([0, 0, 1.7]),
                    7,
                )
            )
        [(name, vertices, _)] = outputs
        self.assertEqual(name, "woodland low leaves")
        self.assertGreaterEqual(vertices[:, 0].min(), 0)
        self.assertLess(vertices[:, 2].min(), 0)
        self.assertGreater(vertices[:, 2].max(), 0.1)
