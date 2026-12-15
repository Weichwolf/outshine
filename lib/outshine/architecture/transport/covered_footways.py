"""Grade retained footways beneath fitted rail decks."""

from dataclasses import dataclass
from functools import partial

import numpy as np
import shapely
from scipy.sparse import diags, eye, vstack
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    replace_terrain_patch,
)

from .crossing_approaches import (
    _WALK_OPTIONS,
    _bands,
    _close_pavement_contacts,
    _coverage,
    _interior_contact_gaps,
    _local_surfaces,
)
from .heights import _gradient_matrix, _gradient_weights, fit_height_adjustment
from .passage_pavement import (
    MAXIMUM_GRADE,
    MINIMUM_END_CROSSFALL_REACH_M,
    PROFILE_REACH_M,
)
from .paved_walk_routes import find_paved_walk
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .pavement_junction_fit import (
    JUNCTION_BUDGET,
    _crossing_lattice,
    _rebuild_crossing,
    _solve,
)
from .relative_walk_approaches import _clearance_radius
from .viaducts import LOWER_CLEARANCE, SLAB_DEPTH
from .walk_approach_grades import PASSAGE_WIDTH_M


@dataclass(frozen=True, slots=True)
class CoveredFootway:
    source: int | str | shapely.LineString
    course: shapely.LineString
    footprint: shapely.Geometry
    minimum_clearance_m: float
    maximum_change_m: float


def _verified_walk(course, pavement, surfaces):
    window = course.buffer(2 * PASSAGE_WIDTH_M)
    batches = [
        vertices[faces]
        for material in PAVED_WALK_MATERIALS
        for vertices, faces in (crop_triangles(*surfaces[material], window.bounds),)
    ]
    vertices = np.concatenate(batches).reshape(-1, 3)
    mesh = Mesh(vertices, np.arange(len(vertices)).reshape(-1, 3))
    return find_paved_walk(
        mesh,
        pavement.intersection(window),
        course.coords[0],
        course.coords[-1],
        guides=(course,),
        **_WALK_OPTIONS,
    )


def _minimum_soffit(deck, area):
    profile = deck.profile
    if profile is None:
        return deck.elevation - SLAB_DEPTH
    stations = (shapely.get_coordinates(area) - profile.origin) @ profile.direction
    lo, hi = stations.min(), stations.max()
    interior = profile.stations[(profile.stations > lo) & (profile.stations < hi)]
    return float(
        np.interp(np.r_[lo, interior, hi], profile.stations, profile.elevations).min()
        - SLAB_DEPTH
    )


def covered_spans(axis, decks, width):
    """Try a shared profile across short open gaps before individual spans."""
    spans = [
        part
        for deck in decks
        for part in shapely.get_parts(axis.intersection(deck.footprint))
        if part.geom_type == "LineString" and not part.is_empty
    ]
    intervals = sorted(
        sorted(shapely.line_locate_point(axis, shapely.get_point(span, [0, -1])))
        for span in spans
    )
    i = 0
    while i < len(intervals):
        start, stop = intervals[i]
        i += 1
        first = stop
        while i < len(intervals):
            lo, hi = intervals[i]
            if (
                lo - stop > 2 * MINIMUM_END_CROSSFALL_REACH_M + width
                or hi - start + 2 * width > PROFILE_REACH_M
            ):
                break
            stop = max(stop, hi)
            i += 1
        if stop > first:
            joined = substring(axis, start, stop)
            if joined.is_simple:
                yield joined
    yield from spans


def _courses(axis, span, width):
    stations = shapely.line_locate_point(axis, shapely.get_point(span, [0, -1]))
    start, stop = sorted(stations)
    if stop - start < width or stop - start + 2 * width > PROFILE_REACH_M:
        return
    # Leave a transition to the fixed pavement outside both swept ends.
    budget = (PROFILE_REACH_M - (stop - start) - 2 * width) / 2
    reach = min(MINIMUM_END_CROSSFALL_REACH_M, budget)
    left = min(reach, max(0.0, start - width))
    right = min(reach, max(0.0, axis.length - stop - width))
    if max(left, right) >= PASSAGE_WIDTH_M:
        course = substring(axis, start - left, stop + right)
        if course.is_simple:
            yield course, start - left, stop + right
    yield span, start, stop


