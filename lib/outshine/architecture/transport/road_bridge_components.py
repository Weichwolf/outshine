"""Find the complete directed bridge components that reach the local crop."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.terrain.ground_surface import mapped_carriageway_width

from .road_grades import GRADE_LIMITS
from .route_tiles import geography


def _components(graph):
    incidence = defaultdict(list)
    paths = {}
    for index, path in enumerate(graph.bridge_road_paths):
        access, layer, role, _, indoor = path.attributes.domain
        if (
            access != "land"
            or role != "bridge"
            or layer is None
            or layer <= 0
            or indoor
            or path.attributes.kind not in GRADE_LIMITS
            or (
                path.attributes.kind != "busway"
                and "motor" not in path.attributes.public_modes
            )
        ):
            continue
        for node in (path.nodes[0], path.nodes[-1]):
            incidence[node, path.attributes.kind == "busway"].append(index)
        paths[index] = path
    pending = set(paths)
    for seed in paths:
        if seed not in pending:
            continue
        todo, members = [seed], []
        pending.remove(seed)
        while todo:
            path = paths[todo.pop()]
            members.append(path)
            for node in (path.nodes[0], path.nodes[-1]):
                for neighbor in incidence[node, path.attributes.kind == "busway"]:
                    if neighbor in pending:
                        pending.remove(neighbor)
                        todo.append(neighbor)
        if len(members) >= 3 or members[0].attributes.kind == "busway":
            yield members


def contextual_bridge_roads(graph, project, local, extent):
    index = shapely.STRtree([line for line, _ in local])
    for paths in _components(graph):
        layer = paths[0].attributes.domain[1]
        busway = paths[0].attributes.kind == "busway"
        roads = [
            (
                shapely.LineString(
                    project(*np.asarray([geography(n.point) for n in path.nodes]).T)
                ),
                dict(path.attributes.tags),
            )
            for path in paths
        ]
        visible = shapely.union_all(
            [line.intersection(extent) for line, _ in roads if line.intersects(extent)]
        )
        if visible.length <= 0:
            continue
        match = visible.buffer(1e-5, cap_style="flat")
        owned = set()
        for i in index.query(match, "intersects"):
            line, tags = local[i]
            segment = line.intersection(extent)
            if (
                tags["layer"] == layer
                and (tags.get("class") == "busway") == busway
                and segment.length > 0
                and segment.difference(match).length < 1e-4
            ):
                owned.add(id(line))
        if owned:
            yield layer, roads, frozenset(owned)


def canonical_width_roads(features, graph, project):
    evidence = {
        tags["id"]: tags
        for name, geom, tags in features
        if name == "transportation"
        and tags.get("id") is not None
        and tags.get("brunnel") == "bridge"
        and tags.get("class") in GRADE_LIMITS
        and tags.get("width") is not None
        and mapped_carriageway_width(tags) is not None
        and geom.geom_type.endswith("LineString")
    }
    if not evidence:
        return features
    routes = defaultdict(list)
    for path in graph.bridge_road_paths:
        identifier = path.source[1]
        if identifier in evidence and path.attributes.domain[2] == "bridge":
            xy = project(*np.asarray([geography(n.point) for n in path.nodes]).T)
            routes[identifier].append(shapely.LineString(xy))
    return (
        *(
            (name, geom, tags)
            for name, geom, tags in features
            if name != "transportation" or tags.get("id") not in routes
        ),
        *(
            ("transportation", line, evidence[identifier])
            for identifier, pieces in routes.items()
            for line in shapely.get_parts(
                shapely.line_merge(shapely.MultiLineString(pieces), directed=True)
            )
        ),
    )
