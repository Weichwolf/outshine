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
_MAX_BATCH_UNITS = 4096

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
    low, high = sorted(clearance)
    if low >= height:
        return spans
    if high < 0.02:
        return spans[:0]
    delta = clearance[1] - clearance[0]
    if low < 0.02:
        end = (0.02 - clearance[0]) / delta
        spans = np.maximum(spans, end) if delta > 0 else np.minimum(spans, end)
        spans = spans[spans[:, 1] - spans[:, 0] > 1e-6]
    if high > height:
        joint = (height - clearance[0]) / delta
        cut = (spans[:, 0] + 1e-6 < joint) & (joint < spans[:, 1] - 1e-6)
        if cut.any():
            spans = np.vstack((spans[~cut], np.minimum(spans[cut], joint), np.maximum(spans[cut], joint)))
    return spans


def _emit_units(meshes, material, runs):
    """Expand fitted spans in edge and course order, sharing one indexed mesh."""
    edges, normals, spans, lower, upper, depths, courses = zip(*runs, strict=True)
    owner = np.repeat(np.arange(len(runs)), [len(part) for part in spans])
    spans = np.concatenate(spans)
    edges = np.asarray(edges)
    start = edges[owner, 0]
    delta = (edges[:, 1] - edges[:, 0])[owner]
    xy = start[:, None, :2] + spans[..., None] * delta[:, None, :2]

    def interpolate(ends):
        a, b = np.asarray(ends).T
        return a[owner, None] + spans * (b - a)[owner, None]

    base, cap = interpolate(lower), interpolate(upper)
    if any(courses):
        limit = start[:, 2, None] + spans * delta[:, 2, None] - _COURSE_CLEARANCE
        np.minimum(cap, limit, out=cap, where=np.asarray(courses)[owner, None])
    valid = (cap - base).min(axis=1) > 1e-5
    if not valid.any():
        return
    normal = np.asarray(normals)[owner[valid], None]
    depth = np.asarray(depths)[owner[valid], None, None]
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


def _emit_piles(meshes, runs):
    edges, normals, offsets, levels = zip(*runs, strict=True)
    owner = np.repeat(np.arange(len(runs)), [len(part) for part in offsets])
    t = np.concatenate(offsets)
    edges = np.asarray(edges)
    centres = edges[owner, 0] + t[:, None] * (edges[:, 1] - edges[:, 0])[owner]
    angle = np.arange(8) * np.pi / 4
    ring = np.column_stack((np.cos(angle), np.sin(angle))) * 0.095
    xy = centres[:, None, :2] + 0.105 * np.asarray(normals)[owner, None] + ring
    a, b = np.asarray(levels).T
    foot = a[owner] + t * (b - a)[owner]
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
    pending = {}
    count = 0

    def flush():
        nonlocal count
        for material, runs in pending.items():
            if material == "bank timber pile":
                _emit_piles(meshes, runs)
            else:
                _emit_units(meshes, material, runs)
        pending.clear()
        count = 0

    def queue(material, spans, *profile):
        nonlocal count
        for start in range(0, len(spans), _MAX_BATCH_UNITS):
            part = spans[start:start + _MAX_BATCH_UNITS]
            if count + len(part) > _MAX_BATCH_UNITS:
                flush()
            count += len(part)
            pending.setdefault(material, []).append((edge, normal, part, *profile))

    def units(material, spans, lower, upper, depth, *, course=False):
        if course:
            spans = _under_coping(spans, top - _COURSE_CLEARANCE - lower, upper[0] - lower[0])
        queue(material, spans, lower, upper, depth, course)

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
        units(coping, spans, top - _COPING_DEPTH, top, 0.15)
        if kind == "steel":
            # Recessed pans and projecting flanges of the sheet piles.
            for phase, depth in ((0., 0.115), (0.5, 0.045)):
                pans, _ = _bays(stations, 0.56, 0.28, phase)
                units("bank steel", pans, level, top - _COPING_DEPTH, depth)
            continue
        if kind == "timber":
            a, b = stations / 0.72
            ids = np.arange(np.ceil(min(a, b)), np.ceil(max(a, b)))
            queue("bank timber pile", (ids - a) / (b - a), level)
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
            units("bank plinth", bays, level, foot, 0.135, course=True)
        # All courses share a joint grid except for alternating half stones.
        grids = {}
        for row in range(max(0, int(np.ceil((top - _COPING_DEPTH - foot).max() / height)))):
            bottom = foot + row * height
            upper = bottom + height - 0.014
            phase = (row % 2) * 0.5 if kind == "sandstone" else 0.
            if phase not in grids:
                grids[phase] = _bays(stations, pitch, 0.016, phase)
            spans, ids = grids[phase]
            if kind == "sandstone":
                warm = (ids * 37 + row * 13) % 11 < 4
                units("bank sandstone ochre", spans[warm], bottom, upper, depth, course=True)
                spans = spans[~warm]
            units("bank " + kind, spans, bottom, upper, depth, course=True)
    flush()
