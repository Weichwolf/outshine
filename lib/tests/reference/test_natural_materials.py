import unittest
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.aeolian_sand import (
    BEACH_DETAIL,
    BEACH_TREAD_DETAIL,
    SAND_BED_BLENDS,
    SAND_BED_MATERIALS,
    SAND_DETAIL,
    SAND_PROFILES,
    SAND_TRAIL_SHOULDER_M,
    SLIP_FACE_DETAIL,
    TREAD_DETAIL,
    mapped_sand,
)
from outshine.materials.asphalt import _resurfacing
from outshine.materials.canopy_material import CANOPY_DETAIL, CANOPY_WARP_STRETCH
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.materials.cypress_litter import CYPRESS_LITTER
from outshine.materials.detail_coordinates import (
    METRES_PER_DEGREE,
    VARIED_DETAILS,
    WARP_METRES,
    WAVE_STRETCH,
    WAVES,
    DetailFrame,
)
from outshine.materials.dry_clay import DRY_CLAY
from outshine.materials.ground_detail import (
    BEDROCK_DETAIL,
    MEADOW_DETAIL,
    SURFACE_DETAIL,
    detail_response,
    detail_scale,
    ground_detail,
    noise,
    surface_detail_scale,
    sward_tint,
)
from outshine.materials.leaf_litter import bake_litter
from outshine.materials.mangrove_floor import (
    MANGROVE_EDGE_M,
    MANGROVE_FLOOR_SURFACES,
    MANGROVE_SEDIMENT,
    MangroveFloor,
)
from outshine.materials.meadow_material import sward_shadow_tile
from outshine.materials.mineral_finishes import (
    REGIONAL_WAVE_WEIGHTS,
    aggregate_tint_slope,
    regional_variation,
    regional_waves,
)
from outshine.materials.palette import (
    GROUND_BLENDS,
    LANDSCAPE_BLEND,
    SECONDARY_GROUND_BLENDS,
    SHOULDER_TARGET_BLEND,
    SURFACES,
    WALK_COVER,
    WALK_DUST_FALLOFF,
)
from outshine.materials.soil_palette import ACACIA_ARGANIA_WOODLAND, soil_palette
from outshine.terrain.basalt_relief import (
    BLOCK_LAVA_RELIEF,
    block_lava_field,
    refine_block_lava,
)
from outshine.terrain.coastal_granite import (
    COASTAL_GRANITE,
    COASTAL_GRANITE_FEATHER_M,
    COASTAL_GRANITE_SURFACES,
    GRANITE_LICHEN,
    PLATFORM_LICHEN_FRACTION,
    SHEETED_GRANITE,
    TIDAL_GRANITE,
    CoastalRockSites,
    fit_boulder,
    sheeted_granite_blend,
    tidal_weathering,
)
from outshine.terrain.exposure import PolygonExposure
from outshine.terrain.forest_roadside import ROADSIDE_AGGREGATE, WALK_DUST_FRACTION
from outshine.terrain.glacial_blocks import GLACIAL_BLOCK, glacial_blocks
from outshine.terrain.granodiorite import cube_surface, rock_field
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.mapped_scree import SCREE_DETAIL, mapped_scree
from outshine.terrain.mineral_roads import (
    PALE_GRAVEL,
    SALT_ROAD,
    SAND_ACCESS,
    gravel_apron_draws,
    gravel_apron_weights,
    gravel_loose_tread,
    mapped_mineral_road_plan,
    mineral_road_draws,
)
from outshine.terrain.open_trails import TrailObservation
from outshine.terrain.ravine_blocks import (
    AXIS_CLEARANCE_M,
    RAVINE_GRANITE,
    RAVINE_GRANITE_FORM,
    ravine_blocks,
)
from outshine.terrain.sandstone import (
    BEDDED_SANDSTONE_DETAILS,
    BEDDING_AMPLITUDE_M,
    BEDDING_ANGULAR,
    FRONT_RANGE_OUTCROP,
    PALE_QUARTZ_DETAIL,
    PALE_QUARTZ_OUTCROP,
    PARACAS_AMBO_DETAIL,
    PARACAS_AMBO_UNIT,
    PARACAS_YUMAQUE_DETAIL,
    PARACAS_YUMAQUE_UNIT,
    SANDSTONE_DETAIL,
    SANDSTONE_RECIPES,
    SANDSTONE_UNIT,
    SERRA_SANDSTONE_UNIT,
    WADI_FRACTURE_DETAIL,
    WADI_SANDSTONE_DETAIL,
    WADI_SANDSTONE_SURFACES,
    bedding_phase,
    bedding_projection,
    sandstone_outcrop_exposures,
    sandstone_weights,
)
from outshine.terrain.slab_lava import SLAB_LAVA_SURFACES
from outshine.terrain.stone_cover import (
    CLAST_COVER,
    CRUST_COVER,
    CRUST_SURFACES,
    CRUST_SUSCEPTIBILITY,
    DAMP_STONE_SURFACES,
    RETAINING_RUNOFF_SURFACE,
    ROCK_COLONIES,
    RUNOFF_DROP_M,
    SHORE_STONE_SURFACES,
    STONE_COVER,
    WALL_RUNOFF,
    WALL_WATERLINE_FILM,
    _emerged_stone,
    retaining_wall_wash,
    shore_stone_weights,
    stone_cover_weights,
    stone_moss_weights,
    wall_runoff_drop,
)
from outshine.terrain.substrates.soil.mineral import OCHRE_CLAY_LOAM_SURFACE
from outshine.terrain.support_products import SupportProducts
from outshine.terrain.trail_stones import VERGE_STONE, VOLCANIC_VERGE, trail_stones
from outshine.terrain.volcanic import (
    BLOCK_LAVA_FORM,
    PAHOEHOE_DETAIL,
    PAHOEHOE_FORM,
    PAHOEHOE_GROUND,
    VOLCANIC_GRAVEL_DETAIL,
    coherent_lava_footprint,
)
from outshine.vegetation import bryophytes, default_cover, open_ground
from outshine.vegetation.atlas import CoastalBoulder, SoilPrior
from outshine.vegetation.bank_moss import fit_bank_mats
from outshine.vegetation.canopy_light import CanopyLight
from outshine.vegetation.grass_season import sward_response
from outshine.vegetation.landscape_cover import (
    LandscapeCover,
    _open_ground_optics,
    open_ground_landscape,
    open_ground_optics,
)
from outshine.vegetation.open_ground import (
    BASAL_TURF_MAX_DEPTH,
    BASAL_TURF_ROOTS_M2,
    BASAL_TURF_SCALE_SPAN,
    LANDFORM_PROBE_M,
    OPEN_GROUND_REACH_M,
    OPEN_GROUND_SCALE,
    OPEN_ROOTS_M2,
    WOODLAND_HERB_ROOTS_M2,
    OpenGroundHabitat,
    OpenGroundSample,
    basal_tuft,
    basal_turf_area_fraction,
    basal_turf_geometry_share,
    basal_turf_projected_depth,
    basal_turf_root_fraction,
    open_ground_geometry_share,
    open_ground_stature,
    resolved_turf_fraction,
    unresolved_stem_fractions,
    woodland_herb_projected_depth,
)
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.pinus import sylvestris
from outshine.vegetation.plants.vachellia.erioloba import BARK as CAMELTHORN_BARK
from outshine.water.optics import BED_MATERIAL
from outshine.water.shore_grade import ShoreGrade, ShoreProtection
from outshine.water.shore_mesh import retaining_faces
from outshine.world.dry_pan import DryPan
from outshine.world.geometry_products import LocalGeometry
from outshine.world.sand_deposits import (
    SandVegetationMargin,
    regional_sand,
    sand_margin,
)
from outshine.world.scene import SceneView
from scipy.ndimage import gaussian_filter, map_coordinates
from shapely.geometry import LineString, box

ABISKO_ORIGIN = [2090409.15, 7596623.84, 397.0]
SAGUARO_ORIGIN = [-12378589.59, 3587106.93, 811.0]


def texture_position(frame, xyz, span, stretch):
    local = xyz * frame.scale
    wave = (local / stretch) @ WAVES.T + frame.phase(stretch)
    shifted = local + frame.offset(span) + stretch * WARP_METRES * np.sin(wave)
    return np.remainder(shifted / span, 1)


def ground(x0, x1):
    xy = np.array(((x0, -23), (x1, -23), (x1, 23), (x0, 23)))
    return np.column_stack((xy, xy @ [0.11, 0.02])), np.array(((0, 1, 2), (0, 2, 3)))


def detail_correlation(frame, channel, span, stretch, slope=(0, 0)):
    x, y = np.meshgrid(np.linspace(0, span, 120), np.linspace(0, span, 120))
    xy = np.column_stack((x.ravel(), y.ravel()))
    points = np.column_stack((xy, xy @ slope))
    directions = np.array([[1, 0], [0, 1], [1, 1]])
    steps = span * np.column_stack((directions, directions @ slope))
    positions = np.concatenate(
        [points]
        + [points + multiples * step for multiples in (1, 2, 4) for step in steps]
    )
    uv = texture_position(frame, positions, span, stretch)
    samples = map_coordinates(
        channel,
        np.array((uv[:, 0], -uv[:, 1])) * len(channel),
        order=1,
        mode="grid-wrap",
    ).reshape(1 + 3 * len(steps), -1)
    return np.max(np.abs(np.corrcoef(samples)[0, 1:]))


