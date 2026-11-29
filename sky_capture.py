"""Use the reference cameras and sky shaders for the above-horizon photograph."""

import json
import sys
from datetime import datetime
from math import radians, tan
from pathlib import Path
from types import SimpleNamespace

from outshine.rendering.blender_camera import configure_camera
from outshine.rendering.blender_light import add_camera_sky_image, configure_daylight
from outshine.rendering.blender_render import configure_gpu, render_png
from outshine.rendering.lunar import lunar_irradiance
from outshine.rendering.sky_environment import load_environment
from outshine.rendering.stars import visible_stars
from outshine.world.celestial import celestial_bodies
from outshine.world.scene import direction


def sky_inputs(view, archive):
    eye_m = view["absolute_eye_m"]
    fov = view["vertical_fov_deg"]
    if view["pitch_deg"] - fov / 2 <= 0:
        raise ValueError("the camera must show sky throughout")
    bodies = celestial_bodies(
        view["latitude"], view["longitude"], eye_m, datetime.fromisoformat(view["utc"])
    )
    environment = load_environment(
        Path(archive),
        bodies.sun.direction,
        eye_m,
        moon=bodies.moon.direction,
        lunar_irradiance=lunar_irradiance(bodies),
    )
    view_ray = direction(view["heading_deg"], view["pitch_deg"])
    world = SimpleNamespace(
        celestial=bodies,
        sun=bodies.sun.direction,
        exposure_ev=view["exposure_ev"],
        submerged=None,
        look=view_ray,
        focal=360 / tan(radians(fov) / 2),
        eye=(0.0, 0.0, eye_m),
        source=SimpleNamespace(datum=0.0),
        aerosol_extinction=0.0,
        clouds=None,
    )
    return world, environment


def render_glsl(view, archive, output):
    from outshine.rendering.glsl import (
        atmosphere,
        projection,
        save_view,
        sky_radiance_texture,
    )
    from outshine.rendering.image import gl_context

    world, environment = sky_inputs(view, archive)
    _, right, up = projection(world)
    with gl_context() as ctx:
        target = ctx.simple_framebuffer((2560, 1440), components=4, dtype="f1")
        sky_map = sky_radiance_texture(ctx, environment.radiance)
        air, sky, *_ = atmosphere(
            ctx,
            target,
            world,
            right,
            up,
            archive=sky_map,
            stars=visible_stars(world, environment),
        )
        save_view(target, output, linear=False)
        for resource in (sky_map, target, air, sky):
            resource.release()


def render_request():
    import bpy
    from outshine.rendering.blender import configure_world_sky

    view, archive, destination = json.loads(Path(sys.argv[-1]).read_text())
    world, environment = sky_inputs(view, archive)
    bodies = world.celestial
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    device = configure_gpu(scene, "eevee")
    configure_daylight(scene)
    gain_ev = max(0.0, min(16.0, view["exposure_ev"]))
    gain = 2.0**gain_ev
    scene.view_settings.exposure += view["exposure_ev"] - gain_ev
    configure_world_sky(
        scene,
        bodies.sun.direction,
        environment.radiance * gain,
        irradiance_scale=bodies.solar_irradiance_scale * gain,
    )
    add_camera_sky_image(
        scene.world, visible_stars(world, environment), "Hipparcos", gain
    )
    scene.camera = configure_camera(
        {
            "eye": (0.0, 0.0, 0.0),
            "target": world.look,
            "projection": "perspective",
            "vertical_fov_deg": view["vertical_fov_deg"],
            "clip_near_m": 0.05,
            "clip_far_m": 240000,
        }
    )
    scene.eevee.taa_render_samples = 6
    scene.render.resolution_x, scene.render.resolution_y = 1280, 720
    scene.render.resolution_percentage = 100
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    elapsed = render_png(scene, output)
    print(json.dumps(device | {"scope": "sky", "seconds_to_png": elapsed}), flush=True)
