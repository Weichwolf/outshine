"""Replay directed motorway evidence in two pinned Sydney source windows."""

import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

from outshine.architecture.transport.road_deck_joints import _joint_ways
from outshine.architecture.transport.route_tiles import geography
from outshine.world import sources

from .route_review import _offline

CENTRE = (-33.87464809, 151.19856291)
BRANCH, STOCK, RECEIVER = 1792071602, 12249657182, 469148842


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


def main():
    catalog = json.loads(Path(__file__).with_name("cases.json").read_text())
    pins = {
        row["url"]: row["sha256"]
        for group in catalog["sources"].values()
        for row in group
    }
    windows = (CENTRE, (CENTRE[0] + 0.00007, CENTRE[1] - 0.00009))
    for latitude, longitude in windows:
        with patch.object(sources, "acquire", partial(_offline, pins=pins)):
            source = sources.LocalScene(
                {"latitude": latitude, "longitude": longitude},
                catalog["source_snapshot"],
                Path("build/reference-sources"),
                120,
                pins=pins,
            )
            result = review(source.transport_graph)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
