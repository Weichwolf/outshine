"""Sample the clear sky's diffuse lunar contribution over one local day."""

import csv
import sys
from datetime import datetime, timedelta, timezone
from math import asin, degrees
from types import SimpleNamespace

import numpy as np
from outshine.rendering.glsl import atmosphere
from outshine.rendering.image import gl_context
from outshine.rendering.lunar import lunar_irradiance
from outshine.world.celestial import celestial_bodies

LOCAL_START = datetime(2016, 6, 20, tzinfo=timezone(timedelta(hours=-6)))
POSITION = (32.79183023, -106.2126789, 1221.536734003056)
LUMA = (0.2126, 0.7152, 0.0722)


def mean_sky(ctx, target, body, lunar_flux):
    world = SimpleNamespace(
        exposure_ev=0.0,
        submerged=None,
        aerosol_extinction=0.0,
        source=SimpleNamespace(datum=0.0),
        eye=(0.0, 0.0, POSITION[2]),
        sun=body.sun.direction,
        look=(0.0, 1.0, 0.0),
        celestial=body,
        clouds=None,
    )
    air, sky, _, _, _, lunar = atmosphere(
        ctx,
        target,
        world,
        (1, 0, 0),
        (0, 0, 1),
        environment=True,
        lunar_flux=lunar_flux,
    )
    air.release()
    sky.release()
    if lunar is not None:
        lunar.release()
    width, height = target.size
    values = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4").reshape(
        height, width, 3
    )
    upper_mean = (values[height // 2 :] @ LUMA).mean(axis=1)
    weights = np.cos(np.pi * (np.arange(height // 2) + 0.5) / height)
    return float(np.average(upper_mean, weights=weights))


def main():
    rows = csv.writer(sys.stdout)
    rows.writerow(
        (
            "local_clock",
            "sun_elevation_deg",
            "moon_elevation_deg",
            "lunar_irradiance",
            "solar_sky_mean_luma",
            "lunar_sky_mean_luma",
        )
    )
    with gl_context() as ctx:
        target = ctx.simple_framebuffer((192, 96), components=4, dtype="f4")
        for hour in range(24):
            timestamp = LOCAL_START + timedelta(hours=hour)
            body = celestial_bodies(*POSITION, timestamp)
            flux = lunar_irradiance(body)
            before = mean_sky(ctx, target, body, 0.0)
            after = mean_sky(ctx, target, body, flux)
            rows.writerow(
                (
                    timestamp.isoformat(),
                    degrees(asin(body.sun.direction[2])),
                    degrees(asin(body.moon.direction[2])),
                    flux,
                    before,
                    after - before,
                )
            )
        target.release()


if __name__ == "__main__":
    main()
