"""Sky-only diagnostic using the product sky projection and camera shaders."""

import json
import os
import sys
from datetime import datetime
from math import radians, tan
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering.aurora import visible_aurora
from outshine.rendering.glsl import (
    atmosphere,
    export_sky,
    projection,
    sky_radiance_texture,
)
from outshine.rendering.image import blender_run, gl_context
from outshine.rendering.lunar import visible_lunar_image
from outshine.rendering.sky_environment import environment_path, load_environment
from outshine.rendering.stars import visible_stars
from outshine.weather.cloud_profile import cloud_profile
from outshine.weather.geomagnetic import GeomagneticActivity
from outshine.world.celestial import celestial_bodies
from outshine.world.scene import direction


def blender_sky():
    import bpy
    from outshine.rendering.blender import configure_world_sky
    from outshine.rendering.blender_camera import configure_camera
    from outshine.rendering.blender_light import (
        add_camera_sky_image,
        configure_daylight,
    )
    from outshine.rendering.blender_render import configure_gpu
    from outshine.rendering.sky_environment import CameraSkyImage

    request = json.loads(Path(sys.argv[-1]).read_text())
    with np.load(request["images"], allow_pickle=False) as data:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        device = configure_gpu(scene, "eevee")
        configure_daylight(scene)
        configure_world_sky(scene, data["sun"], data["sky"], irradiance_scale=1.0)
        for name in ("stars", "moon", "aurora"):
            if name in data:
                add_camera_sky_image(
                    scene.world,
                    CameraSkyImage(data[name], *data[f"{name}-axes"]),
                    name,
                )
        scene.camera = configure_camera(
            {
                "eye": [0, 0, 0],
                "target": data["forward"],
                "projection": "perspective",
                "vertical_fov_deg": request["fov"],
                "clip_near_m": 0.05,
                "clip_far_m": 240000,
            }
        )
        scene.render.resolution_x, scene.render.resolution_y = 1280, 720
        scene.render.resolution_percentage = 100
        scene.eevee.taa_render_samples = 6
        scene.render.filepath = request["path"]
        bpy.ops.render.render(write_still=True)
        print("Aurora sky diagnostic", request["path"], device, flush=True)


def render_aurora_sky(mode, view, config, root):
    import moderngl
    from PIL import Image

    utc = datetime.fromisoformat(view["utc"])
    lat, lon, height = view["latitude"], view["longitude"], view["absolute_eye_m"]
    celestial = celestial_bodies(lat, lon, height, utc)
    clouds = cloud_profile(view["weather"], lon, lat, (0, 0), 0, config["seed"])
    world = SimpleNamespace(
        utc=utc,
        celestial=celestial,
        sun=celestial.sun.direction,
        clouds=clouds,
        eye=np.array([0.0, 0.0, height]),
        source=SimpleNamespace(datum=0, lat=lat, lon=lon),
        focal=360 / tan(radians(view["vertical_fov_deg"] / 2)),
        look=direction(view["heading_deg"], view["pitch_deg"]),
        exposure_ev=0.0,
        submerged=None,
        aerosol_extinction=0.0,
        weather=view["weather"],
        geomagnetic_activity=GeomagneticActivity(**config["geomagnetic_activity"]),
    )
    sky_dir = root / "sky-only"
    if mode == "sky":
        with (
            patch("outshine.rendering.glsl.ReferenceScene", return_value=world),
            gl_context() as ctx,
        ):
            export_sky(ctx, view, config, sky_dir)
        return
    env = load_environment(
        environment_path(sky_dir, view),
        world.sun,
        height,
        clouds=clouds,
        moon=celestial.moon.direction,
    )
    layers = {
        "stars": visible_stars(world, env),
        "moon": visible_lunar_image(world, config["source_cache"], env.cloud_moon),
        "aurora": visible_aurora(world, env),
    }
    if mode == "metrics":
        layer = layers["aurora"]
        print(
            json.dumps(
                {
                    "case": view["id"],
                    "aurora_peak": float(layer.radiance.max())
                    if layer is not None
                    else 0,
                    "aurora_integrated_rgb": layer.radiance.sum(
                        axis=(0, 1), dtype=np.float64
                    ).tolist()
                    if layer is not None
                    else [0, 0, 0],
                }
            )
        )
        return
    output = (root / mode / f"{view['id']}.png").resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if mode == "glsl":
        with gl_context() as ctx:
            target = ctx.simple_framebuffer((1280, 720), components=4, dtype="f1")
            ctx.disable(moderngl.DEPTH_TEST)
            _, right, up = projection(world)
            archive = sky_radiance_texture(ctx, env.radiance)
            atmosphere(
                ctx,
                target,
                world,
                right,
                up,
                archive=archive,
                lunar=layers["moon"],
                stars=layers["stars"],
                aurora=layers["aurora"],
            )
            Image.frombytes(
                "RGB", target.size, target.read(components=3, alignment=1)
            ).transpose(Image.Transpose.FLIP_TOP_BOTTOM).save(output)
    else:
        with TemporaryDirectory(prefix="outshine-aurora-sky-") as directory:
            path = Path(directory) / "layers.npz"
            layers_data = {"sky": env.radiance, "sun": world.sun, "forward": world.look}
            for name, layer in layers.items():
                if layer is not None:
                    layers_data[name] = layer.radiance
                    layers_data[f"{name}-axes"] = np.array(
                        [layer.direction, layer.right, layer.up]
                    )
            np.savez(path, **layers_data)
            expression = f"import runpy; runpy.run_path({str(Path(__file__).resolve())!r})['blender_sky']()"
            blender_run(
                expression,
                {
                    "images": str(path),
                    "path": str(output),
                    "fov": view["vertical_fov_deg"],
                },
                binary=os.environ.get("OUTSHINE_BLENDER"),
            )
    print(
        "Aurora sky diagnostic",
        output,
        "active emission",
        layers["aurora"] is not None,
        flush=True,
    )
