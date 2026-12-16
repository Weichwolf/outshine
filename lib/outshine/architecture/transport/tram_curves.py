"""Round tram axes inside their source corridor, away from fixed contacts."""

from itertools import permutations

import numpy as np
import shapely

from .horizontal import corner, tangent_arcs
from .rail_hardware import RailRecipe
from .rail_parameters import TRAM_BED_WIDTH_M
from .rail_routes import surface_rail_chains
from .rail_turnouts import course_ends
from .route_tiles import geography
from .tram_rails import RAIL_HEAD_WIDTH_M

PREFERRED_RADIUS_M = 20.0
MINIMUM_RADIUS_M = 12.0
MAXIMUM_SHIFT_M = 0.45
CHORD_ERROR_M = 0.002
RAIL_ENVELOPE_M = RailRecipe().gauge_m + 2 * RAIL_HEAD_WIDTH_M


def _bed_blocked(turn, obstacles):
    return (
        obstacles.query(shapely.LineString(turn), "dwithin", TRAM_BED_WIDTH_M / 2).size
        > 0
    )


def _track_candidates(chain, xy, contacts, shared, obstacles, route, axes):
    locked = np.asarray([node in contacts or node.cut is not None for node in chain])
    locked[[0, -1]] = True
    for index, turn in tangent_arcs(
        xy,
        locked,
        # Minimize lateral displacement where rails follow the street axis.
        preferred_radius=np.asarray(
            [
                MINIMUM_RADIUS_M if n in shared else PREFERRED_RADIUS_M
                for n in chain[1:-1]
            ]
        ),
        minimum_radius=MINIMUM_RADIUS_M,
        max_shift=MAXIMUM_SHIFT_M,
        error=CHORD_ERROR_M,
        guard=TRAM_BED_WIDTH_M,
    ):
        replaced = shapely.LineString([turn[0], xy[index], turn[-1]])
        nearby = axes.query(replaced, "dwithin", RAIL_ENVELOPE_M)
        neighbours = axes.geometries[nearby[nearby != route]]
        near_endpoint = any(
            line.boundary.dwithin(replaced, RAIL_ENVELOPE_M) for line in neighbours
        )
        diverging = not near_endpoint and any(
            replaced.disjoint(line) and not _clears_crossing(turn, xy, index, line)
            for line in neighbours
        )
        if diverging or _bed_blocked(turn, obstacles):
            # Shorten both tangents about the pivot before indexing proposals.
            # The half-angle tangent is the ratio of chord to bisector length.
            legs = np.diff(np.asarray(replaced.coords), axis=0)
            lengths = np.linalg.norm(legs, axis=1)
            a, b = legs / lengths[:, None]
            cut = MINIMUM_RADIUS_M * np.linalg.norm(a - b) / np.linalg.norm(a + b)
            turn = xy[index] + min(1.0, cut / lengths[0]) * (turn - xy[index])
            if _bed_blocked(turn, obstacles):
                continue
            replaced = shapely.LineString([turn[0], xy[index], turn[-1]])
        yield index, (turn, replaced)


def _single_crossing(first, second, contact):
    hit = first.intersection(second)
    return (
        hit.geom_type == "Point"
        and first.crosses(second)
        and contact.dwithin(hit, TRAM_BED_WIDTH_M / 2)
    )


def _keeps_crossing(replaced, arc, neighbour, alternatives):
    contact = replaced.intersection(neighbour)
    if (
        contact.geom_type != "Point"
        or not replaced.crosses(neighbour)
        or contact.equals(shapely.Point(replaced.coords[1]))
        or np.any(np.all(np.asarray(neighbour.coords) == contact.coords[0], axis=1))
        or not _single_crossing(arc, neighbour, contact)
    ):
        return False
    # Either curve can be rejected later. Keep the same transverse crossing
    # in every combination of original tangents and proposed arcs.
    for turn, original in alternatives.values():
        other = shapely.LineString(turn)
        if original.intersects(replaced):
            if not all(
                _single_crossing(first, second, contact)
                for first, second in (
                    (replaced, original),
                    (arc, original),
                    (replaced, other),
                    (arc, other),
                )
            ):
                return False
        elif not (
            original.disjoint(arc) and other.disjoint(replaced) and other.disjoint(arc)
        ):
            return False
    return True


