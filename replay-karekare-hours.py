"""Hourly clear-sky replay of the Karekare development camera."""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from outshine_diurnal_sky import render_sky

from lib.tests.fixtures.vegetation.catalog import load_sites as vegetation_sites
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.fixtures.weather.catalog import load_sites, site_views


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backends", nargs="+", choices=("sky", "glsl", "blender"))
    parser.add_argument(
        "--hours", nargs="+", type=int, choices=range(24), default=range(24)
    )
    args = parser.parse_args()
    site = load_sites()["nz-karekare-waitakere-ironsand"]
    view, config = next(site_views(site, load_catalog(), vegetation_sites()))
    start = datetime(2025, 11, 28, tzinfo=timezone(timedelta(hours=13)))
    output = Path("build/shots/2374/karekare-24h")
    for hour in args.hours:
        clock = start + timedelta(hours=hour)
        view = view | {
            "id": f"karekare-{hour:02d}",
            "utc": clock.isoformat(),
            "weather": "clear",
            "vertical_fov_deg": config["vertical_fov_deg"],
            "absolute_eye_m": site["cases"][0]["camera_altitude_m"],
        }
        for backend in args.backends:
            render_sky(backend, view, config, output)


if __name__ == "__main__":
    main()
