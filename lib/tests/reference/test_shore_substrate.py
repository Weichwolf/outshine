import unittest
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.aeolian_sand import SAND_BED_MATERIALS, SAND_PROFILES
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.materials.ground_detail import surface_detail_scale
from outshine.materials.palette import GROUND_BLENDS, surface_properties
from outshine.rendering.refracted_bed import bed_appearance
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.mineral_surfaces import SALT_ROAD_SURFACE
from outshine.terrain.shingle import SHINGLE
from outshine.vegetation.open_cover import RegionalOpenCover
from outshine.vegetation.restinga_shore import fitted_meshes
from outshine.water.shingle_bed import SHINGLE_BED, shingle_beds
from outshine.water.shore_grade import shore_grade
from outshine.water.shore_substrate import (
    BARE_WIDTH_M,
    damp_soil_shore,
    mineral_shore,
    observed_sandy_beds,
    sandy_beds,
)
from outshine.water.swash import ShoreSwash, SwashProfile, fitted_swashes
from outshine.water.water_surface import WaterBody
from outshine.world.sand_deposits import regional_sand, sand_deposit
from outshine.world.scene import SceneView
from shapely import union_all
from shapely.geometry import Point, Polygon, box


def weights_at(appearance, xy, channels=slice(0, 3)):
    east, north, sx, sy = appearance.transform
    height, width = appearance.pixels.shape[:2]
    x, y = np.floor((np.array(xy) - [east, north]) * [sx * width, sy * height]).astype(
        int
    )
    x, y = np.clip([x, y], 0, [width - 1, height - 1])
    return appearance.pixels[y, x, channels]


