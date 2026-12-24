"""Omnidirectional, scene-linear radiance and reciprocal depth at one eye."""

from contextlib import ExitStack
from math import ceil
from pathlib import Path
from time import perf_counter

import moderngl
import numpy as np

from outshine.rendering.screen import SCREEN
from outshine.rendering.water_reflection import camera_axes
from outshine.world.view import direction

SHADERS = Path(__file__).with_name("shaders")
# Half extents 640/600 and 360/600 overlap at 90° azimuth and 45° elevation.
PANEL_FOCAL = 600
PANEL_LOOKS = tuple(
    direction(yaw, pitch) for pitch in (0, -45, 45) for yaw in range(0, 360, 90)
) + (direction(0, -90), direction(0, 90))


def ray_basis(look, focal):
    right, up = camera_axes(look)
    return np.array([right * (640 / focal), up * (360 / focal), look])


def _quad(ctx, resources, name):
    def own(obj):
        resources.callback(obj.release)
        return obj

    source = (SHADERS / name).read_text().replace("PANEL_COUNT", str(len(PANEL_LOOKS)))
    program = own(ctx.program(vertex_shader=SCREEN, fragment_shader=source))
    return program, own(ctx.vertex_array(program, []))


def panorama_available(ctx, target, world):
    # The centre of a panel must resolve at least one texel per output pixel.
    return (
        world.focal <= PANEL_FOCAL * target.height / 720
        and world.submerged is None
        and (world.weather_state is None or world.weather_state.snowfall_cm_h <= 0)
        and ctx.info["GL_MAX_TEXTURE_SIZE"] >= 4 * max(target.size)
    )


class StationPanorama:
    """Capture overlapping perspective panels through the full geometry path."""

    def __init__(self, ctx, target, resources):
        self.ctx = ctx
        self.target = target
        w, h = target.size
        columns = 7 if 7 * w <= ctx.info["GL_MAX_TEXTURE_SIZE"] else 4
        self.grid = columns, ceil(len(PANEL_LOOKS) / columns)
        self.atlas = ctx.texture((columns * w, self.grid[1] * h), 4, dtype="f2")
        resources.callback(self.atlas.release)
        self.atlas.repeat_x = self.atlas.repeat_y = False
        self.program, self.quad = _quad(ctx, resources, "panorama.frag")
        self.program["grid"].value = self.grid
        self.bases = np.array([ray_basis(look, PANEL_FOCAL) for look in PANEL_LOOKS])
        self.program["lookup"].write(np.linalg.inv(self.bases).astype("f4"))
        self.bytes = self.atlas.width * self.atlas.height * 8

    def capture(self, world, draw):
        start = perf_counter()
        focal, look = world.focal, world.look
        try:
            world.focal = PANEL_FOCAL
            with ExitStack() as resources:
                writer, quad = _quad(self.ctx, resources, "panorama_store.frag")
                writer["depth"].value = 1
                atlas = self.ctx.framebuffer([self.atlas])
                resources.callback(atlas.release)
                w, h = self.target.size
                for index, axis in enumerate(PANEL_LOOKS):
                    draw(axis)
                    row, col = divmod(index, self.grid[0])
                    atlas.use()
                    self.ctx.viewport = (col * w, row * h, w, h)
                    self.ctx.disable(moderngl.DEPTH_TEST)
                    self.target.color_attachments[0].use(0)
                    self.target.depth_attachment.use(1)
                    quad.render(vertices=3)
                    self.target.use()
                self.ctx.finish()
        finally:
            world.focal, world.look = focal, look
        self.capture_s = perf_counter() - start

    def project(self, look, focal):
        self.target.use()
        self.ctx.disable(moderngl.DEPTH_TEST)
        self.atlas.use(0)
        self.program["camera"].write(ray_basis(look, focal).astype("f4"))
        self.quad.render(vertices=3)
