"""Group repeated mesh rows and accumulate ordered triangle normals."""

import sys
from contextlib import ExitStack, contextmanager

import moderngl
import numpy as np

from outshine.geometry.mesh_buffers import row_leaders
from outshine.geometry.normals import normal_sums
from outshine.rendering.compute import compute_program, supports_compute


@contextmanager
def mesh_compute(ctx):
    if not supports_compute(ctx) or sys.byteorder != "little":
        yield
        return
    with ExitStack() as resources:
        def bind(batch, slot, **kwargs):
            buffer = ctx.buffer(**kwargs)
            batch.callback(buffer.release)
            buffer.bind_to_storage_buffer(slot)
            return buffer

        program = None

        def leaders(rows):
            nonlocal program
            if (
                rows.dtype not in (np.float64, np.int64) or rows.shape[1] not in (2, 3)
                or rows.nbytes > 128 << 20 or len(rows) > 65535 * 128
                or (rows.dtype == np.float64 and not np.isfinite(rows).all())
            ):
                return None
            if program is None:
                program = compute_program(ctx, resources, "mesh_rows.comp")
            with ExitStack() as batch:
                count = len(rows)
                bind(batch, 0, data=np.ascontiguousarray(rows))
                # Power of two at most half full. A bounded probe failure
                # sends the entire batch back to the CPU.
                capacity = 1 << (2 * count - 1).bit_length()
                bind(batch, 1, data=np.full(capacity, 0xffffffff, dtype="u4"))
                output = bind(batch, 2, reserve=count * 4)
                program["width"].value = rows.shape[1]
                program["floating"].value = rows.dtype == np.float64
                program["lookup"].value = False
                groups = (count + 127) // 128
                program.run(groups)
                ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
                program["lookup"].value = True
                program.run(groups)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                first = np.frombuffer(output.read(), dtype=np.uint32)
                return None if first.max() >= count else first

        normals = None

        def sums(vertices, faces):
            nonlocal normals
            # Each SSBO fits the minimum 128 MiB limit. A dvec3 array
            # uses a 32-byte stride, including its alignment padding.
            if (
                not 65536 <= len(faces) <= 1 << 22
                or not isinstance(vertices, np.ndarray) or not isinstance(faces, np.ndarray)
                or vertices.dtype != np.float64 or vertices.shape[1:] != (3,)
                or faces.shape[1:] != (3,) or faces.dtype.kind not in "iu"
                or vertices.nbytes > 128 << 20
                or faces.min() < 0 or faces.max() >= len(vertices)
            ):
                return None
            if normals is None:
                normals = compute_program(ctx, resources, "mesh_normals.comp")
            with ExitStack() as batch:
                bind(batch, 0, data=np.ascontiguousarray(vertices))
                bind(batch, 1, data=np.ascontiguousarray(faces, dtype="u4"))
                size = vertices.size + faces.size
                links = bind(batch, 2, reserve=4 * (size + 1))
                bind(batch, 3, reserve=32 * len(faces))
                output = bind(batch, 4, reserve=vertices.nbytes)
                # Clear adjacency, insert each face, then gather per vertex.
                for phase, count in enumerate((max(len(faces), len(vertices)), len(faces), len(vertices))):
                    normals["phase"].value = phase
                    normals.run((count + 127) // 128)
                    ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                if links.read(4) != bytes(4):
                    return None
                return np.frombuffer(output.read(), dtype=float).reshape(-1, 3)

        resources.callback(normal_sums.reset, normal_sums.set(sums))
        token = row_leaders.set(leaders)
        resources.callback(row_leaders.reset, token)
        yield
