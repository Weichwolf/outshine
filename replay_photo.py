"""Replay the geodetic camera fitted to the dated Belfort Orion mosaic."""

import argparse
import json
from pathlib import Path

from outshine.rendering.glsl import export_sky
from outshine.rendering.image import blender_run, gl_context
from outshine.world.scene import ReferenceScene
from replay import BLENDER
from sky_capture import render_glsl

from lib.tests.fixtures.vienna.catalog import load_catalog

FIXTURE = Path("lib/tests/fixtures/weather/orion-belfort-2013.json")


def camera_case(pins):
    record = json.loads(FIXTURE.read_text())
    view = record["camera"] | {
        "id": "belfort-orion",
        "utc": record["photo"]["utc"],
        "weather": "clear",
    }
    config = load_catalog()
    config.pop("source_pins")
    config.update(utc=view["utc"], vertical_fov_deg=view["vertical_fov_deg"])
    if not pins.is_file():
        sources = ReferenceScene(view, config).source_receipts
        pins.write_text(
            json.dumps({item["url"]: item["sha256"] for item in sources}, indent=2)
            + "\n"
        )
    config["source_pins"] = json.loads(pins.read_text())
    return view, config


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pins", type=Path, required=True)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--blender", type=Path, default=BLENDER)
    cli.add_argument("--skip-existing", action="store_true")
    args = cli.parse_args()
    view, config = camera_case(args.pins)
    if args.output is None:
        return
    sky_dir = args.output.resolve() / "sky"
    archive = sky_dir / f"{view['id']}-sky.npz"
    if not args.skip_existing or not archive.is_file():
        with gl_context() as ctx:
            export_sky(ctx, view, config, sky_dir)
    image = args.output / "glsl" / f"{view['id']}.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    render_glsl(view, archive, image)
    sky_script = str(Path(__file__).with_name("sky_capture.py").resolve())
    blender_run(
        f"import runpy; runpy.run_path({sky_script!r})['render_request']()",
        [view, str(archive), str((args.output / "blender" / image.name).resolve())],
        args.blender.resolve(),
    )


if __name__ == "__main__":
    main()
