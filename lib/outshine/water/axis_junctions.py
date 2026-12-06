from collections import deque
from dataclasses import replace

import numpy as np
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from .connected_water import CONTACT_GRID_M

NODE_TOLERANCE_M = 3 * CONTACT_GRID_M


def shared_intervals(channels, controls):
    axes = shapely.STRtree([channel.profile.axis for channel in channels])
    visited = set()
    for i, axis in enumerate(axes.geometries):
        if channels[i].pending_culvert:
            continue
        for point in (shapely.get_point(axis, 0), shapely.get_point(axis, -1)):
            if len(
                controls.query(point, predicate="dwithin", distance=NODE_TOLERANCE_M)
            ):
                continue
            xy = shapely.get_coordinates(point)[0]
            for j in axes.query(point, predicate="dwithin", distance=NODE_TOLERANCE_M):
                if j == i or channels[j].pending_culvert:
                    continue
                other = axes.geometries[j]
                vertices = shapely.get_coordinates(other)
                if not (
                    np.linalg.norm(vertices - xy, axis=1) <= NODE_TOLERANCE_M
                ).any():
                    continue
                key = min(i, j), max(i, j), tuple(xy)
                if key in visited:
                    continue
                visited.add(key)
                overlap = shapely.intersection(
                    channels[i].footprint,
                    channels[j].footprint,
                    grid_size=CONTACT_GRID_M,
                )
                pieces = shapely.get_parts(overlap)
                pieces = pieces[shapely.dwithin(pieces, point, NODE_TOLERANCE_M)]
                if len(pieces):
                    rim = shapely.get_coordinates(
                        shapely.convex_hull(shapely.geometrycollections(pieces))
                    )
                    yield tuple(
                        (k, *station_interval(channels[k].profile, point, rim))
                        for k in (i, j)
                    )


def station_interval(profile, point, rim):
    anchor = profile.axis.interpolate(profile.axis.project(point))
    # A nearest station lies within a disc centered at a hull vertex and reaching the anchor.
    radius = np.linalg.norm(rim - [anchor.x, anchor.y], axis=1) + NODE_TOLERANCE_M
    x, y = rim.T
    bounds = shapely.box(x - radius, y - radius, x + radius, y + radius)
    nearby = profile.axis.intersection(shapely.union_all(bounds))
    stations = shapely.line_locate_point(
        profile.axis, shapely.points(shapely.get_coordinates(nearby))
    )
    ends = profile.stations_m
    first = max(0, np.searchsorted(ends, stations.min(), side="right") - 1)
    last = min(len(ends) - 1, np.searchsorted(ends, stations.max()))
    return first, last


def downhill_stages(graph, stages):
    count, component = connected_components(graph, connection="strong")
    caps = np.full(count, np.inf)
    np.minimum.at(caps, component, stages)
    src, dst = graph.nonzero()
    src, dst = component[src], component[dst]
    external = src != dst
    src, dst = src[external], dst[external]
    dag = csr_matrix((np.ones(len(src), dtype=bool), (src, dst)), shape=(count, count))
    incoming = np.bincount(dag.indices, minlength=count)
    ready = deque(np.flatnonzero(incoming == 0))
    while ready:
        node = ready.popleft()
        for downstream in dag.indices[dag.indptr[node] : dag.indptr[node + 1]]:
            caps[downstream] = min(caps[downstream], caps[node])
            incoming[downstream] -= 1
            if incoming[downstream] == 0:
                ready.append(downstream)
    return caps[component]


def match_open_junctions(channels, controls):
    joins = tuple(shared_intervals(channels, controls))
    if not joins:
        return
    involved = dict.fromkeys(k for pair in joins for k, _, _ in pair)
    slices, limits = {}, []
    size = 0
    first, last = [], []
    for k in involved:
        channel = channels[k]
        stage = channel.profile.drops_m + channel.level
        end = size + len(stage)
        slices[k] = slice(size, end)
        limits.append(stage)
        first.extend(range(size, end - 1))
        last.extend(range(size + 1, end))
        size = end
    for (i, a, b), (j, c, d) in joins:
        u, v = slices[i].start, slices[j].start
        first.extend((u + b, v + d, u + a, v + c))
        last.extend((u + a, v + c, v + c, u + a))
    graph = csr_matrix(
        (np.ones(len(first), dtype=bool), (first, last)), shape=(size, size)
    )
    original = np.concatenate(limits)
    solved = downhill_stages(graph, original)
    rejected = set()
    _, networks = connected_components(graph, directed=False)
    for k, span in slices.items():
        for pinned, end in zip(
            channels[k].pinned_ends, (span.start, span.stop - 1), strict=True
        ):
            if pinned and original[end] - solved[end] > 1e-8:
                rejected.add(networks[end])
    for k, span in slices.items():
        if networks[span.start] not in rejected:
            channel = channels[k]
            stage = solved[span]
            profile = replace(
                channel.profile,
                drops_m=stage - stage[0],
                junction_group=int(networks[span.start]),
            )
            channels[k] = replace(channel, level=float(stage[0]), profile=profile)
