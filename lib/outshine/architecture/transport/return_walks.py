"""Plan a folded walking surface between two movable transverse contacts."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .passage_pavement import MAXIMUM_GRADE
from .retaining_contacts import retaining_ground_contacts
from .stair_guards import COMPACT_POST_WIDTH_M
from .surface import _orient_surface, _sorted_boundary
from .tunnel_guards import RAMP_GUARD_OFFSET_M


@dataclass(frozen=True, slots=True)
class ReturnWalk:
    floor: Mesh
    footprint: shapely.Polygon
    course: shapely.LineString
    run_m: float
    setback_m: float


def _floor(origin, frame, panels, *, transverse=()):
    """Share vertices along every join, including the two landing gaps."""
    points = {}
    faces = []

    def add(corners):
        a, b, c, d = [points.setdefault(point, len(points)) for point in corners]
        faces.extend(((a, b, c), (a, c, d)))

    for left, right, bottom, top, low, high in panels:
        add(
            (
                (left, bottom, low),
                (right, bottom, high),
                (right, top, high),
                (left, top, low),
            )
        )
    for left, right, bottom, top, low, high in transverse:
        add(
            (
                (left, bottom, low),
                (right, bottom, low),
                (right, top, high),
                (left, top, high),
            )
        )
    xyz = np.array(list(points))
    xyz[:, :2] = origin + xyz[:, :2] @ frame
    triangles = np.array(faces)
    if np.linalg.det(frame) < 0:
        triangles = triangles[:, ::-1]
    return Mesh(xyz, triangles)


def return_walks(axis, levels, width, extent, blocked, *, clear=None):
    """Try both sides after the direct alignment has exhausted its run.

    The fork supplies the other half of the entrance landing. Keep both
    centre heights and reserve one full width for the transverse exit.
    The caller must still fit the approach profiles, cuts and protection.
    """
    start, end = np.asarray(axis.coords)
    bottom, top = levels
    length = axis.length
    if width <= 0 or not np.isfinite(levels).all():
        return
    rise = top - bottom
    if abs(rise) <= MAXIMUM_GRADE * length:
        return
    h = width / 2
    # Leave a strip for edge protection along each facing rim.
    gap = 2 * (RAMP_GUARD_OFFSET_M + COMPACT_POST_WIDTH_M)
    pitch = width + gap
    exit_start = length - width
    far = exit_start - pitch
    if far <= h:
        return
    # Each metre of setback adds a metre to each of the last two runs.
    base = 2 * far + exit_start - 3 * h
    setback = max(0.0, (abs(rise) / (MAXIMUM_GRADE - 0.0002) - base) / 2)
    near = h - setback
    run = base + 2 * setback
    first = bottom + rise * (far - h) / run
    second = top - rise * (exit_start - near) / run

    along = (end - start) / length
    across = along[::-1] * [-1, 1]
    # Shift the two returning flights together if the inside landing clips
    # another path. Only the level connectors lengthen, never the graded runs.
    for middle in (pitch, pitch + h):
        last = middle + pitch
        found = False
        for side in (across, -across):
            frame = np.array([along, side])
            # Split landing edges at flight rims so there are no hanging nodes.
            bands = [-h, h, middle - h, middle + h, last - h, last + h]
            panels = [
                (0, h, -h, h, bottom, bottom),
                (h, far, -h, h, bottom, first),
                (near, far, bands[2], bands[3], second, first),
                (near, exit_start, bands[4], bands[5], second, top),
            ]
            for x, y, i, j, z in (
                (far, far + width, 0, 3, first),
                (near - width, near, 2, 5, second),
                (exit_start, length, 0, 5, top),
            ):
                panels.extend((x, y, bands[k], bands[k + 1], z, z) for k in range(i, j))
            floor = _floor(start, frame, panels)
            footprint = shapely.union_all(
                shapely.polygons(floor.vertices[floor.triangles, :2])
            )
            if not extent.covers(footprint) or blocked.intersects(footprint):
                continue
            if clear is not None and not clear(footprint):
                continue
            found = True
            route = np.array(
                [
                    [0, 0],
                    [far + h, 0],
                    [far + h, middle],
                    [near - h, middle],
                    [near - h, last],
                    [exit_start + h, last],
                    [exit_start + h, 0],
                    [length, 0],
                ]
            )
            yield ReturnWalk(
                floor,
                footprint,
                shapely.LineString(start + route @ frame),
                run,
                setback,
            )
        if found:
            return


@dataclass(frozen=True, slots=True)
class TransverseReturn:
    floor: Mesh
    footprint: shapely.Polygon
    course: shapely.LineString
    run_m: float
    reach_m: float


def transverse_returns(axis, levels, width):
    """Use the shortest paired flights at this offset, preserving both levels."""
    start, end = np.asarray(axis.coords)
    bottom, top = levels
    if width <= 0 or not np.isfinite([width, bottom, top]).all():
        return
    length = axis.length
    rise = top - bottom
    half = width / 2
    pitch = width + 2 * (RAMP_GUARD_OFFSET_M + COMPACT_POST_WIDTH_M)
    # Two square landings at the base and the near half of the terminal pad.
    last = length - half
    exit_run = last - pitch - width
    if exit_run <= 0 or abs(rise) <= length * MAXIMUM_GRADE:
        return
    run = abs(rise) / (MAXIMUM_GRADE - 0.0002)
    flight = (run - exit_run) / 2
    far = half + flight
    crown = bottom + rise * flight / run
    shoulder = top - rise * exit_run / run
    panels = []
    for left, low, high in ((0, bottom, crown), (pitch, shoulder, crown)):
        panels.extend(
            [
                (-half, half, left, left + width, low, low),
                (half, far, left, left + width, low, high),
                (far, far + width, left, left + width, crown, crown),
            ]
        )
    panels.append((far, far + width, width, pitch, crown, crown))
    exit_panels = [
        (-half, half, pitch + width, last, shoulder, top),
        (-half, half, last, length + half, top, top),
    ]
    along = (end - start) / length
    normal = along[::-1] * [-1, 1]
    for side in (normal, -normal):
        frame = np.stack((side, along))
        floor = _floor(start, frame, panels, transverse=exit_panels)
        footprint = shapely.union_all(
            shapely.polygons(floor.vertices[floor.triangles, :2])
        )
        route = np.array(
            [
                [0, 0],
                [half, 0],
                [half, far + half],
                [pitch + half, far + half],
                [pitch + half, 0],
                [length, 0],
            ]
        )
        yield TransverseReturn(
            floor,
            footprint,
            shapely.LineString(start + route @ frame[::-1]),
            run,
            far + width,
        )


def return_walk_sides(plan, ground):
    """Seat each side independently, leaving both walking contacts open."""
    surface = plan.floor
    faces = _orient_surface(surface.vertices, surface.triangles)
    edges = surface.vertices[_sorted_boundary(faces)]
    ends = np.asarray(plan.course.coords)[[0, -1]]
    middle = edges[:, :, :2].mean(axis=1)
    openings = (
        np.linalg.norm(middle[:, None] - ends, axis=2) <= CONTACT_TOLERANCE_M
    ).any(axis=1)
    if openings.sum() != 2:
        return None
    index = shapely.STRtree(shapely.polygons(ground.vertices[ground.triangles, :2]))
    # A seam can need exterior knots on one edge and exact knots on
    # the next. Each edge must pass the same exterior height test.
    sides = []
    for edge in edges[~openings]:
        seated = retaining_ground_contacts(edge[None], ground, index)
        if seated is None:
            return None
        sides.append(seated)
    return tuple(np.concatenate(parts) for parts in zip(*sides, strict=True))
