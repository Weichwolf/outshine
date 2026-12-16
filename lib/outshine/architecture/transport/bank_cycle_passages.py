"""Fit returning ramps where an adjoining crossing blocks a bank cycleway."""

from dataclasses import replace

import numpy as np
import shapely
from scipy.sparse import coo_matrix, vstack
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import vertical_faces
from outshine.geometry.route_sections import route_sections
from outshine.geometry.triangulation import split_edges
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    GroundRouteReplacement,
    at_grade_width,
    ground_route_source,
)

from .bank_cycleways import RIDER_WIDTH_M
from .bridge_junctions import LandingZone, landing_constraints
from .bridge_passages import (
    CLEARANCE_M,
    PassageRoute,
    floor_mesh,
    solve_profiles,
    transverse_contacts,
    water_clearance,
)
from .grade_constraints import LANDING_CROSSFALL
from .heights import _face_gradients, fit_surface_heights
from .passage_pavement import (
    MAXIMUM_GRADE,
    PROFILE_REACH_M,
    face_difference_bounds,
    sample_profile,
)
from .retaining_contacts import retaining_surface_contacts
from .road_grade_contacts import pavement_edge_profile, surface_index
from .route_class import NON_PUBLIC


def _returns(origin, along, side, start, first, last, exit_station, radius):
    theta = np.linspace(0, np.pi, 17)
    bend = radius * (np.outer(np.sin(theta), along) + np.outer(1 - np.cos(theta), side))
    yield origin + start * along
    yield from origin + first * along + bend
    yield from origin + last * along + 4 * radius * side - bend[::-1]
    yield origin + exit_station * along + 4 * radius * side


def _minimum_bank_profile(route, pavement):
    """Least section crests for the bank floor, pinned ends and face grades.

    Ignore curvature and the deck here. Each face bounds the height
    difference across its panel. Propagate lower bounds in both directions.
    """
    rise, upper = face_difference_bounds(
        len(route.station) - 1, *pavement.longitudinal_grade_terms(route)
    )
    if np.any(rise > upper + 1e-7):
        return None
    low, high = pavement.offset_bounds()
    floor = route.floor - low
    ends = [0, -1]
    floor[ends] = np.maximum(floor[ends], pavement.prior[ends])
    for i, step in enumerate(rise):
        floor[i + 1] = max(floor[i + 1], floor[i] + step)
    for i in reversed(range(len(upper))):
        floor[i] = max(floor[i], floor[i + 1] - upper[i])
    if np.any(floor[ends] > pavement.prior[ends] + 1e-7):
        return None
    return floor + high


def _lower(line, ride, bridge, ground, patch, source, floors, extent, blocked):
    if not extent.covers(line) or line.distance(blocked) < ride.width / 2:
        return None
    sample = route_sections(line, ride.width, spread_miters=True)
    if sample is None:
        return None
    station, sections, cells, area = sample
    if not extent.covers(area) or area.intersects(blocked):
        return None
    under = shapely.intersects(cells, bridge.footprint)
    nodes = np.flatnonzero(np.r_[under, False] | np.r_[False, under])
    if not len(nodes):
        return None
    cap = (
        bridge.span.height(sections[nodes]).min(axis=1)
        - bridge.thickness
        - CLEARANCE_M
        - 0.02
    )
    profile = pavement_edge_profile(
        patch, surface_index(patch), shapely.LineString(sections[0])
    )
    if profile is None:
        return None
    lower = water_clearance(source, floors, sections.mean(axis=1))
    route = PassageRoute(
        line, station, sections, area, ((0, nodes, cap),), lower, ride.material, ()
    )
    pavement = sample_profile(route, ground, edge_profiles=(profile, None))
    minimum = _minimum_bank_profile(route, pavement)
    if minimum is None or np.any(minimum[nodes] > cap + 1e-7):
        return None
    solved = solve_profiles([route], [pavement], [bridge], [0], fixed_decks=True)
    if solved is None:
        return None
    return floor_mesh(route, solved[0][0], pavement)


