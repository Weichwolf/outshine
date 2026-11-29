import collections
import datetime
import unittest
from unittest.mock import patch

from lib.tests import render_places
from lib.tests.fixtures.vegetation.catalog import CONTINENTS
from lib.tests.fixtures.vegetation.catalog import load_sites as vegetation_sites
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.fixtures.weather.catalog import PILOT, load_sites, site_views


class WeatherCorpusTest(unittest.TestCase):
    def test_pilot_has_two_replayable_development_sites_per_continent(self):
        sites = load_sites()
        counts = collections.Counter(site["continent"] for site in sites.values())
        self.assertEqual(counts, dict.fromkeys(CONTINENTS, 2))
        vienna = load_catalog()
        vegetation = vegetation_sites()
        case_ids = set()
        for site in sites.values():
            with self.subTest(site=site["id"]):
                self.assertEqual(site["partition"], "development")
                if atlas := site.get("atlas"):
                    self.assertTrue(PILOT.with_name(atlas["pins"]).is_file())
                    self.assertRegex(atlas["manifest_sha256"], r"^[a-f0-9]{64}$")
                for case, (view, config) in zip(
                    site["cases"], site_views(site, vienna, vegetation), strict=True
                ):
                    self.assertNotIn(case["id"], case_ids)
                    case_ids.add(case["id"])
                    self.assertEqual(view["id"], case["id"])
                    self.assertEqual(view["utc"], config["utc"])
                    self.assertEqual(view["latitude"], site["latitude"])
                    self.assertEqual(view["longitude"], site["longitude"])
                    self.assertTrue(config["source_pins"])
                    self.assertIsInstance(config["seed"], int)
                    self.assertEqual(view["weather"], case["weather"])
                    self.assertEqual(
                        view["surface_weather"], case.get("surface_weather")
                    )
                    for utc in (case["utc"], case["weather_evidence"]["sample_utc"]):
                        self.assertEqual(
                            datetime.datetime.fromisoformat(utc).tzinfo, datetime.UTC
                        )
                    self.assertRegex(case["reference"]["sha256"], r"^[a-f0-9]{64}$")
                    self.assertTrue(case["checks"] and case["evidence_limits"])

    def test_render_driver_replays_weather_fixture_through_either_backend(self):
        site = "ec-cajas-laguna-toreadora"
        for backend in ("blender", "glsl"):
            args = ["render_places", "--weather-site", site, "--backend", backend]
            with (
                self.subTest(backend=backend),
                patch("sys.argv", args),
                patch.object(render_places, "render_scene") as render,
            ):
                render_places.main()
            render.assert_called_once()
            view, config, output = render.call_args.args
            self.assertEqual(output.name, "Toreadora-Stand.png")
            self.assertEqual(view["utc"], config["utc"])
            self.assertEqual(view["weather"], "overcast")
            self.assertEqual(
                view["surface_weather"],
                {"elevation_m": 3940, "temperature_c": 4.3, "dew_point_c": 4.2},
            )
            self.assertEqual(render.call_args.kwargs["backend"], backend)
