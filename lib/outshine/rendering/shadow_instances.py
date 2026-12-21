"""Select shadow instances in the orthographic light volume."""

from itertools import chain

import moderngl
import numpy as np

from .compute import compute_program, supports_compute


class ShadowInstances:
    """One packed set of bounds and one reusable instance stream for all lights."""

    def __init__(self, ctx, resources, sun, sky, vao, transmission):
        self.ctx = ctx
        self.sun = {}
        self.sky = {}
        self.skip = set()
        required = {"GL_ARB_multi_draw_indirect", "GL_ARB_base_instance"}
        if not supports_compute(ctx) or not required.issubset(ctx.extensions):
            return
        # Most meshes cast into both atlases. Detailed crowns and grouped
        # foliage may have different bounds, so share only identical batches.
        sun_ids = {id(b) for b in sun}
        sky_ids = {id(b) for b in sky}
        selected = []
        size = 0
        for batch in chain(sun, sky):
            # Limit the packed SSBO to 80 MiB and the scratch stream to 20 MiB.
            if (
                id(batch) in self.skip
                or batch.bounds is None
                or len(batch.placements) + size > 1 << 20
            ):
                continue
            selected.append(batch)
            size += len(batch.placements)
            self.skip.add(id(batch))
        if not size:
            return
        self.select = compute_program(ctx, resources, "shadow_instances.comp")
        self.select["margin"].value = 2.0 ** -ctx.info.get("GL_SUBPIXEL_BITS", 4)
        self.groups = (size + 127) // 128
        self.instances = ctx.buffer(reserve=20 * size)
        resources.callback(self.instances.release)
        packed = np.zeros((size, 5, 4), dtype="f4")
        commands = np.zeros((len(selected), 5), dtype="u4")
        start = 0
        for index, batch in enumerate(selected):
            end = start + len(batch.placements)
            centres, axes = batch.bounds
            # Pack the draw index, scale and light mask in the unused
            # fourth components of the std430 centre and half axes.
            box = packed[start:end]
            box[:, 0, :3] = centres
            box[:, 0, 3] = index
            box[:, 1:4, :3] = axes
            box[:, 1, 3] = batch.placements[:, 4]
            box[:, 4] = batch.placements[:, :4]
            box[:, 2, 3] = int(id(batch) in sun_ids) + 2 * int(id(batch) in sky_ids)
            # Indexed indirect draw with a disjoint output range per mesh.
            commands[index] = batch.indices.size // 4, 0, 0, 0, start
            start = end
            array = vao(batch, self.instances)
            resources.callback(array.release)
            if id(batch) in sun_ids:
                self.sun.setdefault(0.0, []).append((array, index))
            if id(batch) in sky_ids:
                self.sky.setdefault(transmission(batch), []).append((array, index))
        self.bounds = ctx.buffer(packed)
        resources.callback(self.bounds.release)
        self.empty = ctx.buffer(commands)
        resources.callback(self.empty.release)
        self.commands = ctx.buffer(reserve=commands.nbytes)
        resources.callback(self.commands.release)

    def draw(self, depth, matrix, side, *, skylight=False):
        jobs = self.sky if skylight else self.sun
        if not jobs:
            return
        # Reset the counts on the GPU, including meshes with no hits.
        self.ctx.copy_buffer(self.commands, self.empty)
        data = matrix.T.astype("f4").tobytes()
        self.select["light"].value = 2 if skylight else 1
        self.select["projection"].write(data)
        self.select["halfTile"].value = side / 2 if side % 2 == 0 else 0.0
        self.bounds.bind_to_storage_buffer(0)
        self.instances.bind_to_storage_buffer(1)
        self.commands.bind_to_storage_buffer(2)
        self.select.run(self.groups)
        self.ctx.memory_barrier(
            moderngl.VERTEX_ATTRIB_ARRAY_BARRIER_BIT | moderngl.COMMAND_BARRIER_BIT
        )
        depth["viewProjection"].write(data)
        for transmission, entries in jobs.items():
            depth["skylightShadowTransmission"].value = transmission
            for vao, index in entries:
                vao.render_indirect(self.commands, count=1, first=index)
        self.ctx.memory_barrier(
            moderngl.SHADER_STORAGE_BARRIER_BIT | moderngl.BUFFER_UPDATE_BARRIER_BIT
        )
