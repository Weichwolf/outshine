"""Plan-view lighting reuses the fitted surfaces and their material order."""

from contextlib import ExitStack
from dataclasses import dataclass
from itertools import pairwise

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
