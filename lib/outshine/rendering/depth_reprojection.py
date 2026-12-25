"""Reproject distant HDR samples behind the moving foreground."""

from contextlib import ExitStack
from math import gcd

import moderngl as gl
import numpy as np

from outshine.rendering.panorama import PANEL_FOCAL, SHADERS, ray_basis
from outshine.rendering.screen import SCREEN
from outshine.world.view import DEFAULT_CLIP_NEAR_M


def _nearest(station, side, coverage):
    """Read one depth bound per tile. The sky coverage stays on the GPU."""
    ctx = station.ctx
    field = station.atlas
    size = field.width // side, field.height // side
    with ExitStack() as stack:
        fragment = (SHADERS / "depth_tiles.frag").read_text()
        program = ctx.program(vertex_shader=SCREEN, fragment_shader=fragment)
        stack.callback(program.release)
        quad = ctx.vertex_array(program, [])
        stack.callback(quad.release)
        texture = ctx.texture(size, 1, dtype="f4")
        stack.callback(texture.release)
        frame = ctx.framebuffer([texture, coverage])
        stack.callback(frame.release)
        frame.use()
        ctx.disable(gl.DEPTH_TEST)
        field.use(0)
        program["side"].value = side
        quad.render(vertices=3)
        data = np.frombuffer(texture.read(), "f4")
        station.target.use()
    columns, rows = station.grid
    panels = data.reshape(rows, size[1] // rows, columns, size[0] // columns)
    return panels.transpose(0, 2, 1, 3).reshape(columns * rows, -1)[:len(station.bases)].ravel()


def _covered(bases, panels, rays, extent):
    """Drop a tile only when one better-oriented panel covers all four corners."""
    lookup = np.linalg.inv(bases)
    covered = np.ones((len(panels), len(bases)), dtype=bool)
    right = bases[panels, 0] * extent[0]
    up = bases[panels, 1] * extent[1]
    for corner in (rays - right - up, rays + right - up, rays - right + up, rays + right + up):
        x, y, z = (corner @ lookup[:, :, axis].T for axis in range(3))
        covered &= (z > 1.) & (z > np.maximum(abs(x), abs(y)))
    return covered.any(axis=1)


class DepthTiles:
    """Conservative frustum tests over rectangular ray bundles and their depth ranges."""

    def __init__(self, station, resources):
        w, h = station.target.size
        self.side = side = gcd(w, h, 60)
        self.bases = station.bases
        self.extent = np.array([side / w, side / h])
        self.guard = 1. + 8. / min(w, h)
        panel, y, x = np.indices((len(self.bases), h // side, w // side)).reshape(3, -1)
        pixel = np.column_stack((x, y)) * side
        ndc = (pixel + .5 * side) * (2 / np.array([w, h])) - 1
        centres = np.column_stack((ndc, np.ones(len(x))))
        rays = np.einsum("ij,ijk->ik", centres, self.bases[panel])
        valid = ~_covered(self.bases, panel, rays, self.extent)
        size = station.atlas.width // side, station.atlas.height // side
        self.coverage = station.ctx.texture(size, 1)
        resources.callback(self.coverage.release)
        nearest = _nearest(station, side, self.coverage)
        # Clear sky has no parallax. It is read by direction during the resolve.
        valid &= nearest > 0.
        self.tiles = np.ascontiguousarray(np.column_stack((pixel, panel))[valid], "i4")
        self.rays = np.ascontiguousarray(rays[valid], "f4")
        self.nearest = nearest[valid]

    def visible(self, camera, delta):
        # A ray bundle p spans the interval p - delta * [0, nearest].
        # Keep a guard for the filter footprint at the viewport edge.
        x, y, forward = camera
        planes = self.guard * forward + np.array([x, y, -x, -y])
        radius = (abs(self.bases[:, :2] @ planes.T) * self.extent[None, :, None]).sum(axis=1)
        maximum = self.rays @ planes.T + radius[self.tiles[:, 2]]
        maximum += self.nearest[:, None] * np.maximum(0, -delta @ planes.T)
        return self.tiles[(maximum >= 0).all(axis=1)]


class DepthReprojection:
    """Project depth patches, accumulate radiance and reconstruct gaps."""

    def __init__(self, station, resources, shader, near_clip=DEFAULT_CLIP_NEAR_M, *, target=None, sky=None):
        self.station = station
        self.sky = sky
        self.ctx = ctx = station.ctx
        self.target = station.target if target is None else target
        self.selection = tiles = DepthTiles(station, resources)
        # A backdrop patch shares one parallax estimate across 2 x 2 samples.
        self.stride = 2 if tiles.side % 2 == 0 else 1
        size = self.target.size

        def own(obj):
            resources.callback(obj.release)
            return obj

        def source(name):
            text = shader(SHADERS / name)
            return text.replace("PANEL_COUNT", str(len(station.bases))).replace("PATCH_SIDE", str(self.stride))

        self.buffer = own(ctx.buffer(reserve=max(3 * tiles.tiles.itemsize, tiles.tiles.nbytes), dynamic=True))
        program = self.gather_program = own(ctx.program(
            vertex_shader=source("depth_sample.vert"), fragment_shader=source("depth_sample.frag"),
        ))
        program["panel"].write(tiles.bases.astype("f4"))
        program["grid"].value = station.grid
        program["side"].value = tiles.side
        program["nearClip"].value = near_clip
        program["outputScale"].value = self.target.width / station.target.width
        self.gather_draw = own(ctx.vertex_array(program, [(self.buffer, "3i /i", "tile")]))
        self.samples = own(ctx.texture(size, 4, dtype="f2"))
        self.samples.repeat_x = self.samples.repeat_y = False
        self.inverse_depth_sum = own(ctx.texture(size, 1, dtype="f2"))
        self.gather = own(ctx.framebuffer([self.samples, self.inverse_depth_sum]))
        self.level = min(size).bit_length() - 1
        resolve = own(ctx.program(vertex_shader=SCREEN, fragment_shader=source("depth_resolve.frag")))
        resolve["lookup"].write(np.linalg.inv(tiles.bases).astype("f4"))
        resolve["grid"].value = station.grid
        resolve["field"].value = 2
        resolve["sky"].value = 3 if sky is not None else 2
        resolve["coverage"].value = 4
        resolve["hasSky"].value = sky is not None
        self.ray = resolve["camera"]
        resolve["inverseDepthSum"].value = 1
        resolve["lastLevel"].value = self.level
        self.travel = resolve["travel"]
        self.resolve = own(ctx.vertex_array(resolve, []))
        w, h = size
        mip_texels = sum((w >> i) * (h >> i) for i in range(self.level + 1))
        self.bytes = self.buffer.size + w * h * 2 + mip_texels * 8 + tiles.coverage.width * tiles.coverage.height

    def project(self, look, focal, delta):
        basis = ray_basis(look, focal)
        camera = np.linalg.inv(basis).T
        tiles = self.selection.visible(camera, delta)
        count = (self.selection.side // self.stride)**2
        self.gather_program["camera"].write(camera.T.astype("f4"))
        self.gather_program["delta"].value = tuple(delta)
        self.gather_program["angleScale"].value = focal / PANEL_FOCAL
        ctx = self.ctx
        ctx.enable(gl.PROGRAM_POINT_SIZE)
        self.station.atlas.use(0)
        self.gather.use()
        ctx.disable(gl.DEPTH_TEST)
        ctx.enable(gl.BLEND)
        ctx.blend_func = gl.ONE, gl.ONE
        self.gather.clear()
        if len(tiles):
            self.buffer.write(tiles)
            self.gather_draw.render(gl.POINTS, vertices=count, instances=len(tiles))
        ctx.disable(gl.BLEND | gl.PROGRAM_POINT_SIZE)

        self.target.use()
        self.samples.build_mipmaps(max_level=self.level)
        self.samples.use(0)
        self.inverse_depth_sum.use(1)
        self.station.atlas.use(2)
        if self.sky is not None:
            self.sky.use(3)
        self.selection.coverage.use(4)
        self.ray.write(basis.astype("f4"))
        self.travel.value = tuple(camera @ delta)
        self.resolve.render(vertices=3)
        return count * len(tiles), tiles.nbytes
