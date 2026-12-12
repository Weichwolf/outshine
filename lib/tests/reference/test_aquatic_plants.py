from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import PropertyMock, patch

import numpy as np
import shapely
from outshine.rendering.water_transmission import capture_meshes
from outshine.sources.tiles import covering_tiles
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    surface_elevations,
)
from outshine.terrain.open_trails import OPEN_SOIL_FOOTPATH
from outshine.terrain.support_products import SupportProducts
from outshine.vegetation.aquatic_plants import (
    REACH_M,
    SURFACE_GAP_M,
    AquaticForm,
    CoverZone,
    aquatic_batches,
    aquatic_profiles,
    underwater_reach,
)
from outshine.vegetation.aquatic_shoots import submerged_shoot
from outshine.vegetation.emergent_cover import emergent_bank_cover
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.plant_materials import PLANT_MATERIALS
from outshine.vegetation.plant_sites import bounded_sites, scatter_mesh
from outshine.vegetation.plants.carpophyllum import maschalocarpum
from outshine.vegetation.plants.distichlis import spicata
from outshine.vegetation.plants.gomphrena import elegans
from outshine.vegetation.plants.paspalum import vaginatum
from outshine.vegetation.plants.pontederia import azurea, crassipes
from outshine.vegetation.plants.potamogeton import illinoensis
from outshine.vegetation.plants.schoenoplectus import californicus
from outshine.vegetation.plants.typha import domingensis
from outshine.vegetation.waterline_plants import (
    LEAF_DRAFT_M,
    WATERLINE_SHOOTS,
    WaterlineStand,
    waterline_meshes,
)
from outshine.vegetation.waterline_plants import (
    REACH_M as WATERLINE_REACH_M,
)
from outshine.water.optics import BED_MATERIAL, DEFAULT_OPTICS, WaterOptics
from outshine.water.scene_detail import AquaticView
from outshine.water.water_bed import inferred_beds
from outshine.water.water_surface import WaterBody


