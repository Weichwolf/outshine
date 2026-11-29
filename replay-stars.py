import json
import os
import sys
from pathlib import Path

from lib.tests.fixtures.vegetation.catalog import load_sites, site_views
from lib.tests.fixtures.vegetation.pin_sources import collect_pins
from lib.tests.fixtures.vienna.catalog import load_catalog
from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene

mode, case = sys.argv[1:3]
root = Path("build/shots/2374/stars")
root.mkdir(parents=True, exist_ok=True)
southern = case.startswith("karekare")
site_id = "nz-karekare-waitakere-ironsand" if southern else "us-white-sands-dune-life"
site = load_sites()[site_id]
view_id = "Karekare-Stand" if southern else "WhiteSands-Stand"
view, base = next((v, c) for v, c in site_views(site, load_catalog()) if v["id"] == view_id)
if southern:
    hour = {"karekare-11": 11, "karekare-12": 12, "karekare-13": 13, "karekare-cloud": 12, "karekare-city": 12}[case]
    clock = f"2025-05-27T{hour:02}:00:00Z"
    heading, pitch, fov = 205.0, 32.0, 70.0
else:
    clock = "2025-12-20T06:00:00Z"
    heading, pitch, fov = 165.0, 33.0, 66.0
view |= {
    "id": case, "utc": clock, "weather": "overcast" if case == "karekare-cloud" else "clear",
    "heading_deg": heading, "pitch_deg": pitch,
}
config = base | {"utc": clock, "vertical_fov_deg": fov}
if case == "karekare-city":
    config["sky_brightness_mag_arcsec2"] = 18
where = "karekare" if southern else "white-sands"
pins_file = root / f"{where}-pins.json"
if mode == "pins":
    config.pop("source_pins")
    pins = collect_pins(config, [view])
    for uri, digest in pins.items():
        if uri in base["source_pins"]:
            assert base["source_pins"][uri] == digest, uri
    pins_file.write_text(json.dumps(pins, indent=2, sort_keys=True) + "\n")
else:
    config["source_pins"] = json.loads(pins_file.read_text())
    if mode == "sky":
        with gl_context() as ctx:
            export_sky(ctx, view, config, root / "sky")
    else:
        backend = "blender" if mode == "blender-auto" else mode
        render_scene(view, config, root / mode / f"{case}.png", backend=backend,
                     sky_dir=None if mode == "blender-auto" else root / "sky", blender=os.environ.get("OUTSHINE_BLENDER"))
