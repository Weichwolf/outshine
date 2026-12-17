"""Construct the water-facing skin of a fitted retaining wall."""

import numpy as np

from outshine.geometry.geodesy import ecef, local_geography
from outshine.water.connected_water import OPEN_CHANNEL

# The back of each unit seats against the continuous water-contact mesh.
# Along the crest, dry ground lies to the left and the water to the right.
_FACES = np.array([
    [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6],
    [0, 3, 2], [0, 2, 1], [4, 5, 6], [4, 6, 7],
])

_COPING_FACES = np.vstack((
    _FACES[:8],
    [[4, 5, 8], [6, 7, 9], [8, 5, 6], [8, 6, 9], [4, 8, 9], [4, 9, 7]],
))
_COPING_DEPTH = 0.18
_COURSE_CLEARANCE = _COPING_DEPTH + 0.01

# Retain connected vertical columns through the film and splash zones.
_PLINTH_FRACTIONS = np.array([0., 0.12, 0.26, 0.46, 0.69, 1.])
_RING_OFFSETS = 4 * np.arange(len(_PLINTH_FRACTIONS) - 1)
_PLINTH_FACES = np.vstack((
    (_FACES[:6] + _RING_OFFSETS[:, None, None]).reshape(-1, 3),
    _FACES[6:8],
    _FACES[8:] + _RING_OFFSETS[-1],
))


def bank_construction(body, rise):
    if body.control is not None or body.water_class == "reservoir":
        return "concrete"
    if body.water_class in OPEN_CHANNEL:
        return "steel"
    if body.water_class == "pond" and rise <= 1.6:
        return "timber"
    if body.water_class in {"lake", "pond"} and rise <= 6.0:
        return "sandstone"
    return "concrete"


def _bays(stations, pitch, gap, phase=0.0):
    """Intersect a fixed joint grid with this edge, including partial end units."""
    a, b = stations / pitch + phase
    lo, hi = sorted((a, b))
    ids = np.arange(np.floor(lo), np.ceil(hi))
    ends = ids[:, None] + [gap / (2 * pitch), 1 - gap / (2 * pitch)]
    ends = (np.clip(ends, lo, hi) - a) / (b - a)
    ends.sort(axis=1)
    keep = np.diff(ends, axis=1)[:, 0] > 1e-6
    return ends[keep], ids[keep].astype(int)


def _under_coping(spans, clearance, height):
    """Cut the course at the full-height break and stop before a feather edge."""
    if clearance.min() >= height:
        return spans
    if clearance.max() < 0.02:
        return spans[:0]
    delta = clearance[1] - clearance[0]
    if clearance.min() < 0.02:
        end = (0.02 - clearance[0]) / delta
        spans = np.maximum(spans, end) if delta > 0 else np.minimum(spans, end)
        spans = spans[spans[:, 1] - spans[:, 0] > 1e-6]
    if clearance.max() > height:
        joint = (height - clearance[0]) / delta
        cut = (spans[:, 0] + 1e-6 < joint) & (joint < spans[:, 1] - 1e-6)
        if cut.any():
            spans = np.vstack((spans[~cut], np.minimum(spans[cut], joint), np.maximum(spans[cut], joint)))
    return spans


def _units(meshes, material, edge, normal, spans, lower, upper, depth, *, course=False):
    if course:
        spans = _under_coping(spans, edge[:, 2] - _COURSE_CLEARANCE - lower, upper[0] - lower[0])
    if not len(spans):
        return
    start, delta = edge[0], edge[1] - edge[0]
    xy = start[:2] + spans[..., None] * delta[:2]
    base = lower[0] + spans * (lower[1] - lower[0])
    cap = upper[0] + spans * (upper[1] - upper[0])
    if course:
        cap = np.minimum(cap, start[2] + spans * delta[2] - _COURSE_CLEARANCE)
    valid = (cap - base).min(axis=1) > 1e-5
    if not valid.any():
        return
    # Walk counterclockwise around the unit seen from above.
    xy = xy[valid][:, [0, 0, 1, 1]]
    xy[:, 1:3] += depth * normal
    bottom = np.dstack((xy, base[valid][:, [0, 0, 1, 1]]))
    top = np.dstack((xy, cap[valid][:, [0, 0, 1, 1]]))
    if material == "bank plinth":
        rise = (top - bottom)[:, None]
        rings = bottom[:, None] + _PLINTH_FRACTIONS[None, :, None, None] * rise
        points = rings.reshape(len(top), -1, 3)
        faces = _PLINTH_FACES
    elif material == "bank coping":
        # Shed water away from the path, then bevel the exposed arris.
        bevel = top[:, 1:3].copy()
        bevel[:, :, :2] -= normal * 0.018
        bevel[:, :, 2] -= 0.003
        top[:, 1:3, 2] -= 0.021
        points = np.concatenate((bottom, top, bevel), axis=1)
        faces = _COPING_FACES
    else:
        points = np.concatenate((bottom, top), axis=1)
        faces = _FACES
    faces = faces + points.shape[1] * np.arange(len(points))[:, None, None]
    meshes.add(material, points.reshape(-1, 3), faces.reshape(-1, 3))


