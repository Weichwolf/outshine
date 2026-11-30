"""Replay four airless Karekare sunset directions in both camera sky paths."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from outshine.rendering.solar import solar_disk_transport
from outshine.world.celestial import celestial_bodies
from PIL import Image, ImageDraw

OBSERVER = (-36.98708477, 174.47616479, 5.338)
SIZE = 256
CASES = (-0.30, -0.10, 0.10, 0.30)


def find_solar_elevation(relative):
    low = datetime(2025, 11, 28, 7, tzinfo=UTC)
    high = low + timedelta(hours=3)
    for _ in range(32):
        time = low + (high - low) / 2
        bodies = celestial_bodies(*OBSERVER, time)
        disk = solar_disk_transport(
            bodies.sun.direction, bodies.sun.angular_radius_rad, OBSERVER[2], 0.0
        )
        altitude = np.rad2deg(
            np.arcsin(bodies.sun.direction[2]) - np.arcsin(disk.horizon)
        )
        if altitude > relative:
            low = time
        else:
            high = time
    return time, bodies, disk


def render_glsl(bodies, transport, reach):
    from outshine.rendering.glsl import atmosphere, sky_radiance_texture
    from outshine.rendering.image import gl_context

    sun = bodies.sun.direction
    right = np.cross(sun, (0, 0, 1))
    right /= np.linalg.norm(right)
    up = np.cross(right, sun)
    with gl_context() as ctx:
        target = ctx.simple_framebuffer((SIZE, SIZE), components=4, dtype="f4")
        black = sky_radiance_texture(ctx, np.zeros((2, 4, 3), dtype="f4"))
        world = SimpleNamespace(
            solar_disk=transport,
            celestial=bodies,
            eye=(0, 0, OBSERVER[2]),
            source=SimpleNamespace(datum=0.0),
            exposure_ev=0.0,
            submerged=None,
            aerosol_extinction=0.0,
            sun=sun,
            look=sun,
            clouds=None,
        )
        air, sky, *_ = atmosphere(
            ctx, target, world, reach * right, reach * up, linear=True, archive=black
        )
        data = target.read(components=3, dtype="f4")
        for resource in (target, black, air, sky):
            resource.release()
    return np.frombuffer(data, dtype="f4").reshape((SIZE, SIZE, 3))


def render_blender(bodies, transport, reach, exr):
    import bpy
    from mathutils import Vector
    from outshine.rendering.blender_light import add_solar_disk

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = scene.render.resolution_y = SIZE
    camera = bpy.data.cameras.new("Solar diagnostic")
    camera.sensor_fit = "VERTICAL"
    camera.angle = 2 * np.arctan(reach)
    obj = bpy.data.objects.new("Solar diagnostic", camera)
    obj.rotation_euler = (
        Vector(bodies.sun.direction).to_track_quat("-Z", "Y").to_euler()
    )
    scene.collection.objects.link(obj)
    scene.camera = obj
    scene.world = bpy.data.worlds.new("Black sky")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0
    if transport.profile is not None:
        add_solar_disk(
            scene.world, bodies.sun, transport, bodies.solar_irradiance_scale, 1.0
        )
    settings = scene.render.image_settings
    settings.file_format = "OPEN_EXR"
    settings.color_depth = "32"
    scene.render.filepath = str(exr)
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(str(exr), check_existing=False)
    assert image.size[:] == (SIZE, SIZE), image.size[:]
    pixels = np.empty(SIZE * SIZE * 4, dtype="f4")
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    return pixels.reshape(SIZE, SIZE, 4)[..., :3].copy()


def main():
    backend, out = sys.argv[-2:]
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sheet = Image.new("RGB", (SIZE * len(CASES), SIZE + 26))
    labels = ImageDraw.Draw(sheet)
    results = []
    for index, relative in enumerate(CASES):
        time, bodies, transport = find_solar_elevation(relative)
        reach = np.tan(1.2 * bodies.sun.angular_radius_rad)
        if backend == "glsl":
            pixels = render_glsl(bodies, transport, reach)
        else:
            pixels = render_blender(
                bodies, transport, reach, out / f"{backend}-{index}.exr"
            )
        np.save(out / f"{backend}-{index}.npy", pixels)
        # Fixed gain on every frame to retain the low-Sun colour.
        display = (255 * (1 - np.exp(-pixels[::-1] / 6000))).clip(0, 255).astype("u1")
        sheet.paste(Image.fromarray(display), (index * SIZE, 26))
        labels.text((index * SIZE + 8, 6), f"{relative:+.2f}° · {time:%H:%M:%S} UTC")
        results.append(
            {
                "relative_elevation_deg": relative,
                "utc": time.isoformat(),
                "solar_diameter_deg": 2 * np.rad2deg(bodies.sun.angular_radius_rad),
                "beam_transmission": transport.transmission,
                "nonzero_pixels": int((pixels[..., 0] > 1).sum()),
                "peak_rgb": pixels.reshape(-1, 3).max(axis=0).tolist(),
            }
        )
    sheet.save(out / f"{backend}.png")
    (out / f"{backend}.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