def _clears_crossing(turn, xy, index, neighbour, forks=()):
    """Trace a narrowing gap back to a crossing or a shared turnout."""
    distances = shapely.distance(shapely.points(turn), neighbour)
    approach, departure = xy[:index][::-1], xy[index + 1 :]
    if distances[0] > distances[-1]:
        distances = distances[::-1]
        turn = turn[::-1]
        approach, departure = departure, approach
    if not np.all(np.diff(distances) > 0):
        return False
    previous, gap = turn[-1], distances[-1]
    for point in departure:
        if gap > RAIL_ENVELOPE_M:
            break
        segment = shapely.LineString([previous, point])
        farther = shapely.Point(point).distance(neighbour)
        if farther <= gap or segment.distance(neighbour) < gap - 1e-7:
            return False
        previous, gap = point, farther
    if gap <= RAIL_ENVELOPE_M:
        return False
    previous, gap = turn[0], distances[0]
    for point in approach:
        segment = shapely.LineString([previous, point])
        if segment.crosses(neighbour):
            return True
        closer = shapely.Point(point).distance(neighbour)
        if closer >= gap or segment.distance(neighbour) < closer - 1e-7:
            return False
        previous, gap = point, closer
    return tuple(previous) in forks


def _separated(turn, replaced, route, axes, tracks, proposals, xy, index, forks):
    arc = shapely.LineString(turn)
    neighbours = tracks.query(replaced, "dwithin", TRAM_BED_WIDTH_M + MAXIMUM_SHIFT_M)
    neighbours = neighbours[neighbours != route]
    prior = shapely.distance(replaced, axes[neighbours])
    clearance = shapely.distance(arc, axes[neighbours])
    combined = tracks.geometries[neighbours]
    # At a crossing, compare both shapes against the same moving neighbour.
    required = np.where(
        prior <= RAIL_ENVELOPE_M, shapely.distance(replaced, combined), prior
    )
    if np.any(
        shapely.distance(arc, combined) < np.minimum(required, TRAM_BED_WIDTH_M) - 1e-7
    ):
        return False
    if np.any(clearance < np.minimum(prior, TRAM_BED_WIDTH_M) - 1e-7):
        return False
    return all(
        _keeps_crossing(replaced, arc, axes[i], proposals[i])
        if distance == 0
        else _clears_crossing(turn, xy, index, axes[i], forks.get(i, ()))
        for i, distance in zip(neighbours, prior, strict=True)
        if distance <= RAIL_ENVELOPE_M
    )


def _paired_bends(chain, xy, candidates, contacts, obstacles, route, tracks):
    """Replace two competing bends by one arc tangent to both outer legs."""
    if len(chain) < 4 or not candidates:
        return {}
    vectors = np.diff(xy, axis=0)
    spans = np.linalg.norm(vectors, axis=1)
    headings = np.unwrap(np.arctan2(vectors[:, 1], vectors[:, 0]))
    angles = np.diff(headings)
    sweep = angles[:-1] + angles[1:]
    tangent = MINIMUM_RADIUS_M * np.tan(abs(angles) / 2)
    paired = (
        (angles[:-1] * angles[1:] > 0)
        & (abs(sweep) < np.pi / 2)
        & (tangent[:-1] + tangent[1:] > spans[1:-1])
    )
    pairs = {}
    for k in np.flatnonzero(paired):
        i = k + 1
        if (i in candidates) == (i + 1 in candidates) or i - 1 in pairs:
            continue
        if any(node.cut is not None or node in contacts for node in chain[i : i + 2]):
            continue
        # Distances from the two knots to the intersection of the outer lines.
        offsets = spans[i] * np.sin(angles[k : k + 2][::-1]) / np.sin(sweep[k])
        cut = MINIMUM_RADIUS_M * np.tan(abs(sweep[k]) / 2)
        trims = cut - offsets
        if i - 2 in pairs:
            left = pairs[i - 2][-1]
        else:
            left = candidates[i - 1][-1] if i - 1 in candidates else xy[i - 1]
        right = candidates[i + 2][0] if i + 2 in candidates else xy[i + 2]
        free = np.linalg.norm(xy[i : i + 2] - [left, right], axis=1)
        guard = [
            TRAM_BED_WIDTH_M
            if j in (0, len(xy) - 1) or chain[j] in contacts or chain[j].cut is not None
            else CHORD_ERROR_M
            for j in (i - 1, i + 2)
        ]
        if np.any(trims <= 0) or np.any(free - trims < guard):
            continue
        pivot = xy[i] + offsets[0] * vectors[k] / spans[k]
        turn, _ = corner(
            pivot[None],
            0,
            sweep[k],
            headings[k],
            cut,
            {"model": "circle", "radius_m": MINIMUM_RADIUS_M, "error_m": CHORD_ERROR_M},
        )
        arc = shapely.LineString(turn)
        prior = shapely.LineString([turn[0], xy[i], xy[i + 1], turn[-1]])
        if not prior.buffer(MAXIMUM_SHIFT_M).covers(arc) or _bed_blocked(
            turn, obstacles
        ):
            continue
        near = tracks.query(arc, "dwithin", TRAM_BED_WIDTH_M + MAXIMUM_SHIFT_M)
        if np.any(near != route):
            continue
        pairs[i] = turn
    return pairs


