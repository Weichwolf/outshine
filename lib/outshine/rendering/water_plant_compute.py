"""Screen-space bounds for instanced underwater plants before mesh expansion."""

from contextlib import ExitStack, contextmanager

import moderngl
import numpy as np

from outshine.materials.palette import WATER_IOR

from .compute import compute_program, supports_compute
from .water_transmission import CAPTURE_SIZE


@contextmanager
def plant_face_filter(ctx):
    if not supports_compute(ctx):
        yield None
        return

    with ExitStack() as resources:
        program = None

        def select(mesh, anchors, turns, scales, eye, level, basis):
            nonlocal program
            vertices, faces = mesh
            count = len(anchors) * len(faces)
            if (
                count < 32768 or count > 128 * 65535 or len(vertices) * len(anchors) > 1 << 24
                or vertices.shape[1:] != (3,) or faces.shape[1:] != (3,)
                or any(a.dtype != np.float64 for a in (vertices, anchors, turns, scales, eye, basis))
                or faces.dtype.kind not in "iu" or faces.min() < 0 or faces.max() >= len(vertices)
                or not 0.01 < eye[2] - level < 10000 or np.max(abs(eye)) > 1.e5
                or np.max(abs(basis)) > 16 or np.max(abs(vertices)) > 1000 or np.max(abs(scales)) > 100
                or vertices.nbytes > 128 << 20 or len(anchors) > 1 << 22
            ):
                return None
            if program is None:
                program = compute_program(ctx, resources, "water_plant_faces.comp")
                program["indexSquared"].value = WATER_IOR**2
                program["halfSize"].value = tuple(n / 2 for n in CAPTURE_SIZE)
                # Include raster subpixel snapping, float32 clip rounding and ray error.
                program["margin"].value = 2.0**-ctx.info.get("GL_SUBPIXEL_BITS", 4) + .01
            program["eye"].value = tuple(eye)
            program["level"].value = level
            for name, axis in zip(("right", "up", "forward"), basis, strict=True):
                program[name].value = tuple(axis)
            with ExitStack() as batch:
                for slot, data in enumerate((
                    np.ascontiguousarray(vertices), np.ascontiguousarray(faces, dtype="u4"),
                    np.column_stack((anchors, scales)), np.ascontiguousarray(turns),
                )):
                    buffer = ctx.buffer(data)
                    batch.callback(buffer.release)
                    buffer.bind_to_storage_buffer(slot)
                result = ctx.buffer(reserve=4 * count)
                batch.callback(result.release)
                result.bind_to_storage_buffer(4)
                points = len(vertices) * len(anchors)
                # One dvec2 per vertex fits in the minimum 128 MiB SSBO.
                # Keep the direct path for sparse or oversized templates.
                shared = points < 3 * count and points <= 128 * 65535
                pixels = ctx.buffer(reserve=16 * points if shared else 16)
                batch.callback(pixels.release)
                pixels.bind_to_storage_buffer(5)
                program["vertexCount"].value = len(vertices) if shared else 0
                if shared:
                    program["projectVertices"].value = True
                    program.run((points + 127) // 128)
                    ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
                program["projectVertices"].value = False
                program.run((count + 127) // 128)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                return np.flatnonzero(np.frombuffer(result.read(), dtype="u4"))

        yield select
