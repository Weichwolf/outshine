"""Build one grade-limited road surface between fitted approach profiles."""

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import shapely

from outshine.geometry.sampling import SURFACE_QUERY_LIMIT, SurfaceSampler

from .bridge_junctions import BridgeJunction, patch_mesh
from .crossing_profiles import ProfileJoin, fit_crossing_profiles
from .heights import HeightBudget, fit_surface_heights

CONTACT_TOLERANCE_M = 2e-6
DEFAULT_BUDGET = HeightBudget()


@dataclass(frozen=True, slots=True)
class ProfileJunctionWindow:
    approaches: tuple[int, ...]
    footprint: shapely.Polygon
    maximum_grade: float
    spacing_m: float = 1.5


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


def fit_crossing_profiles_with_junctions(
    profiles,
    crossings,
    junctions,
    *,
    joins=(),
    budget=DEFAULT_BUDGET,
):
    profiles, junctions = tuple(profiles), tuple(junctions)
    if any(profile is None for profile in profiles):
        return None
    indices = set()
    for junction in junctions:
        identifiers = set(junction.approaches)
        if len(identifiers) != len(junction.approaches) or any(
            not 0 <= index < len(profiles) for index in identifiers
        ):
            raise ValueError("junction approaches must identify distinct profiles")
        if len(identifiers) < 2 or junction.footprint.is_empty:
            return None
        indices.update(identifiers)
    if sum(len(profiles[index].faces) for index in indices) > budget.max_faces:
        return None
    outlines = {}
    for index in sorted(indices):
        profile = profiles[index]
        faces = shapely.polygons(profile.points[profile.faces])
        if not shapely.coverage_is_valid(faces):
            return None
        outlines[index] = shapely.coverage_union_all(faces)
    contacts = list(joins)
    for junction in junctions:
        boundary = junction.footprint.boundary
        ports = {
            index: outlines[index].intersection(boundary)
            for index in junction.approaches
        }
        for first, second in combinations(junction.approaches, 2):
            contacts.extend(
                ProfileJoin(first, second, line)
                for line in shapely.get_parts(ports[first].intersection(ports[second]))
                if line.geom_type == "LineString" and line.length > CONTACT_TOLERANCE_M
            )
    surfaces = fit_crossing_profiles(profiles, crossings, joins=contacts, budget=budget)
    if not surfaces:
        return None
    patches = []
    for junction in junctions:
        patch = fit_profile_junction(
            (surfaces[index] for index in junction.approaches),
            junction.footprint,
            maximum_grade=junction.maximum_grade,
            spacing_m=junction.spacing_m,
            budget=budget,
        )
        if patch is None or any(
            patch.footprint.intersection(previous.footprint).area
            > CONTACT_TOLERANCE_M**2
            for previous in patches
        ):
            return None
        patches.append(patch)
    return surfaces, tuple(patches)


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
    open_ports = [port.length > CONTACT_TOLERANCE_M for port in ports]
    if not any(open_ports) or any(
        not open_port and not window.covers(part)
        for part, open_port in zip(outlines, open_ports, strict=True)
    ):
        return None
    joins = shapely.union_all(
        [port for port in ports if port.length > CONTACT_TOLERANCE_M]
    )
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
        if port.length <= CONTACT_TOLERANCE_M:
            continue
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
