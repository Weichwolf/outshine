"""Sample crown horizons on compute devices and fragment-only OpenGL contexts."""

from contextlib import ExitStack
from pathlib import Path

import numpy as np

from outshine.materials.canopy_material import (
    CANOPY_RAY_STEPS,
    ROOTED_SHADOW_SUBDIVISIONS,
)
from outshine.rendering.screen import SCREEN


def sky_rays(directions=None):
    if directions is None:
        angles = np.arange(8) * (np.pi / 4)
        directions = np.column_stack((np.cos(angles), np.sin(angles)))
    # std430 RaySample. Round each interpolation weight separately, as in
    # the two float32 passes of rooted_crown_horizon.
    rays = np.empty((len(directions), len(CANOPY_RAY_STEPS)), dtype=[
        ("weights", "f4", 4), ("offset", "i4", 2), ("inverse_step", "f8"),
    ])
    for i, direction in enumerate(directions):
        direction = np.asarray(direction) * ROOTED_SHADOW_SUBDIVISIONS
        for j, step in enumerate(CANOPY_RAY_STEPS):
            position = step * direction
            offset = np.floor(position).astype(int)
            x, y = position - offset
            rays[i, j] = (1 - x, x, 1 - y, y), offset, 1.0 / step
    return rays


class CrownSkyRaster:
    """Evaluate the eight diffuse rays together. Single sun rays stay on the CPU."""

    revision = "crown-sky-raster-v1"

    def __init__(self, ctx, resources):
        self.ctx = ctx
        self.resources = resources
        self.program = None

    def _prepare(self):
        source = Path(__file__).with_name("shaders").joinpath("crown_sky.frag").read_text()
        source = source.replace("STEPS", str(len(CANOPY_RAY_STEPS)))
        self.program = self.ctx.program(vertex_shader=SCREEN, fragment_shader=source)
        self.resources.callback(self.program.release)
        self.triangle = self.ctx.vertex_array(self.program, [])
        self.resources.callback(self.triangle.release)
        rays = sky_rays()
        self.program["weights"].write(rays["weights"].copy())
        self.program["offset"].write(rays["offset"].copy())

    def __call__(self, height, pad, pitch, direction=None, *, receivers=None):
        if direction is not None or receivers is not None:
            return None
        rows, cols = (n - 2 * pad for n in height.shape)
        if (
            min(rows, cols) <= 0 or rows * cols < 4096 or height.dtype != np.float32
            or pad <= CANOPY_RAY_STEPS[-1] * ROOTED_SHADOW_SUBDIVISIONS
            or max(height.shape) > self.ctx.info["GL_MAX_TEXTURE_SIZE"]
        ):
            return None
        if self.program is None:
            self._prepare()
        self.program["pad"].value = pad
        self.program["scale"].write(np.float32(1 / (pitch * np.asarray(CANOPY_RAY_STEPS))))
        with ExitStack() as batch:
            grid = self.ctx.texture(height.shape[::-1], 1, np.ascontiguousarray(height), dtype="f4")
            batch.callback(grid.release)
            field = self.ctx.texture((cols, rows), 1, dtype="f4")
            batch.callback(field.release)
            frame = self.ctx.framebuffer([field])
            batch.callback(frame.release)
            scope = self.ctx.scope(framebuffer=frame, enable_only=0)
            batch.callback(scope.release)
            with scope:
                grid.use(0)
                self.triangle.render(vertices=3)
                return np.frombuffer(field.read(), dtype=np.float32).reshape(rows, cols)
