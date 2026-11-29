import json
import unittest
from datetime import datetime, timedelta, timezone
from math import atan2, degrees

import numpy as np
from outshine.world.celestial import celestial_bodies

from lib.tests.fixtures.weather.catalog import PILOT


def separation_arcsec(first, second):
    cross = np.linalg.norm(np.cross(first, second))
    return 3600 * degrees(atan2(cross, np.dot(first, second)))


class CelestialTest(unittest.TestCase):
    def test_directions_phase_and_sizes_match_jpl_horizons(self):
        fixture = json.loads(PILOT.with_name("celestial-horizons.json").read_text())
        for case in fixture["cases"]:
            utc = datetime.fromisoformat(case["utc"])
            sky = celestial_bodies(*case["observer"], utc)
            for name, disk in (("sun", sky.sun), ("moon", sky.moon)):
                with self.subTest(utc=utc, body=name):
                    reference = case[name]
                    azimuth, elevation = np.deg2rad(
                        [reference["azimuth_deg"], reference["elevation_deg"]]
                    )
                    reference_direction = (
                        np.sin(azimuth) * np.cos(elevation),
                        np.cos(azimuth) * np.cos(elevation),
                        np.sin(elevation),
                    )
                    self.assertAlmostEqual(np.linalg.norm(disk.direction), 1.0)
                    self.assertLess(
                        separation_arcsec(disk.direction, reference_direction), 10
                    )
                    self.assertAlmostEqual(
                        degrees(2 * disk.angular_radius_rad) * 3600,
                        reference["diameter_arcsec"],
                        delta=0.1,
                    )
                    self.assertAlmostEqual(
                        disk.distance_au, reference["distance_au"], delta=1e-7
                    )
            self.assertAlmostEqual(
                sky.lunar_illuminated_fraction * 100,
                case["moon"]["illuminated_percent"],
                delta=0.01,
            )

    def test_timezone_offsets_and_year_boundary(self):
        utc = datetime.fromisoformat("2025-12-31T23:59:59Z")
        observer = (32.0, -106.0, 1200)
        previous = celestial_bodies(*observer, utc)
        local = celestial_bodies(
            *observer, utc.astimezone(timezone(timedelta(hours=-7)))
        )
        following = celestial_bodies(*observer, utc + timedelta(seconds=2))
        for name in ("sun", "moon"):
            disk = getattr(previous, name)
            np.testing.assert_array_equal(
                disk.direction, getattr(local, name).direction
            )
            self.assertLess(
                separation_arcsec(disk.direction, getattr(following, name).direction),
                40,
            )
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            celestial_bodies(*observer, utc.replace(tzinfo=None))
