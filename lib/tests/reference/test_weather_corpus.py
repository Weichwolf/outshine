import collections
import datetime
import json
import unittest
from unittest.mock import patch

from lib.tests import render_places
from lib.tests.fixtures.infrastructure.catalog import load_survey
from lib.tests.fixtures.vegetation.catalog import CONTINENTS, load_holdout_anchors
from lib.tests.fixtures.vegetation.catalog import load_sites as vegetation_sites
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.fixtures.weather.catalog import PILOT, load_sites, site_views


class WeatherCorpusTest(unittest.TestCase):
    def test_holdout_reservation_has_distinct_sites_and_preserves_shared_splits(self):
        reservation = json.loads(PILOT.with_name("holdouts.json").read_text())
        self.assertEqual(reservation["version"], 1)
        self.assertEqual(reservation["partition"], "holdout")
        year = reservation["reference_year"]
        self.assertEqual(
            (datetime.date(year + 1, 1, 1) - datetime.date(year, 1, 1)).days, 365
        )
        sites = reservation["sites"]
        self.assertEqual(
            collections.Counter(site["continent"] for site in sites),
            dict.fromkeys(CONTINENTS, 10),
        )
        development = load_sites()
        ids = set(development)
        coordinates = {
            (site["latitude"], site["longitude"]) for site in development.values()
        }
        vegetation = {site["id"]: site for site in load_holdout_anchors()}
        infrastructure = {window.area: window for window in load_survey()}
        survey_continents = {
            "Africa": "AF",
            "Asia": "AS",
            "Europe": "EU",
            "North America": "NA",
            "Oceania": "OC",
            "South America": "SA",
        }

        for site in sites:
            with self.subTest(site=site["id"]):
                site_id = site["id"]
                at = (site["latitude"], site["longitude"])
                self.assertNotIn(site_id, ids)
                self.assertNotIn(at, coordinates)
                ids.add(site_id)
                coordinates.add(at)
                self.assertLess(abs(at[0]), 85.05112878)
                self.assertLess(abs(at[1]), 180)
                self.assertTrue(site["stratum"])
                if site["source"] == "vegetation":
                    anchor = vegetation[site_id]
                    self.assertEqual(anchor["partition"], "holdout")
                    self.assertEqual(anchor["continent"], site["continent"])
                    self.assertEqual(at, (anchor["latitude"], anchor["longitude"]))
                elif site["source"] == "infrastructure":
                    window = infrastructure[site_id]
                    self.assertEqual(window.split, "holdout")
                    self.assertEqual(
                        window.continent, survey_continents[site["continent"]]
                    )
                    self.assertEqual(at, (window.latitude, window.longitude))
                else:
                    self.assertTrue(site["source"].startswith("https://"))
                    self.assertTrue(site["evidence_lead"].startswith("https://"))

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
