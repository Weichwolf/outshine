"""Plan-view lighting reuses the fitted surfaces and their material order."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from itertools import pairwise
from math import floor

import moderngl as gl
import numpy as np

from outshine.terrain.ground_surface import terrain_triangles


@dataclass(frozen=True, slots=True)
class GroundPatch:
    centre: tuple[float, float]
    span: float
    indices: np.ndarray
    ranges: tuple[tuple[int, int, int], ...]


def _bounds(vertices, faces, origin):
    xy = np.asarray(vertices, dtype="f4")[:, :2] - origin
    # Visit one corner at a time even for a mesh covering the entire region.
    a, b, c = faces.T
    low = xy[a]
    high = low.copy()
    for corner in (b, c):
        points = xy[corner]
        np.minimum(low, points, out=low)
        np.maximum(high, points, out=high)
    return low, high


class GroundIndex:
    """Select original triangles in local coordinates without reading GPU buffers."""

    def __init__(self, batches, meshes, origin, span):
        self.batches = []
        self.whole = set()
        ends, rows, lows, highs = [0], [], [], []
        xy = np.asarray(origin[:2], dtype="f4")
        radius = .5 * span
        for batch in batches:
            box = batch.fixed_box
            if box is not None and (np.any(box[:2, 0] > xy + radius) or np.any(box[:2, 1] < xy - radius)):
                continue
            mesh = meshes.get(batch.indices)
            if mesh is None or len(batch.placements) != 1 or np.any(batch.placements[0] != (0, 0, 0, 0, 1)):
                # Non-identity placements still need the vertex shader's transform.
                self.whole.add(len(self.batches))
                self.batches.append(batch)
                ends.append(ends[-1])
                continue
            vertices, faces = mesh
            faces = np.asarray(faces, dtype="i4")
            if faces.shape[1] == 4:
                faces = terrain_triangles(faces)
            low, high = _bounds(vertices, faces, xy)
            keep = np.flatnonzero((low <= radius).all(axis=1) & (high >= -radius).all(axis=1))
            if not len(keep):
                continue
            self.batches.append(batch)
            ends.append(ends[-1] + len(keep))
            rows.append(faces[keep])
            lows.append(low[keep])
            highs.append(high[keep])
        self.ends = np.asarray(ends)
        self.faces = np.concatenate(rows) if rows else np.empty((0, 3), "i4")
        self.low = np.concatenate(lows).T.copy() if rows else np.empty((2, 0), "f4")
        self.high = np.concatenate(highs).T.copy() if rows else np.empty((2, 0), "f4")

    def patch(self, centre, span):
        x, y = centre
        h = .5 * span
        selected = np.flatnonzero(
            (self.low[0] <= x + h) & (self.high[0] >= x - h) &
            (self.low[1] <= y + h) & (self.high[1] >= y - h)
        )
        offsets = (np.searchsorted(selected, self.ends) * 3).tolist()
        ranges = tuple(
            (i, start, end - start) for i, (start, end) in enumerate(pairwise(offsets))
            if start != end or i in self.whole
        )
        return GroundPatch(centre, span, self.faces[selected], ranges)


class GroundLight:
    """Bind the camera materials and draw only the selected index ranges."""

    def __init__(self, ctx, resources, index, materials, origin, span, vertex_array):
        self.ctx, self.index, self.materials = ctx, index, materials
        self.origin, self.span = origin, span
        self.indices = ctx.buffer(reserve=max(index.faces.nbytes, 12), dynamic=True)
        resources.callback(self.indices.release)
        self.arrays = {}
        for i, batch in enumerate(index.batches):
            if i not in index.whole:
                array = vertex_array(ctx, materials.prog, batch.points, self.indices, batch.instances, batch.attributes)
                resources.callback(array.release)
                self.arrays[i] = array

    def render(self, target, patch, viewport=None):
        program = self.materials.prog
        centre = self.origin.copy()
        centre[:2] += patch.centre
        clip = np.diag([2 / patch.span, 2 / patch.span, -2 / self.span, 1.])
        clip[:3, 3] = -clip[:3, :3] @ centre
        program["viewProjection"].write(np.ascontiguousarray(clip.T, dtype="f4"))
        program["eye"].value = tuple(self.origin)
        program["diffuseProbe"].value = 0
        program["glazingPass"].value = 0
        target.use()
        if viewport is not None:
            self.ctx.viewport = viewport
        self.ctx.enable(gl.DEPTH_TEST)
        target.clear(alpha=-self.span, depth=1., viewport=viewport)
        if patch.indices.size:
            self.indices.write(patch.indices)
        selected, ranges = [], {}
        for i, first, count in patch.ranges:
            batch = self.index.batches[i]
            selected.append(batch)
            if count:
                ranges[id(batch)] = self.arrays[i], first, count
        program["groundChart"].value = True
        try:
            self.materials.draw(selected, ranges=ranges)
        finally:
            program["groundChart"].value = False

    def capture(self, texture):
        with ExitStack() as stack:
            depth = self.ctx.depth_renderbuffer(texture.size)
            stack.callback(depth.release)
            target = self.ctx.framebuffer([texture], depth)
            stack.callback(target.release)
            self.render(target, self.index.patch((0., 0.), self.span))
        texture.repeat_x = texture.repeat_y = False
        texture.build_mipmaps()


# Keep the verge and road at 80 texels per metre across the first few
# strides. One border texel lets bilinear filtering cross a page boundary.
PAGE_M = 3.
PAGE_PIXELS = 240
PITCH = PAGE_PIXELS + 2
PAGE_SPAN = PAGE_M * PITCH / PAGE_PIXELS
SLOTS = 8
HALF = 3
# The window rounds to the nearest cell and the border also needs light.
GROUND_DETAIL_RADIUS = (HALF + .5) * PAGE_M + PAGE_M / PAGE_PIXELS


class GroundWindow:
    """Expose the resident part of the moving window while its edges fill."""

    def __init__(self):
        self.slots = {}
        self.requested = None
        self.missing = []

    @staticmethod
    def slot(cell):
        return cell[0] % SLOTS, cell[1] % SLOTS

    def request(self, xy):
        u, v = float(xy[0]) / PAGE_M, float(xy[1]) / PAGE_M
        cell = floor(u + .5), floor(v + .5)
        if cell == self.requested:
            return
        self.requested = cell
        # Keep the focal point fixed during a refill. Removing a missing
        # page can then only expand the readable rectangle.
        self.focus = u, v
        x, y = cell
        self.missing = []
        for j in range(y - HALF, y + HALF):
            for i in range(x - HALF, x + HALF):
                key = i, j
                if self.slots.get(self.slot(key)) != key:
                    self.missing.append(key)
        self.missing.sort(key=lambda p: (p[0] + .5 - u)**2 + (p[1] + .5 - v)**2)

    def store(self, key):
        self.slots[self.slot(key)] = key
        self.missing.remove(key)

    @property
    def clip(self):
        """Clip to the nearest safe edge in each direction from the eye."""
        x, y = self.requested
        u, v = self.focus
        left, bottom, right, top = x - HALF, y - HALF, x + HALF, y + HALF
        for i, j in self.missing:
            if abs(i + .5 - u) >= abs(j + .5 - v):
                if i < x:
                    left = max(left, i + 1)
                else:
                    right = min(right, i)
            elif j < y:
                bottom = max(bottom, j + 1)
            else:
                top = min(top, j)
        return left, bottom, right, top


class GroundPages:
    """Prepare a missing index list off-thread. Shade one dirty rectangle on the GL thread."""

    def __init__(self, resources, light, bind, program):
        self.light, self.bind, self.program = light, bind, program
        self.worker = resources.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="ground"))
        self.pending = None
        self.window = GroundWindow()
        size = (PITCH * SLOTS,) * 2
        ctx = light.ctx
        self.texture = ctx.texture(size, 4, dtype="f2")
        resources.callback(self.texture.release)
        self.texture.filter = gl.LINEAR, gl.LINEAR
        depth = ctx.depth_renderbuffer(size)
        resources.callback(depth.release)
        self.target = ctx.framebuffer([self.texture], depth)
        resources.callback(self.target.release)
        self.nbytes = size[0] ** 2 * 12
        self.program["pageGrid"].value = PAGE_M, SLOTS, PITCH, HALF
        self.program["fineGround"].value = 9
        self.window.request((0., 0.))
        for key in tuple(self.window.missing):
            self._write(key, self._patch(key))

    def _patch(self, key):
        centre = tuple((k + .5) * PAGE_M for k in key)
        return self.light.index.patch(centre, PAGE_SPAN)

    def _write(self, key, patch):
        i, j = self.window.slot(key)
        self.bind()
        self.light.render(self.target, patch, (i * PITCH, j * PITCH, PITCH, PITCH))
        self.window.store(key)

    def update(self, xy, measure):
        self.window.request(xy)
        written = size = 0
        if self.pending is not None:
            key, future = self.pending
            if future.done():
                self.pending = None
                patch = future.result()
                if key in self.window.missing:
                    with measure("ground_page"):
                        self._write(key, patch)
                    written, size = 1, patch.indices.nbytes
        if self.pending is None and self.window.missing:
            key = self.window.missing[0]
            self.pending = key, self.worker.submit(self._patch, key)
        self.program["groundClip"].value = self.window.clip
        return written, size
