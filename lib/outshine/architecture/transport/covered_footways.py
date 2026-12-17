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
    _walk_surface,
)
from .deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from .heights import _gradient_matrix, _gradient_weights, fit_height_adjustment
from .junction_grade_constraints import junction_road_sections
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
from .walk_approach_grades import PASSAGE_WIDTH_M


@dataclass(frozen=True, slots=True)
class CoveredFootway:
    source: int | str | shapely.LineString
    course: shapely.LineString
    footprint: shapely.Geometry
    minimum_clearance_m: float
    maximum_change_m: float
    connections: tuple[shapely.LineString, ...] = ()
    alignment: shapely.LineString | None = None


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


def _verified_crossing(crossing, courses, surfaces, *, additional=()):
    surface, domain = _walk_surface(crossing, courses, surfaces, additional=additional)
    primary = None
    for line in courses:
        route = find_paved_walk(
            surface,
            domain,
            line.coords[0],
            line.coords[-1],
            verified_guides=(line,),
            **(_WALK_OPTIONS | {"maximum_traces": len(line.coords)}),
        )
        if route is None:
            return None
        if primary is None:
            primary = route
    return primary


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


def _axis_crossings(axis, crossings):
    for crossing in crossings:
        ends = shapely.get_point(crossing.course, [0, -1])
        if not shapely.dwithin(axis, ends, CONTACT_TOLERANCE_M).all():
            continue
        lo, hi = sorted(shapely.line_locate_point(axis, ends))
        if abs(hi - lo - crossing.course.length) > CONTACT_TOLERANCE_M:
            continue
        yield crossing, lo, hi


def _crossing_leads(axis, start, stop, width, crossings):
    """Leave one transition width beyond the nearest reserved crossing end."""
    left, right = None, None
    for crossing, lo, hi in _axis_crossings(axis, crossings):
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


def crossing_courses(axis, span, width, crossings, *, receivers=None):
    """Include the opposite landing of a crossing on the same public walk."""
    course = next(_courses(axis, span, width), None)
    if course is None:
        return
    _, start, stop = course
    reach = MINIMUM_END_CROSSFALL_REACH_M
    for crossing, lo, hi in _axis_crossings(axis, crossings):
        if crossing.connected_course is not None or crossing.requires_grade_fit:
            continue
        if 0 < start - hi <= PROFILE_REACH_M:
            first, last = lo - reach, stop
        elif 0 < lo - stop <= PROFILE_REACH_M:
            first, last = start, hi + reach
        else:
            continue
        short = first < width / 2 or last + width / 2 > axis.length
        first, last = max(first, 0), min(last, axis.length)
        if last - first > 2 * PROFILE_REACH_M:
            continue
        path = substring(axis, first, last)
        if not path.is_simple:
            continue
        approach = substring(
            axis, max(0, first - width), min(axis.length, last + width)
        )
        # Anchor the lattice at the deck end in both source directions.
        if hi < start:
            approach = approach.reverse()
            path = path.reverse()
        if receivers is not None:
            node = shapely.get_point(approach, -1)
            if (
                axis.boundary.dwithin(node, CONTACT_TOLERANCE_M)
                and node.distance(crossing.course) >= width
            ):
                fork = _landing_fork(path, approach, width, receivers(node, width))
                if fork is not None:
                    yield crossing, fork.path, fork.approach, fork
        # A short landing has no room for a free transition without the turn.
        if not short:
            yield crossing, path, approach, None


@dataclass(frozen=True, slots=True)
class LandingFork:
    path: shapely.LineString
    approach: shapely.LineString
    branch: shapely.LineString
    transition: shapely.LineString
    connections: tuple[shapely.LineString, shapely.LineString]


def _landing_fork(path, approach, width, receivers):
    """Continue a crossing that reaches a T junction on the opposite landing."""
    node = shapely.get_point(approach, -1)
    reach = MINIMUM_END_CROSSFALL_REACH_M
    arms = set()
    for line in receivers:
        at = line.project(node)
        for distance in (-at, line.length - at):
            if abs(distance) < reach + width:
                continue
            arm = substring(line, at, at + np.sign(distance) * (reach + width))
            if approach.distance(arm.interpolate(width)) < width / 2:
                continue
            arms.add(shapely.LineString([node, *list(arm.coords)[1:]]))
    if len(arms) != 2:
        return None
    first, second = sorted(arms, key=lambda arm: arm.coords[-1])
    left, right = (substring(arm, 0, reach) for arm in (first, second))

    def extend(line, tail):
        return shapely.LineString([*list(line.coords)[:-1], *tail.coords])

    start = approach.project(shapely.get_point(path, 0))
    stem = substring(approach, start, approach.length)
    turns = extend(stem, left), extend(stem, right), extend(left.reverse(), right)
    if not all(line.is_simple for line in turns):
        return None
    return LandingFork(turns[0], extend(approach, first), right, second, turns[1:])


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
            return trial, course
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


