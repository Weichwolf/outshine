"""Stable camera culling for instanced colour draws."""

import moderngl
import numpy as np

from outshine.geometry.mesh_crop import window_codes
from outshine.terrain.ground_surface import terrain_triangles

from .compute import compute_program, supports_compute

GROUP_SIZE = 128
PART_CORNERS = 3 * 2048
MIN_PART_INDICES = 16 * PART_CORNERS
DEPTH_UNIT = 30  # Keep the surface program's sampler bindings intact.


def placed_bounds(lower, upper, placements):
    """Return oriented boxes in placement order, then index range order."""
    centre, half_size = (lower + upper) * 0.5, (upper - lower) * 0.5
    position, angle, scale = placements[:, :3], placements[:, 3], placements[:, 4]
    cosine, sine = np.cos(angle), np.sin(angle)
    axes = np.zeros((len(placements), 3, 3), dtype="f4")
    axes[:, 0, 0], axes[:, 0, 1] = cosine, sine
    axes[:, 1, 0], axes[:, 1, 1] = -sine, cosine
    axes[:, 2, 2] = 1
    if centre.ndim == 2:
        centre = position[:, None] + scale[:, None, None] * (centre @ axes)
        half_axes = axes[:, None] * (scale[:, None, None] * half_size)[..., None]
        return centre.reshape(-1, 3), half_axes.reshape(-1, 3, 3)
    centre = position + scale[:, None] * (centre @ axes)
    half_axes = axes * (scale[:, None] * half_size)[:, :, None]
    return centre, half_axes


def _triangles(mesh):
    vertices, faces = mesh
    faces = np.asarray(faces)
    if faces.shape[1] == 4:
        faces = terrain_triangles(faces)
    return np.asarray(vertices, dtype="f4"), faces


