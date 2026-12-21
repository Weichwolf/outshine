"""Reject tiny groups of sky casters that cannot contain a shadow sample."""

from pathlib import Path

import moderngl
import numpy as np

from .compute import compute_program, supports_compute

HERE = Path(__file__).with_name("shaders")
CORNERS = 24


def sky_bounds(vertices, faces, placements, bounds):
    """Enclose consecutive triangles of dense, small instanced templates."""
    count = len(placements)
    if (
        bounds is None
        or count < 128
        or len(faces) < 64
        or len(faces) * count < 1_000_000
    ):
        return None
    groups = (faces.size + CORNERS - 1) // CORNERS
    # Bound dispatch and storage and keep large trees on the ordinary path.
    if (
        groups * count > 65535 * 128
        or np.max(np.abs(bounds[1])) > 0.5
        or vertices.nbytes > 128 << 20
        or faces.nbytes > 128 << 20
    ):
        return None
    points = vertices[faces.ravel()]
    starts = np.arange(0, len(points), CORNERS)
    lo = np.minimum.reduceat(points, starts, axis=0)
    hi = np.maximum.reduceat(points, starts, axis=0)
    return np.column_stack(((lo + hi) * 0.5, np.linalg.norm(hi - lo, axis=1) * 0.5))


class SkyGroups:
    """Compact candidate groups into one scratch buffer per shadow tile."""

    def __init__(self, ctx, resources, draws, tile):
        self.ctx = ctx
        self.jobs = []
        self.skip = set()
        required = {
            "GL_ARB_multi_draw_indirect",
            "GL_ARB_shader_storage_buffer_object",
            "GL_ARB_shading_language_420pack",
        }
        if (
            tile % 2
            or not supports_compute(ctx)
            or not required.issubset(ctx.extensions)
        ):
            return
        maximum = 0
        for batch in draws:
            if batch.sky_bounds is None:
                continue
            bounds = ctx.buffer(batch.sky_bounds)
            resources.callback(bounds.release)
            count = len(batch.sky_bounds) * len(batch.placements)
            self.jobs.append((batch, bounds, count))
            self.skip.add(id(batch))
            maximum = max(maximum, count)
        if not maximum:
            return
        self.select = compute_program(ctx, resources, "sky_groups.comp")
        self.select["halfTile"].value = tile / 2
        self.select["margin"].value = 2.0 ** -ctx.info.get("GL_SUBPIXEL_BITS", 4)
        self.depth = ctx.program(
            vertex_shader=(HERE / "sky_groups.vert").read_text(),
            fragment_shader=(HERE / "shadow.frag").read_text(),
        )
        resources.callback(self.depth.release)
        self.vao = ctx.vertex_array(self.depth, [])
        resources.callback(self.vao.release)
        self.visible = ctx.buffer(reserve=8 * maximum)
        resources.callback(self.visible.release)
        # One DrawArraysIndirect command in ModernGL's five-word stride.
        self.command = ctx.buffer(reserve=20)
        resources.callback(self.command.release)
        self.reset = np.array([CORNERS, 0, 0, 0, 0], "u4")

    def draw(self, matrix, offset, direction, transmission):
        if not self.jobs:
            return
        data = matrix.T.astype("f4").tobytes()
        self.select["viewProjection"].write(data)
        self.depth["viewProjection"].write(data)
        self.depth["skylightSampleDirection"].value = tuple(direction)
        self.depth["skylightSampleOffset"].value = tuple(offset)
        self.visible.bind_to_storage_buffer(2)
        self.command.bind_to_storage_buffer(3)
        for batch, bounds, count in self.jobs:
            self.depth["skylightShadowTransmission"].value = transmission(batch)
            bounds.bind_to_storage_buffer(0)
            batch.instances.bind_to_storage_buffer(1)
            batch.points.bind_to_storage_buffer(4)
            batch.indices.bind_to_storage_buffer(5)
            self.command.write(self.reset)
            self.select.run((count + 127) // 128)
            self.ctx.memory_barrier(
                moderngl.SHADER_STORAGE_BARRIER_BIT | moderngl.COMMAND_BARRIER_BIT
            )
            self.vao.render_indirect(self.command, mode=moderngl.TRIANGLES, count=1)
            self.ctx.memory_barrier(
                moderngl.SHADER_STORAGE_BARRIER_BIT | moderngl.BUFFER_UPDATE_BARRIER_BIT
            )