class ShoreSubstrateTest(unittest.TestCase):
    def test_repeated_bank_corners_preserve_stacked_heights_and_sample_order(self):
        lake = WaterBody(box(-50, -50, 50, 0), 0, water_class="lake")
        grade = shore_grade((lake,), box(-80, -80, 80, 80), box(8, 1, 12, 4))
        source = SimpleNamespace(lon=0., lat=0., datum=0., metres=np.array([111000, 111000]))
        x = np.linspace(-40., 40., 300)
        low = np.column_stack((x, 3 + np.sin(x), np.ones_like(x)))
        high = low + [0, 0, 6]
        samples = np.vstack((low, high, low + [0, 40, 0]))
        expected = np.concatenate([grade.heights(source, part) for part in np.split(samples, 9)])
        self.assertGreater(expected[300], expected[0])
        order = np.random.default_rng(17).permutation(np.tile(np.arange(len(samples)), 4))
        np.testing.assert_array_equal(grade.heights(source, samples[order]), expected[order])

    def test_bank_grid_matches_full_search_at_islands_and_reach_limits(self):
        lake = Polygon([(-6000, 0), (200, 0), (200, -260), (-5450, -180)])
        water = WaterBody(lake.difference(box(-75, -75, -25, -25)), 0, water_class="lake")
        grade = shore_grade((water,), box(-7000, -400, 400, 400), box(6, -1, 11, 2))
        source = SimpleNamespace(lon=0., lat=0., datum=0., metres=np.array([111000, 111000]))
        xy = np.random.default_rng(82).uniform([-7200, -500], [900, 500], (6000, 2))
        xy[:8] = [(0, 14), (0, 14.000001), (0, 13.999999), (9, 1),
                  (-6000, 0), (214, -100), (-50, -26), (-50, -50)]
        ground = np.column_stack((xy, np.full(len(xy), 5.)))
        expected = np.concatenate([grade.heights(source, part) for part in np.array_split(ground, 12)])
        candidates = grade._bank_rows(xy)
        self.assertLess(len(candidates), len(xy) // 2)
        self.assertTrue({0, 2, 3, 4, 5, 6}.issubset(candidates))
        self.assertLess(expected[6], 5.)
        np.testing.assert_array_equal(grade.heights(source, ground), expected)
        ground[:, 1] += 10000
        np.testing.assert_array_equal(grade.heights(source, ground), ground[:, 2])

    def test_unmapped_soil_dampness_fades_with_distance_and_height(self):
        water = WaterBody(box(-30, -30, 30, 0), 0, water_class="lake", source_id="lake")
        civil = box(6, -1, 11, 2)
        grade = shore_grade((water,), box(-40, -40, 40, 40), civil)
        source = SimpleNamespace(lon=-69.88, lat=-15.88, datum=0, metres=np.array([107000, 111000]))
        shore = damp_soil_shore(grade)
        product = shore.appearance(
            source, np.array([0, 0, 2]), 2226,
            height=lambda xy: np.select(
                [xy[:, 1] < 0, xy[:, 0] < -6], [-np.inf, 0.5], default=0.02 * xy[:, 1],
            ),
        )
        near, damp, dry = (weights_at(product, (0, y))[0] for y in (0.08, 1.2, 3.0))
        self.assertGreater(near, damp)
        self.assertGreater(damp, dry)
        self.assertEqual(dry, 0)
        self.assertEqual(weights_at(product, (8, 0.25))[0], 0)
        self.assertEqual(weights_at(product, (-8, 0.25))[0], 0)
        self.assertEqual(weights_at(product, (0, -0.8))[0], 0)
        self.assertTrue(shore.bare.is_empty)
        self.assertNotIn(CHANNEL_BANK, product.materials)
        self.assertTrue(product.relative_wet)
        self.assertFalse(product.has_film)

    def test_authored_shore_retains_default_dampness_on_other_ground(self):
        mineral = WaterBody(box(-25, -15, -10, 0), 0, water_class="lake", source_id="a")
        ordinary = WaterBody(box(10, -15, 25, 0), 0, water_class="pond", source_id="b")
        grade = shore_grade((mineral, ordinary), box(-35, -25, 35, 20), box(16, 0, 19, 3))
        scene = SimpleNamespace(
            eye=np.array([0, 3, 2]), canopy_seed=2226,
            source=SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0),
            mineral_shore=mineral_shore(grade, {("lake", "a"): "carbonate-gravel"}),
            shore_appearance_reach=76, submerged=None, swashes=(),
            soil_surfaces={"ground": "regional soil"},
        )
        points = np.array([[-35, 0, 0], [35, 0, 0], [35, 4, 0.12], [-35, 4, 0.12]])
        scene.local = MeshBuffers(
            ground=(points, np.array([[0, 1, 3], [3, 1, 2]]))
        )
        scene.local.support = SimpleNamespace(shore=grade)
        damp = SceneView.shore_dampness.func(scene)
        mineral_finish = SceneView.shore_appearance.func(scene)

        self.assertGreater(weights_at(damp, (21, 0.3))[0], 190)
        self.assertGreater(weights_at(damp, (21, 1.1))[0], 0)
        self.assertEqual(weights_at(damp, (21, 3.2))[0], 0)
        self.assertEqual(weights_at(damp, (17, 0.3))[0], 0)
        self.assertIn("regional soil", damp.materials)
        self.assertNotIn("paving", damp.materials)
        self.assertNotIn(SALT_ROAD_SURFACE, damp.materials)
        self.assertTrue(damp.relative_wet)
        self.assertFalse(mineral_finish.relative_wet)
        self.assertGreater(weights_at(mineral_finish, (-18, 2.0))[2], 130)

    def test_shingle_uses_only_the_evidenced_shallow_natural_contact(self):
        ocean = WaterBody(box(-30, -30, 30, 0), 0, water_class="ocean", source_id="shore")
        pond = WaterBody(box(12, 10, 20, 15), 0, water_class="pond", source_id="pool")
        grade = shore_grade((ocean, pond), box(-35, -35, 35, 25), box(-1, -2, 1, 1))
        source = SimpleNamespace(lon=-68., lat=-54., metres=np.array([64000, 111000]), datum=0)
        deposit = SimpleNamespace(apron=box(-7, -1, 7, 2))
        self.assertEqual(shingle_beds(grade, None), {})
        beds = shingle_beds(grade, deposit)
        self.assertEqual(set(beds), {("ocean", "shore")})
        bed = beds["ocean", "shore"]
        weights = bed.sample(source, ocean, np.array([
            (-4, -0.4, -0.2), (-4, -3, -0.2), (-4, -0.4, -1.0),
            (-4, -0.4, -1.8), (0, -0.4, -0.2), (14, -0.4, -0.2),
        ]), 17)
        self.assertGreater(weights[0], max(weights[1:3]))
        self.assertGreater(weights[1], 0)
        self.assertGreater(weights[2], 0)
        np.testing.assert_array_equal(weights[3:], 0)
        wet = bed_appearance(SHINGLE_BED, 0.0, True).cover
        self.assertEqual(wet.recipe, SHINGLE)
        self.assertEqual(wet.scale, surface_detail_scale(SHINGLE, SHINGLE))
        vertices = np.array([[-8, 0, 0], [-4, -4, -1], [-4, 0, 0]], dtype=float)
        faces = np.array([[0, 1, 2]])
        refined = bed.refine(vertices, faces)
        self.assertGreater(len(refined[1]), len(faces))
        np.testing.assert_allclose(refined[0][:, 2], refined[0][:, 1] / 4)
        np.testing.assert_allclose(
            indexed_surface_elevations((vertices, faces))(refined[0][:, :2]), refined[0][:, 2],
        )

    def test_sandy_shore_runners_conform_above_maximum_runup(self):
        lake = WaterBody(box(-20, -20, 20, 0), 0, water_class="lake")
        sand = box(-20, 0, 20, 10)
        source = SimpleNamespace(
            lon=-41.49, lat=-22.21, metres=np.array([103110, 110733]), datum=0,
        )

        def height(xy):
            x, y = xy.T
            return 0.10 * y + 0.02 * x**2

        swash = ShoreSwash(
            SwashProfile(0.19, 3.2, 1.8), lake, lake.footprint.boundary.intersection(sand),
            sand, height, 0,
        )
        # The first runner's anchor is dry, but its leading leaf reaches into runup.
        vertices = np.array([[0, 0, 0], [0, -0.55, 0.02], [0.40, 0, 0.08]])
        roots = np.array([[0, 1.6], [0, 2.8]])
        geometry = {"leaves": (vertices, [[0, 1, 2]])}
        for seconds in (0, 0.9):
            meshes = dict(fitted_meshes(
                geometry, roots, np.zeros(2), np.ones(2), height,
                replace(swash, seconds=seconds), source, 0.004,
            ))
            points, faces = meshes["leaves"]
            np.testing.assert_allclose(points[:, :2], vertices[:, :2] + roots[1])
            np.testing.assert_allclose(
                points[:, 2], height(points[:, :2]) + vertices[:, 2] - 0.004, atol=1e-7,
            )
            np.testing.assert_array_equal(faces, [[0, 1, 2]])

    def test_grazing_view_keeps_local_lagoon_sand_over_a_distant_dune(self):
        dune = box(-410, -700, -375, -650)
        bank = box(-4, -20, 18, 8)
        source = SimpleNamespace(
            lon=0, lat=0, metres=np.ones(2), metric=lambda x, y: np.column_stack((x, y)),
        )
        atlas = SimpleNamespace(
            sand_deposits=lambda _: (("restinga-dune", dune), ("restinga-lagoon", bank)),
            sand_vegetation=lambda _: (),
            sand_tiles={},
        )
        local = box(-30, -30, 30, 30)
        for visible in (local, box(-450, -750, 30, 30)):
            profile, footprint, _ = sand_deposit(atlas, source, (), visible, local=local)
            self.assertEqual(profile, SAND_PROFILES["restinga-lagoon"])
            self.assertTrue(footprint.equals(bank))

    def test_swash_film_follows_solved_sand_and_recedes_with_the_pulse(self):
        sea = WaterBody(box(-30, -20, 30, 0), 0, water_class="ocean")
        pavement = box(4, 0, 8, 2)
        grade = shore_grade((sea,), box(-40, -30, 40, 25), pavement)
        sand = box(-28, 0, 28, 12)
        profile = SAND_PROFILES["quartz-beach"]
        shore = mineral_shore(grade, {}, sand=profile, sand_area=sand)
        source = SimpleNamespace(
            lon=146.3, lat=-39., metres=np.array([86600, 111017]), datum=0,
        )

        def ground(xy):
            x, y = xy.T
            boundary = (10 < x) & (x < 22) & (2 <= y) & (y < 5.4)
            basin = (12 < x) & (x < 20) & (2.8 <= y) & (y < 4.7)
            berm = boundary & ~basin
            return 0.04 * y + 0.8 * berm

        swash = ShoreSwash(
            SwashProfile(0.45, 10, 8), sea, shore.contact,
            sand.difference(pavement), ground, 0,
        )
        eye = np.array([0., 3., 1.])
        peak = shore.appearance(source, eye, 2083, swashes=(swash,))
        low = shore.appearance(source, eye, 2083, swashes=(replace(swash, seconds=4),))
        opposite = shore.appearance(source, eye + [8, 0, 0], 2083, swashes=(swash,))
        self.assertTrue(peak.has_film)
        self.assertFalse(low.has_film)
        self.assertEqual(weights_at(peak, (-12, 3.4), 3), 255)
        self.assertEqual(weights_at(peak, (18, 3.4), 3), 0)
        self.assertEqual(weights_at(peak, (6, 0.8), 3), 0)
        self.assertEqual(weights_at(peak, (-12, -0.1), 3), 255)
        self.assertEqual(weights_at(peak, (-12, -0.8), 3), 0)
        self.assertEqual(weights_at(peak, (-12, 7), 3), 0)
        np.testing.assert_array_equal(
            weights_at(peak, (-12, 3.4), slice(None)),
            weights_at(opposite, (-12, 3.4), slice(None)),
        )

    def test_inferred_lagoon_swash_keeps_broken_foam_on_connected_film(self):
        lake = WaterBody(box(-44, -25, 44, 0), 0, water_class="lake", source_id="bay")
        other = WaterBody(box(-22, 5, 22, 15), 0, water_class="pond", source_id="pool")
        blocked = box(2, 0, 5, 2)
        grade = shore_grade((lake, other), box(-52, -40, 52, 22), blocked)
        sand = box(-42, -1, 42, 6)
        shore = mineral_shore(grade, {}, sand=SAND_PROFILES["restinga-lagoon"], sand_area=sand)
        utc = datetime.fromisoformat("2017-01-18T17:08:13Z")
        recipe = {
            "water_class": "lake", "source_id": "bay", "runup_m": 0.19,
            "reach_m": 3.2, "period_s": 1.8, "phase_spread_rad": 4.1,
            "foam_fraction": 0.78, "phase_utc": "2017-01-18T17:08:13.32Z",
        }
        source = SimpleNamespace(
            lon=-41.4925, lat=-22.20884839, metres=np.array([103110, 110733]), datum=0,
        )
        [swash] = fitted_swashes(grade, shore.contact, sand, lambda xy: 0.06 * xy[:, 1],
                                utc, (recipe,))
        eye = np.array([0., 2., 1.])
        advancing = shore.appearance(source, eye, 2226, swashes=(swash,))
        retreat = shore.appearance(source, eye, 2226, swashes=(replace(swash, seconds=0.8),))
        self.assertTrue(advancing.has_foam)
        self.assertTrue(np.all(advancing.pixels[..., 1] <= advancing.pixels[..., 3]))
        self.assertGreater(advancing.pixels[..., 3].sum(), retreat.pixels[..., 3].sum())
        for point in ((3, 0.3), (-12, -0.6), (0, 4.5)):
            self.assertEqual(weights_at(advancing, point, 3), 0)
            self.assertEqual(weights_at(advancing, point, 1), 0)

    def test_local_seabed_sand_feathers_to_background_sediment(self):
        source = SimpleNamespace(lon=167.44, lat=-22.66, metres=np.array([103000, 111000]))
        boundary = np.asarray(box(-20, -20, 20, 20).exterior.coords)
        beds = sandy_beds(source, [{
            "water_class": "ocean",
            "source_id": "coast",
            "sand_profile": "pale-mixed-beach",
            "transition_m": 10,
            "lon_lat": boundary / source.metres + [source.lon, source.lat],
        }])
        bed = beds["ocean", "coast"]
        weights = bed.blend([[0, 0], [15, 0], [20, 0], [25, 0]])
        np.testing.assert_allclose(weights, [1, 0.5, 0, 0], atol=1e-8)
        _, albedo, _ = surface_properties(GROUND_BLENDS[bed.material])
        self.assertEqual(tuple(albedo), SAND_PROFILES["pale-mixed-beach"].wet)

    def test_observed_sand_deposit_keeps_gaps_and_protected_contacts(self):
        lake = WaterBody(box(-35, -30, 35, 0), 0, water_class="lake", source_id="lake")
        other = WaterBody(box(60, -30, 90, 0), 0, water_class="lake", source_id="other")
        grade = shore_grade((lake, other), box(-90, -90, 90, 90), box(9, -7, 13, -1))
        profile = SAND_PROFILES["granitic-shore"]
        footprint = union_all((box(-30, -16, -5, 9), box(4, -20, 28, 7)))
        beds = observed_sandy_beds(grade, profile, footprint)
        self.assertEqual(tuple(beds), (("lake", "lake"),))
        bed = beds["lake", "lake"]
        samples = np.array([[-16, -3], [-8, -3], [0, -3], [11, -4], [20, -9]])
        np.testing.assert_allclose(bed.blend(samples), [1, 0.5, 0, 0, 1], atol=1e-8)
        self.assertEqual(surface_properties(GROUND_BLENDS[bed.material])[1], profile.wet)

        xy = np.array([[-37.0, 12.0], [31.0, 12.0], [-37.0, -25.0], [31.0, -25.0]])
        vertices = np.column_stack((xy, 0.2 * xy[:, 0]))
        faces = np.array([[0, 1, 2], [1, 3, 2]])
        parts = list(regional_sand(
            "grass", vertices, faces, footprint, profile.sand,
            observed_surfaces=profile.margin_surfaces,
        ))
        self.assertEqual({name for name, _, _ in parts}, {profile.sand, "grass"})
        for _, positions, _ in parts:
            np.testing.assert_allclose(positions[:, 2], 0.2 * positions[:, 0], atol=1e-7)

    def test_observed_bed_retains_metric_shore_contacts_without_roundtrip(self):
        lake = WaterBody(box(0, -30, 40, 0), 0, water_class="lake", source_id="lake")
        protected = box(1e-10, -15, 10, -3)
        grade = shore_grade((lake,), box(-10, -35, 45, 10), protected)
        footprint = box(0, -22, 34, 4)
        beds = observed_sandy_beds(grade, SAND_PROFILES["granitic-shore"], footprint)
        bed = beds["lake", "lake"]
        self.assertEqual(bed.footprint, footprint.difference(protected))
        np.testing.assert_allclose(bed.blend([[5, -8], [20, -12]]), [0, 1])

    def test_aerial_sand_mask_covers_distant_coast_and_respects_solved_routes(self):
        water = WaterBody(box(-35, -30, 15, 0), 0, water_class="ocean")
        grade = shore_grade((water,), box(-160, -140, 160, 140), box(6, -3, 11, 3))
        profile = SAND_PROFILES["pale-mixed-beach"]
        shore = mineral_shore(grade, {}, sand=profile, sand_area=box(-30, 0, 14, 8))
        source = SimpleNamespace(
            lon=55.827, lat=-4.37, metres=np.array([111000, 111132]), features=[]
        )
        eye = np.array([0, -97, 83])
        self.assertIsNone(shore.appearance(source, eye, 2083))
        aerial = shore.appearance(source, eye, 2083, view_reach_m=166)
        self.assertGreater(weights_at(aerial, (-15, 0.1))[0], 220)
        self.assertGreater(weights_at(aerial, (-15, 1.2))[0], 35)
        self.assertEqual(weights_at(aerial, (-15, 4.0))[0], 0)
        np.testing.assert_array_equal(weights_at(aerial, (8, 1)), [0, 0, 0])

    def test_wet_sand_varies_only_at_mapped_sandy_water_contacts(self):
        water = WaterBody(box(-35, -30, 15, 0), 0, water_class="pond")
        grade = shore_grade((water,), box(-90, -90, 90, 90), box(6, -3, 11, 3))
        mapped = box(-30, 0, 14, 8)
        profile = SAND_PROFILES["restinga-dune"]
        shore = mineral_shore(grade, {}, sand=profile, sand_area=mapped)
        source = SimpleNamespace(
            lon=-42.87, lat=-2.60, metres=np.array([111204, 111132]), features=[]
        )
        product = shore.appearance(source, np.array([0, 3, 1.7]), 2083)
        self.assertEqual(product.materials, {profile.sand})
        self.assertNotIn(GROUND_BLENDS[profile.sand], product.materials)
        self.assertEqual(product.wet[0], profile.wet)
        self.assertTrue(shore.bare.is_empty)
        self.assertGreater(weights_at(product, (-15, 0.1))[0], 220)
        self.assertGreater(weights_at(product, (-15, 1.2))[0], 35)
        self.assertEqual(weights_at(product, (-15, 3.8))[0], 0)
        np.testing.assert_array_equal(weights_at(product, (8, 1)), [0, 0, 0])
        self.assertFalse(product.pixels[..., 1:3].any())

        vertices = np.array([[-15, -1, 0], [-15, -6, 0], [-15, -12, 0], [8, -1, 0]])
        submerged = shore.submerged_sand(water, vertices)
        self.assertEqual(submerged[0], 1)
        self.assertGreater(submerged[1], 0)
        self.assertLess(submerged[1], submerged[0])
        np.testing.assert_array_equal(submerged[2:], 0)
        unrelated = WaterBody(box(35, -30, 75, 0), 0, water_class="pond")
        self.assertIsNone(shore.submerged_sand(unrelated, vertices))
        _, reflectance, _ = surface_properties(
            GROUND_BLENDS[SAND_BED_MATERIALS[profile.sand]]
        )
        self.assertEqual(tuple(reflectance), profile.wet)

    def test_independently_mapped_quartz_sand_joins_the_water_contact(self):
        water = WaterBody(box(-35, -30, 15, 0), 0, water_class="lake")
        grade = shore_grade((water,), box(-90, -90, 90, 90), box(50, 50, 55, 55))
        gap = 0.43
        beach = box(-30, gap, 14, 8)
        profile = SAND_PROFILES["quartz-beach"]
        shore = mineral_shore(grade, {}, sand=profile, sand_area=beach)
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2), features=[])
        appearance = shore.appearance(source, np.array([0, 3, 1.7]), 2083)
        self.assertGreater(weights_at(appearance, (-15, 0.5))[0], 180)
        self.assertEqual(weights_at(appearance, (-15, 4))[0], 0)
        np.testing.assert_allclose(
            shore.submerged_sand(water, np.array([[-15, -1, 0], [-15, -12, 0]])),
            [1, 0],
        )
        _, submerged, _ = surface_properties(GROUND_BLENDS[SAND_BED_MATERIALS[profile.sand]])
        self.assertEqual(tuple(submerged), appearance.wet[0])
        self.assertIsNone(mineral_shore(grade, {}, sand=profile, sand_area=box(-30, 2, 14, 8)))

    def test_moist_iron_sand_retains_its_profile_roughness(self):
        water = WaterBody(box(-35, -30, 15, 0), 0, water_class="pond")
        grade = shore_grade((water,), box(-90, -90, 90, 90), box(50, 50, 55, 55))
        profile = SAND_PROFILES["coastal-ironsand"]
        shore = mineral_shore(grade, {}, sand=profile, sand_area=box(-30, 0, 14, 8))
        colour, roughness = shore.wet_sand
        self.assertEqual(shore.sand_material, profile.sand)
        self.assertTrue(all(wet < dry for wet, dry in zip(colour, profile.dry)))
        self.assertEqual(roughness, profile.wet_roughness)
        self.assertGreater(roughness, SAND_PROFILES["restinga-dune"].wet_roughness)

    def test_sand_under_an_ocean_swash_fades_with_depth_and_distance(self):
        ocean = WaterBody(box(-30, -25, 30, 0), 0, water_class="ocean")
        grade = shore_grade((ocean,), box(-36, -30, 36, 12), box(5, -2, 8, 3))
        sand = box(-25, 0, 20, 7)
        shore = mineral_shore(grade, {}, sand=SAND_PROFILES["quartz-beach"], sand_area=sand)
        source = SimpleNamespace(lon=146.3, lat=-39., metres=np.array([86600, 111017]), datum=0)
        xy = np.array([[-10, -1], [-10, -2], [-10, -2], [-10, -10], [6, -1], [24, -1]])
        vertices = np.c_[xy, ocean.heights(source, xy) - [0.12, 0.40, 0.7, 0.12, 0.1, 0.1]]
        contact = shore.contact.intersection(box(-15, -1, 12, 1))
        weights = shore.submerged_sand(ocean, vertices, source=source, swash_contact=contact)
        np.testing.assert_allclose(weights, [1, 0.5, 0, 0, 0, 0], atol=1e-6)
        self.assertIsNone(shore.submerged_sand(ocean, vertices, source=source))

    def test_broad_sandy_apron_wets_the_native_tread(self):
        water = WaterBody(box(-90, -50, 90, 0), 0, water_class="ocean")
        grade = shore_grade((water,), box(-90, -90, 90, 90), box(-5, 28, 5, 33))
        profile = SAND_PROFILES["koekohe-beach"]
        shore = mineral_shore(grade, {}, sand=profile, sand_area=box(-85, 0, 85, 70))
        source = SimpleNamespace(lon=170.82, lat=-45.34, metres=np.array([78200, 111132]))
        product = shore.appearance(source, np.array([0, 25, 1.7]), 2226)
        self.assertEqual(product.materials, {profile.sand, profile.tread})
        self.assertEqual(tuple(surface_properties(profile.tread)[1]), profile.dry)
        near, tread, dry = (weights_at(product, (0, d))[0] for d in (10, 30, 58))
        self.assertGreater(near, tread)
        self.assertGreater(tread, 150)
        self.assertEqual(dry, 0)

    def test_mapped_lake_supplies_material_weights_and_a_local_bare_margin(self):
        minerals = WaterBody(box(-35, -30, 15, 0), 0, water_class="lake", source_id="a")
        fresh = WaterBody(box(30, -20, 45, -5), 0, water_class="lake", source_id="b")
        grade = shore_grade((minerals, fresh), box(-90, -90, 90, 90), box(6, -3, 11, 3))
        self.assertIsNone(mineral_shore(grade, {("lake", "other"): "carbonate-gravel"}))
        margin = mineral_shore(grade, {("lake", "a"): "carbonate-gravel"})
        self.assertTrue(margin.bare.contains(Point(0, BARE_WIDTH_M - 0.1)))
        self.assertFalse(margin.bare.contains(Point(0, BARE_WIDTH_M + 0.1)))
        self.assertFalse(margin.bare.intersects(fresh.footprint))

        source = SimpleNamespace(
            lon=-72.8,
            lat=-50.97,
            metres=np.array([70000, 111132]),
            features=[],
        )
        product = margin.appearance(source, np.array([0, 5, 1.7]), 2083)
        self.assertTrue(product.materials.isdisjoint(GROUND_BLENDS))
        wet, crust, gravel = weights_at(product, (-15, 0.1))
        self.assertGreater(wet, 240)
        self.assertEqual(crust, 0)
        self.assertGreater(gravel, 210)
        wet, crust, gravel = weights_at(product, (-15, 3.5))
        self.assertEqual(wet, 0)
        self.assertGreater(crust, 15)
        self.assertGreater(gravel, 210)
        np.testing.assert_array_equal(weights_at(product, (8, 1)), [0, 0, 0])
        np.testing.assert_array_equal(weights_at(product, (0, 8.9)), [0, 0, 0])

        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.full(len(lat), 30), np.full(len(lat), 57))
        )
        vegetation = RegionalOpenCover(
            atlas, source, datetime(2026, 12, 29, tzinfo=UTC), exclusion=margin.bare
        )
        np.testing.assert_array_equal(
            vegetation.replaces(np.array([[0, 2], [0, 8], [30, -4]])),
            [False, True, True],
        )
