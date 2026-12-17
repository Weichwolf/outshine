import collections
import datetime
import hashlib
import json
import unittest
from unittest.mock import patch

from lib.tests import render_places
from lib.tests.fixtures.infrastructure.catalog import load_survey
from lib.tests.fixtures.vegetation.catalog import CONTINENTS, load_holdout_captures
from lib.tests.fixtures.vegetation.catalog import load_sites as vegetation_sites
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.fixtures.weather.catalog import (
    DEVELOPMENT,
    HOLDOUTS,
    PILOT,
    load_anchors,
    load_sites,
    site_views,
)
from lib.tests.fixtures.weather.era5 import load_era5_series
from lib.tests.fixtures.weather.replay_hourly import hourly_times, weather_series

SURVEY_CONTINENTS = {
    "Africa": "AF",
    "Asia": "AS",
    "Europe": "EU",
    "North America": "NA",
    "Oceania": "OC",
    "South America": "SA",
}


def coordinates(site):
    return site["latitude"], site["longitude"]


class WeatherCorpusTest(unittest.TestCase):
    def test_longyear_solstice_photos_cover_local_day_with_weather(self):
        path = DEVELOPMENT.with_name("longyear-2025-solstices.json")
        manifest = json.loads(path.read_text())
        self.assertIn(manifest["site_id"], load_anchors("development"))
        self.assertNotIn(manifest["site_id"], load_anchors("holdout"))
        for name, first_hour in (
            ("summer", "2025-06-20T22:00:00Z"),
            ("winter", "2025-12-20T23:00:00Z"),
        ):
            with self.subTest(sequence=name):
                sequence = manifest["sequences"][name]
                clocks = hourly_times(manifest, sequence)
                self.assertEqual(clocks[0], datetime.datetime.fromisoformat(first_hour))
                self.assertEqual(len(clocks), 24)
                series = weather_series(path, sequence)
                for clock, photo in zip(clocks, sequence["photos"], strict=True):
                    series.at(clock)
                    self.assertRegex(photo["sha256"], r"^[a-f0-9]{64}$")
                    self.assertTrue(photo["asset"].startswith("https://"))

    def test_holdout_reservation_has_distinct_sites_and_preserves_shared_splits(self):
        year = json.loads(HOLDOUTS.read_text())["reference_year"]
        self.assertEqual(
            (datetime.date(year + 1, 1, 1) - datetime.date(year, 1, 1)).days, 365
        )
        sites = load_anchors("holdout").values()
        self.assertEqual(
            collections.Counter(site["continent"] for site in sites),
            dict.fromkeys(CONTINENTS, 10),
        )
        development = load_anchors("development")
        ids = set(development)
        positions = {coordinates(site) for site in development.values()}
        vegetation = load_holdout_captures()
        infrastructure = {window.area: window for window in load_survey()}

        for site in sites:
            with self.subTest(site=site["id"]):
                site_id = site["id"]
                at = coordinates(site)
                self.assertNotIn(site_id, ids)
                self.assertNotIn(at, positions)
                ids.add(site_id)
                positions.add(at)
                self.assertLess(abs(at[0]), 85.05112878)
                self.assertLess(abs(at[1]), 180)
                self.assertTrue(site["stratum"])
                if site["source"] == "vegetation":
                    anchor = vegetation[site_id]
                    self.assertIn(anchor["partition"], ("holdout", "replay"))
                    if anchor["partition"] == "replay":
                        self.assertEqual(anchor["independence"]["status"], "exposed")
                    self.assertEqual(anchor["continent"], site["continent"])
                    self.assertEqual(at, coordinates(anchor))
                elif site["source"] == "infrastructure":
                    window = infrastructure[site_id]
                    self.assertEqual(window.split, "holdout")
                    self.assertEqual(
                        window.continent, SURVEY_CONTINENTS[site["continent"]]
                    )
                    self.assertEqual(at, (window.latitude, window.longitude))
                else:
                    self.assertTrue(site["source"].startswith("https://"))
                    self.assertTrue(site["evidence_lead"].startswith("https://"))

    def test_holdout_evidence_leads_belong_to_the_fixed_reservation(self):
        record = json.loads(
            HOLDOUTS.with_name("holdout-evidence-leads.json").read_text()
        )
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["sites"].keys(), load_anchors("holdout").keys())
        self.assertEqual(
            record["holdout_inventory_sha256"],
            hashlib.sha256(HOLDOUTS.read_bytes()).hexdigest(),
        )
        for site_id, evidence in record["sites"].items():
            with self.subTest(site=site_id):
                self.assertRegex(evidence["era5_2025_sha256"], r"^[a-f0-9]{64}$")
                photos = list(evidence["photo_leads"])
                for photo in photos:
                    self.assertRegex(photo["provider_sha1"], r"^[a-f0-9]{40}$")
                    position = photo["position"]
                    self.assertLessEqual(abs(position["latitude"]), 90)
                    self.assertLessEqual(abs(position["longitude"]), 180)
                for photo in evidence.get("regional_photo_leads", ()):
                    self.assertRegex(photo["provider_sha1"], r"^[a-f0-9]{40}$")
                    self.assertTrue(photo["applicability"])
                    photos.append(photo)
                if frame := evidence.get("observatory_frame"):
                    photos.append(frame)
                self.assertTrue(photos)
                for photo in photos:
                    self.assertTrue(photo["source"].startswith("https://"))
                    self.assertTrue(photo["image"].startswith("https://"))
                    datetime.datetime.fromisoformat(photo["time"]["value"])
                    if utc := photo["time"].get("utc"):
                        self.assertEqual(
                            datetime.datetime.fromisoformat(utc).tzinfo, datetime.UTC
                        )
                    if "retained_asset" in photo:
                        self.assertRegex(photo["sha256"], r"^[a-f0-9]{64}$")
                        self.assertTrue(photo["frame_notes"])

    def test_porto_photo_weather_brackets_its_gps_time_across_midnight(self):
        record = json.loads(
            HOLDOUTS.with_name("holdout-evidence-leads.json").read_text()
        )
        evidence = record["sites"]["porto-ponte-luis"]
        clock = evidence["photo_leads"][0]["time"]
        utc = datetime.datetime.fromisoformat(clock["utc"])
        self.assertEqual(clock["utc_basis"], "exif_gps_clock")
        weather = evidence["capture_weather"]
        path = HOLDOUTS.with_name(weather["receipt"])
        self.assertEqual(
            hashlib.sha256(path.read_bytes()).hexdigest(), weather["sha256"]
        )
        receipt = json.loads(path.read_text())
        self.assertEqual(
            receipt["hourly"]["time"][23:25], ["2016-12-18T23:00", "2016-12-19T00:00"]
        )
        load_era5_series(path).at(utc)

    def test_development_anchors_reuse_shared_development_sites(self):
        inventory = json.loads(DEVELOPMENT.read_text())["station_inventory"]
        self.assertTrue(inventory["url"].startswith("https://www.ncei.noaa.gov/"))
        self.assertRegex(inventory["sha256"], r"^[a-f0-9]{64}$")
        sites = load_anchors("development")
        self.assertEqual(
            collections.Counter(site["continent"] for site in sites.values()),
            dict.fromkeys(CONTINENTS, 40),
        )
        self.assertEqual(
            len({coordinates(site) for site in sites.values()}), len(sites)
        )
        self.assertTrue(sites.keys() >= load_sites().keys())
        self.assertTrue(sites.keys().isdisjoint(load_holdout_captures()))

        records = {
            "weather-pilot": load_sites(),
            "vegetation": vegetation_sites(),
            "aurora": json.loads(PILOT.with_name("aurora-events.json").read_text())[
                "sites"
            ],
        }
        infrastructure = {window.area: window for window in load_survey()}
        for site_id, site in sites.items():
            with self.subTest(site=site_id):
                at = coordinates(site)
                self.assertLess(abs(at[0]), 85.05112878)
                self.assertLess(abs(at[1]), 180)
                self.assertTrue(site["stratum"])
                source = site["source"]
                if source == "infrastructure":
                    window = infrastructure[site_id]
                    self.assertEqual(window.split, "development")
                    self.assertEqual(
                        window.continent, SURVEY_CONTINENTS[site["continent"]]
                    )
                    self.assertEqual(at, (window.latitude, window.longitude))
                elif source == "ncei-isd":
                    self.assertRegex(site_id, r"^ncei-\d{11}$")
                    self.assertTrue(site["station_name"])
                    self.assertTrue(-500 <= site["station_elevation_m"] <= 9000)
                else:
                    record = records[source][site_id]
                    self.assertEqual(at, coordinates(record))
                    if source != "aurora":
                        self.assertEqual(record["partition"], "development")
                        self.assertEqual(record["continent"], site["continent"])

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
        for backend, engine, folder in (
            ("blender", "eevee", "experiments"),
            ("blender", "cycles", "showcase"),
            ("glsl", "eevee", "places"),
        ):
            args = [
                "render_places", "--weather-site", site, "--backend", backend, "--engine", engine,
            ]
            with (
                self.subTest(backend=backend, engine=engine),
                patch("sys.argv", args),
                patch.object(render_places, "render_scene") as render,
            ):
                render_places.main()
            render.assert_called_once()
            view, config, output = render.call_args.args
            self.assertEqual(output.name, "Toreadora-Stand.png")
            self.assertEqual(output.parent, render_places.ROOT / "build/shots" / folder)
            self.assertEqual(view["utc"], config["utc"])
            self.assertEqual(view["weather"], "overcast")
            self.assertEqual(
                view["surface_weather"],
                {"elevation_m": 3940, "temperature_c": 4.3, "dew_point_c": 4.2},
            )
            self.assertEqual(render.call_args.kwargs["backend"], backend)
