"""Single-image entry for the Outshine Python reference."""

import argparse
import json
from datetime import datetime
from pathlib import Path

from .rendering.image import Camera, render_png


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latitude", type=float, required=True)
    parser.add_argument("--longitude", type=float, required=True)
    parser.add_argument(
        "--heading", type=float, required=True, help="degrees clockwise from north"
    )
    parser.add_argument(
        "--offset",
        nargs=2,
        type=float,
        metavar=("EAST_M", "NORTH_M"),
        default=(0.0, 0.0),
        help="move the camera in metres from the latitude and longitude origin",
    )
    parser.add_argument("--pitch", type=float, default=0)
    parser.add_argument(
        "--exposure", type=float, default=0, help="camera exposure in stops"
    )
    parser.add_argument(
        "--height", type=float, default=1.7, help="metres above the surface"
    )
    parser.add_argument(
        "--absolute-height",
        action="store_true",
        help="interpret height above sea level",
    )
    parser.add_argument(
        "--fov", type=float, default=54, help="vertical field of view in degrees"
    )
    parser.add_argument(
        "--time", type=datetime.fromisoformat, help="ISO 8601 with timezone"
    )
    parser.add_argument(
        "--weather",
        choices=("clear", "haze", "broken-cloud", "overcast"),
        default="clear",
    )
    parser.add_argument(
        "--surface-weather",
        nargs=3,
        type=float,
        metavar=("ELEVATION_M", "TEMPERATURE_C", "DEW_POINT_C"),
        help="station sample for the cloud base",
    )
    parser.add_argument(
        "--weather-series", type=Path, help="time series of numerical weather samples"
    )
    parser.add_argument(
        "--spotlights", type=Path, help="JSON array of numerical geodetic spotlights"
    )
    parser.add_argument("--backend", choices=("blender", "glsl"), default="blender")
    parser.add_argument(
        "--sky-brightness",
        type=float,
        metavar="MAG_ARCSEC2",
        help="V-band sky brightness floor in magnitudes per square arcsecond",
    )
    parser.add_argument("--engine", choices=("eevee", "cycles"), default="eevee")
    parser.add_argument("--cycles-device", choices=("gpu", "cpu"), default="gpu")
    parser.add_argument(
        "--airglow-scale", type=float, default=1.0, help="scale natural nightglow"
    )
    parser.add_argument(
        "--geomagnetic",
        nargs=3,
        type=float,
        metavar=("KP", "DST_NT", "AE_NT"),
        help="observed geomagnetic indices for the scenario time",
    )
    parser.add_argument("--blender", type=Path, help="Blender executable")
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument(
        "--snapshot", default="latest", help="OpenFreeMap snapshot or 'latest'"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        weather_series = None
        spotlights = ()
        if args.spotlights is not None:
            from .rendering.spotlights import Spotlight

            try:
                spotlights = tuple(
                    Spotlight(**light)
                    for light in json.loads(args.spotlights.read_text())
                )
            except TypeError as error:
                parser.error(f"--spotlights: {error}")
        if args.weather_series is not None:
            from .weather.series import WeatherSeries

            try:
                weather_series = WeatherSeries(
                    **json.loads(args.weather_series.read_text())
                )
            except TypeError as error:
                parser.error(f"--weather-series: {error}")
        surface_weather = (
            dict(
                zip(
                    ("elevation_m", "temperature_c", "dew_point_c"),
                    args.surface_weather,
                    strict=True,
                )
            )
            if args.surface_weather is not None
            else None
        )
        camera = Camera(
            args.latitude,
            args.longitude,
            args.heading,
            args.pitch,
            args.height,
            args.fov,
            above_ground=not args.absolute_height,
            exposure_ev=args.exposure,
            offset_east_north_m=tuple(args.offset),
        )
        render_png(
            camera,
            args.output,
            backend=args.backend,
            time=args.time,
            weather=args.weather,
            surface_weather=surface_weather,
            weather_series=weather_series,
            spotlights=spotlights,
            sky_brightness_mag_arcsec2=args.sky_brightness,
            airglow_scale=args.airglow_scale,
            geomagnetic_activity=(
                dict(zip(("kp", "dst_nt", "ae_nt"), args.geomagnetic, strict=True))
                if args.geomagnetic is not None
                else None
            ),
            cache=args.cache,
            snapshot=args.snapshot,
            engine=args.engine,
            cycles_device=args.cycles_device,
            blender=args.blender,
        )
    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