def parts_in_window(mesh, window, *, part_corners=PART_CORNERS):
    """Reject blocks of disconnected triangles surrounding an empty window."""
    vertices, faces = _triangles(mesh)
    codes = window_codes(vertices, *window)
    a, b, c = faces.T
    crosses = (codes[a] & codes[b] & codes[c]) == 0
    return np.logical_or.reduceat(crosses, np.arange(0, len(faces), part_corners // 3))


def part_bounds(mesh, placements, *, part_corners=PART_CORNERS):
    vertices, faces = _triangles(mesh)
    indices = faces.ravel()
    count = (len(indices) + part_corners - 1) // part_corners
    lo = np.empty((count, 3), dtype="f4")
    hi = np.empty_like(lo)
    # Bound the temporary corner expansion even on very large crowns.
    group = max(1, GROUP_SIZE * PART_CORNERS // part_corners)
    for start in range(0, count, group):
        end = start + group
        points = vertices.take(indices[start * part_corners:end * part_corners], axis=0)
        starts = np.arange(0, len(points), part_corners)
        lo[start:end] = np.minimum.reduceat(points, starts, axis=0)
        hi[start:end] = np.maximum.reduceat(points, starts, axis=0)
    return placed_bounds(lo, hi, placements)


class ViewInstances:
    """One ordered multi-draw per template and one shared stream per view."""

    def __init__(self, ctx, resources, draws, vao, meshes=None, *, substitutes=None):
        self.ctx = ctx
        self.jobs = {}
        self.storage_bytes = 0
        required = {"GL_ARB_multi_draw_indirect", "GL_ARB_base_instance"}
        if not supports_compute(ctx) or not required.issubset(ctx.extensions):
            return
        selected = []
        size = 0
        groups_left = 65535  # Minimum GL_MAX_COMPUTE_WORK_GROUP_COUNT along X.
        for batch in draws:
            if size + len(batch.placements) > 1 << 20:
                continue
            # Split only large templates. Keep the original placement-major
            # order and fall back to whole instances on oversized jobs.
            corners = batch.indices.size // 4
            pieces = 1
            if meshes and batch.indices in meshes and corners >= MIN_PART_INDICES:
                parts = (corners + PART_CORNERS - 1) // PART_CORNERS
                if len(batch.placements) * parts <= min(32768, (1 << 20) - size):
                    pieces = parts
            # A unique tree has no instance spheres, but each of its index
            # ranges still has an independent box. Leave unsplit draws alone.
            if pieces == 1 and batch.spheres is None:
                continue
            count = len(batch.placements) * pieces
            groups = (count + GROUP_SIZE - 1) // GROUP_SIZE
            if groups > groups_left:
                continue
            groups_left -= groups
            selected.append((batch, pieces))
            size += count
        if not size:
            return

        def own(buffer):
            resources.callback(buffer.release)
            self.storage_bytes += buffer.size
            return buffer

        self.program = compute_program(ctx, resources, "view_instances.comp")
        self.program["opaqueDepth"].value = DEPTH_UNIT
        self.stream = own(ctx.buffer(reserve=20 * size))
        sites = np.empty((size, 13), dtype="f4")
        # Keep command addresses and placement order stable. Only reorder
        # work groups, with common geometry between the two exclusive sets.
        substitutes = substitutes or {}
        probe_ids = {id(batch) for batch in substitutes.values()}
        camera, common, probes = [], [], []
        start = 0
        commands = 0
        for batch, pieces in selected:
            count = len(batch.placements) * pieces
            end = start + count
            # Yaw rotates only the two horizontal half axes. Keep the
            # placement stream contiguous for the indirect colour draws.
            centres, axes = batch.bounds if pieces == 1 else part_bounds(meshes[batch.indices], batch.placements)
            sites[start:end, :3] = centres
            sites[start:end, 3] = axes[:, 2, 2]
            sites[start:end, 4:9] = batch.placements if pieces == 1 else np.repeat(batch.placements, pieces, axis=0)
            sites[start:end, 9:11] = axes[:, 0, :2]
            sites[start:end, 11:13] = axes[:, 1, :2]
            extent = np.abs(sites[start:end]).max()
            first = commands
            if id(batch) in substitutes:
                groups = camera
            elif id(batch) in probe_ids:
                groups = probes
            else:
                groups = common
            for offset in range(start, end, GROUP_SIZE):
                lanes = min(GROUP_SIZE, end - offset)
                groups.append((
                    offset, lanes, batch.indices.size // 4, extent, commands, pieces, offset - start, PART_CORNERS,
                ))
                commands += lanes if pieces > 1 else 1
            array = vao(batch, self.stream)
            resources.callback(array.release)
            self.jobs[id(batch)] = array, first, commands - first
            start = end
        groups = camera + common + probes
        self.camera_range = (0, len(camera) + len(common))
        self.probe_range = (len(camera), len(common) + len(probes))
        self.sites = own(ctx.buffer(sites))
        self.ranges = own(ctx.buffer(np.array(groups, dtype="u4,u4,u4,f4,u4,u4,u4,u4")))
        self.commands = own(ctx.buffer(reserve=20 * commands))

    def select(self, support, offsets, intercept, slope, projection, depth, *, probe=False, mask=None):
        first, self.groups = self.probe_range if probe else self.camera_range
        self.program["firstGroup"].value = first
        self.program["reflectionPad"].value = mask.pad if mask is not None else (-1, -1)
        if mask is not None:
            mask.rows.bind_to_storage_buffer(4)
        self.program["useDepth"].value = depth is not None
        if depth is not None:
            depth.use(DEPTH_UNIT)
            self.program["depthViewport"].value = self.ctx.viewport
            self.program["projection"].write(projection.T.copy())
        self.program["support"].write(np.ascontiguousarray(support.T, dtype="f4"))
        self.program["offsets"].value = tuple(offsets)
        self.program["slack"].value = (intercept, slope)
        self.sites.bind_to_storage_buffer(0)
        self.ranges.bind_to_storage_buffer(1)
        self.stream.bind_to_storage_buffer(2)
        self.commands.bind_to_storage_buffer(3)
        self._dispatch()

    def refine_depth(self):
        """Repeat the bound selection after instances have filled camera depth."""
        # Wait for the depth draws to consume both buffers before rewriting
        # them. The camera and depth texture stay bound through the prepass.
        self.finish()
        self._dispatch()

    def _dispatch(self):
        self.program.run(self.groups)
        self.ctx.memory_barrier(moderngl.VERTEX_ATTRIB_ARRAY_BARRIER_BIT | moderngl.COMMAND_BARRIER_BIT)

    def finish(self):
        self.ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
