"""Group repeated mesh rows before sorting or accumulating normals."""

import sys
from contextlib import ExitStack, contextmanager

import moderngl
import numpy as np

from outshine.geometry.mesh_buffers import row_leaders
from outshine.rendering.compute import compute_program, supports_compute


@contextmanager
def mesh_compute(ctx):
    if not supports_compute(ctx) or sys.byteorder != "little":
        yield
        return
    with ExitStack() as resources:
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
                def bind(slot, **kwargs):
                    buffer = ctx.buffer(**kwargs)
                    batch.callback(buffer.release)
                    buffer.bind_to_storage_buffer(slot)
                    return buffer

                count = len(rows)
                bind(0, data=np.ascontiguousarray(rows))
                # Power of two at most half full. A bounded probe failure
                # sends the entire batch back to the CPU.
                capacity = 1 << (2 * count - 1).bit_length()
                bind(1, data=np.full(capacity, 0xffffffff, dtype="u4"))
                output = bind(2, reserve=count * 4)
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

        token = row_leaders.set(leaders)
        resources.callback(row_leaders.reset, token)
        yield
