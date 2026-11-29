import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from math import atan2, degrees
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering.lunar import (
    direct_moonlight,
    lunar_irradiance,
    project_lunar_surface,
)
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

    def test_direct_moonlight_phase_distance_atmosphere_and_clouds(self):
        record = json.loads(
            PILOT.with_name("white-sands-2016-moonlight.json").read_text()
        )
        utc = datetime.fromisoformat(record["night_control"]["utc"])
        sky = celestial_bodies(32.7918, -106.2127, 1222, utc)
        world = SimpleNamespace(
            celestial=sky,
            eye=(0, 0, 2),
            source=SimpleNamespace(datum=1220),
            aerosol_extinction=0.04,
        )
        full = replace(sky, lunar_illuminated_fraction=1.0)
        half = replace(sky, lunar_illuminated_fraction=0.5)
        self.assertAlmostEqual(
            lunar_irradiance(half) / lunar_irradiance(full), 0.091, delta=0.002
        )
        far = replace(
            full, moon=replace(full.moon, distance_au=full.moon.distance_au * 2)
        )
        self.assertAlmostEqual(lunar_irradiance(far) / lunar_irradiance(full), 0.25)
        beam = direct_moonlight(world, 1.0)
        self.assertTrue(np.all(beam > 0))
        self.assertLess(beam[2], beam[0])
        np.testing.assert_array_equal(direct_moonlight(world, 0.25), beam / 4)
        np.testing.assert_array_equal(direct_moonlight(world, 0), np.zeros(3))
        world.celestial = replace(
            sky, moon=replace(sky.moon, direction=-sky.moon.direction)
        )
        np.testing.assert_array_equal(direct_moonlight(world, 1), np.zeros(3))

    def test_rendered_lunar_disk_conserves_normal_irradiance(self):
        utc = datetime.fromisoformat("2016-06-21T07:42:45Z")
        sky = celestial_bodies(32.7918, -106.2127, 1222, utc)
        radius = np.full((16, 32), 1737.4)
        colour = np.full((*radius.shape, 3), 0.4)
        with (
            patch("outshine.rendering.lunar._maps", return_value=(colour, radius)),
            patch("outshine.rendering.lunar.lunar_rotation", return_value=np.eye(3)),
        ):
            disk = project_lunar_surface(sky, ".", np.ones(3), size=64)
        pixel_angle = 1 / (64 * np.linalg.norm(disk.right))
        axis = pixel_angle * (np.arange(64) + 0.5 - 32)
        weight = pixel_angle**2 / (1 + axis[:, None] ** 2 + axis[None, :] ** 2) ** 2
        flux = float(np.sum(weight * (disk.radiance @ [0.2126, 0.7152, 0.0722])))
        self.assertAlmostEqual(flux / lunar_irradiance(sky), 1.0, places=6)
