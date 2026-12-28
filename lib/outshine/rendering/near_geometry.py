"""Resident geometry ranges for the overlap between a moving eye and its capture."""

from dataclasses import dataclass
from itertools import pairwise
from math import ceil
from typing import NamedTuple

import numpy as np

from outshine.vegetation.blade_surface import blade_outline_faces

from .shoot_impostors import ShootImage
from .view_instances import PART_CORNERS, part_bounds, parts_in_window


def blade_material(name):
    return name == "foliage" or name.endswith(" leaves")


def cluster_leaves(vertices, faces):
    """Keep contiguous blade groups spatially compact in the shared vertex stream."""
    if faces.size <= PART_CORNERS:
        return vertices
    outline = blade_outline_faces(vertices, faces)
    if outline is faces or outline.size <= PART_CORNERS:
        return vertices
    # Intact blades have identical local connectivity. Move their vertices
    # together so all views and both index streams keep the same topology.
    centres = .5 * (vertices[outline[::4, 0]] + vertices[outline[3::4, 2]])
    scale = max(np.ptp(centres, axis=0).max(), 1.e-6)
    xyz = np.asarray((centres - centres.min(axis=0)) * (255. / scale), dtype="i4")
    morton = np.zeros(len(centres), dtype="i4")
    for bit in range(8):
        for axis in range(3):
            morton |= ((xyz[:, axis] >> bit) & 1) << (3 * bit + axis)
    order = np.argsort(morton, kind="stable")
    return vertices.reshape(len(centres), -1, 3)[order].reshape(-1, 3)


