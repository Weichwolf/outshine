"""Index segment contacts and triangle ownership on the offscreen GPU."""

from contextlib import ExitStack, contextmanager
from functools import lru_cache

import moderngl
import numpy as np

from outshine.geometry.cut_cells import successor_kernel
from outshine.geometry.polygons import simple_ring_kernel
from outshine.geometry.segment_crossings import (
    point_distance_kernel,
    segment_grid,
    surface_part_kernel,
)
from outshine.geometry.triangle_projection import lift_kernel, triangle_kernel
from outshine.rendering.compute import compute_program, supports_compute


@contextmanager
def _buffers(ctx, scratch=None):
    """Keep uploads local and optionally reuse the grid link and match stores."""
    with ExitStack() as batch:
        def bind(slot, *, data=None, reserve=0):
            if scratch is not None and 0 < reserve <= 16 << 20:
                buffer = scratch.get(slot)
                if buffer is None or buffer.size < reserve:
                    if buffer is not None:
                        scratch.pop(slot).release()
                    buffer = scratch[slot] = ctx.buffer(reserve=1 << (reserve - 1).bit_length())
                # The shader uses .length() to enforce the current query's
                # overflow limits, even when a larger grid ran first.
                buffer.bind_to_storage_buffer(slot, size=reserve)
                return buffer
            buffer = ctx.buffer(data=data, reserve=reserve)
            batch.callback(buffer.release)
            buffer.bind_to_storage_buffer(slot)
            return buffer

        yield bind