def lower_bank_ride(
    ride, crossings, ground, junctions, source, water, bodies, extent, blocked
):
    """Try the mapped alignment before longer folds on each dry side."""
    axis = ride.bank.axis
    contacts = list(transverse_contacts(axis, crossings, bodies))
    if len(contacts) != 1 or not water:
        return ride
    index, entry, exit_station = contacts[0]
    bridge = crossings[index]
    reach = ride.approach.length
    start = reach - shapely.get_segments(ride.through)[0].length + ride.width / 2
    if not 0 < start < entry < exit_station < reach:
        return ride
    origin = np.asarray(axis.coords[0])
    along = (axis.coords[1] - origin) / reach
    side = along[::-1] * [1, -1]
    edge = axis.interpolate(start)
    patch = next((j.mesh for j in junctions if j.footprint.covers(edge)), None)
    if patch is None:
        return ride
    floors = [(shape, body) for body, shape in water]
    hazards = shapely.union_all(
        [blocked, bodies, *(c.footprint for c in crossings if c is not bridge)]
    )
    ends = np.arange(
        exit_station + ride.width,
        min(axis.length, exit_station + PROFILE_REACH_M),
        ride.width,
    )
    if not len(ends):
        return ride
    candidates = []
    for end in ends[ends > reach + 3 * ride.width]:
        tail = substring(axis, end - 3 * ride.width, end)
        if not extent.covers(tail) or not tail.length:
            continue
        a, b = np.array(tail.coords)[-2:]
        across = (b - a)[::-1] * [-1, 1] / np.linalg.norm(b - a)
        z = ground.heights(
            b + np.linspace(-0.5, 0.5, 11)[:, None] * ride.width * across
        )
        if np.max(abs(np.diff(z))) > LANDING_CROSSFALL * ride.width / 10:
            continue
        candidates.append((False, end, substring(axis, start, end)))
        for radius in [1.25 * ride.width, ride.width]:
            first = entry - radius - ride.width * 0.75
            if first <= start:
                continue
            for last in np.arange(start, -start, -ride.width):
                for lateral in (side, -side):
                    bends = _returns(
                        origin,
                        along,
                        lateral,
                        start,
                        first,
                        last,
                        reach + radius,
                        radius,
                    )
                    candidates.append(
                        (True, end, shapely.LineString([*bends, *tail.coords]))
                    )
    # Prefer any fit on the source line. Otherwise retain the most mapped
    # length and minimize the length of the folded portion at that contact.
    for _, end, line in sorted(
        candidates, key=lambda row: (row[0], row[1], row[2].length)
    ):
        if not line.is_simple:
            continue
        approach = shapely.LineString([origin, *line.coords])
        through = shapely.LineString([*line.coords[::-1], *ride.through.coords[1:]])
        if not approach.is_simple or not through.is_simple:
            continue
        floor = _lower(
            line, ride, bridge, ground, patch, source, floors, extent, hazards
        )
        if floor is not None:
            return replace(
                ride,
                approach=approach,
                through=through,
                passage=floor,
                bank=GroundRouteReplacement(
                    ride.bank.source, substring(axis, start, end)
                ),
            )
    return ride


def share_bank_passage(ride, transport, extent, blocked):
    """Join an unbranched parallel footway cut twice by the same ramp."""
    if ride.passage is None:
        return ride
    node = shapely.Point(ride.approach.coords[0])
    end = np.asarray(ride.approach.coords[-1])
    direction = end - ride.approach.coords[-2]
    corner = end + direction * (ride.width / np.linalg.norm(direction))
    junctions = {
        point
        for geom, tags in transport
        if tags.get("class") == "path" and not tags.get("brunnel")
        for segment in shapely.get_parts(geom)
        if segment.geom_type == "LineString" and segment.length
        for point in (segment.coords[0], segment.coords[-1])
    }
    matches = []
    for geom, tags in transport:
        if (
            tags.get("subclass") != "footway"
            or tags.get("brunnel")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or tags.get("indoor")
            or tags.get("level")
            or not at_grade_width(tags)
        ):
            continue
        for part in shapely.get_parts(geom):
            if part.geom_type != "LineString" or not part.is_simple or not part.length:
                continue
            if node.distance(shapely.Point(part.coords[-1])) < PASSAGE_WIDTH_M:
                part = part.reverse()
            if node.distance(shapely.Point(part.coords[0])) >= PASSAGE_WIDTH_M:
                continue
            station = part.project(shapely.Point(end))
            if not 0 < station < part.length:
                continue
            old = substring(part, 0, station)
            if any(point in junctions for point in old.coords[1:-1]):
                continue
            if len(shapely.get_parts(old.intersection(ride.passage.footprint))) < 2:
                continue
            link = shapely.LineString([end, corner, old.coords[-1]])
            if link.length > PROFILE_REACH_M or not link.is_simple:
                continue
            area = link.buffer(ride.width / 2, cap_style="flat")
            if (
                not extent.covers(area)
                or area.intersects(blocked)
                or area.intersection(ride.passage.footprint).area > 1e-5
            ):
                continue
            matches.append(
                (link, GroundRouteReplacement(ground_route_source(part, tags), old))
            )
    if len(matches) != 1:
        return ride
    link, claim = matches[0]
    return replace(ride, walk=link, walk_claim=claim)


