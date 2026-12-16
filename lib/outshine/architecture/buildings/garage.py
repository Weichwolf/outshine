"""Seat a winding service drive between the road and an indoor parking deck."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.transport.bridges import slab_walls
from outshine.architecture.transport.drive_inlet import seat_inlet
from outshine.architecture.transport.drive_landing import DriveLanding, fit_landing
from outshine.architecture.transport.drive_profile import fit_drive_profile
from outshine.architecture.transport.drive_sweep import fits_drive, steer
from outshine.architecture.transport.parking_decks import AISLE_WIDTH_M
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.geometry.polygons import polygons

from .building_passages import VAULT_HEIGHT_M, VAULT_SLAB_M
from .interiors.entrance_lighting import passage_light_seats

PARAPET_HEIGHT_M = 1.10
PARAPET_WIDTH_M = 0.10
CLEAR_HEIGHT_M = 2.8
RAMP_WIDTH_M = AISLE_WIDTH_M + 0.10


@dataclass(frozen=True)
class Garage:
    slab: DriveLanding
    level: float
    ceiling: float | None
    piers: tuple
    guards: tuple
    lip: shapely.LineString


def fit_garage(form, road, crossings=()):
    drive = form.drive
    if drive is None or road is None or drive.legs[-1][1].get("brunnel"):
        return None
    exit_axis = drive.legs[-1][0]
    if not form.polygon.covers(exit_axis):
        return None
    axis = shapely.LineString(
        [
            drive.legs[0][0].coords[0],
            *(xy for leg, _ in drive.legs[:-1] for xy in leg.coords[1:]),
        ]
    )
    path = steer(axis)
    if path is None:
        return None
    profile = fit_drive_profile(
        axis, width=RAMP_WIDTH_M, rise=CLEAR_HEIGHT_M + VAULT_SLAB_M
    )
    if (
        profile is None
        or profile.peak_grade > GRADE_LIMITS["service"]
        or not fits_drive(path, profile)
    ):
        return None
    vertices, faces = map(np.asarray, road)
    if not len(faces):
        return None
    window = shapely.multipoints(
        profile.sections[: profile.lower_end + 1, :, :2].reshape(-1, 2)
    ).bounds
    hits = scan_window_faces(vertices, faces, window)
    other = (v[f[scan_window_faces(v, f, window)]] for v, f in crossings if len(f))
    inlet = seat_inlet(
        profile, vertices[faces[hits]], width=AISLE_WIDTH_M, crossings=other
    )
    if inlet is None:
        return None
    slab = fit_landing(
        form.polygon,
        profile,
        exit_axis,
        thickness=VAULT_SLAB_M,
        headroom=CLEAR_HEIGHT_M,
        inlet=inlet,
    )
    if slab is None:
        return None
    panels = slab.vertices[slab.triangles[: slab.surface_faces]]
    delta = panels[:, 1:] - panels[:, :1]
    normals = np.cross(delta[:, 0], delta[:, 1])
    if np.any(
        np.linalg.norm(normals[:, :2], axis=1) > GRADE_LIMITS["service"] * normals[:, 2]
    ):
        return None
    level = float(slab.vertices[:, 2].max())
    if level - VAULT_SLAB_M <= form.bottom:
        return None
    ceiling = level + VAULT_HEIGHT_M
    if ceiling + VAULT_SLAB_M > form.top:
        if level + PARAPET_HEIGHT_M > form.top:
            return None
        ceiling = None
    piers = tuple(
        part for pier in form.piers for part in polygons(pier.difference(slab.well))
    )
    lip = shapely.LineString(profile.sections[profile.upper_start, :, :2])
    rim = slab.deck.boundary.difference(lip)
    parapet = rim.buffer(
        PARAPET_WIDTH_M, cap_style="flat", join_style="mitre"
    ).intersection(slab.deck)
    # Only the upper lip opens. At the lower end the car passes underneath.
    next_edge = profile.sections[profile.upper_start + 1, ::-1, :2]
    opening = shapely.Polygon(np.vstack([lip.coords, next_edge]))
    guards = tuple(polygons(parapet.difference(opening)))
    return Garage(slab, level, ceiling, piers, guards, lip)


def draw_deck(meshes, form, garage, lights):
    slab = garage.slab
    meshes.add("road", slab.vertices, slab.triangles[: slab.surface_faces])
    meshes.add(form.wall, slab.vertices, slab.triangles[slab.surface_faces :])

    def guard_top(xy):
        return np.full(len(xy), garage.level + PARAPET_HEIGHT_M)

    for guard in garage.guards:
        add_polygon_cap(meshes, form.wall, guard, guard_top)
        slab_walls(meshes, form.wall, guard, guard_top, PARAPET_HEIGHT_M)
    if garage.ceiling is not None:
        for area in polygons(form.corridor):
            add_polygon_cap(
                meshes, form.wall, area, lambda xy: garage.ceiling, underside=True
            )
    if lights is not None:
        passage = form.passages[0]
        lower = replace(
            passage, crown_m=garage.level - VAULT_SLAB_M, route=form.drive.legs[0][0]
        )
        lights.extend(passage_light_seats(lower, form.corridor.intersection(slab.deck)))
        if garage.ceiling is not None:
            upper = replace(passage, floor_m=garage.level, crown_m=garage.ceiling)
            lights.extend(passage_light_seats(upper, form.corridor))
