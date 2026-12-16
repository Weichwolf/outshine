"""Fit cut-and-cover road tunnels to mapped mouths and a shared terrain surface."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import coo_matrix
from shapely.ops import substring

from outshine.architecture.transport.bridge_passages import GRADE_CHANGE_PER_M
from outshine.architecture.transport.grade_constraints import ROAD_CROSSFALL_LIMIT
from outshine.architecture.transport.passage_pavement import (
    MAXIMUM_GRADE,
    GroundSections,
    PavementProfile,
    pavement_ground_overlay,
    sample_profile,
    triangle_weights,
)
from outshine.architecture.transport.rail_parameters import TRACK_HALF_WIDTH
from outshine.architecture.transport.tunnel_earthworks import (
    CoverLift,
    cover_lift_patch,
    fit_cover_lift,
)
from outshine.architecture.transport.tunnel_pair_height import fit_shared_terrain
from outshine.architecture.transport.tunnel_pair_layout import (
    LANE_WIDTH as TWIN_BORE_LANE_WIDTH,
)
from outshine.architecture.transport.tunnel_pair_layout import (
    approach_lengths,
    paired_routes,
    tunnel_routes,
    upper_routes,
)
from outshine.geometry.route_sections import route_sections
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    at_grade_width,
    route_area,
    terrain_triangles,
)

PREFERRED_CLEARANCE = 4.5
MINIMUM_CLEARANCE = 4.0
LINING_DEPTH = 0.30
TWIN_BORE_PARTITION = 0.30


@dataclass(frozen=True)
class TerrainTunnel:
    footprint: shapely.Polygon
    openings: shapely.Geometry
    points: np.ndarray
    faces: np.ndarray
    covered: tuple[int, int] | None
    clearance: float
    lift: CoverLift | None = None
    road_widths: tuple = ()
    lining: tuple[int, int] | None = None
    buried_end: bool = False
    buried_start: bool = False
    covered_spans: tuple[tuple[int, int], ...] = ()

    @property
    def cover(self):
        if self.covered is None:
            return self.covered_spans
        return (self.covered,)

    @property
    def roof(self):
        return (self.lining,) if self.lining is not None else self.cover

    def lining_floor(self):
        width = self.points.shape[1]
        faces = self.faces
        first, last = faces.min(axis=1) // width, faces.max(axis=1) // width
        lined = _span_mask(first, last, self.roof)
        return self.points.reshape(-1, 3), faces[lined]


@dataclass(frozen=True, slots=True)
class CoverOverlay:
    sections: np.ndarray
    road_weights: np.ndarray
    height: np.ndarray
    vertices: np.ndarray
    terrain_weights: np.ndarray


@dataclass(frozen=True, slots=True)
class TunnelSection:
    station: np.ndarray
    pavement: PavementProfile
    overlap: CoverOverlay
    cells: np.ndarray
    footprint: shapely.Polygon
    required: np.ndarray
    sections: np.ndarray
    coverable: np.ndarray | None = None


@dataclass(frozen=True, slots=True)
class TunnelAlignment:
    bore: shapely.LineString
    approaches: tuple[shapely.LineString, shapely.LineString]
    width: float
    pair_group: tuple
    direction: int


def _single_lane_direction(line, key, tags):
    lanes = tags.get("lanes")
    if lanes is not None and str(lanes) != "1":
        return 0
    direction = tags.get("oneway")
    if direction in (1, "1", "yes", "true"):
        return 1 if line == key else -1
    if direction in (-1, "-1", "reverse"):
        return -1 if line == key else 1
    return 0


def road_sources(features):
    tunnels = defaultdict(lambda: defaultdict(set))
    links = defaultdict(dict)
    surfaces = []
    for name, geometry, tags in features:
        if name != "transportation":
            continue
        kind = tags.get("class")
        ground = at_grade_width(tags)
        track = (
            kind in {"rail", "transit"}
            and not tags.get("brunnel")
            and not tags.get("layer")
        )
        for part in shapely.get_parts(geometry):
            if ground is not None:
                surfaces.append((part, ground))
            elif track and part.geom_type == "LineString":
                surfaces.append((part, TRACK_HALF_WIDTH * 2))
            if (
                part.geom_type != "LineString"
                or part.is_empty
                or kind not in ROAD_WIDTH
                or kind == "path"
            ):
                continue
            key = shapely.normalize(part)
            if ground is not None:
                links[part.coords[0]][kind, key] = kind, part
                links[part.coords[-1]][kind, key] = kind, shapely.reverse(part)
            if tags.get("brunnel") == "tunnel":
                tunnels[kind, tags.get("layer", -1)][key].add(
                    _single_lane_direction(part, key, tags)
                )
    return tunnels, links, surfaces


def _tunnel_approach(links, point, kind, hints):
    arms = links.get(point, {}).values()
    lead = hints.get(tuple(np.round(point, 6)))
    if lead is not None:
        target = shapely.Point(lead)
        matched = [line for _, line in arms if shapely.dwithin(line, target, 2e-6)]
        if len(matched) == 1:
            return matched[0]
    candidates = [line for road, line in arms if road == kind]
    return candidates[0] if len(candidates) == 1 else None


def _alignments(tunnels, links, hints, domain):
    for group, parts in sorted(tunnels.items()):
        kind, _ = group
        segments = sorted(parts, key=lambda line: line.wkb)
        merged = shapely.line_merge(shapely.MultiLineString(segments))
        directed = [
            key if next(iter(parts[key])) > 0 else shapely.reverse(key)
            for key in segments
            if len(parts[key]) == 1 and 0 not in parts[key]
        ]
        travel = {}
        if directed:
            for line in shapely.get_parts(
                shapely.line_merge(shapely.MultiLineString(directed), directed=True)
            ):
                key = shapely.normalize(line)
                travel[key] = 1 if line == key else -1
        for bore in shapely.get_parts(merged):
            bore = shapely.normalize(bore)
            if bore.is_closed or not domain.covers(bore):
                continue
            left = _tunnel_approach(links, bore.coords[0], kind, hints)
            right = _tunnel_approach(links, bore.coords[-1], kind, hints)
            if left is not None and right is not None:
                yield TunnelAlignment(
                    bore, (left, right), ROAD_WIDTH[kind], group, travel.get(bore, 0)
                )


def _twin_bores(alignments):
    directed = [a for a in alignments if a.direction]
    index = shapely.STRtree([a.bore for a in directed])
    chords = np.array(
        [
            (np.subtract(a.bore.coords[-1], a.bore.coords[0])) * a.direction
            for a in directed
        ]
    )
    if len(chords):
        chords /= np.linalg.norm(chords, axis=1, keepdims=True)
    neighbors = defaultdict(set)
    for i, a in enumerate(directed):
        for j in index.query(a.bore, "dwithin", a.width):
            b = directed[j]
            if j <= i or a.pair_group != b.pair_group:
                continue
            if chords[i] @ chords[j] > -0.9:
                continue
            if a.bore.hausdorff_distance(b.bore) > a.width:
                continue
            gap = a.bore.distance(b.bore)
            if gap >= TWIN_BORE_LANE_WIDTH + TWIN_BORE_PARTITION:
                neighbors[i].add(j)
                neighbors[j].add(i)
    mates = {i: next(iter(peers)) for i, peers in neighbors.items() if len(peers) == 1}
    return {directed[i]: directed[j] for i, j in mates.items() if mates.get(j) == i}


def ground_cover_constraints(pavement, terrain, height, vertices, faces):
    road, ground, points, weights = pavement_ground_overlay(pavement, terrain)
    ground = faces[ground]
    offsets = (pavement.offsets[road] * weights).sum(axis=1)
    terrain_weights = triangle_weights(vertices[ground, :2], points)
    # A fitted bank may contain a vertical seam. Check each incident
    # triangle at its own level when the triangulation defines the cover.
    top = (
        (vertices[ground, 2] * terrain_weights).sum(axis=1)
        if height is None
        else height(points)
    )
    return CoverOverlay(
        pavement.sections[road], weights, top - offsets, ground, terrain_weights
    )


def floor_constraints(
    section,
    end_grades=None,
    *,
    clearance=(MINIMUM_CLEARANCE, PREFERRED_CLEARANCE),
    grade=MAXIMUM_GRADE,
    grade_change=GRADE_CHANGE_PER_M,
    floor_minima=(),
    floor_maxima=(),
):
    pavement, cover = section.pavement, section.overlap
    target = pavement.prior
    count = len(target)
    limits = [(None, None)] * count
    if end_grades is not None:
        for end, slope in zip((0, -1), end_grades, strict=True):
            if slope is not None:
                limits[end] = target[end], target[end]
    limits.extend([(0, None)] * count)
    limits.append(clearance)
    rows, columns, data, values = [], [], [], []

    def bound(indices, coefficients, value):
        rows.extend([len(values)] * len(indices))
        columns.extend(indices)
        data.extend(coefficients)
        values.append(value)

    for i, z in enumerate(target):
        bound([i, count + i], [1, -1], z)
        bound([i, count + i], [-1, -1], -z)
    steps = np.diff(section.station)
    panel_grades = np.broadcast_to(grade, steps.shape)
    panels, gains, bias = pavement.longitudinal_grade_terms(section)
    for panel, gain, slope in zip(panels, gains, bias, strict=True):
        for sign in (-1, 1):
            bound(
                [panel, panel + 1],
                [-sign * gain, sign * gain],
                panel_grades[panel] - sign * slope,
            )
    for i, (a, b) in enumerate(pairwise(steps)):
        rate = np.array((1 / a, -1 / a - 1 / b, 1 / b))
        for sign in (-1, 1):
            bound([i, i + 1, i + 2], sign * rate, grade_change * (a + b) / 2)
    if end_grades is not None:
        for i, slope in ((0, end_grades[0]), (count - 2, end_grades[1])):
            if slope is None:
                continue
            for sign in (-1, 1):
                bound([i, i + 1], [-sign, sign], sign * slope * steps[i] + 1e-6)
    for indices, coefficients, elevation in floor_minima:
        bound(indices, -coefficients, -elevation)
    for indices, coefficients, elevation in floor_maxima:
        bound(indices, coefficients, elevation)
    selected = None
    if cover is not None:
        selected = section.required[cover.sections.min(axis=1)]
        for indices, coefficients, z in zip(
            cover.sections[selected],
            cover.road_weights[selected],
            cover.height[selected],
            strict=True,
        ):
            bound([*indices, 2 * count], [*coefficients, 1], z - LINING_DEPTH)
    matrix = coo_matrix(
        (data, (rows, columns)), shape=(len(values), 2 * count + 1)
    ).tocsr()
    return matrix, np.asarray(values), limits, selected


def fit_floor(
    section,
    end_grades,
    terrain,
    earthwork,
    clearance,
    *,
    grade=MAXIMUM_GRADE,
    grade_change=GRADE_CHANGE_PER_M,
    terminal_minima=(None, None),
    floor_minima=(),
    floor_maxima=(),
):
    matrix, values, limits, selected = floor_constraints(
        section,
        end_grades,
        clearance=clearance,
        grade=grade,
        grade_change=grade_change,
        floor_minima=floor_minima,
        floor_maxima=floor_maxima,
    )
    count = len(section.station)
    cover = section.overlap
    if earthwork is not None:
        bounds = [*limits[:-1], (clearance[0], clearance[0])]
        fitted = fit_cover_lift(
            matrix,
            values,
            bounds,
            *terrain,
            *earthwork,
            cover.vertices[selected],
            cover.terrain_weights[selected],
        )
        if fitted is None:
            return None
        solution, lift = fitted
        return solution[:count], float(solution[-1]), lift

    options = {
        "A_ub": matrix,
        "b_ub": values,
        "method": "highs",
        "options": {"time_limit": 2.0},
    }
    cost = np.r_[np.zeros(count), np.ones(count), 0]
    adjustable = [
        i
        for i, minimum in zip((0, count - 1), terminal_minima, strict=True)
        if minimum is not None and limits[i][1] is not None and minimum < limits[i][1]
    ]
    if adjustable:
        for i in adjustable:
            limits[i] = terminal_minima[0 if i == 0 else 1], limits[i][1]
        target = np.zeros_like(cost)
        target[adjustable] = -1
        terminals = linprog(target, bounds=limits, **options)
        if not terminals.success:
            return None
        for i in adjustable:
            limits[i] = terminals.x[i], terminals.x[i]
    if clearance[0] == clearance[1]:
        fit = linprog(cost, bounds=limits, **options)
        return (fit.x[:count], clearance[0], None) if fit.success else None
    capacity = linprog(np.r_[np.zeros(2 * count), -1], bounds=limits, **options)
    if not capacity.success:
        return None
    clearance = float(capacity.x[-1])
    limits[-1] = (clearance, clearance)
    fit = linprog(cost, bounds=limits, **options)
    return (fit.x[:count] if fit.success else capacity.x[:count]), clearance, None


def _fit_open_shoulders(
    line, width, bore_stations, width_profile, sectioned, domain, occupied, limits
):
    station, sections, cells, _ = sectioned
    panels = np.flatnonzero(shapely.intersects(cells, occupied))
    if not len(panels):
        return None
    corners = panels[:, None] + [0, 1]
    if (corners == 0).any() or (corners == len(station) - 1).any():
        return None
    start, end = bore_stations
    if ((station[corners[:, 0]] < end) & (station[corners[:, 1]] > start)).any():
        return None

    widths = np.interp(station, *width_profile)
    axes = shapely.linestrings(sections.mean(axis=1)[corners])
    clearance = 2 * (shapely.distance(axes, occupied) - 4e-6)
    miter = np.linalg.norm(sections[:, 0] - sections[:, 1], axis=1) / widths
    maximum_widths = clearance[:, None] / miter[corners]
    np.minimum.at(widths, corners.ravel(), maximum_widths.ravel())
    minimum, support = limits
    if widths.min() < minimum:
        return None

    # The miter distance bound can be stricter than exact polygon clearance.
    trials = (
        (np.maximum(widths, support), widths) if widths.min() < support else (widths,)
    )
    for trial in trials:
        profile = station, trial
        layout = route_sections(line, width, spread_miters=True, width_profile=profile)
        if (
            layout is not None
            and domain.covers(layout[-1])
            and occupied.disjoint(layout[-1])
        ):
            return layout, profile
    return None


def prepare_tunnel(
    line,
    width,
    bore_stations,
    domain,
    protected,
    occupied,
    terrain,
    ground,
    height,
    lattice,
    *,
    rail_floor=False,
    width_profile=None,
    approach_width=None,
    approach_width_limits=None,
    buried_start=False,
    buried_end=False,
    require_midpoint_cover=True,
    start_height=None,
    covered_intervals=(),
    allow_open=False,
):
    bore_start, bore_end = bore_stations
    if approach_width is not None:
        if width_profile is not None or not 0 < approach_width <= width:
            raise ValueError("Invalid tunnel approach width")
        flare = width / 2
        end_width = width if buried_end else approach_width
        width_profile = (
            [
                0,
                max(0, bore_start - flare),
                bore_start,
                bore_end,
                min(line.length, bore_end + flare),
                line.length,
            ],
            [
                approach_width,
                approach_width,
                width,
                width,
                end_width,
                end_width,
            ],
        )
    sectioned = route_sections(
        line, width, spread_miters=rail_floor, width_profile=width_profile
    )
    if sectioned is None and not rail_floor:
        sectioned = route_sections(
            line, width, spread_miters=True, width_profile=width_profile
        )
    if sectioned is None:
        return None
    if (
        approach_width_limits is not None
        and width_profile is not None
        and sectioned[-1].intersects(occupied)
    ):
        opened = _fit_open_shoulders(
            line,
            width,
            bore_stations,
            width_profile,
            sectioned,
            domain,
            occupied,
            approach_width_limits,
        )
        if opened is None:
            return None
        sectioned, width_profile = opened
    station, sections, cells, footprint = sectioned
    if not domain.covers(footprint) or footprint.intersects(occupied):
        return None
    must_cover = shapely.intersects(cells, protected)
    if rail_floor and approach_width is not None:
        # A surface track can share the end cross-section of the approach.
        for end in (0, -1):
            if must_cover[end] and cells[end].touches(protected):
                must_cover[end] = False
    if (
        not allow_open
        and not covered_intervals
        and (require_midpoint_cover or not buried_end)
    ):
        middle = (bore_start + bore_end) / 2
        cover_start = max(bore_start, middle - width)
        cover_end = min(bore_end, middle + width)
        must_cover |= (station[1:] > cover_start) & (station[:-1] < cover_end)
    if buried_end:
        must_cover |= station[1:] > line.length - 2 * width
    if buried_start:
        must_cover[0] = True
    for first, last in covered_intervals:
        must_cover |= (station[1:] > first + 1e-7) & (station[:-1] < last - 1e-7)
    indices = np.flatnonzero(must_cover)
    if (
        (not allow_open and not len(indices))
        or (len(indices) and not buried_start and indices[0] == 0)
        or (len(indices) and not buried_end and indices[-1] == len(cells) - 1)
    ):
        return None
    required = must_cover
    if len(indices) and not covered_intervals:
        required[indices[0] : indices[-1] + 1] = True
    coverable = None
    if approach_width is not None:
        full_width = np.interp(station, *width_profile) >= width - 1e-6
        coverable = full_width[:-1] & full_width[1:]
        if not coverable[required].all():
            return None
    guides = SimpleNamespace(sections=sections, station=station, stair_contacts=())
    pavement = sample_profile(guides, ground, start_height=start_height)
    if rail_floor:
        pavement = replace(pavement, offsets=np.zeros_like(pavement.offsets))
    cover = ground_cover_constraints(pavement, terrain, height, *lattice)
    return TunnelSection(
        station, pavement, cover, cells, footprint, required, sections, coverable
    )


def fit_tunnel(
    line,
    width,
    bore_stations,
    domain,
    protected,
    occupied,
    terrain,
    ground,
    height,
    lattice,
    frozen,
    *,
    clearance=(MINIMUM_CLEARANCE, PREFERRED_CLEARANCE),
):
    section = prepare_tunnel(
        line,
        width,
        bore_stations,
        domain,
        protected,
        occupied,
        terrain,
        ground,
        height,
        lattice,
    )
    if section is None:
        return None
    return _fit_tunnel_section(section, width, lattice, frozen, clearance)


def _fit_tunnel_section(
    section,
    width,
    lattice,
    frozen,
    clearance=(MINIMUM_CLEARANCE, PREFERRED_CLEARANCE),
):
    end_grades = np.clip(
        np.diff(section.pavement.prior)[[0, -1]] / np.diff(section.station)[[0, -1]],
        -MAXIMUM_GRADE * 0.8,
        MAXIMUM_GRADE * 0.8,
    )
    earthwork = (
        cover_lift_patch(*lattice, section.required, section, frozen, width)
        if frozen is not None
        else None
    )
    fit = fit_floor(section, end_grades, lattice, earthwork, clearance)
    if fit is None:
        return None
    z, clearance, lift = fit
    displacement = None
    if lift is not None:
        displacement = np.zeros(len(lattice[0]))
        displacement[lift.vertices] = lift.displacement
    return tunnel_surface(section, z, clearance, displacement, lift)


def tunnel_surface(
    section, z, clearance, displacement=None, lift=None, *, preserve_openings=False
):
    cover = section.overlap
    air = cover.height - (z[cover.sections] * cover.road_weights).sum(axis=1)
    if displacement is not None:
        air += (displacement[cover.vertices] * cover.terrain_weights).sum(axis=1)
    cells = section.cells
    by_panel = np.full(len(cells), np.inf)
    np.minimum.at(by_panel, cover.sections.min(axis=1), air)
    covered = by_panel >= clearance + LINING_DEPTH - 1e-6
    if section.coverable is not None:
        covered &= section.coverable
    if not np.all(covered[section.required]):
        return None
    if preserve_openings:
        spans = tuple(
            map(
                tuple,
                np.flatnonzero(np.diff(np.r_[False, section.required, False])).reshape(
                    -1, 2
                ),
            )
        )
        opening_panels = ~section.required
    else:
        first, last = np.flatnonzero(section.required)[[0, -1]]
        last += 1
        while first > 0 and covered[first - 1]:
            first -= 1
        while last < len(cells) and covered[last]:
            last += 1
        spans = ((first, last),)
        opening_panels = (np.arange(len(cells)) < first) | (
            np.arange(len(cells)) >= last
        )
    openings = shapely.union_all(cells[opening_panels])
    pavement = section.pavement
    points = np.c_[pavement.points, z[pavement.sections] + pavement.offsets]
    return TerrainTunnel(
        section.footprint,
        openings,
        points.reshape(len(section.station), -1, 3),
        pavement.triangles,
        spans[0] if len(spans) == 1 else None,
        clearance,
        lift,
        covered_spans=spans if len(spans) > 1 else (),
    )


def covered_ground(vertices, faces, tunnel):
    if tunnel.lift is None:
        return tunnel.footprint
    moved = np.zeros(len(vertices), dtype=bool)
    moved[tunnel.lift.vertices] = True
    patch = shapely.polygons(vertices[faces[moved[faces].any(axis=1)], :2])
    return shapely.union_all([tunnel.footprint, *patch])


def _fit_coupled_pair(
    pair, features, domain, protected, occupied, terrain, ground, height, lattice, reach
):
    width = TWIN_BORE_LANE_WIDTH
    lower = {shapely.normalize(line) for item in pair for line in item.approaches}
    scope = domain.buffer(-width / 2, quad_segs=1)
    surfaces, corridors, stationary, widths = upper_routes(features, scope, lower)
    covered = shapely.union_all(surfaces)
    if not all(covered.intersects(item.bore) for item in pair):
        return ()
    road_cover = protected.union(covered)
    frozen = shapely.union_all([protected, occupied, scope.boundary, *stationary])
    vertices, faces = lattice
    fallback = ()
    expanded = reach + PREFERRED_CLEARANCE / (2 * MAXIMUM_GRADE)
    for routes in paired_routes(pair, road_cover, domain, reach, expanded, height):
        sections = [
            prepare_tunnel(
                route,
                width,
                bore_stations,
                domain,
                road_cover,
                occupied,
                terrain,
                ground,
                height,
                lattice,
            )
            for route, bore_stations in routes
        ]
        if any(section is None for section in sections):
            continue
        if sections[0].footprint.intersects(sections[1].footprint):
            continue
        result = fit_shared_terrain(
            sections,
            [floor_constraints(section) for section in sections],
            terrain,
            vertices,
            faces,
            frozen,
            corridors,
            allow_minimum=not fallback,
        )
        if result is None:
            continue
        floors, clearance, lift = result
        delta = np.zeros(len(vertices))
        delta[lift.vertices] = lift.displacement
        tunnels = [
            tunnel_surface(section, floor, clearance, delta)
            for section, floor in zip(sections, floors, strict=True)
        ]
        if all(tunnel is not None for tunnel in tunnels):
            tunnels[0] = replace(
                tunnels[0], lift=lift, road_widths=tuple(widths.items())
            )
            if clearance >= PREFERRED_CLEARANCE:
                return tunnels
            fallback = tunnels
    return fallback


def _fit_platform_cover(
    alignment,
    width,
    approaches,
    features,
    domain,
    cover,
    occupied,
    terrain,
    ground,
    height,
    lattice,
    protected,
):
    contact = route_area(alignment.bore, width)
    if not any(
        name == "transportation"
        and tags.get("subclass") == "platform"
        and not tags.get("brunnel")
        and not tags.get("layer")
        and shape.geom_type.endswith("Polygon")
        and shape.intersects(contact)
        for name, shape, tags in features
    ):
        return None
    left, right = alignment.approaches
    limits = [[lengths[-1]] for lengths in approaches]
    ((route, stations),) = tunnel_routes(alignment.bore, limits, left, right)
    section = prepare_tunnel(
        route,
        width,
        stations,
        domain,
        cover,
        occupied,
        terrain,
        ground,
        height,
        lattice,
    )
    if section is None:
        return None
    scope = domain.buffer(-width / 2, quad_segs=1)
    lower = {shapely.normalize(lead) for lead in alignment.approaches}
    _, upper, stationary, widths = upper_routes(
        features, scope, lower, platform_contact=contact
    )
    for lead, (end,) in zip(alignment.approaches, limits, strict=True):
        if end < lead.length:
            tail = substring(lead, end, lead.length).intersection(scope)
            upper.extend(
                (part, width, MAXIMUM_GRADE, ROAD_CROSSFALL_LIMIT)
                for part in shapely.get_parts(tail)
                if part.geom_type == "LineString"
            )
    frozen = shapely.union_all([protected, occupied, scope.boundary, *stationary])
    vertices, faces = lattice
    fitted = fit_shared_terrain(
        [section], [floor_constraints(section)], terrain, vertices, faces, frozen, upper
    )
    if fitted is None:
        return None
    (floor,), clearance, lift = fitted
    displacement = np.zeros(len(vertices))
    displacement[lift.vertices] = lift.displacement
    tunnel = tunnel_surface(section, floor, clearance, displacement, lift)
    adjusted_widths = tuple(
        (line, value) for line, value in widths.items() if line not in lower
    )
    return replace(tunnel, road_widths=adjusted_widths) if tunnel else None


def _fit_single_alignment(
    alignment,
    width,
    approaches,
    features,
    domain,
    cover,
    occupied,
    terrain,
    ground,
    height,
    lattice,
    protected,
    tram_ground,
    *,
    platform_cover,
):
    if platform_cover:
        tunnel = _fit_platform_cover(
            alignment,
            width,
            approaches,
            features,
            domain,
            cover,
            occupied,
            terrain,
            ground,
            height,
            lattice,
            protected,
        )
        if tunnel is not None:
            return tunnel
    frozen = shapely.union_all([protected, occupied, tram_ground, domain.boundary])
    best = None
    fallback = None
    for route, stations in tunnel_routes(
        alignment.bore, approaches, *alignment.approaches
    ):
        section = prepare_tunnel(
            route,
            width,
            stations,
            domain,
            cover,
            occupied,
            terrain,
            ground,
            height,
            lattice,
        )
        if section is None:
            continue
        result = _fit_tunnel_section(section, width, lattice, None)
        if result is None:
            if best is None and fallback is None:
                fallback = _fit_tunnel_section(section, width, lattice, frozen)
            continue
        if best is None or result.clearance > best.clearance + 1e-5:
            best = result
        if result.clearance >= PREFERRED_CLEARANCE - 1e-5:
            break
    return best if best is not None else fallback


def plan_road_tunnels(
    features,
    domain,
    buildings,
    water,
    reservations,
    vertices,
    quads,
    height,
    *,
    portal_approaches=None,
):
    tunnels, links, surfaces = road_sources(features)
    if not tunnels:
        return ()
    protected = shapely.union_all(buildings)
    occupied = shapely.union_all([water, *reservations])
    reach = (PREFERRED_CLEARANCE + LINING_DEPTH) / MAXIMUM_GRADE
    reach += 2 * MAXIMUM_GRADE / GRADE_CHANGE_PER_M
    alignments = tuple(_alignments(tunnels, links, portal_approaches or {}, domain))
    mates = _twin_bores(alignments)
    widths = {
        shapely.normalize(line): TWIN_BORE_LANE_WIDTH
        for alignment in alignments
        if alignment in mates
        for line in alignment.approaches
    }
    roads = [
        (
            line,
            route_area(
                line, widths.get(shapely.normalize(line), width) if widths else width
            ),
        )
        for line, width in surfaces
    ]
    areas = shapely.STRtree([area for _, area in roads])
    candidates = {}
    for alignment in alignments:
        bore = alignment.bore
        left, right = alignment.approaches
        width = TWIN_BORE_LANE_WIDTH if alignment in mates else alignment.width
        route_domain = bore.buffer(reach + width)
        cover = shapely.union_all(
            [
                protected,
                *(
                    roads[i][1]
                    for i in areas.query(route_domain, "intersects")
                    if not roads[i][0].equals(left) and not roads[i][0].equals(right)
                ),
            ]
        )
        approaches = [
            approach_lengths(link, width, reach, cover, domain)
            for link in (left, right)
        ]
        if all(len(lengths) for lengths in approaches):
            candidates[alignment] = width, cover, approaches
    candidates = {
        a: data
        for a, data in candidates.items()
        if a not in mates or mates[a] in candidates
    }
    if not candidates and not mates:
        return ()
    tram_ground = shapely.union_all(
        [
            route_area(geometry, 2 * TRACK_HALF_WIDTH)
            for name, geometry, tags in features
            if name == "transportation"
            and tags.get("class") == "transit"
            and tags.get("subclass") == "tram"
            and not tags.get("brunnel")
            and not tags.get("layer")
        ]
    )
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(vertices[faces, :2]))
    ground = GroundSections(vertices, quads, height, ())
    fitted = []
    resolved = set()
    for alignment, (width, cover, approaches) in candidates.items():
        best = _fit_single_alignment(
            alignment,
            width,
            approaches,
            features,
            domain,
            cover,
            occupied,
            terrain,
            ground,
            height,
            (vertices, faces),
            protected,
            tram_ground,
            platform_cover=alignment not in mates,
        )
        if best is not None:
            fitted.append(best)
            resolved.add(alignment)
            occupied = occupied.union(covered_ground(vertices, faces, best))
    for alignment, mate in mates.items():
        if alignment in resolved or mate in resolved:
            continue
        resolved.update((alignment, mate))
        pair = _fit_coupled_pair(
            (alignment, mate),
            features,
            domain,
            protected,
            occupied,
            terrain,
            ground,
            height,
            (vertices, faces),
            reach,
        )
        for tunnel in pair:
            fitted.append(tunnel)
            occupied = occupied.union(covered_ground(vertices, faces, tunnel))
    return fitted


def wall_panels(meshes, low, high, *, reverse=False, material="retaining wall"):
    visible = np.any(abs(high[:, :, 2] - low[:, :, 2]) > 1e-6, axis=1)
    low, high = low[visible], high[visible]
    faces = np.arange(len(low) * 4).reshape(-1, 4)[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    points = np.concatenate((low, high[:, ::-1]), axis=1).reshape(-1, 3)
    meshes.add(material, points, faces[:, ::-1] if reverse else faces)


def _span_mask(first, last, spans):
    mask = np.zeros(first.shape, dtype=bool)
    for start, end in spans:
        mask |= (first >= start) & (last <= end)
    return mask


def draw_terrain_tunnel(
    meshes, tunnel, height, *, floor_material="road", covered_meshes=None
):
    points = tunnel.points
    width = points.shape[1]
    first_row = tunnel.faces.min(axis=1) // width
    last_row = tunnel.faces.max(axis=1) // width
    floor = points.reshape(-1, 3)
    if covered_meshes is None:
        if floor_material is not None:
            meshes.add(floor_material, floor, tunnel.faces[:, ::-1])
        covered_meshes = meshes
    elif floor_material is not None:
        covered_faces = _span_mask(first_row, last_row, tunnel.cover)
        meshes.add(floor_material, floor, tunnel.faces[~covered_faces, ::-1])
        for first, last in tunnel.cover:
            span = (first_row >= first) & (last_row <= last)
            covered_floor = points[first : last + 1].reshape(-1, 3)
            covered_meshes.add(
                floor_material, covered_floor, tunnel.faces[span, ::-1] - first * width
            )

    ceiling = np.array([0, 0, tunnel.clearance])
    for start, end in tunnel.roof:
        lined = (first_row >= start) & (last_row <= end)
        lining = points[start : end + 1].reshape(-1, 3)
        lining_faces = tunnel.faces[lined] - start * width
        covered_meshes.add("bridge deck", lining + ceiling, lining_faces)
    adjacent = np.arange(len(points) - 1)[:, None] + [0, 1]
    lined_panels = _span_mask(adjacent[:, 0], adjacent[:, 1], tunnel.roof)
    for side in (0, -1):
        low = points[adjacent, side]
        open_wall = low[~lined_panels].copy()
        open_wall[:, :, 2] = height(open_wall[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
        wall_panels(meshes, low[~lined_panels], open_wall, reverse=side == 0)
        roof_wall = low[lined_panels] + ceiling
        wall_panels(covered_meshes, low[lined_panels], roof_wall, reverse=side == 0)
    for first, last in tunnel.cover:
        for station, reverse, buried in (
            (first, False, first == 0 and tunnel.buried_start),
            (last, True, last == len(points) - 1 and tunnel.buried_end),
        ):
            if buried:
                continue
            rim = points[station, np.arange(width - 1)[:, None] + [0, 1]] + ceiling
            bank = rim.copy()
            bank[:, :, 2] = height(rim[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
            wall_panels(meshes, rim, bank, reverse=reverse)