class NaturalMaterialsTest(unittest.TestCase):
    def test_sparse_grass_cures_earlier_without_changing_season_endpoints(self):
        patches = np.linspace(0, 1, 21)[:, None]
        season = np.linspace(0, 1, 11)
        cover, dry = sward_response(patches, patches, season)
        self.assertTrue(np.all(np.diff(cover[:, 0]) > 0))
        self.assertTrue(np.all(np.diff(dry, axis=1) > 0))
        self.assertTrue(np.all(np.diff(dry[:, 1:-1], axis=0) < 0))
        np.testing.assert_array_equal(dry[:, 0], 0)
        np.testing.assert_array_equal(dry[:, -1], 1)
        np.testing.assert_allclose(dry[10], season)
        self.assertTrue(np.all(dry[:10] <= season + 0.31 * (0.5 - patches[:10]) + 1e-15))

    def test_walk_soil_follows_grains_and_leaves_the_tread_clear(self):
        self.assertEqual(set(WALK_COVER), {"sidewalk", "paving"})
        target = GROUND_BLENDS["sidewalk"]
        self.assertEqual(GROUND_BLENDS["paving"], target)
        detail = SURFACE_DETAIL[target]
        _, _, relief, variation = ground_detail(detail).transpose(2, 0, 1)
        height = (relief - 0.5) * surface_detail_scale(detail, target)[2]
        base, gain, slope, minimum = WALK_DUST_FALLOFF
        exponent = np.maximum(minimum, base + gain * variation + slope * height)

        def deposit(fraction):
            mask = WALK_DUST_FRACTION * fraction
            return (mask * mask * (3 - 2 * mask)) ** exponent

        self.assertFalse(deposit(0).any())
        self.assertGreater(np.quantile(deposit(1), 0.01), 0.90)
        midway = deposit(0.5)
        self.assertLess(np.median(midway), 0.3)
        self.assertGreater(np.quantile(midway, 0.9) - np.quantile(midway, 0.1), 0.25)
        self.assertGreater(midway[height > 0.005].mean(), midway[height < -0.002].mean())
        self.assertLess(np.median(deposit(0.2)), 0.025)

    def test_chips_keep_periodic_neighbours_across_partial_blocks(self):
        from outshine.materials import ground_detail as detail

        side, cells = 67, 11
        rng = np.random.default_rng(137)
        reference = np.random.default_rng(137)
        with patch.object(detail, "SIZE", side):
            bevel, value, relief, tilt, face, facet = detail.angular_chips(rng, cells)
        offsets = reference.uniform(.1, .9, (2, cells, cells)).astype("f4")
        chips = reference.uniform(0., 1., (5, cells, cells)).astype("f4")
        self.assertEqual(rng.random(), reference.random())
        # Compare against all sites on a torus, including at both tile seams.
        for y, x in ((0, 0), (0, 66), (31, 32), (32, 31), (64, 0), (66, 66)):
            pixel = (np.array([y, x], dtype="f4") + .5) * (cells / side)
            delta = pixel[:, None, None] - (np.indices((cells, cells)) + offsets)
            delta -= cells * np.rint(delta / cells)
            distances = np.sum(delta**2, axis=0)
            j, i = np.unravel_index(distances.argmin(), distances.shape)
            colour, height, direction, size, slope = chips[:, j, i]
            np.testing.assert_array_equal([value[y, x], relief[y, x], tilt[y, x]], [colour, height, slope])
            v, u = delta[:, j, i]
            angle = direction * (2 * np.pi)
            f = np.cos(angle) * u + np.sin(angle) * v
            t = abs(np.sin(angle) * u - np.cos(angle) * v)
            np.testing.assert_allclose([face[y, x], facet[y, x]], [f, t], atol=1e-6)
            gap = np.diff(np.sort(distances.ravel())[:2])[0]
            hull = max(abs(f), t, .76 * (abs(f) + t))
            edge = np.clip(min((gap - .028) / .23, (.33 + .31 * size - hull) / .18), 0., 1.)
            self.assertAlmostEqual(bevel[y, x], edge**2 * (3 - 2 * edge), places=5)

    def test_beech_scars_match_full_tile_across_wrapped_edges(self):
        from outshine.materials import ground_detail as detail

        rng = np.random.default_rng(17)
        axis = np.arange(detail.SIZE, dtype="f4")
        centres = rng.uniform(0, detail.SIZE, (30, 2))
        dimensions = rng.uniform((4, 1.3), (17, 3.1), centres.shape)
        expected = np.zeros((detail.SIZE, detail.SIZE))
        for (x, y), (w, h) in zip(centres, dimensions, strict=True):
            across = ((axis - x + detail.SIZE / 2) % detail.SIZE - detail.SIZE / 2) / w
            along = ((axis[:, None] - y + detail.SIZE / 2) % detail.SIZE - detail.SIZE / 2) / h
            rim = np.exp(-((along - 1.2 * across**2)**2 + 1.6 * across**2))
            bud = np.exp(-((along + .8)**2 + 4.8 * across**2))
            np.maximum(expected, .72 * rim + .44 * bud, out=expected)
        actual = detail.beech_scars(np.random.default_rng(17))
        np.testing.assert_allclose(actual, expected, rtol=1e-14, atol=0.)

    def test_litter_matches_sequential_deposits_over_wrapped_texels(self):
        # Cover the whole atlas for each leaf, including overlaps across
        # the seam and between batches, independently of the raster bounds.
        side, span = 48, 0.72
        pitch = span / side
        rng = np.random.default_rng(41)
        field = np.zeros((side, side))
        grain = np.linspace(-1, 1, field.size).reshape(field.shape)
        actual = bake_litter(rng, field, grain, field, field, field + 2, span)
        reference = np.random.default_rng(41)
        seeds = reference.uniform(0, side, (round(span**2 * 610), 2))
        seeds = seeds[reference.random(len(seeds)) < 0.94]
        self.assertGreater(len(seeds), 256)
        moss = 0.47 + 0.10 * grain
        tint = 0.63 + 0.055 * grain + 0.29 * moss
        roughness = 0.94 - 0.11 * moss
        height = 0.0014 * moss
        centres = np.arange(side) + 0.5
        for x, y in seeds:
            length = reference.uniform(0.035, 0.117) / pitch
            width = length * reference.uniform(0.40, 0.64)
            angle = reference.uniform(0, 2 * np.pi)
            east = (centres - x + side / 2) % side - side / 2
            north = (centres[:, None] - y + side / 2) % side - side / 2
            u = (np.cos(angle) * east + np.sin(angle) * north) / length + 0.5
            v = (-np.sin(angle) * east + np.cos(angle) * north) / (0.5 * width)
            profile = np.sin(np.pi * np.clip(u, 0, 1)) ** 0.85
            lobes = 0.90 + 0.10 * np.sin(8 * np.pi * u + reference.uniform(-1, 1))
            edge = np.minimum(np.minimum(u, 1 - u) * length, (profile * lobes - abs(v)) * width / 2)
            cover = np.clip(edge + 0.4, 0, 1)
            rib = np.exp(-18 * abs(v))
            pigment = reference.uniform(0.83, 1.64) + 0.075 * grain + 0.06 * rib
            curl = reference.uniform(0.0020, 0.0053) * (0.38 + 0.62 * profile) + 0.00065 * rib
            tint += cover * (pigment - tint)
            roughness += cover * (reference.uniform(0.68, 0.84) - roughness)
            height += cover * np.maximum(0, curl - height)
            moss *= 1 - cover
        np.testing.assert_allclose(actual, (tint, roughness, height, moss), rtol=0, atol=1e-12)
        self.assertEqual(rng.random(), reference.random())

    def test_shore_protection_keeps_contact_and_reach_across_batches(self):
        protection = ShoreProtection(box(-1, -5, 0, 5))
        x = np.resize([-0.1, 0., 1e-6, 7., 14., 14.1], 16401)
        xy = np.column_stack((x, np.linspace(-1., 1., len(x))))
        xy[-1] = xy[3]
        # Halfway through the fade, equal shore and obstacle distances
        # give a protection weight of 0.5 + 0.5 * 0.5.
        distance = np.full(len(x), 7.)
        distance[-1] = 0.
        actual = protection.weight(shapely.points(xy), xy, distance)
        expected = np.resize([0., 0., 0., .75, 1., 1.], len(x))
        expected[-1] = 1.
        np.testing.assert_array_equal(actual, expected)

    def test_tile_noise_matches_wrapped_discrete_gaussian(self):
        for scale in (0.65, 1.6, (2.5, 0.95), 12, (46, 29), (0, 97)):
            with self.subTest(scale=scale):
                rng = np.random.default_rng(53)
                reference = np.random.default_rng(53)
                actual = noise(rng, scale)
                field = reference.standard_normal(actual.shape)
                filtered = gaussian_filter(field, scale, mode="wrap")
                expected = np.clip(filtered / filtered.std(), -3, 3)
                np.testing.assert_allclose(actual, expected, atol=1e-12, rtol=0)
                self.assertEqual(rng.random(), reference.random())

    def test_neutral_bedrock_retains_metre_scale_detail_when_filtered(self):
        self.assertEqual(SURFACE_DETAIL["bare rock"], BEDROCK_DETAIL)
        self.assertNotEqual(SURFACE_DETAIL["granodiorite rock"], BEDROCK_DETAIL)
        self.assertIn(BEDROCK_DETAIL, VARIED_DETAILS)
        pixels = ground_detail(BEDROCK_DETAIL)
        tile_m, _, height_m = detail_scale(BEDROCK_DETAIL)
        n = pixels.shape[0]
        block = 64  # About 2.2 m of the material per filtered sample.
        tint = pixels[..., 0].reshape(n // block, block, n // block, block).mean(axis=(1, 3))
        self.assertLess(0.065, np.std(2 * tint))
        self.assertAlmostEqual(float(2 * tint.mean()), 0.96, places=5)
        self.assertGreater(tile_m * block / n, 2)
        self.assertGreater(float(np.ptp(pixels[..., 2]) * height_m), 0.12)

    def test_argan_woodland_uses_ochre_clay_loam_on_qualified_mineral_soil(self):
        soil = SoilPrior(435, 288, 277, 11.3, 16.7)
        sample = SimpleNamespace(
            ecoregion_id=ACACIA_ARGANIA_WOODLAND, soil=soil, potential_community=None,
        )
        scene_time = datetime(2015, 11, 4, 14, 7)
        self.assertEqual(soil_palette(sample, scene_time).surfaces, {
            "ground": OCHRE_CLAY_LOAM_SURFACE,
        })
        for unsuitable in (
            replace(soil, sand_g_kg=790),
            replace(soil, coarse_fragments_pct=2),
            replace(soil, clay_g_kg=None),
        ):
            sample.soil = unsuitable
            self.assertEqual(soil_palette(sample, scene_time).surfaces, {})
        sample.ecoregion_id, sample.soil = 0, soil
        self.assertEqual(soil_palette(sample, scene_time).surfaces, {})

        detail = SURFACE_DETAIL[OCHRE_CLAY_LOAM_SURFACE]
        self.assertIn(detail, VARIED_DETAILS)
        pixels = ground_detail(detail)
        height = (pixels[..., 2] - 0.5) * detail_scale(detail)[2]
        self.assertGreater(np.ptp(np.quantile(height, (0.05, 0.95))), 0.008)
        self.assertLess(np.max(height), 0.018)
        fine_height = height - gaussian_filter(height, 1.4, mode="wrap")
        self.assertLess(fine_height.std(), 0.00065)
        self.assertGreater(np.ptp(np.quantile(pixels[..., 0], (0.05, 0.95))), 0.30)

    def test_mangrove_sediment_blends_on_fitted_ground_and_preserves_the_channel_bank(self):
        scene = object.__new__(SceneView)
        scene.source = SimpleNamespace(lon=39.4, lat=-6.2, metres=np.array([111000, 111132]))
        scene.local = LocalGeometry()
        scene.mangrove_atlas = object()
        scene.mangrove_domain = box(-20, -40, 0, 40)
        scene.summit_atlas = scene.birch_atlas = scene.sand_area = None
        scene.soil_surfaces = {}
        scene.canopy_seed = 21
        scene.substrate_blends = {}
        vertices, faces = ground(-6, 6)
        [(name, points, indices)] = scene.local_material("ground", vertices, faces)
        self.assertEqual(name, MANGROVE_FLOOR_SURFACES["ground"])
        self.assertEqual(GROUND_BLENDS[name], MANGROVE_SEDIMENT)
        self.assertEqual(SURFACES[name], SURFACES["ground"])
        np.testing.assert_array_equal(points[indices], vertices[faces])
        blend = scene.ground_blend(name, points)
        self.assertTrue((blend[points[:, 0] < 0] >= 0.87).all())
        np.testing.assert_array_equal(blend[points[:, 0] > 0], 0)
        [(bank, bank_points, bank_faces)] = scene.local_material(CHANNEL_BANK, vertices, faces)
        self.assertEqual(bank, CHANNEL_BANK)
        self.assertIs(bank_points, vertices)
        self.assertIs(bank_faces, faces)

    def test_mangrove_floor_edge_and_detail_stay_in_world_coordinates(self):
        source = SimpleNamespace(lon=39.4, lat=-6.2, metres=np.array([111000, 111132]))
        footprint = box(-20, -40, 0, 40)
        xy = np.column_stack((np.linspace(-MANGROVE_EDGE_M, MANGROVE_EDGE_M, 11), np.zeros(11)))
        blend = MangroveFloor(footprint, source, 23).sample(xy)
        self.assertGreater(blend[0], 0.85)
        self.assertTrue((np.diff(blend) < 0).all())
        self.assertEqual(blend[-1], 0)
        shifted = SimpleNamespace(
            lon=source.lon + 36 / source.metres[0],
            lat=source.lat,
            metres=source.metres,
        )
        same = MangroveFloor(box(-56, -40, -36, 40), shifted, 23).sample(xy - [36, 0])
        np.testing.assert_allclose(blend, same, atol=1e-7)
        self.assertIn(MANGROVE_SEDIMENT, VARIED_DETAILS)
        for base, mixed in MANGROVE_FLOOR_SURFACES.items():
            self.assertEqual(
                surface_detail_scale(SURFACE_DETAIL.get(base), base),
                surface_detail_scale(SURFACE_DETAIL.get(mixed), mixed),
            )
        detail = ground_detail(MANGROVE_SEDIMENT)
        span = np.ptp(np.quantile(detail[..., 2], (0.05, 0.95))) * detail_scale(MANGROVE_SEDIMENT)[2]
        self.assertGreater(span, 0.001)
        self.assertLess(span, 0.009)

    def test_regional_draws_share_the_selected_exposed_soil_recipe(self):
        points, faces = ground(-5, 5)
        for natural in ("ground", "mojave gravelly sand"):
            with self.subTest(material=natural):
                roles = (natural, "regional soil", "wetland", "road", "water", "sand")
                world = SimpleNamespace(
                    soil_surfaces={"ground": natural},
                    clay_badland=None,
                    floodplain_forest=None,
                    herbaceous_wetland=None,
                    weather_state=None,
                    local=None,
                    surfaces=lambda roles=roles, **_: ((key, points, faces) for key in roles),
                    ground_blend=lambda *_: None,
                )
                draws = list(SceneView.surface_draws(world, crown_sites=None))
                self.assertEqual(
                    [draw.material for draw in draws], [natural, natural, *roles[2:]],
                )
                self.assertTrue(all(draw.vertices is points for draw in draws))
        self.assertEqual(SURFACES["regional soil"], SURFACES["ground"])
        self.assertEqual(SURFACE_DETAIL["regional soil"], SURFACE_DETAIL["ground"])

    def test_beach_sand_normals_keep_the_flat_surface_separate_from_steep_faces(self):
        points = np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0], [0, 0, -1]], dtype=float)
        faces = np.array([[0, 1, 2], [1, 0, 3]])
        slot = ("granitic shore sand", points, faces)
        world = SimpleNamespace(
            soil_surfaces={},
            clay_badland=None,
            floodplain_forest=None,
            herbaceous_wetland=None,
            weather_state=None,
            local=None,
            surfaces=lambda **_: iter((slot,)),
            ground_blend=lambda *_: None,
        )
        surface, steep = SceneView.surface_draws(world, crown_sites=None)

        np.testing.assert_array_equal(surface.vertices[surface.faces], points[faces[:1]])
        np.testing.assert_array_equal(surface.normals[surface.faces], [[[0, 0, 1]] * 3])
        np.testing.assert_array_equal(steep.vertices[steep.faces], points[faces[1:]])
        self.assertIsNone(steep.normals)

    def test_floodplain_cover_uses_one_woodland_response_across_mesh_lods(self):
        near = ground(150, 250)
        regional = ground(250, 1200)
        slots = (
            ("forest floor", *near),
            ("regional wood", *regional),
            ("meadow", *near),
            ("wetland", *regional),
            ("unpaved road", *regional),
        )
        world = SimpleNamespace(
            soil_surfaces={},
            clay_badland=None,
            floodplain_forest=object(),
            herbaceous_wetland=object(),
            weather_state=None,
            local=None,
            surfaces=lambda **_: iter(slots),
            ground_blend=lambda *_: None,
        )
        self.assertEqual(
            [draw.material for draw in SceneView.surface_draws(world, crown_sites=None)],
            ["forest floor", "forest floor", "ground", "ground", "unpaved road"],
        )

    def test_open_cover_labels_leave_the_visible_soil_to_its_own_recipe(self):
        vertices, faces = ground(0, 12)
        slots = tuple((name, vertices, faces) for name in (
            "meadow", "grass", "scrub", "regional soil", "unpaved road",
        ))
        world = SimpleNamespace(
            soil_surfaces={"ground": OCHRE_CLAY_LOAM_SURFACE},
            specialized_landscape=None,
            clay_badland=None,
            floodplain_forest=None,
            herbaceous_wetland=None,
            natural_terrain_relief=False,
            weather_state=None,
            local=None,
            surfaces=lambda **_: iter(slots),
            ground_blend=lambda *_: None,
        )
        self.assertEqual(
            [draw.material for draw in SceneView.surface_draws(world, crown_sites=None)],
            [OCHRE_CLAY_LOAM_SURFACE] * 4 + ["unpaved road"],
        )
        world.specialized_landscape = object()
        self.assertEqual(
            [draw.material for draw in SceneView.surface_draws(world, crown_sites=None)],
            ["meadow", "grass", "scrub", OCHRE_CLAY_LOAM_SURFACE, "unpaved road"],
        )

    def test_scots_pine_lower_bark_has_deeper_axial_fissures(self):
        def relief(material):
            self.assertIn(material, VARIED_DETAILS)
            self.assertEqual(SURFACE_DETAIL[material], material)
            return (ground_detail(material)[..., 2] - 0.5) * detail_scale(material)[2]

        base = relief(sylvestris.BARK)
        upper = relief(sylvestris.UPPER_BARK)
        span = np.ptp(np.quantile(base, (0.05, 0.95)))
        self.assertGreater(span, 0.011)
        self.assertLess(span, 0.021)
        self.assertLess(np.ptp(np.quantile(upper, (0.05, 0.95))), 0.005)
        across = (base - np.roll(base, 4, axis=1)).std()
        along = (base - np.roll(base, 4, axis=0)).std()
        self.assertGreater(across, 1.38 * along)

    def test_bole_moss_seats_its_rims_and_preserves_clearance(self):
        azimuth = -np.arange(48) * (2 * np.pi / 48)
        circle = 0.30 * np.column_stack((np.cos(azimuth), np.sin(azimuth)))
        levels = np.linspace(-0.08, 2.0, 21)
        rings = np.empty((len(levels), len(circle), 3))
        rings[:, :, :2] = circle
        rings[:, :, 2] = levels[:, None]

        def grade(xy):
            return xy @ [0.15, -0.18]

        domain = shapely.box(-1, -1, 1, 1)
        mats = list(bryophytes.bole_moss(rings, domain, grade, 4.0, 101))
        self.assertGreater(len(mats), 8)
        for points, faces in mats:
            radius = np.linalg.norm(points[:, :2], axis=1)
            self.assertGreater(radius[0], 0.31)
            self.assertLess(radius[-bryophytes.RING_CORNERS :].max(), 0.300)
            self.assertLess(radius.max(), 0.33)
            a, b, c = points[faces].transpose(1, 0, 2)
            outward = np.einsum("ij,ij->i", np.cross(b - a, c - a)[:, :2], a[:, :2])
            self.assertTrue((outward > 0).all())

        shift = np.array([13.4, -8.8, 2.1])
        translated = bryophytes.bole_moss(
            rings + shift,
            shapely.box(*(np.tile(shift[:2], 2) + [-1, -1, 1, 1])),
            lambda xy: grade(xy - shift[:2]) + shift[2],
            4.0,
            101,
        )
        for (points, faces), (moved, moved_faces) in zip(mats, translated, strict=True):
            np.testing.assert_allclose(moved - shift, points, atol=1e-12)
            np.testing.assert_array_equal(moved_faces, faces)
        self.assertEqual(
            list(
                bryophytes.bole_moss(
                    rings, shapely.box(-0.1, -0.1, 0.1, 0.1), grade, 4.0, 101
                )
            ),
            [],
        )
        self.assertEqual(
            list(
                bryophytes.bole_moss(rings, domain, grade, bryophytes.MAT_REACH_M, 101)
            ),
            [],
        )

    def test_coihue_bark_retains_plate_and_grain_relief(self):
        detail = SURFACE_DETAIL[nitida.BARK]
        span, _, height_span = detail_scale(detail)
        _, roughness, height, _ = np.moveaxis(ground_detail(detail), -1, 0)
        relief = (height - 0.5) * height_span
        plates = gaussian_filter(relief, 0.015 * len(relief) / span, mode="wrap")
        self.assertIn(detail, VARIED_DETAILS)
        self.assertGreater(plates.std(), 0.001)
        self.assertGreater((relief - plates).std(), 0.0005)
        self.assertGreater(roughness.std(), 0.01)
        self.assertLess(abs(np.corrcoef(roughness.flat, relief.flat)[0, 1]), 0.8)

    def test_exposed_soil_has_more_clod_and_deposit_relief_than_a_worn_tread(self):
        def relief_bands(surface):
            detail = SURFACE_DETAIL[surface]
            relief = ground_detail(detail)[..., 2]
            span, _, height = surface_detail_scale(detail, surface)
            spacing = span / len(relief)
            self.assertTrue(np.all((0 < relief) & (relief < 1)))
            levels = [
                gaussian_filter((relief - 0.5) * height, scale / spacing, mode="wrap")
                for scale in (0.01, 0.04, 0.16)
            ]
            return np.std(np.diff(levels, axis=0), axis=(1, 2))

        bare = relief_bands("ground")
        self.assertTrue(np.all(bare > (0.0012, 0.0018)))
        self.assertTrue(np.all(relief_bands("dry savanna soil") > (0.0012, 0.0018)))
        np.testing.assert_allclose(
            relief_bands("compacted native soil"), 0.37 * bare, rtol=1e-5
        )
        self.assertTrue(np.all(relief_bands("unpaved path") < 0.50 * bare))

    def test_wall_runoff_tracks_its_own_crest_at_overlapping_heights(self):
        lower = np.array([(0, 0, 4), (2, 0, 5), (0, 0, 1), (2, 0, 1)])
        upper = lower + [0, 0, 12]
        floor = np.array([(0, 0, 2), (2, 0, 2), (0, 2, 2)])
        faces = np.array([(0, 2, 1), (1, 2, 3), (4, 6, 5), (5, 6, 7), (8, 9, 10)])
        vertices = np.concatenate((lower, upper, floor))
        fall = wall_runoff_drop(vertices, faces)
        np.testing.assert_allclose(fall, [0, 0, 3, 4] * 2 + [RUNOFF_DROP_M] * 3)
        np.testing.assert_array_equal(fall, wall_runoff_drop(vertices + [9, -12, -7], faces))

    def test_runoff_spans_match_full_width_including_wrapped_streaks(self):
        from outshine.materials import ground_detail as detail

        with patch.object(detail, "_runoff_columns", return_value=np.arange(detail.SIZE)):
            expected = detail.wall_runoff()
        self.assertTrue(expected[:, [0, -1], 0].max(axis=0).all())
        np.testing.assert_array_equal(detail.wall_runoff(), expected)

    def test_wall_runoff_thins_into_isolated_trickles_below_the_crest(self):
        texture = ground_detail(WALL_RUNOFF)[..., 0]
        self.assertGreater(texture[0].max(), 0.50)
        self.assertGreater(np.ptp(texture[0]), 0.40)
        drop = (np.arange(len(texture)) + 0.5) * RUNOFF_DROP_M / len(texture)
        lip = texture[drop < 0.25]
        lower = texture[(drop >= 1.75) & (drop < 2.25)]
        self.assertLess(lower.mean(), 0.25 * lip.mean())
        self.assertLess(np.mean(lower > 0.20), 0.05)
        self.assertGreater(lower.max(), 0.20)
        np.testing.assert_array_equal(texture[-10:], 0)

    def test_retaining_wall_finishes_follow_the_fitted_waterline(self):
        source = SimpleNamespace(lon=16.0, lat=48.0, metres=np.array([74_000.0, 111_000.0]))

        def water(source, xy):
            return 7.0 + 0.1 * xy[:, 0]

        body = SimpleNamespace(heights=water, water_class="river")
        shore = ShoreGrade(
            (body,), (LineString([(0, 1), (4, 1)]),), ShoreProtection(shapely.Polygon()),
        )
        top = np.array([[[0, 1, 9], [4, 1, 10]]])
        levels = np.array([[7.0, 7.4]]) - 0.005
        meshes = MeshBuffers()
        retaining_faces(meshes, top, levels)
        retaining_faces(meshes, top + [0, 0, 5], levels + 5)
        vertices, faces = map(np.asarray, meshes["retaining wall"])
        x, y, z = vertices.T
        rise = z - water(source, vertices[:, :2])
        film, deposit, splash = retaining_wall_wash(shore, source, vertices, faces)
        self.assertGreater(film.max(), 0.85)
        self.assertGreater(deposit.max(), 0.63)
        self.assertGreater(splash.max(), 0.75)
        np.testing.assert_array_equal(film[rise > 0.33], 0)
        np.testing.assert_array_equal(deposit[(rise < 0.15) | (rise > 0.76)], 0)
        np.testing.assert_array_equal(splash[rise > 0.70], 0)
        np.testing.assert_array_equal(y, 1)
        a, b, c = vertices[faces].transpose(1, 0, 2)
        signed_area = np.cross(b - a, c - a)[:, 1] * 0.5
        self.assertTrue(np.all(signed_area < 0))
        self.assertAlmostEqual(signed_area.sum(), -2 * 4 * ((2.0 + 2.6) / 2 + 0.005))
        crest = 9 + 0.25 * x + 5 * (z > 11)
        np.testing.assert_allclose(wall_runoff_drop(vertices, faces), crest - z, atol=2e-7)
        texture = ground_detail(WALL_WATERLINE_FILM)
        np.testing.assert_array_equal(texture[..., 1], 0)
        self.assertGreater(np.ptp(texture[..., 3]), 0.1)

    def test_shore_stone_cover_uses_solved_water_and_preserves_base_detail(self):
        body = SimpleNamespace(heights=lambda source, xy: np.full(len(xy), 7.0))
        shore = ShoreGrade(
            (body,), (LineString([(-20, 1), (20, 1)]),), ShoreProtection(shapely.Polygon())
        )
        points = np.array(
            [(0, 1, 6.8), (0, 1, 7.1), (0, 1, 8.5), (0, 1, 10.5), (0, 12, 7.1)]
        )
        weight = shore_stone_weights(shore, None, points, 0.8)
        np.testing.assert_array_equal(weight[[0, 3, 4]], 0)
        self.assertAlmostEqual(weight[1], 0.8)
        self.assertTrue(0 < weight[2] < weight[1])
        self.assertNotIn("bridge deck", SHORE_STONE_SURFACES)
        for base, mixed in SHORE_STONE_SURFACES.items():
            self.assertEqual(SURFACE_DETAIL[mixed], SURFACE_DETAIL[base])
            target = WALL_WATERLINE_FILM if mixed == RETAINING_RUNOFF_SURFACE else STONE_COVER
            self.assertEqual(GROUND_BLENDS[mixed], target)
        self.assertEqual(SECONDARY_GROUND_BLENDS[RETAINING_RUNOFF_SURFACE][0], bryophytes.MOSS_MAT)
        cover = ground_detail(STONE_COVER)
        self.assertTrue(np.any(cover[:, :, 3] == 0))
        self.assertTrue(np.any(cover[:, :, 3] > 0.7))

    def test_stone_exposure_preserves_block_endpoints_and_overlapping_water_levels(self):
        vertices = np.column_stack((np.arange(517), np.zeros(517), np.ones(517)))
        bodies = (
            SimpleNamespace(footprint=box(255, -1, 260, 1), heights=lambda source, xy: 0.75),
            SimpleNamespace(footprint=box(260, -1, 516, 1), heights=lambda source, xy: 1.25),
        )
        expected = np.ones(len(vertices))
        expected[255:260] = 0.5
        expected[260:] = 0.
        np.testing.assert_array_equal(_emerged_stone(None, vertices, bodies), expected)
        scene = object.__new__(SceneView)
        distant = SimpleNamespace(footprint=box(0, 1, 516, 2))
        scene.water_plan = (bodies[1], distant, bodies[0])
        local = scene.stone_waters(vertices)
        self.assertEqual(local, bodies[::-1])
        np.testing.assert_array_equal(_emerged_stone(None, vertices, local), expected)
        self.assertEqual(scene.stone_waters(vertices[:255]), ())
        self.assertEqual(scene.stone_waters(vertices[255:256]), bodies[:1])

    def test_default_lichen_shares_stone_and_wall_coverage_above_water(self):
        source = SimpleNamespace(
            lon=-6.0, lat=53.0, metres=np.array([67200.0, 111132.0]), datum=0.0,
        )
        body = SimpleNamespace(
            footprint=box(-1, -1, 1, 1),
            heights=lambda source, xy: np.full(len(xy), 3.0),
        )
        points = np.array([(0, 0, 2.9), (0, 0, 3.1), (0, 0, 3.8), (4, 0, 2.9)])
        faces = np.array([(0, 3, 1), (1, 3, 2)])
        def weights(name, moisture, source=source, points=points):
            return stone_cover_weights(
                source, points, faces, (body,), CRUST_SUSCEPTIBILITY[name], 59, moisture,
            )

        stone = weights("bare rock", 0.84)
        wall = weights("retaining wall", 0.84)
        self.assertEqual(stone[0], 0)
        self.assertTrue(0 < stone[1] < stone[2])
        self.assertTrue(np.all(wall[1:] < stone[1:]))
        self.assertGreater(stone[3], 0)
        self.assertLess(weights("bare rock", 0.14).sum(), 0.4 * stone.sum())
        self.assertNotIn("bridge deck", CRUST_SURFACES)
        self.assertNotIn("loose scree", CRUST_SURFACES)
        self.assertEqual(GROUND_BLENDS[CRUST_SURFACES["bare rock"]], CRUST_COVER)
        block = "glacial granodiorite block"
        self.assertEqual(GROUND_BLENDS[DAMP_STONE_SURFACES[block]], ROCK_COLONIES)
        self.assertEqual(SURFACE_DETAIL[DAMP_STONE_SURFACES[block]], SURFACE_DETAIL[block])
        self.assertEqual(SECONDARY_GROUND_BLENDS[DAMP_STONE_SURFACES[block]][0], bryophytes.MOSS_MAT)
        colonies = ground_detail(ROCK_COLONIES)
        self.assertGreater(colonies[..., 3].max(), 0.8)
        np.testing.assert_array_equal(colonies[..., 1], 0)
        texture = ground_detail(CRUST_COVER)
        np.testing.assert_array_equal(texture[..., 1], 0)
        self.assertGreater(texture[..., 3].max(), 0.7)

    def test_bank_moss_cushions_use_dry_ledges_with_room_for_the_whole_mat(self):
        xy = np.array([(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0), (3.85, 0.0)])
        marks = np.tile((0.3, 0.8, 0.05), (len(xy), 1))
        radii = np.full(len(xy), 0.23)
        water = np.array([1.0, 1.70, 1.0, 1.0, 1.0])
        domain = box(-0.5, -0.5, 4.0, 0.5).difference(box(1.92, -0.3, 2.08, 0.3))

        def bank(xy):
            x, y = xy.T
            return 1.55 + np.where((x > 2.6) & (x < 3.4), 1.4, 0.2) * y

        sites = (xy, marks, radii, np.ones(len(xy)), water)
        mats = fit_bank_mats(sites, bank, domain, np.zeros(2), 1.0)
        np.testing.assert_array_equal(mats.anchors, xy[:1])
        self.assertTrue(np.all(shapely.contains_xy(domain, *mats.vertices[:, :2].T)))
        relief = mats.vertices[:, 2] - bank(mats.vertices[:, :2])
        self.assertGreater(relief[0], 0.05)
        np.testing.assert_allclose(relief[-bryophytes.RING_CORNERS:], -bryophytes.RIM_EMBED_M)
        self.assertIsNone(fit_bank_mats(sites, bank, domain, np.zeros(2), 0.0))

    def test_wall_colonies_vary_vertically_and_survive_recentering(self):
        metres = np.array([67200.0, 111132.0])
        southwest = SimpleNamespace(lon=-6.0, lat=53.0, metres=metres, datum=17.0)
        east = SimpleNamespace(lon=-6.0 + 10 / metres[0], lat=53.0, metres=metres, datum=11.0)
        points = np.array([[x, 0, z] for z in range(4) for x in range(2)], dtype=float)
        row = np.arange(0, 6, 2)
        faces = np.column_stack((row, row + 2, row + 1))
        faces = np.concatenate((faces, np.column_stack((row + 2, row + 3, row + 1))))
        weights = stone_cover_weights(southwest, points, faces, (), 0.7, 59, 0.67)
        relocated = stone_cover_weights(
            east, points + [-10, 0, 6], faces.tolist(), (), 0.7, 59, 0.67,
        )
        self.assertGreater(np.ptp(weights[::2]), 0.05)
        np.testing.assert_allclose(weights, relocated, atol=1e-8)

    def test_moss_on_stone_uses_local_humidity_and_respects_surface_reservations(self):
        metres = np.array([67200.0, 111132.0])
        source = SimpleNamespace(lon=-6.0, lat=53.0, metres=metres, datum=17.0)
        east = SimpleNamespace(lon=source.lon + 10 / metres[0], lat=53.0, metres=metres, datum=11.0)
        x, z = np.meshgrid(np.linspace(0, 8, 33), np.linspace(1, 3, 9))
        points = np.column_stack((x.ravel(), np.zeros(x.size), z.ravel()))
        a = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = np.vstack((np.c_[a, a + 33, a + 1], np.c_[a + 1, a + 33, a + 34]))
        fresh = SimpleNamespace(
            footprint=box(-1, -1, 9, 1), water_class="river",
            heights=lambda source, xy: np.full(len(xy), 1.4),
        )
        shore = ShoreGrade(
            (fresh,), (LineString([(0, 0), (8, 0)]),), ShoreProtection(shapely.Polygon())
        )
        wet_margin = shore_stone_weights(shore, source, points, 1.0, inland_only=True)
        sea = ShoreGrade(
            (SimpleNamespace(water_class="ocean", heights=fresh.heights),),
            shore.contacts, shore.protection,
        )
        np.testing.assert_array_equal(
            shore_stone_weights(sea, source, points, 1.0, inland_only=True), 0
        )
        stone = stone_moss_weights(
            source, points, faces, (fresh,), CRUST_SUSCEPTIBILITY["bare rock"],
            59, 0.54, shelter=0.9, wet_margin=wet_margin, disturbance=(points[:, 0] >= 1),
        )
        self.assertGreater(stone.max(), 0.10)
        submerged = points[:, 2] <= 1.4
        np.testing.assert_array_equal(stone[submerged | (points[:, 0] < 1)], 0)
        dry = stone_moss_weights(
            source, points, faces, (), CRUST_SUSCEPTIBILITY["bare rock"], 59, 0.54,
        )
        np.testing.assert_array_equal(dry, 0)
        masonry = stone_moss_weights(
            source, points, faces, (), CRUST_SUSCEPTIBILITY["retaining wall"],
            59, 0.84, shelter=0.9,
        )
        self.assertGreater(masonry.max(), 0.16)
        relocated = stone_moss_weights(
            east, points + [-10, 0, 6], faces, (), CRUST_SUSCEPTIBILITY["retaining wall"],
            59, 0.84, shelter=0.9,
        )
        np.testing.assert_allclose(masonry, relocated, atol=1e-7)
        self.assertNotIn("bridge deck", DAMP_STONE_SURFACES)

    def test_stone_moss_crosses_the_canopy_edge_continuously(self):
        scene = object.__new__(SceneView)
        scene.source = SimpleNamespace(
            lon=-3.746, lat=48.365, datum=170.0, metres=np.array([74_000.0, 111_200.0]),
        )
        scene.canopy_seed = 2226
        scene.ground_vegetation_prior = SimpleNamespace(stone_moisture=0.84)
        scene.woodland_canopy_domain = box(0, -10, 15, 10)
        scene.stone_trail_edge = None
        scene.water_plan = ()
        scene.local = SimpleNamespace(support=SimpleNamespace(shore=None))
        x = [-6.0, -0.01, 0.01, 6.0]
        xy = np.array([(east, north) for north in [-0.01, 0.01] for east in x])
        points = np.column_stack((xy, np.ones(len(xy))))
        faces = np.array([[0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6]])

        with patch('outshine.terrain.stone_cover._stone_patch', return_value=0.52):
            open_rock, outside, inside, interior = scene.stone_moss_on(
                "bare rock", points, faces, detached=False, wet_margin=0,
            )[:4]

        self.assertGreater(outside, open_rock + 0.10)
        self.assertAlmostEqual(outside, inside, places=4)
        self.assertGreater(interior, inside + 0.15)

    def test_detached_stone_moss_relief_keeps_the_closed_support_topology(self):
        scene = object.__new__(SceneView)
        scene.source = SimpleNamespace(
            lon=-3.746, lat=48.365, datum=170.0, metres=np.array([74_000.0, 111_200.0]),
        )
        scene.canopy_seed = 2226
        scene.ground_vegetation_prior = SimpleNamespace(stone_moisture=0.84)
        scene.local = SimpleNamespace(support=SimpleNamespace(shore=SimpleNamespace(contacts=())))
        scene.stone_soil_height = lambda xy: np.zeros(len(xy))
        scene.water_plan = ()
        scene.substrate_blends = {}

        unit, faces = cube_surface(12)
        points = unit / np.linalg.norm(unit, axis=1, keepdims=True) + [0, 0, 0.25]
        bare = points[:, 0] < -0.30
        moss = np.where(bare, 0.0, 0.91)
        scene.stone_moss_on = lambda *args, **kwargs: moss

        def render_stone(distance):
            scene.eye = np.array([0, -distance, 1.0])
            return next(scene.colonized_stone("bare rock", points, faces, detached=True))

        name, raised, triangles = render_stone(5)
        self.assertEqual(name, DAMP_STONE_SURFACES["bare rock"])
        self.assertIs(triangles, faces)
        unchanged = bare | (points[:, 2] < 0.06)
        np.testing.assert_array_equal(raised[unchanged], points[unchanged])
        np.testing.assert_array_equal(scene.substrate_blends[id(raised)][:, 1], moss)
        relief = np.linalg.norm(raised - points, axis=1)
        self.assertGreater(relief.max(), 0.025)
        self.assertLessEqual(relief.max(), 0.061)
        self.assertLess(np.linalg.norm(render_stone(21)[1] - points), np.linalg.norm(raised - points))
        self.assertIs(render_stone(26)[1], points)
        scene.vegetation_detail_path = np.array([[0., -26., 1.], [0., -5., 1.]])
        np.testing.assert_array_equal(render_stone(26)[1], render_stone(5)[1])

        def face_normals(vertices):
            a, b, c = vertices[faces].transpose(1, 0, 2)
            return np.cross(b - a, c - a)

        self.assertTrue(((face_normals(points) * face_normals(raised)).sum(axis=1) > 0).all())

    def test_lava_moss_prefers_sheltered_upper_faces_and_respects_the_path_edge(self):
        scene = object.__new__(SceneView)
        scene.source = SimpleNamespace(
            lon=138.6571, lat=35.4775, metres=np.array([90_638.0, 111_132.0]),
        )
        scene.canopy_seed = 2083
        scene.ground_vegetation_prior = SimpleNamespace(stone_moisture=0.84)
        scene.woodland_floor = box(0, -10, 9, 10)
        scene.local = SimpleNamespace(support=SimpleNamespace(
            trail_litter_edges=LineString([(0, -10), (0, 10)]),
        ))
        axis = np.arange(9, dtype=float) * 0.9
        xy = np.array(np.meshgrid(axis, axis - 4)).reshape(2, -1).T
        corners = np.arange(81).reshape(9, 9)
        a, b = corners[:-1, :-1].ravel(), corners[1:, :-1].ravel()
        faces = np.column_stack((np.r_[a, b], np.r_[a + 1, a + 1], np.r_[b, b + 1]))
        flat = np.column_stack((xy, np.zeros(len(xy))))
        moss = SceneView.slab_moss_weights(scene, flat, faces)
        np.testing.assert_array_equal(moss[xy[:, 0] == 0], 0)
        self.assertGreater(moss.max(), 0.8)
        wall = np.column_stack((xy, xy[:, 0] * 15))
        np.testing.assert_array_equal(SceneView.slab_moss_weights(scene, wall, faces), 0)
        scene.ground_vegetation_prior.stone_moisture = 0.42
        np.testing.assert_array_equal(SceneView.slab_moss_weights(scene, flat, faces), 0)
        rock = SLAB_LAVA_SURFACES["forest floor"]
        self.assertEqual(SECONDARY_GROUND_BLENDS[rock][0], bryophytes.MOSS_MAT)

    def test_coastal_boulder_fits_above_and_below_solved_water(self):
        rock = CoastalBoulder(1, 55.8, -4.3, 3.1, 2.4, 6.7, 71, 0.72, 0.85, True)
        source = SimpleNamespace()
        coast = SimpleNamespace(
            water_class="ocean",
            footprint=box(-50, -50, 0, 50),
            heights=lambda source, xy: np.full(len(xy), 0.4),
        )
        centre = np.array([-1.8, 2.0])

        def ground(xy):
            return np.where(xy[:, 0] < 0, -np.inf, 0.67)

        def bed(xy):
            return np.full(len(xy), -0.65)

        empty = shapely.Polygon()

        def fit(record, clearance=empty):
            return fit_boulder(record, centre, ground, bed, source, coast, clearance, 2357)

        (vertices, faces), footprint, joint = fit(rock)
        self.assertIsNone(joint)
        self.assertTrue(np.isfinite(vertices).all())
        self.assertGreater(footprint.intersection(coast.footprint).area, 5.0)
        self.assertLess(vertices[:, 2].min(), -0.65)
        self.assertAlmostEqual(vertices[:, 2].max(), 7.1)
        edges = np.sort(np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [0, 2]])))
        np.testing.assert_array_equal(np.unique(edges, axis=0, return_counts=True)[1], 2)
        self.assertIsNone(fit(replace(rock, intertidal=False)))
        self.assertIsNone(fit(rock, box(0, -3, 4, 8)))
        self.assertEqual(GROUND_BLENDS[COASTAL_GRANITE], TIDAL_GRANITE)
        wet = tidal_weathering(
            source, np.array([[-2, 0, z] for z in (-1, 0, 0.5, 1.6, 5)]), (coast,)
        )
        self.assertEqual(wet[0], 0)
        self.assertEqual(wet[-1], 0)
        self.assertGreater(wet[2], wet[1])
        self.assertGreater(wet[2], wet[3])

        concretion = replace(rock, profile="septarian", height_m=0.85)
        (vertices, _faces), _, joint = fit(concretion)
        self.assertAlmostEqual(vertices[:, 2].max(), 0.20)
        self.assertLess(vertices[:, 2].min(), -0.65)
        self.assertEqual(len(joint), len(vertices))
        self.assertLess(joint.min(), 0.01)
        self.assertGreater(joint.max(), 0.85)

        lake_rock = replace(rock, height_m=0.85, lake_source_id="123")
        (vertices, _faces), _, _ = fit(lake_rock)
        self.assertAlmostEqual(vertices[:, 2].max(), 0.20)
        self.assertLess(vertices[:, 2].min(), -0.65)
        self.assertLess(vertices[:, 2].max(), 0.4)

    def test_mapped_granite_anchors_stay_exclusive_at_the_local_support_edge(self):
        records = tuple(
            CoastalBoulder(key, 146.3, -39.02, 1.2, 1.0, 2.0, 35, 0.75, 0.4, False)
            for key in (1, 2, 3)
        )
        xy = np.array([[4, 0], [8, 0], [11, 0]])
        plan = CoastalRockSites(records, xy, box(10, -3, 13, 4))
        ground = [
            ("ground", [[-16, -8, 3], [16, -8, 3], [16, 8, 3], [-16, 8, 3]], [[0, 1, 2, 3]])
        ]
        near = plan.rooted(ground, (-8, -8, 8, 8), None, np.zeros(2), 740, 2357)
        far = plan.rooted(
            ground, (-16, -8, 16, 8), None, np.zeros(2), 740, 2357, local_radius=8,
        )
        self.assertEqual(near.blocks, records[:1])
        self.assertEqual(far.blocks, records[1:2])
        self.assertTrue(near.mesh[0][:, 2].min() < 3 < near.mesh[0][:, 2].max())
        self.assertTrue(far.mesh[0][:, 2].min() < 3 < far.mesh[0][:, 2].max())

    def test_orange_coastal_crust_stays_above_the_wash_line(self):
        source = SimpleNamespace(lon=146.3, lat=-39.02, metres=np.array([86500, 111132]))
        coast = SimpleNamespace(
            water_class="ocean", footprint=box(-100, -400, 0, 400),
            heights=lambda _, points: np.zeros(len(points)),
        )
        offshore = SimpleNamespace(
            water_class="ocean", footprint=box(-850, -400, -100, 400),
            heights=lambda _, points: np.full(len(points), 0.6),
        )
        y = np.arange(-55, 55)
        xy = np.column_stack((np.full(len(y), 2.0), y))
        low = sheeted_granite_blend(source, np.c_[xy, np.full(len(y), 0.3)], (coast,), 2357)
        high = sheeted_granite_blend(
            source, np.c_[xy, np.full(len(y), 3.4)], (offshore, coast), 2357,
        )
        np.testing.assert_array_equal(low[:, 1], 0)
        self.assertGreater(float(low[:, 0].max()), 0.6)
        self.assertGreater(float(high[:, 1].max()), 0.5)
        self.assertEqual(SECONDARY_GROUND_BLENDS[SHEETED_GRANITE][0], GRANITE_LICHEN)

    def test_coastal_granite_material_keeps_the_fitted_support_and_feathers_into_soil(self):
        footprint = box(0, -100, 40, 100)
        exposure = PolygonExposure(footprint, footprint.boundary, COASTAL_GRANITE_FEATHER_M)
        coast = SimpleNamespace(
            water_class="ocean", footprint=box(-100, -110, 0, 110),
            heights=lambda _, xy: np.zeros(len(xy)),
        )
        source = SimpleNamespace(lon=146.3, lat=-39.02, metres=np.array([86500, 111132]))
        scene = SimpleNamespace(
            substrate_blends={}, source=source, water_plan=(coast,), canopy_seed=2229,
        )
        vertices = np.array([[-1.0, 0.0, 0.3], [1.5, 0.0, 0.3], [12., 4., 2.6]])
        faces = np.array([[0, 1, 2]])
        for parent in ("bare rock", "ground", "regional soil"):
            target = COASTAL_GRANITE_SURFACES[parent]
            [(material, points, triangles)] = SceneView.blended_substrate(
                scene, parent, vertices, faces, {target: exposure},
            )
            self.assertEqual(material, target)
            np.testing.assert_array_equal(points, vertices)
            np.testing.assert_array_equal(triangles, faces)
            weights = SceneView.ground_blend(scene, target, points)
            np.testing.assert_allclose(weights[:, 0], [0, 0.5, 1])
            np.testing.assert_array_equal(weights[:2, 1], 0)
            self.assertLessEqual(weights[:, 1].max(), PLATFORM_LICHEN_FRACTION)
            self.assertEqual(GROUND_BLENDS[target], COASTAL_GRANITE)
            self.assertEqual(
                SECONDARY_GROUND_BLENDS[target], (GRANITE_LICHEN, SHOULDER_TARGET_BLEND),
            )
        self.assertNotIn("sand", COASTAL_GRANITE_SURFACES)
        self.assertNotIn("unpaved road", COASTAL_GRANITE_SURFACES)

    def test_glacial_blocks_keep_mapped_roads_and_water_clear(self):
        surfaces = MeshBuffers()
        surfaces["ground"] = ground(-23, 23)
        surfaces["unpaved path"] = ground(-1, 1)
        pool = box(4, 4, 8, 8)
        shore = SimpleNamespace(bodies=(SimpleNamespace(footprint=pool),))

        def candidates(source, eye, outcrop, seed, *, large):
            if large:
                for identifier, point in enumerate(([-5, 1], [0, 0], [6, 6]), 10):
                    yield (
                        np.array(point),
                        np.array([1, 0.8, 0.6]),
                        0.0,
                        np.random.default_rng(identifier),
                        identifier,
                        100.0,
                    )

        with (
            patch(
                "outshine.terrain.glacial_blocks.mapped_outcrop",
                return_value=box(-20, -20, 20, 20),
            ),
            patch(
                "outshine.terrain.glacial_blocks.candidate_blocks",
                side_effect=candidates,
            ),
        ):
            field = glacial_blocks(None, None, surfaces, np.zeros(2), 2083, shore=shore)
        self.assertEqual([block.identifier for block in field.blocks], [10 << 3])
        self.assertGreater(field.footprints.distance(box(-1, -23, 1, 23)), 0.28)
        self.assertTrue(field.footprints.disjoint(pool))
        vertices, _ = field.mesh
        relief = vertices[:, 2] - vertices[:, :2] @ [0.11, 0.02]
        self.assertLess(relief.min(), 0.0)
        self.assertGreater(relief.max(), 0.4)
        self.assertEqual(SURFACE_DETAIL[GLACIAL_BLOCK], "granodiorite")

    def test_bryophyte_mats_follow_ground_and_exclude_travel_and_rock(self):
        source = SimpleNamespace(
            lon=-79.22, lat=-2.78, metres=np.array([111190.0, 111132.0])
        )
        surfaces = MeshBuffers()
        surfaces["forest floor"] = ground(-26, 26)
        surfaces["unpaved path"] = ground(-1, 1)
        surfaces["water"] = ground(5, 6)
        xy = np.column_stack(([-3, 0, 3, 5.5, 8, 20], np.zeros(6)))
        marks = np.tile([0.17, 0.76, 0], (len(xy), 1))
        with patch.object(bryophytes, "tile_sites", return_value=[(xy, marks)]):
            mats = bryophytes.woodland_mats(
                source, surfaces, np.zeros(2), 2083, lambda points: points[:, 0] != 8,
                exclusion=box(2.5, -1, 3.5, 1),
            )
        np.testing.assert_array_equal(mats.anchors, [[-3, 0], [20, 0]])
        points = mats.vertices.reshape(2, -1, 3)
        relief = points[..., 2] - points[..., :2] @ [0.11, 0.02]
        np.testing.assert_allclose(
            relief[:, -bryophytes.RING_CORNERS :], -bryophytes.RIM_EMBED_M, atol=1e-8
        )
        weights = mats.litter.reshape(2, -1)
        self.assertEqual(weights.dtype, np.dtype("f4"))
        self.assertGreater(relief[0, 0], 0.025)
        self.assertEqual(weights[0, 0], 0)
        self.assertGreater(weights[1, 0], 0.5)
        self.assertLess(relief[1, 0], 0.015)
        self.assertEqual(GROUND_BLENDS[bryophytes.MOSS_MAT], "forest floor")
        self.assertIn(bryophytes.MOSS_MAT, VARIED_DETAILS)

    def test_ravine_blocks_require_granite_and_reserve_the_channel_and_path(self):
        surfaces = MeshBuffers()
        surfaces["forest floor"] = ground(-23, 23)
        surfaces["unpaved path"] = ground(5, 6)
        axis = LineString([(0, -22), (0, 22)])
        source = SimpleNamespace(
            lon=130.574, lat=30.378, metres=np.array([96031.0, 111132.0]),
            features=(("waterway", axis, {"class": "stream"}),),
        )
        atlas = SimpleNamespace(
            geology_forms={RAVINE_GRANITE_FORM: (1,)},
            geology_cells=lambda lat, lon: (lon < source.lon + 13 / source.metres[0]).astype(int),
        )
        water = SimpleNamespace(footprint=box(8, -2, 10, 2))
        candidates = np.array([[-8, 0], [0, 0], [5.5, 0], [9, 0], [16, 0]])
        marks = np.column_stack((np.linspace(0.13, 0.40, 5), np.full(5, 0.8), np.zeros(5)))
        with patch("outshine.terrain.ravine_blocks.tile_sites", return_value=[(candidates, marks)]):
            field = ravine_blocks(atlas, source, surfaces, np.zeros(2), 2083, water=(water,))
        self.assertEqual([block.centre[:2] for block in field.blocks], [(-8, 0)])
        self.assertGreater(field.footprints.distance(axis), AXIS_CLEARANCE_M)
        self.assertTrue(field.footprints.disjoint(water.footprint))
        relief = field.mesh[0][:, 2] - field.mesh[0][:, :2] @ [0.11, 0.02]
        self.assertLess(relief.min(), 0.0)
        self.assertGreater(relief.max(), 0.4)
        self.assertEqual(SURFACE_DETAIL[RAVINE_GRANITE], "granodiorite")

    def test_bryophyte_fringe_varies_inside_the_reserved_radius(self):
        marks = np.random.default_rng(2229).random((64, 3))
        xy = np.column_stack((np.linspace(-6, 6, len(marks)), np.zeros(len(marks))))
        radii = 0.11 + 0.36 * marks[:, 1]
        mats = bryophytes.fit_mats(xy, marks, radii, lambda xy: xy[:, 0] * 0.33, np.zeros(2))
        n = bryophytes.RING_CORNERS
        points = mats.vertices.reshape(len(marks), -1, 3)
        offset = points[..., :2] - xy[:, None, :]
        lengths = np.linalg.norm(offset, axis=2)
        self.assertTrue((lengths.max(axis=1) <= radii).all())
        relief = points[..., 2] - 0.33 * points[..., 0]
        np.testing.assert_allclose(relief[:, -n:], -bryophytes.RIM_EMBED_M)
        litter = mats.litter.reshape(len(marks), -1)
        np.testing.assert_array_equal(litter[:, -n:], 1)
        self.assertGreater(np.median(np.ptp(litter[:, 1 + 2 * n : 1 + 3 * n], axis=1)), 0.45)
        a, b, c = mats.vertices[mats.faces].transpose(1, 0, 2)
        self.assertTrue((np.cross(b - a, c - a)[:, 2] > 0).all())

    def test_default_grass_uses_terrain_and_solved_reservations(self):
        source = SimpleNamespace(
            lon=15.0, lat=43.0, datum=200.0, metres=np.array([80000.0, 111132.0]),
            features=[],
        )
        surfaces = MeshBuffers()
        surfaces["ground"] = ground(-26, 26)
        surfaces["unpaved path"] = ground(-1, 1)
        xy = np.column_stack(([-4, 0, 1.01, 1.23, 3, 6, 9, 14], np.zeros(8)))
        marks = np.tile([0.17, 0.76, 1e-5], (len(xy), 1))

        def sites(*args, footprint, **kwargs):
            inside = shapely.contains_xy(footprint, *xy.T)
            return [(xy[inside], marks[inside])]

        habitat = OpenGroundHabitat(source, lambda xy: np.zeros(len(xy)), box(13, -1, 15, 1), 2083, 7)

        def draw(*, eye_height=0.0, basal_turf=True, woodland=False, terrain=surfaces):
            return list(default_cover.grass_batches(
                habitat, terrain, np.array([0, 0, eye_height]), box(2, -3, 4, 3),
                lambda points: points[:, 0] == 6, basal_turf=basal_turf, woodland=woodland,
            ))

        with patch.object(default_cover, "tile_sites", side_effect=sites):
            baseline = draw()
            stems = draw(basal_turf=False)
            self.assertGreater(len(baseline), len(stems))
            short_blades = np.concatenate([vertices for _, vertices, _ in baseline[:-len(stems)]])
            ground_height = indexed_surface_elevations(surfaces["ground"])(short_blades[:, :2])
            self.assertLess((short_blades[:, 2] - ground_height).max(), 0.14)
            flight = draw(eye_height=25)
            flight_stems = draw(eye_height=25, basal_turf=False)
            self.assertEqual(len(flight), len(flight_stems))
            for resolved, unresolved in zip(flight, flight_stems, strict=True):
                np.testing.assert_array_equal(resolved[1], unresolved[1])
            source.features = [("landcover", box(-5, -15, 16, 15), {"class": "rock"})]
            changed = draw()
            self.assertEqual([name for name, _, _ in baseline], [name for name, _, _ in changed])
            for first, second in zip(baseline, changed, strict=True):
                np.testing.assert_array_equal(first[1], second[1])
                np.testing.assert_array_equal(first[2], second[2])
            forest = MeshBuffers()
            forest["forest floor"] = surfaces["ground"]
            forest["unpaved path"] = surfaces["unpaved path"]
            for first, second in zip(baseline, draw(woodland=True, terrain=forest), strict=True):
                np.testing.assert_array_equal(first[1], second[1])
                np.testing.assert_array_equal(first[2], second[2])
        points = np.concatenate([vertices for _, vertices, _ in changed])
        self.assertTrue(np.any(points[:, 0] < -3))
        self.assertTrue(np.any(points[:, 0] > 8))
        verge = points[(points[:, 0] > 0) & (points[:, 0] < 2), 0]
        self.assertTrue(np.any(verge < 1.28))
        self.assertGreater(verge.min(), 1.0)
        self.assertTrue(np.all(
            (points[:, 0] < -3) | (abs(points[:, 0] - 9) < 0.4) | (abs(points[:, 0] - 1.23) < 0.23)
        ))

    def test_verge_checks_the_rotated_tuft_at_its_established_size(self):
        # Both roots are closer to the path than the longest blade reaches.
        # Only the second tuft faces away from the path.
        xy = np.array([[0.085, 0.], [0.085, 1.]])
        marks = np.array([[0., 0.5, 0.1], [0.5, 0.5, 0.1]])
        zero = np.zeros(2)
        domain = box(0, -2, 2, 2)
        support = (lambda points: np.zeros(len(points)), domain)
        for dry in (0., 1.):
            sample = OpenGroundSample(zero, zero + dry, zero, zero + 0.9, zero)
            habitat = SimpleNamespace(source=None, seed=7, sample=lambda _, field=sample: field)
            with patch.object(default_cover, "open_ground_sites", return_value=(xy, marks)):
                [(_, vertices, faces)] = default_cover.basal_turf_batches(
                    habitat, np.array([0., 0., 1.7]), None, zero, 17., support,
                    lambda points: np.zeros(len(points), dtype=bool), 0.,
                )
            self.assertEqual(len(vertices), len(basal_tuft()[0]))
            self.assertTrue((vertices[:, 1] > 0.8).all())
            self.assertTrue(shapely.contains_properly(domain, shapely.polygons(vertices[faces, :2])).all())

    def test_tuft_footprint_keeps_hidden_reservations_clear(self):
        # An exclusion can fall between vertices even when the root and tips fit.
        vertices = np.array([[-0.1, -0.1, 0.], [0.1, -0.1, 0.], [0., 0.1, 0.1]])
        domain = box(-2, -2, 2, 2).difference(box(0.02, -0.02, 0.03, 0.))
        xy = np.array([[0., 0.], [1., 0.], [0., 1.]])
        room = shapely.distance(domain.boundary, shapely.points(xy))
        for clearance in (None, room):
            fitted = default_cover.fitted_tufts(
                domain, xy, np.zeros(3), np.ones(3), vertices,
                np.array([True, True, False]), room=clearance,
            )
            np.testing.assert_array_equal(fitted, [False, True, False])

    def test_indexed_tuft_clearance_matches_every_rotated_outline(self):
        domain = box(-2, -2, 2, 2).difference(shapely.Point(0, 0).buffer(1))
        vertices = np.array([[-0.1, -0.1, 0.], [0.1, -0.1, 0.], [0., 0.1, 0.1]])
        xy = np.array([(x, y) for x in np.linspace(1.01, 1.99, 40) for y in np.linspace(-0.5, 0.5, 12)])
        turn = np.arange(len(xy)) * 0.37
        scale = np.linspace(0.6, 1.6, len(xy))
        candidates = np.arange(len(xy)) % 5 != 0
        outlines = default_cover.scatter_vertices(vertices[:, :2], xy, turn, scale)
        expected = candidates & shapely.contains_properly(domain, shapely.polygons(outlines))
        fitted = default_cover.fitted_tufts(domain, xy, turn, scale, vertices, candidates)
        np.testing.assert_array_equal(fitted, expected)

    def test_short_turf_transfers_the_union_of_blade_silhouettes_by_angle(self):
        vertices, faces = basal_tuft()
        leaves = shapely.polygons(vertices[faces, :2])
        footprint = shapely.union_all(leaves[shapely.area(leaves) > 1e-10]).area
        mean_area_scale = 1 + BASAL_TURF_SCALE_SPAN**2 / 12
        depth = basal_turf_projected_depth()
        self.assertAlmostEqual(depth[-1], footprint * BASAL_TURF_ROOTS_M2 * mean_area_scale)
        self.assertGreater(depth[-1], 0.10)
        distance = np.array([3., 3., 12., 18.])
        cosine = np.array([0.15, 1., 1., 1.])
        fraction = resolved_turf_fraction(distance, cosine, 0.)
        self.assertTrue(np.all(np.diff(fraction) < 0))
        self.assertEqual(fraction[-1], 0)
        np.testing.assert_array_equal(resolved_turf_fraction(distance, cosine, 0.08), 0)

    def test_walking_turf_transfers_the_same_ranked_blades_to_filtered_cover(self):
        count = 1000
        zero = np.zeros(count)
        rank = (np.arange(count) + 0.5) / count
        xy = np.zeros((count, 2))
        marks = np.column_stack((rank, zero + 0.5, rank))
        support = (lambda points: np.zeros(len(points)), box(-1, -1, 1, 1))

        def closed_sward(points):
            zeros = np.zeros(len(points))
            return OpenGroundSample(zeros, zeros, zeros, zeros + 1, zeros)

        habitat = SimpleNamespace(source=None, seed=7, sample=closed_sward)
        distances = np.array([2., 5., 8., 12., 16., 18.])
        resolved = resolved_turf_fraction(distances, np.ones_like(distances), 0.)
        depth = basal_turf_projected_depth()[-1]
        self.assertGreater(1 - np.exp(-depth), 0.45)
        self.assertLessEqual(basal_turf_projected_depth().max(), BASAL_TURF_MAX_DEPTH)
        previous = None
        for distance, fraction in zip(distances, resolved, strict=True):
            with patch.object(default_cover, "open_ground_sites", return_value=(xy, marks)):
                batches = list(default_cover.basal_turf_batches(
                    habitat, np.array([0., 0., distance]), None, np.zeros(2), 17., support,
                    lambda points: np.zeros(len(points), dtype=bool), 0.,
                ))
            points = batches[0][1] if batches else np.empty((0, 3))
            if previous is not None:
                np.testing.assert_array_equal(points, previous[:len(points)])
            previous = points
            share = len(points) / (count * len(basal_tuft()[0]))
            self.assertAlmostEqual(share * depth, fraction * BASAL_TURF_MAX_DEPTH, delta=depth / count)

    def test_cured_basal_turf_keeps_its_roots_and_reduces_blade_area(self):
        xy = np.array([[-2., 0.], [2., 0.]])
        marks = np.array([[0.17, 0.40, 0.25], [0.36, 0.61, 0.75]])
        zero = np.zeros(len(xy))
        domain = box(-10, -10, 10, 10)
        support = (lambda points: np.zeros(len(points)), domain)
        exclude = lambda points: np.zeros(len(points), dtype=bool)
        areas = []
        roots = []
        for dry, expected in ((0.0, "grass blades"), (1.0, "steppe straw blades")):
            sample = OpenGroundSample(zero, zero + dry, zero, zero + 0.9, zero)
            habitat = SimpleNamespace(source=None, seed=7, sample=lambda _, field=sample: field)
            with (
                patch.object(default_cover, "open_ground_sites", return_value=(xy, marks)),
                patch.object(default_cover, "scatter_mesh", wraps=default_cover.scatter_mesh) as scatter,
            ):
                [(material, vertices, faces)] = default_cover.basal_turf_batches(
                    habitat, np.array([0., 0., 1.7]), None, zero, 17., support, exclude, 0.,
                )
            self.assertEqual(material, expected)
            roots.append(scatter.call_args.args[1])
            a, b, c = vertices[faces].transpose(1, 0, 2)
            areas.append(np.abs(np.cross(b - a, c - a)[:, 2]).sum())
        np.testing.assert_array_equal(roots[0], np.column_stack((xy, zero)))
        np.testing.assert_array_equal(roots[1], roots[0])
        self.assertAlmostEqual(areas[1], 0.5 * areas[0])

    def test_open_cover_skips_submerged_cells_and_preserves_shadow_transmission(self):
        source = SimpleNamespace(lon=15., lat=43., datum=0., metres=np.array([80000., 111132.]), features=[])
        water = box(0, -10, 10, 10)
        queries = []

        def height(xy):
            queries.append(len(xy))
            return np.zeros(len(xy))

        habitat = OpenGroundHabitat(source, height, water, 2083, 7)
        points = np.stack(np.meshgrid(np.arange(-3., 4.), np.arange(-3., 4.)), axis=-1)
        grid = points, np.ones(2), (-3.5, -3.5, 1 / 7, 1 / 7)
        with patch("outshine.vegetation.landscape_cover.geographic_cover_grid", return_value=grid):
            cover = open_ground_landscape(habitat, np.array([0., 0., 80.]), water, lambda xy: np.zeros(len(xy), bool))
        # Only the two dry interior columns need the nine terrain probes.
        self.assertEqual(queries, [2 * 5 * 9] * 3)
        for field in (cover, cover.intermediate, cover.detail):
            np.testing.assert_array_equal(field.pixels[:, 3:], 0.)
        shadows = cover.sward_shadows
        for field in (shadows, shadows.intermediate):
            np.testing.assert_array_equal(field.pixels[1:-1, 3:-1, 3], 1.)
            np.testing.assert_array_equal(field.pixels[:, 3:, :3], 0.)
            np.testing.assert_array_equal(field.pixels[:, -1], 0.)
        np.testing.assert_array_equal(shadows.detail.pixels[:, 3:], 0.)

    def test_fine_cover_follows_displaced_eye_or_prepared_walk(self):
        source = SimpleNamespace(
            lon=15., lat=43., datum=200., metres=np.array([80000., 111132.]), features=[],
        )
        empty = shapely.Polygon()
        habitat = OpenGroundHabitat(source, lambda xy: np.zeros(len(xy)), empty, 2083, 7)
        routes = MeshBuffers()
        routes["unpaved road"] = ground(209, 215)
        path = np.array([[202., 0.], [222., 0.]])
        transforms = set()
        for east, walk in ((212., None), (213., None), (202., path), (222., path)):
            cover = open_ground_landscape(
                habitat, np.array([east, 0., 1.7]), empty, lambda xy: np.zeros(len(xy), bool),
                surfaces=routes, detail_path=walk,
            )
            detail = cover.detail
            transforms.add(detail.transform)
            self.assertEqual(detail.centre, (east if walk is None else 212., 0.))
            self.assertEqual(cover.sward_shadows.detail.centre, detail.centre)
            self.assertEqual(cover.intermediate.centre, (0., 0.))
            x, y, sx, sy = detail.transform
            height, width = detail.pixels.shape[:2]
            row = int(-y * sy * height)
            road, meadow = ((np.array([212., 221.]) - x) * sx * width).astype(int)
            self.assertTrue(0 <= road < meadow < width)
            self.assertEqual(detail.pixels[row, road, 3], 0)
            self.assertGreater(detail.pixels[row, meadow, 3], 0)
        self.assertEqual(len(transforms), 1)

    def test_default_cover_keeps_the_same_patch_in_the_distance(self):
        source = SimpleNamespace(
            lon=15.0, lat=43.0, datum=200.0, metres=np.array([80000.0, 111132.0]),
            features=[],
        )
        water = box(20, -10, 30, 10)
        habitat = OpenGroundHabitat(source, lambda xy: np.zeros(len(xy)), water, 2083, 7)
        xy = np.array([[5.0, 0.0], [25.0, 0.0]])
        near_eye = np.zeros(3)
        far_eye = np.array([-80., 0., 0.])
        flight_eye = np.array([0., 0., OPEN_GROUND_REACH_M])
        reserved = box(-25, -4, -20, 4)
        exclude = lambda xy: np.zeros(len(xy), dtype=bool)

        def alpha(cover, point):
            detail = cover.detail
            x, y, sx, sy = detail.transform
            row = int((point[1] - y) * sy * detail.pixels.shape[0])
            column = int((point[0] - x) * sx * detail.pixels.shape[1])
            return detail.pixels[row, column, 3]

        near = open_ground_landscape(habitat, near_eye, reserved, exclude)
        for finish in ("footpath on mineral soil", "footpath adjoining grass", "footpath adjoining meadow"):
            self.assertIn(finish, near.materials)
            self.assertEqual(LANDSCAPE_BLEND[finish], (1, 0))
        for finish in ("sidewalk", "paving"):
            self.assertIn(finish, near.materials)
            slope, offset = LANDSCAPE_BLEND[finish]
            dust = WALK_DUST_FRACTION * np.array([1, 5 / 6, 2 / 3, 0.5, 0])
            np.testing.assert_allclose(
                np.clip(slope * dust + offset, 0, 1), [1, 0.5, 0, 0, 0], atol=1e-6,
            )
        buried = open_ground_landscape(habitat, near_eye, reserved, exclude, snow_depth_m=0.065)
        routes = MeshBuffers()
        routes["unpaved road"] = ground(-14, -10)
        far = open_ground_landscape(habitat, far_eye, reserved, exclude, surfaces=routes)
        flight = open_ground_landscape(habitat, flight_eye, reserved, exclude)
        self.assertGreater(alpha(near, xy[0]), 0)
        self.assertLess(alpha(near, xy[0]), alpha(buried, xy[0]))
        # At this ground-level view the first angular sample supplies the
        # explicit blades. Recombine them with the residual raster at its cell centre.
        x, y, sx, sy = near.detail.transform
        height, width = near.detail.pixels.shape[:2]
        pitch = 1 / np.array([sx * width, sy * height])
        cell = (x, y) + (np.floor((xy[0] - (x, y)) / pitch) + 0.5) * pitch
        sample = habitat.sample(cell[None, :])
        depth = basal_turf_projected_depth()[0] * basal_turf_root_fraction(sample)
        depth *= basal_turf_geometry_share(np.linalg.norm(cell), 0.)
        depth *= basal_turf_area_fraction(sample.straw)
        combined = 1 - (1 - alpha(near, xy[0])) * np.exp(-depth[0])
        self.assertAlmostEqual(combined, alpha(buried, xy[0]), places=6)
        self.assertLess(alpha(near, xy[0]), alpha(far, xy[0]))
        self.assertGreater(alpha(far, xy[0]), 0.18)
        self.assertAlmostEqual(alpha(far, xy[0]), alpha(flight, xy[0]))
        self.assertEqual(alpha(far, xy[1]), 0)
        self.assertEqual(alpha(far, [-22, 0]), 0)
        self.assertEqual(alpha(far, [-12, 0]), 0)
        self.assertLess(alpha(far, [-9.8, 0]), alpha(far, [-8, 0]))
        coarse_x, coarse_y, sx, sy = far.transform
        row = int(-coarse_y * sy * far.pixels.shape[0])
        column = int((-22 - coarse_x) * sx * far.pixels.shape[1])
        self.assertGreater(far.pixels[row, column, 3], 0)

        patch = far.intermediate
        x, y, sx, sy = patch.transform
        height, width = patch.pixels.shape[:2]
        pitch = np.array([1 / (sx * width), 1 / (sy * height)])
        row = int(-y * sy * height)
        east = x + (np.arange(width) + 0.5) * pitch[0]
        columns = np.flatnonzero((east > 160) & (east < 230))
        points = np.column_stack((east[columns], np.full(len(columns), y + (row + 0.5) * pitch[1])))
        np.testing.assert_allclose(
            patch.pixels[row, columns], open_ground_optics(habitat.sample(points)), rtol=1e-6,
        )
        self.assertGreater(len(columns), 20)
        self.assertGreater(patch.pixels[row, columns, 3].min(), 0.95)
        self.assertGreater(np.ptp(patch.pixels[row, columns, 0]), 0.015)
        np.testing.assert_array_equal(
            patch.pixels[row, columns], flight.intermediate.pixels[row, columns],
        )

        source.features = [("landuse", box(-200, -200, 200, 200), {"class": "farmland"})]
        again = open_ground_landscape(habitat, far_eye, reserved, exclude, surfaces=routes)
        np.testing.assert_array_equal(far.detail.pixels, again.detail.pixels)
        np.testing.assert_array_equal(far.intermediate.pixels, again.intermediate.pixels)
        for grid, shading, repeated in (
            (far, far.sward_shadows, again.sward_shadows),
            (far.intermediate, far.sward_shadows.intermediate, again.sward_shadows.intermediate),
            (far.detail, far.sward_shadows.detail, again.sward_shadows.detail),
        ):
            self.assertEqual(grid.transform, shading.transform)
            self.assertEqual(grid.pixels.shape, shading.pixels.shape)
            np.testing.assert_array_equal(shading.pixels, repeated.pixels)
        self.assertEqual(far.intermediate.fade_m, far.sward_shadows.intermediate.fade_m)
        self.assertEqual(far.detail.fade_m, far.sward_shadows.detail.fade_m)
        patch_shadows = far.sward_shadows.intermediate.pixels[row, columns]
        self.assertTrue(np.all(patch_shadows[:, :2].sum(axis=1) > 0))
        close = near.sward_shadows.detail
        x, y, sx, sy = close.transform
        height, width = close.pixels.shape[:2]
        np.testing.assert_array_equal(close.pixels[int(-y * sy * height), int((5 - x) * sx * width), :2], 0)
        shadow_field = far.sward_shadows.detail
        x, y, sx, sy = shadow_field.transform
        height, width = shadow_field.pixels.shape[:2]
        row = int(-y * sy * height)
        covered = int((5 - x) * sx * width)
        reserved_column = int((-22 - x) * sx * width)
        self.assertGreater(shadow_field.pixels[row, covered, 0], 0)
        self.assertLess(shadow_field.pixels[row, covered, 3], 1)
        np.testing.assert_array_equal(shadow_field.pixels[row, reserved_column], 0)
        source.datum = 6000
        self.assertEqual(habitat.sample(xy).abundance[0], 0)
        source.datum = 200
        source.lat = 30
        self.assertEqual(habitat.sample(xy).abundance[0], 0)
        self.assertEqual(open_ground_optics(habitat.sample(xy), 0)[0, 3], 0)

    def test_sward_tint_retains_texture_with_unit_mean_reflectance(self):
        pixels = ground_detail(MEADOW_DETAIL)
        fine, offset, broad = sward_tint()
        gain = 1 + offset + fine * pixels[..., 0] + broad * pixels[..., 3]
        self.assertAlmostEqual(gain.mean(dtype=np.float64), 1, places=6)
        self.assertGreater(np.std(gain), 0.06)
        self.assertGreater(gain.min(), 0)

    def test_filtered_sward_keeps_tuft_contrast_without_negative_tints(self):
        pixels = ground_detail(MEADOW_DETAIL)
        fine, offset, broad = sward_tint()
        # The two UV scales sample different locations, even under one footprint.
        self.assertGreater(1 + offset + fine * pixels[..., 0].min() + broad * pixels[..., 3].min(), 0)
        # Sixteen centimetres on the fine map and half a metre on the broad map.
        for channel, block, gain, minimum in ((0, 16, fine, 0.035), (3, 4, broad, 0.08)):
            side = len(pixels) // block
            filtered = pixels[..., channel].reshape(side, block, side, block).mean(axis=(1, 3))
            self.assertGreater(gain * filtered.std(), minimum)

    def test_meadow_stands_keep_contrast_without_enlarging_blade_edges(self):
        pixels = ground_detail(MEADOW_DETAIL)
        _, span, _ = detail_scale(MEADOW_DETAIL)
        _, _, gain = sward_tint()
        stands = gain * pixels[..., 3]
        # A grazing view still resolves groups several metres across.
        block = round(4 * len(stands) / span)
        side = len(stands) // block
        cropped = stands[:side * block, :side * block]
        filtered = cropped.reshape(side, block, side, block).mean(axis=(1, 3))
        self.assertGreater(filtered.std(), 0.08)
        # The broad map should be smooth between neighbours, including the wrap.
        for axis in (0, 1):
            step = np.roll(stands, 1, axis=axis) - stands
            self.assertLess(step.std(), 0.02)

    def test_closed_meadow_hides_soil_across_the_stem_handoff(self):
        sample = OpenGroundSample(
            abundance=np.array([0.95, 0.15]),
            turf=np.array([0.95, 0.03]),
            herbs=np.array([0.25, 0.10]),
            straw=np.array([0.03, 0.50]),
            elevation=np.zeros(2),
        )
        for unresolved in (0, 0.5, 1):
            with self.subTest(unresolved=unresolved):
                closed, sparse = open_ground_optics(sample, unresolved)[:, 3]
                self.assertGreater(closed, 0.97)
                self.assertLess(sparse, 0.30)

    def test_woodland_herb_material_preserves_cover_during_the_geometry_handoff(self):
        zero = np.zeros(3)
        abundance = 0.65
        sample = OpenGroundSample(zero, zero, zero, zero, zero, np.full(3, abundance))
        resolved = np.array([0.0, 0.5, 1.0])
        material, _ = _open_ground_optics(sample, 1.0, 1.0, resolved_herbs=resolved)
        depth = abundance * woodland_herb_projected_depth()
        cover = 1 - (1 - material[:, 3]) * np.exp(-resolved * depth)
        np.testing.assert_allclose(cover, -np.expm1(-depth))
        np.testing.assert_allclose(material[:, :3], material[:, 3, None] * SURFACES["woodland low leaves"][0])

    def test_tuft_projection_tracks_live_mesh_changes(self):
        vertices, faces = basal_tuft()
        expected = open_ground.measure_tuft_area((vertices, faces))
        with patch.object(open_ground, "measure_tuft_area", side_effect=AssertionError):
            rounded = np.nextafter(vertices, np.inf), faces
            np.testing.assert_allclose(open_ground.projected_tuft_area(rounded), expected, rtol=1e-12)
        changed = vertices * 2, faces
        with patch.object(open_ground, "measure_tuft_area", return_value=expected) as measure:
            open_ground.projected_tuft_area(changed)
            measure.assert_called_once_with(changed)

    def test_sward_transfer_subtracts_the_projected_footprint_of_resolved_tufts(self):
        distance = np.array([31.0, 80.0, 31.0])
        cosine = np.array([1.0, 1.0, 0.37])
        grass, forbs = unresolved_stem_fractions(distance, cosine)
        self.assertLess(grass[2], grass[0])
        self.assertLess(forbs[0], grass[0])
        self.assertEqual(grass[1], 1)
        self.assertEqual(forbs[1], 1)

        def projected(mesh):
            vertices, faces = mesh
            leaves = shapely.polygons(vertices[faces, :2])
            return shapely.union_all(leaves[shapely.area(leaves) > 0]).area

        low = np.mean([projected(default_cover.short_tuft(i)) for i in range(3)])
        high = projected(default_cover.meadow_tuft(True)[1])
        fraction = open_ground.SHORT_TUFT_FRACTION
        area = fraction * low + (1 - fraction) * high
        lo, hi = OPEN_GROUND_SCALE
        mean_scale_squared = (hi**3 - lo**3) / (3 * (hi - lo))
        abundance = np.full(len(distance), 0.55)
        empty = np.zeros(len(distance))
        sample = OpenGroundSample(abundance, empty, empty, empty, empty)
        depth = area * mean_scale_squared * open_ground_geometry_share(distance[0])
        depth *= OPEN_ROOTS_M2 * abundance[0] * open_ground_stature(abundance[0])**2
        material = open_ground_optics(sample, unresolved=grass)
        full = open_ground_optics(sample)
        combined = 1 - (1 - material[0, 3]) * np.exp(-depth)
        self.assertAlmostEqual(combined, full[0, 3])

    def test_tall_grass_uses_the_same_roots_and_its_own_material_cover(self):
        xy = np.array([[5.0, 0.0], [55.0, 1.0]])
        marks = np.tile([0.21, 0.42, 0.02], (len(xy), 1))
        zero = np.zeros(len(xy))
        sample = OpenGroundSample(np.ones(len(xy)), zero, zero, zero, zero)
        domain = box(-90, -30, 90, 30)
        heights = lambda points: np.zeros(len(points))
        fitted = heights, domain
        eye = np.array([0., 0., 1.7])
        allow = lambda points: np.zeros(len(points), dtype=bool)

        def draw(field):
            habitat = SimpleNamespace(source=None, seed=7, sample=lambda points: field)
            with (
                patch.object(default_cover, "rock_support", return_value=fitted),
                patch.object(default_cover, "open_ground_sites", return_value=(xy, marks)),
                patch.object(default_cover, "scatter_mesh", wraps=default_cover.scatter_mesh) as scatter,
            ):
                batches = list(default_cover.grass_batches(
                    habitat, {}, eye, shapely.Polygon(), allow, basal_turf=False,
                ))
            roots = np.concatenate([call.args[1] for call in scatter.call_args_list])
            vertices = np.concatenate([vertices for name, vertices, _ in batches if name == "grass blades"])
            return np.unique(roots, axis=0), vertices[:, 2].max()

        tall = sample._replace(tall_grass=np.ones(len(xy)))
        short_roots, short_height = draw(sample)
        tall_roots, tall_height = draw(tall)
        np.testing.assert_array_equal(short_roots, tall_roots)
        self.assertGreater(tall_height, 1.5 * short_height)
        self.assertTrue(np.all(open_ground_optics(tall)[:, 3] > open_ground_optics(sample)[:, 3]))
        distance, cosine = np.array([31.]), np.array([0.54])
        short_remaining, _ = unresolved_stem_fractions(distance, cosine)
        tall_remaining, _ = unresolved_stem_fractions(distance, cosine, 1.0)
        self.assertLess(tall_remaining[0], short_remaining[0])

    def test_low_woodland_herbs_root_on_sheltered_soil_clear_of_reservations(self):
        source = SimpleNamespace(
            lon=-124.0, lat=43.0, datum=200.0, metres=np.array([80_000.0, 111_132.0]),
        )
        support = {"forest floor": ground(-20, 20), "unpaved path": ground(-1, 1)}
        water = box(2, -2, 4, 2)
        habitat = OpenGroundHabitat(
            source, lambda xy: np.zeros(len(xy)), water, 7, 7,
            canopy_light=lambda xy: np.where(xy[:, 0] < 8, 0.34, 1.0),
            woodland_herb_exclusion=lambda xy: xy[:, 0] == 6,
        )
        xy = np.c_[[-5, -1.31, -1.01, 0, 3, 6, 9], np.zeros(7)]
        marks = np.tile([0.47, 0.7, 1e-5], (len(xy), 1))

        def sites(*args, footprint, **kwargs):
            inside = shapely.intersects_xy(footprint, *xy.T)
            return [(xy[inside], marks[inside])]

        with patch("outshine.vegetation.default_cover.tile_sites", side_effect=sites):
            batches = list(default_cover.grass_batches(
                habitat, support, np.array([0, 0, 1.7]), water, lambda xy: np.zeros(len(xy), bool),
                woodland=True, basal_turf=False,
            ))
        [(_, vertices, _)] = [batch for batch in batches if batch[0] == "woodland low leaves"]
        vertices = np.asarray(vertices)
        self.assertLess(vertices[:, 0].max(), -1)
        for x in (-5, -1.31):
            leaves = vertices[np.abs(vertices[:, 0] - x) < 0.4]
            self.assertEqual(len(leaves) * 2, len(vertices))
            root = x * 0.11 - 0.009
            self.assertAlmostEqual(leaves[:, 2].min(), root, places=6)
            self.assertGreater(leaves[:, 2].max(), root + 0.07)

    def test_named_woodland_herbs_transfer_their_projected_area_and_reflectance(self):
        from outshine.vegetation.woodland_herbs import WOODLAND_HERB_FORMS

        zero = np.zeros(3)
        species = np.eye(3)
        sample = OpenGroundSample(zero, zero, zero, zero, zero, np.ones(3), species)
        optics, _ = _open_ground_optics(sample, 1.0, 1.0, resolved_herbs=0.4)
        colours = np.array([SURFACES[form.leaf][0] for form in WOODLAND_HERB_FORMS])
        expected = -np.expm1(-0.6 * woodland_herb_projected_depth())
        np.testing.assert_allclose(optics[:, 3], expected)
        np.testing.assert_allclose(optics[:, :3], expected * colours)

    def test_mixed_woodland_herbs_root_at_rates_that_match_their_cover_shares(self):
        from outshine.vegetation.woodland_herbs import (
            WOODLAND_HERB_FORMS,
            woodland_herb_template,
        )

        shares = np.array([0.2, 0.3, 0.5])
        source = SimpleNamespace(lon=145.0, lat=-42.0, metres=np.array([81_000.0, 111_132.0]))

        def flat(xy):
            return np.zeros(len(xy))

        def habitat_sample(xy):
            zero = flat(xy)
            return OpenGroundSample(zero, zero, zero, zero, zero, zero + 1, shares + zero[:, None])

        def sites(source, centre, reach, footprint, seed, density):
            count = round(32 * density)
            rank = (np.arange(count) + 0.5) / count
            return np.column_stack((rank - 0.5, rank * 0)), np.column_stack(
                (rank / 64, rank * 0 + 0.5, rank * 0 + 0.1),
            )

        habitat = SimpleNamespace(source=source, seed=7, sample=habitat_sample)
        support = flat, box(-3, -3, 3, 3)
        with patch("outshine.vegetation.default_cover.open_ground_sites", side_effect=sites):
            batches = default_cover.woodland_herb_batches(
                habitat, np.array([0, 0, 1.7]), None, np.zeros(2), 3, support,
                lambda xy: np.zeros(len(xy), bool),
            )
            vertex_counts = {name: len(vertices) for name, vertices, _ in batches}
        for index, form in enumerate(WOODLAND_HERB_FORMS):
            parts, _ = woodland_herb_template(index)
            roots = vertex_counts[form.leaf] / len(parts[form.leaf][0])
            depth = roots / (32 * WOODLAND_HERB_ROOTS_M2) * woodland_herb_projected_depth(index)
            self.assertAlmostEqual(depth, shares[index] * woodland_herb_projected_depth(), delta=0.002)

    def test_sward_shadows_follow_mesh_form_and_sun_direction(self):
        high = sward_shadow_tile((0.2, 0.0, 0.98), size=192)[..., :2]
        low = sward_shadow_tile((0.95, 0.0, 0.31), size=192)[..., :2]
        self.assertTrue(np.all(low.mean(axis=(0, 1)) > high.mean(axis=(0, 1))))
        self.assertFalse(np.array_equal(low[..., 0], low[..., 1]))
        self.assertTrue(np.any((low > 0) & (low < 1)))
        np.testing.assert_array_equal(sward_shadow_tile((0.95, 0.0, 0.31), size=192)[..., :2], low)
        np.testing.assert_array_equal(sward_shadow_tile((0.95, 0.0, -0.31), size=192), 0)

    def test_default_ground_cover_varies_between_ridges_and_hollows(self):
        source = SimpleNamespace(
            lon=15.0, lat=43.0, datum=200.0, metres=np.array([81000, 111132]),
        )
        along = np.linspace(-500, 500, 301)
        crests = np.column_stack((along, np.zeros_like(along)))
        hollows = crests + (0, LANDFORM_PROBE_M)

        def terrain(xy):
            return 4 * np.cos(np.pi * xy[:, 1] / LANDFORM_PROBE_M)

        summer = OpenGroundHabitat(source, terrain, shapely.Polygon(), 7, 7)
        high, low = summer.sample(crests), summer.sample(hollows)
        self.assertGreater(low.abundance.mean() - high.abundance.mean(), 0.4)
        self.assertLess(low.straw.mean(), high.straw.mean())
        self.assertGreater(np.median(open_ground_optics(low)[:, 3]), 0.7)
        self.assertLess(np.median(open_ground_optics(high)[:, 3]), 0.35)
        winter = OpenGroundHabitat(source, terrain, shapely.Polygon(), 7, 1)
        dormant = winter.sample(np.concatenate((hollows, crests)))
        np.testing.assert_array_equal(dormant.abundance[:len(along)], low.abundance)
        self.assertGreater(dormant.straw[:len(along)].mean(), low.straw.mean())

    def test_light_bounds_preserve_ranked_grass_and_woodland_roots(self):
        source = SimpleNamespace(lon=145., lat=-42., datum=80., metres=np.array([81000., 111132.]))
        rng = np.random.default_rng(15)
        xy = rng.uniform(-20., 20., (2048, 2))
        light = Mock(side_effect=lambda points: (points[:, 0] + 20.) / 40.)
        habitat = OpenGroundHabitat(
            source, lambda points: np.zeros(len(points)), shapely.Polygon(), 7, 1, canopy_light=light,
        )
        ranks = rng.random(len(xy))
        share = rng.random(len(xy))
        full = habitat.sample(xy)
        for woodland, field in ((True, "woodland_herbs"), (False, "abundance")):
            light.reset_mock()
            rows, openness = default_cover._lit_sites(habitat, xy, ranks, share, woodland=woodland)
            self.assertLess(len(rows), np.count_nonzero(ranks < share))
            selected = open_ground.sample_ground_field(habitat, xy[rows], openness=openness)
            light.assert_called_once()
            expected = np.flatnonzero(ranks < share * getattr(full, field))
            self.assertGreater(len(expected), 0)
            actual = rows[ranks[rows] < share[rows] * getattr(selected, field)]
            np.testing.assert_array_equal(actual, expected)

    def test_common_grass_cover_thins_through_a_woodland_edge(self):
        source = SimpleNamespace(
            lon=15.0, lat=50.0, datum=80.0, metres=np.array([81000.0, 111132.0]),
        )
        x, y = np.meshgrid(np.arange(-88, 0, 4), np.arange(-40, 41, 4))
        stems = np.column_stack((x.ravel(), y.ravel()))
        light = CanopyLight(((stems, 3.5, 9.0, 1.8),))
        points = np.array([[-40., 0], [-2., 0], [40., 0]])
        sunlit = OpenGroundHabitat(source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, 7)
        wooded = OpenGroundHabitat(
            source, sunlit.height_at, sunlit.water, sunlit.seed, 7, canopy_light=light,
        )
        full = sunlit.sample(points)
        cover = wooded.sample(points)
        self.assertTrue(np.all(np.diff(light(points)) > 0))
        self.assertLess(cover.abundance[0] / full.abundance[0], cover.abundance[1] / full.abundance[1])
        self.assertLess(open_ground_optics(cover)[0, 3], open_ground_optics(cover)[1, 3])
        self.assertGreater(cover.turf[1], 0)
        self.assertEqual(cover.turf[-1], full.turf[-1])
        self.assertEqual(cover.woodland_herbs[0], 0)
        self.assertGreater(cover.woodland_herbs[1], cover.abundance[1])
        self.assertEqual(cover.woodland_herbs[-1], 0)

    def test_default_ground_cover_follows_equator_facing_exposure(self):
        source = SimpleNamespace(
            lon=15.0, lat=43.0, datum=200.0, metres=np.array([81000, 111132]),
        )
        along = np.linspace(-500, 500, 301)
        xy = np.column_stack((along, np.zeros_like(along)))
        for latitude, month in ((43, 7), (-43, 1)):
            with self.subTest(latitude=latitude):
                source.lat = latitude
                uphill = np.sign(latitude) * 0.27
                sunlit = OpenGroundHabitat(
                    source, lambda xy, grade=uphill: grade * xy[:, 1], shapely.Polygon(), 7, month,
                ).sample(xy)
                shaded = OpenGroundHabitat(
                    source, lambda xy, grade=-uphill: grade * xy[:, 1], shapely.Polygon(), 7, month,
                ).sample(xy)
                self.assertLess(sunlit.abundance.mean(), shaded.abundance.mean())
                self.assertGreater(sunlit.straw.mean(), shaded.straw.mean())

    def test_evidenced_verge_fragments_embed_and_respect_solved_reservations(self):
        surfaces = MeshBuffers()
        surfaces["ground"] = ground(-23, 23)
        surfaces["unpaved path"] = ground(-1, 1)
        surfaces["water"] = ground(7, 9)
        surfaces["foundation"] = ground(11, 13)
        axis = shapely.LineString([(0, -22), (0, 22)])
        observed = TrailObservation(axis, shapely.Point(0, 0), 20.0, VOLCANIC_VERGE)
        unspecified = TrailObservation(axis, shapely.Point(0, 0), 20.0)
        sites = [
            (np.array([x, 1.0]), np.array([0.08 * index, 0.86, 0.0]))
            for index, x in enumerate((-3.0, 0.0, 1.12, 8.0, 12.0), 1)
        ]
        source = SimpleNamespace(
            lon=-79.22, lat=-2.78, metres=np.array([111190.0, 111132.0])
        )
        with patch("outshine.terrain.trail_stones.verge_sites", return_value=sites):
            self.assertIsNone(
                trail_stones(source, surfaces, np.zeros(2), (unspecified,), 2083)
            )
            field = trail_stones(source, surfaces, np.zeros(2), (observed,), 2083)
            shifted = trail_stones(
                source, surfaces, np.array([1.0, 2.0]), (observed,), 2083
            )
            surfaces["forest floor"] = ground(-23, -1)
            sheltered = trail_stones(source, surfaces, np.zeros(2), (observed,), 2083)
        self.assertEqual(len(field.blocks), 1)
        self.assertEqual(field.blocks, shifted.blocks)
        self.assertGreater(field.footprints.distance(box(-1, -23, 1, 23)), 0.28)
        vertices, faces = field.mesh
        relief = vertices[:, 2] - vertices[:, :2] @ [0.11, 0.02]
        self.assertLess(relief.min(), -0.03)
        self.assertGreater(relief.max(), 0.02)
        np.testing.assert_array_equal(vertices, shifted.mesh[0])
        np.testing.assert_array_equal(faces, shifted.mesh[1])
        np.testing.assert_array_equal(field.colonization, shifted.colonization)
        np.testing.assert_array_equal(field.colonization[relief < 0], 0)
        self.assertGreater(field.colonization.max(), 0)
        self.assertGreater(sheltered.colonization.max(), 4 * field.colonization.max())
        self.assertEqual(SURFACE_DETAIL[VERGE_STONE], VERGE_STONE)
        self.assertEqual(GROUND_BLENDS[VERGE_STONE], CLAST_COVER)

    def test_bare_volcanic_clasts_retain_relief_at_two_scales(self):
        span, _, height_m = detail_scale(VERGE_STONE)
        height = ground_detail(VERGE_STONE)[..., 2] * height_m
        pitch = span / len(height)
        broad = gaussian_filter(height, 0.009 / pitch, mode="wrap")
        self.assertGreater(np.quantile(broad, 0.95) - np.quantile(broad, 0.05), 0.003)
        self.assertGreater(np.std(height - broad), 0.0005)
        self.assertIn(CLAST_COVER, VARIED_DETAILS)
        self.assertLess(detail_scale(CLAST_COVER)[0], detail_scale(STONE_COVER)[0] / 5)
        cover = ground_detail(CLAST_COVER)
        self.assertGreater(cover[..., 3].max(), 0.7)
        self.assertGreater(np.ptp(cover[..., 2]) * detail_scale(CLAST_COVER)[2], 0.005)

    def test_scree_yields_to_mapped_coherent_lava(self):
        source = SimpleNamespace(lon=-113.56, lat=43.46, metres=np.array([80800., 111132.]))
        atlas = SimpleNamespace(
            geology_forms={PAHOEHOE_FORM: (1,)},
            geology_cells=lambda lat, lon: (lat > source.lat).astype(int),
        )
        crust = coherent_lava_footprint(atlas, source, 50)
        scree = mapped_scree(
            [("landcover", box(-30, -30, 30, 30), {"class": "rock", "subclass": "scree"})],
            crust=crust,
            source=source,
            seed=83,
        )
        self.assertTrue(shapely.contains_xy(scree.footprint, 0, -15))
        self.assertFalse(shapely.intersects_xy(scree.footprint, 0, 15))

    def test_block_lava_relief_fades_into_the_native_grid(self):
        source = SimpleNamespace(
            lon=-111.52, lat=35.36, metres=np.array([90_450.0, 110_950.0]),
        )
        points = np.array([[2, 4], [6, -1], [-3, 8]])
        args = source, points, None, BLOCK_LAVA_RELIEF, 2229
        inferred = block_lava_field(*args)
        self.assertGreater(np.ptp(inferred), 0.04)
        source.terrain_detail = SimpleNamespace(max_native_relief_m=6, spacing=(1, 1))
        source.raster_coverage = lambda xy: np.array([0, 0.5, 1])
        np.testing.assert_allclose(block_lava_field(*args), inferred * [1, 0.5, 0])

    def test_block_lava_relief_preserves_fitted_path_and_covered_soil(self):
        source = SimpleNamespace(
            lon=-111.52, lat=35.36, datum=2000, metres=np.array([90_450.0, 110_950.0]),
        )
        atlas = SimpleNamespace(
            geology_forms={BLOCK_LAVA_FORM: (1,)},
            geology_cells=lambda lat, lon: (lat > source.lat).astype(int),
            land_cells=lambda lat, lon: (np.where(lon < source.lon + 0.00013, 60, 10), None),
        )
        meshes = MeshBuffers()
        meshes.update({"ground": ground(-23, 23), "unpaved path": ground(-1, 1)})
        shore = ShoreGrade((), (), ShoreProtection(shapely.Polygon()))
        local = LocalGeometry(geometry=meshes, support=SupportProducts(shore=shore))
        refined = refine_block_lava(atlas, source, local, np.zeros(2), 850, 1.65, 2229)
        self.assertEqual(set(refined), {"ground"})
        height = indexed_surface_elevations(refined["ground"])
        protected = np.array([[0, 16], [-13, -15], [20, 16]])
        np.testing.assert_allclose(height(protected), protected @ [0.11, 0.02], atol=1e-7)
        exposed = np.column_stack((np.linspace(-18, -5, 80), np.full(80, 14)))
        self.assertGreater(np.ptp(height(exposed) - exposed @ [0.11, 0.02]), 0.1)

    def test_folded_lava_retains_relief_without_the_baked_tile_repeat(self):
        self.assertEqual(SURFACE_DETAIL[PAHOEHOE_GROUND], PAHOEHOE_DETAIL)
        self.assertIn(PAHOEHOE_DETAIL, VARIED_DETAILS)
        span, _, height_m = detail_scale(PAHOEHOE_DETAIL)
        detail = ground_detail(PAHOEHOE_DETAIL)
        low, high = np.quantile(detail[..., 2], [0.05, 0.95])
        self.assertGreater((high - low) * height_m, 0.025)
        frame = DetailFrame.from_source(
            SimpleNamespace(
                lon=-113.560958, lat=43.457663, datum=1787.0,
                metres=np.array([80814.0, 111132.0]),
            )
        )
        for channel in (0, 2):
            self.assertLess(
                detail_correlation(frame, detail[..., channel], span, WAVE_STRETCH[0]),
                0.14,
            )

    def test_volcanic_gravel_uses_nonperiodic_world_coordinates(self):
        self.assertIn(VOLCANIC_GRAVEL_DETAIL, VARIED_DETAILS)
        span, _, _ = detail_scale(VOLCANIC_GRAVEL_DETAIL)
        detail = ground_detail(VOLCANIC_GRAVEL_DETAIL)
        frame = DetailFrame.from_source(
            SimpleNamespace(
                lon=-113.538,
                lat=43.452,
                datum=1809.0,
                metres=np.array([80687.0, 111132.0]),
            )
        )
        for channel in (0, 2):
            self.assertLess(
                detail_correlation(frame, detail[..., channel], span, WAVE_STRETCH[0]),
                0.13,
            )

    def test_unknown_exposed_rock_and_scree_are_neutral_and_structured(self):
        for name in ("bare rock", "scree"):
            colour, _ = SURFACES[name]
            self.assertLess(max(colour) - min(colour), 0.005)
            detail = SURFACE_DETAIL[name]
            self.assertIn(detail, VARIED_DETAILS)
            self.assertGreater(np.ptp(ground_detail(detail)[..., 2]), 0.1)
        self.assertGreater(SURFACES["bare rock"][0][0], SURFACES["scree"][0][0])

    def test_scree_gravel_retains_edge_relief_without_coherent_repetitions(self):
        self.assertEqual(SURFACE_DETAIL["scree"], SCREE_DETAIL)
        self.assertIn(SCREE_DETAIL, VARIED_DETAILS)
        span, _, relief_scale = detail_scale(SCREE_DETAIL)
        detail = ground_detail(SCREE_DETAIL)
        height = (detail[..., 2] - 0.5) * relief_scale
        low, high = np.quantile(height, [0.05, 0.95])
        self.assertGreater(high - low, 0.012)
        raised_chips = (height > 0.008).astype(float)
        neighbourhoods = gaussian_filter(
            raised_chips, 0.16 * height.shape[0] / span, mode="wrap"
        )
        sparse, dense = np.quantile(neighbourhoods, [0.1, 0.9])
        self.assertLess(sparse, 0.08)
        self.assertGreater(dense - sparse, 0.20)
        frame = DetailFrame.from_source(
            SimpleNamespace(
                lon=148.26835,
                lat=-36.45821,
                datum=2115.0,
                metres=np.array([89545.0, 111132.0]),
            )
        )
        for channel in (0, 2):
            self.assertLess(
                detail_correlation(
                    frame, detail[..., channel], span, WAVE_STRETCH[0], (0.08, -0.11)
                ),
                0.10,
            )

    def test_sandstone_exposure_is_supported_by_geology_and_terrain(self):
        atlas = SimpleNamespace(
            geology_indices={SANDSTONE_UNIT: 1},
            geology_cells=lambda lat, lon: (lon > 0) & (lon < 100),
            land_cells=lambda lat, lon: (
                np.where(lat >= 70, 90, np.where(lat >= 20, 60, 30)),
                None,
            ),
        )
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, allow_missing: (
                np.where(lat < 10, 0.7 * lon, 0.0),
                None,
            )
        )
        positions = np.array(
            [[-50, 0], [20, 0], [50, 35], [70, 80], [100, 0], [120, 0]]
        )
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        weights = sandstone_weights(atlas, source, dem, positions)
        np.testing.assert_allclose(weights, [0, 1, 0.88, 0, 1 / 6, 0])
        moved_source = SimpleNamespace(lon=7, lat=3, metres=np.ones(2))
        np.testing.assert_array_equal(
            sandstone_weights(atlas, moved_source, dem, positions - [7, 3]), weights
        )

    def test_sandstone_outcrop_feathers_inside_its_mapped_edge(self):
        extent = box(0, 0, 0.0001, 0.0001)
        opening = box(0.000045, 0.000045, 0.000055, 0.000055)
        atlas = SimpleNamespace(
            rock_outcrops=lambda _: ((FRONT_RANGE_OUTCROP, extent.difference(opening)),),
        )
        source = SimpleNamespace(
            lon=0, lat=0, metres=np.full(2, 100_000.0),
            metric=lambda x, y: np.column_stack((x, y)) * 100_000,
        )
        exposure = sandstone_outcrop_exposures(atlas, source)[FRONT_RANGE_OUTCROP]
        weights = exposure.sample(np.array(((-1, 3), (0, 3), (1.1, 3), (2.2, 3), (5, 5))))
        np.testing.assert_allclose(weights, (0, 0, 0.5, 1, 0), atol=1e-6)

    def test_sandstone_partings_run_across_beds_and_have_relief(self):
        texture = ground_detail(SANDSTONE_DETAIL)
        relief = texture[..., 2]
        cross_beds = np.std(relief - np.roll(relief, 8, axis=0))
        along_beds = np.std(relief - np.roll(relief, 8, axis=1))
        self.assertGreater(cross_beds, 2 * along_beds)
        self.assertGreater(np.ptp(relief) * detail_scale(SANDSTONE_DETAIL)[2], 0.025)

    def test_pale_sandstone_excludes_roots_on_exposed_rock_and_preserves_soil_pockets(self):
        extent = box(0, 0, 0.00008, 0.00008)
        opening = box(0.00003, 0.00003, 0.00004, 0.00004)
        atlas = SimpleNamespace(
            rock_outcrops=lambda _: ((PALE_QUARTZ_OUTCROP, extent.difference(opening)),),
        )
        source = SimpleNamespace(
            lon=0, lat=0, metres=np.full(2, 100_000.0),
            metric=lambda x, y: np.column_stack((x, y)) * 100_000,
        )
        view = SceneView.__new__(SceneView)
        view.observed_sandstone_outcrops = sandstone_outcrop_exposures(atlas, source)
        points = np.array(((-0.5, 2), (0.4, 2), (1.6, 2), (3.5, 3.5)))
        np.testing.assert_array_equal(view.exposed_sandstone(points), (False, False, True, False))
        base = LandscapeCover(np.zeros((1, 1, 4)), (0, 0, 1, 1), frozenset(("grass",)))
        view.landscape_cover_base = lambda: base
        grass_blend = SANDSTONE_RECIPES[PALE_QUARTZ_OUTCROP][1]["grass"]
        self.assertEqual(view.landscape_cover.materials, {"grass", grass_blend})
        self.assertEqual(LANDSCAPE_BLEND[grass_blend], (-1, 1))
        detail = ground_detail(PALE_QUARTZ_DETAIL)
        self.assertGreater(np.ptp(detail[..., 2]) * detail_scale(PALE_QUARTZ_DETAIL)[2], 0.01)

    def test_surveyed_serra_outcrop_exposes_flat_rock_and_preserves_water(self):
        atlas = SimpleNamespace(
            geology_indices={SERRA_SANDSTONE_UNIT: 1},
            geology_cells=lambda lat, lon: lon >= 0,
            land_cells=lambda lat, lon: (np.where(lat > 15, 80, 10), None),
        )
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, allow_missing: (np.zeros_like(lon), None)
        )
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        points = np.array([[30, 5], [30, -5], [30, 20], [-30, 5]])
        survey = box(-50, 0, 50, 30)
        np.testing.assert_array_equal(
            sandstone_weights(
                atlas, source, dem, points, SERRA_SANDSTONE_UNIT, outcrop=survey
            ),
            [1, 0, 0, 0],
        )
        detail, surfaces = SANDSTONE_RECIPES[SERRA_SANDSTONE_UNIT]
        self.assertIn("unpaved path", surfaces)
        self.assertIn(detail, VARIED_DETAILS)
        relief = ground_detail(detail)[..., 2]
        across = np.std(relief - np.roll(relief, 6, axis=0))
        along = np.std(relief - np.roll(relief, 6, axis=1))
        self.assertGreater(min(across, along) / max(across, along), 0.4)

    def test_paracas_bedrock_preserves_flat_sediment_and_resolves_both_units(self):
        atlas = SimpleNamespace(
            geology_indices={PARACAS_AMBO_UNIT: 1, PARACAS_YUMAQUE_UNIT: 2},
            geology_cells=lambda lat, lon: np.where(lon < 0, 1, 2),
            land_cells=lambda lat, lon: (np.where(lat > 60, 80, 60), None),
        )
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, allow_missing: (
                np.maximum(lat, 0),
                None,
            )
        )
        positions = np.array([[-20, -20], [-20, 20], [20, 20], [20, 70]])
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        for unit, expected in (
            (PARACAS_AMBO_UNIT, [0, 1, 0, 0]),
            (PARACAS_YUMAQUE_UNIT, [0, 0, 1, 0]),
        ):
            np.testing.assert_array_equal(
                sandstone_weights(atlas, source, dem, positions, unit), expected
            )

    def test_mineral_road_keeps_road_heights_and_fades_at_the_sandy_edge(self):
        road = box(-8, -3, 8, 3)
        mineral = box(-8, -3, 0, 3)
        sand = box(-9, -4, 9, -2.7)
        xy = np.array(((-8, -3), (8, -3), (8, 3), (-8, 3)))
        vertices = np.c_[xy, xy @ [0.03, -0.01]]
        faces = np.array(((0, 1, 2), (0, 2, 3)))
        source = SimpleNamespace(lon=-76.3, lat=-13.9, metres=np.array([108000, 110000]))
        areas = {"road": 0.0, SALT_ROAD: 0.0}
        for material, points, indices, weights in mineral_road_draws(
            source, vertices, faces, road, sand, {SALT_ROAD: mineral}, 123
        ):
            areas[material] += shapely.area(shapely.polygons(points[indices, :2])).sum()
            np.testing.assert_allclose(points[:, 2], points[:, :2] @ [0.03, -0.01])
            if material == SALT_ROAD:
                np.testing.assert_allclose(weights[points[:, 1] == -3], 0.97)
                np.testing.assert_array_equal(weights[points[:, 1] > -1.78], 0)
            else:
                self.assertIsNone(weights)
        np.testing.assert_allclose([areas["road"], areas[SALT_ROAD]], [48, 48])

    def test_mineral_road_evidence_replaces_only_unspecified_at_grade_surfacing(self):
        tile = (14, 4718, 8831)
        geometry = LineString([(0, 0), (0, 6)])
        features = [
            {"id": 10, "properties": {"class": "tertiary", "surface": "paved"}},
            {"id": 20, "properties": {"class": "service", "service": "parking_aisle"}},
            {"id": 30, "properties": {"class": "service", "surface": "asphalt"}},
            {"id": 40, "properties": {"class": "service", "brunnel": "bridge"}},
            {"id": 50, "properties": {"class": "service", "surface": "paved"}},
            {"id": 60, "properties": {"class": "minor", "surface": "unpaved"}},
            {"id": 70, "properties": {"class": "minor", "surface": "asphalt"}},
            {"id": 80, "properties": {"class": "track", "surface": "unpaved"}},
            {"id": 90, "properties": {"class": "minor", "surface": "unpaved", "layer": 1}},
            {"id": 100, "properties": {"class": "minor", "surface": "sand"}},
        ]
        source = SimpleNamespace(
            receipts=[{"kind": "vector", "tile": tile}],
            metric_features=lambda receipt, names, data: (
                (
                    "transportation",
                    geometry if row["id"] <= 60 else LineString(
                        [(row["id"], 0), (row["id"], 6)]
                    ),
                    row["properties"],
                )
                for row in data["transportation"]["features"]
            ),
        )
        profiles = {
            tile: {
                10: SALT_ROAD, 20: SAND_ACCESS, 30: SALT_ROAD, 40: SALT_ROAD,
                60: PALE_GRAVEL, 70: PALE_GRAVEL, 80: PALE_GRAVEL, 90: PALE_GRAVEL,
                100: PALE_GRAVEL,
            }
        }
        with patch("outshine.terrain.mineral_roads.decode_vector", return_value={
            "transportation": {"features": features}
        }):
            mapped, tracks = mapped_mineral_road_plan(source, profiles)
        np.testing.assert_allclose(
            [mapped[name].area for name in (SALT_ROAD, SAND_ACCESS)], [36, 20.4]
        )
        self.assertEqual(mapped[PALE_GRAVEL].area, 33)
        self.assertAlmostEqual(tracks.length, 12)
        np.testing.assert_allclose(tracks.bounds, (-0.79, 0, 0.79, 6))

    def test_gravel_apron_keeps_the_grade_and_meets_ground_continuously(self):
        xy = np.array(((-24, -20), (24, -20), (24, 20), (-24, 20)))
        vertices = np.c_[xy, xy @ [0.03, -0.01]]
        faces = np.array(((0, 1, 2), (0, 2, 3)))
        source = SimpleNamespace(lon=143, lat=-34, metres=np.array([92600, 111000]))
        tread = box(-30, -2.75, 30, 2.75)
        batches = list(gravel_apron_draws(source, vertices, faces, "ground", tread, 2226))
        self.assertEqual({row[0] for row in batches}, {"ground", PALE_GRAVEL})
        areas = []
        for _, points, indices, _ in batches:
            np.testing.assert_allclose(points[:, 2], points[:, :2] @ [0.03, -0.01])
            areas.append(shapely.area(shapely.polygons(points[indices, :2])).sum())
        self.assertAlmostEqual(sum(areas), 48 * 40)
        test = np.array([[0, 0], [0, 2.75], [0, 3.25], [0, 7.5], [0, 17]])
        weights = gravel_apron_weights(source, test, tread, 2226)
        np.testing.assert_array_equal(weights[[0, 1, 4]], [[0, 0], [0, 0], [1, 0]])
        self.assertTrue(0 < weights[2, 0] < weights[3, 0] < 1)
        self.assertGreater(weights[3, 1], 0)

    def test_gravel_wear_follows_tyres_on_the_solved_plane(self):
        xy = np.array(((-24, -5), (24, -5), (24, 5), (-24, 5)))
        vertices = np.c_[xy, xy @ [0.03, -0.01]]
        faces = np.array(((0, 1, 2), (0, 2, 3)))
        source = SimpleNamespace(lon=143, lat=-34, metres=np.array([92600, 111000]))
        tread = box(-30, -2.75, 30, 2.75)
        tyres = shapely.MultiLineString(
            [[(-30, offset), (30, offset)] for offset in (-0.79, 0.79)]
        )
        test = np.array([[0, 0], [0, 0.79], [0, -0.79], [0, 2.75], [0, 2.85]])
        weights = gravel_loose_tread(source, test, tread, tyres, 2226)
        self.assertGreater(weights[0], max(weights[1:3]) + 0.10)
        np.testing.assert_array_equal(weights[3:], 0)
        area = 0
        for _, points, indices, fields in gravel_apron_draws(
            source, vertices, faces, "unpaved road", tread, 2226, tyres=tyres
        ):
            np.testing.assert_allclose(points[:, 2], points[:, :2] @ [0.03, -0.01])
            area += shapely.area(shapely.polygons(points[indices, :2])).sum()
            if fields is not None:
                np.testing.assert_array_less(-1e-8, fields)
                np.testing.assert_array_less(fields, 1.000001)
        self.assertAlmostEqual(area, 480)

    def test_tilted_bedding_is_continuous_between_reference_origins(self):
        world = np.array((-8495400.0, -1545600.0, 24.0))
        offsets = np.array(((-7.0, 10, 4), (16, -32, 11)))
        for detail, strike, dip in (
            (PARACAS_AMBO_DETAIL, 11, 25),
            (PARACAS_YUMAQUE_DETAIL, 15, 15),
        ):
            scale = np.array([1.03, 0.99, 1.0])
            origins = world + offsets
            sampled = []
            for origin in origins:
                gradient, datum = bedding_projection(detail, origin, scale)
                strike_rad, dip_rad = np.radians([strike, dip])
                along_bed = np.array(
                    [np.cos(strike_rad), -np.sin(strike_rad), -np.tan(dip_rad)]
                )
                self.assertAlmostEqual(np.dot(along_bed / scale, gradient), 0.0)
                depth = np.dot((world - origin) / scale, gradient)
                warped = depth + np.sin(
                    depth * BEDDING_ANGULAR + bedding_phase(datum)
                ) @ BEDDING_AMPLITUDE_M
                fine, broad, _ = detail_scale(detail)
                spans = np.array([fine, broad])
                sampled.append(np.remainder(warped + datum % spans, spans))
            np.testing.assert_allclose(*sampled, atol=1e-8)

    def test_wadi_sandstone_uses_bedded_coordinates_and_its_own_joint_relief(self):
        for name in WADI_SANDSTONE_SURFACES.values():
            detail = SURFACE_DETAIL[GROUND_BLENDS[name]]
            self.assertEqual(detail, WADI_SANDSTONE_DETAIL)
            self.assertIn(detail, BEDDED_SANDSTONE_DETAILS)
        relief = ground_detail(WADI_SANDSTONE_DETAIL)[..., 2]
        along_beds = np.std(relief - np.roll(relief, 8, axis=1))
        cross_beds = np.std(relief - np.roll(relief, 8, axis=0))
        self.assertGreater(along_beds, 0.04)
        self.assertGreater(cross_beds, 0.04)
        self.assertGreater(
            np.ptp(relief) * detail_scale(WADI_SANDSTONE_DETAIL)[2], 0.08
        )

    def test_sandstone_beds_hold_their_world_height_and_vary_across_spans(self):
        span = detail_scale(SANDSTONE_DETAIL)[0]
        heights = np.linspace(3, 29, 700)

        def bedding(z, datum):
            shift = np.sin(z[:, None] * BEDDING_ANGULAR + bedding_phase(datum))
            return (z + datum % span + shift @ BEDDING_AMPLITUDE_M) / span

        original = bedding(heights, 14.78)
        recentered = bedding(heights + 4, 10.78)
        np.testing.assert_allclose(original, recentered)
        relief = ground_detail(SANDSTONE_DETAIL)[..., 2]

        def sample(depth):
            return map_coordinates(
                relief,
                (depth * len(relief), np.full(len(depth), 112.0)),
                order=1,
                mode="grid-wrap",
            )

        profile = sample(original)
        for multiple in (1, 2, 3, 4):
            repeated = sample(bedding(heights + multiple * span, 14.78))
            self.assertLess(abs(np.corrcoef(profile, repeated)[0, 1]), 0.25)

    def test_distant_forest_keeps_stand_structure_without_excessive_crown_slopes(self):
        height = ground_detail(CANOPY_DETAIL)[:, :, 2]
        span, _, amplitude = detail_scale(CANOPY_DETAIL)
        pitch = span / len(height)
        frequency = np.fft.fftfreq(len(height), pitch)
        radius = np.hypot(frequency[:, None], frequency[None, :])
        power = np.abs(np.fft.fft2(height - height.mean())) ** 2
        stand = (radius >= 1 / 160) & (radius <= 1 / 32)
        self.assertGreater(power[stand].sum() / power.sum(), 0.13)
        for axis in (0, 1):
            slope = amplitude / pitch * (height - np.roll(height, 1, axis))
            rms = np.sqrt(np.mean(slope**2))
            self.assertGreater(rms, 0.025)
            self.assertLess(rms, 0.070)
            seam = slope.take(0, axis=axis)
            self.assertLess(np.sqrt(np.mean(seam**2)), 1.20 * rms)

    def test_canopy_sampling_disrupts_repetition_across_stands(self):
        texture = ground_detail(CANOPY_DETAIL)
        detail, macro, _ = detail_scale(CANOPY_DETAIL)
        for longitude, latitude, height in (
            (-119.94, 39.20, 1900),
            (138.66, 35.48, 1024),
            (10.105, 47.255, 1600),
        ):
            origin = np.r_[METRES_PER_DEGREE * [longitude, latitude], height]
            frame = DetailFrame(origin, np.ones(3))
            for channel, span in ((0, detail), (2, detail), (3, macro)):
                with self.subTest(longitude=longitude, channel=channel):
                    self.assertLess(
                        detail_correlation(frame, texture[..., channel], span, CANOPY_WARP_STRETCH),
                        0.25,
                    )

    def test_detail_keeps_its_geographic_phase_after_recentring(self):
        points = np.array([[6, 10, 1], [59, -34, -0.3], [-29, -17, 8]])
        a = DetailFrame(
            np.array([-12930050.17, 3776200.53, 1231.31]), np.array([1.204, 1.0, 1.0])
        )
        b = DetailFrame(a.origin + [77.8, -72.2, 3.7], np.array([1.205, 1.0, 1.0]))
        same_positions = (points * a.scale + a.origin - b.origin) / b.scale
        for span, stretch in zip((3.4, 54.0), WAVE_STRETCH, strict=True):
            np.testing.assert_allclose(
                texture_position(a, points, span, stretch),
                texture_position(b, same_positions, span, stretch),
                atol=2e-8,
            )

    def test_paint_follows_the_road_and_exposes_stone_where_worn(self):
        paint = SURFACE_DETAIL["pavement paint"]
        road = SURFACE_DETAIL[GROUND_BLENDS["pavement paint"]]
        self.assertEqual(detail_scale(paint), detail_scale(road))
        coat, base = ground_detail(paint), ground_detail(road)
        film = (coat[..., 2] - base[..., 2]) * detail_scale(road)[2]
        self.assertGreaterEqual(film.min(), 0)
        self.assertLessEqual(film.max(), 0.000601)
        worn, intact = film < 0.0001, film > 0.00059
        self.assertGreater(worn.mean(), 0.01)
        self.assertGreater(intact.mean(), 0.5)
        self.assertLess(coat[worn, 0].mean(), coat[intact, 0].mean())
        self.assertGreater(coat[worn, 1].mean(), coat[intact, 1].mean())

    def test_roadside_chippings_protrude_through_dust_at_the_blended_edge(self):
        detail = SURFACE_DETAIL[ROADSIDE_AGGREGATE]
        tint, roughness, height, coverage = np.moveaxis(ground_detail(detail), -1, 0)
        chips, binder = tint > 0.72, tint < 0.18
        dust = (tint > 0.4) & (tint < 0.5)
        for fragments in (chips, binder):
            self.assertGreater(fragments.mean(), 0.01)
            self.assertLess(roughness[fragments].mean(), roughness[dust].mean())
            self.assertGreater(height[fragments].mean(), height[dust].mean())
        self.assertGreater(coverage[chips].mean(), coverage[dust].mean())

    def test_rotated_asphalt_repairs_wrap_across_both_tile_edges(self):
        size = 128
        patches = np.zeros((size, size))

        def noise(scale):
            return np.full_like(patches, -2.0 if scale in (1.3, 4) else 0.0)

        def repair(centre):
            # Repeat one oblique patch so its footprint includes worn edges
            # beyond the nominal rectangle on every side.
            rng = Mock()
            rng.uniform.side_effect = [centre, 0.6, 1.4, 0.5, 0.8] * 8
            return _resurfacing(rng, noise, 16., patches)

        middle = repair((8., 8.))
        corner = repair((0., 0.))
        self.assertNotEqual(corner[-1, -1], middle[-1, -1])
        np.testing.assert_array_equal(corner, np.roll(middle, (size // 2, size // 2), axis=(0, 1)))

    def test_asphalt_repairs_remain_darker_and_smoother_after_filtering(self):
        detail = SURFACE_DETAIL["road"]
        packed = ground_detail(detail)
        bias, gain, slope, offset = detail_response(detail, SURFACES["road"][1])
        # Resolve the maintenance cuts after individual stones disappear.
        pitch = detail_scale(detail)[1] / len(packed)
        age = gaussian_filter(packed[..., 3], 0.1 / pitch, mode="wrap")
        fresh, old = age < 0.25, age > 0.55
        self.assertGreater(fresh.mean(), 0.01)
        self.assertGreater(old.mean(), fresh.mean())
        albedo = packed[..., 0].mean() * (bias + gain * age)
        roughness = packed[..., 1].mean() + (age - 0.5) * slope + offset
        self.assertLess(albedo[fresh].mean(), 0.85 * albedo[old].mean())
        self.assertLess(roughness[fresh].mean(), roughness[old].mean())

    def test_sidewalk_chips_and_open_pores_have_distinct_optical_profiles(self):
        detail = SURFACE_DETAIL["sidewalk"]
        tone, roughness, relief, _ = ground_detail(detail).transpose(2, 0, 1)
        height = (relief - 0.5) * detail_scale(detail)[2]
        chips = height > 0.0008
        pores = height < -0.0007
        paste = abs(height) < 0.0001
        for mask in (chips, pores, paste):
            self.assertGreater(mask.mean(), 0.01)
        self.assertGreater((tone[chips] < 0.30).mean(), 0.10)
        self.assertGreater((tone[chips] > 0.60).mean(), 0.10)
        self.assertLess(tone[pores].mean(), tone[paste].mean())
        self.assertLess(roughness[chips].mean(), roughness[paste].mean())
        self.assertGreater(roughness[pores].mean(), roughness[paste].mean())
        self.assertLess(abs(height).max(), 0.003)

    def test_exposed_walk_aggregate_keeps_coherent_faces_after_filtering(self):
        detail = SURFACE_DETAIL["sidewalk"]
        tone, roughness, relief, _ = ground_detail(detail).transpose(2, 0, 1)
        chips = (relief - 0.5) * detail_scale(detail)[2] > 0.0008
        # Adjacent high samples share a mineral face more often than two
        # arbitrary samples. Check both directions including the tile seam.
        for axis in (0, 1):
            neighbours = chips & np.roll(chips, 1, axis)
            difference = np.abs(tone - np.roll(tone, 1, axis))
            self.assertGreater(neighbours.mean(), 0.4 * chips.mean())
            self.assertLess(difference[neighbours].mean(), tone[chips].std() / 8)
        # Two-by-two filtering still separates polished faces from paste.
        def filtered(channel):
            return channel.reshape(len(channel) // 2, 2, -1, 2).mean(axis=(1, 3))

        coverage = filtered(chips)
        finish = filtered(roughness)
        self.assertLess(finish[coverage >= 0.75].mean(), finish[coverage == 0].mean() - 0.06)

    def test_concrete_role_controls_finish_with_the_same_texture(self):
        sill, wall = "window sill", "retaining wall"
        detail = SURFACE_DETAIL[sill]
        self.assertEqual(SURFACE_DETAIL[wall], detail)
        packed = ground_detail(detail)
        _, _, variation, sill_bias = detail_response(detail, SURFACES[sill][1])
        _, _, _, wall_bias = detail_response(detail, SURFACES[wall][1])
        sampled = packed[..., 1] + (packed[..., 3] - 0.5) * variation
        sill_roughness = np.clip(sampled + sill_bias, 0, 1)
        wall_roughness = np.clip(sampled + wall_bias, 0, 1)
        self.assertGreater(float(wall_roughness.mean() - sill_roughness.mean()), 0.09)
        self.assertGreater(float(sill_roughness.std()), 0.01)
        self.assertLess(surface_detail_scale(detail, sill)[2], surface_detail_scale(detail, wall)[2])

    def test_mineral_regions_keep_phase_across_tile_origins_and_the_dateline(self):
        origin = np.r_[METRES_PER_DEGREE * [179.99, 54.3], 15.0]
        other_origin = origin + np.r_[METRES_PER_DEGREE * [-359.98, 0.02], 31.0]
        first = DetailFrame(origin, np.array([1.42, 1.0, 1.0]))
        second = DetailFrame(other_origin, np.array([1.421, 1.0, 1.0]))
        points = np.array([[75.0, -8.0], [791.0, 233.0]])
        wrapped = origin[:2] - other_origin[:2] - METRES_PER_DEGREE * [360, 0]
        recentered = (points * first.scale[:2] + wrapped) / second.scale[:2]
        first_waves, first_phase = regional_waves(first, METRES_PER_DEGREE)
        second_waves, second_phase = regional_waves(second, METRES_PER_DEGREE)
        np.testing.assert_allclose(
            np.sin(points @ first_waves.T + first_phase),
            np.sin(recentered @ second_waves.T + second_phase),
            atol=1e-11,
        )

    def test_shared_mineral_details_span_thousands_of_quantized_finish_parameters(self):
        frame = DetailFrame(np.zeros(3), np.ones(3))
        waves, phase = regional_waves(frame, METRES_PER_DEGREE)
        points = np.mgrid[-179:180:160j, -81:81:77j].reshape(2, -1).T * METRES_PER_DEGREE
        signals = np.sin(points @ waves.T + phase)
        a, b = REGIONAL_WAVE_WEIGHTS
        field = a * signals + b * np.roll(signals, -1, axis=1)
        variants = {}
        for role in ("road", "sidewalk", "bridge structural concrete", "wall"):
            detail = SURFACE_DETAIL[role]
            tone, aggregate, roughness = (field * regional_variation(detail)).T
            colour, base_roughness = SURFACES[role]
            albedo = (
                (1 + tone[:, None])
                * (1 + aggregate[:, None] * np.asarray(aggregate_tint_slope(detail)))
                * colour
            )
            parameters = np.column_stack((albedo, base_roughness + roughness))
            self.assertTrue(np.all((parameters > 0) & (parameters < 1)))
            variants[role] = len(np.unique(np.rint(255 * parameters), axis=0))
        self.assertGreater(min(variants.values()), 700)
        self.assertGreater(sum(variants.values()), 10000)

    def test_neighbouring_detail_spans_do_not_copy_the_surface_pattern(self):
        cipo = np.r_[METRES_PER_DEGREE * [-43.5928008, -19.3787856], 800.5]
        for recipe, origin in (
            ("asphalt", np.r_[METRES_PER_DEGREE * [-104.997577, 39.757134], 1605.0]),
            ("concrete", np.r_[METRES_PER_DEGREE * [153.023, -27.467], 22.0]),
            ("plaster", np.r_[METRES_PER_DEGREE * [16.373, 48.208], 174.0]),
            ("soil", cipo),
            ("sandy clay loam", cipo),
            (ROADSIDE_AGGREGATE, cipo),
            ("gravelly soil", [-12930050.17, 3776200.53, 1231.31]),
            ("grass", [15380536.2, 4014154.0, 1633.0]),
            ("leaf litter", [15380536.2, 4014154.0, 1633.0]),
            (CYPRESS_LITTER, np.r_[METRES_PER_DEGREE * [-81.1505, 25.8681], 1.0]),
            ("birch forest floor", ABISKO_ORIGIN),
            ("birch forest footpath", ABISKO_ORIGIN),
            ("sonoran gravelly soil", SAGUARO_ORIGIN),
            ("sonoran footpath", SAGUARO_ORIGIN),
            (SAND_DETAIL, [1722241, -2747831, 612]),
            (TREAD_DETAIL, [-4772473, -289249, 37]),
            (WADI_FRACTURE_DETAIL, np.r_[METRES_PER_DEGREE * [35.41, 29.558], 993.0]),
            (BED_MATERIAL, np.r_[METRES_PER_DEGREE * [16.5056821, 48.22656259], 152.0]),
        ):
            self.assertIn(recipe, VARIED_DETAILS)
            frame = DetailFrame(np.array(origin), np.ones(3))
            texture = ground_detail(recipe)
            for band, stretch in enumerate(WAVE_STRETCH):
                for channel in (0, 2) if band == 0 else (3,):
                    with self.subTest(recipe=recipe, channel=channel):
                        span = detail_scale(recipe)[band]
                        self.assertLess(
                            detail_correlation(
                                frame, texture[:, :, channel], span, stretch
                            ),
                            0.35,
                        )

    def test_sand_treads_and_slip_faces_have_subdued_relief(self):
        open_sand = ground_detail(SAND_DETAIL)
        tread = ground_detail(TREAD_DETAIL)
        slip = ground_detail(SLIP_FACE_DETAIL)
        np.testing.assert_array_equal(open_sand[..., 3], tread[..., 3])
        np.testing.assert_array_equal(open_sand[..., 3], slip[..., 3])

        def ripple_slope(texture, recipe):
            span, _, height = detail_scale(recipe)
            filtered = gaussian_filter(texture[..., 2], 3, mode="wrap")
            slope = (np.roll(filtered, 1, axis=0) - filtered) * height
            return slope.std() * texture.shape[0] / span

        self.assertLess(
            ripple_slope(tread, TREAD_DETAIL),
            0.7 * ripple_slope(open_sand, SAND_DETAIL),
        )
        self.assertEqual(SURFACE_DETAIL["Jalapão dune sand"], SLIP_FACE_DETAIL)
        self.assertIn(SLIP_FACE_DETAIL, VARIED_DETAILS)
        slope = ripple_slope(slip, SLIP_FACE_DETAIL)
        self.assertGreater(slope, 0.001)
        self.assertLess(slope, 0.35 * ripple_slope(open_sand, SAND_DETAIL))

    def test_beach_sand_uses_shared_grains_with_a_flatter_tread(self):
        profile = SAND_PROFILES["pale-mixed-beach"]
        submerged = SAND_BED_BLENDS[SAND_BED_MATERIALS[profile.sand]]
        self.assertEqual(SURFACE_DETAIL[submerged], BEACH_DETAIL)
        self.assertEqual(SURFACE_DETAIL[profile.sand], BEACH_DETAIL)
        self.assertEqual(SURFACE_DETAIL[profile.tread], BEACH_TREAD_DETAIL)
        sand, tread = (ground_detail(recipe) for recipe in (BEACH_DETAIL, BEACH_TREAD_DETAIL))
        np.testing.assert_array_equal(sand[..., 0], tread[..., 0])
        np.testing.assert_array_equal(sand[..., 3], tread[..., 3])
        self.assertGreater(sand[..., 2].std(), 2 * tread[..., 2].std())
        self.assertIn(BEACH_DETAIL, VARIED_DETAILS)
        self.assertIn(BEACH_TREAD_DETAIL, VARIED_DETAILS)

    def test_beach_margin_varies_along_the_edge_and_replays_at_recentered_origin(self):
        source = SimpleNamespace(lon=55.827, lat=-4.37, metres=np.array([111000., 111132.]))
        edge = LineString([(-40, 0), (40, 0)])
        points = np.array([[-13, 0], [-13, 2.4], [17, 2.4], [17, 4.8]])
        variation = {"seed": 2083, "variation_m": 1.85}
        weights = sand_margin(edge, points, 4.8, source=source, **variation)
        np.testing.assert_array_equal(weights[[0, 3]], [1, 0])
        self.assertNotAlmostEqual(weights[1], weights[2])
        delta = np.array([3., -8.])
        shifted = SimpleNamespace(
            lon=source.lon + delta[0] / source.metres[0],
            lat=source.lat + delta[1] / source.metres[1],
            metres=source.metres,
        )
        translated = shapely.transform(edge, lambda xy: xy - delta)
        np.testing.assert_array_equal(
            sand_margin(translated, points - delta, 4.8, source=shifted, **variation),
            weights,
        )

    def test_clay_cracks_and_patina_vary_at_both_deadvlei_views(self):
        texture = ground_detail(DRY_CLAY)
        fine, broad, _ = detail_scale(DRY_CLAY)
        for lon, lat, height in (
            (15.2929439, -24.7597257, 561.5),
            (15.2925325, -24.7583589, 562.0),
        ):
            frame = DetailFrame(
                np.r_[METRES_PER_DEGREE * [lon, lat], height],
                np.array((1.1006, 1.0033, 1)),
            )
            for channel, span, stretch in (
                (0, fine, WAVE_STRETCH[0]),
                (2, fine, WAVE_STRETCH[0]),
                (3, broad, WAVE_STRETCH[1]),
            ):
                with self.subTest(latitude=lat, channel=channel):
                    self.assertLess(
                        detail_correlation(
                            frame, texture[:, :, channel], span, stretch
                        ),
                        0.35,
                    )

    def test_pan_cuts_ground_on_its_existing_grade_and_blends_to_the_dune(self):
        outline = box(-15, -17, 19, 14)
        inner = box(-3, -5, 7, 2)
        pan = DryPan(outline, outline.boundary, inner.boundary)
        vertices, faces = ground(-27, 27)
        surfaces = {}
        for name, points, triangles in pan.regional_surfaces("sand", vertices, faces):
            xyz = points[triangles]
            np.testing.assert_allclose(xyz[:, :, 2], xyz[:, :, :2] @ [0.11, 0.02])
            polygons = shapely.polygons(xyz[:, :, :2])
            surface = shapely.union_all(polygons)
            surfaces.setdefault(name, []).append(surface)
        clay = shapely.union_all(surfaces[DRY_CLAY])
        sand = shapely.union_all(surfaces["sand"])
        self.assertAlmostEqual(clay.symmetric_difference(outline).area, 0)
        self.assertAlmostEqual(clay.intersection(sand).area, 0)
        self.assertAlmostEqual(clay.union(sand).area, 54 * 46)
        np.testing.assert_allclose(
            pan.sand_weights([(-15, 0, 0), (-9, 0, 0), (-3, 0, 0)]),
            [1, 0.5, 0],
        )
        self.assertEqual(
            [name for name, _, _ in pan.regional_surfaces("road", vertices, faces)],
            ["road"],
        )
        tread = SAND_PROFILES["namib-dune"].tread
        points = np.array([(-17, -1, 0), (-15, -1, 0), (-15, 1, 0), (-14, 0, 0)])
        local = list(pan.local_surfaces(tread, points, [[0, 1, 2], [1, 3, 2]]))
        self.assertEqual([name for name, _, _ in local], [DRY_CLAY, tread])
        for _, batch_vertices, _ in local:
            self.assertIs(batch_vertices, points)

    def test_summit_granite_fissures_and_patina_vary_on_sloped_ground(self):
        recipe = "summit granite"
        texture = ground_detail(recipe)
        fine, broad, _ = detail_scale(recipe)
        for lon, lat, height in (
            (116.56273377, 6.06616945, 3790),
            (116.56188341, 6.06702821, 3831),
        ):
            frame = DetailFrame(
                np.r_[METRES_PER_DEGREE * [lon, lat], height], np.ones(3)
            )
            for channel, span, stretch in (
                (0, fine, WAVE_STRETCH[0]),
                (2, fine, WAVE_STRETCH[0]),
                (3, broad, WAVE_STRETCH[1]),
            ):
                for slope in ((0, 0), (-0.27, 0.16)):
                    with self.subTest(latitude=lat, channel=channel, slope=slope):
                        self.assertLess(
                            detail_correlation(
                                frame, texture[:, :, channel], span, stretch, slope
                            ),
                            0.35,
                        )

    def test_bark_does_not_repeat_up_or_across_the_bole(self):
        for recipe, origin in (
            ("redwood bark", [-13804410.7, 4596854.4, 53.0]),
            ("mangrove bark", [-9195877.1, 3094739.5, 0.5]),
            ("mountain birch bark", ABISKO_ORIGIN),
            (
                "soaptree yucca bark",
                np.r_[METRES_PER_DEGREE * [-106.2126789, 32.79183023], 1221.5],
            ),
            (CAMELTHORN_BARK, [1702402.72, -2751597.84, 561.5]),
        ):
            frame = DetailFrame(np.array(origin), np.ones(3))
            texture = ground_detail(recipe)
            for band, stretch in enumerate(WAVE_STRETCH):
                span = detail_scale(recipe)[band]
                x, z = np.meshgrid(np.linspace(0, span, 120), np.linspace(0, span, 120))
                points = np.column_stack((x.ravel(), np.zeros(x.size), z.ravel()))
                channel = texture[:, :, 2 if band == 0 else 3]
                for multiple in (1, 2, 4):
                    with self.subTest(recipe=recipe, band=band, spans=multiple):
                        shift = multiple * span
                        positions = np.vstack(
                            (points, points + [shift, 0, 0], points + [0, 0, shift])
                        )
                        uv = texture_position(frame, positions, span, stretch)
                        samples = map_coordinates(
                            channel,
                            uv[:, (2, 0)].T * len(channel),
                            order=1,
                            mode="grid-wrap",
                        ).reshape(3, -1)
                        correlation = np.corrcoef(samples)[0, 1:]
                        self.assertLess(np.max(np.abs(correlation)), 0.35)

    def test_sand_overlay_preserves_mesh_support_and_uses_mapped_coverage(self):
        scene = object.__new__(SceneView)
        scene.source = None
        scene.summit_atlas = None
        scene.birch_atlas = None
        scene.mangrove_atlas = None
        scene.sand = SAND_PROFILES["namib-dune"]
        scene.soil_surfaces = {}
        scene.sand_area = mapped_sand(
            [
                ("landcover", box(-2, -3, 0, 3), {"class": "sand"}),
                ("landcover", box(0, -3, 2, 3), {"class": "rock"}),
            ]
        )
        vertices = [
            (-1, 0, 1),
            (-0.5, 0, 2),
            (-1, 1, 1),
            (1, 0, 2),
            (1.5, 0, 2),
            (1, 1, 2),
        ]
        faces = [[0, 1, 2], [3, 4, 5]]
        batches = list(scene.local_material("ground", vertices, faces))
        self.assertEqual([batch[0] for batch in batches], [scene.sand.sand, "ground"])
        for batch, face in zip(batches, faces, strict=True):
            self.assertIs(batch[1], vertices)
            np.testing.assert_array_equal(batch[2], [face])
        self.assertEqual(
            [
                batch[0]
                for batch in scene.local_material("rail ballast", vertices, faces)
            ],
            ["rail ballast"],
        )

        scene.local = LocalGeometry()
        edge = LineString([(0, -2), (0, 2)])
        scene.local.support.mineral_trail_edges = edge
        width = SAND_TRAIL_SHOULDER_M
        route = [(0, 0, 0), (width / 2, 0, 0), (width, 0, 0)]
        scene.local.geometry["unpaved path"] = route, []
        np.testing.assert_allclose(
            scene.ground_blend(scene.sand.tread, route), [1, 0.5, 0]
        )

        scene.sand = SAND_PROFILES["granitic-shore"]
        scene.observed_sand_surfaces = scene.sand.margin_surfaces
        self.assertIsNone(scene.ground_blend(scene.sand.sand, vertices))
        batches = list(scene.local_material("grass", vertices, faces))
        self.assertEqual([batch[0] for batch in batches], [scene.sand.sand, "grass"])
        for batch, face in zip(batches, faces, strict=True):
            self.assertIs(batch[1], vertices)
            np.testing.assert_array_equal(batch[2], [face])

    def test_regional_sand_cuts_the_footprint_without_changing_solved_heights(self):
        vertices, faces = ground(0, 20)
        substrate = box(6, -30, 16, 30)
        area = {"regional soil": 0.0, "gypsum sand": 0.0}
        for name, xyz, indices in regional_sand(
            "regional soil", vertices, faces, substrate, "gypsum sand"
        ):
            triangles = xyz[np.asarray(indices)]
            np.testing.assert_allclose(
                triangles[..., 2], triangles[..., :2] @ [0.11, 0.02]
            )
            area[name] += shapely.area(shapely.polygons(triangles[..., :2])).sum()
        np.testing.assert_allclose(list(area.values()), [460, 460], atol=1e-4)

    def test_sand_vegetation_margin_grades_cover_on_the_existing_support(self):
        source = SimpleNamespace(
            lon=174.476, lat=-36.987, metres=np.array([89000, 111132])
        )
        profile = SAND_PROFILES["coastal-ironsand"]
        margin = SandVegetationMargin(profile, box(-50, -40, 0, 40), source, 2083)
        xy = np.array([[0, 0], [5, 0], [18, 0], [28, 0]])
        sand = margin.sand_fraction(xy)
        self.assertEqual(sand[0], 1)
        self.assertGreater(sand[1], 0)
        self.assertLess(sand[1], 1)
        np.testing.assert_array_equal(sand[2:], 0)
        np.testing.assert_array_equal(margin.grass_density(xy), 1 - sand)

        vertices, faces = ground(0, 32)
        material = profile.vegetation_surfaces["grass"]
        areas = {"grass": 0.0, material: 0.0}
        for name, xyz, indices in margin.surfaces("grass", vertices, faces):
            triangles = xyz[np.asarray(indices)]
            np.testing.assert_allclose(
                triangles[..., 2], triangles[..., :2] @ [0.11, 0.02], atol=1e-12
            )
            areas[name] += shapely.area(shapely.polygons(triangles[..., :2])).sum()
        self.assertEqual(GROUND_BLENDS[material], profile.sand)
        np.testing.assert_allclose(list(areas.values()), [14 * 46, 18 * 46])

    def test_wadi_sand_uses_one_ground_recipe_across_near_and_regional_batches(self):
        scene = object.__new__(SceneView)
        scene.sand = SAND_PROFILES["wadi-valley"]
        scene.sand_footprint = box(-1, -10, 0, 10)
        scene.substrate_blends = {}
        self.assertEqual(GROUND_BLENDS[scene.sand.sand], scene.sand.margin_ground)
        positions = (0, 2000, 2300, 2575, 2800, 3000, 3100)
        vertices = [(x, y, 0) for x in positions for y in (-1, 1)]
        faces = [(0, 1, 2), (4, 7, 8), (10, 11, 12)]
        for name in ("ground", "sand", "regional soil", "bare rock", "scree"):
            batches = list(scene.sand_parent_surfaces(name, vertices, faces))
            self.assertEqual(
                [batch[0] for batch in batches[:2]], [scene.sand.margin_ground, name]
            )
            mixed, points, _ = batches[2]
            self.assertEqual(GROUND_BLENDS[mixed], scene.sand.margin_ground)
            np.testing.assert_allclose(scene.ground_blend(mixed, points), [1, 0.5, 0])

    def test_sand_tread_fades_into_the_same_unpaved_path(self):
        scene = object.__new__(SceneView)
        scene.local = LocalGeometry()
        scene.source = None
        scene.summit_atlas = scene.birch_atlas = scene.mangrove_atlas = None
        scene.evaporite_atlas = None
        scene.soil_surfaces = {}
        scene.sand = SAND_PROFILES["volcaniclastic-dune"]
        width = scene.sand.transition_m
        scene.sand_area = box(0, -8, 20, 8)
        scene.sand_core = scene.sand_area.buffer(-width)
        scene.sand_edge = scene.sand_area.boundary
        vertices = [
            (x + dx, dy, 0) for x in (-2, 1, 6) for dx, dy in ((0, 0), (0, 1), (1, 0))
        ]
        triangles = [(0, 1, 2), (3, 4, 5), (6, 7, 8)]
        batches = list(scene.local_material("unpaved path", vertices, triangles))
        self.assertEqual(
            [name for name, _, _ in batches],
            [scene.sand.tread_margin, scene.sand.tread, "unpaved path"],
        )
        for (_, xyz, faces), tri in zip(
            batches, (triangles[1], triangles[2], triangles[0])
        ):
            self.assertIs(xyz, vertices)
            np.testing.assert_array_equal(faces, [tri])
        boundary = [(0, 0, 0), (width / 2, 0, 0), (width, 0, 0)]
        np.testing.assert_allclose(
            scene.ground_blend(scene.sand.tread_margin, boundary), [1, 0.5, 0]
        )

    def test_ironsand_tread_join_is_independent_of_bare_sand_and_gravel(self):
        scene = object.__new__(SceneView)
        scene.local = LocalGeometry()
        scene.source = None
        scene.summit_atlas = scene.birch_atlas = scene.mangrove_atlas = None
        scene.evaporite_atlas = None
        scene.soil_surfaces = {}
        scene.sand = SAND_PROFILES["coastal-ironsand"]
        scene.sand_area = box(0, -8, 20, 8)
        width = scene.sand.tread_transition_width
        scene.sand_core = scene.sand_area.buffer(-width)
        scene.sand_edge = scene.sand_area.boundary
        scene.local.support.native_footpaths = box(-4, -1, 12, 1)
        vertices = [
            (x + dx, y + dy, 0)
            for x, y in ((1, 0), (6, 0), (1, 4))
            for dx, dy in ((0, 0), (0, 0.5), (1, 0))
        ]
        faces = [(0, 1, 2), (3, 4, 5), (6, 7, 8)]
        batches = list(scene.local_material("unpaved path", vertices, faces))
        self.assertEqual(
            [name for name, _, _ in batches],
            [scene.sand.tread_margin, scene.sand.tread, "unpaved path"],
        )
        for (_, points, batch), expected in zip(batches, faces, strict=True):
            self.assertIs(points, vertices)
            np.testing.assert_array_equal(batch, [expected])

        samples = [(0, 0, 0), (width / 2, 0, 0), (width, 0, 0)]
        scene.local.support.mineral_trail_edges = LineString([(0, 0.9), (10, 0.9)])
        weights = scene.ground_blend(scene.sand.tread_margin, samples)
        np.testing.assert_allclose(weights, [[1, 0], [0.5, 0], [0, 0]])
        verge = [(x, 0.9, z) for x, _, z in samples]
        np.testing.assert_allclose(
            scene.ground_blend(scene.sand.tread_margin, verge),
            [[1, 1], [0.5, 1], [0, 1]],
        )
        self.assertIsNone(scene.ground_blend(scene.sand.sand, samples))

    def test_block_has_closed_outward_faces_and_never_occupies_the_route(self):
        vertices, faces = cube_surface(5)
        edges = np.sort(
            np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]])),
            axis=1,
        )
        _, count = np.unique(edges, axis=0, return_counts=True)
        np.testing.assert_array_equal(count, np.full(len(count), 2))
        tri = vertices[faces]
        normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        self.assertTrue((np.einsum("ni,ni->n", normals, tri.mean(axis=1)) > 0).all())
        source = SimpleNamespace(
            lon=-116.17, lat=34.01, metres=np.array([92000, 111000])
        )
        atlas = SimpleNamespace(
            evidence_windows=lambda *_: [(-117, 33, -116, 35)],
            geology_cells=lambda lat, lon: np.ones(len(lat), dtype=int),
            geology_mask=lambda indices, codes: np.full(
                len(indices), "JOTR-GRI:Khv" in codes
            ),
            observed_cells=lambda lat, lon: (np.ones(len(lat), dtype=int), None),
            observation_mask=lambda indices, codes: np.ones(len(indices), dtype=bool),
        )
        xy = np.array([[0.0, 0], [13.0, 2]])
        with patch(
            "outshine.terrain.granodiorite.tile_sites",
            side_effect=lambda *args, **kwargs: iter([(xy, np.zeros((2, 3)))]),
        ):
            field = rock_field(
                atlas,
                source,
                {"ground": ground(-27, 27), "road": ground(-2, 2)},
                np.zeros(2),
                39,
            )
        self.assertIsNotNone(field)
        self.assertGreater(field.footprints.distance(box(-2, -23, 2, 23)), 0.28)