def tram_corners(graph, project, protected):
    chains = list(surface_rail_chains(graph, kind="transit", mode="tram"))
    courses = [
        project(*np.asarray([geography(node.point) for node in chain]).T)
        for chain in chains
    ]
    axes = np.asarray([shapely.LineString(xy) for xy in courses], dtype=object)
    obstacles = shapely.STRtree(protected)
    shared = {pair.rail for pair in graph.contacts if pair.shared_alignment}
    contacts = {pair.rail for pair in graph.contacts if not pair.shared_alignment}
    contacts.update(portal.ground for portal in graph.portals)
    raw = shapely.STRtree(axes)
    proposals = [
        dict(_track_candidates(chain, xy, contacts, shared, obstacles, route, raw))
        if len(chain) > 2 and axis.is_simple
        else {}
        for route, (chain, xy, axis) in enumerate(
            zip(chains, courses, axes, strict=True)
        )
    ]
    tracks = shapely.STRtree(
        [
            shapely.MultiLineString([xy, *(turn for turn, _ in options.values())])
            for xy, options in zip(courses, proposals, strict=True)
        ]
    )
    # Only a mapped three-arm junction can justify a shared endpoint.
    forks = [{} for _ in chains]
    for arms in course_ends(zip(chains, axes, strict=True)).values():
        if len(arms) == 3:
            for (route, side), (other, _) in permutations(arms, 2):
                point = courses[route][0 if side == 0 else -1]
                forks[route].setdefault(other, set()).add(tuple(point))
    turns = {}
    for route, (chain, xy, options) in enumerate(
        zip(chains, courses, proposals, strict=True)
    ):
        candidates = {
            index: turn
            for index, (turn, replaced) in options.items()
            if _separated(
                turn,
                replaced,
                route,
                axes,
                tracks,
                proposals,
                xy,
                index,
                forks[route],
            )
        }
        if not candidates:
            continue
        pairs = _paired_bends(chain, xy, candidates, contacts, obstacles, route, tracks)
        segments = [
            pairs.get(i, candidates.get(i, xy[i : i + 1]))
            for i in range(len(xy))
            if i - 1 not in pairs
        ]
        if not shapely.LineString(np.concatenate(segments)).is_simple:
            continue
        for i, turn in candidates.items():
            turns[tuple(node.point for node in chain[i - 1 : i + 2])] = turn
        for i, turn in pairs.items():
            turns[tuple(node.point for node in chain[i - 1 : i + 3])] = turn
    return turns


def pinned_bend(xy):
    """Round a bend through a fixed junction, retaining both outside tangents."""
    edges = np.diff(xy, axis=0)
    available = np.linalg.norm(edges, axis=1) - TRAM_BED_WIDTH_M
    if np.any(available <= 0):
        return None
    headings = np.unwrap(np.arctan2(edges[:, 1], edges[:, 0]))
    angle = headings[1] - headings[0]
    if not 1e-5 < abs(angle) < np.pi / 2:
        return None
    # Divide the tangent change by room on each side. A reverse bend
    # cancels the lateral offset so the middle arc passes through the pin.
    alpha = abs(angle) * available / available.sum()
    beta = 2 * np.arcsin(np.sin(alpha / 2) / np.sqrt(2))
    radius = min(
        PREFERRED_RADIUS_M,
        np.min(available / (2 * np.sin(beta) + np.sin(alpha))),
        TRAM_BED_WIDTH_M / 2 / (1 - np.cos(alpha.max())),
    )
    if radius < MINIMUM_RADIUS_M:
        return None
    recipe = {"model": "circle", "radius_m": radius, "error_m": CHORD_ERROR_M}

    def half(heading, offset, reverse):
        start = xy[1]
        heading += offset
        parts = [start[None, :]]
        for sweep in (-offset - reverse, reverse):
            cut = radius * np.tan(abs(sweep) / 2)
            pivot = start + cut * np.array([np.cos(heading), np.sin(heading)])
            points, _ = corner(pivot[None, :], 0, sweep, heading, cut, recipe)
            parts.append(points[1:])
            start = points[-1]
            heading += sweep
        return np.vstack(parts)

    sign = np.sign(angle)
    a = half(headings[0] + np.pi, sign * alpha[0], sign * beta[0])
    b = half(headings[1], -sign * alpha[1], -sign * beta[1])
    return np.vstack((a[:0:-1], b))