@dataclass(slots=True)
class _BladeLevel:
    indices: object
    corners: int
    span: float

    @classmethod
    def prepare(cls, ctx, own, mesh):
        vertices, faces = mesh
        outline = blade_outline_faces(vertices, faces)
        if outline is faces:
            return None
        axis = vertices[outline[3::4, 2]] - vertices[outline[::4, 0]]
        length = float(np.linalg.norm(axis, axis=1).max())
        return cls(own(ctx.buffer(outline)), faces.size // (len(outline) // 4), length)


def _distance_squared(centres, half, eye):
    d = np.maximum(0., np.abs(centres - eye) - half)
    return np.einsum("ij,ij->i", d, d)


def _near(centres, half, eye, radius):
    return _distance_squared(centres, half, eye) <= radius**2


def _magnified(origin, eye, ratio):
    """Sphere where |point - origin| >= ratio * |point - eye|, for ratio > 1."""
    offset = (eye - origin) / (ratio * ratio - 1.)
    return eye + offset, ratio * np.linalg.norm(offset)


def _cell_order(cells):
    """Follow a Hilbert curve on the ground, keeping each vertical stack together."""
    xy = cells[:, :2].astype(np.int64)
    xy -= xy.min(axis=0)
    x, y = xy.T
    key = np.zeros(len(x), dtype=np.int64)
    for bit in reversed(range(int(xy.max()).bit_length())):
        east, north = (x >> bit) & 1, (y >> bit) & 1
        key = 4 * key + ((3 * east) ^ north)
        # Rotate the two southern quadrants for the next pair of bits.
        south = north == 0
        flip = south & (east == 1)
        x, y = np.where(flip, ~x, x), np.where(flip, ~y, y)
        x, y = np.where(south, y, x), np.where(south, x, y)
    return np.lexsort((cells[:, 2], key))


def _groups(centres, half, side):
    # Sort once. Keep adjacent cells in runs so that a turn changes only
    # the instance offsets and counts, never the contents of the buffers.
    cells = np.floor(centres / side).astype("i4")
    order = _cell_order(cells)
    cuts = 1 + np.flatnonzero(np.any(np.diff(cells[order], axis=0), axis=1))
    first = np.r_[0, cuts]
    low = np.minimum.reduceat((centres - half)[order], first, axis=0)
    high = np.maximum.reduceat((centres + half)[order], first, axis=0)
    return order, first, (low + high) * .5, (high - low) * .5


class NearMaterial(NamedTuple):
    colour: tuple
    family: int
    detail: tuple | None = None

    def bind(self, program):
        program["material"].value = self.colour
        program["family"].value = self.family
        if self.detail:
            texture, values = self.detail
            texture.use(0)
            for name, value in values:
                program[name].value = value


@dataclass(slots=True)
class _Range:
    vao: object
    rows: object
    material: NearMaterial | None
    first: int
    count: int
    instance: int
    instances: int
    image: ShootImage | None = None


def _draw_boundaries(ranges):
    """A draw can extend along the index or the placement axis, never both."""
    split = {r.vao for r in ranges if r.first}

    def separate(a, b):
        if a.vao is not b.vao:
            return True
        if a.vao in split:
            return a.instance != b.instance or a.first + a.count != b.first
        return a.count != b.count or a.instance + a.instances != b.instance

    return np.fromiter((separate(a, b) for a, b in pairwise(ranges)), dtype=bool)


def _pieces(batch, mesh, corners, origin, reach, own, ctx, *, part=PART_CORNERS, window=None):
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
    if mesh is not None and corners > part:
        centres, axes = part_bounds(mesh, batch.placements[ids], part_corners=part)
        half = np.abs(axes).sum(axis=1)
        parts = ceil(corners / part)
        active = _near(centres, half, origin, reach)
        if window is not None and batch.fixed_box is not None and (
            np.any(low[:2] < window[0]) or np.any(high[:2] > window[1])
        ):
            active &= parts_in_window(mesh, window, part_corners=part)
        for i in np.flatnonzero(active):
            start = int(i % parts) * part
            count = min(corners - start, part)
            yield centres[i], half[i], batch.instances, start, count, int(ids[i // parts]), 1
        return
    if len(ids) == 1:
        i = ids[0]
        yield centres[i], half[i], batch.instances, 0, corners, int(i), 1
        return
    # Dense herb templates share one spatially ordered placement stream.
    # Cap cell width so an extended grass window does not promote whole stands.
    order, first, centres, half = _groups(centres[ids], half[ids], min(3., reach / 16.))
    rows = own(ctx.buffer(batch.placements[ids[order]]))
    for i, count in enumerate(np.diff(first, append=len(ids))):
        yield centres[i], half[i], rows, 0, corners, int(first[i]), int(count)


class NearGeometry:
    """Cull static packets against both the actual eye and the capture cutout."""

    def __init__(
        self, ctx, resources, program, batches, meshes, material, origin, reach, radius, *,
        variants=None, magnification=None, impostors=None, focal=None, window=None,
    ):
        self.origin = origin
        self.reach = reach
        self.mobile = radius > 0.
        self.magnification = magnification
        extent = reach + radius
        if magnification is not None:
            extent = max(reach, radius * magnification / (magnification - 1.))
        self.program = program
        self.impostors = impostors
        self.ranges = []
        self.bytes = 0

        def own(buffer):
            resources.callback(buffer.release)
            self.bytes += buffer.size
            return buffer

        bounds = []
        coarse, images, cells, distance = [], [], [], []
        outlines = {}
        for batch in batches:
            vao = None
            variant = variants.get(id(batch)) if variants else None
            mesh = None if variant else meshes.get(batch.indices)
            index_buffer = batch.indices
            blade = None
            part = PART_CORNERS
            if mesh is not None and focal and blade_material(batch.name):
                if index_buffer not in outlines:
                    outlines[index_buffer] = _BladeLevel.prepare(ctx, own, mesh)
                blade = outlines[index_buffer]
                if blade:
                    # Bound whole leaves in the original mesh. Each has 12 outline indices.
                    part = (PART_CORNERS // 12) * blade.corners
                    # Keep folds while a leaf spans more than 12 display pixels.
                    detail = blade.span * float(np.abs(batch.placements[:, 4]).max()) * focal / 12.
            for centre, half, rows, first, count, offset, number in _pieces(
                batch, mesh, index_buffer.size // 4, origin, extent, own, ctx, part=part, window=window,
            ):
                if vao is None:
                    content = [(batch.points, "3f", "position")]
                    content.extend(attr for attr in batch.attributes if attr[2] in program)
                    vao = ctx.vertex_array(program, content, index_buffer)
                    resources.callback(vao.release)
                    surface = material(batch) if material else None
                    if variant:
                        points = own(ctx.buffer(variant.vertices))
                        indices = own(ctx.buffer(variant.faces))
                        proxy = ctx.vertex_array(program, [(points, "3f", "position")], indices)
                        resources.callback(proxy.release)
                        image = impostors.capture(batch, variant.sphere)
                    elif blade:
                        proxy = ctx.vertex_array(program, content, blade.indices)
                        resources.callback(proxy.release)
                if variant:
                    cells.append(len(bounds))
                    distance.append((variant.detail_range, variant.image_range))
                    coarse.append(_Range(proxy, rows, surface, 0, variant.faces.size, offset, number))
                    images.append(_Range(image.vao, rows, surface, 0, 6, offset, number, image))
                elif blade:
                    cells.append(len(bounds))
                    distance.append((detail, np.inf))
                    start, size = first // blade.corners * 12, count // blade.corners * 12
                    coarse.append(_Range(proxy, rows, surface, start, size, offset, number))
                bounds.append((centre, half))
                self.ranges.append(_Range(vao, rows, surface, first, count, offset, number))
        # Store each component contiguously so each plane tests a whole
        # packet in one matrix product, including the projected half extent.
        self.boxes = np.ascontiguousarray(np.asarray(bounds, dtype="f4").reshape(-1, 6).T)
        self.centres, self.half = self.boxes[:3].T, self.boxes[3:].T
        self.base = _near(self.centres, self.half, origin, reach)
        self.variants = None
        if cells:
            ids = np.asarray(cells)
            switch = np.asarray(distance)
            # Only shoots have a third level. Keep all three streams in draw order.
            image_ids = len(bounds) + len(cells) - 1 + np.cumsum(np.isfinite(switch[:, 1]))
            self.variants = (
                ids, np.asfortranarray(self.centres[ids]), np.asfortranarray(self.half[ids]),
                switch**2, len(bounds) + np.arange(len(cells)), image_ids,
            )
            self.ranges.extend(coarse)
            self.ranges.extend(images)
        self.boundaries = _draw_boundaries(self.ranges)
        self.offset = program["offsetAngle"].location
        self.scale = program["scale"].location

    def visible(self, clip, eye):
        planes = np.concatenate((clip[3] + clip[:2], clip[3] - clip[:2])).astype("f4")
        axes = planes[:, :3]
        distance = np.hstack((axes, np.abs(axes))) @ self.boxes
        distance += planes[:, 3:4]
        mask = self.base
        if self.mobile and eye is not self.origin:
            centre, radius = (eye, self.reach) if self.magnification is None else _magnified(
                self.origin, eye, self.magnification,
            )
            mask = mask | _near(self.centres, self.half, centre, radius)
        # Allow for shader rounding at cell and frustum boundaries.
        visible = mask & (distance.min(axis=0) >= -.001)
        if self.variants is None:
            return np.flatnonzero(visible)
        ids, centres, half, thresholds_squared, coarse, images = self.variants
        # All three representations address the same sorted instance rows.
        # Use the closest point of the cell when testing projected size.
        squared = _distance_squared(centres, half, eye)
        use_coarse = visible[ids] & (squared > thresholds_squared[:, 0])
        use_image = use_coarse & (squared > thresholds_squared[:, 1])
        visible[ids[use_coarse]] = False
        return np.concatenate((
            np.flatnonzero(visible), coarse[use_coarse & ~use_image], images[use_image],
        ))

    def submit(self, clip, eye, *, selected=None):
        if selected is None:
            selected = self.visible(clip, eye)
        if not len(selected):
            return 0, 0
        # The visible IDs are sorted. Only a visibility gap can split a
        # precomputed run, so Python visits draw calls instead of all cells.
        cuts = np.flatnonzero(self.boundaries[selected[:-1]] | (np.diff(selected) != 1))
        starts = [int(selected[0]), *selected[cuts + 1].tolist()]
        ends = [*selected[cuts].tolist(), int(selected[-1])]
        triangles = 0
        active = material = image = None
        program, angle, scale = self.program, self.offset, self.scale
        for start, end in zip(starts, ends, strict=True):
            item, last = self.ranges[start], self.ranges[end]
            count = last.first + last.count - item.first
            instances = last.instance + last.instances - item.instance
            if item.image is not image:
                # Image ranges follow all mesh ranges in the sorted selection.
                if image is None:
                    program = self.impostors.program
                    program["viewProjection"].write(np.ascontiguousarray(clip.T, dtype="f4"))
                    program["eye"].value = tuple(eye)
                    angle, scale = program["offsetAngle"].location, program["scale"].location
                    material = None
                image = item.image
                self.impostors.bind(image)
            if material != item.material:
                material = item.material
                material.bind(program)
            if active is None or active.vao is not item.vao or active.instance != item.instance:
                active = item
                offset = item.instance * 20
                item.vao.bind(angle, "f", item.rows, "4f", offset=offset, stride=20, divisor=1)
                item.vao.bind(scale, "f", item.rows, "1f", offset=offset + 16, stride=20, divisor=1)
            item.vao.render(vertices=count, first=item.first, instances=instances)
            triangles += count // 3 * instances
        return len(starts), triangles
