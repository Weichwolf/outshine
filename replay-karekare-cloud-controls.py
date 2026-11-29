"""Replay the sunset with clear, broken and overcast cloud controls."""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from outshine_solar_cloud_sky import render_sky

from lib.tests.fixtures.vegetation.catalog import load_sites as vegetation_sites
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.fixtures.weather.catalog import load_sites, site_views


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backends", nargs="+", choices=("sky", "glsl", "blender"))
    args = parser.parse_args()
    site = load_sites()["nz-karekare-waitakere-ironsand"]
    view, config = next(site_views(site, load_catalog(), vegetation_sites()))
    start = datetime(2025, 11, 28, tzinfo=timezone(timedelta(hours=13)))
    output = Path("build/shots/2374/karekare-cloud-solar-disk")
    for weather in ("clear", "broken-cloud", "overcast"):
        hour = 20
        clock = start + timedelta(hours=hour)
        view = view | {
            "id": f"karekare-{weather}-{hour:02d}",
            "utc": clock.isoformat(),
            "weather": weather,
            "vertical_fov_deg": config["vertical_fov_deg"],
            "absolute_eye_m": site["cases"][0]["camera_altitude_m"],
        }
        for backend in args.backends:
            render_sky(backend, view, config, output)


if __name__ == "__main__":
    main()
