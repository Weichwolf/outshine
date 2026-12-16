"""Seat a layered path on the emitted pavement at its two approaches."""

from dataclasses import dataclass, replace
from itertools import product
from math import ceil
from types import SimpleNamespace

import numpy as np
import shapely
from scipy.interpolate import CubicHermiteSpline
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.route_sections import route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import cut_terrain

from .bridge_passages import PassageRoute, floor_mesh, solve_profiles
from .deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from .fitted_paths import PATH_COLUMN_WIDTH_M, FittedPath, WalkDeckContact
from .passage_pavement import sample_profile
from .road_grade_contacts import pavement_edge_profile, surface_index
from .surface import close_surface

SEAT_STEP_M = 1.0
SEAT_REACH_M = 8.0
ALIGNMENT_TRANSITION_M = 12.0
ALIGNMENT_SAMPLE_M = 2.0
PATH_DEPTH_M = 0.18
MAX_FILL_M = 1.0
PIER_BEARING_DEPTH_M = 0.35
PIER_SPAN_M = 12.0


@dataclass(frozen=True, slots=True)
class SeatedPathRoute:
    route: PassageRoute
    edge_profiles: tuple[shapely.LineString, shapely.LineString]
    setbacks_m: tuple[float, float]


def _orientation(axis, at):
    lo, point, hi = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [at - 0.05, at, at + 0.05])
    )
    direction = hi - lo
    return point, direction / np.linalg.norm(direction)


def _join_axis(approach, at, corridor, join):
    start, into_host = _orientation(approach, at)
    end, out_of_join = _orientation(corridor, join)
    length = np.linalg.norm(end - start)
    if length < 0.1:
        return None
    profile = CubicHermiteSpline([0.0, length], [start, end], [-into_host, out_of_join])
    return profile(np.linspace(0, length, 1 + ceil(length / ALIGNMENT_SAMPLE_M)))


def _seat_distances(axis):
    return np.arange(
        SEAT_STEP_M, min(axis.length - 0.05, SEAT_REACH_M + 0.01), SEAT_STEP_M
    )


def seat_layered_path(route, bridge_surface, ground_surface, extent, *, width_m):
    centre = route.axis
    reach = min(ALIGNMENT_TRANSITION_M, centre.length / 4)
    middle = substring(centre, reach, centre.length - reach)
    bridge, ground = route.bridge.axis, route.ground.axis
    surfaces = (bridge_surface, ground_surface)
    indices = tuple(map(surface_index, surfaces))
    setbacks = product(_seat_distances(bridge), _seat_distances(ground))
    for left, right in sorted(setbacks, key=lambda pair: (sum(pair), pair)):
        start = _join_axis(bridge, left, centre, reach)
        end = _join_axis(ground, right, centre.reverse(), reach)
        if start is None or end is None:
            continue
        line = shapely.LineString(
            np.vstack((start[:-1], np.asarray(middle.coords), end[-2::-1]))
        )
        if not line.is_simple:
            continue
        layout = route_sections(line, width_m, spread_miters=True)
        if layout is None:
            continue
        station, sections, _, footprint = layout
        if not extent.covers(footprint):
            continue
        profiles = tuple(
            pavement_edge_profile(surface, index, shapely.LineString(section))
            for surface, index, section in zip(
                surfaces, indices, sections[[0, -1]], strict=True
            )
        )
        if all(profile is not None for profile in profiles):
            yield SeatedPathRoute(
                PassageRoute(
                    line,
                    station,
                    sections,
                    footprint,
                    (),
                    np.full(len(station), -np.inf),
                    route.material,
                    (),
                    route.source.attributes.domain[1],
                ),
                profiles,
                (float(left), float(right)),
            )


def _deck_constraints(undersides, host, footprint, attached):
    triangles = undersides.vertices[undersides.triangles]
    xy = triangles[:, :, :2]
    supported = shapely.intersects_xy(
        host.footprint.buffer(CONTACT_TOLERANCE_M), *xy.mean(axis=1).T
    )
    delta = triangles[:, :, 2] - host.soffit(xy)
    owned = supported & (np.abs(delta).max(axis=1) <= CONTACT_TOLERANCE_M)
    if not owned.any():
        return None
    carrier = Mesh(undersides.vertices, undersides.triangles[owned])
    top = Mesh(carrier.vertices + [0.0, 0.0, SLAB_DEPTH], carrier.triangles)
    overhead = Mesh(undersides.vertices, undersides.triangles[~owned])
    return (
        ((top, attached, 0.0),),
        (
            (top, attached, 0.0),
            (carrier, footprint.difference(attached), LOWER_CLEARANCE["path"]),
            (overhead, footprint, LOWER_CLEARANCE["path"]),
        ),
    )


