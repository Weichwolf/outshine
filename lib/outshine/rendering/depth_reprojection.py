"""Reproject visible HDR samples for local motion inside a clear camera volume."""

from contextlib import ExitStack
from math import gcd

import moderngl as gl
import numpy as np

from outshine.rendering.panorama import PANEL_FOCAL, SHADERS, ray_basis
from outshine.rendering.screen import SCREEN
from outshine.world.view import DEFAULT_CLIP_NEAR_M


def _nearest(station, side):
    """Read one depth bound per tile, once. The sample field stays on the GPU."""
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
        frame = ctx.framebuffer([texture])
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

    def __init__(self, station):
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
        nearest = _nearest(station, side)
        self.tiles = np.ascontiguousarray(np.column_stack((pixel, panel))[valid], "i4")
        self.rays = np.ascontiguousarray(rays[valid], "f4")
        self.nearest = nearest[valid]
        # Distances to any visible sample can shrink by at most half.
        # This bounds radial magnification by two before falling back.
        minimum_xy = np.maximum(0., abs(ndc) - self.extent) * np.linalg.norm(self.bases[0, :2], axis=1)
        length = np.sqrt(1. + np.sum(minimum_xy**2, axis=1))
        self.radius = .5 / float(np.max(nearest / length)) if nearest.any() else 0.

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
    """Depth visibility, weighted sample footprints and filtered gap reconstruction."""

    def __init__(self, station, resources, near_clip=DEFAULT_CLIP_NEAR_M, *, backdrop=False):
        self.station = station
        self.ctx = ctx = station.ctx
        self.selection = tiles = DepthTiles(station)
        # A backdrop patch shares one parallax estimate across 2 x 2 samples.
        self.stride = 2 if backdrop and tiles.side % 2 == 0 else 1
        size = station.target.size

        def own(obj):
            resources.callback(obj.release)
            return obj

        self.buffer = own(ctx.buffer(reserve=tiles.tiles.nbytes, dynamic=True))
        vertex = (SHADERS / "depth_sample.vert").read_text().replace("PANEL_COUNT", str(len(station.bases)))
        fragment = (SHADERS / "depth_sample.frag").read_text()

        def sample_pass(gather):
            def variant(source):
                defines = "#define GATHER\n" if gather else ""
                if backdrop:
                    defines += f"#define BACKDROP\n#define PATCH_SIDE {self.stride}\n"
                return source.replace("core\n", "core\n" + defines, 1)

            program = own(ctx.program(vertex_shader=variant(vertex), fragment_shader=variant(fragment)))
            program["panel"].write(tiles.bases.astype("f4"))
            program["grid"].value = station.grid
            program["side"].value = tiles.side
            program["nearClip"].value = near_clip
            return program, own(ctx.vertex_array(program, [(self.buffer, "3i /i", "tile")]))

        self.gather_program, self.gather_draw = sample_pass(True)
        self.depth = None
        self.passes = [self.gather_program]
        if not backdrop:
            self.depth_program, self.depth_draw = sample_pass(False)
            self.passes.append(self.depth_program)
            self.gather_program["visibility"].value = 1
            self.front = own(ctx.texture(size, 1, dtype="f2"))
            self.front.filter = gl.NEAREST, gl.NEAREST
            self.depth = own(ctx.framebuffer([self.front], own(ctx.depth_renderbuffer(size))))
        self.samples = own(ctx.texture(size, 4, dtype="f2"))
        self.samples.repeat_x = self.samples.repeat_y = False
        self.inverse_depth_sum = own(ctx.texture(size, 1, dtype="f2")) if backdrop else None
        self.gather = own(ctx.framebuffer([self.samples, self.inverse_depth_sum] if backdrop else [self.samples]))
        self.level = min(size).bit_length() - 1
        shader = (SHADERS / "depth_resolve.frag").read_text()
        if backdrop:
            shader = shader.replace("core\n", "core\n#define BACKDROP\n", 1)
        resolve = own(ctx.program(vertex_shader=SCREEN, fragment_shader=shader))
        if backdrop:
            resolve["inverseDepthSum"].value = 1
        resolve["lastLevel"].value = self.level
        self.travel = resolve["travel"]
        self.resolve = own(ctx.vertex_array(resolve, []))
        w, h = size
        mip_texels = sum((w >> i) * (h >> i) for i in range(self.level + 1))
        self.bytes = self.buffer.size + w * h * (2 if backdrop else 6) + mip_texels * 8

    def project(self, look, focal, delta, *, target=None):
        camera = np.linalg.inv(ray_basis(look, focal)).T
        tiles = self.selection.visible(camera, delta)
        self.buffer.write(tiles)
        count = (self.selection.side // self.stride)**2
        for program in self.passes:
            program["camera"].write(camera.T.astype("f4"))
            program["delta"].value = tuple(delta)
        self.gather_program["angleScale"].value = focal / PANEL_FOCAL
        ctx = self.ctx
        ctx.enable(gl.PROGRAM_POINT_SIZE)
        self.station.atlas.use(0)
        if self.depth is not None:
            self.depth.use()
            ctx.enable(gl.DEPTH_TEST)
            self.depth.clear(depth=1.)
            self.depth_draw.render(gl.POINTS, vertices=count, instances=len(tiles))
            self.front.use(1)

        self.gather.use()
        ctx.disable(gl.DEPTH_TEST)
        ctx.enable(gl.BLEND)
        ctx.blend_func = gl.ONE, gl.ONE
        self.gather.clear()
        self.gather_draw.render(gl.POINTS, vertices=count, instances=len(tiles))
        ctx.disable(gl.BLEND | gl.PROGRAM_POINT_SIZE)

        (self.station.target if target is None else target).use()
        self.samples.build_mipmaps(max_level=self.level)
        self.samples.use(0)
        if self.inverse_depth_sum is not None:
            self.inverse_depth_sum.use(1)
        self.travel.value = tuple(camera @ delta)
        self.resolve.render(vertices=3)
        return count * len(tiles), tiles.nbytes
