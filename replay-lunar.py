import json
import os
import sys
from pathlib import Path

from lib.tests.fixtures.vegetation.catalog import load_sites, site_views
from lib.tests.fixtures.vegetation.pin_sources import collect_pins
from lib.tests.fixtures.vienna.catalog import load_catalog
from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene

backend, framing = sys.argv[1:3]
site = load_sites()["nz-karekare-waitakere-ironsand"]
view, base = next((v, c) for v, c in site_views(site, load_catalog()) if v["id"] == "Karekare-Stand")
clock = "2025-11-28T10:00:00Z"
name = "Karekare-Lunar-Quarter"
if framing == "cloud":
    name += "-Overcast"
view = view | {
    "id": name,
    "utc": clock,
    "weather": "overcast" if framing == "cloud" else "clear",
    "heading_deg": 286.9309,
    "pitch_deg": 34.5627 if framing == "close" else 15.0,
}
config = base | {"utc": clock, "vertical_fov_deg": 1.18 if framing == "close" else 54.0}
build = Path("build/shots/2374/lunar")
sky = build / "sky"
pin_framing = "wide" if framing == "cloud" else framing
pin_path = build / f"pins-{pin_framing}.json"
build.mkdir(parents=True, exist_ok=True)
config.pop("source_pins")
if backend == "pins":
    pins = collect_pins(config, [view])
    for url, digest in pins.items():
        if url in base["source_pins"]:
            assert base["source_pins"][url] == digest, url
    pin_path.write_text(json.dumps(pins, indent=2, sort_keys=True) + "\n")
    raise SystemExit
config["source_pins"] = json.loads(pin_path.read_text())
if backend == "sky":
    with gl_context() as ctx:
        export_sky(ctx, view, config, sky)
else:
    blender = os.environ.get("OUTSHINE_BLENDER") if backend == "blender" else None
    render_scene(view, config, build / backend / framing / f"{name}.png", backend=backend, sky_dir=sky, blender=blender)
