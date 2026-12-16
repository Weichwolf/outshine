"""Fit a shared terrain cut around vertically solved road pavements."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import partition_triangles, terrain_triangles

from .heights import fit_surface_heights
from .road_bridge_terrain import CONTACT_TOLERANCE_M
from .road_surface_constraints import contact_matrix


@dataclass(frozen=True, slots=True)
class RoadCut:
    footprint: shapely.Geometry
    soil: Mesh


def _soil_patch(ground, area, protection, *, breaks=()):
    candidates = ground.index.query(area, predicate="intersects")
    faces = terrain_triangles(ground.quads)[candidates]
    if not protection.is_empty:
        breaks = (*breaks, protection.boundary)
    parts = partition_triangles(
        ground.vertices,
        faces,
        np.zeros(len(faces), dtype=int),
        {0: "original", 1: "cut"},
        {1: area},
        breaks=breaks,
    )
    pieces = [
        vertices[triangles] for name, vertices, triangles in parts if name == "cut"
    ]
    if not pieces or not any(len(piece) for piece in pieces):
        return None
    xyz = np.concatenate(pieces).reshape(-1, 3)
    _, representatives, inverse = np.unique(
        xyz[:, :2].round(6), axis=0, return_index=True, return_inverse=True
    )
    vertices = xyz[representatives].copy()
    vertices[:, 2] = ground.height(vertices[:, :2])
    faces = inverse.reshape(-1, 3)
    offsets = np.diff(vertices[faces, :2], axis=1)
    valid = abs(np.linalg.det(offsets)) > 1e-8
    used, inverse = np.unique(faces[valid], return_inverse=True)
    faces = inverse.reshape(-1, 3)
    if not len(faces):
        return None
    vertices = vertices[used]
    outline = shapely.union_all(shapely.polygons(vertices[faces, :2]))
    if area.symmetric_difference(outline).area > area.length * CONTACT_TOLERANCE_M:
        return None
    return Mesh(vertices, faces)


def _seam_heights(soil, footprint, reserves, roads, pavements):
    xy = soil.vertices[:, :2]
    points = shapely.points(xy)
    fixed = shapely.dwithin(points, footprint.boundary, CONTACT_TOLERANCE_M)
    fixed |= shapely.dwithin(points, reserves, CONTACT_TOLERANCE_M)
    height = np.where(fixed, soil.vertices[:, 2], np.nan)
    for road, pavement in zip(roads, pavements, strict=True):
        seam = shapely.dwithin(points, road.boundary, CONTACT_TOLERANCE_M)
        if not seam.any():
            return None
        sampler = SurfaceSampler(
            pavement, xy_tolerance_m=CONTACT_TOLERANCE_M, height_tolerance_m=3e-6
        )
        levels = sampler.sample(xy[seam]).points_enu_m[:, 2]
        pinned = np.isfinite(height[seam])
        if not np.isfinite(levels).all() or np.any(
            abs(height[seam][pinned] - levels[pinned]) > 3e-6
        ):
            return None
        height[seam] = levels
    known = np.flatnonzero(np.isfinite(height))
    return dict(zip(known, height[known], strict=True))


def fit_road_cut(
    ground, pavements, *, reach_m, max_grade, protected=None, overhead=None
):
    if (
        not pavements
        or not np.isfinite([reach_m, max_grade]).all()
        or min(reach_m, max_grade) <= 0
    ):
        raise ValueError(
            "pavements and finite positive shoulder reach and grade required"
        )
    roads = tuple(
        shapely.union_all(shapely.polygons(mesh.vertices[mesh.triangles, :2]))
        for mesh in pavements
    )
    merged = shapely.union_all(roads)
    bounds = merged
    if overhead is not None:
        deck = shapely.union_all(
            shapely.polygons(overhead.vertices[overhead.triangles, :2])
        )
        bounds = merged.union(deck)
    footprint = bounds.buffer(reach_m, quad_segs=2)
    soil_area = footprint.difference(merged)
    if (
        not ground.extent.covers(footprint)
        or sum(road.area for road in roads) - merged.area > 1e-6
    ):
        return None
    reserves = (
        shapely.Polygon() if protected is None else protected.intersection(footprint)
    )
    if reserves.intersection(merged).area > merged.length * CONTACT_TOLERANCE_M:
        return None
    breaks = () if overhead is None else (deck.boundary,)
    prior = _soil_patch(ground, soil_area, reserves, breaks=breaks)
    if prior is None:
        return None
    fixed = _seam_heights(prior, footprint, reserves, roads, pavements)
    if fixed is None:
        return None
    ceiling = None
    if overhead is not None:
        xy, below, above = surface_overlay(prior, overhead, deck)
        if len(xy):
            ceiling = (
                contact_matrix(prior.vertices[:, :2], prior.triangles, below, xy),
                face_height(overhead, above, xy),
            )
    frames = np.broadcast_to(np.eye(2) / max_grade, (len(prior.triangles), 2, 2))
    fit = fit_surface_heights(
        prior, frames, fixed=fixed, ceiling=ceiling, area_weighted=True
    )
    return None if fit.mesh is None else RoadCut(footprint, fit.mesh)
