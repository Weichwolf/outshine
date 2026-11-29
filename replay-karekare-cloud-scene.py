"""Render the Karekare broken-cloud sunset through the full product scene."""

import os
import sys
from pathlib import Path

from outshine.rendering.image import render_scene

from lib.tests.fixtures.vegetation.catalog import load_sites as vegetation_sites
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.fixtures.weather.catalog import load_sites, site_views

site = load_sites()["nz-karekare-waitakere-ironsand"]
view, config = next(site_views(site, load_catalog(), vegetation_sites()))
view = view | {
    "id": "karekare-broken-cloud-20",
    "utc": "2025-11-28T20:00:00+13:00",
    "weather": "broken-cloud",
    "absolute_eye_m": site["cases"][0]["camera_altitude_m"],
}
config = config | {"utc": view["utc"]}
for backend in sys.argv[1:]:
    root = Path("build/shots/2374/karekare-cloud-solar-disk")
    output = root / "full-scene" / f"{backend}.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    render_scene(
        view,
        config,
        output,
        backend=backend,
        blender=os.environ.get("OUTSHINE_BLENDER"),
        sky_dir=root / "sky-only",
    )