def _piles(meshes, edge, level, normal, stations):
    pitch = 0.72
    a, b = stations / pitch
    ids = np.arange(np.ceil(min(a, b)), np.ceil(max(a, b)))
    t = (ids - a) / (b - a)
    if not len(t):
        return
    centres = edge[0] + t[:, None] * (edge[1] - edge[0])
    angle = np.arange(8) * np.pi / 4
    ring = np.column_stack((np.cos(angle), np.sin(angle))) * 0.095
    xy = centres[:, None, :2] + 0.105 * normal + ring
    foot = level[0] + t * (level[1] - level[0])
    z = np.stack((foot, centres[:, 2] - 0.02), axis=1)
    points = np.empty((len(t), 2, 8, 3))
    points[..., :2] = xy[:, None]
    points[..., 2] = z[..., None]
    i = np.arange(8)
    j = (i + 1) % 8
    sides = np.column_stack((i, j, j + 8, i, j + 8, i + 8)).reshape(-1, 3)
    lid = np.column_stack((np.full(6, 8), i[1:7] + 8, i[2:] + 8))
    faces = np.vstack((sides, lid)) + 16 * np.arange(len(t))[:, None, None]
    meshes.add("bank timber pile", points.reshape(-1, 3), faces.reshape(-1, 3))


def bank_wall_faces(meshes, source, body, tops, levels):
    if not len(tops):
        return
    lon, lat = local_geography(tops[:, :, :2].reshape(-1, 2), (source.lon, source.lat), source.metres).T
    # The dominant Earth-fixed component keeps the joint phase across
    # camera origins, tile cuts and the longitude wrap.
    world = ecef(lat, lon, 0).reshape(-1, 2, 3)
    for edge, level, coords in zip(tops, levels, world, strict=True):
        delta = edge[1, :2] - edge[0, :2]
        length = np.linalg.norm(delta)
        rise = edge[:, 2] - level
        if length < 1e-5 or rise.min() < 0.24:
            continue
        normal = delta[::-1] * [1, -1] / length
        stations = coords[:, np.argmax(abs(coords[1] - coords[0]))]
        kind = bank_construction(body, rise.mean())
        top = edge[:, 2]
        spans, _ = _bays(stations, 1.65, 0.012)
        coping = "bank timber" if kind == "timber" else "bank coping"
        _units(meshes, coping, edge, normal, spans, top - _COPING_DEPTH, top, 0.15)
        if kind == "steel":
            # Recessed pans and projecting flanges of the sheet piles.
            for phase, depth in ((0., 0.115), (0.5, 0.045)):
                pans, _ = _bays(stations, 0.56, 0.28, phase)
                _units(meshes, "bank steel", edge, normal, pans, level, top - _COPING_DEPTH, depth)
            continue
        if kind == "timber":
            _piles(meshes, edge, level, normal, stations)
        height, pitch, depth = {
            "sandstone": (0.42, 0.96, 0.10),
            "concrete": (1.8, 3.2, 0.085),
            "timber": (0.19, 2.88, 0.055),
        }[kind]
        foot = level
        if kind != "timber":
            # A broad splash course supports the projecting stone or panels.
            bays, _ = _bays(stations, 1.28, 0.014)
            foot = level + 0.39
            _units(meshes, "bank plinth", edge, normal, bays, level, foot, 0.135, course=True)
        for row in range(max(0, int(np.ceil((top - _COPING_DEPTH - foot).max() / height)))):
            bottom = foot + row * height
            upper = bottom + height - 0.014
            spans, ids = _bays(stations, pitch, 0.016, (row % 2) * 0.5 if kind == "sandstone" else 0.)
            if kind == "sandstone":
                warm = (ids * 37 + row * 13) % 11 < 4
                _units(
                    meshes, "bank sandstone ochre", edge, normal, spans[warm],
                    bottom, upper, depth, course=True,
                )
                spans = spans[~warm]
            _units(meshes, "bank " + kind, edge, normal, spans, bottom, upper, depth, course=True)
