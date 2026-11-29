"""Render an overcast control with and without lunar sky scattering."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene
from replay_direct import BLENDER, MANIFEST, night_case


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--blender", type=Path, default=BLENDER)
    args = cli.parse_args()
    out = args.output.resolve()
    view, config = night_case(json.loads(MANIFEST.read_text()))
    sky_dir = out / "sky"
    for diffuse, case in (
        (True, "white-sands-overcast-lunar-sky"),
        (False, "white-sands-overcast-solar-only"),
    ):
        camera = view | {"id": case, "weather": "overcast"}
        with gl_context() as ctx:
            if diffuse:
                export_sky(ctx, camera, config, sky_dir)
            else:
                with patch(
                    "outshine.rendering.glsl.lunar_irradiance", return_value=0.0
                ):
                    export_sky(ctx, camera, config, sky_dir)
        sky = sky_dir / f"{case}-sky.npz"
        with np.load(sky, allow_pickle=False) as archive:
            fields = {key: archive[key] for key in archive.files}
        fields["cloud_moon"] = 0.0
        if not diffuse:
            fields.pop("lunar_irradiance")
        np.savez(sky, **fields)
        for renderer in ("glsl", "blender"):
            render_scene(
                camera,
                config,
                out / renderer / f"{case}.png",
                backend=renderer,
                blender=args.blender.resolve(),
                sky_dir=sky_dir,
            )


if __name__ == "__main__":
    main()
