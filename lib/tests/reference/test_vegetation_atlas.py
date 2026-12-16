import hashlib
import json
import tempfile
import unittest
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from affine import Affine
from outshine.sources.habitat_grid import TILE_CELLS, grid_cell, tile_bounds, tile_name
from outshine.terrain.limestone_glade import glade_exposure_weights, open_glade_mask
from outshine.terrain.sandstone import WADI_SANDSTONE_UNIT
from outshine.terrain.volcanic import (
    BASALT_BANK_FORM,
    BASALT_FORM,
    SCORIA_FORM,
    basalt_bank_weights,
    volcanic_weights,
)
from outshine.vegetation.atlas import (
    COMMUNITY_DTYPE,
    MANGROVE_EXTENT_SOURCE,
    NO_SOIL,
    OBSERVATION_DTYPE,
    RASTER_DTYPES,
    VegetationAtlas,
)
from outshine.vegetation.plants.picea import rubens
from outshine.vegetation.species_catalog import (
    load_species_catalog,
    species_catalog_digest,
)
from rasterio.crs import CRS
from rasterio.errors import RasterioIOError
from shapely.geometry import LineString, Point, box

from lib.tests.fixtures.vegetation.build_atlas import (
    background_cover_window,
    british_columbia_boundary_windows,
    covering_keys,
    dlr_evidence_recipe,
    dlr_forest_evidence,
    dlr_forest_structure,
    fill_botanical_land,
    mungo_pct_observations,
    ontario_peatland_observations,
    shingle_beach_observations,
    wadi_surfaces,
    worldcover_window,
)
from lib.tests.fixtures.vegetation.mangrove_extent import (
    NATIVE_DEGREES,
    mangrove_window,
)


