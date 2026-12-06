"""Support the transition from a covered tram contact rail into the open cut."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.mesh_members import circular_sweep, rectangular_member
from outshine.terrain.ground_surface import indexed_surface_elevations

from .tram_overhead import PORTAL_INSET_M

MAX_SPAN_M = 25.0
MAX_DRIFT_M = 0.18
REGISTRATION_RISE = 0.009
MAX_RISE_M = 0.60
WIRE_RADIUS_M = 0.008
WIRE_CHORD_ERROR_M = 0.001
CROSSARM_RISE_M = 0.35
POLE_SETBACK_M = 0.34
POLE_FOOT_RADIUS_M = 0.18


@dataclass(frozen=True, slots=True)
class Registration:
    stations: tuple
    contacts: np.ndarray
    poles: np.ndarray


def _registrations(rows, tracks, protected, floor, contact):
    mouth = shapely.LineString(rows[0, [0, -1], :2])
    outward = shapely.Point(rows[1, :, :2].mean(axis=0))
    routes, starts = [], []
    for track in tracks:
        cross = track.intersection(mouth)
        if cross.geom_type != "Point" or cross.is_empty:
            return (), ()
        at = track.project(cross)
        if track.interpolate(at - 1).distance(outward) < track.interpolate(
            at + 1
        ).distance(outward):
            track, at = shapely.reverse(track), track.length - at
        routes.append(track)
        starts.append(at)
    first = tuple(station - PORTAL_INSET_M - 0.08 for station in starts)
    if min(first) < 0:
        return (), ()
    xy = shapely.get_coordinates(shapely.line_interpolate_point(routes, first))
    initial = floor(xy) + contact
    if not np.isfinite(initial).all():
        return (), ()
    sites = [Registration(first, np.c_[xy, initial], np.empty((0, 2)))]
    for row in rows[1:]:
        edge = row[[0, -1]]
        across = edge[1, :2] - edge[0, :2]
        width = np.linalg.norm(across)
        if width <= 1e-6:
            continue
        across /= width
        poles = edge[:, :2] + POLE_SETBACK_M * across * np.array([[-1], [1]])
        if shapely.dwithin(shapely.points(poles), protected, POLE_FOOT_RADIUS_M).any():
            continue
        cross = shapely.intersection(routes, shapely.LineString(edge[:, :2]))
        if not ((shapely.get_type_id(cross) == 0) & ~shapely.is_empty(cross)).all():
            continue
        stations = tuple(shapely.line_locate_point(routes, cross))
        if np.any(np.asarray(stations) <= sites[-1].stations):
            continue
        xy = shapely.get_coordinates(cross)
        levels = floor(xy)
        if not np.isfinite(levels).all():
            continue
        lift = np.clip(REGISTRATION_RISE * np.subtract(stations, starts), 0, MAX_RISE_M)
        sites.append(Registration(stations, np.c_[xy, levels + contact + lift], poles))
    return routes, sites


def _span(routes, first, second, floor, contact):
    wires = []
    for axis, start, stop, a, b in zip(
        routes,
        first.stations,
        second.stations,
        first.contacts,
        second.contacts,
        strict=True,
    ):
        reach = stop - start
        if reach > MAX_SPAN_M:
            return ()
        course = substring(axis, start, stop)
        if course.hausdorff_distance(shapely.LineString((a[:2], b[:2]))) > MAX_DRIFT_M:
            return ()
        sag = 0.008 * (reach / MAX_SPAN_M) ** 2
        segments = max(1, int(np.ceil(np.sqrt(sag / WIRE_CHORD_ERROR_M))))
        nodes = np.linspace(0.0, 1.0, segments + 1)
        t = np.union1d(
            nodes, np.linspace(0.0, 1.0, max(3, int(np.ceil(reach / 0.25)) + 1))
        )
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(course, t, normalized=True)
        )
        profile = (1 - t[:, None]) * a + t[:, None] * b
        profile[:, 2] -= 4 * sag * t * (1 - t)
        offset = profile[:, 2] - floor(xy) - contact
        if (
            not np.isfinite(offset).all()
            or offset.min() < -WIRE_RADIUS_M
            or offset.max() > MAX_RISE_M + 0.025
        ):
            return ()
        wires.append(profile[np.searchsorted(t, nodes)])
    return tuple(wires)


def _fit_ramp(routes, sites, floor, contact):
    if len(sites) < 2:
        return []
    successor = {}
    for start in range(len(sites) - 2, -1, -1):
        for end in range(start + 1, len(sites)):
            if (
                max(np.subtract(sites[end].stations, sites[start].stations))
                > MAX_SPAN_M
            ):
                break
            if end != len(sites) - 1 and end not in successor:
                continue
            wires = _span(routes, sites[start], sites[end], floor, contact)
            if wires:
                successor[start] = end, wires
    spans = []
    current = 0
    while current in successor:
        current, wires = successor[current]
        spans.append((sites[current], wires))
    return spans


def _draw_registration(meshes, site, height):
    material = "painted bridge steel"
    a, b = site.poles
    cross = b - a
    normal = np.r_[cross[::-1] * [-1, 1], 0.0] / np.linalg.norm(cross)
    banks = height(site.poles)
    level = max(site.contacts[:, 2].max() + CROSSARM_RISE_M, banks.max() + 0.15)
    for point, bank in zip(site.poles, banks, strict=True):
        rectangular_member(
            meshes,
            np.r_[point, bank - 0.18],
            np.r_[point, level],
            normal,
            0.12,
            0.12,
            material,
        )
    rectangular_member(
        meshes, np.r_[a, level], np.r_[b, level], normal, 0.10, 0.12, material
    )
    for point in site.contacts:
        rectangular_member(
            meshes,
            point + [0, 0, WIRE_RADIUS_M],
            np.r_[point[:2], level],
            normal,
            0.047,
            0.047,
            "conductor insulator",
        )


def draw_tram_ramp_wires(meshes, tunnel, tracks, height, contact):
    if not tracks:
        return
    bore = tunnel.bore
    first, last = bore.lining or bore.covered
    floor = indexed_surface_elevations((bore.points.reshape(-1, 3), bore.faces))
    for rows in (bore.points[first::-1], bore.points[last:]):
        if len(rows) < 2:
            continue
        routes, sites = _registrations(
            rows, tracks, tunnel.guard_exclusion, floor, contact
        )
        for support, wires in _fit_ramp(routes, sites, floor, contact):
            _draw_registration(meshes, support, height)
            for wire in wires:
                direction = wire[-1, :2] - wire[0, :2]
                across = np.r_[direction[::-1] * [-1, 1], 0.0] / np.linalg.norm(
                    direction
                )
                circular_sweep(
                    meshes,
                    wire + [0, 0, WIRE_RADIUS_M],
                    across,
                    WIRE_RADIUS_M,
                    "contact wire",
                    sides=6,
                )