def draw_bank_returns(meshes, junctions, crossings, native, floors, water):
    """Close the bank below a crossing without sealing the lower portals."""
    openings = shapely.union_all([floor.footprint for floor in floors])
    excluded = water.union(openings)
    for crossing in crossings:
        if not crossing.footprint.intersects(openings):
            continue
        zone = crossing.footprint.buffer(2e-6).difference(excluded)
        for junction in junctions:
            if not zone.intersects(junction.footprint):
                continue
            contacts = retaining_surface_contacts(
                junction.mesh, zone, native.edges, native.heights
            )
            if contacts is not None:
                edges, heights = contacts
                keep = np.linalg.norm(edges[:, 1, :2] - edges[:, 0, :2], axis=1) > 1e-6
                vertical_faces(meshes, "retaining wall", edges[keep], heights[keep])


def _match_split_edges(points, triangles, bounds):
    """Keep each T-junction on the height profile of its unsplit neighbour."""
    ends = triangles[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
    nodes, sides = shapely.STRtree(shapely.linestrings(points[ends])).query(
        shapely.points(points), "dwithin", 1e-6
    )
    interior = (nodes[:, None] != ends[sides]).all(axis=1)
    if not interior.any():
        return bounds
    nodes = nodes[interior]
    pairs = ends[sides[interior]]
    a, b = points[pairs].transpose(1, 0, 2)
    delta = b - a
    t = np.sum((points[nodes] - a) * delta, axis=1) / np.sum(delta**2, axis=1)
    rows = coo_matrix(
        (
            np.c_[t - 1, -t, np.ones(len(t))].ravel(),
            (np.arange(len(t)).repeat(3), np.c_[pairs, nodes].ravel()),
        ),
        shape=(len(t), len(points)),
    )
    matrix, limits = bounds
    # XY is rounded to micrometres. Allow submicrometre interpolation
    # error at fixed contacts, well inside the surface contact tolerance.
    return vstack([matrix, rows, -rows], format="csc"), np.r_[
        limits, np.full(2 * len(t), 1e-7)
    ]


def grade_bank_exit(vertices, faces, ride, protected):
    """Fit the fork, keeping ramp seams and the surrounding ground fixed."""
    return _fit_paths(
        vertices,
        faces,
        [ride.walk],
        ride.walk,
        ride.width * 2,
        PASSAGE_WIDTH_M,
        protected.union(ride.passage.footprint),
    )


def _preserve_walk_slopes(patch, polygons, walks, bounds):
    # An access that touches fixed stairs may need a separate redesign.
    # Do not steepen it while grading the adjoining path.
    zones = []
    for walk in walks:
        for leg in shapely.get_segments(walk):
            if not leg.length:
                continue
            area = leg.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat")
            normal = np.subtract(*leg.coords)[::-1] * [-1, 1]
            zones.extend(
                (
                    LandingZone(area, leg),
                    LandingZone(area, shapely.LineString([(0, 0), normal])),
                )
            )
    limits = landing_constraints(patch, polygons, zones)
    if limits is None:
        return bounds
    matrix, lower = limits
    upper = np.maximum(lower, abs(matrix @ patch.vertices[:, 2]))
    return vstack([bounds[0], matrix], format="csc"), np.r_[bounds[1], upper]


def _fit_paths(
    vertices,
    faces,
    lines,
    route,
    shoulder,
    width,
    fixed_area,
    *,
    preserve=(),
    bend=0.0,
    level_port=None,
):
    window = route.buffer(shoulder)
    low, high = np.asarray(window.bounds).reshape(2, 2)
    xy = vertices[faces, :2]
    local = np.flatnonzero(
        ((xy.min(axis=1) <= high) & (xy.max(axis=1) >= low)).all(axis=1)
    )
    shapes = shapely.polygons(xy[local])
    active = shapely.intersects(shapes, window)
    chosen = local[active]
    ids, indices = np.unique(faces[chosen], return_inverse=True)
    if not len(ids):
        return vertices
    polygons = shapes[active]
    # The terrain partition duplicates vertices along triangle boundaries.
    # Keep one elevation at each XY and pin it if any incident face is fixed.
    points, first, owner = np.unique(
        vertices[ids, :2], axis=0, return_index=True, return_inverse=True
    )
    if np.any(abs(vertices[ids, 2] - vertices[ids[first[owner]], 2]) > 1e-6):
        return vertices
    patch = Mesh(vertices[ids[first]], owner[indices].reshape(-1, 3))
    fixed_faces = ~active | shapely.intersects(shapes, fixed_area)
    rim = vertices[faces[local[fixed_faces]].ravel(), :2]
    pinned = ~shapely.contains_xy(window, *points.T)
    pinned[
        shapely.STRtree(shapely.points(points)).query(
            shapely.points(rim), "intersects"
        )[1]
    ] = True
    zones = [
        LandingZone(segment.buffer(width / 2, cap_style="flat"), segment)
        for line in lines
        for segment in shapely.get_segments(line)
    ]
    bounds = landing_constraints(patch, polygons, zones)
    if bounds is None:
        return vertices
    if preserve:
        bounds = _preserve_walk_slopes(patch, polygons, preserve, bounds)
    bounds = _match_split_edges(points, patch.triangles, bounds)
    frames = np.tile(np.eye(2), (len(chosen), 1, 1))
    prior = _face_gradients(
        patch.vertices[:, :2], patch.triangles, patch.vertices[:, 2]
    )
    frames /= np.maximum(1, np.linalg.norm(prior, axis=1))[:, None, None]
    frames[shapely.intersects(polygons, route.buffer(width / 2))] = (
        np.eye(2) / MAXIMUM_GRADE
    )
    fixed = dict(zip(np.flatnonzero(pinned), patch.vertices[pinned, 2], strict=True))
    if level_port is not None:
        incident = shapely.intersects(polygons, shapely.LineString(level_port.edge))
        for node in np.unique(patch.triangles[incident]):
            if node in fixed and abs(fixed[node] - level_port.elevation) > 1e-7:
                return vertices
            fixed[node] = level_port.elevation
    fitted = fit_surface_heights(
        patch,
        frames,
        fixed=fixed,
        ceiling=bounds,
        area_weighted=True,
        bend_length_m=bend,
    )
    if fitted.mesh is None:
        return vertices
    result = vertices.copy()
    result[ids, 2] = fitted.mesh.vertices[owner, 2]
    return result


# Leave space for the terrain to return to its fixed boundary elevations.
BANK_SHOULDER_M = 6.0


def _continuation(claim, transport, domain):
    """Follow only the remainder of the exact part used by this replacement."""
    start, end = map(shapely.Point, (claim.axis.coords[0], claim.axis.coords[-1]))
    if not domain.contains(end):
        return None
    candidates = []
    for geom, tags in transport:
        for part in shapely.get_parts(geom):
            if (
                part.geom_type != "LineString"
                or ground_route_source(part, tags) != claim.source
            ):
                continue
            if (
                not part.dwithin(end, 1e-6)
                or not part.dwithin(start, 1e-6)
                or not part.is_simple
            ):
                continue
            if part.project(start) > part.project(end):
                part = part.reverse()
            claimed = substring(part, part.project(start), part.project(end))
            if claimed.hausdorff_distance(claim.axis) > 1e-6:
                continue
            tail = substring(part, part.project(end), part.length)
            if tail.length < RIDER_WIDTH_M:
                continue
            contact = tail.intersection(domain.boundary)
            if not contact.is_empty:
                stations = shapely.line_locate_point(
                    tail, shapely.points(shapely.get_coordinates(contact))
                )
                tail = substring(tail, 0, min(stations))
            if tail.length >= RIDER_WIDTH_M:
                candidates.append(tail)
    return candidates[0] if len(candidates) == 1 else None


def bank_continuations(ride, transport, extent, fixed):
    if ride.passage is None:
        return ride
    domain = extent.buffer(-BANK_SHOULDER_M).difference(fixed.buffer(ride.width / 2))
    paths = []
    for name, claim in (
        ("approach", ride.bank),
        ("walk", ride.walk_claim),
        ("bypass", ride.replacement),
    ):
        if (
            claim is not None
            and (line := _continuation(claim, transport, domain)) is not None
        ):
            paths.append((name, line))
    # A short lateral access can fall entirely inside the graded shoulder.
    # Include it in the same solve where its full strip is available.
    side_walks, constrained = [], []
    walk = dict(paths).get("walk")
    if walk is not None:
        for geom, tags in transport:
            if (
                tags.get("subclass") != "footway"
                or tags.get("brunnel")
                or tags.get("level")
                or tags.get("indoor")
                or tags.get("access") in NON_PUBLIC
                or tags.get("foot") in NON_PUBLIC
                or not at_grade_width(tags)
            ):
                continue
            for line in shapely.get_parts(geom):
                if (
                    line.geom_type != "LineString"
                    or not 0 < line.length <= BANK_SHOULDER_M
                ):
                    continue
                if (
                    line.boundary.dwithin(walk, 1e-6)
                    and not line.intersection(walk).length
                ):
                    (side_walks if domain.covers(line) else constrained).append(line)
    return replace(
        ride,
        continuations=tuple(paths),
        side_walks=tuple(side_walks),
        constrained_walks=tuple(constrained),
    )


def _refine_corridor(vertices, faces, route, spacing):
    """Separate path and shoreline contacts that share a coarse terrain face."""
    for _ in range(4):
        xy = vertices[faces, :2]
        low, high = np.asarray(route.bounds).reshape(2, 2)
        local = np.flatnonzero(
            (
                (xy.min(axis=1) <= high + RIDER_WIDTH_M)
                & (xy.max(axis=1) >= low - RIDER_WIDTH_M)
            ).all(axis=1)
        )
        close = local[
            shapely.dwithin(shapely.polygons(xy[local]), route, RIDER_WIDTH_M)
        ]
        edges = xy[close] - np.roll(xy[close], -1, axis=1)
        split = np.zeros(faces.shape, dtype=bool)
        split[close] = np.linalg.norm(edges, axis=2) > spacing
        if not split.any():
            break
        vertices, faces = split_edges(vertices, faces, split, prefer_compact=True)
    return vertices, faces


def grade_bank_paths(vertices, faces, ride, protected):
    """Fit the two ends independently. Keep the fork and its neighbours together."""
    paths = dict(ride.continuations)
    for names in (("approach", "walk"), ("bypass",)):
        lines = [paths[key] for key in names if key in paths]
        if not lines:
            if "walk" in names and ride.walk is not None:
                vertices = grade_bank_exit(vertices, faces, ride, protected)
            continue
        if "walk" in names and ride.walk is not None:
            lines.append(ride.walk)
            lines.extend(ride.side_walks)
        fixed = protected.union(ride.passage.footprint)
        if "bypass" in names:
            # Let the incoming tangent turn into the retained path. Pin
            # the preceding strip so shoulder smoothing cannot tilt it.
            join = shapely.LineString(ride.bypass.coords[-2:])
            reach = min(join.length, 1.5 * BANK_SHOULDER_M)
            lines.append(substring(join, join.length - reach, join.length))
            prior = substring(ride.bypass, 0, ride.bypass.length - reach)
            fixed = fixed.union(prior.buffer(RIDER_WIDTH_M / 2, cap_style="flat"))
        route = shapely.union_all(lines)
        # Give the whole paved width the path profile before considering
        # a narrower graded band. A coarse face can bind the edge to water.
        fitted = None
        for width in sorted(
            {ride.width, min(ride.width, 2 * PASSAGE_WIDTH_M), RIDER_WIDTH_M},
            reverse=True,
        ):
            for spacing in (RIDER_WIDTH_M, RIDER_WIDTH_M / 2):
                points, cells = _refine_corridor(vertices, faces, route, spacing)
                result = _fit_paths(
                    points,
                    cells,
                    lines,
                    route,
                    BANK_SHOULDER_M,
                    width,
                    fixed,
                    preserve=ride.constrained_walks
                    if ride.walk is not None and "walk" in names
                    else (),
                    bend=RIDER_WIDTH_M / 2,
                )
                if result is not points:
                    fitted = result, cells
                    break
            if fitted is not None:
                vertices, faces = fitted
                break
        else:
            if "walk" in names and ride.walk is not None:
                vertices = grade_bank_exit(vertices, faces, ride, protected)
    return vertices, faces