@contextmanager
def segment_compute(ctx):
    if not supports_compute(ctx):
        yield
        return

    with ExitStack() as resources:
        @lru_cache(maxsize=1)
        def program():
            return compute_program(ctx, resources, "segment_pairs.comp")

        scratch = {}

        def release_scratch():
            for buffer in scratch.values():
                buffer.release()

        resources.callback(release_scratch)

        @contextmanager
        def grid(segments, *, parent_count=0, sample_count=0):
            with _buffers(ctx, scratch) as bind:
                yield _build(ctx, program(), bind, segments, parent_count, sample_count)

        @lru_cache(maxsize=7)
        def part_program(name):
            return compute_program(ctx, resources, name)

        def classify(points, vertices, edges, ranges, *, limits=None):
            with _buffers(ctx) as bind:
                for slot, data in enumerate((points, vertices, edges, ranges)):
                    bind(slot, data=data)
                result = bind(4, reserve=4 * len(points))
                if limits is None:
                    shader = part_program("surface_parts.comp")
                else:
                    shader = part_program("polygon_clearance.comp")
                    shader["limits"].value = limits
                shader.run((len(points) + 127) // 128)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                return np.frombuffer(result.read(), dtype="i4")

        def simple_rings(xy, offsets):
            count = len(offsets) - 1
            with _buffers(ctx) as bind:
                bind(0, data=xy)
                bind(1, data=offsets)
                result = bind(2, reserve=4 * count)
                part_program("simple_rings.comp").run((count + 127) // 128)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                return np.frombuffer(result.read(), dtype="i4")

        def successors(node, vectors):
            shader = part_program("cut_successors.comp")
            with _buffers(ctx) as bind:
                bind(0, data=np.ascontiguousarray(node, dtype="i4"))
                bind(1, data=np.ascontiguousarray(vectors, dtype=float))
                bind(2, data=bytes(4 * (int(node.max()) + 1)))
                bind(3, reserve=4 * len(node))
                result = bind(4, reserve=4 * len(node))
                groups = (len(node) + 127) // 128
                shader["build"].value = True
                shader.run(groups)
                ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
                shader["build"].value = False
                shader.run(groups)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                order = np.frombuffer(result.read(), dtype="i4")
                return None if order.min() < 0 else order

        def distances(points, xy, reach):
            return _point_distances(ctx, part_program("point_distances.comp"), points, xy, reach)

        def triangles(points, offsets):
            count = len(offsets) - 1
            with _buffers(ctx) as bind:
                bind(0, data=points)
                bind(1, data=offsets)
                result = bind(2, reserve=12 * (len(points) - 3 * count))
                part_program("cut_triangles.comp").run((count + 63) // 64)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                return np.frombuffer(result.read(), dtype="i4").reshape(-1, 3)

        def lift(vertices, xy, ground, owner, tolerance):
            with _buffers(ctx) as bind:
                bind(0, data=np.ascontiguousarray(xy))
                bind(1, data=np.ascontiguousarray(ground))
                bind(2, data=np.ascontiguousarray(owner, dtype="u4"))
                result = bind(3, reserve=vertices.nbytes)
                shader = part_program("lift_triangles.comp")
                shader["tolerance"].value = tolerance
                shader.run((len(owner) + 127) // 128)
                ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
                result.read_into(vertices)

        token = lift_kernel.set(lift)
        resources.callback(lift_kernel.reset, token)
        token = triangle_kernel.set(triangles)
        resources.callback(triangle_kernel.reset, token)
        token = successor_kernel.set(successors)
        resources.callback(successor_kernel.reset, token)
        token = simple_ring_kernel.set(simple_rings)
        resources.callback(simple_ring_kernel.reset, token)
        token = point_distance_kernel.set(distances)
        resources.callback(point_distance_kernel.reset, token)
        token = surface_part_kernel.set(classify)
        resources.callback(surface_part_kernel.reset, token)
        token = segment_grid.set(grid)
        resources.callback(segment_grid.reset, token)
        yield


def _build(ctx, shader, bind, segments, parent_count, sample_count):
    # Point queries have a bounded radius. Smaller cells reduce repeated
    # visits to dense clusters. Keep long cuts on the coarser grid.
    side = max(1, int((1.0 if sample_count else 0.5) * np.sqrt(len(segments))))
    x, y = segments.reshape(-1, 2).T
    origin = np.array([x.min(), y.min()])
    upper = np.array([x.max(), y.max()])
    span = upper - origin
    parents = parent_count > 0
    shader["reach"].value = 0.0
    shader["origin"].value = tuple(origin)
    shader["upper"].value = tuple(upper)
    shader["scale"].value = tuple(side / np.maximum(span, 1e-6))
    shader["side"].value = side
    # Spread long segment envelopes over eight lanes during insertion.
    build_shift = 0 if parents else 3
    shader["laneShift"].value = build_shift
    shader["parents"].value = parents
    shader["build"].value = True
    shader["contacts"].value = False
    shader["faces"].value = False
    shader["indexed"].value = False
    edges = bind(0, data=segments)
    bind(1, data=np.zeros(2 + side**2, dtype="u4"))
    bind(2, reserve=8 * 24 * len(segments))
    edges.bind_to_storage_buffer(3)
    edges.bind_to_storage_buffer(6)
    edges.bind_to_storage_buffer(7)
    # Fixed-size point queries return one signed owner per point directly
    # after the status words. Variable pair lists need their count first.
    points = parent_count or sample_count
    if points:
        edges.bind_to_storage_buffer(4)
        state = bind(5, reserve=12 + 4 * points)
    else:
        capacity = min(1 << 22, max(1 << 18, 16 * len(segments)))
        matches = bind(4, reserve=8 * capacity)
        state = bind(5, data=bytes(12))
    first_query = True
    shader.run(((len(segments) << build_shift) + 127) // 128)
    ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)

    def query(
        boxes=None, *ends, faces=False, all_faces=False, triangles=None, reach=0., unique_edge=False, edge_owners=None,
        snap_scale=0.,
    ):
        # Without external queries the resident segments are both operands.
        self_pairs = boxes is None
        if self_pairs:
            boxes = segments
        if boxes.nbytes > 128 << 20 or bool(sample_count) != (reach > 0):
            return None
        if points and (boxes.shape != (points, 2) or triangles is not None):
            return None
        shader["snapScale"].value = snap_scale
        shader["reach"].value = reach
        faces = faces or all_faces
        shader["faces"].value = faces
        shader["allFaces"].value = all_faces
        shader["contacts"].value = bool(ends)
        shader["indexed"].value = triangles is not None
        count = len(boxes)
        if triangles is not None:
            bind(7, data=np.ascontiguousarray(triangles, dtype="u4"))
            count = len(triangles)
        shader["ownerOnly"].value = edge_owners is not None
        if edge_owners is not None:
            if (
                not sample_count or triangles is not None or edge_owners.shape != (len(segments),)
                or edge_owners.dtype.kind not in "iu" or edge_owners.min() < 0
                or edge_owners.max() > np.iinfo(np.uint32).max
            ):
                return None
            bind(7, data=np.ascontiguousarray(edge_owners, dtype="u4"))
        if ends:
            bind(6, data=np.column_stack(ends).astype("u4"))
        if self_pairs:
            edges.bind_to_storage_buffer(3)
        else:
            bind(3, data=boxes)
        shader["selfPairs"].value = self_pairs
        shader["uniqueEdge"].value = unique_edge
        # The build dispatch initialized the first query. Later pair lists
        # use a fresh short counter instead of rewriting a GPU-owned buffer.
        nonlocal first_query, state
        if not first_query:
            if points:
                state.write(bytes(12))
            else:
                state = bind(5, data=bytes(12))
        first_query = False
        shader["build"].value = False
        # Four lanes share wide segment queries. Short cuts leave most of an
        # eight-lane group idle. Point and face queries keep one lane each.
        shift = 0 if parents or sample_count or faces or ends else 2
        shader["laneShift"].value = shift
        shader.run(((count << shift) + 127) // 128)
        ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT | moderngl.SHADER_STORAGE_BARRIER_BIT)
        if points:
            values = np.frombuffer(state.read(12 + 4 * points), dtype="i4")
            return None if values[1] else values[3:]
        count, failed = np.frombuffer(state.read(8), dtype="u4")
        if failed:
            return None
        data = matches.read(8 * int(count)) if count else b""
        pairs = np.frombuffer(data, dtype="u4").reshape(-1, 2).T
        if snap_scale:
            rows, ids = pairs
            return rows & 0x7fffffff, ids, rows >= 0x80000000
        return pairs

    return query


def _point_distances(ctx, shader, points, xy, reach):
    """Grid the fixed samples once and query a bounded neighbourhood per receiver."""
    if (
        not (8192 <= len(xy) <= 1 << 22 and 8192 <= len(points) <= 1 << 22)
        or xy.shape[1:] != (2,) or points.shape[1:] != (2,) or not 0 < reach < np.inf
    ):
        return None
    side = int(np.sqrt(len(points)) / 3)
    x, y = points.T
    origin = np.array([x.min(), y.min()])
    upper = np.array([x.max(), y.max()])
    span = upper - origin
    scale = side / np.maximum(span, 1e-6)
    if not np.isfinite(span).all() or not np.isfinite(xy).all() or np.any(scale * reach > 16):
        return None
    shader["origin"].value = tuple(origin)
    shader["upper"].value = tuple(upper)
    shader["scale"].value = tuple(scale)
    shader["side"].value = side
    # Expand only the cell search. Match the tree's strict squared cutoff below.
    shader["reach"].value = reach * (1 + 1e-12)
    with _buffers(ctx) as bind:
        bind(0, data=np.ascontiguousarray(points, dtype=float))
        bind(1, data=np.zeros(side**2, dtype="u4"))
        bind(2, reserve=4 * len(points))
        bind(3, data=np.ascontiguousarray(xy, dtype=float))
        output = bind(4, reserve=8 * len(xy))
        shader["build"].value = True
        shader.run((len(points) + 127) // 128)
        ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
        shader["build"].value = False
        shader.run((len(xy) + 127) // 128)
        ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
        squared = np.frombuffer(output.read(), dtype=float)
    if np.any(squared < 0):
        return None
    return np.sqrt(squared, where=squared < reach * reach, out=np.full(len(xy), np.inf))
