"""Rasterize the camera star layer without transferring a full image."""

from contextlib import ExitStack
from pathlib import Path

import moderngl
import numpy as np

from outshine.rendering.stars import SIZE, _kernel, star_samples
from outshine.world.stars import hipparcos_catalog, stellar_directions

SHADERS = Path(__file__).with_name("shaders")


class StarLayer(ExitStack):
    """One observer and epoch, with a changing view and optical path."""

    def __init__(self, ctx, celestial):
        super().__init__()
        self.ctx = ctx
        self.directions = stellar_directions(celestial.astrom, hipparcos_catalog())
        self.target = None

    def _prepare(self):
        def own(resource):
            self.callback(resource.release)
            return resource

        self.program = own(self.ctx.program(
            vertex_shader=(SHADERS / "stars.vert").read_text(),
            fragment_shader=(SHADERS / "stars.frag").read_text(),
        ))
        self.samples = own(self.ctx.buffer(reserve=len(self.directions) * 17 * 4))
        self.quad = own(self.ctx.vertex_array(self.program, [
            (self.samples, "2f 3f 3f 3f 3f 3f /i", "origin", "flux", "leftX", "rightX", "lowY", "highY"),
        ]))
        image = own(self.ctx.texture(SIZE, 3, dtype="f4"))
        image.repeat_x = image.repeat_y = False
        self.target = own(self.ctx.framebuffer([image]))
        self.program["extent"].value = SIZE

    def project(self, world, environment):
        samples = star_samples(world, environment, self.directions)
        if samples is None:
            return None
        if self.target is None:
            self._prepare()
        points, flux = samples
        x, y, wx, wy = _kernel(points)
        wx /= wx.sum(axis=1, keepdims=True)
        wy /= wy.sum(axis=1, keepdims=True)
        data = np.column_stack((x[:, 0], y[:, 0], flux, wx, wy))
        self.samples.write(data.astype("f4", order="C"))
        self.program["focal"].value = world.focal
        self.target.use()
        self.target.clear()
        self.ctx.blend_func = (moderngl.ONE, moderngl.ONE)
        self.ctx.enable(moderngl.BLEND)
        try:
            self.quad.render(moderngl.TRIANGLE_STRIP, vertices=4, instances=len(points))
        finally:
            self.ctx.disable(moderngl.BLEND)
        return self.target.color_attachments[0]
