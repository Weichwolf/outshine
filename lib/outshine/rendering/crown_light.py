"""Bin stands once for receiver light queries on compute and raster devices."""

from contextlib import ExitStack
from pathlib import Path

import numpy as np

from outshine.vegetation.canopy_light import CROWN_LIGHT_RADIUS

from .screen import SCREEN


def light_grid(stand, max_cells):
    # Bin along the two widest axes. Both shaders measure the full metric
    # distance, including the third component in Earth-centred frames.
    xyz = stand.positions
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    axes = np.argsort(high - low)[-2:]
    origin = low[axes]
    reach = float(CROWN_LIGHT_RADIUS * stand.height.max())
    pitch = reach / 3
    cells = np.floor((xyz[:, axes] - origin) / pitch)
    width, height = (int(last) + 1 for last in cells.max(axis=0))
    if width * height > max_cells:
        return None
    x, y = cells.astype(np.int32).T
    indices = y * width + x
    order = np.argsort(indices, kind="stable")
    offsets = np.empty(width * height + 1, dtype=np.int32)
    offsets[0] = 0
    np.cumsum(np.bincount(indices, minlength=width * height), out=offsets[1:])
    uniforms = {
        "axes": tuple(axes), "origin": tuple(origin), "dims": (width, height), "reach": reach, "pitch": pitch,
    }
    return uniforms, offsets, order, (low + high) * .5


# Opposite ends of the stand must still subtract without signed overflow.
_LIMIT = np.iinfo(np.int32).max // 2
_STRIDE = 1024


def _coordinates(rows, points, centre, scale):
    fixed = points - centre
    fixed *= scale
    np.rint(fixed, out=fixed)
    np.clip(fixed, -_LIMIT, _LIMIT, out=fixed)
    rows[:len(points), :points.shape[1]] = fixed


class CrownLightRaster:
    """Accumulate optical depth per ground sample without storing neighbour pairs."""

    revision = "crown-light-raster-v1"

    def __init__(self, ctx, resources):
        self.ctx = ctx
        self.resources = resources
        self.grids = {}
        self.program = None

    def _prepare(self):
        shader = Path(__file__).with_name("shaders").joinpath("canopy_light.frag").read_text()
        self.program = self.ctx.program(vertex_shader=SCREEN, fragment_shader=shader.replace("GRID_STRIDE", str(_STRIDE)))
        self.resources.callback(self.program.release)
        self.triangle = self.ctx.vertex_array(self.program, [])
        self.resources.callback(self.triangle.release)
        for unit, key in enumerate(("receivers", "offsets", "crowns", "overhead")):
            self.program[key].value = unit
        self.program["radius"].value = CROWN_LIGHT_RADIUS

    def _table(self, rows):
        count, channels = rows.shape
        texture = self.ctx.texture((_STRIDE, count // _STRIDE), channels, rows, dtype=rows.dtype.str[1:])
        self.resources.callback(texture.release)
        return texture

    def _upload(self, stand, capacity):
        grid = light_grid(stand, capacity - 1)
        if grid is None:
            return None
        uniforms, offsets, order, centre = grid
        # Leave a full cell outside the longest reach, so clipped distant
        # receivers cannot acquire light loss from a tree at the boundary.
        axes = list(uniforms["axes"])
        lower = np.asarray(uniforms["origin"]) - centre[axes]
        extent = -min(lower) + uniforms["reach"] + uniforms["pitch"]
        scale = _LIMIT / extent
        if scale * stand.height.min() < 2**16:
            return None
        uniforms["origin"] = tuple(lower)
        uniforms["metres"] = 1 / scale

        def aligned(count, channels, dtype):
            size = (count + _STRIDE - 1) // _STRIDE * _STRIDE
            return np.zeros((size, channels), dtype)

        index = aligned(len(offsets), 1, "i4")
        index[:len(offsets), 0] = offsets
        roots = aligned(len(order), 4, "i4")
        _coordinates(roots, stand.positions[order], centre, scale)
        roots[:len(order), 3] = stand.height[order].astype("f4").view("i4")
        weights = aligned(len(order), 1, "f4")
        weights[:len(order), 0] = stand.overhead[order]
        return centre, scale, uniforms, (self._table(index), self._table(roots), self._table(weights))

    def __call__(self, stand, xy):
        count = len(xy)
        capacity = self.ctx.info["GL_MAX_TEXTURE_SIZE"] * _STRIDE
        if not count or max(count, len(stand.positions)) > capacity:
            return None
        # For short queries over small stands setup costs more than a CPU tree.
        if count < 2048 and len(stand.positions) < 30000:
            return None
        if stand not in self.grids:
            self.grids[stand] = self._upload(stand, capacity)
        grid = self.grids[stand]
        if grid is None:
            return None
        if self.program is None:
            self._prepare()
        centre, scale, uniforms, tables = grid
        for name, value in uniforms.items():
            self.program[name].value = value
        width = min(count, _STRIDE)
        height = (count + width - 1) // width
        points = np.zeros((width * height, 4), dtype="i4")
        _coordinates(points, xy, centre, scale)
        with ExitStack() as batch:
            samples = self.ctx.texture((width, height), 4, points, dtype="i4")
            batch.callback(samples.release)
            field = self.ctx.texture((width, height), 1, dtype="f4")
            batch.callback(field.release)
            frame = self.ctx.framebuffer([field])
            batch.callback(frame.release)
            scope = self.ctx.scope(framebuffer=frame, enable_only=0)
            batch.callback(scope.release)
            with scope:
                for unit, texture in enumerate((samples, *tables)):
                    texture.use(unit)
                self.triangle.render(vertices=3)
                return np.frombuffer(field.read(), dtype=np.float32, count=count)
