import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene

from lib.tests.fixtures.vegetation.pin_sources import collect_pins

backend, case = sys.argv[1:3]
document = json.loads(Path("lib/tests/fixtures/weather/aurora-events.json").read_text())
site_id = case.split("-", 1)[0]
site = document["sites"][site_id]
root = Path("build/shots/2376")
root.mkdir(parents=True, exist_ok=True)
clock = site["utc"]
index = site["activity_hour"]
if case.endswith("-motion"):
    clock = (datetime.fromisoformat(clock) - timedelta(minutes=2)).isoformat()
if case.endswith(("-quiet", "-daylight")):
    control = case.split("-")[1]
    index = document["control_hours"][control]
    clock = (datetime.fromisoformat(index) + timedelta(minutes=16)).isoformat()
assert (
    datetime.fromisoformat(index)
    <= datetime.fromisoformat(clock)
    < datetime.fromisoformat(index) + timedelta(hours=1)
)
view = {
    "id": case,
    "utc": clock,
    "absolute_eye_m": site["height_m"],
    "weather": "overcast" if case.endswith("-cloud") else "clear",
    **{
        key: site[key]
        for key in (
            "latitude",
            "longitude",
            "heading_deg",
            "pitch_deg",
            "vertical_fov_deg",
        )
    },
}
config = {
    "utc": clock,
    "eye_height_m": 1.7,
    "vertical_fov_deg": site["vertical_fov_deg"],
    "seed": 2083,
    "source_snapshot": "20260927_080001_pt",
    "source_cache": "build/reference-sources",
    "geomagnetic_activity": document["indices"]["rows"][index],
}
if case != site_id and backend != "pins":
    from outshine_aurora_sky import render_aurora_sky

    render_aurora_sky(backend, view, config, root)
    raise SystemExit
pin_file = root / f"{site_id}-pins.json"
if backend == "pins":
    pin_file.write_text(
        json.dumps(collect_pins(config, [view]), indent=2, sort_keys=True) + "\n"
    )
else:
    config["source_pins"] = json.loads(pin_file.read_text())
    if backend == "sky":
        with gl_context() as ctx:
            export_sky(ctx, view, config, root / "sky")
    else:
        render_scene(
            view,
            config,
            root / backend / f"{case}.png",
            backend=backend,
            sky_dir=root / "sky",
            blender=os.environ.get("OUTSHINE_BLENDER"),
        )
