"""Resident geometry ranges for the overlap between a moving eye and its capture."""

from dataclasses import dataclass
from math import ceil

import numpy as np

from .view_instances import PART_CORNERS, part_bounds


def _near(centres, half, eye, radius):
    d = np.maximum(0., np.abs(centres - eye) - half)
    return np.einsum("ij,ij->i", d, d) <= radius**2


def _groups(centres, half, side):
    # Sort once. Keep adjacent cells in runs so that a turn changes only
    # the instance offsets and counts, never the contents of the buffers.
    cells = np.floor(centres / side).astype("i4")
    order = np.lexsort(cells.T)
    cuts = 1 + np.flatnonzero(np.any(np.diff(cells[order], axis=0), axis=1))
    first = np.r_[0, cuts]
    low = np.minimum.reduceat((centres - half)[order], first, axis=0)
    high = np.maximum.reduceat((centres + half)[order], first, axis=0)
    return order, first, (low + high) * .5, (high - low) * .5


@dataclass(slots=True)
class _Range:
    vao: object
    rows: object
    material: tuple
    first: int
    count: int
    instance: int
    instances: int


def _pieces(batch, mesh, origin, reach, own, ctx):
    """Emit boxes and intervals, using the original vertex and triangle streams."""
    if batch.fixed_box is not None:
        low, high = batch.fixed_box.T
        centres = ((low + high) * .5)[None]
        half = ((high - low) * .5)[None]
    elif batch.bounds is not None:
        centres, axes = batch.bounds
        half = np.abs(axes).sum(axis=1)
    else:
        # Small unique placements have no separate instance bounds.
        centres = origin[None]
        half = np.full((1, 3), reach)
    ids = np.flatnonzero(_near(centres, half, origin, reach))
    if not len(ids):
        return
    corners = batch.indices.size // 4
    if mesh is not None and corners > PART_CORNERS:
        centres, axes = part_bounds(mesh, batch.placements[ids])
        half = np.abs(axes).sum(axis=1)
        parts = ceil(corners / PART_CORNERS)
        for i in np.flatnonzero(_near(centres, half, origin, reach)):
            start = int(i % parts) * PART_CORNERS
            count = min(corners - start, PART_CORNERS)
            yield centres[i], half[i], batch.instances, start, count, int(ids[i // parts]), 1
        return
    if len(ids) == 1:
        i = ids[0]
        yield centres[i], half[i], batch.instances, 0, corners, int(i), 1
        return
    # Dense herb templates share one spatially ordered placement stream.
    order, first, centres, half = _groups(centres[ids], half[ids], reach / 16.)
    rows = own(ctx.buffer(batch.placements[ids[order]]))
    for i, count in enumerate(np.diff(first, append=len(ids))):
        yield centres[i], half[i], rows, 0, corners, int(first[i]), int(count)


class NearGeometry:
    """Cull static packets against both the actual eye and the capture cutout."""

    def __init__(self, ctx, resources, program, batches, meshes, material, origin, reach, radius, *, variants=None):
        self.origin = origin
        self.reach = reach
        self.mobile = radius > 0.
        self.program = program
        self.ranges = []
        self.bytes = 0

        def own(buffer):
            resources.callback(buffer.release)
            self.bytes += buffer.size
            return buffer

        bounds = []
        coarse, cells, distance = [], [], []
        for batch in batches:
            vao = None
            variant = variants.get(id(batch)) if variants else None
            for centre, half, rows, first, count, offset, number in _pieces(
                batch, None if variant else meshes.get(id(batch)), origin, reach + radius, own, ctx,
            ):
                if vao is None:
                    content = [(batch.points, "3f", "position")]
                    content.extend(attr for attr in batch.attributes if attr[2] == "vertexNormal")
                    vao = ctx.vertex_array(program, content, batch.indices)
                    resources.callback(vao.release)
                    surface = material(batch.name)
                    if variant:
                        vertices, faces, switch = variant
                        points = own(ctx.buffer(vertices))
                        indices = own(ctx.buffer(faces))
                        proxy = ctx.vertex_array(program, [(points, "3f", "position")], indices)
                        resources.callback(proxy.release)
                if variant:
                    cells.append(len(bounds))
                    distance.append(switch)
                    coarse.append(_Range(proxy, rows, surface, 0, faces.size, offset, number))
                bounds.append((centre, half))
                self.ranges.append(_Range(vao, rows, surface, first, count, offset, number))
        boxes = np.asarray(bounds, dtype="f4").reshape(-1, 2, 3)
        self.centres, self.half = (np.ascontiguousarray(x) for x in boxes.transpose(1, 0, 2))
        self.base = _near(self.centres, self.half, origin, reach)
        self.variants = None
        if cells:
            ids = np.asarray(cells)
            self.variants = (
                ids, self.centres[ids], self.half[ids], np.asarray(distance), len(bounds) + np.arange(len(cells)),
            )
            self.ranges.extend(coarse)
        self.offset = program["offsetAngle"].location
        self.scale = program["scale"].location

    def visible(self, clip, eye):
        planes = np.concatenate((clip[3] + clip[:2], clip[3] - clip[:2])).astype("f4")
        axes = planes[:, :3].T
        distance = self.centres @ axes + self.half @ np.abs(axes) + planes[:, 3]
        mask = self.base
        if self.mobile and eye is not self.origin:
            mask = mask | _near(self.centres, self.half, eye, self.reach)
        # Allow for shader rounding at cell and frustum boundaries.
        visible = mask & (distance.min(axis=1) >= -.001)
        if self.variants is None:
            return np.flatnonzero(visible)
        ids, centres, half, switch, coarse = self.variants
        # Both templates address the same sorted instance rows. Keep the
        # closest possible shoot in each cell detailed until it projects small.
        use_coarse = visible[ids] & ~_near(centres, half, eye, switch)
        visible[ids[use_coarse]] = False
        return np.concatenate((np.flatnonzero(visible), coarse[use_coarse]))

    def submit(self, clip, eye):
        selected = self.visible(clip, eye)
        triangles = draws = 0
        index = 0
        active = None
        while index < len(selected):
            item = self.ranges[selected[index]]
            count, instances = item.count, item.instances
            index += 1
            while index < len(selected):
                following = self.ranges[selected[index]]
                if following.vao is not item.vao:
                    break
                if instances == 1 and following.instance == item.instance and following.first == item.first + count:
                    count += following.count
                elif following.first == item.first and following.count == count and (
                    following.instance == item.instance + instances
                ):
                    instances += following.instances
                else:
                    break
                index += 1
            if active is not item.vao:
                active = item.vao
                self.program["material"].value, self.program["family"].value = item.material
            offset = item.instance * 20
            active.bind(self.offset, "f", item.rows, "4f", offset=offset, stride=20, divisor=1)
            active.bind(self.scale, "f", item.rows, "1f", offset=offset + 16, stride=20, divisor=1)
            active.render(vertices=count, first=item.first, instances=instances)
            triangles += count // 3 * instances
            draws += 1
        return draws, triangles
