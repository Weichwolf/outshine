from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.heights import HeightBudget, fit_surface_heights
from outshine.architecture.transport.passage_guards import DROP_M
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.retaining_contacts import (
    retaining_surface_contacts,
)
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround

FIT_BUDGET = HeightBudget(time_limit_s=1, max_vertices=1024, max_faces=2048)


@dataclass(frozen=True, slots=True)
class EntranceWalk:
    footprint: shapely.Polygon
    mesh: Mesh
    contact: shapely.LineString
    retaining: tuple
    courses: tuple = ()


def _contact_profiles(ground, edge):
    hits = ground.index.query(edge, "dwithin", CONTACT_TOLERANCE_M)
    return shapely.intersection(ground.index.geometries[hits], edge, grid_size=1e-6)


def fit_entrance_walk(
    area, landing, doorway, level, width, ground, walk, *, grade=MAXIMUM_GRADE
):
    tol = CONTACT_TOLERANCE_M
    nearby = walk.index.geometries[walk.index.query(area, "intersects")]
    if not len(nearby):
        return None
    pavement = shapely.union_all(nearby, grid_size=1e-6)
    footprint = area.difference(pavement, grid_size=1e-6)
    if footprint.geom_type != "Polygon" or not footprint.buffer(tol).covers(landing):
        return None
    contact = footprint.boundary.intersection(pavement.boundary, grid_size=1e-6)
    contact = shapely.line_merge(contact)
    if contact.geom_type != "LineString" or contact.length < width - tol:
        return None
    levels = walk.height_range(contact)
    run = contact.distance(landing)
    if levels is None or run * grade < max(abs(z - level) for z in levels):
        return None

    native_pieces = _contact_profiles(walk, contact)
    sections = shapely.get_parts(native_pieces)
    breaks = sections[shapely.get_type_id(sections) == 1]
    supported = True

    def prior(xy):
        nonlocal supported
        z = ground.heights(xy)
        missing = ~np.isfinite(z)
        supported = bool(
            shapely.dwithin(shapely.points(xy[missing]), landing, tol).all()
        )
        z[missing] = level
        return z

    surface = patch_mesh(
        footprint, prior, np.zeros(2), width / 2, breaks=(landing.boundary, *breaks)
    )
    if not supported:
        return None
    points = shapely.points(surface.vertices[:, :2])
    on_landing = np.flatnonzero(shapely.dwithin(points, landing, tol))
    on_contact = np.flatnonzero(shapely.dwithin(points, contact, tol))
    if len(on_landing) < 3 or len(on_contact) < 2:
        return None
    levels = walk.heights(surface.vertices[on_contact, :2])
    if not np.isfinite(levels).all():
        return None
    contact_levels = dict(zip(on_contact, levels, strict=True))
    landing_pins = dict.fromkeys(on_landing, level)
    frames = np.broadcast_to(np.eye(2) / grade, (len(surface.triangles), 2, 2))
    fit = fit_surface_heights(
        surface, frames, fixed=contact_levels | landing_pins, budget=FIT_BUDGET
    )
    if (
        fit.mesh is None
        and fit.report.get("reason") == "infeasible_contacts_or_grade_constraints"
    ):
        allowance = tol / 4
        ranges = {
            corner: (height - allowance, height + allowance)
            for corner, height in contact_levels.items()
            if corner not in landing_pins
        }
        fit = fit_surface_heights(
            surface, frames, fixed=landing_pins, ranges=ranges, budget=FIT_BUDGET
        )
    mesh = fit.mesh
    if mesh is None:
        return None
    fitted_ground = WallGround.from_triangles(mesh.vertices[mesh.triangles])
    points = shapely.get_coordinates(
        [*native_pieces, *_contact_profiles(fitted_ground, contact)]
    )
    levels = np.stack([fitted_ground.heights(points), walk.heights(points)])
    if (
        not len(points)
        or not np.isfinite(levels).all()
        or np.ptp(levels, axis=0).max() > tol
    ):
        return None
    open_edges = shapely.union_all([doorway, contact]).buffer(4 * tol)
    # Subdivided mesh edges may be a rounding step off the snapped footprint.
    rim = footprint.buffer(tol).difference(open_edges)
    retaining = retaining_surface_contacts(mesh, rim, ground.index, ground.heights)
    if retaining is None or np.any(abs(retaining[0][:, :, 2] - retaining[1]) >= DROP_M):
        return None
    return EntranceWalk(footprint, mesh, contact, retaining)
