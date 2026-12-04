"""Build one grade-limited road surface between fitted approach profiles."""

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SURFACE_QUERY_LIMIT, SurfaceSampler

from .bridge_junctions import BridgeJunction, patch_mesh
from .crossing_profiles import ProfileJoin, crossing_profile_problem, linear_profile_fit
from .heights import HeightBudget, fit_surface_heights
from .junction_profile_solver import crossing_clearances_fit, solve_junction_profiles

CONTACT_TOLERANCE_M = 2e-6
DEFAULT_BUDGET = HeightBudget()


@dataclass(frozen=True, slots=True)
class ProfileJunctionWindow:
    approaches: tuple[int, ...]
    footprint: shapely.Polygon
    maximum_grade: float
    spacing_m: float = 1.5
    approach_grade_limits: tuple[tuple[int, float], ...] = ()


@dataclass(frozen=True, slots=True)
class _JunctionLayout:
    mesh: Mesh
    footprint: shapely.Polygon
    ports: tuple
    face_grade_limits: np.ndarray

    def contact_points(self, panel_faces, port):
        source = shapely.get_coordinates(
            shapely.intersection(shapely.boundary(panel_faces), port)
        )
        edge = self.mesh.vertices[:, :2]
        nearby = shapely.dwithin(shapely.points(edge), port, CONTACT_TOLERANCE_M)
        return np.vstack((shapely.get_coordinates(port), source, edge[nearby]))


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


def _profile_outline(profile):
    if profile is None:
        return None
    faces = shapely.polygons(profile.points[profile.faces])
    return (
        shapely.coverage_union_all(faces) if shapely.coverage_is_valid(faces) else None
    )


def junction_window_at_join(profiles, join, *, maximum_grade, spacing_m=1.5):
    """Reserve one mesh spacing around the overlap touching an explicit join."""
    ids = join.first, join.second
    if len(set(ids)) != 2 or any(not 0 <= i < len(profiles) for i in ids):
        raise ValueError("join must identify two distinct profiles")
    if (
        not np.isfinite([maximum_grade, spacing_m]).all()
        or min(maximum_grade, spacing_m) <= 0
    ):
        raise ValueError("positive finite grade and junction mesh spacing required")
    first, second = (_profile_outline(profiles[i]) for i in ids)
    if first is None or second is None:
        return None
    shared = shapely.get_parts(first.intersection(second))
    shared = shared[shapely.area(shared) > 0]
    touching = shapely.dwithin(shared, join.contact, CONTACT_TOLERANCE_M)
    if np.count_nonzero(touching) != 1:
        return None
    bounds = np.asarray(shared[touching][0].bounds) + spacing_m * np.array(
        [-1, -1, 1, 1]
    )
    window = shapely.box(*bounds)
    if np.any(shapely.area(shapely.intersection(shared[~touching], window)) > 0):
        return None
    return ProfileJunctionWindow(ids, window, maximum_grade, spacing_m)


