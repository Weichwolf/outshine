"""Gravity drains from covered bank path shoulders through river banks."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import vertical_faces
from outshine.geometry.mesh_members import rectangular_member
from outshine.terrain.ground_surface import cut_terrain
from outshine.terrain.mesh_drainage import floor_drainage

from .bank_cycleways import RIDER_WIDTH_M

HALF = 0.07
HEIGHT = 2 * HALF
DROP = 0.22
FALL = 0.015
LIP = 0.18
WALL = 0.018
SLEEVE = 1.5
QUAD = np.array([[0, 1, 2], [2, 1, 3]])


@dataclass(frozen=True, slots=True)
class BankDrain:
    pit: np.ndarray
    bed: np.ndarray

    @property
    def opening(self):
        return shapely.Polygon(self.pit[[0, 1, 3, 2], :2])

    @property
    def floor(self):
        return np.vstack([pair.reshape(4, 3)[QUAD] for pair in _pairs(self.bed)])


def _pairs(points):
    return points[np.arange(len(points) - 1)[:, None] + [0, 1]]


def _normal(unit):
    return unit[..., ::-1] * [-1, 1]


def _routes(center, tangent, shore, width):
    # Try a direct discharge, then advance under the path before turning
    # towards the bank. Keep both sides of each mitre descending.
    for offset in (0, 1, -1, 2, -2, 3, -3, 4, -4):
        mid = center[:2] + offset * width * tangent
        line = shapely.shortest_line(shapely.Point(mid), shore)
        if line.length < width:
            continue
        bank = np.array(line.coords[1])
        end = (bank - mid) / line.length
        first = np.sign(offset) * tangent if offset else end
        if first @ end < -0.75:
            continue
        mouth = bank + LIP * end
        start = center[:2] + HALF * first
        pit = (
            center
            + np.c_[
                HALF
                * (
                    np.repeat([-1, 1], 2)[:, None] * first
                    + np.tile([-1, 1], 2)[:, None] * _normal(first)
                ),
                np.zeros(4),
            ]
        )
        if offset:
            axis = np.array([start, mid, mouth])
            directions = np.array([first, (first + end) / (1 + first @ end), end])
        else:
            axis = np.array([start, mouth])
            directions = np.array([first, end])
        stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(axis, axis=0), axis=1))]
        xy = axis[:, None] + HALF * _normal(directions)[:, None] * np.array([[-1], [1]])
        bed = np.empty((*xy.shape[:2], 3))
        bed[:, :, :2] = xy
        bed[:, :, 2] = center[2] - DROP - FALL * stations[:, None]
        yield BankDrain(pit, bed)


def _shoulders(ride, sink, water):
    p = ride.bore.points
    ids = np.arange(p.shape[0] * p.shape[1]).reshape(p.shape[:2])
    choices = []
    for row in np.unique(np.asarray(sink) // p.shape[1]):
        if not (0 < row < len(p) - 1 and np.isin(ids[row], sink).all()):
            continue
        for side in (0, -1):
            edge = p[row, side]
            inward = p[row, -1 - side] - edge
            width = np.linalg.norm(inward)
            shoulder = (width - RIDER_WIDTH_M) / 2
            if shoulder < 3 * HEIGHT / 2:
                continue
            center = edge + inward * (shoulder / 2 / width)
            tangent = p[row + 1, side, :2] - edge[:2]
            choices.append(
                (
                    water.distance(shapely.Point(center[:2])),
                    center,
                    tangent / np.linalg.norm(tangent),
                )
            )
    for _, center, tangent in sorted(choices, key=lambda item: item[0]):
        yield from _routes(center, tangent, water, ride.width)


def _outlet(drain, local, water):
    bed = drain.bed
    end = bed[-1].mean(axis=0)
    direction = end[:2] - bed[-2, :, :2].mean(axis=0)
    direction /= np.linalg.norm(direction)
    opening = shapely.LineString(bed[-1, :, :2])
    if not water.covers(opening) or not water.boundary.buffer(1e-5).covers(
        shapely.LineString(bed[-1, :, :2] - LIP * direction)
    ):
        return None
    # Only cut through soil or retaining panels within the outlet sleeve.
    # Keep underground works clear along the entire duct, including bends.
    cut = ClearanceCut(drain.floor, HEIGHT)
    window = shapely.LineString(
        [end[:2], end[:2] - (SLEEVE - HEIGHT) * direction]
    ).buffer(HEIGHT)
    shaft = ClearanceCut(drain.pit[QUAD] - [0, 0, DROP], DROP - 1e-5)
    if any(
        next(shaft.occupied_projections(t), None) is not None for t in local.values()
    ):
        return None
    walls = set()
    bank_strip = water.boundary.buffer(SLEEVE - LIP)
    for name, triangles in local.items():
        for piece in cut.occupied_projections(triangles):
            if (
                name not in ("ground", "retaining wall")
                or not window.covers(piece)
                or not bank_strip.covers(piece)
            ):
                return None
            walls.add(name)
    if not walls:
        return None
    wet = local["water"]
    under = shapely.intersects(shapely.polygons(wet[:, :, :2]), opening)
    if not under.any() or wet[under, :, 2].max() + HALF >= end[2]:
        return None
    return walls


def _quad(meshes, a, b, material="retaining wall", *, reverse=False):
    meshes.add(material, np.vstack((a, b)), QUAD[:, ::-1] if reverse else QUAD)


def _draw(meshes, drain, rim):
    base = drain.pit - [0, 0, DROP]
    up = np.array([0, 0, HEIGHT])
    _quad(meshes, base[:2], base[2:], reverse=True)
    for edge in ([0, 1], [2, 0], [1, 3], [3, 2]):
        low = base[edge]
        _quad(meshes, low + up if edge == [3, 2] else low, drain.pit[edge])
    # Close the small rise from the level grate to each sloping cut edge.
    vertical_faces(meshes, "retaining wall", rim, drain.pit[0, 2])
    # Keep the slotted inlet entirely in the shoulder.
    across = (base[1] - base[0]) / HEIGHT
    for t in np.linspace(0.08, 0.92, 7):
        a, b = drain.pit[:2] * (1 - t) + drain.pit[2:] * t - [0, 0, 0.008]
        rectangular_member(
            meshes, a, b, np.cross(across, [0, 0, 1]), 0.009, 0.016, "painted iron"
        )
    for pair in _pairs(drain.bed):
        _quad(meshes, *pair, reverse=True)
        _quad(meshes, *(pair + up))
        for side in (0, 1):
            edge = pair[:: 1 if side else -1, side]
            _quad(meshes, edge, edge + up)
    # A short sleeve projects beyond the bank.
    mouth = drain.bed[-1]
    axis = (mouth - drain.bed[-2]).mean(axis=0)
    axis /= np.linalg.norm(axis[:2])
    sideways = (mouth[1] - mouth[0]) / HEIGHT
    inside = np.vstack([mouth, mouth[::-1] + up])
    outside = inside + WALL * (
        np.array([-1, 1, 1, -1])[:, None] * sideways
        + np.array([-1, -1, 1, 1])[:, None] * [0, 0, 1]
    )
    for i in range(4):
        edge = [i, i - 1]
        _quad(meshes, inside[edge], outside[edge], "painted iron")
        _quad(meshes, outside[edge], outside[edge] - SLEEVE * axis, "painted iron")


def drain_bank_bore(meshes, ride):
    """Commit the inlets and shore cuts together only for a fully drained floor."""
    bore = ride.bore
    if bore is None or ride.drains or "water" not in meshes:
        return ride
    points = bore.points.reshape(-1, 3)
    ends = np.arange(len(points)).reshape(bore.points.shape[:2])[[0, -1]].ravel()
    sinks = floor_drainage(points, bore.faces, ends).sinks
    if not sinks or ride.bore_faces is None:
        return ride
    region = bore.footprint.buffer(bore.footprint.length / 2)
    bounds = region.bounds
    local = {}
    for name, (v, f) in meshes.items():
        if len(f) and len(ids := scan_window_faces(v, f, bounds)):
            local[name] = v[f[ids]]
    if "water" not in local:
        return ride
    cells = shapely.polygons(local["water"][:, :, :2])
    water = shapely.union_all(cells[shapely.area(cells) > 0])
    if water.is_empty:
        return ride
    paths = dict(ride.extended_routes())
    strip = paths["through"].buffer(RIDER_WIDTH_M / 2)
    chosen = []
    cuts = {}
    for sink in sinks:
        for drain in _shoulders(ride, sink, water):
            if not region.covers(shapely.MultiPoint(drain.bed.reshape(-1, 3)[:, :2])):
                continue
            if strip.intersects(drain.opening) or not bore.footprint.contains_properly(
                drain.opening
            ):
                continue
            if any(
                shapely.LineString(drain.bed.mean(axis=1)).dwithin(
                    shapely.LineString(other.bed.mean(axis=1)), 2 * HEIGHT
                )
                for other in chosen
            ):
                continue
            walls = _outlet(drain, local, water)
            if not walls:
                continue
            chosen.append(drain)
            for name in walls:
                cuts.setdefault(name, []).extend(drain.floor)
            break
        else:
            return ride

    floor = shapely.union_all([d.opening for d in chosen])
    v, f = meshes[ride.material]
    original = np.arange(len(f))[ride.bore_faces]
    if not np.array_equal(v[f[original]], points[bore.faces[:, ::-1]]):
        return ride
    verts, faces = cut_terrain(points, bore.faces[:, ::-1], floor)
    if len(faces) < len(original):
        return ride
    # Keep existing pavement indices stable for the other routes.
    f = f.copy()
    f[original] = faces[: len(original)] + len(v)
    extra = faces[len(original) :] + len(v)
    meshes[ride.material] = np.vstack((v, verts)), np.vstack((f, extra))
    indices = np.r_[original, np.arange(len(f), len(f) + len(extra))]
    for name, floors in cuts.items():
        meshes[name] = ClearanceCut(np.array(floors), HEIGHT).subtract(*meshes[name])
    edges = verts[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
    for drain in chosen:
        along = shapely.dwithin(
            shapely.linestrings(edges[:, :, :2]), drain.opening.boundary, 1e-7
        )
        rim = edges[along]
        border = drain.opening.boundary.buffer(1e-7)
        _draw(
            meshes,
            drain,
            rim[shapely.covers(border, shapely.linestrings(rim[:, :, :2]))],
        )
    meshes.pack()
    return replace(ride, bore_faces=indices, drains=tuple(chosen))
