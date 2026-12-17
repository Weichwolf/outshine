"""Keep daylight under raised walks where the original grade can drain."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import cut_terrain

from .viaduct_excavation import pavement_excavation


@dataclass(frozen=True, slots=True)
class PassageDeck:
    opening: shapely.Geometry
    soffit: Mesh
    drainage_floor: Mesh


def passage_deck(plan, ground, *, thickness_m, clearance_m):
    """Separate the lower drainage surface from the walking surface."""
    if (
        not np.isfinite([thickness_m, clearance_m]).all()
        or min(thickness_m, clearance_m) <= 0
    ):
        raise ValueError("positive deck thickness and clearance required")
    walks = (plan, *plan.side_returns)
    area = shapely.union_all([walk.footprint for walk in walks], grid_size=1e-7)
    triangles = np.concatenate(
        [walk.floor.vertices[walk.floor.triangles] for walk in walks]
    )
    floor = Mesh(
        triangles.reshape(-1, 3), np.arange(triangles.size // 3).reshape(-1, 3)
    )
    # The intersection of two planar triangles has affine headroom. Retain
    # only connected components reaching the perimeter along a real opening.
    gap = thickness_m + clearance_m
    under = pavement_excavation(
        ground, floor.vertices, floor.triangles, area, contact_margin_m=-gap
    )
    blocked = pavement_excavation(
        floor, ground.vertices, ground.triangles, area, contact_margin_m=gap
    )
    under = under.difference(blocked, grid_size=1e-7)
    radius = clearance_m / 2
    mouths = area.boundary.buffer(radius + CONTACT_TOLERANCE_M)
    usable = [
        core
        for core in polygons(under.buffer(-radius))
        if core.exterior.intersection(mouths).length >= clearance_m
    ]
    opening = shapely.union_all(usable).buffer(radius).intersection(under)
    if opening.is_empty:
        return None
    panels = shapely.polygons(triangles[:, :, :2])
    cells = shapely.intersection(panels, opening)
    v, f = project_triangles(cells, triangles)
    v[:, 2] -= thickness_m
    soffit = Mesh(v, f[:, ::-1])
    land, soil = cut_terrain(
        ground.vertices, ground.triangles, area.difference(opening)
    )
    path, paving = cut_terrain(floor.vertices, floor.triangles, opening)
    drainage = Mesh(np.vstack((land, path)), np.vstack((soil, paving + len(land))))
    return PassageDeck(opening, soffit, drainage)