def fit_crossing_profiles_with_junctions(
    profiles,
    crossings,
    junctions,
    *,
    joins=(),
    budget=DEFAULT_BUDGET,
):
    profiles, crossings, junctions = tuple(profiles), tuple(crossings), tuple(junctions)
    if any(profile is None for profile in profiles):
        return None
    indices = set()
    for junction in junctions:
        identifiers = set(junction.approaches)
        if len(identifiers) != len(junction.approaches) or any(
            not 0 <= index < len(profiles) for index in identifiers
        ):
            raise ValueError("junction approaches must identify distinct profiles")
        if any(
            index not in identifiers or not np.isfinite(limit) or limit <= 0
            for index, limit in junction.approach_grade_limits
        ):
            raise ValueError(
                "approach limits need a junction profile and positive grade"
            )
        if len(identifiers) < 2 or junction.footprint.is_empty:
            return None
        indices.update(identifiers)
    if sum(len(profiles[index].faces) for index in indices) > budget.max_faces:
        return None
    outlines = {}
    for index in sorted(indices):
        outline = _profile_outline(profiles[index])
        if outline is None:
            return None
        outlines[index] = outline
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
    problem = crossing_profile_problem(
        profiles, crossings, joins=contacts, budget=budget
    )
    if problem is None:
        return None
    surfaces = linear_profile_fit(problem, budget)
    if not surfaces:
        return None
    layouts, approaches = [], []
    for junction in junctions:
        rows = tuple(surfaces[index] for index in junction.approaches)
        layout = _junction_layout(
            rows,
            junction.footprint,
            junction.maximum_grade,
            junction.spacing_m,
            budget,
            grade_areas=tuple(
                (outlines[i], limit) for i, limit in junction.approach_grade_limits
            ),
        )
        if layout is None or any(
            layout.footprint.intersection(previous.footprint).area
            > CONTACT_TOLERANCE_M**2
            for previous in layouts
        ):
            return None
        layouts.append(layout)
        approaches.append(rows)
    patches = tuple(
        _fit_junction(layout, rows, budget)
        for layout, rows in zip(layouts, approaches, strict=True)
    )
    if all(patches) and crossing_clearances_fit(
        surfaces, patches, junctions, crossings
    ):
        return surfaces, patches
    result = solve_junction_profiles(
        problem, surfaces, layouts, junctions, crossings, budget
    )
    if result is None:
        return None
    surfaces, patches = result
    if not all(
        _seams_fit(layout, (surfaces[i] for i in junction.approaches), patch.mesh)
        for layout, junction, patch in zip(layouts, junctions, patches, strict=True)
    ):
        return None
    return surfaces, patches


def fit_profile_junction(
    approaches, window, *, maximum_grade, spacing_m=1.5, budget=DEFAULT_BUDGET
):
    approaches = tuple(approaches)
    layout = _junction_layout(approaches, window, maximum_grade, spacing_m, budget)
    return _fit_junction(layout, approaches, budget) if layout else None


def _junction_layout(
    approaches, window, maximum_grade, spacing_m, budget, *, grade_areas=()
):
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
    limits = np.full(len(faces), maximum_grade, dtype=float)
    tighter = [(area, grade) for area, grade in grade_areas if grade < maximum_grade]
    if tighter:
        index = shapely.STRtree(faces)
        for area, grade in tighter:
            hit = index.query(area, "intersects")
            overlap = shapely.area(shapely.intersection(faces[hit], area)) > 0.0
            np.minimum.at(limits, hit[overlap], grade)
    return _JunctionLayout(initial, footprint, tuple(ports), limits)


def _fit_junction(layout, approaches, budget):
    initial = layout.mesh
    samplers = [
        SurfaceSampler(surface, xy_tolerance_m=CONTACT_TOLERANCE_M)
        for surface in approaches
    ]
    xy = initial.vertices[:, :2]
    joins = shapely.union_all(
        [port for port in layout.ports if port.length > CONTACT_TOLERANCE_M]
    )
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
        np.eye(2) / layout.face_grade_limits[:, None, None],
        fixed=dict(zip(pins, low, strict=True)),
        budget=budget,
        area_weighted=True,
    ).mesh
    if fitted is None or not _seams_fit(layout, approaches, fitted):
        return None
    return BridgeJunction(layout.footprint, fitted)


def _seams_fit(layout, approaches, fitted):
    patch = SurfaceSampler(fitted, xy_tolerance_m=CONTACT_TOLERANCE_M)
    for surface, port in zip(approaches, layout.ports, strict=True):
        if port.length <= CONTACT_TOLERANCE_M:
            continue
        sample = SurfaceSampler(surface, xy_tolerance_m=CONTACT_TOLERANCE_M)
        points = layout.contact_points(_projected_faces(surface), port)
        before, after = _heights((sample, patch), points)
        if (
            not np.isfinite([before, after]).all()
            or abs(before - after).max() > CONTACT_TOLERANCE_M
        ):
            return False
    return True
