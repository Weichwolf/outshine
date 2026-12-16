"""Fit closely spaced switch bends together inside the tram corridor."""

from collections import Counter

import numpy as np
import shapely
from shapely.ops import substring

from .horizontal import tangent_arcs
from .rail_hardware import RailRecipe
from .rail_parameters import TRAM_BED_WIDTH_M
from .rail_turnouts import course_ends, minimum_switch_stem, track_layout
from .tram_curves import (
    CHORD_ERROR_M,
    MAXIMUM_SHIFT_M,
    MINIMUM_RADIUS_M,
    PREFERRED_RADIUS_M,
    pinned_bend,
)
from .tram_rails import RAIL_HEAD_WIDTH_M


def _spur_candidates(graph, courses):
    """Prefer measured crossings to inferred near misses on either course."""
    ends = course_ends(courses)
    fixed = {pair.rail for pair in graph.contacts}
    fixed.update(portal.ground for portal in (*graph.portals, *graph.rail_cut_links))
    fixed.update(join.lower for join in graph.rail_layer_joins)
    fixed.update(edge.node for edge in graph.frontiers)
    index = shapely.STRtree([line for _, line in courses])
    candidates, gaps = [], []
    for node, arms in ends.items():
        if len(arms) != 1 or node in fixed:
            continue
        branch, side = arms[0]
        nodes, spur = courses[branch]
        if side:
            spur = spur.reverse()
        tip = shapely.Point(spur.coords[0])
        nearby = index.query(tip, "dwithin", MAXIMUM_SHIFT_M)
        others = nearby[nearby != branch]
        if len(others) != 1:
            continue
        main = int(others[0])
        trunk, line = courses[main]
        if trunk[0].domain != node.domain:
            continue
        # A returning siding already has a mapped join at its far end.
        # Ignore only that shared endpoint when checking for one crossing.
        far = nodes[0 if side else -1]
        returning = far in (trunk[0], trunk[-1]) and len(ends.get(far, ())) == 3
        gap = line.disjoint(spur)
        if gap:
            hit = line.interpolate(line.project(tip))
            sample = TRAM_BED_WIDTH_M / 2
            connector = shapely.LineString([hit, spur.coords[1]])
            if not connector.intersection(line).difference(hit.buffer(1e-7)).is_empty:
                continue
            if not any(
                shapely.Point(p).distance(line) >= TRAM_BED_WIDTH_M
                for p in spur.coords[1:]
            ):
                continue
        else:
            if not returning and not tip.dwithin(line, RAIL_HEAD_WIDTH_M / 2):
                continue
            hit = line.intersection(spur)
            if returning:
                hit = hit.difference(shapely.Point(spur.coords[-1]))
            if hit.geom_type != "Point" or not line.crosses(spur):
                continue
            sample = spur.project(hit)
            reach = TRAM_BED_WIDTH_M if returning else TRAM_BED_WIDTH_M / 2
            if sample > reach or sample >= tip.distance(shapely.Point(spur.coords[1])):
                continue
        station = line.project(hit)
        if min(station, line.length - station) < TRAM_BED_WIDTH_M:
            continue
        lead = np.subtract(spur.coords[1], hit.coords[0])
        tangent = np.subtract(
            line.interpolate(station + sample).coords[0],
            line.interpolate(station - sample).coords[0],
        )
        # Stay within the available lateral shift over one bed width.
        lateral = abs(lead[0] * tangent[1] - lead[1] * tangent[0])
        if lateral * TRAM_BED_WIDTH_M > MAXIMUM_SHIFT_M * abs(lead @ tangent):
            continue
        target = gaps if gap else candidates
        target.append((main, branch, node, side, station, hit))
    occupied = {i for main, branch, *_ in candidates for i in (main, branch)}
    return candidates, [
        g for g in gaps if g[0] not in occupied and g[1] not in occupied
    ]


def _spur_splits(courses, candidates):
    # Ambiguous overlapping repairs keep their mapped layout.
    counts = Counter(i for main, branch, *_ in candidates for i in (main, branch))
    result = list(courses)
    repairs = []
    for main, branch, node, side, station, hit in candidates:
        if counts[main] != 1 or counts[branch] != 1:
            continue
        trunk, line = courses[main]
        nodes, spur = courses[branch]
        xy = np.array(spur.coords)
        xy[0 if side == 0 else -1] = hit.coords[0]
        result[branch] = nodes, shapely.LineString(xy)
        result[main] = (trunk[0], node), substring(line, 0, station)
        repairs.append((main, branch, len(result)))
        result.append(((node, trunk[-1]), substring(line, station, line.length)))
    return tuple(result), repairs


def tram_layout(graph, courses, features):
    def fit(lines):
        return track_layout(
            lines,
            TRAM_BED_WIDTH_M / 2,
            fit_exit=tram_exit_fitter(graph, lines, features),
        )

    crossings, gaps = _spur_candidates(graph, courses)
    mapped = fit(courses)
    plans = [crossings + gaps, crossings] if gaps and crossings else [crossings or gaps]
    for plan in plans:
        split, repairs = _spur_splits(courses, plan)
        if repairs:
            layout = fit(split)
            if _retains_turnouts(layout, repairs, mapped):
                return layout
    return mapped


def _retains_turnouts(layout, repairs, mapped):
    # Restore the original course IDs to verify every mapped switch survives.
    owners = {tail: main for main, _, tail in repairs}
    required = {frozenset(repair) for repair in repairs}
    retained = Counter()
    for switch in layout.turnouts:
        members = frozenset(switch.members)
        if members in required:
            required.remove(members)
        else:
            retained[frozenset(owners.get(i, i) for i in members)] += 1
    original = Counter(frozenset(s.members) for s in mapped.turnouts)
    return not required and retained >= original


