import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering.aurora import auroral_radiance, visible_aurora
from outshine.rendering.sky_environment import SkyEnvironment
from outshine.weather.geomagnetic import (
    GeomagneticActivity,
    dipole_north,
    oval_boundaries,
)
from outshine.world.celestial import celestial_bodies
from outshine.world.scene import direction

from lib.tests.fixtures.weather.catalog import PILOT

EVENTS = Path(PILOT).with_name("aurora-events.json")


class AuroraTest(unittest.TestCase):
    def test_igrf14_and_storm_equatorward_bound(self):
        time = datetime.fromisoformat("2025-01-01T00:00:00Z")
        axis = dipole_north(time)
        lat, lon = np.rad2deg([np.arcsin(axis[2]), np.arctan2(axis[1], axis[0])])
        self.assertAlmostEqual(lat, 80.789, delta=0.01)
        self.assertAlmostEqual(lon, -72.762, delta=0.01)
        quiet = GeomagneticActivity(1)
        active = GeomagneticActivity(8.7, -339, 1073)
        quiet_red, quiet_green = oval_boundaries(quiet, 0.0)
        active_red, active_green = oval_boundaries(active, 0.0)
        self.assertLess(active_red, quiet_red - 15)
        self.assertLess(active_green, quiet_green - 8)
        self.assertGreater(oval_boundaries(active, 1.0)[0], active_red)
        for activity in ((9.1, 0, 0), (5, np.inf, 0), (5, 0, -1)):
            with self.assertRaisesRegex(ValueError, "geomagnetic activity"):
                GeomagneticActivity(*activity)

    def test_observed_hours_drive_both_hemispheres_and_allow_motion(self):
        events = json.loads(EVENTS.read_text())
        rows = events["indices"]["rows"]
        quiet = GeomagneticActivity(**rows[events["control_hours"]["quiet"]])
        for site_id, site in events["sites"].items():
            with self.subTest(site=site_id):
                observer = (site["latitude"], site["longitude"], site["height_m"])
                epoch = datetime.fromisoformat(site["utc"])
                start = datetime.fromisoformat(site["activity_hour"])
                self.assertLessEqual(start, epoch - timedelta(minutes=2))
                self.assertLess(epoch, start + timedelta(hours=1))
                active = GeomagneticActivity(**rows[site["activity_hour"]])
                sun = celestial_bodies(*observer, epoch).sun.direction
                rays = np.array(
                    [
                        direction(site["heading_deg"] + azimuth, elevation)
                        for elevation in (8, 18, 28, 45, 62)
                        for azimuth in (-20, -10, 0, 10, 20)
                    ]
                )
                light = auroral_radiance(*observer, rays, sun, epoch, active)
                still = auroral_radiance(*observer, rays, sun, epoch, quiet)
                later = auroral_radiance(
                    *observer, rays, sun, epoch - timedelta(minutes=2), active
                )
                self.assertTrue(np.isfinite(light).all())
                self.assertGreater(light.max(), 0.012)
                self.assertLess(still.max(), 0.08 * light.max())
                self.assertGreater(np.max(np.abs(light - later)), 1e-4)
                np.testing.assert_array_equal(
                    auroral_radiance(
                        *observer, rays, np.array([0.8, 0, 0.6]), epoch, active
                    ),
                    0.0,
                )

    def test_angular_cloud_transmission_attenuates_the_same_layer(self):
        latitude, longitude, altitude = 52.2689, 10.5268, 95.0
        time = datetime.fromisoformat("2024-05-10T22:16:00Z")
        world = SimpleNamespace(
            sun=celestial_bodies(latitude, longitude, altitude, time).sun.direction,
            look=direction(67.5, 29),
            focal=692,
            eye=[0, 0, altitude],
            source=SimpleNamespace(datum=0, lat=latitude, lon=longitude),
            utc=time,
            aerosol_extinction=0,
            clouds=None,
            geomagnetic_activity=GeomagneticActivity(8.7, -339, 1073),
        )
        night = np.zeros((8, 16, 3))
        with patch("outshine.rendering.aurora._SIZE", (64, 36)):
            clear = visible_aurora(world).radiance
            world.clouds = object()
            dim = SkyEnvironment(night, 0, cloud_transmission=np.full((8, 16, 1), 0.12))
            np.testing.assert_allclose(
                visible_aurora(world, dim).radiance, 0.12 * clear, atol=1e-7
            )
            blocked = SkyEnvironment(night, 0, cloud_transmission=np.zeros((8, 16, 1)))
            self.assertIsNone(visible_aurora(world, blocked))
            self.assertIsNone(visible_aurora(world))
