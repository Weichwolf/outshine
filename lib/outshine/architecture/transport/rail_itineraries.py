"""Select a static journey between stops on fitted tracks in local metres."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from heapq import heappop, heappush
from itertools import pairwise

import numpy as np
import shapely
from scipy.spatial import cKDTree
from shapely.ops import substring

from .rail_hardware import RailRecipe
from .rail_parameters import RAIL_CONTACT_TOLERANCE_M
from .rail_switch_hardware import SwitchMeshes, plan_switch_hardware, switch_meshes
from .rail_turnouts import MINIMUM_TURN_RADIUS_M, TURN_CHORD_ERROR_M
from .tram_rails import RAIL_HEAD_WIDTH_M


@dataclass(frozen=True, slots=True)
class FixedRailTrack:
    axis: shapely.LineString
    gauge_m: float
    heights: Callable[[np.ndarray], np.ndarray]


def _layout_tracks(owner, layout):
    for axis in layout.fixed_axes:
        yield owner, axis, None
    for j, turn in enumerate(layout.turnouts):
        yield owner, turn.main, (j, False)
        yield owner, turn.branch, (j, True)


def _tracks(formations):
    for i, (bed, _) in enumerate(formations):
        if isinstance(bed, FixedRailTrack):
            yield i, bed.axis, None
            continue
        if bed.deck_hardware:
            continue
        if bed.layout is None:
            for axis in bed.running_axes or (shapely.LineString(bed.centreline),):
                yield i, axis, None
            continue
        yield from _layout_tracks(i, bed.layout)


def _shared_lead(tracks, nearby, point):
    """A turnout lists the common approach once per switch position."""
    if len(nearby) != 2:
        return False
    (owner, main, position), (other, branch, alternate) = (tracks[i] for i in nearby)
    if (
        owner != other
        or position is None
        or alternate != (position[0], not position[1])
    ):
        return False
    a = main.interpolate(main.project(point))
    b = branch.interpolate(branch.project(point))
    return a.dwithin(b, RAIL_CONTACT_TOLERANCE_M)


def _journey_tracks(tracks, start, end):
    """Cut only the routing axes at stops. Keep the physical switch arms whole."""
    tracks = list(tracks)
    if not tracks:
        return tracks, start, end
    axes = np.asarray([axis for _, axis, _ in tracks])
    stops = [start, end]
    cuts = defaultdict(set)
    for index, point in enumerate(shapely.points(stops)):
        nearby = np.flatnonzero(shapely.dwithin(axes, point, RAIL_HEAD_WIDTH_M / 2))
        exact = nearby[shapely.dwithin(axes[nearby], point, RAIL_CONTACT_TOLERANCE_M)]
        # A rounded alignment can move a stop. Keep both wheel centres on their
        # rail heads and never project across a gap or choose between branches.
        if (
            not len(exact)
            and len(nearby) != 1
            and not _shared_lead(tracks, nearby, point)
        ):
            continue
        for i in exact if len(exact) else nearby:
            axis = axes[i]
            station = axis.project(point)
            if (
                RAIL_CONTACT_TOLERANCE_M
                < station
                < axis.length - RAIL_CONTACT_TOLERANCE_M
            ):
                cuts[i].add(station)
                if not len(exact):
                    stops[index] = axis.interpolate(station).coords[0]
    if not cuts:
        return tracks, *stops
    result = []
    for i, (owner, axis, position) in enumerate(tracks):
        if i not in cuts:
            result.append(tracks[i])
            continue
        for a, b in pairwise([0, *sorted(cuts[i]), axis.length]):
            result.append((owner, substring(axis, a, b), position))
    return result, *stops


def _seat(bed, section):
    if isinstance(bed, FixedRailTrack):
        return bed.heights(section)
    return bed.surface.partition_heights(section)


def _meets(bed, neighbor, point, direction):
    if bed.gauge_m != neighbor.gauge_m:
        return False
    if bed is neighbor:
        return True
    offset = direction[::-1] * [-1, 1] * ((bed.gauge_m + RAIL_HEAD_WIDTH_M) / 2)
    section = np.array([point - offset, point, point + offset])
    delta = _seat(bed, section) - _seat(neighbor, section)
    return np.all(np.abs(delta) <= RAIL_CONTACT_TOLERANCE_M)


def _connections(tracks, start, end, formations=None):
    # Each end represents entering a track. Its opposite end is the exit.
    ends = np.array([np.asarray(a.coords)[[0, -1]] for _, a, _ in tracks]).reshape(
        -1, 2
    )
    adjacent = np.array([np.asarray(a.coords)[[1, -2]] for _, a, _ in tracks]).reshape(
        -1, 2
    )
    tangent = adjacent - ends
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    tree = cKDTree(ends)
    origins, targets = (
        ((), ())
        if start is None and end is None
        else tree.query_ball_point([start, end], RAIL_CONTACT_TOLERANCE_M)
    )
    goals = set(targets)
    terminals = goals.union(origins)
    # Two chords meeting at a tangent can each deviate by half their arc angle.
    cosine = 2 * (1 - TURN_CHORD_ERROR_M / MINIMUM_TURN_RADIUS_M) ** 2 - 1

    @cache
    def successors(exit_id):
        if exit_id in terminals:
            return ()
        owner = tracks[exit_id // 2][0]
        return tuple(
            other
            for other in tree.query_ball_point(ends[exit_id], RAIL_CONTACT_TOLERANCE_M)
            if tangent[other] @ tangent[exit_id] <= -cosine
            and (
                formations is None
                or _meets(
                    formations[owner][0],
                    formations[tracks[other // 2][0]][0],
                    ends[exit_id],
                    tangent[exit_id],
                )
            )
        )

    return origins, goals, successors


def connects_both_ways(formations, candidate):
    """Every end of the proposed formation must join an existing track in both directions."""
    network = [*formations, candidate]
    tracks = list(_tracks(network))
    _, _, successors = _connections(tracks, None, None, network)
    return all(
        any(tracks[j // 2][0] != owner and i in successors(j) for j in successors(i))
        for k, (owner, _, _) in enumerate(tracks)
        if owner == len(formations)
        for i in (2 * k, 2 * k + 1)
    )


def _shortest(lengths, origins, goals, successors, excluded):
    previous = {}
    pending = [(0, -1, -1)]
    while pending:
        cost, entry, parent = heappop(pending)
        if entry in previous:
            continue
        previous[entry] = parent
        if entry ^ 1 in goals:
            path = []
            while entry != -1:
                path.append(entry)
                entry = previous[entry]
            return cost, path[::-1]
        for other in origins if entry == -1 else successors(entry ^ 1):
            if other not in previous and other // 2 not in excluded:
                heappush(pending, (cost + lengths[other // 2], other, entry))
    return None


def _arm_active(bed, position):
    index, branch = position
    turn = bed.layout.turnouts[index]
    return (turn.branch if branch else turn.main) in bed.running_axes


def _select_path(tracks, formations, start, end):
    connections = _connections(tracks, start, end, formations)
    lengths = [axis.length for _, axis, _ in tracks]
    pending = []
    seen = set()

    def enqueue(excluded):
        if excluded in seen:
            return
        seen.add(excluded)
        candidate = _shortest(lengths, *connections, excluded)
        if candidate is not None:
            cost, path = candidate
            heappush(pending, (cost, len(seen), path, excluded))

    @cache
    def pose(owner, indices):
        bed = formations[owner][0]
        layout = bed.layout
        recipe = RailRecipe(gauge_m=bed.gauge_m)
        return plan_switch_hardware(
            layout,
            layout.axes,
            bed.footprint,
            recipe,
            required_positions=tuple(tracks[i][2] for i in indices),
        )

    enqueue(frozenset())
    while pending:
        _, _, path, excluded = heappop(pending)
        required = defaultdict(set)
        for entry in path:
            owner, _, position = tracks[entry // 2]
            if position is not None:
                required[owner].add(entry // 2)
        changes = {}
        for owner, indices in required.items():
            bed = formations[owner][0]

            if all(_arm_active(bed, tracks[i][2]) for i in indices):
                continue
            hardware = pose(owner, frozenset(indices))
            if hardware is None:
                # Every feasible alternative must omit at least one conflicting arm.
                for index in sorted(indices):
                    enqueue(excluded | {index})
                break
            changes[owner] = hardware
        else:
            return path, changes
    raise ValueError("no continuous rail path between the requested ends")


def _path_axis(tracks, path):
    points = []
    for entry in path:
        axis = tracks[entry // 2][1]
        coords = axis.coords[::-1] if entry % 2 else axis.coords[:]
        points.extend(coords[1:] if points else coords)
    return shapely.LineString(points)


def joint_paths(layout, reach):
    """Sample each traversable joint with one vehicle length on either side."""
    tracks = list(_layout_tracks(0, layout))
    if len(tracks) < 2:
        return
    _, _, successors = _connections(tracks, None, None)
    for exit_id in range(2 * len(tracks)):
        for entry in successors(exit_id):
            if entry <= exit_id:
                continue
            pivot = tracks[exit_id // 2][1].length
            axis = _path_axis(tracks, (exit_id ^ 1, entry))
            yield substring(axis, max(0, pivot - reach), pivot + reach)


def terminal_paths(formations, owners, reach):
    """Follow fitted track contacts until a whole vehicle fits beyond a short end."""
    tracks = list(_tracks(formations))
    _, _, successors = _connections(tracks, None, None, formations)
    paths = defaultdict(list)
    for i, (owner, axis, _) in enumerate(tracks):
        if owner not in owners:
            continue
        for entry in (2 * i, 2 * i + 1):
            if successors(entry):
                continue
            pending = [((entry,), axis.length)]
            while pending:
                path, length = pending.pop()
                if length >= reach:
                    paths[owner].append(substring(_path_axis(tracks, path), 0, reach))
                    continue
                for nxt in successors(path[-1] ^ 1):
                    if nxt not in path and (nxt ^ 1) not in path:
                        pending.append(
                            ((*path, nxt), length + tracks[nxt // 2][1].length)
                        )
    return paths


def route_street_tram(layout, start, end):
    """Set a static journey on a single shared street surface."""
    if layout is None:
        raise ValueError("street tram journey requires a fitted layout")
    tracks, start, end = _journey_tracks(_layout_tracks(0, layout), start, end)
    if not tracks:
        raise ValueError("no street tram tracks")
    connections = _connections(tracks, start, end)
    result = _shortest([axis.length for _, axis, _ in tracks], *connections, ())
    if result is None:
        raise ValueError("no continuous street tram path between the requested ends")
    _, path = result
    selected = {}
    for entry in path:
        position = tracks[entry // 2][2]
        if position is not None:
            index, branch = position
            if selected.setdefault(index, branch) != branch:
                raise ValueError("journey requires changing a turnout during travel")
    positions = tuple(selected.get(i, False) for i in range(len(layout.turnouts)))
    return _path_axis(tracks, path), positions


def route_train(formations, start, end):
    """Return the shortest compatible axis and a copy with its turnouts set."""
    tracks, start, end = _journey_tracks(_tracks(formations), start, end)
    path, changes = _select_path(tracks, formations, start, end)
    result = list(formations)
    for index, hardware in changes.items():
        bed, products = formations[index]
        layout = bed.layout
        recipe = RailRecipe(gauge_m=bed.gauge_m)
        axes = layout.running_axes(hardware.positions)
        if isinstance(products, SwitchMeshes):
            parts = products.with_running_heads(hardware, bed.surface.mesh, recipe)
        else:
            retained = [
                p for p in products if p[0] not in {"rail head", "rail sleeper"}
            ]
            parts = [
                *retained,
                *switch_meshes(
                    hardware, layout, bed.footprint, bed.surface.mesh, recipe
                ),
            ]
        result[index] = (replace(bed, running_axes=axes), parts)
    return _path_axis(tracks, path), result
