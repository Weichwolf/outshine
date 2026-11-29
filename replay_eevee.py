"""Replay the EEVEE diffuse cases using the generated skies and one legacy control."""

import argparse
import json
from pathlib import Path

from outshine.rendering.image import render_scene
from replay_direct import BLENDER, MANIFEST, capture_case, night_case


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("current", type=Path)
    cli.add_argument("previous", type=Path)
    cli.add_argument("--blender", type=Path, default=BLENDER)
    cli.add_argument("--pins", type=Path, required=True)
    args = cli.parse_args()
    document = json.loads(MANIFEST.read_text())
    view, config = night_case(document)
    photo, photo_config = capture_case(document, args.pins)
    cases = (
        (args.current, view | {"id": "white-sands-moon-beam-zero"}, config),
        (args.previous, view | {"id": "white-sands-moon-beam-zero"}, config),
        (
            args.current,
            view | {"id": "white-sands-overcast-lunar-sky", "weather": "overcast"},
            config,
        ),
        (
            args.current,
            view | {"id": "white-sands-overcast-solar-only", "weather": "overcast"},
            config,
        ),
        (args.current, view, config),
        (args.current, photo, photo_config),
    )
    for directory, camera, settings in cases:
        render_scene(
            camera,
            settings,
            directory / "blender" / (camera["id"] + ".png"),
            backend="blender",
            blender=args.blender.resolve(),
            sky_dir=directory / "sky",
        )


if __name__ == "__main__":
    main()
