"""Directional images for repeated, small plants in the resident foreground."""

from contextlib import ExitStack
from dataclasses import dataclass

import moderngl as gl
import numpy as np

from .panorama import SHADERS

# Include both poles for views up a bank or down from a bridge.
AZIMUTHS = 16
GRID = AZIMUTHS, AZIMUTHS // 2 + 1
TILE = 32


@dataclass(frozen=True, slots=True)
class ShootLevels:
    vertices: np.ndarray
    faces: np.ndarray
    detail_range: float
    image_range: float
    sphere: tuple

    @classmethod
    def from_template(cls, vertices, small, pixels_per_metre):
        centre = (vertices.min(axis=0) + vertices.max(axis=0)) * .5
        # Leave one texel around the whole shoot at every angle.
        radius = np.linalg.norm(vertices - centre, axis=1).max() * TILE / (TILE - 2)
        detail = small.detail_m * pixels_per_metre
        # Use the folded template between a two-pixel feature and a
        # subpixel feature. The complete shoot must also fit its image.
        image = max(detail, pixels_per_metre * 2 * radius / TILE)
        return cls(small.vertices, small.faces, .5 * detail, image, (*centre, radius))


@dataclass(slots=True)
class ShootImage:
    vao: object
    texture: object
    sphere: tuple


class ShootImpostors:
    """Capture each plant template once. Each image stores normal, depth and coverage."""

    def __init__(self, ctx, resources, shader):
        self.ctx = ctx
        self.resources = resources
        self.size = tuple(n * TILE for n in GRID)
        self.bytes = 0

        def program(name):
            p = ctx.program(
                vertex_shader=shader(SHADERS / f"{name}.vert"),
                fragment_shader=shader(SHADERS / f"{name}.frag"),
            )
            p["grid"].value = GRID
            return self._own(p)

        self.writer = program("shoot_capture")
        self.program = program("shoot_impostor")
        self.program["stamp"].value = 0

    def _own(self, resource):
        self.resources.callback(resource.release)
        return resource

    def capture(self, batch, sphere):
        ctx = self.ctx
        texture = self._own(ctx.texture(self.size, 4))
        texture.filter = gl.NEAREST, gl.NEAREST
        self.bytes += self.size[0] * self.size[1] * 4
        with ExitStack() as capture:
            depth = ctx.depth_renderbuffer(self.size)
            capture.callback(depth.release)
            target = ctx.framebuffer([texture], depth)
            capture.callback(target.release)
            mesh = ctx.vertex_array(self.writer, [(batch.points, "3f", "position")], batch.indices)
            capture.callback(mesh.release)
            target.use()
            target.clear(depth=1.)
            ctx.enable(gl.DEPTH_TEST)
            self.writer["sphere"].value = sphere
            mesh.render(instances=GRID[0] * GRID[1])
        return ShootImage(self._own(ctx.vertex_array(self.program, [])), texture, sphere)

    def bind(self, image):
        self.program["sphere"].value = image.sphere
        image.texture.use(0)
