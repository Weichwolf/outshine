"""Stable camera culling for instanced colour draws."""

import moderngl
import numpy as np

from .compute import compute_program, supports_compute

GROUP_SIZE = 128
DEPTH_UNIT = 30  # Keep the surface program's sampler bindings intact.


class ViewInstances:
    """One ordered multi-draw per template and one shared stream per view."""

    def __init__(self, ctx, resources, draws, vao):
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
            if batch.spheres is None or size + len(batch.placements) > 1 << 20:
                continue
            groups = (len(batch.placements) + GROUP_SIZE - 1) // GROUP_SIZE
            if groups > groups_left:
                continue
            groups_left -= groups
            selected.append(batch)
            size += len(batch.placements)
        if not size:
            return

        def own(buffer):
            resources.callback(buffer.release)
            self.storage_bytes += buffer.size
            return buffer

        self.program = compute_program(ctx, resources, "view_instances.comp")
        self.program["opaqueDepth"].value = DEPTH_UNIT
        self.stream = own(ctx.buffer(reserve=20 * size))
        # Each work group compacts a consecutive span into its own range.
        # Keeping the ranges in input order preserves ties in the depth test.
        sites = np.empty((size, 13), dtype="f4")
        groups = []
        start = 0
        for batch in selected:
            count = len(batch.placements)
            end = start + count
            # Yaw rotates only the two horizontal half axes. Keep the
            # placement stream contiguous for the indirect colour draws.
            centres, axes = batch.bounds
            sites[start:end, :3] = centres
            sites[start:end, 3] = axes[:, 2, 2]
            sites[start:end, 4:9] = batch.placements
            sites[start:end, 9:11] = axes[:, 0, :2]
            sites[start:end, 11:13] = axes[:, 1, :2]
            extent = np.abs(sites[start:end]).max()
            first = len(groups)
            for offset in range(start, end, GROUP_SIZE):
                groups.append((offset, min(GROUP_SIZE, end - offset), batch.indices.size // 4, extent))
            array = vao(batch, self.stream)
            resources.callback(array.release)
            self.jobs[id(batch)] = array, first, len(groups) - first
            start = end
        self.groups = len(groups)
        self.sites = own(ctx.buffer(sites))
        self.ranges = own(ctx.buffer(np.array(groups, dtype="u4,u4,u4,f4")))
        self.commands = own(ctx.buffer(reserve=20 * self.groups))

    def select(self, support, offsets, intercept, slope, projection, depth):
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
        self.program.run(self.groups)
        self.ctx.memory_barrier(moderngl.VERTEX_ATTRIB_ARRAY_BARRIER_BIT | moderngl.COMMAND_BARRIER_BIT)

    def finish(self):
        self.ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
