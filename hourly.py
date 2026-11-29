"""Integrate the common atmosphere at every hour of the Karekare control date."""

import csv
import sys
from datetime import datetime, timedelta
from math import asin, degrees
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np
from outshine.rendering.glsl import atmosphere
from outshine.rendering.image import gl_context
from outshine.rendering.lunar import lunar_irradiance
from outshine.weather.cloud_profile import cloud_profile
from outshine.world.celestial import celestial_bodies

OBSERVER = (-36.98708477, 174.47616479, 5.33832659664934)
LOCAL_START = datetime(2025, 5, 28, tzinfo=ZoneInfo("Pacific/Auckland"))
LUMA = (0.2126, 0.7152, 0.0722)


def main():
    records = csv.writer(sys.stdout)
    records.writerow(
        (
            "local_clock",
            "weather",
            "sun_elevation_deg",
            "moon_elevation_deg",
            "upper_mean_luma",
            "lower_peak_luma",
        )
    )
    with gl_context() as ctx:
        width, height = 320, 160
        target = ctx.simple_framebuffer((width, height), components=4, dtype="f4")
        elevation = (np.arange(height // 2) + 0.5) * np.pi / height
        for weather in ("clear", "overcast"):
            clouds = cloud_profile(weather, OBSERVER[1], OBSERVER[0], (0, 0), 0, 2083)
            for hour in range(24):
                clock = LOCAL_START + timedelta(hours=hour)
                sky = celestial_bodies(*OBSERVER, clock)
                world = SimpleNamespace(
                    exposure_ev=0.0,
                    submerged=None,
                    aerosol_extinction=0.0,
                    eye=(0.0, 0.0, OBSERVER[2]),
                    source=SimpleNamespace(datum=0.0),
                    sun=sky.sun.direction,
                    look=(1.0, 0.0, 0.0),
                    celestial=sky,
                    clouds=clouds,
                )
                air, solar, _, _, _, lunar = atmosphere(
                    ctx,
                    target,
                    world,
                    (0, 1, 0),
                    (0, 0, 1),
                    environment=True,
                    lunar_flux=lunar_irradiance(sky),
                )
                pixels = np.frombuffer(
                    target.read(components=3, dtype="f4"), dtype="f4"
                ).reshape(height, width, 3)
                values = pixels @ LUMA
                records.writerow(
                    (
                        clock.isoformat(),
                        weather,
                        degrees(asin(sky.sun.direction[2])),
                        degrees(asin(sky.moon.direction[2])),
                        float(
                            np.average(
                                values[height // 2 :].mean(axis=1),
                                weights=np.cos(elevation),
                            )
                        ),
                        float(values[: height // 2].max()),
                    )
                )
                for resource in (air, solar, lunar):
                    if resource is not None:
                        resource.release()
        target.release()


if __name__ == "__main__":
    main()