def _crossing_leads(axis, start, stop, width, crossings):
    """Leave one transition width beyond the nearest reserved crossing end."""
    left, right = None, None
    for crossing in crossings:
        ends = shapely.get_point(crossing.course, [0, -1])
        if not shapely.dwithin(axis, ends, CONTACT_TOLERANCE_M).all():
            continue
        lo, hi = sorted(shapely.line_locate_point(axis, ends))
        if abs(hi - lo - crossing.course.length) > CONTACT_TOLERANCE_M:
            continue
        collar = crossing.width / 2 + width
        if 0 < start - hi <= PROFILE_REACH_M:
            left = max(left or 0, hi + collar)
        if 0 < lo - stop <= PROFILE_REACH_M:
            right = min(right or axis.length, lo - collar)
    left = min(start, left if left is not None else start)
    right = max(stop, right if right is not None else stop)
    # Bound the joint edit to one profile each for the decks and approaches.
    # Keep a single usable side if both leads cannot fit together.
    for lo, hi in dict.fromkeys(((left, right), (left, stop), (start, right))):
        if (lo, hi) == (start, stop) or hi - lo + 2 * width > 2 * PROFILE_REACH_M:
            continue
        line = substring(axis, lo, hi)
        if line.is_simple:
            yield line, lo, hi


def fit_covered_footway(
    axis,
    span,
    width,
    decks,
    surfaces,
    extent,
    reserved,
    accepts,
    drains,
    *,
    crossings=(),
):
    courses = tuple(_courses(axis, span, width))
    if not courses:
        return None
    _, first, last = courses[0]
    leads = _crossing_leads(axis, first, last, width, crossings)
    for course, start, stop in (*leads, *courses):
        approach = substring(
            axis, max(0.0, start - width), min(stop + width, axis.length)
        )
        if approach.length < stop - start + 2 * PASSAGE_WIDTH_M:
            continue
        trial = _fit_course(
            course, approach, width, decks, surfaces, extent, reserved, accepts, drains
        )
        if trial is not None:
            return trial
    return None


def _smooth_approach(mesh, grid, system, rhs, scale, pinned, limit, *, pavement, width):
    """Minimize squared cut and fill plus the integrated grade of the final strip."""
    free = np.flatnonzero(~pinned)
    if not len(free):
        return None
    xy, prior = mesh.vertices[:, :2], mesh.vertices[:, 2]
    faces = mesh.triangles
    n = len(prior)
    area = shapely.area(grid)
    mass = np.bincount(faces.ravel(), np.repeat(area / 3, 3), minlength=n)
    gradients = _gradient_matrix(faces, _gradient_weights(xy, faces), n)[:, :n]
    # Smooth across the pavement width. Let soil return to native ground sooner.
    paved = shapely.contains_xy(pavement, *xy[faces].mean(axis=1).T)
    reach = np.where(paved, width, width / 3)
    weights = diags(np.repeat(area * reach**2, 2))
    grade = gradients.T @ weights @ gradients
    directions = system[:, :-1]
    identity = eye(n, format="csc")
    change = fit_height_adjustment(
        np.zeros(n),
        vstack((directions, identity, -identity), format="csc"),
        np.r_[rhs, np.full(2 * n, limit)],
        grade + diags(mass),
        free,
        (grade @ prior)[free],
        JUNCTION_BUDGET,
    )
    if change is None or ((directions @ change - rhs) / scale).max() > 1e-7:
        return None
    return change


