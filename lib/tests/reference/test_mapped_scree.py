import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.inferred_scree import CLAST_BANDS, inferred_scree_field
from outshine.terrain.lava_blocks import basalt_bank_field, lava_block_field, lava_sites
from outshine.terrain.mapped_scree import SCREE_MARGIN_M, mapped_scree, scree_field
from outshine.terrain.moraine import MORAINE_CLAST, MORAINE_PROFILE, mapped_moraine
from outshine.terrain.rock_support import _site_windows, rock_support
from outshine.terrain.shingle import mapped_shingle, shingle_cobbles
from outshine.terrain.volcanic import BASALT_BANK_FORM, BASALT_FORM, BLOCK_LAVA_FORM
from outshine.vegetation.open_cover import planting_surface
from outshine.water.shore_grade import ShoreGrade, ShoreProtection
from shapely.affinity import translate


def plane(west, south, east, north):
    xy = np.array(((west, south), (east, south), (east, north), (west, north)))
    return np.column_stack((xy, xy @ (0.08, -0.04))), [[0, 1, 2], [0, 2, 3]]


class MappedScreeTests(unittest.TestCase):
    source = SimpleNamespace(lon=11.387, lat=47.307, metres=np.array([75700, 111132]))

    def test_inferred_scree_roots_three_size_bands_and_keeps_clearances_across_views(self):
        surfaces = {"ground": plane(-19, -18, 19, 18), "unpaved path": plane(-1, -18, 1, 18)}
        protected = shapely.box(5, -4, 8, 3)
        limits = self.source.lon + 11 / self.source.metres[0]

        def fractions(lat, lon):
            return np.column_stack((np.zeros(len(lat)), np.where(lon < limits, 0.61, 0)))

        field = SimpleNamespace(sample=fractions)
        views = [
            inferred_scree_field(field, self.source, surfaces, np.array([x, 0., 2.]), 800, 173,
                                 exclusion=protected)
            for x in (0., 6.)
        ]
        for view in views:
            self.assertEqual({block.identifier & 7 for block in view.blocks}, {0, 1, 2})
            self.assertTrue(view.field.footprints.disjoint(protected))
            self.assertTrue(view.field.footprints.disjoint(shapely.box(-1.28, -18, 1.28, 18)))
            self.assertTrue(all(block.centre[0] < 11 for block in view.blocks))
            for block in view.blocks:
                lower, upper = CLAST_BANDS[block.identifier & 7].radius_m
                self.assertTrue(lower <= block.radii[0] <= upper)
        a, b = views

        def nearby(view):
            return {
                block.identifier: block for block in view.blocks
                if np.linalg.norm(np.array(block.centre[:2]) - (3, 0)) < 7
            }
        self.assertGreater(len(nearby(a)), 5)
        self.assertEqual(nearby(a), nearby(b))

        shift = np.array((10., 2.))
        lon, lat = (self.source.lon, self.source.lat) + shift / self.source.metres
        frame = SimpleNamespace(lon=lon, lat=lat, metres=self.source.metres)
        shifted = {
            name: (vertices - np.r_[shift, 0], faces) for name, (vertices, faces) in surfaces.items()
        }
        origin_shifted = inferred_scree_field(
            field, frame, shifted, np.r_[-shift, 2.], 800, 173,
            exclusion=translate(protected, *-shift),
        )
        recentered = {block.identifier: block for block in origin_shifted.blocks}
        for identifier, block in nearby(a).items():
            np.testing.assert_allclose(recentered[identifier].centre + np.r_[shift, 0], block.centre, atol=1e-8)

    def test_inferred_scree_leaves_unfragmented_support_clear(self):
        soil = SimpleNamespace(sample=lambda lat, lon: np.zeros((len(lat), 2)))
        surfaces = {"ground": plane(-10, -10, 10, 10)}
        with patch("outshine.terrain.inferred_scree.rock_support", side_effect=AssertionError):
            self.assertIsNone(inferred_scree_field(soil, self.source, surfaces, np.array([0., 0., 2.]), 800, 7))

    def test_unresolved_clast_handoff_changes_relief_without_moving_the_block(self):
        vertices, faces = plane(-10, -10, 10, 10)
        grade = np.array([0.54, -0.15])
        vertices[:, 2] = vertices[:, :2] @ grade
        surfaces = {"ground": (vertices, faces)}
        point = np.array([[4.0, 3.0]])
        mark = np.array([[0.23, 0.8, 0.0]])
        eye = np.array([0., 0., 3.7])
        low, high = CLAST_BANDS[-1].radius_m
        radius = low * (high / low) ** (mark[0, 1] ** 1.4)
        distance = np.linalg.norm(np.r_[point[0], point[0] @ grade] - eye)

        def candidates(source, substrate, centre, seed, band):
            if band == CLAST_BANDS[-1]:
                yield point, mark

        with patch("outshine.terrain.inferred_scree.inferred_clast_candidates", side_effect=candidates):
            lost, partly_resolved, full = [
                inferred_scree_field(None, self.source, surfaces, eye, pixels * distance / (2 * radius), 173)
                for pixels in (0.9, 2.5, 4.0)
            ]
        self.assertIsNone(lost)
        self.assertEqual(partly_resolved.blocks, full.blocks)
        a, b = partly_resolved.field.mesh[0], full.field.mesh[0]
        np.testing.assert_array_equal(a[:, :2], b[:, :2])
        ground = b[:, :2] @ grade
        self.assertTrue((b[:8, 2] < ground[:8]).all())
        self.assertGreater((a[:, 2] - ground).max(), 0)
        self.assertLess((a[:, 2] - ground).max(), (b[:, 2] - ground).max())

    def test_shingle_only_marks_the_evidenced_beach_and_roots_cobbles(self):
        beach = shapely.box(-8, -5, 8, 5)
        other = shapely.box(10, -5, 18, 5)
        tags = {"class": "sand", "subclass": "beach"}
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.ones(2),
            metric=lambda lon, lat: np.column_stack((lon, lat)),
            features=[("landcover", shapely.MultiPolygon((beach, other)), tags)],
        )
        self.assertIsNone(mapped_shingle(source, (), 37))
        deposit = mapped_shingle(source, [(1, 1)], 37)
        self.assertTrue(deposit.footprint.equals(beach))
        np.testing.assert_equal(deposit.sample(np.array([[1, 0], [9, 0], [12, 0]])), [1, 0, 0])
        surfaces = {
            "ground": plane(-20, -20, 20, 20),
            "unpaved path": plane(-1, -20, 1, 20),
        }
        water = shapely.box(-20, -20, 20, -2)
        sites = np.array([[-3, 1], [0, 1], [3, -3], [12, 1]])
        marks = np.array([[0.20, 0.60, 0], [0.31, 0.60, 0],
                          [0.42, 0.60, 0], [0.53, 0.60, 0]])
        with patch("outshine.terrain.shingle.tile_sites", return_value=[(sites, marks)]):
            field = shingle_cobbles(deposit, source, surfaces, np.zeros(2), 37, water)
        self.assertEqual(len(field.face_offsets), 2)
        self.assertTrue(field.footprints.disjoint(water))
        self.assertTrue(field.footprints.disjoint(shapely.box(-1.28, -20, 1.28, 20)))
        verts, _ = field.mesh
        residual = verts[:, 2] - verts[:, :2] @ (0.08, -0.04)
        self.assertLess(residual.min(), 0)
        self.assertGreater(residual.max(), 0)

    def test_mapped_till_continues_beyond_local_support_and_keeps_clearances(self):
        domain = shapely.box(-20, -20, 20, 20)
        mapped = shapely.box(-100, -40, 100, 40)
        water = shapely.box(-100, -40, 100, -4)
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.ones(2), features=[],
            metric=lambda lon, lat: np.column_stack((lon, lat)),
        )
        atlas = SimpleNamespace(moraine_deposits=lambda _: [(MORAINE_PROFILE, mapped)])
        deposit = mapped_moraine(
            atlas, source, domain, 19, water_plan=[SimpleNamespace(footprint=water)],
        )
        self.assertTrue(deposit.footprint.covers(shapely.Point(75, 10)))
        self.assertEqual(deposit.sample(np.array([[0, -5], [0, 10]])).tolist(), [0.0, 1.0])
        self.assertIsNone(mapped_moraine(None, source, domain, 19, water_plan=[]))
        surfaces = {
            "ground": plane(-20, -20, 20, 20),
            "unpaved path": plane(-1, -20, 1, 20),
        }
        sites = [(np.array(xy), np.array([u, 0.5, 0.0]))
                 for xy, u in (((-6, 6), 0.21), ((0, 8), 0.35), ((6, -6), 0.62))]
        with patch("outshine.terrain.mapped_scree.scree_sites", return_value=sites):
            field = scree_field(
                deposit, source, surfaces, np.zeros(2), 19, material=MORAINE_CLAST,
                weathered=True,
            )
        self.assertEqual(field.material, MORAINE_CLAST)
        self.assertEqual([block.centre[:2] for block in field.blocks], [(-6, 6)])
        self.assertTrue(field.field.footprints.disjoint(water))
        self.assertTrue(field.field.footprints.disjoint(shapely.box(-1.28, -20, 1.28, 20)))
        vertices, _ = field.field.mesh
        residual = vertices[:, 2] - vertices[:, :2] @ (0.08, -0.04)
        self.assertLess(residual.min(), 0.0)
        self.assertGreater(residual.max(), 0.0)

    def test_lava_clasts_keep_paving_sand_and_continuous_lava_clear(self):
        atlas = SimpleNamespace(
            geology_forms={BLOCK_LAVA_FORM: (1,)},
            geology_cells=lambda lat, lon: np.where((lon > 9) & (lon < 13), 2, 1),
            land_cells=lambda lat, lon: (np.full_like(lon, 60), None),
            evidence_windows=lambda *_: [(-30, -20, 30, 20)],
        )
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.ones(2))
        sand = shapely.box(14, -12, 30, 12)
        surfaces = {
            "ground": plane(-30, -20, 30, 20),
            "sidewalk": plane(-1.0, -20, 1.0, 20),
        }
        xy = np.array([(-10, 0), (0, 0), (11, 0), (19, 0)])
        marks = np.array(
            [[0.12, 0.4, 0], [0.24, 0.4, 0], [0.35, 0.4, 0], [0.48, 0.4, 0]]
        )
        with patch(
            "outshine.terrain.lava_blocks.tile_sites", return_value=[(xy, marks)]
        ):
            field = lava_block_field(
                atlas, source, surfaces, np.zeros(2), 64, sand=sand
            )
        self.assertEqual([block.centre[:2] for block in field.blocks], [(-10, 0)])
        vertices, _ = field.field.mesh
        contact = vertices[:, 2] - vertices[:, :2] @ (0.08, -0.04)
        self.assertLess(contact.min(), 0.0)
        self.assertGreater(contact.max(), 0.0)
        self.assertTrue(field.field.footprints.disjoint(sand))

    def test_close_clinker_requires_exposed_block_lava(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.ones(2))
        atlas = SimpleNamespace(
            geology_forms={BLOCK_LAVA_FORM: (1,), BASALT_FORM: (2,)},
            geology_cells=lambda lat, lon: np.where(lon < 0, 1, 2),
            land_cells=lambda lat, lon: (np.where(lat < 0, 60, 10), None),
        )
        xy = np.array([[-3, -2], [3, -2], [-3, 2]])
        marks = np.zeros((len(xy), 3))
        with patch("outshine.terrain.lava_blocks.tile_sites", return_value=[(xy, marks)]):
            clasts = tuple(lava_sites(atlas, source, np.zeros(2), 22, 26, 4.7, clinker=True))
        self.assertEqual(len(clasts), 1)
        np.testing.assert_array_equal(clasts[0][0], xy[0])

    def test_bank_blocks_fit_steep_mapped_dry_ground_beside_a_route(self):
        source = self.source
        atlas = SimpleNamespace(
            geology_forms={BASALT_BANK_FORM: (1,)},
            geology_cells=lambda lat, lon: np.where(lon < source.lon + 0.00007, 1, 0),
            evidence_windows=lambda *_: [(-30, 0, 30, 25)],
        )
        wet = shapely.box(-30, -25, 30, 0)
        protected = shapely.box(-12, 1, -8, 6)
        ground, faces = plane(-30, 0, 30, 25)
        ground[:, 2] = 0.91 * ground[:, 1]
        surfaces = MeshBuffers(
            {"ground": (ground, faces), "unpaved path": plane(-1, 0, 1, 25)}
        )
        shore = ShoreGrade(
            (SimpleNamespace(footprint=wet),),
            (shapely.LineString([(-30, 0), (30, 0)]),),
            ShoreProtection(protected),
        )
        xy = np.array([[-4, 3.5], [0, 4], [8, 4], [-6, -2], [-7, 17], [-10, 4]])
        marks = np.column_stack(
            (np.linspace(0.1, 0.6, len(xy)), np.full(len(xy), 0.8), np.zeros(len(xy)))
        )
        with patch(
            "outshine.terrain.lava_blocks.tile_sites", return_value=[(xy, marks)]
        ):
            near = basalt_bank_field(
                atlas, source, surfaces, np.zeros(2), 77, shore=shore
            )
            shifted = basalt_bank_field(
                atlas, source, surfaces, np.array([2.0, 2.0]), 77, shore=shore
            )
            ground[:, 2] = 0
            flat = basalt_bank_field(
                atlas, source, surfaces, np.zeros(2), 77, shore=shore
            )
        self.assertEqual([block.centre[:2] for block in near.blocks], [(-4, 3.5)])
        self.assertEqual(near.blocks, shifted.blocks)
        self.assertIsNone(flat)
        vertices, _ = near.field.mesh
        exposed = vertices[:, 2] - 0.91 * vertices[:, 1]
        self.assertTrue(np.all(exposed[:16] < 0.0))
        self.assertGreater(exposed.max(), 0.35)
        self.assertTrue(near.field.footprints.disjoint(wet.union(protected)))

    def test_rock_clearance_uses_only_overlapping_reservations(self):
        terrain = {"ground": plane(-12, -12, 12, 12)}
        centre = np.zeros(2)
        areas = (
            None, shapely.box(100, 80, 130, 90), shapely.box(-2, -2, 2, 2),
            shapely.box(1, 1, 4, 4), shapely.box(11, 2, 15, 5),
        )
        _, expected = rock_support(terrain, centre, 18., shapely.union_all(areas))
        _, actual = rock_support(terrain, centre, 18., areas)
        self.assertTrue(actual.equals(expected))
        self.assertIsNone(rock_support(terrain, centre, 18., (shapely.box(-20, -20, 20, 20),)))

    def test_sparse_support_keeps_crossing_faces_and_route_clearance_at_cell_edges(self):
        sites = np.array([[-8., -8.], [24., 12.]])
        patches = [plane(-30, -30, 30, 30), plane(14, -27, 16, -25)]
        vertices = np.concatenate([v for v, _ in patches])
        faces = np.concatenate([np.array(f) + 4 * i for i, (_, f) in enumerate(patches)])
        support = _site_windows(sites, 4.)((vertices, faces))
        np.testing.assert_array_equal(support[1], faces[:2])
        surfaces = {
            "ground": (vertices, faces),
            "sidewalk": plane(-4.1, -40, -3, 40),
        }
        centre = np.zeros(2)
        full = rock_support(surfaces, centre, 40., None)
        sparse = rock_support(surfaces, centre, 40., None, sites=sites, site_radius_m=3.7)
        probes = np.vstack([sites, sites + (3.7, 0), sites - (0, 3.7)])
        np.testing.assert_array_equal(sparse[0](probes), full[0](probes))
        np.testing.assert_array_equal(
            shapely.contains_xy(sparse[1], *probes.T), shapely.contains_xy(full[1], *probes.T),
        )
        self.assertFalse(shapely.contains_xy(sparse[1], -4.3, -8.))

    def test_planting_surface_keeps_closed_bounds_and_face_order(self):
        rng = np.random.default_rng(581)
        vertices = rng.uniform(-25., 25., (700, 3))
        faces = rng.integers(0, len(vertices), (400, 3))
        vertices[:3] = [(-9, 5, 0), (-16, 10, 1), (-16, 2, 3)]
        faces[0] = [0, 1, 2]
        xy = vertices[faces, :2]
        keep = ((xy.max(axis=1) >= -9) & (xy.min(axis=1) <= 9)).all(axis=1)
        selected, indices = planting_surface({"ground": (vertices, faces)}, np.zeros(2), ("ground",), reach=8.)
        np.testing.assert_array_equal(selected[indices], vertices[faces[keep]])
        np.testing.assert_array_equal(selected[:3], vertices[:3])

    def test_rock_support_closes_rounding_seams_without_relaxing_clearance(self):
        west, west_faces = plane(-4, -4, 0.2e-6, 4)
        east, east_faces = plane(0.8e-6, -4, 4, 4)
        island, island_faces = plane(4.05, -4, 8, 4)
        vertices = np.concatenate((west, east, island))
        faces = np.concatenate(
            (west_faces, np.asarray(east_faces) + 4, np.asarray(island_faces) + 8)
        )
        surfaces = {
            "ground": (vertices, faces),
            "unpaved path": plane(-4, 1.5, 4, 2),
        }
        exclusion = shapely.box(1, 0, 2, 1)
        _, clearance = rock_support(surfaces, np.zeros(2), 8, exclusion)

        self.assertTrue(clearance.covers(shapely.box(-0.2, -0.2, 0.2, 0.2)))
        self.assertFalse(clearance.covers(shapely.box(3.9, -0.2, 4.15, 0.2)))
        self.assertFalse(clearance.covers(shapely.Point(0, 1.22 + 1e-6)))
        self.assertFalse(clearance.covers(shapely.Point(1 + 1e-6, 0.5)))

    def test_material_weight_uses_mapped_scree_and_respects_other_surfaces(self):
        barren = ("landcover", shapely.box(-20, -20, 20, 20), {"class": "rock"})
        self.assertIsNone(mapped_scree([barren], source=self.source, seed=83))
        scree = (
            "landcover",
            shapely.box(-24, -24, 24, 24),
            {"class": "rock", "subclass": "scree"},
        )
        ice = ("landcover", shapely.box(4, -4, 7, 4), {"class": "ice"})
        sand = shapely.box(-3, -3, -1, 3)
        crust = shapely.box(-30, 6, -23, 18)
        deposit = mapped_scree(
            [barren, scree, ice], sand, source=self.source, seed=83, crust=crust
        )
        blocked = np.array([(-24 - SCREE_MARGIN_M - 0.1, 0), (5, 0), (-2, 0), (-25, 12)])
        np.testing.assert_array_equal(deposit.sample(blocked), 0)
        self.assertGreater(deposit.sample(np.array([(0, 10)]))[0], 0.8)

        edge = np.column_stack((np.full(32, -23), np.linspace(-20, 20, 32)))
        self.assertGreater(np.ptp(deposit.sample(edge)), 0.25)
        apron = edge - [1.4, 0]
        self.assertGreater(deposit.sample(apron).max(), 0)
        self.assertFalse(shapely.intersects_xy(deposit.footprint, *apron.T).any())

    def test_scree_material_weights_align_after_scene_recentering(self):
        footprint = shapely.box(-24, -24, 24, 24)
        tags = {"class": "rock", "subclass": "scree"}
        shift = np.array([18.4, 11.7])
        origin = np.array([self.source.lon, self.source.lat]) + shift / self.source.metres
        source = SimpleNamespace(lon=origin[0], lat=origin[1], metres=self.source.metres)
        first = mapped_scree([("landcover", footprint, tags)], source=self.source, seed=83)
        second = mapped_scree(
            [("landcover", translate(footprint, *-shift), tags)], source=source, seed=83
        )
        samples = np.array([(-24.6, -5.0), (-24.0, 0.0), (-21.3, 7.0), (12.0, 8.0)])
        np.testing.assert_allclose(first.sample(samples), second.sample(samples - shift))

    def test_turf_extends_into_scree_only_from_adjacent_grass(self):
        footprint = shapely.box(-24, -24, 24, 24)
        scree = ("landcover", footprint, {"class": "rock", "subclass": "scree"})
        grass = ("landcover", shapely.box(-35, -30, -24, 30), {"class": "grass"})
        crust = shapely.box(-26, -5, -20, 5)
        deposit = mapped_scree([scree, grass], source=self.source, seed=83, crust=crust)
        self.assertTrue(deposit.turf.covers(shapely.Point(-23, 8)))
        self.assertTrue(deposit.turf.disjoint(shapely.Point(15, 0)))
        self.assertTrue(deposit.turf.disjoint(shapely.box(-25, -4, -21, 4)))
        self.assertTrue(footprint.covers(deposit.turf))
        boundary, interior = deposit.turf_density(np.array([(-24, 13), (-17, 13)]))
        self.assertGreater(boundary, 0.3)
        self.assertEqual(interior, 0)

    def test_fractured_clasts_use_solved_support_and_keep_the_route_clear(self):
        footprint = shapely.box(-20, -20, 20, 20)
        deposit = mapped_scree(
            [("landcover", footprint, {"class": "rock", "subclass": "scree"})],
            source=self.source,
            seed=83,
        )
        surfaces = {
            "ground": plane(-20, -20, 20, 20),
            "unpaved path": plane(-1, -20, 1, 20),
        }

        def candidates(*args, fine):
            if fine:
                return iter(((np.array((-5.0, 5.0)), np.array((0.5, 0.5, 0.0))),))
            xy = np.array(((0.0, 0.0), (5.0, 0.0), (8.0, -4.0)))
            marks = np.array(((0.12, 0.3, 0), (0.24, 0.4, 0), (0.35, 0.5, 0)))
            return zip(xy, marks, strict=True)

        exclusion = shapely.box(7, -5, 9, -3)
        with patch("outshine.terrain.mapped_scree.scree_sites", side_effect=candidates):
            first = scree_field(
                deposit,
                SimpleNamespace(),
                surfaces,
                np.zeros(2),
                83,
                exclusion=exclusion,
            )
            second = scree_field(
                deposit,
                SimpleNamespace(),
                surfaces,
                np.array((6.0, 3.0)),
                83,
                exclusion=exclusion,
            )
        self.assertEqual(len(first.blocks), 2)
        self.assertEqual(first.blocks, second.blocks)
        self.assertTrue(first.field.footprints.disjoint(exclusion))
        self.assertTrue(
            first.field.footprints.disjoint(shapely.box(-1.28, -20, 1.28, 20))
        )
        vertices, _ = first.field.mesh
        for block in vertices.reshape(2, 26, 3):
            ground = block[:, :2] @ (0.08, -0.04)
            self.assertTrue(np.all(block[:8, 2] < ground[:8]))
            self.assertGreater(np.max(block[:, 2] - ground), 0.0)