def _conform_to_carrier(route, sample, host):
    xy = sample.points
    panels = shapely.polygons(xy[sample.triangles])
    rows = sample.sections[sample.triangles].min(axis=1)
    touches = np.unique(rows[shapely.intersects(panels, host.footprint)])
    if not len(touches) or touches[0] != 0:
        return None
    gaps = np.flatnonzero(np.diff(touches) != 1)
    last = int(touches[gaps[0]] if len(gaps) else touches[-1]) + 1
    attached = shapely.union_all(panels[rows < last]).intersection(host.footprint)
    station = route.station[sample.sections]
    fade = np.clip((station - route.station[last]) / 6.0, 0.0, 1.0)
    fade = fade * fade * (3 - 2 * fade)
    centre = route.sections.mean(axis=1)[sample.sections]
    offsets = host.height(xy) - host.height(centre)
    return replace(
        sample, offsets=offsets * (1 - fade) + sample.offsets * fade
    ), attached


def _passage_section(full, sample, first, last):
    route = full.route
    width = len(sample.points) // len(route.station)
    a, b = first * width, (last + 1) * width
    faces = full.surface.mesh.triangles
    keep = (faces.min(axis=1) >= a) & (faces.max(axis=1) < b)
    mesh = Mesh(full.surface.mesh.vertices[a:b], faces[keep] - a)
    panels = shapely.polygons(mesh.vertices[mesh.triangles, :2])
    outline = shapely.union_all(panels)
    course = substring(route.line, route.station[first], route.station[last])
    sections = route.sections[first : last + 1]
    part = replace(
        route,
        line=course,
        station=route.station[first : last + 1] - route.station[first],
        sections=sections,
        footprint=outline,
        clearance_floors=(),
        clearance_ceilings=(),
    )
    return replace(
        full,
        route=part,
        surface=SurfaceSampler(mesh, xy_tolerance_m=CONTACT_TOLERANCE_M),
        breaks=shapely.boundary(panels),
        joined_edge=shapely.LineString(sections[0]),
        side_openings=(shapely.LineString(sections[-1]),),
    )


def _columns(part, host, terrain, blocked):
    line = part.route.line
    attached = line.intersection(host.footprint)
    coords = shapely.get_coordinates(attached)
    if not len(coords):
        return None
    first = shapely.line_locate_point(line, shapely.points(coords)).max()
    stations = np.arange(first + 0.5, line.length, 0.5)
    points = shapely.line_interpolate_point(line, stations)
    xy = shapely.get_coordinates(points)
    if not len(xy):
        return ()
    top = part.surface.partition_heights(xy) - PATH_DEPTH_M
    ground = terrain(xy)
    width = PATH_COLUMN_WIDTH_M / np.sqrt(2)
    free = shapely.disjoint(shapely.buffer(points, width, quad_segs=4), blocked)
    feasible = np.flatnonzero(free & np.isfinite(top) & (top > ground + 0.25))
    pillars = []
    while line.length - first > PIER_SPAN_M:
        reach = stations[feasible]
        choices = feasible[(reach > first) & (reach <= first + PIER_SPAN_M)]
        if not len(choices):
            return None
        pick = choices[-1]
        pillars.append(
            (
                np.r_[xy[pick], ground[pick] - PIER_BEARING_DEPTH_M],
                np.r_[xy[pick], top[pick]],
            )
        )
        first = stations[pick]
    return tuple(pillars)


def fit_layered_span(seat, host, underside, height, pier_blockers):
    route = seat.route
    footprint = route.footprint
    terrain = SimpleNamespace(heights=height)
    sample = sample_profile(route, terrain, edge_profiles=seat.edge_profiles)
    conformed = _conform_to_carrier(route, sample, host)
    if underside is None or conformed is None:
        return None
    sample, attached = conformed
    if not np.isfinite(sample.prior).all() or not np.isfinite(sample.offsets).all():
        return None
    constraints = _deck_constraints(underside, host, footprint, attached)
    if constraints is None:
        return None
    floors, ceilings = constraints
    route = replace(route, clearance_floors=floors, clearance_ceilings=ceilings)
    solution = solve_profiles((route,), (sample,), (), ())
    if solution is None:
        return None
    full = floor_mesh(route, solution[0][0], sample)
    mesh = full.surface.mesh
    draft = mesh.vertices
    high = np.flatnonzero(draft[:, 2] - height(draft[:, :2]) > MAX_FILL_M)
    if not len(high):
        return None
    split = int(sample.sections[high].max()) + 1
    if split >= len(route.station) - 1:
        return None
    ramp = _passage_section(full, sample, 0, split)
    ground = _passage_section(full, sample, split, len(route.station) - 1)
    piers = _columns(ramp, host, height, pier_blockers.union(host.footprint))
    if piers is None:
        return None
    top = ramp.surface.mesh
    try:
        closed = close_surface(top, PATH_DEPTH_M)
    except ValueError:
        return None
    share = attached.intersection(ramp.footprint)
    opening = host.footprint.boundary.intersection(share)
    if opening.length <= CONTACT_TOLERANCE_M:
        return None
    vertices, faces = cut_terrain(
        closed.vertices, closed.triangles[: len(top.triangles)], share
    )
    deck = Mesh(vertices, np.vstack((faces, closed.triangles[len(top.triangles) :])))
    contact = WalkDeckContact(host.outline_id, host.outline_layer, share, opening)
    return FittedPath(ground, ramp, deck, piers, (), carrier=contact), full
