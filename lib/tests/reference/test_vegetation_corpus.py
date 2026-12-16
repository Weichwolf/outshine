import json
import math
import unittest
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.sources.coverage import SourceCoverage
from outshine.sources.habitat_grid import tile_name
from PIL import Image

from lib.tests.fixtures.vegetation.aerial_metrics import (
    compare_images,
    corridor_agreement,
    offroad_appearance,
    offroad_dark_patches,
    wavelength_power,
)
from lib.tests.fixtures.vegetation.aerial_registration import (
    REGISTRATION_SAMPLES,
    observed_open_water,
    read_raster_window,
    resample_projection,
)
from lib.tests.fixtures.vegetation.build_atlas import development_keys, replay_atlas
from lib.tests.fixtures.vegetation.catalog import (
    CONTINENTS,
    DEVELOPMENT,
    load_holdout_anchors,
    load_holdout_captures,
    load_sites,
    site_views,
)
from lib.tests.fixtures.vegetation.pin_sources import collect_pins
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.render_places import main


class VegetationCorpusTest(unittest.TestCase):
    def test_development_allocates_forty_sites_per_continent(self):
        sites = load_sites().values()
        self.assertEqual(
            Counter(site["continent"] for site in sites),
            dict.fromkeys(CONTINENTS, 40),
        )
        self.assertEqual({site["partition"] for site in sites}, {"development"})

    def test_pilot_allocates_two_development_sites_per_continent(self):
        sites = load_sites(pilot_only=True).values()
        self.assertEqual(
            Counter(site["continent"] for site in sites),
            dict.fromkeys(CONTINENTS, 2),
        )
        for site in sites:
            self.assertEqual(site["partition"], "development")

    def test_holdout_anchors_are_unique_and_reserved_outside_development(self):
        records = load_holdout_anchors()
        self.assertEqual(
            Counter(site["continent"] for site in records),
            dict.fromkeys(CONTINENTS, 10),
        )
        self.assertEqual(len({site["id"] for site in records}), len(records))
        self.assertEqual(
            len({(site["latitude"], site["longitude"]) for site in records}),
            len(records),
        )
        development = load_sites()
        development_anchors = {
            (site["latitude"], site["longitude"]) for site in development.values()
        }
        for site in records:
            with self.subTest(site=site["id"]):
                self.assertEqual(site["partition"], "holdout")
                self.assertNotIn(site["id"], development)
                self.assertNotIn(
                    (site["latitude"], site["longitude"]), development_anchors
                )
                self.assertTrue(site["stratum"])
                namespace = site.get("anchor_source", "whc")
                self.assertEqual(site["id"], f"{namespace}-{site['source_id']}")
                if namespace != "whc":
                    self.assertTrue(site["source_url"].startswith("https://"))
                self.assertNotEqual(site.get("independence", {}).get("status"), "exposed")
                self.assertLess(abs(site["latitude"]), 85.05112878)
                self.assertLess(abs(site["longitude"]), 180)

    def test_pin_inventory_preserves_missing_tiles_and_rejects_changed_receipts(self):
        near = SimpleNamespace(
            source_coverage=SourceCoverage.collect("sample", (
                {"url": "local", "sha256": "a"},
                {"url": "missing-dem", "missing": True},
            ))
        )
        regional = SimpleNamespace(
            source_coverage=SourceCoverage.collect("sample", (
                {"url": "regional", "sha256": "b"},
                {"url": "local", "sha256": "a"},
            ))
        )
        with patch(
            "lib.tests.fixtures.vegetation.pin_sources.prepare_view",
            side_effect=[near, regional],
        ):
            self.assertEqual(
                collect_pins({}, ["near", "regional"]),
                {"local": "a", "regional": "b", "missing-dem": None},
            )
        changed = SimpleNamespace(
            source_coverage=SourceCoverage.collect("sample", ({"url": "local", "sha256": "c"},))
        )
        with (
            patch(
                "lib.tests.fixtures.vegetation.pin_sources.prepare_view",
                side_effect=[near, changed],
            ),
            self.assertRaisesRegex(ValueError, "Source changed during capture: local"),
        ):
            collect_pins({}, ["near", "changed"])

    def test_catalog_views_and_walks_resolve_to_reference_inputs(self):
        config = load_catalog()
        for site_id, site in load_sites().items():
            with self.subTest(site=site_id):
                self.assertGreaterEqual(len(set(site["views"])), 2)
                self.assertTrue(site["reference_photos"])
                for photo in site["reference_photos"]:
                    self.assertEqual(
                        date.fromisoformat(photo["date"]).isoformat(), photo["date"]
                    )
                captures = site_views(site, config)
                aerial = {row["view"]: row for row in site.get("aerial_references", ())}
                photographed = {
                    photo["view"] for photo in site["reference_photos"] if "view" in photo
                }
                self.assertLessEqual(photographed, {view["id"] for view, _ in captures})
                self.assertEqual(
                    set(aerial),
                    {
                        view["id"]
                        for view, _ in captures
                        if "absolute_eye_m" in view and view["pitch_deg"] < -89.9
                    },
                )
                for view, view_config in captures:
                    self.assertTrue(view.get("utc", view_config["utc"]))
                    self.assertTrue(view_config["source_pins"])
                    if "absolute_eye_m" in view and view["id"] not in aerial:
                        self.assertIn(view["id"], photographed)
                    if row := aerial.get(view["id"]):
                        self.assertGreater(row["source_resolution_m"], 0)
                        height = view["absolute_eye_m"] - row["ground_plane_m"]
                        fov = math.radians(
                            view.get(
                                "vertical_fov_deg", view_config["vertical_fov_deg"]
                            )
                        )
                        width_px, height_px = row["size_px"]
                        self.assertGreater(height, 0)
                        self.assertEqual(view["heading_deg"], 0)
                        self.assertLess(view["pitch_deg"], -89.9)
                        at_plane = 2 * height * math.tan(fov / 2)
                        if row.get("registration") == "solved_ground":
                            self.assertGreater(at_plane, row["span_m"][1])
                            overview = row.get("raster_overview", 1)
                            self.assertEqual(
                                row["raster_window"][2:],
                                [overview * size for size in row["size_px"]],
                            )
                            x0, y0, x1, y1 = row["bounds"]
                            self.assertEqual(row["span_m"], [x1 - x0, y1 - y0])
                        else:
                            self.assertAlmostEqual(row["span_m"][1], at_plane, places=2)
                        self.assertAlmostEqual(
                            row["span_m"][0] / row["span_m"][1],
                            width_px / height_px,
                            places=4,
                        )
                        if period := row.get("acquisition_date_range"):
                            self.assertNotIn("date", row)
                            first, last = period
                            start, end = date.fromisoformat(first), date.fromisoformat(last)
                            self.assertEqual([start.isoformat(), end.isoformat()], period)
                            self.assertLess(start, end)
                        else:
                            self.assertEqual(
                                date.fromisoformat(row["date"]).isoformat(), row["date"]
                            )
                        self.assertRegex(row["sha256"], r"^[0-9a-f]{64}$")
                if "walk" in site:
                    walk_config = captures[0][1]
                    self.assertIn(
                        walk_config["walks"][site["walk"]]["origin"], site["views"]
                    )

    def test_aerial_colour_preserves_location_and_frequency_uses_metres(self):
        image = np.empty((64, 128, 3), dtype=np.uint8)
        image[:, :64] = (173, 145, 118)
        image[:, 64:] = (63, 89, 56)
        reference = Image.fromarray(image)
        flipped = Image.fromarray(image[:, ::-1])
        self.assertEqual(
            compare_images(reference, reference, (128, 64), 1)[
                "window_lightness_chroma_overlap"
            ]["32.0"],
            [1.0, 1.0],
        )
        result = compare_images(reference, flipped, (128, 64), 1)
        self.assertEqual(result["global_lightness_chroma_overlap"], (1.0, 1.0))
        self.assertEqual(result["window_lightness_chroma_overlap"]["32.0"], [0.0, 0.0])
        self.assertAlmostEqual(result["green_red_rank_correlation"], -1.0)

        east_m = np.arange(128) * 0.5
        wave = np.broadcast_to(np.sin(2 * np.pi * east_m / 6.4), (96, 128))
        self.assertEqual(wavelength_power(wave, (0.5, 0.5), (2, 4, 8, 16)).argmax(), 1)

    def test_aerial_overview_preserves_the_pinned_native_window(self):
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.transform import from_origin

        coarse = np.arange(3 * 6 * 8, dtype="u1").reshape(3, 6, 8)
        pixels = coarse.repeat(2, axis=1).repeat(2, axis=2)
        record = {
            "view": "aerial overview",
            "crs": 32737,
            "raster_window": [2, 4, 12, 8],
            "raster_overview": 2,
            "size_px": [6, 4],
            "bounds": [102, 188, 114, 196],
        }
        with TemporaryDirectory() as directory:
            raster = Path(directory) / "reference.tif"
            with rasterio.open(
                raster, "w", driver="GTiff", width=16, height=12, count=3,
                dtype="uint8", crs="EPSG:32737", transform=from_origin(100, 200, 1, 1),
            ) as image:
                image.write(pixels)
                image.build_overviews([2], Resampling.average)
            data = read_raster_window(raster, record)
            expected = np.moveaxis(coarse[:, 2:6, 1:7], 0, -1)
            self.assertEqual(data, expected.tobytes())
            with self.assertRaisesRegex(ValueError, "pinned RGB raster window changed"):
                read_raster_window(raster, record | {"raster_overview": 4})

    def test_aerial_water_observation_reports_only_supported_overlap(self):
        import shapely
        from shapely.geometry import mapping

        site = load_sites()["tz-jozani-mangrove-creek"]
        original = next(row for row in site["aerial_references"] if "open_water_observation" in row)
        source = SimpleNamespace(lon=39.4289, lat=-6.2807, metres=np.array([110653, 111132]))
        fitted = SimpleNamespace(footprint=shapely.box(0, 0, 10, 10))
        world = SimpleNamespace(source=source, water_plan=(fitted,))
        self.assertGreater(
            observed_open_water(world, original, original["open_water_observation"])["observed_m2"],
            700,
        )
        with self.assertRaisesRegex(ValueError, "water observation does not match"):
            observed_open_water(
                world, original | {"sha256": "a" * 64}, original["open_water_observation"]
            )
        with TemporaryDirectory() as work:
            local = shapely.box(5, 0, 15, 10)
            geometry = shapely.transform(
                local, lambda xy: xy / source.metres + [source.lon, source.lat]
            )
            observation = Path(work) / "water.geojson"
            observation.write_text(json.dumps({
                "properties": {"raster_window_sha256": original["sha256"], "acquisition_date": original["date"]},
                "geometry": mapping(geometry),
            }))
            result = observed_open_water(world, original, observation)
        self.assertAlmostEqual(result["fitted_fraction"], 0.5)
        self.assertAlmostEqual(result["nearest_fitted_water_m"], 0)

    def test_only_development_views_use_open_water_observations_to_reserve_plants(self):
        site = load_sites()["tz-jozani-mangrove-creek"]
        _, development = site_views(site, {})[0]
        _, holdout = site_views(site | {"partition": "holdout"}, {})[0]
        self.assertEqual(len(development["observed_open_water"]), 1)
        self.assertNotIn("observed_open_water", holdout)

    def test_aerial_registration_recovers_a_contact_on_sloping_ground(self):
        from outshine.rendering.glsl import projection

        camera = SimpleNamespace(
            eye=np.array([0.0, 0.0, 10.0]),
            look=np.array([0.0, 1e-8, -1.0]),
            focal=360,
        )
        matrix, *_ = projection(camera)
        cols = (np.arange(320) + 0.5) / 320 * 2 - 1
        # The contact at east 1.5 m lies on the surface z = 2 * east.
        boundary = 1.5 / (10 - 3) * 720 / 1280
        rgb = np.broadcast_to(
            np.where(cols > boundary, 200, 40)[None, :, None], (180, 320, 3)
        ).astype(np.uint8)
        n = REGISTRATION_SAMPLES
        east = np.tile(np.repeat([1.0, 2.0], n), n)
        ground = np.column_stack((east, np.zeros_like(east), 2 * east))
        flat = ground.copy()
        flat[:, 2] = 0
        image = Image.fromarray(rgb)
        registered = resample_projection(image, matrix, ground, (2, 1))
        unregistered = resample_projection(image, matrix, flat, (2, 1))
        np.testing.assert_array_equal(np.asarray(registered)[0, :, 0], [40, 200])
        np.testing.assert_array_equal(np.asarray(unregistered)[0, :, 0], [40, 40])

    def test_coarse_aerial_comparison_requires_multiple_resolved_bands(self):
        metres = np.arange(32) * 10
        stripes = []
        for wavelength in (27, 55):
            tone = 128 + 85 * np.sin(2 * np.pi * metres / wavelength)
            rgb = np.broadcast_to(tone[None, :, None], (18, 32, 3)).astype(np.uint8)
            stripes.append(Image.fromarray(rgb))
        report = compare_images(*stripes, (320, 180), 10)
        self.assertEqual(report["wavelength_bounds_m"], [20.0, 32.0, 64.0])
        self.assertLess(report["spectrum_overlap"], 0.35)
        self.assertNotIn("8.0", report["window_lightness_chroma_overlap"])
        coarse = compare_images(*stripes, (3200, 1800), 100)
        self.assertIsNone(coarse["spectrum_overlap"])

    def test_corridor_fit_recovers_the_width_of_a_known_lightness_profile(self):
        cross_m = (np.arange(160) + 0.5) / 2 - 40
        t = np.clip((np.abs(cross_m) - 2.75) / 9.5, 0, 1)
        reference = np.broadcast_to(
            (50 + 30 * (1 - t**2 * (3 - 2 * t)))[:, None], (160, 320)
        )
        result = corridor_agreement(
            reference,
            reference,
            np.array([160, 80]),
            {"bearing_deg": 90, "tread_width_m": 5.5},
        )
        self.assertEqual(result["normalized_lightness_rmse"], 0)
        self.assertAlmostEqual(result["reference"]["width_m"], 15.0, delta=0.25)
        self.assertAlmostEqual(result["fit_initial_falloff_m"], 9.5, delta=0.1)

    def test_offroad_dark_patches_ignore_road_shadows_and_single_pixels(self):
        plain = np.full((140, 180), 70.0)
        planted = plain.copy()
        planted[67:73] = 30
        planted[36, 50] = 30
        planted[35:39, 66:70] = 44
        report = offroad_dark_patches(
            plain,
            planted,
            np.array([90.0, 70.0]),
            np.array([0.5, 0.5]),
            {"bearing_deg": 90, "offroad_distance_m": [10, 28]},
        )
        self.assertEqual(report["fractions"]["0.23"][0], 0)
        self.assertAlmostEqual(
            report["sample_area_m2"] * report["fractions"]["0.23"][1], 4.0
        )

    def test_offroad_contrast_excludes_the_road_from_each_blur_scale(self):
        plain = np.zeros((140, 180, 3))
        plain[..., 0] = 70
        road = plain.copy()
        road[67:73, :, 0] = 19
        corridor = {"bearing_deg": 90, "offroad_distance_m": [10, 28]}
        report = offroad_appearance(
            plain, road, np.array([90, 70]), np.full(2, 0.5), corridor
        )
        np.testing.assert_allclose(report["lightness_band_stddev"], 0, atol=1e-10)
        self.assertEqual(*report["lab_p10_p50_p90"])
        road[35:39, 66:70, 0] = 45
        planted = offroad_appearance(
            plain, road, np.array([90, 70]), np.full(2, 0.5), corridor
        )
        self.assertGreater(planted["lightness_band_stddev"][1][0], 0.1)

    def test_atlas_pins_cover_every_development_window(self):
        path = DEVELOPMENT.with_name("atlas-development-pins.json")
        self.assertEqual(
            set(json.loads(path.read_text())),
            {tile_name(key) for key in development_keys()},
        )

    def test_replay_rebuilds_an_atlas_missing_regional_evidence(self):
        site = load_sites()["au-wilsons-promontory-squeaky-beach"]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "build/vegetation-atlas" / site["id"]
            output.mkdir(parents=True)
            (output / "atlas.json").write_text(json.dumps({"coastal_habitats": [1]}))
            with (
                patch("lib.tests.fixtures.vegetation.build_atlas.ROOT", root),
                patch(
                    "lib.tests.fixtures.vegetation.build_atlas.build_atlas",
                    return_value={"coastal_habitats": [1], "fractional_cover": [1]},
                ) as build,
            ):
                self.assertEqual(replay_atlas(site), output)
            _, _, keys = build.call_args.args
            pins = build.call_args.kwargs["pinned"]
            self.assertIn("16315-6449", pins)
            self.assertEqual({tile_name(key) for key in keys}, pins.keys())

    def test_cli_renders_site_views_once_in_manifest_order(self):
        site_id = "at-koerbersee-treeline"
        args = ["render_places", "--vegetation-site", site_id]
        with (
            patch("sys.argv", [*args, "--vegetation-site", site_id]),
            patch("lib.tests.render_places.render_scene") as render,
        ):
            main()
        expected = load_sites()[site_id]["views"]
        self.assertEqual(
            [call.args[0]["id"] for call in render.call_args_list], expected
        )
        for call, view_id in zip(render.call_args_list, expected, strict=True):
            self.assertEqual(Path(call.args[2]).name, f"{view_id}.png")
            self.assertTrue(call.args[1]["source_pins"])

    def test_cli_preserves_both_linear_frames_for_selected_views(self):
        site_id = "au-wilsons-promontory-squeaky-beach"
        expected = ["SqueakyBeach-ShoalGrazingAbove", "SqueakyBeach-ShoalGrazingBelow"]
        with TemporaryDirectory() as directory:
            output = Path(directory)
            sky = output / "retained-sky"
            args = [
                "render_places",
                "--vegetation-site",
                site_id,
                "--view",
                expected[1],
                "--view",
                expected[0],
                "--paired",
                "--sky-dir",
                str(sky),
                "--output",
                str(output),
            ]
            with (
                patch("sys.argv", args),
                patch(
                    "lib.tests.fixtures.vegetation.build_atlas.replay_atlas",
                    return_value=output / "atlas",
                ) as atlas,
                patch("lib.tests.render_places.render_scene") as render,
                patch("lib.tests.render_places.blender_run") as blender,
            ):
                main()

            frames = []
            atlas.assert_called_once_with(load_sites()[site_id])
            self.assertEqual(render.call_count, 2 * len(expected))
            for view, (glsl, eevee) in zip(
                expected,
                zip(
                    render.call_args_list[::2], render.call_args_list[1::2], strict=True
                ),
                strict=True,
            ):
                self.assertEqual(glsl.args[:2], eevee.args[:2])
                self.assertEqual(glsl.args[0]["id"], view)
                self.assertEqual(glsl.args[1]["vegetation_atlas"], str(output / "atlas"))
                for call, backend, label in (
                    (glsl, "glsl", "glsl"),
                    (eevee, "blender", "eevee"),
                ):
                    self.assertEqual(call.kwargs["backend"], backend)
                    self.assertEqual(call.kwargs["sky_dir"], sky)
                    self.assertTrue(call.kwargs["linear"])
                    frame = output / "linear" / f"{view}-{label}.npy"
                    self.assertEqual(call.args[2], frame)
                    frames.append(str(frame))
            blender.assert_called_once()
            self.assertEqual(blender.call_args.args[1], [frames, str(output / "agx")])

    def test_cli_replays_only_selected_walk_samples(self):
        args = [
            "render_places",
            "--vegetation-site",
            "ca-lynn-canyon-coastal-forest",
            "--vegetation-walk-sample",
            "4",
            "--vegetation-walk-sample",
            "5",
            "--vegetation-atlas",
            "/tmp/test-atlas",
        ]
        frames = [{"id": "Walk0004"}, {"id": "Walk0005"}]
        with (
            patch("sys.argv", args),
            patch("lib.tests.render_places.walk_samples", return_value=frames) as samples,
            patch("lib.tests.render_places.render_scene") as render,
        ):
            main()
        samples.assert_called_once()
        view, config, profile, indices = samples.call_args.args
        self.assertEqual(view["id"], profile["origin"])
        self.assertEqual(config["vegetation_atlas"], str(Path(args[-1]).resolve()))
        self.assertEqual(indices, [4, 5])
        self.assertEqual([call.args[0] for call in render.call_args_list], frames)

    def test_holdout_captures_pin_sources_and_reference_photos(self):
        view_counts = {
            "whc-8": 3,
            "whc-1400": 7,
            "whc-25": 6,
            "whc-774": 7,
            "whc-889": 5,
            "nps-voya": 5,
            "kba-6832": 4,
            "whc-1432": 7,
            "whc-289": 5,
            "whc-682": 4,
            "whc-798": 6,
            "whc-494": 2,
            "whc-98": 2,
            "whc-1193": 2,
            "whc-151": 2,
            "whc-937": 2,
            "whc-985": 2,
            "whc-1406": 6,
            "whc-1342": 4,
            "whc-1685": 9,
            "whc-447": 2,
            "whc-966": 3,
            "whc-1416": 4,
            "whc-1102": 5,
            "whc-33": 2,
            "whc-419": 2,
            "whc-1094": 2,
            "whc-1179": 5,
            "whc-1410": 6,
            "whc-1317": 3,
            "whc-274": 3,
            "whc-1505": 3,
            "whc-1013": 3,
            "whc-1722": 3,
            "whc-1427": 4,
            "whc-1751": 4,
            "whc-1591": 2,
            "whc-368": 3,
            "whc-486": 3,
            "whc-551": 5,
            "whc-854": 4,
            "whc-1061": 2,
            "whc-1604": 2,
            "whc-1574": 2,
            "whc-892": 3,
            "whc-1": 4,
            "whc-1017": 3,
            "whc-999": 4,
            "whc-967": 2,
            "whc-685": 4,
            "whc-928": 2,
            "whc-99": 5,
            "whc-1149": 4,
        }
        sites = load_holdout_anchors()
        self.assertLessEqual(view_counts.keys(), {site["id"] for site in sites})
        for site in sites:
            with self.subTest(site=site["id"]):
                self.assertTrue(site["capture"])
                self.assertTrue(site["checks"])
                self.assertTrue(site["evidence_gaps"])
                self.assertTrue(site["reference_photos"])
                for photo in site["reference_photos"]:
                    value = photo["date"]
                    if len(value) == 4:
                        parsed = date.fromisoformat(value + "-01-01").isoformat()[:4]
                    elif len(value) == 7:
                        parsed = date.fromisoformat(value + "-01").isoformat()[:7]
                    else:
                        parsed = date.fromisoformat(value).isoformat()
                    self.assertEqual(parsed, value)
                    self.assertRegex(photo["sha256"], r"^[0-9a-f]{64}$")
                captures = site_views(site, {})
                self.assertEqual(len(captures), len(set(site["views"])))
                self.assertGreaterEqual(len(captures), 2)
                if site["id"] in view_counts:
                    self.assertEqual(len(captures), view_counts[site["id"]])
                for view, config in captures:
                    if view["id"] == "Forsinard-Pools":
                        self.assertEqual(view["absolute_eye_m"], 170.4)
                    elif "water_eye_offset_m" in view:
                        self.assertIn(
                            view.get("support"), (None, "water", "absolute station")
                        )
                        self.assertNotIn("absolute_eye_m", view)
                    else:
                        self.assertTrue(view.get("support", "ground"))
                        self.assertNotIn("absolute_eye_m", view)
                    self.assertTrue(config["source_pins"])
                if "walk" in site:
                    walk = captures[0][1]["walks"][site["walk"]]
                    self.assertIn(walk["origin"], site["views"])

    def test_ohrid_water_pair_brackets_the_surface_at_one_station(self):
        site = next(site for site in load_holdout_anchors() if site["id"] == "whc-99")
        views = {view["id"]: view for view, _ in site_views(site, {})}
        above = views["Ohrid-KaneoAbove"]
        below = views["Ohrid-KaneoBelow"]
        bed = views["Ohrid-KaneoBed"]
        for key in ("latitude", "longitude", "heading_deg"):
            self.assertEqual(above[key], below[key])
            self.assertEqual(below[key], bed[key])
        self.assertGreater(above["water_eye_offset_m"], 0)
        self.assertLess(below["water_eye_offset_m"], 0)
        self.assertLess(bed["water_eye_offset_m"], below["water_eye_offset_m"])

    def test_brule_narrows_reserves_a_new_anchor_and_keeps_the_artery_replay(self):
        captures = load_holdout_captures()
        site = captures["nps-voya"]
        replay = captures[site["independence"]["replaces"]]
        self.assertEqual(replay["id"], "whc-1415")
        self.assertEqual(replay["partition"], "replay")
        self.assertEqual(replay["independence"]["status"], "exposed")
        self.assertEqual(replay["capture"], "holdout/pimachiowin.json")
        self.assertEqual(len(site_views(replay, {})), 7)
        views = {view["id"]: view for view, _ in site_views(site, {})}
        above, below = views["Voyageurs-BruleAbove"], views["Voyageurs-BruleBelow"]
        for key in ("latitude", "longitude", "heading_deg", "offset_east_north_m", "utc"):
            self.assertEqual(above[key], below[key])
        self.assertGreater(above["water_eye_offset_m"], 0)
        self.assertLess(below["water_eye_offset_m"], 0)

    def test_bintumani_reserves_a_new_anchor_and_keeps_the_nimba_replay(self):
        independent = {site["id"] for site in load_holdout_anchors()}
        self.assertIn("kba-6832", independent)
        self.assertNotIn("whc-155", independent)
        captures = load_holdout_captures()
        replacement = captures["kba-6832"]
        replay = captures[replacement["independence"]["replaces"]]
        self.assertEqual(replay["id"], "whc-155")
        self.assertEqual(replay["partition"], "replay")
        self.assertEqual(replay["independence"]["status"], "exposed")
        self.assertEqual(replay["capture"], "holdout/nimba.json")
        self.assertEqual(len(site_views(replay, {})), 5)
        views = {view["id"]: view for view, _ in site_views(replacement, {})}
        saddle = [views[f"Bintumani-SouthSaddle{suffix}"] for suffix in ("", "-LowOblique", "-HighOblique")]
        for key in ("latitude", "longitude", "heading_deg", "support"):
            self.assertEqual(len({view[key] for view in saddle}), 1)
        self.assertEqual([view.get("eye_height_m") for view in saddle], [None, 60, 280])

    def test_otter_point_replay_preserves_the_development_recipe(self):
        site_id = "mw-otter-point-replay"
        development = load_sites()
        self.assertNotIn(site_id, development)
        self.assertNotIn(site_id, {site["id"] for site in load_holdout_anchors()})
        captures = load_holdout_captures()
        expected = captures[site_id]
        self.assertEqual(expected["independence"]["status"], "exposed")
        self.assertEqual(captures["whc-289"]["independence"]["replaces"], site_id)
        with (
            patch("sys.argv", ["render_places", "--vegetation-holdout", site_id]),
            patch("lib.tests.render_places.render_scene") as render,
        ):
            main()
        self.assertEqual(
            [call.args[0]["id"] for call in render.call_args_list], expected["views"]
        )
        holdout = render.call_args.args[1]
        self.assertTrue(holdout["source_pins"])
        _, reference = site_views(development["mw-nkhata-rocky-bed"], {})[0]
        for key in ("maximum_depth_m", "clasts_per_m2", "colonization"):
            self.assertEqual(
                holdout["rocky_beds"][0][key], reference["rocky_beds"][0][key]
            )
        self.assertEqual(
            holdout["rocky_beds"][0]["outcrop"]["relief_m"],
            reference["rocky_beds"][0]["outcrop"]["relief_m"],
        )

    def test_lord_howe_pairs_default_ocean_views_at_the_reef_photo(self):
        site = next(row for row in load_holdout_anchors() if row["id"] == "whc-186")
        captures = site_views(site, {})
        self.assertEqual(len(captures), 5)
        for view, config in captures[:3]:
            self.assertTrue(view["support"])
            self.assertTrue(config["source_pins"])
        (above, config), (below, _) = captures[-2:]
        photo = site["reference_photos"][-1]
        for field in ("latitude", "longitude"):
            self.assertEqual(above[field], photo["camera"][field])
            self.assertEqual(below[field], above[field])
        self.assertEqual(below["utc"], above["utc"])
        self.assertGreater(above["water_eye_offset_m"], 0)
        self.assertLess(below["water_eye_offset_m"], 0)
        self.assertNotIn("coastal_surveys", config)
        self.assertTrue(config["source_pins"])

    def test_bento_gomes_pairs_the_waterline_at_one_station(self):
        site = load_sites()["br-pocone-transpantaneira-floodplain"]
        views = {view["id"]: view for view, _ in site_views(site, {})}
        above = views["Pantanal-BentoGomesAbove"]
        below = views["Pantanal-BentoGomesBelow"]
        for field in (
            "latitude", "longitude", "utc", "heading_deg", "pitch_deg", "vertical_fov_deg",
            "offset_east_north_m",
        ):
            self.assertEqual(above[field], below[field])
        self.assertGreater(above["water_eye_offset_m"], 0)
        self.assertLess(below["water_eye_offset_m"], 0)
        east = views["Pantanal-BentoGomesEast"]
        self.assertEqual(east["utc"], above["utc"])
        self.assertEqual(east["support"], "road")

    def test_lake_gunn_water_pair_shares_the_shore_and_view_direction(self):
        site = next(row for row in load_holdout_anchors() if row["id"] == "whc-551")
        (above, config), (below, _) = site_views(site, {})[-2:]
        for field in (
            "latitude",
            "longitude",
            "utc",
            "heading_deg",
            "pitch_deg",
            "water_wind",
        ):
            self.assertEqual(above[field], below[field])
        self.assertGreater(above["water_eye_offset_m"], 0)
        self.assertLess(below["water_eye_offset_m"], 0)
        self.assertNotIn("water_optics", config)

    def test_east_rennell_water_pair_uses_the_reported_secchi_depth(self):
        site = next(row for row in load_holdout_anchors() if row["id"] == "whc-854")
        (above, config), (below, _) = site_views(site, {})[-2:]
        for field in ("latitude", "longitude", "heading_deg", "pitch_deg"):
            self.assertEqual(above[field], below[field])
        self.assertGreater(above["water_eye_offset_m"], 0)
        self.assertLess(below["water_eye_offset_m"], 0)
        (profile,) = config["water_optics"]
        self.assertEqual(
            (profile["water_class"], profile["source_id"], profile["secchi_depth_m"]),
            ("lake", "6376570", 6.9),
        )

    def test_turquoise_bay_pairs_cameras_on_one_pinned_survey(self):
        site = next(row for row in load_holdout_anchors() if row["id"] == "whc-1369")
        (above, config), (below, _), (step, _), (control, _) = site_views(site, {})
        survey_name = above["coastal_survey"]
        for view in (below, step, control):
            self.assertEqual(view["coastal_survey"], survey_name)
            self.assertLess(view["water_eye_offset_m"], 0)
        self.assertGreater(above["water_eye_offset_m"], 0)
        for coordinate in ("latitude", "longitude"):
            self.assertEqual(above[coordinate], below[coordinate])
            self.assertEqual(below[coordinate], step[coordinate])
        self.assertTrue(step["offset_east_north_m"])
        self.assertNotIn("offset_east_north_m", below)
        survey = config["coastal_surveys"][survey_name]
        self.assertEqual(survey["vertical_datum"], survey["bed"]["vertical_datum"])
        self.assertRegex(survey["bed"]["sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(config["source_pins"])

    def test_boorangoora_pairs_cameras_with_one_observed_clarity_prior(self):
        site = next(row for row in load_holdout_anchors() if row["id"] == "whc-630")
        (beach, config), (above, _), (below, _), (step, _) = site_views(site, {})
        self.assertNotIn("water_eye_offset_m", beach)
        for coordinate in ("latitude", "longitude", "offset_east_north_m"):
            self.assertEqual(above[coordinate], below[coordinate])
        self.assertGreater(above["water_eye_offset_m"], 0)
        self.assertLess(below["water_eye_offset_m"], 0)
        self.assertEqual(below["water_eye_offset_m"], step["water_eye_offset_m"])
        self.assertNotEqual(below["offset_east_north_m"], step["offset_east_north_m"])
        (profile,) = config["water_optics"]
        self.assertEqual(
            (profile["water_class"], profile["source_id"], profile["secchi_depth_m"]),
            ("lake", "22771943", 8.6),
        )
        for key in ("coastal_surveys", "water_vegetation"):
            self.assertNotIn(key, config)
        self.assertTrue(config["source_pins"])
        for photo in site["reference_photos"]:
            self.assertRegex(photo["sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(
                date.fromisoformat(photo["date"]).isoformat(), photo["date"]
            )