def _fit_course(
    span, approach, width, decks, surfaces, extent, reserved, accepts, drains
):
    swept = span.buffer(_clearance_radius(PASSAGE_WIDTH_M) + 0.006, quad_segs=16)
    soffits = [
        _minimum_soffit(deck, deck.footprint.intersection(swept))
        for deck in decks
        if deck.footprint.intersects(swept)
    ]
    if not soffits or reserved.intersects(swept):
        return None
    bands = _bands(span, _clearance_radius(PASSAGE_WIDTH_M) + 0.006, segments=16)
    long_approach = approach.length > PROFILE_REACH_M
    if long_approach:
        # Longer leads need room to blend the rise into the adjacent soil.
        breadths = (2.5 * width, 3 * width)
        spacings = (PASSAGE_WIDTH_M, 2 * width / 3)
    else:
        breadths = (1.5 * width, 2 * width)
        spacings = (
            min(width / 5, PASSAGE_WIDTH_M / 2),
            min(width / 3, PASSAGE_WIDTH_M),
        )
    for breadth in breadths:
        region = approach.buffer(breadth / 2, cap_style="flat")
        if not extent.covers(region):
            return None
        local = _local_surfaces(
            surfaces, region, (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS, "road")
        )
        cover = _coverage(local)
        pavement = _close_pavement_contacts(cover)
        if not pavement.buffer(CONTACT_TOLERANCE_M).covers(swept):
            return None
        if _verified_walk(span, pavement, surfaces) is not None:
            return None
        support = shapely.union_all(
            [pavement, *(cover[name] for name in SOIL_MATERIALS)]
        )
        # Let soil and paving move together across sub-tolerance contact seams.
        support = shapely.union_all(
            [support, *(gap for _, gap in _interior_contact_gaps(support))]
        )
        area = (
            region.intersection(support, grid_size=CONTACT_TOLERANCE_M / 4)
            .buffer(0)
            .difference(
                reserved.union(cover["road"]).buffer(0),
                grid_size=CONTACT_TOLERANCE_M / 4,
            )
            .buffer(0)
            .simplify(CONTACT_TOLERANCE_M / 4)
        )
        if not area.buffer(CONTACT_TOLERANCE_M).covers(swept):
            continue
        breaks = (
            *(band.boundary for band, _ in bands),
            pavement.intersection(area).boundary,
        )
        # Keep the exact sweep and rim when a long strip exceeds the vertex budget.
        for spacing in spacings:
            mesh = _crossing_lattice(
                area,
                local,
                breaks,
                spacing,
                boundary_noding_m=width / 60,
                origin=np.asarray(approach.coords[0]),
            )
            if mesh is not None:
                break
        if mesh is None:
            continue
        solve = (
            partial(_smooth_approach, pavement=pavement, width=width)
            if long_approach
            else _solve
        )
        drainage = ()
        for attempt in range(2):
            fit = _rebuild_crossing(
                mesh,
                area,
                local,
                (),
                shapely.Polygon(),
                bands,
                (MAXIMUM_GRADE - 1e-5, CROSSING_CROSSFALL - 2e-5),
                (breadth - width) / 2,
                None,
                drainage=drainage,
                retessellate=True,
                solve=solve,
            )
            if fit is None or "road" in fit.surface:
                break
            clearance = min(soffits) - max(
                fit.surface[name].vertices[:, 2].max()
                for name in PAVED_WALK_MATERIALS
                if name in fit.surface
            )
            if clearance < LOWER_CLEARANCE["path"]:
                break
            patched = {
                name: replace_terrain_patch(
                    *surfaces[name],
                    mesh.vertices,
                    mesh.triangles,
                    footprint=fit.affected,
                )
                for name, mesh in fit.surface.items()
            }
            revised = surfaces | patched
            route = _verified_walk(span, pavement, revised)
            if route is None:
                break
            if accepts(surfaces, revised, fit.affected):
                return patched, shapely.force_2d(route).simplify(0), fit, clearance
            drainage = drains(surfaces, revised, fit.affected) if not attempt else ()
            if not drainage:
                break
    return None
