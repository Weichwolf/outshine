import unittest
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import shapely
from affine import Affine
from outshine.geometry.raster import paint_cells
from outshine.terrain.cover_transition import (
    DETAIL_SIGMA_M,
    DETAIL_WARP_M,
    TRANSITION_SIGMA_M,
    TRANSITION_WARP_M,
    UNMAPPED,
    transition_pixels,
)
from outshine.terrain.ground_surface import clip_route_areas
from outshine.terrain.quartzite import BALDIM_SOURCE, QUARTZITE_UNITS, quartzite_cover
from outshine.terrain.regional_cover import (
    REGIONAL_CODES,
    WoodlandCover,
    regional_cover_footprints,
)
from outshine.terrain.substrates.soil.mineral import OCHRE_CLAY_LOAM_SURFACE
from outshine.vegetation import cerrado, fynbos
from outshine.vegetation.chenopod_shrubland import ANNUAL_SALTBUSH
from outshine.vegetation.forest_inventory import ForestInventory
from outshine.vegetation.grass_season import (
    EASTERN_JAVA_BALI_RAIN_FORESTS,
    NORTHERN_SHORTGRASS_PRAIRIE,
    seasonal_straw,
)
from outshine.vegetation.landscape_cover import (
    _verge_obstacles,
    coastal_scrub_landscape,
    landscape_cover,
    montane_forest_cover,
    paramo_ground_detail,
    seasonal_grass_landscape,
)
from outshine.vegetation.observed_low import opening_footprint
from outshine.vegetation.open_cover import RegionalOpenCover
from outshine.vegetation.snow_tussock import (
    MAP_UNIT,
    crown_distance,
    crown_opacity,
    geometry_share,
)
from outshine.vegetation.snow_tussock import (
    habitat as tussock_habitat,
)
from shapely.geometry import LineString, Point, box

LATITUDE = -50.98
LONGITUDE = -72.8
METRES = np.array([70000, 111132])


def fixture_cover(offset=(0, 0)):
    shift = np.array(offset)
    lon, lat = np.array([LONGITUDE, LATITUDE]) + shift / METRES
    source = SimpleNamespace(
        lon=lon,
        lat=lat,
        metres=METRES,
        features=[
            (
                "transportation",
                LineString(np.array([[-300, 225], [300, 225]]) - shift),
                {"class": "service", "surface": "unpaved"},
            ),
            (
                "water",
                box(*(np.array([50, 250, 130, 320]) - np.tile(shift, 2))),
                {},
            ),
        ],
    )
    atlas = SimpleNamespace(
        community_indices={"CHL-2017:P70": 1},
        contains_ecoregions=lambda bounds, regions: False,
        community_windows=lambda bounds: [(-72.807, -50.987, -72.793, -50.973)],
        land_cells=lambda latitude, longitude: (
            np.where(longitude < LONGITUDE, 60, 30),
            np.full(len(latitude), 561),
        ),
        community_mask=lambda latitude, longitude, codes: np.ones(
            len(latitude), dtype=bool
        ),
    )
    return RegionalOpenCover(atlas, source, datetime(2026, 12, 29, tzinfo=UTC))


def sample_pixel(product, xy):
    east, north, sx, sy = product.transform
    height, width = product.pixels.shape[:2]
    x, y = np.floor((np.array(xy) - [east, north]) * [sx * width, sy * height]).astype(
        int
    )
    return product.pixels[y, x]


