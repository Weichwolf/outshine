"""Check a private hall lining and guard spans on the emitted triangles."""

import numpy as np
import shapely

from outshine.architecture.transport.stair_guards import (
    COMPACT_POST_WIDTH_M,
    HANDRAIL_HEIGHT_M,
)
from outshine.architecture.transport.tunnel_guards import (
    RAMP_GUARD_OFFSET_M,
    RETAINING_GUARD_DROP_M,
)
from outshine.architecture.transport.walk_clearance import (
    WALK_FINISH_ALLOWANCE_M,
    WALK_HEADROOM_M,
)
from outshine.geometry.face_windows import box_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import WALK_MATERIALS

from .station_contacts import transfer_obstructions

TOL = CONTACT_TOLERANCE_M


def _section(surface, origin, along, distance, tolerance):
    """Project only faces in the specified lateral strip into run and height."""
    if surface is None:
        return shapely.Polygon()
    v, f = surface
    delta = v[:, :2] - origin
    offset = delta @ (along[::-1] * [-1, 1])
    inside = np.abs(offset - distance) <= tolerance
    panels = np.c_[delta @ along, v[:, 2]][f[inside[f].all(axis=1)]]
    triangles = shapely.polygons(panels)
    return shapely.union_all(triangles[shapely.area(triangles) > TOL**2])


def _closed_side(meshes, side, edge, outward):
    if not len(side.crest):
        return True
    origin = edge[0]
    along = edge[-1] - origin
    along /= np.linalg.norm(along)
    walls = _section(meshes.get("station wall panel"), origin, along, 0, TOL)
    run = (side.crest[:, :, :2] - origin) @ along
    high = np.stack((run, side.crest[:, :, 2]), axis=2)
    low = np.stack((run, side.tread[:, :, 2]), axis=2)
    spans = shapely.polygons(np.concatenate((high, low[:, ::-1]), axis=1))
    if not shapely.covers(walls.buffer(TOL), spans[shapely.area(spans) > TOL**2]).all():
        return False

    # Check continuous rail coverage even if one end of a sloping panel
    # falls below the drop threshold. A post alone cannot close a span.
    gaps = high[:, :, 1] - low[:, :, 1] - RETAINING_GUARD_DROP_M
    exposed = gaps.max(axis=1) >= 0
    if not exposed.any():
        return True
    rails = _section(
        meshes.get("painted iron"),
        origin,
        along,
        outward * RAMP_GUARD_OFFSET_M,
        COMPACT_POST_WIDTH_M / 2 + TOL,
    )
    protected = rails.buffer(TOL)
    for segment, drop in zip(high[exposed], gaps[exposed], strict=True):
        if drop.min() < 0:
            fraction = drop[0] / (drop[0] - drop[1])
            segment[drop < 0] = segment[0] + fraction * (segment[1] - segment[0])
        required = shapely.LineString(segment + [0, HANDRAIL_HEIGHT_M])
        if required.length > TOL and not protected.covers(required):
            return False
    return True


def verified_enclosure(meshes, floor, ceiling, stair, sides, platform, lights=()):
    cap = meshes.get("station passage ceiling")
    if cap is None:
        return False
    v, f = cap
    flat = np.all(abs(v[f, 2] - ceiling) <= TOL, axis=1)
    cover = shapely.union_all(shapely.polygons(v[f[flat], :2]))
    if bool(lights) != (TUNNEL_LIGHT_LENS in meshes):
        return False
    if lights:
        v, f = meshes[TUNNEL_LIGHT_LENS]
        if not np.all(abs(v[f, 2] - ceiling) <= TOL):
            return False
        panels = shapely.polygons(v[f, :2])
        lenses = shapely.union_all(panels)
        if (
            cover.intersection(lenses).area > TOL**2
            or shapely.area(panels).sum() - lenses.area > TOL**2
            or not floor.buffer(TOL).covers(lenses)
        ):
            return False
        # Each connected diffuser must serve exactly one light.
        parts = shapely.get_parts(lenses)
        if len(parts) != len(lights):
            return False
        centres = shapely.points([light.position[:2] for light in lights])
        matches = shapely.STRtree(parts).query(centres, predicate="within")
        if any(len(np.unique(indices)) != len(lights) for indices in matches):
            return False
        cover = cover.union(lenses)
    if not cover.buffer(TOL).covers(floor):
        return False
    if len(sides) != 2:
        return False
    for i, side in enumerate(sides):
        edge = stair.sections[:, i]
        expected = shapely.LineString(edge).intersection(platform.footprint)
        if expected.length > TOL:
            actual = shapely.linestrings(side.crest[:, :, :2])
            if not shapely.union_all(actual).buffer(TOL).covers(expected):
                return False
        if not _closed_side(meshes, side, edge, 2 * i - 1):
            return False
    return True


def retained_walk_clearance(enclosure, meshes, ground_faces):
    """Sweep from the unchanged public walks back towards the new lining."""
    points = np.vstack([v for v, f in enclosure.values() if len(f)])
    low = points.min(axis=0) - [0, 0, WALK_HEADROOM_M]
    high = points.max(axis=0)
    for name in WALK_MATERIALS:
        for span in ground_faces.get(name, ()):
            if name not in meshes:
                return False
            v, f = meshes[name]
            faces = box_faces(v, f[span], low, high)
            if not len(faces):
                continue
            cells = v[faces]
            area = shapely.area(shapely.polygons(cells[:, :, :2]))
            floor = cells[area > TOL**2] + [0, 0, WALK_FINISH_ALLOWANCE_M]
            if transfer_obstructions(
                enclosure, floor, WALK_HEADROOM_M - WALK_FINISH_ALLOWANCE_M
            ):
                return False
    return True
