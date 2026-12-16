"""Fit a walking strip and both turns between a car landing and a stair."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.transport.crossing_approaches import _bands
from outshine.architecture.transport.crossing_grades import clip_grade_cells
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.pavement_junction_fit import (
    JUNCTION_BUDGET,
    _crossing_lattice,
    fit_walk_grades,
)
from outshine.architecture.transport.pavement_links import LINK_SPACING_M
from outshine.architecture.transport.road_grade_contacts import pavement_seam_step
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import height_on_triangles, replace_terrain_patch
from outshine.terrain.wall_ground import WallGround

from .boarding_pads import MAXIMUM_CROSSFALL
from .station_exit import turn_bands, usable_turn
from .station_stops import DOOR_WIDTH_M

MAXIMUM_ADJUSTMENT_M = 0.05


def _peak_change(original, fitted):
    # Each difference is affine on the overlap of two triangles. Checking
    # only the new vertices can miss an old ridge cut by a new edge.
    before = original.vertices[original.triangles]
    after = fitted.vertices[fitted.triangles]
    new, old, pieces = clip_grade_cells(
        shapely.polygons(before[:, :, :2]), shapely.polygons(after[:, :, :2])
    )
    samples, owner = shapely.get_coordinates(pieces, return_index=True)
    if not len(samples):
        return np.inf
    xy = samples[:, None, :]
    return np.max(
        abs(
            height_on_triangles(xy, after[new[owner]])
            - height_on_triangles(xy, before[old[owner]])
        )
    )


def _fit(platform, landing, door, anchor, pavement, reserved, spacing):
    origin, ahead = np.asarray(landing.approach.coords)[:2]
    if np.linalg.norm(origin - landing.edge.mean(axis=0)) > CONTACT_TOLERANCE_M:
        return
    along = ahead - origin
    normal = anchor[:2] - door[:2]
    if min(np.linalg.norm(along), np.linalg.norm(normal)) <= CONTACT_TOLERANCE_M:
        return
    along /= np.linalg.norm(along)
    normal /= np.linalg.norm(normal)
    frame = np.stack([along, along[::-1] * [-1, 1]])

    def local(xy):
        return (xy - origin) @ frame.T

    def world(xy):
        return xy @ frame + origin

    axes = np.stack([normal, normal[::-1] * [-1, 1]]) @ frame.T
    contact = local(anchor[:2])
    half = DOOR_WIDTH_M / 2
    centre = contact + half * axes[0]
    pad = shapely.Polygon(
        centre + np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) @ axes * (half + 0.01)
    )
    radius = PASSAGE_WIDTH_M / 2 + 0.015
    pivot = np.array([landing.run, 0.0])
    if landing.run <= 2 * radius or np.linalg.norm(centre - pivot) <= 2 * radius:
        return
    entry = shapely.LineString([[radius + 0.045, 0], [2 * landing.run - 0.5, 0]])
    path = shapely.LineString([pivot, centre])
    bands = (*_bands(entry, radius), *_bands(path, radius), (pad, axes))
    disks = tuple(shapely.Point(point).buffer(radius) for point in (centre, pivot))
    # Leave a fixed strip along the stair and keep the entire lip intact.
    area = shapely.union_all(
        [entry.buffer(0.88), path.buffer(1.10), pad.buffer(0.12)], grid_size=1e-6
    )
    if area.area > JUNCTION_BUDGET.max_vertices * LINK_SPACING_M**2:
        return
    domain = shapely.transform(platform.footprint, local)
    _, south, east, north = area.bounds
    area = area.intersection(domain.buffer(-0.01)).intersection(
        shapely.box(0.01, south - 1, east + 1, north + 1)
    )
    if (
        area.geom_type != "Polygon"
        or area.interiors
        or not all(area.covers(region) for region, _ in bands)
    ):
        return
    patch = shapely.transform(area, world)
    if any(patch.intersects(other) for other in reserved):
        return
    vertices, faces = crop_triangles(*pavement, patch.buffer(1).bounds)
    vertices = vertices.copy()
    vertices[:, :2] = local(vertices[:, :2])
    panels = shapely.polygons(vertices[faces, :2])
    tol = CONTACT_TOLERANCE_M
    if not shapely.union_all(panels).buffer(tol).covers(area):
        return
    original = Mesh(vertices, faces)
    check = tuple((region.buffer(-0.007), axis) for region, axis in bands)
    turns = shapely.union_all(disks).buffer(-0.01)
    guide = shapely.LineString(world(np.array([contact, centre, pivot, [0, 0]])))
    if usable_turn(original, check, turns):
        return pavement, guide, patch, None

    # Cross two short cuts at the door so the grid has a pinned vertex there.
    cuts = [
        *(region.boundary for region, _ in bands),
        *(disk.boundary for disk in disks),
        shapely.LineString([contact, centre]),
        *(
            shapely.LineString([contact - 0.06 * axis, contact + 0.06 * axis])
            for axis in axes
        ),
    ]
    grid = _crossing_lattice(
        area, {"paving": (vertices, faces, panels)}, cuts, spacing, origin=pivot
    )
    if grid is None:
        return
    xy = grid.vertices[:, :2]
    pinned = np.linalg.norm(xy - contact, axis=1) < tol
    if not pinned.any():
        return
    fixed = (
        pinned
        | (xy[:, 0] < 0.5)
        | shapely.dwithin(shapely.points(xy), area.boundary, 2 * tol)
    )
    delta = fit_walk_grades(
        grid,
        area,
        (*bands, *(band for disk in disks for band in turn_bands(disk))),
        fixed,
        MAXIMUM_ADJUSTMENT_M,
        MAXIMUM_GRADE - 0.0002,
        MAXIMUM_CROSSFALL - 0.0002,
        surface_grade=MAXIMUM_GRADE - 0.0002,
        surface_frames=4,
        iteration_limited=True,
    )
    if delta is None:
        return
    levels = grid.vertices[:, 2] + delta
    fitted = Mesh(np.c_[xy, levels], grid.triangles)
    step = pavement_seam_step(original, fitted, area.boundary)
    if step is None or step > tol or not usable_turn(fitted, check, turns):
        return
    gradients = _face_gradients(xy, grid.triangles, levels)
    if np.max(np.linalg.norm(gradients, axis=1)) > MAXIMUM_GRADE:
        return
    if _peak_change(original, fitted) > MAXIMUM_ADJUSTMENT_M + tol:
        return
    points = np.c_[world(xy), levels]
    surface = WallGround.from_triangles(points[grid.triangles])
    if abs(surface.heights(anchor[None, :2])[0] - anchor[2]) > tol:
        return
    revised = replace_terrain_patch(*pavement, points, grid.triangles, footprint=patch)
    return revised, guide, patch, surface


def fit_boarding_walks(platform, vertices, faces):
    """Try the nearest doorway to each stair, preserving other contacts."""
    doors = [
        (door, point)
        for stop in platform.stops
        for door, point in zip(stop.doors, stop.landings, strict=True)
    ]
    pavement = vertices, faces
    if not doors or platform.end_ramp or platform.boarding_walks:
        return platform, pavement
    walks, surfaces, areas = [], [], []
    for landing in platform.landings:
        origin = landing.edge.mean(axis=0)
        door, anchor = min(doors, key=lambda pair: np.linalg.norm(pair[1][:2] - origin))
        reserved = [
            *(
                shapely.Point(point[:2]).buffer(1.5 * DOOR_WIDTH_M)
                for _, point in doors
                if point is not anchor
            ),
            *(
                shapely.LineString(other.edge).buffer(2 * other.run)
                for other in platform.landings
                if other is not landing
            ),
            *areas,
        ]
        for spacing in (LINK_SPACING_M, 0.75 * LINK_SPACING_M):
            result = _fit(platform, landing, door, anchor, pavement, reserved, spacing)
            if result is not None:
                break
        if result is None:
            continue
        pavement, guide, area, surface = result
        walks.append(guide)
        areas.append(area)
        if surface is not None:
            surfaces.append(surface)
    if walks:
        platform = replace(
            platform, boarding_walks=tuple(walks), walk_surfaces=tuple(surfaces)
        )
    return platform, pavement