class AquaticPlantsTest(TestCase):
    def test_illinois_pondweed_uses_species_materials_on_the_river_bed(self):
        lat, lon = -21.266172, -56.558456
        source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=np.array([103785, 110720]),
            datum=0,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 27, 14)
            ],
        )
        body = WaterBody(shapely.box(-10, -10, 10, 10), 0, water_class="river", source_id="4")
        bed = (
            np.array([[-10, -10, -0.3], [10, -10, -2.0], [-10, 10, -0.3], [10, 10, -2.0]]),
            np.array([[0, 1, 2], [2, 1, 3]]),
        )
        profiles = aquatic_profiles(({
            "water_class": "river",
            "source_id": "4",
            "forms": [{
                "form": illinoensis.TAXON_ID,
                "depth_m": [0.30, 1.64],
                "shoots_per_m2": 12,
            }],
        },))
        exclusion = shapely.box(-3, -2, 3, 2)

        def batches(eye_z):
            view = AquaticView(
                source=source,
                domain=body.footprint,
                water_plan=(body,),
                mapped_lagoons={},
                surface=None,
                shore_exclusion=exclusion,
                plant_exclusion=None,
                mineral_shore=None,
                coastal_survey=None,
                aquatic_profiles=profiles,
                rocky_habitats={},
                water_optics={},
                eye=np.array([0, 0, eye_z]),
                focal=800,
                canopy_seed=2083,
                submerged=None if eye_z > 0 else SimpleNamespace(optics=DEFAULT_OPTICS),
            )
            return tuple(view.bed_plants(body, bed))

        above, below = batches(1), batches(-0.4)
        self.assertGreater(sum(len(poses) for _, _, poses in above), 20)
        for (_, geometry, poses), (_, underwater_geometry, same) in zip(above, below, strict=True):
            self.assertEqual(set(geometry), {illinoensis.LEAF, illinoensis.STEM})
            self.assertTrue(set(geometry) <= PLANT_MATERIALS.keys())
            self.assertIs(geometry, underwater_geometry)
            visible = np.linalg.norm(poses[:, :2], axis=1) < underwater_reach(DEFAULT_OPTICS)
            np.testing.assert_array_equal(poses[visible], same)
            np.testing.assert_allclose(poses[:, 2], surface_elevations(bed, poses[:, :2]))
            for mesh in geometry.values():
                vertices, _ = scatter_mesh(mesh, poses[:, :3], poses[:, 3], poses[:, 4])
                self.assertFalse(shapely.intersects_xy(exclusion, *vertices[:, :2].T).any())
                self.assertTrue((vertices[:, 2] < -SURFACE_GAP_M + 0.001).all())

    def test_hyacinth_mat_interior_has_taller_thinner_petioles(self):
        for variant in range(5):
            open_canopy, open_roots = crassipes.rosette(variant, True, False)
            crowded_canopy, crowded_roots = crassipes.rosette(variant, True, True)
            open_stems = open_canopy[crassipes.PETIOLE][0].reshape(-1, 5, 6, 3)
            crowded_stems = crowded_canopy[crassipes.PETIOLE][0].reshape(-1, 5, 6, 3)
            self.assertTrue(np.all(crowded_stems[:, -1, 0, 2] > open_stems[:, -1, 0, 2]))
            open_width = np.ptp(open_stems[..., 0], axis=2).max(axis=1)
            crowded_width = np.ptp(crowded_stems[..., 0], axis=2).max(axis=1)
            self.assertTrue(np.all(crowded_width < open_width))
            np.testing.assert_array_equal(
                crowded_roots[crassipes.ROOT][0], open_roots[crassipes.ROOT][0]
            )

    def test_floating_leaves_and_roots_share_water_level_without_a_bed(self):
        lat, lon = -0.77, 36.42
        wetland = shapely.box(-17, -12, 13, 9)
        swamp = shapely.box(14, -10, 25, 10)
        source = SimpleNamespace(
            lat=lat, lon=lon, metres=np.array([111309, 110573]), datum=1800,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 39, 14)
            ],
            features=(
                ("landcover", wetland, {"class": "wetland", "subclass": "marsh"}),
                ("landcover", swamp, {"class": "wetland", "subclass": "swamp"}),
                ("landcover", shapely.box(20, -8, 25, 8), {"class": "wetland"}),
            ),
        )
        body = WaterBody(shapely.box(-14, -15, 20, 15), 1.4, water_class="lake", source_id="4")
        exclusion = shapely.box(-3, -5, 5, 4)
        profiles = aquatic_profiles(({
            "water_class": "lake", "source_id": "4",
            "floating_mats": [{"taxon_id": crassipes.TAXON_ID, "plants_per_m2": 10}],
        },))

        def draws(z):
            return AquaticView(
                source=source, domain=body.footprint, water_plan=(body,),
                mapped_lagoons={}, surface=None, shore_exclusion=exclusion,
                plant_exclusion=None, mineral_shore=None, coastal_survey=None,
                aquatic_profiles=profiles, rocky_habitats={}, water_optics={},
                eye=np.array([0.0, 0.0, z]), focal=800,
                submerged=None if z > body.level else SimpleNamespace(), canopy_seed=2083,
            ).floating_geometry[id(body)]

        with patch.object(AquaticView, "water_beds", new_callable=PropertyMock,
                          side_effect=AssertionError("floating mats do not require bed geometry")):
            above, below = draws(2.0), draws(1.2)
        self.assertGreater(len(above), 1)
        self.assertTrue(any(roots for _, _, roots, _ in below))
        habitat = wetland.intersection(body.footprint).difference(exclusion)
        for (taxon, leaves, roots, poses), (other, a, b, same) in zip(above, below, strict=True):
            self.assertEqual(taxon, other)
            self.assertIs(leaves, a)
            self.assertIs(roots, b)
            np.testing.assert_array_equal(poses, same)
            # Reprojecting a subset can round by one ULP before subtracting the datum.
            np.testing.assert_allclose(
                poses[:, 2], body.heights(source, poses[:, :2]),
                rtol=0, atol=np.spacing(source.datum),
            )
            for part, sign in ((leaves, 1), (roots, -1)):
                for mesh in part.values():
                    vertices, _ = scatter_mesh(mesh, poses[:, :3], poses[:, 3], poses[:, 4])
                    self.assertTrue(shapely.contains_xy(habitat, *vertices[:, :2].T).all())
                    offset = sign * (vertices[:, 2] - body.heights(source, vertices[:, :2]))
                    self.assertGreater(offset.max(), 0.04)
                    self.assertGreaterEqual(offset.min(), -2e-6)

    def test_rock_algae_follow_supported_bed_and_leave_unavailable_cells_bare(self):
        source = SimpleNamespace(
            lat=-41.29, lon=174.83, metres=np.array([83500, 111100]), datum=0,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(-41.29, 174.83, 25, 14)
            ],
        )
        body = WaterBody(shapely.box(-10, -10, 10, 10), 0, water_class="ocean")
        bed = (
            np.array([[-10, -10, -2.2], [10, -10, -2.2], [-10, 10, -2.4], [10, 10, -2.4]]),
            np.array([[0, 1, 2], [2, 1, 3]]),
        )
        form = AquaticForm(maschalocarpum.TAXON_ID, (0.45, 4.8), 9)

        def cover(xy):
            return (xy[:, 0] < 0) & (np.abs(xy[:, 1]) > 1.0)

        def query(eye, support, optics=DEFAULT_OPTICS):
            return list(aquatic_batches(
                source, body, bed, shapely.Polygon(), np.array([-1.0, 0.0]), 2083,
                (form,), optics, rock_cover=support, view_projection=(eye, 808),
            ))

        self.assertEqual(query(-1.8, None), [])
        near, far = query(-1.8, cover), query(25, cover)
        points = np.concatenate([poses for _, _, poses in near])
        self.assertGreater(len(points), 20)
        self.assertTrue(cover(points[:, :2]).all())
        np.testing.assert_allclose(points[:, 2], surface_elevations(bed, points[:, :2]))
        self.assertEqual(
            set(map(tuple, points)),
            {tuple(row) for _, _, poses in far for row in poses},
        )
        self.assertTrue(any(name.endswith(" distant") for name, _, _ in far))
        for _, geometry, _ in near:
            self.assertIn(maschalocarpum.STIPE, geometry)
            self.assertIn(maschalocarpum.BLADE, geometry)

        # Keep green attenuation (used for placement) fixed while changing the
        # strongest surviving channel used by the detail selector.
        clear = WaterOptics((0.95, 0.60, 0.10), DEFAULT_OPTICS.scatter)
        clearer = query(-1.8, cover, clear)
        self.assertEqual(
            set(map(tuple, points)),
            {tuple(row) for _, _, poses in clearer for row in poses},
        )
        def count_detail(batches):
            return sum(
                len(rows) for name, _, rows in batches if not name.endswith(" distant")
            )

        self.assertGreater(count_detail(clearer), count_detail(near))
        for fine, coarse in zip(form.variants, form.distant_variants, strict=True):
            self.assertLess(
                sum(len(faces) for _, faces in coarse.values()),
                0.4 * sum(len(faces) for _, faces in fine.values()),
            )

    def test_dense_queries_partition_on_cells_without_moving_shoots(self):
        lower, upper = np.array([0.3, 0.1]), np.array([8.7, 2.5])
        plan = GroundCoverPlan(2083, density_m2=450, cell_m=2)
        evaluate = GroundCoverPlan.sites
        expected = evaluate(plan, lower, upper)

        def small_query(plan, low, high, **kwargs):
            if high[0] - low[0] <= 5:
                return evaluate(plan, low, high, **kwargs)
            return None

        with patch.object(GroundCoverPlan, "sites", small_query):
            halves = list(bounded_sites(plan, lower, upper))
        self.assertEqual(len(halves), 2)
        for key in ("xy", "marks", "ids"):
            np.testing.assert_array_equal(
                np.concatenate([batch[key] for batch in halves]), expected[key]
            )

    def test_real_tile_scatter_follows_bed_and_keeps_overlap_and_exclusions(self):
        lat, lon = 48.226, 16.507
        source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=np.array([74300, 111180]),
            datum=150,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 65, 14)
            ],
        )
        extent = shapely.box(-55, -55, 55, 55)
        body = WaterBody(shapely.box(-17, -50, 50, 50), 0, water_class="pond")
        ((_, bed),) = inferred_beds(source, (body,), extent)
        protected = shapely.box(-13, -2, 7, 2)
        form = AquaticForm("milfoil", (0.40, 4.0), 17)

        def query(centre, zones=(), rooted_habitat=None):
            batches = list(
                aquatic_batches(
                    source,
                    body,
                    bed,
                    protected,
                    centre,
                    2083,
                    (form,),
                    DEFAULT_OPTICS,
                    cover_zones=zones,
                    rooted_habitat=rooted_habitat,
                )
            )
            self.assertTrue(batches)
            for _, geometry, plants in batches:
                vertices = np.concatenate(
                    [
                        scatter_mesh(mesh, plants[:, :3], plants[:, 3], plants[:, 4])[0]
                        for mesh in geometry.values()
                    ]
                )
                self.assertFalse(
                    shapely.intersects_xy(protected, *vertices[:, :2].T).any()
                )
                self.assertTrue(
                    shapely.contains_xy(body.footprint, *vertices[:, :2].T).all()
                )
                self.assertTrue(
                    (
                        vertices[:, 2]
                        <= body.heights(source, vertices[:, :2]) - SURFACE_GAP_M + 0.001
                    ).all()
                )
            return np.concatenate([plants[:, :3] for _, _, plants in batches])

        a, b = np.array([-8.0, -3.0]), np.array([-6.0, 1.0])
        first, second = query(a), query(b)
        self.assertGreater(len(first), 20)
        z = surface_elevations(bed, first[:, :2])
        np.testing.assert_allclose(first[:, 2], z, atol=1e-10, rtol=0)
        depth = body.heights(source, first[:, :2]) - z
        self.assertTrue(((depth > form.depth[0]) & (depth < form.depth[1])).all())
        common_a = first[np.linalg.norm(first[:, :2] - b, axis=1) < REACH_M]
        common_b = second[np.linalg.norm(second[:, :2] - a, axis=1) < REACH_M]
        self.assertEqual(set(map(tuple, common_a)), set(map(tuple, common_b)))

        local_zone = shapely.box(-14, 2.5, 4, 22)
        geographic = np.asarray(local_zone.exterior.coords) / source.metres + [lon, lat]
        zone = CoverZone(tuple(map(tuple, geographic)), 0, 2.5)
        reduced = query(a, (zone,))
        self.assertTrue(shapely.contains_xy(local_zone, *first[:, :2].T).any())
        self.assertFalse(shapely.contains_xy(local_zone, *reduced[:, :2].T).any())
        marks = set(map(tuple, first))
        self.assertLess(set(map(tuple, reduced)), marks)
        outside = shapely.distance(local_zone, shapely.points(first[:, :2])) > 2.51
        self.assertLessEqual(set(map(tuple, first[outside])), set(map(tuple, reduced)))

        habitat = CoverZone(tuple(map(tuple, geographic)), 1, 2.5)
        for centre in (a, b):
            retained = query(centre, rooted_habitat=habitat)
            self.assertTrue(shapely.contains_xy(local_zone, *retained[:, :2].T).all())
            within_both = (
                (np.linalg.norm(retained[:, :2] - a, axis=1) < REACH_M)
                & (np.linalg.norm(retained[:, :2] - b, axis=1) < REACH_M)
            )
            if centre is a:
                matched = set(map(tuple, retained[within_both]))
            else:
                self.assertEqual(matched, set(map(tuple, retained[within_both])))

    def test_tropical_seagrass_canopies_keep_height_when_fine_geometry_is_dropped(self):
        for name in ("serrated ribbon seagrass", "noodle seagrass"):
            for variant in range(6):
                with self.subTest(name=name, variant=variant):
                    fine, fine_faces = submerged_shoot(name, variant)[name]
                    coarse, coarse_faces = submerged_shoot(name, variant, detailed=False)[name]
                    self.assertLess(len(coarse_faces), 0.35 * len(fine_faces))
                    self.assertGreaterEqual(np.min(fine[:, 2]), -0.002)
                    self.assertLess(np.min(np.abs(fine[:, 2])), 1e-6)
                    self.assertGreater(np.max(fine[:, 2]), 0.08)
                    self.assertAlmostEqual(np.max(fine[:, 2]), np.max(coarse[:, 2]), delta=0.005)
                    areas = []
                    for vertices, faces in ((fine, fine_faces), (coarse, coarse_faces)):
                        plan = shapely.polygons(vertices[faces, :2])
                        areas.append(shapely.union_all(plan[shapely.area(plan) > 1e-10]).area)
                    self.assertGreater(areas[1], 0.83 * areas[0])
                    self.assertLess(areas[1], 1.17 * areas[0])

    def test_seagrass_detail_follows_eye_height_without_scattering_new_roots(self):
        lat, lon = -22.662, 167.444
        source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=np.array([102776, 110739]),
            datum=0,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 25, 14)
            ],
        )
        body = WaterBody(shapely.box(-8, -8, 8, 8), 0, water_class="ocean")
        bed = (
            np.array([[-8, -8, -3], [8, -8, -3], [-8, 8, -3], [8, 8, -3]]),
            np.array([[0, 1, 2], [2, 1, 3]]),
        )
        forms = (AquaticForm("serrated ribbon seagrass", (2.0, 7.0), 60),)

        def query(eye_z):
            return tuple(aquatic_batches(
                source, body, bed, shapely.Polygon(), np.zeros(2), 2083,
                forms, DEFAULT_OPTICS, cover=lambda xy: np.ones(len(xy)),
                reach_m=4, view_projection=(eye_z, 808),
            ))

        close, high = query(-2.75), query(6)
        self.assertTrue(any(not label.endswith(" distant") for label, _, _ in close))
        self.assertTrue(high and all(label.endswith(" distant") for label, _, _ in high))
        a = {tuple(row) for _, _, poses in close for row in poses}
        b = {tuple(row) for _, _, poses in high for row in poses}
        self.assertEqual(a, b)

    def test_stonewort_distance_mesh_keeps_the_same_stems_and_whorls(self):
        for variant in range(6):
            near = submerged_shoot("stonewort", variant)
            far = submerged_shoot("stonewort", variant, detailed=False)
            np.testing.assert_array_equal(
                near["submerged stems"][0], far["submerged stems"][0]
            )
            np.testing.assert_array_equal(
                near["submerged stems"][1], far["submerged stems"][1]
            )
            self.assertLess(len(far["stonewort"][1]), len(near["stonewort"][1]))
            self.assertLessEqual(
                set(map(tuple, far["stonewort"][0])),
                set(map(tuple, near["stonewort"][0])),
            )