def _covered_clearance(overlaps, surfaces):
    """Bound headroom by the highest incident face at each deck separately."""
    triangles = np.concatenate(
        [
            mesh.vertices[mesh.triangles]
            for name, mesh in surfaces.items()
            if name in (*PAVED_WALK_MATERIALS, "road")
        ]
    )
    panels = shapely.polygons(triangles[:, :, :2])
    clearance = np.inf
    for deck, overlap in overlaps:
        incident = triangles[shapely.intersects(panels, overlap)]
        if not len(incident):
            return -np.inf
        clearance = min(
            clearance, _minimum_soffit(deck, overlap) - incident[:, :, 2].max()
        )
    return float(clearance)


def _fit_course(
    span,
    approach,
    width,
    decks,
    surfaces,
    extent,
    reserved,
    accepts,
    drains,
    *,
    crossing=None,
    routes=(),
    fork=None,
):
    radius = _clearance_radius(PASSAGE_WIDTH_M) + 0.006
    swept = span.buffer(radius, quad_segs=16)
    bands = _bands(span, radius, segments=16)
    if fork is not None:
        swept = swept.union(fork.branch.buffer(radius, quad_segs=16))
        bands += _bands(fork.branch, radius, segments=16)
    overlaps = [
        (deck, deck.footprint.intersection(swept))
        for deck in decks
        if deck.footprint.intersects(swept)
    ]
    if not overlaps or reserved.intersects(swept):
        return None
    long_approach = crossing is not None or approach.length > PROFILE_REACH_M
    if long_approach:
        # Longer leads need room to blend the rise into the adjacent soil.
        breadths = (2.5 * width, 3 * width)
        spacings = (
            width / 2 if crossing is not None else PASSAGE_WIDTH_M,
            2 * width / 3,
        )
    else:
        breadths = (1.5 * width, 2 * width)
        spacings = (
            min(width / 5, PASSAGE_WIDTH_M / 2),
            min(width / 3, PASSAGE_WIDTH_M),
        )
    for breadth in breadths:
        region = approach.buffer(breadth / 2, cap_style="flat")
        if fork is not None:
            region = region.union(fork.transition.buffer(breadth / 2, cap_style="flat"))
        if crossing is not None:
            junction = crossing.course.buffer(4 * PASSAGE_WIDTH_M)
            region = region.union(junction)
        if not extent.covers(region):
            return None
        local = _local_surfaces(
            surfaces, region, (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS, "road")
        )
        cover = _coverage(local)
        pavement = _close_pavement_contacts(cover)
        if crossing is not None:
            pavement = pavement.union(crossing.footprint)
        if not pavement.buffer(CONTACT_TOLERANCE_M).covers(swept):
            return None
        if crossing is None and _verified_walk(span, pavement, surfaces) is not None:
            return None
        support = shapely.union_all(
            [pavement, *(cover[name] for name in SOIL_MATERIALS)]
        )
        fixed = reserved
        if crossing is None:
            fixed = reserved.union(cover["road"])
        else:
            support = support.union(cover["road"])
        # Let soil and paving move together across sub-tolerance contact seams.
        support = shapely.union_all(
            [support, *(gap for _, gap in _interior_contact_gaps(support))]
        )
        area = (
            region.intersection(support, grid_size=CONTACT_TOLERANCE_M / 4)
            .buffer(0)
            .difference(
                fixed.buffer(0),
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
        sections = ()
        if crossing is not None:
            sections = tuple(
                junction_road_sections(routes, lambda xy: xy, area, cover["road"])
            )
            # Do not reshape an adjacent road or an unmodelled carriageway.
            constrained = shapely.union_all([part for _, _, part, _ in sections])
            if not sections or not constrained.intersection(junction).buffer(
                CONTACT_TOLERANCE_M
            ).covers(area.intersection(cover["road"])):
                continue
            breaks += (cover["road"].intersection(area).boundary,)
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
                sections,
                shapely.Polygon(),
                bands,
                (MAXIMUM_GRADE - 1e-5, CROSSING_CROSSFALL - 2e-5),
                (breadth - width) / 2,
                None,
                drainage=drainage,
                retessellate=True,
                solve=solve,
            )
            if fit is None or ("road" in fit.surface) != (crossing is not None):
                break
            clearance = _covered_clearance(overlaps, fit.surface)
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
            if crossing is None:
                route = _verified_walk(span, pavement, revised)
            else:
                courses = (span, *fork.connections) if fork else (span,)
                route = _verified_crossing(crossing, courses, revised)
            if route is None:
                break
            if accepts(surfaces, revised, fit.affected):
                return patched, shapely.force_2d(route).simplify(0), fit, clearance
            drainage = drains(surfaces, revised, fit.affected) if not attempt else ()
            if not drainage:
                break
    return None