class LandscapeCoverTest(unittest.TestCase):
    def test_shared_woodland_keeps_tile_boundaries_and_openings(self):
        prior = shapely.MultiPolygon([box(0, 0, 9, 4), box(2, 5, 7, 8)])
        woodland = WoodlandCover(prior)
        opening = box(3, 1, 6, 3)
        surface = woodland.surface
        for x in (0, 4, 8):
            domain = box(x, 0, x + 4, 8)
            cover = regional_cover_footprints(
                {}, (x, 8), (x + 4, 0), domain, woodland, opening,
                infer_floodplain_wood=False,
            )
            expected = shapely.union_all([None, clip_route_areas([prior], domain)])
            self.assertEqual(cover[REGIONAL_CODES["regional wood"]].wkb, expected.difference(opening).wkb)
            self.assertIs(woodland.surface, surface)

    def test_cover_runs_match_inclusive_point_queries(self):
        x = np.arange(-200, 201, dtype=float)
        y = np.arange(-150, 151, dtype=float)
        frame = box(-240, -130, 12, 130).difference(box(-120, -80, -20, 70))
        triangle = shapely.Polygon([(20, -130), (180, 110), (195, -140)])
        for area in (box(-200, -130, 60, 20), shapely.MultiPolygon([frame, triangle]),
                     shapely.affinity.translate(triangle, xoff=1e-13)):
            labels = np.full((len(y), len(x)), UNMAPPED, dtype=np.uint8)
            paint_cells(labels, x, y, area, 7)
            expected = shapely.intersects_xy(area, x[None], y[:, None])
            np.testing.assert_array_equal(labels, np.where(expected, 7, UNMAPPED))

    def test_verge_keeps_whole_obstacles_and_the_outer_fade(self):
        extent = (-10, -10, 10, 10)
        route = box(-12, -2, 4, -1)
        island = box(-4, -4, 4, 4)
        water = box(-16, -6, 6, 6).difference(island)
        outside = box(11, 2, 14, 8)
        remote = box(100, 0, 106, 8)
        blocked = shapely.MultiPolygon([water, outside, remote])
        local = _verge_obstacles(route, blocked, extent, 1.6)
        self.assertTrue(local.covers(water))
        self.assertTrue(local.covers(outside))
        self.assertFalse(local.intersects(remote))
        self.assertFalse(local.intersects(Point(0, 0)))
        window = box(*extent)
        expected = blocked.union(route).buffer(1.6, quad_segs=2).intersection(window)
        actual = local.buffer(1.6, quad_segs=2).intersection(window)
        self.assertLess(actual.symmetric_difference(expected).area, 1e-10)

    def test_aspen_landscape_carries_seasonal_colour_and_keeps_water_clear(self):
        source = SimpleNamespace(lat=39.0, lon=-107.0, metres=np.array([86_000, 111_000]))
        west, south = np.array([100.0, -130.0]) / source.metres + [source.lon, source.lat]
        east, north = np.array([1800.0, 130.0]) / source.metres + [source.lon, source.lat]
        stands = (({"landfire_evt": 7011}, box(west, south, east, north)),)
        water = box(1190, -100, 1340, 100)
        covers = []
        for month, day in ((7, 21), (9, 25), (11, 10)):
            inventory = ForestInventory(stands, source, utc=datetime(2014, month, day, tzinfo=UTC))
            cover = montane_forest_cover(inventory, (0, 0, 0), 700, 2226, water=(water,))
            self.assertIn("distant terrain", cover.materials)
            self.assertNotIn("road", cover.materials)
            np.testing.assert_array_equal(sample_pixel(cover, (200, 0)), 0)
            np.testing.assert_array_equal(sample_pixel(cover, (1260, 0)), 0)
            covers.append(sample_pixel(cover, (1500, 0)).astype(int))
        summer, autumn, leaf_off = covers
        self.assertEqual(summer[3], autumn[3])
        self.assertGreater(autumn[3], 240)
        self.assertGreater(autumn[0], 2 * summer[0])
        self.assertLess(leaf_off[1], summer[1])

    def test_snow_tussock_transmittance_is_consistent_across_handoff(self):
        distance = np.linspace(0, 140, 29)
        presence = geometry_share(distance)
        density = np.linspace(0.08, 0.66, 7)[:, None]
        near = crown_opacity(density, 1 - presence)
        material = crown_opacity(density, presence)
        full = np.broadcast_to(crown_opacity(density, 0), near.shape)
        np.testing.assert_allclose(near + material * (1 - near), full, atol=1e-12)
        self.assertTrue(np.all(material[:, 0] == 0))
        self.assertTrue(np.all(near[:, -1] == 0))
        self.assertTrue(np.all(np.diff(material, axis=1) >= 0))

    def test_snow_tussock_handoff_accounts_for_height_above_each_support(self):
        xy = np.array([[0.0, 0.0], [20.0, 0.0], [20.0, 0.0], [4.0, 0.0]])
        height = np.array([0.0, 60.0, -120.0, -np.inf])
        share = geometry_share(crown_distance(xy, height, np.zeros(3)))
        self.assertEqual(share[0], 1)
        self.assertGreater(share[1], 0)
        self.assertLess(share[1], 1)
        np.testing.assert_array_equal(share[2:], 0)
        altitude = np.array([0.0, 0.0, 165.0])
        aerial = geometry_share(crown_distance(xy, height, altitude))
        np.testing.assert_array_equal(aerial, 0)
        np.testing.assert_allclose(crown_opacity(0.5, aerial), crown_opacity(0.5, 0))

    def test_snow_tussock_ignores_mixed_built_pixels_only_at_a_mapped_road(self):
        xy = np.array([[0, 0], [0, 8], [0, 30], [5, 8], [10, 8], [-10, 8]], dtype=float)
        source = SimpleNamespace(
            metres=np.array([78000, 111132]),
            features=(("transportation", LineString(((-40, 0), (40, 0))), {"class": "primary"}),),
        )
        cover = SimpleNamespace(
            source=source,
            coordinates=lambda points: points.T,
            land_cells=lambda points, **kwargs: (np.array([50, 50, 50, 80, 0]), None),
            atlas=SimpleNamespace(
                observation_indices={MAP_UNIT: 1},
                observed_cells=lambda lat, lon: (np.array([1, 1, 1, 1, 1, 0]), None),
                observation_mask=lambda codes, units: codes == 1,
                native_mask=lambda lat, lon, taxon: np.ones(len(lat), dtype=bool),
            ),
        )
        np.testing.assert_array_equal(tussock_habitat(cover, xy), [1, 1, 0, 0, 0, 0])

    def test_vector_scrub_reaches_headlands_outside_the_atlas_raster_window(self):
        footprint = box(2350, 90, 2650, 210).difference(box(2460, 120, 2500, 170))
        cover = coastal_scrub_landscape(fixture_cover(), footprint, 2228)
        self.assertIn("distant terrain", cover.materials)
        self.assertGreater(sample_pixel(cover, (2430, 150))[3], 190)
        np.testing.assert_array_equal(sample_pixel(cover, (2480, 146)), 0)
        np.testing.assert_array_equal(cover.detail.pixels, 0)

    def test_regional_material_transition_blends_both_sides_and_respects_reservations(self):
        x = np.arange(-100, 101, 5)
        y = np.arange(230, 416, 5)
        labels = np.broadcast_to((x >= 0).astype("u1"), (len(y), len(x))).copy()
        reserved = (y[:, None] >= 355) & (abs(x)[None, :] <= 12)
        labels[reserved] = UNMAPPED
        colours = {
            0: np.array([0.25, 0.19, 0.16], dtype="f4"),
            1: np.array([0.05, 0.14, 0.04], dtype="f4"),
        }
        pitch = np.array([5, 5])
        scale = {"sigma_m": TRANSITION_SIGMA_M, "warp_m": TRANSITION_WARP_M, "edge_fade": (5950, 6200)}
        first = transition_pixels(fixture_cover().source, labels, colours, x, y, pitch, 2229, **scale)
        shift = np.array([40, -20])
        second = transition_pixels(
            fixture_cover(shift).source, labels, colours, x - shift[0], y - shift[1],
            pitch, 2229, **scale,
        )
        np.testing.assert_array_equal(first[reserved], 0)
        np.testing.assert_array_equal(first[:, [0, -1]], 0)
        # Different scene origins yield the same mixture at corresponding map samples.
        row = np.flatnonzero(y == 320)[0]
        np.testing.assert_array_equal(first[row], second[row])
        self.assertGreater(first[row, x == -5, 3].item(), 240)
        self.assertGreater(first[row, x == 0, 3].item(), 240)
        line = first[row] / 255
        base = np.array([colours[code] for code in labels[row]])
        mixed = line[:, :3] + base * (1 - line[:, 3:])
        self.assertLess(abs(np.diff(mixed[:, 0])).max(), 0.10)

    def test_local_transition_is_narrow_and_preserves_water(self):
        axis = np.arange(-12, 12.01, 0.75)
        labels = np.broadcast_to((axis >= 0).astype("u1"), (len(axis), len(axis))).copy()
        water = (axis[:, None] > 5) & (abs(axis[None, :]) < 3)
        labels[water] = UNMAPPED
        colours = {0: np.array([0.21, 0.21, 0.21]), 1: np.array([0.07, 0.13, 0.05])}
        pixels = transition_pixels(
            fixture_cover().source, labels, colours, axis, axis, np.array([0.75, 0.75]), 2229,
            sigma_m=DETAIL_SIGMA_M, warp_m=DETAIL_WARP_M, edge_fade=(10, 12),
        )
        np.testing.assert_array_equal(pixels[water], 0)
        row = pixels[len(axis) // 2]
        np.testing.assert_array_equal(row[abs(axis) >= 4.5], 0)
        self.assertGreater(row[axis == -0.75, 3].item(), 240)
        self.assertGreater(row[axis == 0, 3].item(), 240)

    def test_one_natural_class_next_to_unmapped_cells_has_no_transition(self):
        axis = np.arange(300, 340, 5)
        labels = np.zeros((len(axis), len(axis)), dtype="u1")
        labels[:, 4:] = UNMAPPED
        colours = {0: np.array([0.3, 0.2, 0.1], dtype="f4")}
        self.assertIsNone(transition_pixels(
            fixture_cover().source, labels, colours, axis, axis, np.array([5, 5]), 2229,
            sigma_m=TRANSITION_SIGMA_M, warp_m=TRANSITION_WARP_M, edge_fade=(5950, 6200),
        ))

    def test_open_grass_cures_in_local_dry_or_autumn_season(self):
        def straw(latitude, region, biome, month, day):
            habitat = SimpleNamespace(ecoregion_id=region, biome_id=biome)
            return seasonal_straw(latitude, datetime(2025, month, day, tzinfo=UTC), habitat)

        self.assertGreater(straw(49, NORTHERN_SHORTGRASS_PRAIRIE, 8, 10, 8), 0.85)
        self.assertLess(straw(49, NORTHERN_SHORTGRASS_PRAIRIE, 8, 7, 1), 0.25)
        self.assertGreater(straw(-8, EASTERN_JAVA_BALI_RAIN_FORESTS, 1, 6, 9), 0.85)
        self.assertLess(straw(-8, EASTERN_JAVA_BALI_RAIN_FORESTS, 1, 1, 20), 0.25)
        self.assertAlmostEqual(
            straw(-8, EASTERN_JAVA_BALI_RAIN_FORESTS, 1, 12, 31),
            straw(-8, EASTERN_JAVA_BALI_RAIN_FORESTS, 1, 1, 1),
        )
        self.assertGreater(straw(-44, 0, 8, 5, 1), straw(-44, 0, 8, 1, 1))
        self.assertIsNone(straw(4, 0, 1, 10, 8))

    def test_filtered_grass_shares_world_coordinates_and_leaves_other_cover_clear(self):
        def render(shift, straw, *, abundance=None):
            cover = fixture_cover(shift)
            cover.atlas.evidence_windows = lambda bounds, field: cover.atlas.community_windows(bounds)
            return seasonal_grass_landscape(cover, 2226, straw, abundance=abundance)

        shift = np.array([16, -28])
        dry = render(np.zeros(2), 0.94)
        green = render(np.zeros(2), 0.18)
        shifted = render(shift, 0.94)
        fallback = render(np.zeros(2), 0.18, abundance=0.64)
        for a, b, c in ((dry, green, shifted), (dry.detail, green.detail, shifted.detail)):
            point = (73.2, 43.4)
            first, second = sample_pixel(a, point), sample_pixel(b, point)
            self.assertGreater(first[3], 200)
            self.assertEqual(first[3], second[3])
            self.assertGreater(int(first[0]) - int(first[1]), int(second[0]) - int(second[1]))
            np.testing.assert_array_equal(first, sample_pixel(c, point - shift))
            np.testing.assert_array_equal(sample_pixel(a, (-35, 38)), 0)
        np.testing.assert_array_equal(sample_pixel(dry, (100, 286)), 0)
        self.assertNotIn("road", dry.materials)
        self.assertGreater(sample_pixel(fallback, (73.2, 43.4))[3], 0)
        self.assertLess(sample_pixel(fallback, (73.2, 43.4))[3], 164)
        np.testing.assert_array_equal(sample_pixel(fallback, (-35, 38)), 0)
        np.testing.assert_array_equal(sample_pixel(fallback, (100, 286)), 0)
        self.assertNotIn("regional wood", dry.materials)

    def test_local_observation_can_add_positive_cover_and_keep_clearings(self):
        cover = fixture_cover()
        cover.atlas.evidence_windows = lambda bounds, field: cover.atlas.community_windows(bounds)

        def observation(xy):
            confidence = (np.abs(xy[:, 0]) < 100) & (np.abs(xy[:, 1]) < 75)
            return np.where(xy[:, 0] < 0, 0.70, 0), confidence

        cover.observed_green = observation
        result = seasonal_grass_landscape(cover, 2226, 0.18, abundance=0.64)
        self.assertAlmostEqual(sample_pixel(result.detail, (-35, 38))[3] / 255, 0.70, places=2)
        np.testing.assert_array_equal(sample_pixel(result.detail, (73.2, 43.4)), 0)

        cover.low_mixture = True
        mixed = seasonal_grass_landscape(cover, 2226, 0.18, abundance=0.64)
        self.assertIn("scrub", mixed.materials)
        grass = sample_pixel(result.detail, (-35, 38))
        forbs = sample_pixel(mixed.detail, (-35, 38))
        self.assertEqual(grass[3], forbs[3])
        self.assertFalse(np.array_equal(forbs[:3], grass[:3]))
        np.testing.assert_array_equal(sample_pixel(mixed.detail, (73.2, 43.4)), 0)
        cover.low_mixture = False
        cover.overrides += (("water", box(-40., 30., -30., 45.)),)
        flooded = seasonal_grass_landscape(cover, 2226, 0.18, abundance=0.64)
        np.testing.assert_array_equal(sample_pixel(flooded.detail, (-35, 38)), 0)

    def test_dry_herbs_fill_only_the_unresolved_part_of_open_ground(self):
        cover = fixture_cover()
        cover.atlas.evidence_windows = lambda bounds, field: cover.atlas.community_windows(bounds)
        path = LineString([(60, 0), (100, 0)])
        nearby = seasonal_grass_landscape(
            cover, 2226, 0.54, abundance=0.64, dry_herb_view=(np.zeros(2), path),
        )
        distant = seasonal_grass_landscape(
            cover, 2226, 0.54, abundance=0.64, dry_herb_view=(np.array([400, 400]), None),
        )
        self.assertIn(OCHRE_CLAY_LOAM_SURFACE, nearby.materials)
        self.assertNotIn("road", nearby.materials)
        near_alpha = nearby.detail.pixels[..., 3]
        far_alpha = distant.detail.pixels[..., 3]
        self.assertGreater(far_alpha.max(), 0.005)
        self.assertLess(far_alpha.max(), 0.025)
        self.assertEqual(distant.detail.pixels.dtype, np.float32)
        self.assertTrue(np.any((distant.detail.pixels[..., :3] > 0) &
                               (distant.detail.pixels[..., :3] < 1 / 255)))
        self.assertTrue(np.all(near_alpha <= far_alpha))
        np.testing.assert_array_equal(sample_pixel(nearby.detail, (73, 8)), 0)
        np.testing.assert_array_equal(sample_pixel(distant.detail, (-35, 38)), 0)
        np.testing.assert_array_equal(sample_pixel(distant, (100, 225)), 0)

    def test_screened_low_cover_preserves_unassessed_gaps_in_openings(self):
        valid = np.ones((18, 18), dtype=bool)
        valid[6:12, 6:12] = False
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.full(2, 111319.49))
        grid = SimpleNamespace(
            crs=3857, affine=Affine(1, 0, -9, 0, -1, 9),
            valid=valid, mask=valid.astype("u1"),
        )
        opening = opening_footprint(grid, source)
        self.assertTrue(opening.covers(Point(-6, 0)))
        self.assertFalse(opening.covers(Point(0, 0)))
        self.assertFalse(opening.covers(Point(10, 0)))

    def test_fynbos_cover_resolves_habitat_without_occupying_rock_and_trail(self):
        source = SimpleNamespace(
            lon=LONGITUDE, lat=LATITUDE, metres=METRES,
            covered_height=lambda xy: 0.14 * xy[:, 0],
            features=[
                ("landcover", box(12, -28, 34, 28), {"class": "rock"}),
                ("transportation", LineString([(-55, 0), (60, 0)]),
                 {"class": "path", "subclass": "footway"}),
            ],
        )
        atlas = SimpleNamespace(
            community_indices=dict.fromkeys(fynbos.COMMUNITIES, 1),
            contains_communities=lambda bounds, codes: True,
            community_windows=lambda bounds: [
                (LONGITUDE - 0.002, LATITUDE - 0.002, LONGITUDE + 0.002, LATITUDE + 0.002)
            ],
            community_mask=lambda lat, lon, codes: lon > LONGITUDE - 30 / METRES[0],
            land_cells=lambda lat, lon: (np.full(len(lat), 20), np.full(len(lat), 89)),
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 7, 20, tzinfo=UTC))
        result = landscape_cover(cover, np.zeros(2), 2226)
        self.assertIsNotNone(result.detail)
        self.assertGreater(sample_pixel(result.detail, (-20, 14))[3], 70)
        for point in ((-46, 14), (23, 15), (-20, 0)):
            np.testing.assert_array_equal(sample_pixel(result.detail, point), 0)

    def test_saline_clay_uses_the_dry_basin_and_shares_world_coordinates(self):
        def product(shift, known_basin=True):
            cover = fixture_cover(shift)
            cover.atlas.observation_indices = {next(iter(ANNUAL_SALTBUSH)): (1,)}
            cover.atlas.observed_cells = lambda lat, lon: (
                (lon > LONGITUDE - 50 / METRES[0]).astype(int),
                np.zeros(len(lat)),
            )
            cover.atlas.observation_mask = lambda units, codes: units == 1
            cover.atlas.evidence_windows = lambda bounds, field: [
                (
                    LONGITUDE - 0.002,
                    LATITUDE - 0.001,
                    LONGITUDE + 0.002,
                    LATITUDE + 0.001,
                )
            ]
            if known_basin:
                cover.source.dry_basin_footprint = box(
                    *(np.array([-120, -65, 120, 65]) - np.tile(shift, 2))
                )
            return landscape_cover(cover, np.zeros(2), 2226)

        shift = np.array([16, -28])
        first = product(np.zeros(2))
        second = product(shift)
        self.assertFalse(sample_pixel(first, (8, 80)).any())
        self.assertGreater(sample_pixel(first, (-70, 24))[3], 150)
        self.assertFalse(sample_pixel(product(np.zeros(2), False), (-70, 24)).any())
        self.assertGreater(sample_pixel(first, (8, 24))[3], 150)
        self.assertLess(
            sample_pixel(first, (8, 63))[3], sample_pixel(first, (8, 50))[3]
        )
        self.assertTrue(np.all(first.pixels[..., :3] <= first.pixels[..., 3:]))
        for point in np.array([(8, 0), (8, 5), (8, 24), (-30, 24)]):
            np.testing.assert_array_equal(
                sample_pixel(first, point), sample_pixel(second, point - shift)
            )

    def test_paramo_litter_follows_root_sites_and_keeps_exposed_rock(self):
        def detail(shift):
            shift = np.asarray(shift)
            source = SimpleNamespace(
                lon=shift[0] / METRES[0],
                lat=shift[1] / METRES[1],
                metres=METRES,
                datum=3900.0,
                features=[
                    (
                        "landcover",
                        box(*(np.array([4, -2, 6, 2]) - np.tile(shift, 2))),
                        {"class": "rock"},
                    )
                ],
                covered_height=lambda xy: np.zeros(len(xy)),
            )
            atlas = SimpleNamespace(
                evidence_windows=lambda bounds, field: [(-0.01, -0.01, 0.01, 0.01)],
                land_cells=lambda lat, lon: (
                    np.full(len(lat), 30),
                    np.full(len(lat), 593),
                ),
                native_mask=lambda lat, lon, taxon: np.ones(len(lon), dtype=bool),
                organic_carbon_cells=lambda lat, lon: np.full(len(lon), 109.9),
            )
            cover = RegionalOpenCover(atlas, source, datetime(2026, 8, 21, tzinfo=UTC))
            root = np.r_[np.array([0.2, 0.1]) - shift, 0.0, 0.0, 1.0].reshape(1, 5)
            return paramo_ground_detail(cover, 2083, [("grass", {}, root)])

        unshifted = detail((0, 0))
        recentered = detail((2.2, -3.5))
        near, bare, rock = np.array([[0.2, 0.1], [1.1, 0.1], [5.1, 0.1]])
        self.assertGreater(sample_pixel(unshifted, near)[3], sample_pixel(unshifted, bare)[3])
        self.assertFalse(sample_pixel(unshifted, rock).any())
        for point in (near, bare, rock):
            np.testing.assert_array_equal(
                sample_pixel(unshifted, point), sample_pixel(recentered, point - [2.2, -3.5])
            )

    def test_quartzite_exposure_requires_eligible_habitat_slope_and_mapped_bedrock(
        self,
    ):
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000), features=[]
        )
        atlas = SimpleNamespace(
            geology_indices={QUARTZITE_UNITS[0]: 1},
            manifest={
                "sources": {BALDIM_SOURCE: {"bounds_wgs84": [-0.02, -0.02, 0.02, 0.02]}}
            },
            geology_cells=lambda lat, lon: np.where(lon * 111000 < 150, 1, 2),
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 12, 27, tzinfo=UTC))
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **kwargs: (
                802 + 0.8 * np.maximum(0, lon * 111000),
                None,
            )
        )
        xy = np.array([[-80, 0], [90, 0], [90, 0], [90, 0], [90, 0], [180, 0]])
        rows, rgba = quartzite_cover(
            cover, dem, xy, np.array([60, 30, 10, 80, 50, 30]), 2083
        )
        np.testing.assert_array_equal(rows, [0, 1, 2])
        np.testing.assert_array_equal(rgba[0], np.zeros(4))
        self.assertGreater(rgba[1, 3], rgba[2, 3])
        self.assertGreater(rgba[2, 3], 0)
        self.assertTrue(np.all(rgba[:, :3] <= rgba[:, 3:]))

    def test_cerrado_ground_keeps_cover_through_seasons(self):
        source = SimpleNamespace(
            lat=LATITUDE,
            lon=LONGITUDE,
            metres=METRES,
            features=[("water", box(185, -60, 315, 60), {})],
        )
        atlas = SimpleNamespace(
            contains_ecoregions=lambda bounds, regions: cerrado.CERRADO in regions,
            evidence_windows=lambda bounds, field: [
                (-72.807, -50.987, -72.793, -50.973)
            ],
            land_cells=lambda lat, lon: (
                np.where(lon < LONGITUDE, 10, 30),
                np.where(lon <= LONGITUDE, 0, cerrado.CERRADO),
            ),
        )
        wet = RegionalOpenCover(atlas, source, datetime(2026, 12, 27, tzinfo=UTC))
        dry = RegionalOpenCover(atlas, source, datetime(2026, 8, 15, tzinfo=UTC))
        first = landscape_cover(wet, np.zeros(2), 2083)
        second = landscape_cover(dry, np.zeros(2), 2083)
        for position in ((-200, 180), (240, 0)):
            self.assertFalse(sample_pixel(first, position).any())
        green, straw = (sample_pixel(tile, (180, 180)) for tile in (first, second))
        self.assertEqual(green[3], straw[3])
        self.assertGreater(green[3], 0)
        self.assertLess(green[0], straw[0])
        self.assertFalse(sample_pixel(first.detail, (-40, 50)).any())
        green, straw = (sample_pixel(tile.detail, (45, 50)) for tile in (first, second))
        self.assertEqual(green[3], straw[3])
        self.assertGreater(green[3], 0)
        self.assertLess(green[0], straw[0])
        samples = [sample_pixel(first.detail, (x, 50))[3] for x in np.arange(20, 65, 0.5)]
        self.assertGreater(np.ptp(samples), 24)

    def test_landscape_fill_keeps_near_geometry_and_reserved_surfaces_clear(self):
        tile = landscape_cover(fixture_cover(), np.array([0, 0]), 2083)
        for position in ((0, 0), (80, 225), (90, 280)):
            np.testing.assert_array_equal(sample_pixel(tile, position), np.zeros(4))
        self.assertFalse(tile.pixels[[0, -1], :, :].any())
        self.assertFalse(tile.pixels[:, [0, -1], :].any())
        sparse = sample_pixel(tile, (-200, -200))
        grass = sample_pixel(tile, (200, -200))
        self.assertEqual(sparse[3], 255)
        self.assertEqual(grass[3], 255)
        self.assertGreater(sparse[0] / sparse[1], grass[0] / grass[1])

    def test_overlapping_cameras_share_sampled_albedo_at_same_coordinates(self):
        shift = np.array([41, -59])
        first = landscape_cover(fixture_cover(), np.array([0, 0]), 2083)
        second = landscape_cover(fixture_cover(shift), np.array([0, 0]), 2083)
        for point in np.array([[-206, -288], [240, -184], [-313, 176], [138, -198]]):
            np.testing.assert_array_equal(
                sample_pixel(first, point), sample_pixel(second, point - shift)
            )