class WaterlinePlantsTest(TestCase):
    def test_cattails_use_the_fitted_bank_and_bed_and_keep_the_route_clear(self):
        source = SimpleNamespace(lat=0., lon=0., datum=0., metres=np.array([111319.49, 110574.28]))
        outline = ((-11., -7.), (11., -7.), (11., 7.), (-11., 7.))
        stand = WaterlineStand(
            domingensis.TAXON_ID,
            tuple(map(tuple, np.asarray(outline) / source.metres)),
            (0., 0.65), 5.4,
        )
        body = WaterBody(shapely.box(0, -8, 12, 8), 0., water_class="lake")
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        bank = (np.array([[-12., -8., .4], [0., -8., .4], [0., 8., .4], [-12., 8., .4]]), faces)
        bed = (np.array([[0., -8., -.35], [12., -8., -.35], [12., 8., -.35], [0., 8., -.35]]), faces)
        eye = np.array([111., 0.])
        excluded = shapely.box(-8., -2., -6., 2.)
        sites = np.array([[-7., 0.], [-3., 0.], [4., 0.]])
        marks = np.broadcast_to([0., .26, 0.], (3, 3))

        def sample(_source, _eye, reach, _seed, *, density, cell_size, footprint):
            self.assertGreater(reach, WATERLINE_REACH_M)
            self.assertEqual(density, stand.shoots_per_m2)
            self.assertEqual(cell_size, 4)
            keep = shapely.intersects_xy(footprint, *sites.T)
            yield sites[keep], marks[keep]

        with patch("outshine.vegetation.waterline_plants.tile_sites", sample):
            above, below = waterline_meshes(
                source, body, bed, excluded, eye, 17, (stand,), bank=bank,
            )
            instanced, instanced_bed = waterline_meshes(
                source, body, bed, excluded, eye, 17, (stand,), bank=bank, instance_dry=True,
            )
            moved, moved_bed = waterline_meshes(
                source, body, bed, excluded, eye + [2., 0.], 17, (stand,), bank=bank,
                instance_dry=True,
            )
        aerial = np.asarray(above[domingensis.LEAF][0])
        submerged = np.asarray(below[domingensis.LEAF][0])
        self.assertTrue((aerial[:, 0] > -5).all())
        self.assertGreater(aerial[aerial[:, 0] < 0, 2].min(), 0.399)
        self.assertAlmostEqual(submerged[:, 2].min(), -0.35)
        level = body.heights(source, sites[[-1]])[0]
        waterline_above = aerial[(aerial[:, 0] > 0) & (aerial[:, 2] == level)]
        waterline_below = submerged[submerged[:, 2] == level]
        self.assertGreater(len(waterline_above), 2)
        np.testing.assert_array_equal(
            np.unique(waterline_above, axis=0), np.unique(waterline_below, axis=0),
        )
        [(_, dry, poses)] = instanced.batches()
        [(_, moved_dry, moved_poses)] = moved.batches()
        self.assertIs(dry, moved_dry)
        np.testing.assert_array_equal(poses, moved_poses)
        np.testing.assert_array_equal(moved_bed[domingensis.LEAF][0], submerged)
        fitted = np.asarray(instanced[domingensis.LEAF][0])
        self.assertTrue((fitted[:, 0] > 0).all())
        np.testing.assert_array_equal(fitted, aerial[aerial[:, 0] > 0])
        np.testing.assert_array_equal(instanced_bed[domingensis.LEAF][0], submerged)
        dry_vertices, dry_faces = scatter_mesh(dry[domingensis.LEAF], poses[:, :3], poses[:, 3], poses[:, 4])
        np.testing.assert_allclose(dry_vertices, aerial[aerial[:, 0] < 0], atol=2e-7)
        self.assertEqual(len(dry_faces) + len(instanced[domingensis.LEAF][1]), len(above[domingensis.LEAF][1]))

    def test_cattail_separates_the_two_spikes_on_the_same_culm(self):
        meshes, _ = domingensis.tuft(6, True)
        female, male = (meshes[name][0] for name in (domingensis.FEMALE, domingensis.MALE))
        self.assertAlmostEqual(male[:, 2].min() - female[:, 2].max(), .025)
        np.testing.assert_allclose(female[:, :2].mean(axis=0), male[:, :2].mean(axis=0))

    def test_cattail_detail_levels_preserve_the_same_blades(self):
        for variant in range(domingensis.VARIANTS):
            fine, _ = domingensis.tuft(variant, True)
            coarse, _ = domingensis.tuft(variant, False)
            for name in (domingensis.LEAF, domingensis.LITTER):
                fine_points, fine_faces = fine[name]
                coarse_points, coarse_faces = coarse[name]
                self.assertLess(len(coarse_faces), len(fine_faces))
                self.assertLessEqual(set(map(tuple, coarse_points)), set(map(tuple, fine_points)))

    def test_bank_saltgrass_stays_exposed_and_leaves_cover_when_geometry_fades(self):
        outline = np.array([[-10., -7.], [10., -7.], [10., 7.], [-10., 7.]])
        ring = outline / self.source.metres + [self.source.lon, self.source.lat]
        stand = WaterlineStand(spicata.TAXON_ID, tuple(map(tuple, ring)), (0., .08), 5.9, .05)
        body = WaterBody(shapely.box(0, -8, 12, 8), 0., water_class="lake")
        bank = shapely.box(-12, -8, 0, 8)
        vertices = np.c_[np.asarray(bank.exterior.coords)[:4], np.full(4, .3)]
        support = vertices, np.array([[0, 1, 2], [0, 2, 3]])
        sites = np.array([[-4., 0.], [4., 0.]])
        marks = np.broadcast_to([0., .5, 0.], (2, 3))

        def sample(*_, footprint, **_parameters):
            available = shapely.intersects_xy(footprint, *sites.T)
            yield sites[available], marks[available]

        with patch("outshine.vegetation.waterline_plants.tile_sites", sample):
            above, below = waterline_meshes(
                self.source, body, self.bed, shapely.Polygon(), np.zeros(2), 37, (stand,),
                bank=support,
            )
        self.assertFalse(below)
        self.assertLess(np.asarray(above[spicata.GREEN][0])[:, 0].max(), 0.)
        available = (self.source, (stand,), body.footprint, shapely.Polygon())
        near = emergent_bank_cover(*available, np.zeros(2), 37)
        far = emergent_bank_cover(*available, np.array([100., 0.]), 37)
        self.assertEqual(near.transform, far.transform)
        self.assertGreater(far.pixels[..., 3].max(), 3 * int(near.pixels[..., 3].max()))
        start, _, inverse_width, _ = far.transform
        longitude = start + (np.arange(far.pixels.shape[1]) + 0.5) / (
            inverse_width * far.pixels.shape[1]
        )
        self.assertFalse(far.pixels[:, (longitude >= 0.) & (longitude < 12.), 3].any())

    def test_mapped_understory_inherits_the_envelope_and_covers_the_ground(self):
        ring = ((16.506, 48.225), (16.508, 48.225), (16.508, 48.227), (16.506, 48.227))
        opening = ((16.5065, 48.2255), (16.507, 48.2255), (16.507, 48.226), (16.5065, 48.226))
        profiles = aquatic_profiles(({
            "water_class": "lake", "source_id": "34",
            "waterline_stands": [{
                "form": domingensis.TAXON_ID, "lon_lat": ring,
                "holes": [opening],
                "depth_m": (0., .7), "shoots_per_m2": 5.,
                "understory": [{
                    "form": vaginatum.TAXON_ID, "depth_m": (0., .08), "shoots_per_m2": 6.,
                }],
            }],
        },))
        parent, grass = profiles["lake", "34"].waterline_stands
        self.assertEqual(grass.lon_lat, parent.lon_lat)
        supports = [stand.local_polygon(self.source) for stand in (parent, grass)]
        self.assertTrue(supports[0].equals(supports[1]))
        self.assertEqual(len(supports[0].interiors), 1)
        self.assertFalse(grass.banks.flooded)
        cover = emergent_bank_cover(
            self.source, (grass,), shapely.Polygon(), shapely.Polygon(), np.zeros(2), 73,
        )
        self.assertGreater(cover.pixels[..., 3].max(), 170)
        centre = shapely.Polygon(supports[0].interiors[0]).centroid
        east, north, inverse_width, inverse_height = cover.transform
        height, width = cover.pixels.shape[:2]
        column = int((centre.x - east) * inverse_width * width)
        row = int((centre.y - north) * inverse_height * height)
        self.assertEqual(cover.pixels[row, column, 3], 0)

    def test_bank_reflectance_extends_under_fitted_shoulders_with_roots_reserved(self):
        box = shapely.box
        body = WaterBody(box(10., -30., 35., 30.), 0., water_class="lake", source_id="34")
        route = box(-2.5, -25., 2.5, 25.)
        building = box(-6., 0., 5., 8.)
        boulder = box(-3., -9., 3., -5.)
        paved = box(-24., -4., -15., 4.)
        outline = np.asarray(box(-25., -25., 25., 25.).exterior.coords) / self.source.metres
        ring = outline + [self.source.lon, self.source.lat]
        profile = aquatic_profiles(({
            "water_class": "lake", "source_id": "34",
            "waterline_stands": [{
                "form": vaginatum.TAXON_ID, "lon_lat": ring,
                "depth_m": (0., .08), "shoots_per_m2": 6.,
            }],
        },))
        view = AquaticView(
            source=self.source, domain=box(-30., -30., 30., 30.), water_plan=(body,),
            mapped_lagoons={}, surface=None, mineral_shore=None, coastal_survey=None,
            aquatic_profiles=profile, rocky_habitats={}, water_optics={}, submerged=None,
            shore_exclusion=shapely.union_all((route, building, paved)), plant_exclusion=boulder,
            eye=np.array([0., 0., 2.]), focal=900., canopy_seed=19,
            land=SimpleNamespace(support=SupportProducts(
                trail_footprint=route.difference(building),
                trail_shoulders={OPEN_SOIL_FOOTPATH: None},
            )),
        )
        cover = view.emergent_bank_cover
        x, y, sx, sy = cover.transform
        height, width = cover.pixels.shape[:2]
        points = np.array([[0., -14.], [0., 4.], [0., -7.], [-20., 0.], [17., 0.]])
        col, row = np.floor((points - [x, y]) * [sx * width, sy * height]).astype(int).T
        alpha = cover.pixels[row, col, 3]
        self.assertIn(OPEN_SOIL_FOOTPATH, cover.materials)
        self.assertNotIn("sidewalk", cover.materials)
        self.assertGreater(alpha[0], 0)
        self.assertFalse(alpha[1:].any())
        self.assertTrue(view.aquatic_exclusion.contains(shapely.Point(points[0])))

    def setUp(self):
        lat, lon = 48.226, 16.507
        self.source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=np.array([74300, 111180]),
            datum=150,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 65, 14)
            ],
        )
        extent = shapely.box(-33, -30, 33, 30)
        xy = np.asarray(extent.exterior.coords)[:4]
        self.bed = (
            np.column_stack((xy, -0.98 + 0.005 * xy[:, 0])),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        self.body = WaterBody(extent, 0, water_class="pond")
        self.exclusion = shapely.box(-8, -3, -1, 8)
        self.zone = shapely.box(-31, -27, 31, 27)

    def plants(self, name, eye):
        geo = np.asarray(self.zone.exterior.coords) / self.source.metres + [
            self.source.lon,
            self.source.lat,
        ]
        stand = WaterlineStand(name, tuple(map(tuple, geo)), (0.1, 2.1), 4)
        above, below = waterline_meshes(
            self.source, self.body, self.bed, self.exclusion, eye, 2083, (stand,)
        )
        habitat = self.body.footprint.difference(self.exclusion)
        for part in (above, below):
            for vertices, _ in part.values():
                self.assertTrue(
                    shapely.contains_xy(habitat, *np.asarray(vertices)[:, :2].T).all()
                )
        return above, below

    def test_lily_roots_and_floating_leaves_keep_contact_in_overlapping_queries(self):
        first, second = np.array([-3.0, 0.0]), np.array([1.3, -2.0])

        def roots(eye):
            above, below = self.plants("water lily", eye)
            petioles = (
                np.asarray(below["lily petiole"][0]).reshape(-1, 9, 6, 3).mean(axis=2)
            )
            roots, tips = petioles[:, 0], petioles[:, -1]
            self.assertGreater(len(roots), 30)
            np.testing.assert_allclose(
                roots[:, 2],
                indexed_surface_elevations(self.bed)(roots[:, :2]),
                atol=1e-10,
            )
            surface = self.body.heights(self.source, tips[:, :2])
            np.testing.assert_allclose(tips[:, 2], surface, atol=1e-5)
            dry = np.asarray(above["lily petiole"][0]).reshape(-1, 2, 6, 3).mean(axis=2)
            wet = np.asarray(below["water lily underside"][0]).reshape(
                len(roots), -1, 3
            )
            np.testing.assert_allclose(dry[:, 0], tips, atol=1e-10)
            np.testing.assert_allclose(
                wet[:, 0], tips - [0, 0, LEAF_DRAFT_M], atol=1e-10
            )
            return roots

        a, b = roots(first), roots(second)
        a = a[np.linalg.norm(a[:, :2] - second, axis=1) < WATERLINE_REACH_M]
        b = b[np.linalg.norm(b[:, :2] - first, axis=1) < WATERLINE_REACH_M]
        self.assertEqual(set(map(tuple, a)), set(map(tuple, b)))

    def test_bulrush_keeps_submerged_and_emergent_stems_in_the_same_stand(self):
        above, below = self.plants("lake bulrush", np.array([1.0, 0.0]))
        dry = np.asarray(above["bulrush culm"][0]).reshape(-1, 7, 6, 3)
        wet = np.asarray(below["bulrush culm"][0]).reshape(-1, 7, 6, 3)
        self.assertGreater(len(wet), len(dry))
        self.assertGreater(len(dry), 20)
        self.assertTrue(above["bulrush spikelets"][1])
        roots = wet[:, 0].mean(axis=1)
        np.testing.assert_allclose(
            roots[:, 2], indexed_surface_elevations(self.bed)(roots[:, :2]), atol=1e-10
        )
        surface = set(map(tuple, np.round(wet[:, -1].reshape(-1, 3), 10)))
        self.assertLessEqual(
            set(map(tuple, np.round(dry[:, 0].reshape(-1, 3), 10))), surface
        )

    def test_gomphrena_stems_join_at_waterline_and_root_on_the_fitted_bed(self):
        vertices, faces = self.bed
        self.bed = vertices + [0, 0, 0.58], faces
        self.zone = shapely.box(-8, -5, 8, 5)
        sample = indexed_surface_elevations(self.bed)
        roots = []
        collars = 0

        def witnessed(above, below, root, bed, depth, size, heading, clearance):
            nonlocal collars
            before = [len(part.get(elegans.STEM, ((), ()))[0]) for part in (above, below)]
            elegans.shoot(above, below, root, bed, depth, size, heading, clearance)
            if len(above.get(elegans.STEM, ((), ()))[0]) == before[0]:
                return
            roots.append([*root, bed])
            cuts = []
            for part, first in zip((above, below), before, strict=True):
                stems = np.asarray(part[elegans.STEM][0][first:])
                at_surface = np.isclose(stems[:, 2], bed + depth, atol=1e-10, rtol=0)
                cuts.append(np.unique(np.round(stems[at_surface], 9), axis=0))
            np.testing.assert_array_equal(*cuts)
            collars += len(cuts[0]) > 4

        with patch.dict(WATERLINE_SHOOTS, {elegans.TAXON_ID: witnessed}):
            above, below = self.plants(elegans.TAXON_ID, np.array([1.0, 0.0]))
        roots = np.asarray(roots)
        self.assertGreater(len(roots), 20)
        self.assertEqual(collars, len(roots))
        np.testing.assert_allclose(roots[:, 2], sample(roots[:, :2]), atol=1e-10, rtol=0)
        for part, sign in ((above, 1), (below, -1)):
            self.assertIn(elegans.STEM, part)
            self.assertLessEqual(part.keys(), PLANT_MATERIALS.keys())
            stems = np.asarray(part[elegans.STEM][0])
            offset = stems[:, 2] - self.body.heights(self.source, stems[:, :2])
            self.assertTrue((sign * offset > -2e-5).all())
        self.assertIn(elegans.LEAF, above)

    def test_camalote_roots_in_the_bed_and_joins_petioles_at_the_surface(self):
        above, below = self.plants(azurea.TAXON_ID, np.array([1.0, 0.0]))
        stems = np.asarray(below[azurea.STEM][0]).reshape(-1, 5, 5, 3)
        dry = np.asarray(above[azurea.PETIOLE][0]).reshape(-1, 3, 5, 3)
        wet = np.asarray(below[azurea.PETIOLE][0]).reshape(-1, 2, 5, 3)
        self.assertGreater(len(stems), 20)
        self.assertEqual(len(dry), 2 * len(stems))
        roots = stems[:, 0].mean(axis=1)
        np.testing.assert_allclose(
            roots[:, 2], indexed_surface_elevations(self.bed)(roots[:, :2]), atol=1e-10
        )
        np.testing.assert_array_equal(dry[:, 0], wet[:, -1])
        collars = dry[:, 0].mean(axis=1)
        np.testing.assert_allclose(
            collars[:, 2], self.body.heights(self.source, collars[:, :2]), atol=1e-5
        )
        upper = np.concatenate((above[azurea.LEAF][0], above[azurea.YOUNG_LEAF][0]))
        lower = np.asarray(below[azurea.SUBMERGED_LEAF][0])
        self.assertTrue(
            np.all(upper[:, 2] > self.body.heights(self.source, upper[:, :2]))
        )
        self.assertTrue(
            np.all(lower[:, 2] < self.body.heights(self.source, lower[:, :2]))
        )

    def test_junco_culms_keep_full_bed_to_air_contact_across_the_split(self):
        above, below = self.plants(californicus.TAXON_ID, np.array([1.0, 0.0]))
        dry = np.asarray(above[californicus.CULM][0]).reshape(-1, 7, 6, 3)
        wet = np.asarray(below[californicus.CULM][0]).reshape(-1, 5, 6, 3)
        self.assertGreater(len(wet), 20)
        self.assertTrue(above[californicus.PANICLE][1])
        self.assertNotIn(californicus.PANICLE, below)
        roots = wet[:, 0].mean(axis=1)
        np.testing.assert_allclose(
            roots[:, 2], indexed_surface_elevations(self.bed)(roots[:, :2]), atol=1e-10
        )
        np.testing.assert_array_equal(dry[:, 0], wet[:, -1])
        collars = dry[:, 0].mean(axis=1)
        np.testing.assert_allclose(
            collars[:, 2], self.body.heights(self.source, collars[:, :2]), atol=1e-5
        )
        height = dry[:, -1, :, 2].mean(axis=1) - roots[:, 2]
        self.assertTrue(np.all((height >= 1.1) & (height < 2.0)))

    def test_mapped_totora_stature_reaches_the_air_from_a_deeper_bed(self):
        vertices, faces = self.bed
        self.bed = vertices - [0, 0, 2.0], faces
        zone = shapely.box(-4, -4, 4, 4)
        footprint = np.asarray(zone.exterior.coords) / self.source.metres + [
            self.source.lon, self.source.lat
        ]
        recipe = {
            "form": californicus.TAXON_ID,
            "lon_lat": footprint.tolist(),
            "depth_m": [2.5, 4.5],
            "shoots_per_m2": 8,
            "emergent_height_m": [0.75, 1.9],
            "senescent_fraction": 0.42,
        }
        row = {"water_class": "pond", "source_id": "lake", "waterline_stands": [recipe]}
        profile = aquatic_profiles((row,))["pond", "lake"]
        above, below = waterline_meshes(
            self.source, self.body, self.bed, self.exclusion,
            np.zeros(2), 2083, profile.waterline_stands,
        )
        compact_above, compact_below = waterline_meshes(
            self.source, self.body, self.bed, self.exclusion,
            np.zeros(2), 2083, profile.waterline_stands, focal_px=1,
        )
        self.assertLess(
            len(compact_above[californicus.PANICLE][1]), len(above[californicus.PANICLE][1])
        )
        sample = indexed_surface_elevations(self.bed)
        for material in (californicus.CULM, californicus.SENESCENT_CULM):
            self.assertEqual(above[material], compact_above[material])
            self.assertEqual(below[material], compact_below[material])
            dry = np.asarray(above[material][0]).reshape(-1, 7, 6, 3)
            wet = np.asarray(below[material][0]).reshape(-1, 5, 6, 3)
            roots = wet[:, 0].mean(axis=1)
            self.assertGreater(len(roots), 30)
            np.testing.assert_allclose(roots[:, 2], sample(roots[:, :2]), atol=1e-10)
            np.testing.assert_array_equal(dry[:, 0], wet[:, -1])
            surface = self.body.heights(self.source, roots[:, :2])
            np.testing.assert_allclose(dry[:, 0, :, 2].mean(axis=1), surface, atol=1e-10)
            emerged = dry[:, -1, :, 2].mean(axis=1) - surface
            self.assertTrue(np.all((emerged >= 0.75) & (emerged <= 1.9)))

    def test_shallow_refraction_keeps_stems_and_uses_the_surface_leaf_silhouette(self):
        triangle = np.array(
            [[0.0, 0.0, -0.004], [0.1, 0.0, -0.004], [0.1, 0.1, -0.004]]
        )
        faces = np.array([[0, 1, 2]])
        meshes = (
            ("water lily underside", triangle, faces),
            ("lily petiole", triangle - [0, 0, 0.15], faces),
        )
        world = SimpleNamespace(
            eye=np.array([0.0, 0.0, 0.55]),
            aquatic=SimpleNamespace(
                bed_material=lambda vertices: (BED_MATERIAL, None),
                waterline_geometry={id(self.body): ((), meshes)},
                bed_rock_geometry={},
                bed_plants=lambda body, bed: (),
                floating_roots=lambda *_: (),
            ),
        )
        names = [
            name
            for name, *_ in capture_meshes(
                world, self.body, self.bed, 0.0, np.eye(3), np.array([0.0, 0.0, 1.0])
            )
        ]
        self.assertIn("lily petiole", names)
        self.assertNotIn("water lily underside", names)
