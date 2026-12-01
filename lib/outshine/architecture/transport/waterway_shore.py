"""Extract the water edge from the same triangles that form the open banks."""

from itertools import pairwise

import numpy as np

from outshine.materials.channel_bank import CHANNEL_BANK, MOISTURE_HEIGHT_M
from outshine.architecture.transport.road_tunnels import wall_panels

PANEL_FACES = np.array([[0, 1, 2], [0, 2, 3]])
WET_FACES = np.array([[0, 1, 2], [0, 2, 3], [0, 3, 4]])


def bank_sections(profile, ground, rim):
    for (a, b), (left, right) in zip(pairwise(profile), pairwise(rim), strict=True):
        t = np.r_[0.0, ground.end_breaks(left, right), 1.0]
        lower = a + t[:, None] * (b - a)
        upper_xy = left + t[:, None] * (right - left)
        lower[[0, -1]] = (a, b)
        upper_xy[[0, -1]] = (left, right)
        yield lower, np.c_[upper_xy, ground.heights(upper_xy)]


def _segments(points):
    return np.stack((points[:-1], points[1:]), axis=1)


def draw_bank(meshes, sections, *, reverse, ground=None, depth=0.0, wet=False):
    low = np.concatenate([_segments(lower) for lower, _ in sections])
    high = np.concatenate([_segments(upper) for _, upper in sections])
    bank = (np.linalg.norm(high[:, :, :2] - low[:, :, :2], axis=2) > 1e-6).any(axis=1)
    wall_panels(meshes, low[~bank], high[~bank], reverse=reverse)
    if not bank.any():
        return
    toe, crest = low[bank], high[bank]
    if wet:
        water_level = toe[:, :, 2:3] + depth
        toe = np.concatenate((toe, water_level), axis=2)
        crest = np.concatenate((crest, water_level), axis=2)
    faces = _soil_panels(toe, crest, ground, depth)
    points, indices = np.unique(
        faces.reshape(-1, faces.shape[-1]), axis=0, return_inverse=True
    )
    indices = indices.reshape(-1, 3)
    if reverse:
        indices = indices[:, ::-1]
    if not wet:
        meshes.add("ground", points, indices)
        return
    meshes.add(CHANNEL_BANK, points[:, :3], indices)
    meshes.surface_blends.setdefault(CHANNEL_BANK, []).extend(
        (1 - (points[:, 2] - points[:, 3]) / MOISTURE_HEIGHT_M).tolist()
    )


def _water_contacts(low, high, depth):
    height = high[:, :, 2] - low[:, :, 2]
    fraction = np.divide(depth, height, out=np.ones_like(height), where=height > depth)
    shore = low + fraction[:, :, None] * (high - low)
    diagonal = low[:, 0] + fraction[:, 1, None] * (high[:, 1] - low[:, 0])
    return shore, diagonal, fraction[:, 1]


def _normal(faces):
    faces = faces[..., :3]
    return np.cross(
        faces[..., 1, :] - faces[..., 0, :], faces[..., 2, :] - faces[..., 0, :]
    )


def _wet_faces(low, shore, diagonal):
    points = np.stack(
        (low[:, 0], low[:, 1], shore[:, 1], diagonal, shore[:, 0]), axis=1
    )
    return points[:, WET_FACES]


def _shoulder_rows(shore, crest, ground):
    offset = 2 / 3
    cross_section = crest - shore
    middle = shore + offset * cross_section
    linear = middle[..., 2].copy()
    terrain = ground.heights(middle[..., :2].reshape(-1, 2)).reshape(middle.shape[:-1])
    width = np.linalg.norm(cross_section[..., :2], axis=-1)
    blend = np.clip(width / np.maximum(cross_section[..., 2], 1e-6) - 1.0, 0, 1)
    influence = offset * offset * (3 - 2 * offset) * blend
    middle[..., 2] = np.clip(
        middle[..., 2] + influence * (terrain - middle[..., 2]),
        shore[..., 2],
        crest[..., 2],
    )
    rows = np.stack((shore, middle, crest), axis=2)
    return rows, linear, blend


def _shoulder_faces(rows):
    quads = np.stack(
        (rows[:, :-1, :-1], rows[:, 1:, :-1], rows[:, 1:, 1:], rows[:, :-1, 1:]),
        axis=-2,
    )
    return quads[..., PANEL_FACES, :].reshape(len(rows), -1, 3, rows.shape[-1])


def _soil_panels(low, high, ground, depth):
    original = np.concatenate((low, high[:, ::-1]), axis=1)[:, PANEL_FACES]
    fields = low.shape[-1]
    if ground is None:
        return original.reshape(-1, 3, fields)
    shore, diagonal, fraction = _water_contacts(low, high, depth)
    crest_middle = high[:, 0] + fraction[:, None] * (high[:, 1] - high[:, 0])
    waterline = np.stack((shore[:, 0], diagonal, shore[:, 1]), axis=1)
    crest = np.stack((high[:, 0], crest_middle, high[:, 1]), axis=1)
    rows, linear, blend = _shoulder_rows(waterline, crest, ground)
    wet = _wet_faces(low, shore, diagonal)
    refined = np.concatenate((wet, _shoulder_faces(rows)), axis=1)
    projected = _normal(original)[..., 2]
    old_area = projected.sum(axis=1)
    new_area = _normal(refined)[..., 2]
    valid = (np.sign(old_area)[:, None] * new_area >= -1e-10).all(axis=1)
    valid &= abs(new_area.sum(axis=1) - old_area) <= 1e-8
    valid &= (abs(projected) > 1e-10).all(axis=1)
    valid &= (blend[:, (0, 2)] > 0).any(axis=1)
    if not valid.any():
        return original.reshape(-1, 3, fields)
    if not valid.all():
        # Adjacent flat panels need the same elevations along their shared section.
        flat = {tuple(point) for point in low[~valid].reshape(-1, fields)}
        for side, row in enumerate((0, 2)):
            boundary = np.array([tuple(point) in flat for point in low[:, side]])
            rows[boundary, row, 1, 2] = linear[boundary, row]
        refined = np.concatenate((wet[valid], _shoulder_faces(rows[valid])), axis=1)
    refined = refined.reshape(-1, 3, fields)
    visible = np.linalg.norm(_normal(refined), axis=1) > 1e-10
    return np.concatenate((original[~valid].reshape(-1, 3, fields), refined[visible]))


def _wet_bank(lower, upper, depth, *, reverse):
    low, high = _segments(lower), _segments(upper)
    shore, diagonal, _ = _water_contacts(low, high, depth)
    faces = _wet_faces(low + [0, 0, depth], shore, diagonal).reshape(-1, 3, 3)
    visible = faces[abs(_normal(faces)[..., 2]) > 1e-10]
    return visible[:, ::-1] if reverse else visible


def draw_open_water(meshes, edges, depth):
    faces = []
    for (left, left_rim), (right, right_rim) in zip(*edges, strict=True):
        a = left + [0, 0, depth]
        b = right + [0, 0, depth]
        # Keep the floor's diagonal and insert every side vertex from the banks.
        faces.extend(
            (
                np.stack((a[:-1], a[1:], np.broadcast_to(b[-1], a[:-1].shape)), axis=1),
                np.stack((b[1:], b[:-1], np.broadcast_to(a[0], b[:-1].shape)), axis=1),
                _wet_bank(left, left_rim, depth, reverse=True),
                _wet_bank(right, right_rim, depth, reverse=False),
            )
        )
    points = np.concatenate(faces).reshape(-1, 3)
    meshes.add("water", points, np.arange(len(points)).reshape(-1, 3))
