"""Keep daylight under raised walks where the original grade can drain."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import cut_terrain

from .road_bridge_piers import fit_road_bridge_pier
from .supports import SupportVolumeBuilder
from .viaduct_excavation import pavement_excavation


@dataclass(frozen=True, slots=True)
class PassageDeck:
    opening: shapely.Geometry
    soffit: Mesh
    drainage_floor: Mesh
    thickness_m: float


def _drainage_opening(under, area, clearance_m):
    """Retain only connected gaps with a wide enough mouth at the perimeter."""
    radius = clearance_m / 2
    mouths = area.boundary.buffer(radius + CONTACT_TOLERANCE_M)
    cores = shapely.union_all(
        [
            core
            for core in polygons(under.buffer(-radius))
            if core.exterior.intersection(mouths).length >= clearance_m
        ]
    )
    # Mitred corners can reach a neighbouring crack. Only reopen gaps
    # connected to the retained cores, or the crack would need its own piers.
    restored = cores.buffer(radius, join_style="mitre").intersection(under)
    return shapely.union_all(
        [part for part in polygons(restored) if part.intersects(cores)]
    )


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
    opening = _drainage_opening(under, area, clearance_m)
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
    return PassageDeck(opening, soffit, drainage, thickness_m)


def _post_sites(area, spacing, inset, offset):
    for panel in polygons(area.buffer(-inset, join_style="mitre")):
        for edge in shapely.get_segments(panel.exterior):
            if edge.length < inset:
                continue
            count = int(np.ceil(edge.length / spacing))
            yield from shapely.line_interpolate_point(
                edge, (np.arange(count) + offset) / count, normalized=True
            )


def _bearing_surface(mesh):
    panels = shapely.polygons(mesh.vertices[mesh.triangles, :2])
    return Mesh(mesh.vertices, mesh.triangles[shapely.area(panels) > 0])


def passage_deck_piers(
    deck, area, ground, *, radius_m, spacing_m, inset_m, footing_m, reach_m, reserved
):
    """Fit whole contacts, then check reach within each separate opening."""
    dimensions = radius_m, spacing_m, inset_m, footing_m, reach_m
    if not np.isfinite(dimensions).all() or min(dimensions) <= 0 or inset_m <= radius_m:
        raise ValueError(
            "positive pier dimensions and an inset wider than the radius required"
        )
    outside = area.boundary.buffer(CONTACT_TOLERANCE_M)
    piers = []
    openings = list(polygons(deck.opening))
    gaps = [
        part.difference(part.boundary.difference(outside).buffer(reach_m))
        for part in openings
    ]
    missing = shapely.union_all(gaps)
    if missing.is_empty:
        return ()
    builder = SupportVolumeBuilder(
        _bearing_surface(ground), _bearing_surface(deck.soffit)
    )
    spans = shapely.STRtree(openings)
    for phase in (0, 0.5, 0.25, 0.75):
        sites = np.asarray(
            list(_post_sites(area, spacing_m, inset_m, phase)), dtype=object
        )
        feet = shapely.buffer(sites, radius_m, quad_segs=3)
        eligible = shapely.dwithin(missing, feet, reach_m) & ~shapely.intersects(
            reserved, feet
        )
        feet = feet[eligible]
        sites, owners = spans.query(feet, "covered_by")
        candidates = feet[sites]
        index = shapely.STRtree(candidates)
        taken = np.zeros(len(candidates), bool)
        for i, foot in enumerate(candidates):
            if taken[i]:
                continue
            owner = owners[i]
            if not gaps[owner].dwithin(foot, reach_m):
                continue
            pier = fit_road_bridge_pier(builder, foot, footing_m, CONTACT_TOLERANCE_M)
            if pier is not None:
                gaps[owner] = gaps[owner].difference(foot.buffer(reach_m))
                piers.append(pier)
                taken[index.query(foot, "intersects")] = True
        reserved = reserved.union(shapely.union_all([p.footprint for p in piers]))
        missing = shapely.union_all(gaps)
        if missing.is_empty:
            return tuple(piers)
    return None
