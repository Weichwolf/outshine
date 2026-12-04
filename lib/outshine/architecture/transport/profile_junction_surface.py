"""Build one grade-limited road surface between fitted approach profiles."""

from itertools import combinations

import numpy as np
import shapely

from outshine.geometry.sampling import SURFACE_QUERY_LIMIT, SurfaceSampler

from .bridge_junctions import BridgeJunction, patch_mesh
from .crossing_profiles import ProfileJoin, fit_crossing_profiles
from .heights import HeightBudget, fit_surface_heights

CONTACT_TOLERANCE_M = 2e-6
DEFAULT_BUDGET = HeightBudget()


def _heights(samplers, xy):
    return np.asarray(
        [
            np.concatenate(
                [
                    sample.partition_heights(xy[start : start + SURFACE_QUERY_LIMIT])
                    for start in range(0, len(xy), SURFACE_QUERY_LIMIT)
                ]
            )
            for sample in samplers
        ]
    )


def _projected_faces(surface):
    return shapely.polygons(surface.vertices[surface.triangles, :2])


def fit_crossing_profiles_with_junction(
    profiles,
    crossings,
    approach_ids,
    window,
    *,
    maximum_grade,
    joins=(),
    spacing_m=1.5,
    budget=DEFAULT_BUDGET,
):
    profiles, approach_ids = tuple(profiles), tuple(approach_ids)
    if len(set(approach_ids)) != len(approach_ids) or any(
        not 0 <= index < len(profiles) for index in approach_ids
    ):
        raise ValueError("junction approaches must identify distinct profiles")
    if len(approach_ids) < 2 or window.is_empty:
        return None
    approaches = [profiles[index] for index in approach_ids]
    if any(profile is None for profile in approaches):
        return None
    if sum(len(profile.faces) for profile in approaches) > budget.max_faces:
        return None
    outlines = {}
    for index, profile in zip(approach_ids, approaches, strict=True):
        faces = shapely.polygons(profile.points[profile.faces])
        if not shapely.coverage_is_valid(faces):
            return None
        outlines[index] = shapely.coverage_union_all(faces)
    contacts = list(joins)
    boundary = window.boundary
    for first, second in combinations(approach_ids, 2):
        overlap = outlines[first].intersection(outlines[second])
        seam = overlap.intersection(boundary)
        contacts.extend(
            ProfileJoin(first, second, line)
            for line in shapely.get_parts(seam)
            if line.geom_type == "LineString" and line.length > CONTACT_TOLERANCE_M
        )
    surfaces = fit_crossing_profiles(profiles, crossings, joins=contacts, budget=budget)
    if not surfaces:
        return None
    junction = fit_profile_junction(
        (surfaces[index] for index in approach_ids),
        window,
        maximum_grade=maximum_grade,
        spacing_m=spacing_m,
        budget=budget,
    )
    return (surfaces, junction) if junction is not None else None


def fit_profile_junction(
    approaches, window, *, maximum_grade, spacing_m=1.5, budget=DEFAULT_BUDGET
):
    approaches = tuple(approaches)
    if len(approaches) < 2 or window.is_empty:
        return None
    if (
        not np.isfinite([maximum_grade, spacing_m]).all()
        or min(maximum_grade, spacing_m) <= 0
    ):
        raise ValueError("positive finite grade and junction mesh spacing required")
    if sum(len(surface.triangles) for surface in approaches) > budget.max_faces:
        return None
    panels = [_projected_faces(surface) for surface in approaches]
    if not all(shapely.coverage_is_valid(faces) for faces in panels):
        return None
    outlines = [shapely.coverage_union_all(faces) for faces in panels]
    outline = shapely.union_all(outlines, grid_size=1e-6).intersection(
        window, grid_size=1e-6
    )
    if outline.geom_type != "Polygon" or outline.is_empty:
        return None
    extents = np.ptp(np.asarray(outline.bounds).reshape(2, 2), axis=0)
    if 2 * np.prod(np.ceil(extents / spacing_m) + 2) > budget.max_faces:
        return None

    boundary = window.boundary
    ports = [part.intersection(boundary) for part in outlines]
    if any(port.length <= CONTACT_TOLERANCE_M for port in ports):
        return None
    joins = shapely.union_all(ports)
    breaks = []
    for faces in panels:
        edges = shapely.boundary(faces)
        touches = shapely.intersects(edges, boundary)
        breaks.extend(shapely.get_parts(shapely.intersection(edges[touches], outline)))
    breaks = [
        line for line in breaks if line.geom_type == "LineString" and not line.is_empty
    ]
    samplers = [
        SurfaceSampler(surface, xy_tolerance_m=CONTACT_TOLERANCE_M)
        for surface in approaches
    ]

    def prior(xy):
        values = _heights(samplers, xy)
        count = np.isfinite(values).sum(axis=0)
        return np.divide(
            np.nansum(values, axis=0), count, out=np.zeros(len(xy)), where=count > 0
        )

    initial = patch_mesh(
        outline, prior, np.asarray(outline.centroid.coords[0]), spacing_m, breaks=breaks
    )
    if not len(initial.triangles):
        return None
    faces = _projected_faces(initial)
    if not shapely.coverage_is_valid(faces):
        return None
    footprint = shapely.coverage_union_all(faces)
    if (
        footprint.symmetric_difference(outline).area
        > outline.length * CONTACT_TOLERANCE_M
    ):
        return None
    xy = initial.vertices[:, :2]
    patch_edge = footprint.boundary
    pins = np.flatnonzero(
        shapely.dwithin(shapely.points(xy), joins, CONTACT_TOLERANCE_M)
    )
    if not len(pins):
        return None
    values = _heights(samplers, xy[pins])
    low = np.where(np.isfinite(values), values, np.inf).min(axis=0)
    high = np.where(np.isfinite(values), values, -np.inf).max(axis=0)
    if not np.isfinite(low).all() or (high - low).max() > CONTACT_TOLERANCE_M:
        return None
    fitted = fit_surface_heights(
        initial,
        np.broadcast_to(np.eye(2) / maximum_grade, (len(initial.triangles), 2, 2)),
        fixed=dict(zip(pins, low, strict=True)),
        budget=budget,
        area_weighted=True,
    ).mesh
    if fitted is None:
        return None
    patch = SurfaceSampler(fitted, xy_tolerance_m=CONTACT_TOLERANCE_M)
    output = shapely.get_coordinates(patch_edge)
    for sample, faces, port in zip(samplers, panels, ports, strict=True):
        steps = shapely.get_coordinates(
            shapely.intersection(shapely.boundary(faces), port)
        )
        adjacent = output[
            shapely.dwithin(shapely.points(output), port, CONTACT_TOLERANCE_M)
        ]
        points = np.vstack((shapely.get_coordinates(port), steps, adjacent))
        before, after = _heights((sample, patch), points)
        if (
            not np.isfinite([before, after]).all()
            or abs(before - after).max() > CONTACT_TOLERANCE_M
        ):
            return None
    return BridgeJunction(footprint, fitted)