class VegetationAtlasTest(unittest.TestCase):
    def test_legacy_spruce_crowns_are_absent_from_the_runtime_tree_index(self):
        lat, lon = 39.07, -79.30
        key, _ = grid_cell(lat, lon)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.build_fixture(root, key)
            path = root / "atlas.json"
            manifest = json.loads(path.read_text())
            spruce = {
                "source": "legacy survey", "asset_id": "legacy stem",
                "taxon": rubens.TAXON_ID, "latitude": lat, "longitude": lon,
                "height_m": 4.0, "canopy_ns_m": 2.4, "dbh_m": None,
                "lee_heading_deg": 105.0,
            }
            other = {key: value for key, value in spruce.items() if key != "lee_heading_deg"}
            other["taxon"] = "other taxon"
            manifest["recorded_trees"] = {tile_name(key): [spruce, other]}
            path.write_text(json.dumps(manifest))
            trees = tuple(VegetationAtlas(root).recorded_trees(tile_bounds(key)))
            self.assertEqual([tree.taxon for tree in trees], ["other taxon"])

    def test_pinned_background_cover_uses_geographic_cells(self):
        latitude, longitude = 48., 8.
        crs = CRS.from_epsg(4326)
        step = 1 / 12_000
        grid = Affine(step, 0, longitude, 0, -step, latitude)
        cover = np.array([[10., 30.], [80., np.nan]], dtype="<f4")
        groups = np.array([[1., 5.], [666., np.nan]], dtype="<f4")
        recipe = {
            "cover": {}, "tree_groups": {"url": "https://example.test/tree-groups.tif"},
            "evergreen_classes": [0, 1], "broadleaf_classes": [5],
        }
        with tempfile.TemporaryDirectory() as folder, patch(
            "lib.tests.fixtures.vegetation.build_atlas.pinned_raster_window",
            side_effect=[(cover, grid, crs), (groups, grid, crs)],
        ):
            root = Path(folder)
            key, _ = grid_cell(latitude, longitude)
            self.build_fixture(root, key)
            record = background_cover_window(recipe, root, root, True)
            path = root / "atlas.json"
            manifest = json.loads(path.read_text())
            manifest["background_cover"] = [record]
            path.write_text(json.dumps(manifest))
            atlas = VegetationAtlas(root)
            lat = latitude - np.array([0.5, 1.5, 0.5, 0.5]) * step
            lon = longitude + np.array([0.5, 0.5, 1.5, 3.5]) * step
            actual_cover, actual_groups = atlas.background_cells(lat, lon)
            np.testing.assert_array_equal(actual_cover, [10, 80, 30, 0])
            np.testing.assert_array_equal(actual_groups, [1, 0, 2, 0])
            (root / f"background-cover-{record['sha256']}.npz").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed vegetation atlas background cover"):
                VegetationAtlas(root).background_cells(lat, lon)

    def test_forest_structure_retains_dated_native_bands(self):
        keys = covering_keys(((48.60086, 8.20036),))
        cover = np.full((512, 512), 62.0, dtype=np.float32)
        height = np.full_like(cover, 24.0)
        height[:4] = np.nan
        with tempfile.TemporaryDirectory() as folder, patch(
            "lib.tests.fixtures.vegetation.build_atlas.pinned_raster_window",
            side_effect=[(cover, None, None), (height, None, None)],
        ):
            root = Path(folder)
            record, source = dlr_forest_structure(root, root, keys, True)
            atlas = VegetationAtlas.__new__(VegetationAtlas)
            atlas.root = root
            atlas.manifest = {"forest_structure": record}
            extent = box(*record["bounds"])
            self.assertIsNone(atlas.forest_structure(extent, 2021))
            self.assertIsNone(atlas.forest_structure(box(0, 0, 1, 1), 2020))
            grid, reported_height, reported_cover = atlas.forest_structure(extent, 2020)
            self.assertEqual(grid, source["transform"])
            np.testing.assert_array_equal(reported_cover, cover)
            np.testing.assert_array_equal(reported_height, height)

    def test_dlr_openings_use_confirmed_loss_and_respect_view_month(self):
        keys = covering_keys(((48.60086, 8.20036),))
        width, height = dlr_evidence_recipe(keys)["species_groups"]["window"][2:]
        groups = np.full((height, width), np.nan, dtype=np.float32)
        loss, confidence = groups.copy(), groups.copy()
        groups[20:24, 20:24] = 1
        groups[20:24, 24:28] = 666
        loss[20:24, 20:24] = 13
        confidence[20:24, 20:22] = 1
        confidence[20:24, 22:24] = 3
        loss[20:24, 24:28] = 98
        confidence[20:24, 24:28] = 1
        with tempfile.TemporaryDirectory() as folder, patch(
            "lib.tests.fixtures.vegetation.build_atlas.pinned_raster_window",
            side_effect=[(values, None, None) for values in (groups, loss, confidence)],
        ):
            root = Path(folder)
            self.assertIsNone(dlr_forest_evidence(root, root, covering_keys(((0, 0),)), True))
            with self.assertRaisesRegex(FileNotFoundError, "use --fetch"):
                dlr_forest_evidence(root, root, keys, False)
            stands, openings, _ = dlr_forest_evidence(root, root, keys, True)
            [spruce] = stands
            self.assertEqual(spruce["dlr_tree_species"], 1)
            [opening] = openings
            self.assertEqual(opening["first_month"], "2018-09")
            atlas = VegetationAtlas.__new__(VegetationAtlas)
            atlas.root = root
            atlas.manifest = {"forest_stands": stands, "woodland_openings": openings}
            extent = box(*spruce["bounds"])
            for year, month in ((2018, 8), (2018, 9), (2023, 10)):
                self.assertEqual(list(atlas.woodland_openings(extent, datetime(year, month, 1, tzinfo=UTC))), [])
            [footprint] = atlas.woodland_openings(extent, datetime(2018, 10, 1, tzinfo=UTC))
            [(_, stand)] = atlas.forest_stands(extent)
            self.assertTrue(extent.covers(footprint))
            self.assertAlmostEqual(footprint.area / stand.area, 0.5, places=4)

    def test_shingle_observations_follow_atlas_windows_and_keep_provenance(self):
        latitude, longitude = -54.8470671, -68.4799757
        key, _ = grid_cell(latitude, longitude)
        rows, evidence = shingle_beach_observations([key])
        [row] = rows
        self.assertEqual(row["source"], "ar-tierra-del-fuego-zaratiegui")
        self.assertEqual(evidence["records"][row["source"]]["photograph"]["date"], "2015-01-06")
        self.assertEqual(shingle_beach_observations([grid_cell(0, 0)[0]])[0], [])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.build_fixture(root, key)
            path = root / "atlas.json"
            bounds = (longitude - 0.01, latitude - 0.01, longitude + 0.01, latitude + 0.01)
            self.assertEqual(list(VegetationAtlas(root).shingle_beaches(bounds)), [])
            manifest = json.loads(path.read_text())
            manifest["shingle_beaches"] = [row, row | {"longitude": -179.99}]
            manifest["sources"]["shingle_beach_observations"] = evidence
            path.write_text(json.dumps(manifest))
            atlas = VegetationAtlas(root)
            self.assertEqual(list(atlas.shingle_beaches(bounds)), [(longitude, latitude)])
            self.assertEqual(list(atlas.shingle_beaches(
                (longitude + 0.001, bounds[1], bounds[2], bounds[3])
            )), [])
            self.assertEqual(list(atlas.shingle_beaches(
                (179.98, bounds[1], 180.02, bounds[3])
            )), [(-179.99, latitude)])

    def test_bc_boundary_fills_unassigned_mapped_land_only(self):
        botanical = np.zeros((TILE_CELLS, TILE_CELLS), dtype="<u2")
        botanical[0, 1] = 9
        cover = np.full(botanical.shape, 10, dtype="u1")
        cover[0, 2:5] = (80, 0, 70)
        bounds = (-124, 49, -123, 50)
        boundary = ((box(-124, 49, -123.5, 50), 5),)

        self.assertTrue(fill_botanical_land(botanical, cover, boundary, bounds))
        np.testing.assert_array_equal(botanical[0, :5], (5, 9, 0, 0, 0))
        self.assertEqual(botanical[0, -1], 0)
        self.assertFalse(fill_botanical_land(botanical, cover, boundary, bounds))

    def test_bc_source_is_skipped_for_covered_and_distant_windows(self):
        keys = covering_keys(((49.3, -123.0), (30.3, 135.7)), padding=0)
        with patch("lib.tests.fixtures.vegetation.build_atlas.pinned_source") as source:
            self.assertEqual(
                british_columbia_boundary_windows(
                    Path("unused"), keys, False, 5, box(-124, 49, -122, 50)
                ),
                {},
            )
            source.assert_not_called()

    def test_ontario_peatland_preserves_fen_and_swamp_classes(self):
        keys = covering_keys(((45.5873896, -78.3703606),))
        records, polygons, sources = ontario_peatland_observations(keys, 4)
        self.assertEqual({record["map_unit"] for record in records}, {
            "CA-ON-WETLAND:Fen", "CA-ON-WETLAND:Swamp",
        })
        self.assertEqual({index for _, index in polygons}, {5, 6})
        self.assertTrue(sources["ontario_wetland_inventory"]["sha256"])
        self.assertEqual(ontario_peatland_observations(covering_keys(((48, 16),)), 4),
                         ([], [], {}))

    def test_mungo_observations_distinguish_road_verge_and_lunette(self):
        stations = (
            (143.0533535, -33.73380623, "NSW-SVTM:0"),
            (143.05305, -33.7336, "NSW-SVTM:166"),
            (143.127111, -33.741583, "NSW-SVTM:152"),
        )
        keys = covering_keys((lat, lon) for lon, lat, _ in stations)
        records, polygons, sources = mungo_pct_observations(keys, 4)
        self.assertIn("fixture_sha256", sources["nsw_mungo_pct"])
        for lon, lat, unit in stations:
            found = {
                records[index - 5]["map_unit"]
                for footprint, index in polygons
                if footprint.contains(Point(lon, lat))
            }
            self.assertEqual(found, {unit})

    def test_worldcover_absence_uses_the_release_index(self):
        tile, _ = grid_cell(-31.519024, 159.065629)
        bounds = tile_bounds(tile)
        with tempfile.TemporaryDirectory() as directory:
            window = Path(directory) / "window.u8"
            with patch(
                "rasterio.open", side_effect=RasterioIOError("missing")
            ) as reader:
                for fetch in (False, True):
                    cover, receipt = worldcover_window(
                        bounds, window, fetch, coverage={"S30E153"}
                    )
                    self.assertEqual(cover.shape, (TILE_CELLS, TILE_CELLS))
                    self.assertFalse(cover.any())
                    self.assertTrue(receipt["missing"])
                    self.assertTrue(receipt["coverage_index"]["sha256"])
                    self.assertFalse(window.exists())
                reader.assert_not_called()
                with self.assertRaises(RasterioIOError):
                    worldcover_window(bounds, window, True, coverage={"S33E159"})

    def test_volcanic_forms_respect_contact_and_open_cover(self):
        axis = np.arange(72) - 36
        x, y = np.meshgrid(axis, axis)
        source = SimpleNamespace(lon=0, lat=0, metres=np.array([1, 1]))
        atlas = SimpleNamespace(
            geology_cells=lambda lat, lon: np.select(
                (lon < -10, lon > 10), (3, 4), default=6
            ),
            land_cells=lambda lat, lon: (np.where(lat < 10, 60, 10), None),
            geology_forms={SCORIA_FORM: (3,), BASALT_FORM: (4,)},
        )
        forms = volcanic_weights(atlas, source, np.stack((x, y), axis=-1))
        scoria, basalt = forms[SCORIA_FORM], forms[BASALT_FORM]
        self.assertEqual(scoria[30, 12], 1)
        self.assertEqual(basalt[30, 60], 1)
        self.assertEqual(scoria[30, 36] + basalt[30, 36], 0)
        self.assertEqual(scoria[57, 12] + basalt[57, 60], 0)
        self.assertTrue(0 < scoria[30, 25] < 1)
        self.assertTrue(0 < basalt[30, 47] < 1)

    def test_basalt_bank_requires_mapped_lava_and_steep_water_contact(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        atlas = SimpleNamespace(
            geology_cells=lambda lat, lon: np.where(lon < 5, 3, 0),
            geology_forms={BASALT_BANK_FORM: (3,)},
        )
        slope = np.array([[0.0, 1, 0], [2, 1, 0], [0, 3, 3]])
        flat = slope * [1, 1, 0]
        vertices = np.vstack((slope, slope + [6, 0, 0], flat, slope + [0, 30, 0]))
        faces = np.arange(len(vertices)).reshape(-1, 3)
        coast = shapely.STRtree([LineString([(-20, 0), (20, 0)])])
        weights = basalt_bank_weights(atlas, source, vertices, faces, coast)
        np.testing.assert_array_equal(weights, [1, 1, 1, *([0] * 9)])

    def test_wadi_interpretation_distinguishes_the_valley_from_nearby_outcrops(self):
        valley = Point(35.413358, 29.55771)
        rock = Point(35.410281, 29.560131)
        key, _ = grid_cell(valley.y, valley.x)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            records, shapes, sources, deposits = wadi_surfaces(output, [key], 4)
            self.assertEqual(wadi_surfaces(output, [(0, 0)], 0), ([], [], {}, []))
            (deposit,) = deposits
            payload = (
                output / f"{deposit['profile']}-{deposit['sha256']}.wkb"
            ).read_bytes()
        self.assertEqual(hashlib.sha256(payload).hexdigest(), deposit["sha256"])
        self.assertEqual(records[0]["map_unit"], WADI_SANDSTONE_UNIT)
        ((outcrops, index),) = shapes
        self.assertEqual(index, 5)
        self.assertEqual(
            sources["wadi_surface_interpretation"]["reference_window"]["pixel_m"], 10
        )
        sand = shapely.from_wkb(payload)
        self.assertTrue(sand.covers(valley))
        self.assertTrue(outcrops.covers(rock))
        self.assertFalse(sand.intersection(outcrops).area)

    def test_limestone_glade_weights_respect_mapped_open_ground_after_recentering(self):
        source = SimpleNamespace(
            lon=-86.437, lat=35.872, metres=np.array([90000, 111000])
        )
        atlas = SimpleNamespace(
            observed_cells=lambda lat, lon: (np.where(lon < -86.437, 1, 2), None),
            observation_indices={"STRI-VMI:4340": (1,), "STRI-VMI:7124x": (2,)},
        )
        atlas.observation_mask = partial(VegetationAtlas.observation_mask, atlas)
        xy = np.array([[-20.0, 5.0], [20.0, -5.0]])
        np.testing.assert_array_equal(open_glade_mask(atlas, source, xy), [True, False])
        weights = glade_exposure_weights(atlas, source, xy, 2083)
        self.assertGreater(weights[0], 0.16)
        self.assertEqual(weights[1], 0)
        shift = 18.0
        moved = SimpleNamespace(
            lon=source.lon + shift / source.metres[0],
            lat=source.lat,
            metres=source.metres,
        )
        np.testing.assert_array_equal(
            weights, glade_exposure_weights(atlas, moved, xy - [shift, 0], 2083)
        )

    def build_fixture(self, root, key, *, community=False, observed=False, cover=10, mangrove=None):
        values = {
            "cover": cover,
            "ecoregion": 265,
            "botanical": 1,
            "sand": 422,
            "silt": NO_SOIL,
            "clay": 125,
            "cfvo": 37,
            "soc": 204,
        }
        rasters = {
            name: np.full((TILE_CELLS, TILE_CELLS), values[name], dtype=dtype)
            for name, dtype in RASTER_DTYPES.items()
        }
        if community:
            rasters["community"] = np.ones(
                (TILE_CELLS, TILE_CELLS), dtype=COMMUNITY_DTYPE
            )
        if observed:
            rasters["observation"] = np.full(
                (TILE_CELLS, TILE_CELLS), 2, dtype=OBSERVATION_DTYPE
            )
        if mangrove is not None:
            rasters["mangrove_extent"] = mangrove
        temporary = root / "tile.npz"
        np.savez_compressed(temporary, **rasters)
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        name = tile_name(key)
        product = temporary.rename(root / f"{name}-{digest}.npz")
        sources = {"species": {"catalog_sha256": species_catalog_digest()}}
        tile = {"sha256": digest}
        if community:
            tile["potential_community"] = True
        if observed:
            tile["observed_vegetation"] = True
        if mangrove is not None:
            tile["mangrove_extent"] = True
        (root / "atlas.json").write_text(
            json.dumps(
                {
                    "format": "outshine-vegetation-atlas-1",
                    "sources": sources,
                    "ecoregions": {
                        "265": ["Peninsular Malaysian rain forests", 1, "IM"]
                    },
                    "botanical_regions": ["", "MLY"],
                    "potential_communities": ["", "CHL-2017:P70"]
                    if community
                    else [""],
                    "observations": [
                        {
                            "map_unit": "JOTR-2012:29032",
                            "label": "Yucca schidigera - Coleogyne ramosissima",
                            "height_class": 2,
                            "density_class": density,
                        }
                        for density in (4, 5)
                    ]
                    if observed
                    else [],
                    "tiles": {name: tile},
                }
            )
        )
        return product

    def test_inventory_cover_fills_missing_cells_and_respects_surface_evidence(self):
        latitude, longitude = -40.19533117, -73.45144522
        key, _ = grid_cell(latitude, longitude)
        for code, expected in ((0, "wood"), (10, "wood"), (30, "grass"), (80, "water")):
            with (
                self.subTest(worldcover=code),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                self.build_fixture(root, key, observed=True, cover=code)
                manifest = root / "atlas.json"
                document = json.loads(manifest.read_text())
                document["observations"][1].update(
                    map_unit="CONAF-R14:0402031205",
                    cover="wood",
                    growth_forms=["evergreen broadleaf trees", "ferns"],
                )
                manifest.write_text(json.dumps(document))
                atlas = VegetationAtlas(root)
                sample = atlas.sample(latitude, longitude)
                self.assertEqual(sample.cover, expected)
                self.assertEqual(
                    sample.cover_source,
                    "CONAF-R14:0402031205" if expected == "wood" else "worldcover",
                )
                self.assertEqual(
                    bool(atlas.observed_woodland(latitude, longitude)),
                    expected == "wood",
                )
                if expected == "wood":
                    self.assertIn("evergreen broadleaf trees", sample.growth_forms)
                self.assertEqual(
                    atlas.sample(latitude, longitude, mapped_cover="settlement").cover,
                    "settlement",
                )

    def test_observation_raster_has_its_own_classes_and_preserves_unknown(self):
        latitude, longitude = 34.01348287, -116.16867665
        with tempfile.TemporaryDirectory() as root:
            self.build_fixture(
                Path(root),
                grid_cell(latitude, longitude)[0],
                community=True,
                observed=True,
            )
            atlas = VegetationAtlas(root)
            sample = atlas.sample(latitude, longitude)
            self.assertEqual(sample.potential_community, "CHL-2017:P70")
            self.assertEqual(sample.observed_vegetation.map_unit, "JOTR-2012:29032")
            self.assertEqual(sample.observed_vegetation.height_class, 2)
            indices, density = atlas.observed_cells(
                latitude, [longitude, longitude + 0.1]
            )
            np.testing.assert_array_equal(indices, [2, 0])
            np.testing.assert_array_equal(density, [5, 0])
            np.testing.assert_array_equal(
                atlas.observation_mask(indices, ("JOTR-2012:29032",)), [True, False]
            )
            self.assertIsNone(
                atlas.sample(latitude, longitude + 0.1).observed_vegetation
            )

    def test_geographic_index_owns_shared_edges_once_and_wraps_antimeridian(self):
        key, _ = grid_cell(48.19054, 16.47658)
        _, south, east, north = tile_bounds(key)
        latitude = (south + north) / 2
        self.assertEqual(grid_cell(latitude, east - 1e-9)[0], key)
        self.assertEqual(grid_cell(latitude, east)[0], (key[0] + 1, key[1]))
        self.assertEqual(grid_cell(latitude, east + 1e-9)[0], (key[0] + 1, key[1]))
        self.assertEqual(grid_cell(0, -180), grid_cell(0, 180))

    def test_native_ecoregion_crosswalk_only_fills_missing_botanical_coverage(self):
        atlas = VegetationAtlas.__new__(VegetationAtlas)
        atlas.manifest = {"botanical_regions": ["", "NZN", "SWI"]}
        atlas.species = load_species_catalog()
        layers = {"botanical": [0, 0, 2, 1], "ecoregion": [171, 172, 171, 172]}
        atlas._cells = lambda lat, lon, fields: tuple(
            np.array(layers[layer], dtype=dtype) for layer, dtype in fields.items()
        )
        taxon = atlas.species.aliases["Blechnum novae-zelandiae"]
        lat, lon = np.zeros((2, 4))
        np.testing.assert_array_equal(
            atlas.native_mask(lat, lon, taxon), [False, False, False, True]
        )
        np.testing.assert_array_equal(
            atlas.native_mask(lat, lon, taxon, regional_fallback={171: "NZN"}),
            [True, False, False, True],
        )

    def test_reopened_atlas_joins_regional_and_mapped_evidence(self):
        latitude, longitude = 1.35331, 103.77873
        with tempfile.TemporaryDirectory() as root:
            self.build_fixture(Path(root), grid_cell(latitude, longitude)[0])
            atlas = VegetationAtlas(root)
            observation = atlas.sample(latitude, longitude)
            self.assertEqual(observation.cover, "wood")
            self.assertEqual(observation.ecoregion_id, 265)
            self.assertEqual(observation.biome_id, 1)
            self.assertIn("evergreen broadleaf trees", observation.growth_forms)
            self.assertEqual(observation.botanical_region, "MLY")
            self.assertEqual(
                observation.native_candidates, atlas.species.candidate_ids(("MLY",))
            )
            self.assertEqual(observation.soil.sand_g_kg, 422)
            self.assertIsNone(observation.soil.silt_g_kg)
            self.assertEqual(observation.soil.coarse_fragments_pct, 3.7)
            self.assertEqual(observation.soil.organic_carbon_g_kg, 20.4)
            np.testing.assert_equal(
                atlas.organic_carbon_cells(latitude, [longitude, longitude + 0.1]),
                [20.4, np.nan],
            )
            scene = SimpleNamespace(
                lat=latitude,
                lon=longitude,
                metres=np.array([111000, 111000]),
                features=[("landcover", box(-5, -5, 5, 5), {"class": "wetland"})],
            )
            local = atlas.sample_local(scene, (0, 0))
            self.assertEqual(local.cover_source, "mapped")
            self.assertEqual(local.cover, "wetland")
            self.assertEqual(local.worldcover_code, 10)
            self.assertNotIn("evergreen broadleaf trees", local.growth_forms)
            absent = atlas.sample(-50.97, -72.80)
            self.assertIsNone(absent.cover)
            self.assertIsNone(absent.soil)
            self.assertEqual(absent.growth_forms, ())

    def test_corrupt_tile_is_a_detectable_error(self):
        with tempfile.TemporaryDirectory() as root:
            product = self.build_fixture(Path(root), grid_cell(0, 0)[0])
            product.write_bytes(b"wrong payload")
            with self.assertRaisesRegex(ValueError, "changed vegetation atlas tile"):
                VegetationAtlas(root).sample(0, 0)

    def test_batch_reads_share_scalar_tile_ownership(self):
        with tempfile.TemporaryDirectory() as root:
            self.build_fixture(Path(root), grid_cell(1.35, 103.77)[0])
            atlas = VegetationAtlas(root)
            longitude = [[103.77, 103.80], [103.76, 103.75]]
            cover, ecoregion = atlas.land_cells(1.35, longitude)
            np.testing.assert_array_equal(cover, [[10, 0], [10, 0]])
            np.testing.assert_array_equal(ecoregion, [[265, 0], [265, 0]])
            for row, values in enumerate(longitude):
                for column, lon in enumerate(values):
                    sample = atlas.sample(1.35, lon)
                    self.assertEqual(cover[row, column], sample.worldcover_code or 0)
                    self.assertEqual(ecoregion[row, column], sample.ecoregion_id or 0)

    def test_mangrove_extent_augments_worldcover_and_preserves_source_ownership(self):
        latitude = -6.275
        longitude = np.array([39.421, 39.422, 39.423, 39.45])
        key, cell = grid_cell(latitude, longitude[0])
        _, fallback = grid_cell(latitude, longitude[1])
        extent = np.zeros((TILE_CELLS, TILE_CELLS), dtype="u1")
        cover = np.full_like(extent, 10)
        extent[cell], cover[fallback] = 1, 95
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.build_fixture(root, key, cover=cover, mangrove=extent)
            atlas = VegetationAtlas(root)
            mask, regions = atlas.mangrove_cells(latitude, longitude)
            np.testing.assert_array_equal(mask, [True, True, False, False])
            np.testing.assert_array_equal(regions, [265, 265, 265, 0])
            np.testing.assert_array_equal(atlas.land_cells(latitude, longitude)[0], [10, 95, 10, 0])
            sample = atlas.sample(latitude, longitude[0])
            self.assertEqual((sample.cover, sample.cover_source), ("mangrove", MANGROVE_EXTENT_SOURCE))
            self.assertEqual(sample.worldcover_code, 10)
            self.assertEqual(atlas.sample(latitude, longitude[1]).cover_source, "worldcover")
            self.assertEqual(atlas.sample(latitude, longitude[0], mapped_cover="water").cover, "water")
            self.build_fixture(root, key, cover=cover)
            np.testing.assert_array_equal(
                VegetationAtlas(root).mangrove_cells(latitude, longitude)[0],
                [False, True, False, False],
            )

    def test_mangrove_source_windows_use_the_northwest_archive_member(self):
        cases = ((-6.28, -6.26, -6, "S06"), (1.72, 1.74, 2, "N02"))
        for south, north, origin, label in cases:
            with self.subTest(label=label), patch("rasterio.open") as reader:
                raster = reader.return_value.__enter__.return_value
                raster.crs.to_epsg.return_value = 4326
                raster.res = (NATIVE_DEGREES, NATIVE_DEGREES)
                raster.bounds = SimpleNamespace(left=39, top=origin)
                raster.width = raster.height = 10_000
                raster.read.return_value = np.zeros((TILE_CELLS, TILE_CELLS), dtype="u1")
                member = f"GMW_{label}E039_v4019_mng.tif"
                bounds = (39.42, south, 39.44, north)
                _, receipt = mangrove_window(bounds, Path("gmw.zip"), {member})
                self.assertTrue(reader.call_args.args[0].endswith(member))
                kwargs = raster.read.call_args.kwargs
                window = kwargs["window"]
                self.assertEqual((window.col_off, window.row_off), (4200, 2600))
                self.assertEqual((window.width, window.height), (200, 200))
                self.assertEqual(kwargs["out_shape"], (TILE_CELLS, TILE_CELLS))
                self.assertEqual(receipt["member"], member)
                self.assertIsNone(mangrove_window(bounds, Path("gmw.zip"), set()))

    def test_potential_community_is_independent_of_observed_cover_and_missing_tiles(
        self,
    ):
        with tempfile.TemporaryDirectory() as root:
            latitude, longitude = -50.98, -72.80
            self.build_fixture(
                Path(root), grid_cell(latitude, longitude)[0], community=True
            )
            atlas = VegetationAtlas(root)
            sample = atlas.sample(latitude, longitude, mapped_cover="water")
            self.assertEqual(sample.potential_community, "CHL-2017:P70")
            self.assertEqual(sample.cover, "water")
            np.testing.assert_array_equal(
                atlas.community_mask(
                    latitude, [longitude, longitude + 1], ("CHL-2017:P70",)
                ),
                [True, False],
            )
            self.assertIsNone(atlas.sample(latitude, longitude + 1).potential_community)
            nearby = (longitude - 0.01, latitude - 0.01, longitude + 0.01, latitude + 0.01)
            missing = (longitude + 0.1, latitude - 0.01, longitude + 0.2, latitude + 0.01)
            self.assertTrue(atlas.contains_communities(nearby, ("CHL-2017:P70",)))
            self.assertFalse(atlas.contains_communities(nearby, ("other",)))
            self.assertFalse(atlas.contains_communities(missing, ("CHL-2017:P70",)))