def _mean_curve(xy, spans, half):
    """Integrate a moving mean of unit tangents, quadratic between window events."""
    knots = np.r_[0, np.cumsum(spans)]
    inner = knots[1:-1]
    stations = np.unique(np.r_[0, inner - half, inner + half, knots[-1]])
    segments = np.diff(xy, axis=0)

    def position(t):
        i = np.searchsorted(inner, t)
        return xy[i] + segments[i] * ((t - knots[i]) / spans[i])[:, None]

    velocity = (position(stations + half) - position(stations - half)) / (2 * half)
    dt = np.diff(stations)
    delta = np.diff(velocity, axis=0)
    magnitude = np.linalg.norm(delta, axis=1)
    start = velocity[:-1]
    # Peak curvature occurs at minimum speed within each quadratic piece.
    t = np.clip(-np.sum(start * delta, axis=1) / np.maximum(magnitude**2, 1e-24), 0, 1)
    speed = np.linalg.norm(start + delta * t[:, None], axis=1)
    cross = np.abs(start[:, 0] * delta[:, 1] - start[:, 1] * delta[:, 0])
    if np.any(speed < 1e-6) or np.any(cross * MINIMUM_RADIUS_M > dt * speed**3):
        return None
    counts = np.maximum(
        1, np.ceil(np.sqrt(dt * magnitude / (8 * CHORD_ERROR_M))).astype(int)
    )
    i = np.repeat(np.arange(len(dt)), counts)
    u = (np.arange(len(i)) - (np.cumsum(counts) - counts)[i] + 0.5) / counts[i]
    steps = (start[i] + u[:, None] * delta[i]) * (dt[i] / counts[i])[:, None]
    points = xy[0] + np.vstack(([0, 0], np.cumsum(steps, axis=0)))
    points[-1] = xy[-1]
    return points


def compound_exit(stem, exit):
    """Stop at the first long tangent so unrelated bends and tie-ins stay fixed."""
    spans = np.linalg.norm(np.diff(exit, axis=0), axis=1)
    gaps = np.flatnonzero(spans >= MINIMUM_RADIUS_M)
    if not gaps.size or gaps[0] == 0:
        return None
    end = gaps[0] + 1
    xy = np.vstack((stem[1], exit[: end + 1]))
    lengths = np.linalg.norm(np.diff(xy, axis=0), axis=1)
    if lengths.min() <= CHORD_ERROR_M:
        return None
    available = min(
        lengths[0] - minimum_switch_stem(RailRecipe()), lengths[-1] - CHORD_ERROR_M
    )
    for half in MINIMUM_RADIUS_M * np.array([0.25, 0.5, 2 / 3, 1.0]):
        if half > available:
            break
        points = _mean_curve(xy, lengths, half)
        if points is None:
            continue
        arc = shapely.LineString(points)
        if (
            arc.hausdorff_distance(shapely.LineString(xy))
            > TRAM_BED_WIDTH_M / 2 + MAXIMUM_SHIFT_M
        ):
            continue
        path = shapely.LineString(np.vstack((stem[:1:-1], points, exit[end + 1 :])))
        if path.is_simple:
            return path, shapely.LineString(points[1:-1]), end
    return None


def _next_bend(path, remaining, pinned):
    xy = np.asarray(path.coords)
    index = len(xy) - remaining
    bend = xy[index - 1 : index + 2]
    if pinned:
        points = pinned_bend(bend)
    else:
        arcs = tangent_arcs(
            bend,
            np.array([True, False, True]),
            preferred_radius=PREFERRED_RADIUS_M,
            minimum_radius=MINIMUM_RADIUS_M,
            max_shift=MAXIMUM_SHIFT_M,
            error=CHORD_ERROR_M,
            guard=TRAM_BED_WIDTH_M,
        )
        points = next((arc for _, arc in arcs), None)
    if points is not None:
        joined = shapely.LineString(np.vstack((xy[:index], points, xy[index + 1 :])))
        if joined.is_simple:
            return joined, shapely.LineString(points)
    return None


def tram_exit_fitter(graph, courses, features):
    locked = {pair.rail for pair in graph.contacts}
    locked.update(portal.ground for portal in graph.portals)
    locked.update(join.lower for join in graph.rail_layer_joins)
    obstacles = None
    pins = None

    def fit(index, stem, exit):
        nonlocal obstacles, pins
        nodes, line = courses[index]
        if any(n in locked or n.cut is not None for n in nodes[1:-1]):
            return
        candidate = compound_exit(stem, exit)
        if candidate is None:
            return
        if obstacles is None:
            obstacles = shapely.STRtree(
                [geom for name, geom, _ in features if name in ("building", "water")]
            )
        if obstacles.query(candidate[1], "dwithin", TRAM_BED_WIDTH_M / 2).size:
            return
        path, arc, end = candidate
        resampled = len(nodes) != len(line.coords)
        if resampled or end + 1 < len(exit):
            if pins is None:
                pins = {
                    node.point
                    for route in graph.paths
                    if route.attributes.domain[0] == "tram"
                    and route.attributes.domain[1] != 0
                    for node in route.nodes
                }
            if resampled and any(node.point in pins for node in nodes[1:-1]):
                return
        if end + 1 < len(exit):
            ordered = nodes if tuple(exit[0]) == line.coords[0] else nodes[::-1]
            extension = _next_bend(
                path, len(exit) - end, not resampled and ordered[end].point in pins
            )
            if (
                extension is not None
                and not obstacles.query(
                    extension[1], "dwithin", TRAM_BED_WIDTH_M / 2
                ).size
            ):
                yield extension[0], shapely.MultiLineString([arc, extension[1]])
        yield path, arc

    return fit
