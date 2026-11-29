import json
import unittest
from datetime import datetime

import numpy as np
from outshine.rendering.lunar import _mean_earth_rotation, _sample, _surface_hits
from outshine.world.celestial import celestial_bodies

from lib.tests.fixtures.weather.catalog import PILOT


def signed_angle(actual, expected):
    return (actual - expected + 180) % 360 - 180


class LunarTest(unittest.TestCase):
    def test_mean_earth_view_solar_points_and_north_match_horizons(self):
        data = json.loads(PILOT.with_name("lunar-horizons.json").read_text())
        for case in data["cases"]:
            with self.subTest(utc=case["utc"], observer=case["observer"]):
                utc = datetime.fromisoformat(case["utc"])
                celestial = celestial_bodies(*case["observer"], utc)
                geometry = celestial.lunar_geometry
                rotation = _mean_earth_rotation(case["pck_angles_rad"])
                for axis, key, tolerance in (
                    (geometry.toward_observer, "sub_observer_deg", 0.005),
                    (geometry.toward_sun, "sub_solar_deg", 0.0002),
                ):
                    x, y, z = rotation @ axis
                    actual = np.rad2deg(
                        [np.arctan2(y, x), np.arctan2(z, np.hypot(x, y))]
                    )
                    np.testing.assert_allclose(
                        signed_angle(actual, case[key]), 0, atol=tolerance
                    )

                pole_enu = geometry.enu_to_icrf.T @ rotation[2]
                latitude = np.deg2rad(case["observer"][0])
                celestial_north = [0.0, np.cos(latitude), np.sin(latitude)]
                sight = celestial.moon.direction
                east = np.cross(celestial_north, sight)
                north = np.cross(sight, east)
                angle = np.rad2deg(np.arctan2(pole_enu @ east, pole_enu @ north))
                self.assertAlmostEqual(
                    signed_angle(angle, case["apparent_north_pole_angle_deg"]),
                    0,
                    delta=0.002,
                )

    def test_surface_wrap_and_displaced_limb(self):
        field = np.array([[12.0, 9.0, 5.0, 0.0], [4.0, 5.0, 6.0, 8.0]])
        longitude = np.array([-np.pi, np.pi, -0.25 * np.pi])
        latitude = np.array([np.pi * 0.25] * len(longitude))
        np.testing.assert_allclose(_sample(field, longitude, latitude), [6, 6, 9])

        origin = np.array([0.0, 0.0, 400_000.0])
        direction = np.array([[0, 0, -1], [1740 / origin[2], 0, -1]])
        direction /= np.linalg.norm(direction, axis=1)[:, None]
        nominal = np.full((8, 16), 1737.4)
        raised = nominal + 4
        hit, points, _ = _surface_hits(origin, direction, nominal)
        np.testing.assert_array_equal(hit, [0])
        np.testing.assert_allclose(np.linalg.norm(points, axis=1), [1737.4], atol=0.001)
        hit, points, _ = _surface_hits(origin, direction, raised)
        np.testing.assert_array_equal(hit, [0, 1])
        np.testing.assert_allclose(
            np.linalg.norm(points, axis=1), [1741.4, 1741.4], atol=0.001
        )
