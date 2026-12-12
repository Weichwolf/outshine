"""Select a static journey between fitted surface track ends in local metres."""

from collections import defaultdict
from dataclasses import replace
from heapq import heappop, heappush

import numpy as np
import shapely
from scipy.spatial import cKDTree

from .rail_hardware import RailRecipe
from .rail_parameters import RAIL_CONTACT_TOLERANCE_M
from .rail_switch_hardware import plan_switch_hardware, switch_meshes
from .rail_turnouts import MINIMUM_TURN_RADIUS_M, TURN_CHORD_ERROR_M
from .tram_rails import RAIL_HEAD_WIDTH_M


def _tracks(formations):
    for i, (bed, _) in enumerate(formations):
        if bed.deck_hardware:
            continue
        if bed.layout is None:
            for axis in bed.running_axes or (shapely.LineString(bed.centreline),):
                yield i, axis, None
            continue
        for axis in bed.layout.fixed_axes:
            yield i, axis, None
        for j, turn in enumerate(bed.layout.turnouts):
            yield i, turn.main, (j, False)
            yield i, turn.branch, (j, True)


def _meets(bed, neighbor, point, direction):
    if bed.gauge_m != neighbor.gauge_m:
        return False
    if bed is neighbor:
        return True
    offset = direction[::-1] * [-1, 1] * ((bed.gauge_m + RAIL_HEAD_WIDTH_M) / 2)
    section = np.array([point - offset, point, point + offset])
    delta = bed.surface.partition_heights(section) - neighbor.surface.partition_heights(
        section
    )
    return np.all(np.abs(delta) <= RAIL_CONTACT_TOLERANCE_M)


def _path(tracks, formations, start, end):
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
    origins, targets = tree.query_ball_point([start, end], RAIL_CONTACT_TOLERANCE_M)
    goals = set(targets)
    # Two chords meeting at a tangent can each deviate by half their arc angle.
    cosine = 2 * (1 - TURN_CHORD_ERROR_M / MINIMUM_TURN_RADIUS_M) ** 2 - 1
    previous = {}
    pending = []
    for item in origins:
        heappush(pending, (tracks[item // 2][1].length, item, -1))
    while pending:
        cost, entry, parent = heappop(pending)
        if entry in previous:
            continue
        previous[entry] = parent
        exit_id = entry ^ 1
        if exit_id in goals:
            path = []
            while entry != -1:
                path.append(entry)
                entry = previous[entry]
            return path[::-1]
        owner = tracks[entry // 2][0]
        bed = formations[owner][0]
        for other in tree.query_ball_point(ends[exit_id], RAIL_CONTACT_TOLERANCE_M):
            if other in previous or tangent[other] @ tangent[exit_id] > -cosine:
                continue
            index, axis, _ = tracks[other // 2]
            neighbor = formations[index][0]
            if not _meets(bed, neighbor, ends[exit_id], tangent[exit_id]):
                continue
            heappush(pending, (cost + axis.length, other, entry))
    raise ValueError("no continuous surface rail path between the requested ends")


def route_surface_train(formations, start, end):
    """Return the shortest connected axis and a copy with its turnouts set."""
    tracks = list(_tracks(formations))
    required = defaultdict(list)
    points = []
    for entry in _path(tracks, formations, start, end):
        owner, axis, position = tracks[entry // 2]
        coords = axis.coords[::-1] if entry % 2 else axis.coords[:]
        points.extend(coords[1:] if points else coords)
        if position is not None:
            required[owner].append(position)
    result = list(formations)
    for index, positions in required.items():
        bed, products = formations[index]
        layout = bed.layout
        if all(
            (layout.turnouts[i].branch if branch else layout.turnouts[i].main)
            in bed.running_axes
            for i, branch in positions
        ):
            continue
        recipe = RailRecipe(gauge_m=bed.gauge_m)
        hardware = plan_switch_hardware(
            layout, layout.axes, bed.footprint, recipe, required_positions=positions
        )
        if hardware is None:
            raise ValueError(
                "surface rail path requires incompatible turnout positions"
            )
        axes = layout.running_axes(hardware.positions)
        retained = [p for p in products if p[0] not in {"rail head", "rail sleeper"}]
        parts = switch_meshes(hardware, layout, bed.footprint, bed.surface.mesh, recipe)
        result[index] = (replace(bed, running_axes=axes), [*retained, *parts])
    return shapely.LineString(points), result
