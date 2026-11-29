"""Sample the diffuse solar atmosphere across the horizon and deep night."""

import argparse
import json
from math import cos, radians, sin
from types import SimpleNamespace

import numpy as np
from outshine.rendering.glsl import atmosphere
from outshine.rendering.image import gl_context
from outshine.weather.cloud_profile import cloud_profile

LUMA = (0.2126, 0.7152, 0.0722)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--altitudes", type=float, nargs="+", default=(5.338, 3939.0))
    args = cli.parse_args()
    result = []
    with gl_context() as ctx:
        target = ctx.simple_framebuffer((768, 512), components=4, dtype="f4")
        for height in args.altitudes:
            for weather in ("clear", "overcast"):
                clouds = cloud_profile(weather, 0, 0, (0, 0), 0, 2083)
                for degrees in (-74, -30, -21, -18, -15, -12, -9, -6, -3, 0, 3, 15, 45):
                    elevation = radians(degrees)
                    sun = (cos(elevation), 0.0, sin(elevation))
                    world = SimpleNamespace(
                        exposure_ev=0.0,
                        submerged=None,
                        aerosol_extinction=0.0,
                        eye=(0.0, 0.0, height),
                        source=SimpleNamespace(datum=0.0),
                        sun=sun,
                        look=(1.0, 0.0, 0.0),
                        clouds=clouds,
                        celestial=SimpleNamespace(
                            sun=SimpleNamespace(angular_radius_rad=0.0046542),
                            moon=SimpleNamespace(direction=(0.0, 0.0, -1.0)),
                            solar_irradiance_scale=1.0,
                        ),
                    )
                    air, sky, *_ = atmosphere(
                        ctx,
                        target,
                        world,
                        (0, 1, 0),
                        (0, 0, 1),
                        environment=True,
                    )
                    air.release()
                    sky.release()
                    width, span = target.size
                    images = np.frombuffer(
                        target.read(components=3, dtype="f4"), dtype="f4"
                    ).reshape(span, width, 3)
                    luminance = images @ LUMA
                    latitude = (np.arange(span) + 0.5) * np.pi / span - np.pi / 2
                    result.append(
                        {
                            "eye_m": height,
                            "weather": weather,
                            "solar_elevation_deg": degrees,
                            "lower_peak": float(luminance[: span // 2].max()),
                            "upper_mean": float(
                                np.average(
                                    luminance[span // 2 :].mean(axis=1),
                                    weights=np.cos(latitude[span // 2 :]),
                                )
                            ),
                            "upper_peak": float(luminance[span // 2 :].max()),
                        }
                    )
        target.release()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
