"""Replay directed motorway evidence in two pinned Sydney source windows."""

import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

import shapely
from outshine.architecture.transport.road_deck_joints import _joint_ways
from outshine.architecture.transport.road_forks import (
    _motorway_edges,
    mapped_linked_road_forks,
    mapped_road_forks,
    road_course_exits,
)
from outshine.architecture.transport.route_tiles import geography
from outshine.sources.tiles import decode_vector, tile_source
from outshine.world import sources
from outshine.world.road_fork_repairs import _fork_candidates

from .route_review import _offline

CENTRE = (-33.87464809, 151.19856291)
BRANCH, STOCK, RECEIVER = 1792071602, 12249657182, 469148842
WESTERN_DISTRIBUTOR = {
    (
        14,
        15072,
        9831,
    ): "4a264e16fd24b987d03a12c8fa5e5b23311c85e2bc46414e56d7e17688a8e2cc",
    (
        14,
        15072,
        9832,
    ): "a90d41f2bd5a2e7ec7ff1c71ee9f7d6d365afc2e2f46a6606e6d9094ce08ba42",
}


def review(graph):
    paths = {path.source[1]: path for path in graph.paths}
    branch, stock, receiver = (paths[way] for way in (BRANCH, STOCK, RECEIVER))
    upper, lower = branch.nodes[-1], receiver.nodes[0]
    if upper.point != lower.point or stock.nodes[-1] != lower:
        raise AssertionError("The pinned ways must share the mapped merge")
    edges = set(graph.connections("motor"))
    expected = {(upper, lower), (stock.nodes[-2], lower), (lower, receiver.nodes[1])}
    if not expected <= edges or (lower, upper) in edges:
        raise AssertionError("The upper merge must keep the directed lower movement")
    if (upper, lower, BRANCH, RECEIVER) not in _joint_ways(graph):
        raise AssertionError(
            "The deck planner must receive the two directed source ways"
        )
    return {
        "junction": geography(upper.point),
        "branch_way": BRANCH,
        "retained_way": STOCK,
        "receiving_way": RECEIVER,
    }


def linked_forks(source):
    radius = 425
    graph = source.road_bridge_graph
    area = shapely.box(-radius, -radius, radius, radius)
    forks = tuple(
        fork
        for fork in mapped_road_forks(graph, source.metric, area)
        if fork.stem.sections[0][0] == 1747136782
    )
    (linked,) = mapped_linked_road_forks(graph, source.metric, forks)
    return linked


def review_linked(source, linked):
    graph = source.road_bridge_graph
    owners = _motorway_edges(graph)
    inlets = sorted(owners[edge][0] for edge in linked.inlets)
    width = 3.75
    exits = road_course_exits(
        (linked.direct, *linked.branches), graph, source.metric, (), {}, width
    )
    outlets = sorted(outlet.course.sections[-1][0] for outlet in exits)
    if inlets != [2345029002, 12249657182, 13852709512] or outlets != [
        471080102,
        1792071482,
        12214869532,
    ]:
        raise AssertionError(
            "The interchange must retain its directed mergers and three ground exits"
        )
    crossing = linked.direct.axis.intersection(linked.connector.axis)
    if len(shapely.get_parts(crossing)) != 2:
        raise AssertionError(
            "The connector must cross the direct exit again off the junction"
        )
    if next(_fork_candidates((linked.upstream,), graph, source.metric, (), {}), None):
        raise AssertionError(
            "The single-surface recipe would flatten the mapped crossing"
        )
    return {"merging_ways": inlets, "ground_exit_ways": outlets, "planar_candidates": 0}


def main():
    catalog = json.loads(Path(__file__).with_name("cases.json").read_text())
    pins = {
        row["url"]: row["sha256"]
        for group in catalog["sources"].values()
        for row in group
    }
    snapshot = catalog["source_snapshot"]
    cache = Path("build/reference-sources")
    extra = {
        tile_source("vector", tile, snapshot): digest
        for tile, digest in WESTERN_DISTRIBUTOR.items()
    }
    pins.update({spec[2]: digest for spec, digest in extra.items()})
    windows = (CENTRE, (CENTRE[0] + 0.00007, CENTRE[1] - 0.00009))
    for latitude, longitude in windows:
        camera = {"latitude": latitude, "longitude": longitude}
        with patch.object(sources, "acquire", partial(_offline, pins=pins)):
            source = sources.LocalScene(camera, snapshot, cache, 120, pins=pins)
            local = review(source.transport_graph)
            context = sources.LocalScene(camera, snapshot, cache, 425, pins=pins)
            for spec in extra:
                context.road_terrain.vectors[spec[1]] = decode_vector(
                    _offline(spec, cache, pins=pins), layers=("transportation",)
                )
            result = local | review_linked(context, linked_forks(context))
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
