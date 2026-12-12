"""Find the complete directed bridge components that reach the local crop."""

from collections import Counter, defaultdict

import numpy as np
import shapely
from scipy.cluster.hierarchy import DisjointSet

from outshine.terrain.ground_surface import mapped_carriageway_width

from .bridge_approaches import bridge_contact_kind, mapped_through_bridge_approaches
from .road_grades import GRADE_LIMITS
from .route_tiles import geography


def _components(graph):
    incidence = defaultdict(list)
    paths = {}
    fork_ends = {fork.structure for fork in getattr(graph, "road_bridge_forks", ())}
    for index, path in enumerate(graph.bridge_road_paths):
        access, layer, role, _, indoor = path.attributes.domain
        contact_kind = bridge_contact_kind(dict(path.attributes.tags))
        if (
            access != "land"
            or role != "bridge"
            or layer is None
            or layer <= 0
            or indoor
            or path.attributes.kind not in GRADE_LIMITS
            or (contact_kind == "motor" and "motor" not in path.attributes.public_modes)
        ):
            continue
        for node in (path.nodes[0], path.nodes[-1]):
            incidence[node, contact_kind].append(index)
        paths[index] = path, contact_kind
    pending = set(paths)
    for seed in paths:
        if seed not in pending:
            continue
        todo, members = [seed], []
        pending.remove(seed)
        while todo:
            path, contact_kind = paths[todo.pop()]
            members.append(path)
            for node in (path.nodes[0], path.nodes[-1]):
                for neighbor in incidence[node, contact_kind]:
                    if neighbor in pending:
                        pending.remove(neighbor)
                        todo.append(neighbor)
        first = members[0].nodes
        if (
            len(members) >= 2
            or contact_kind != "motor"
            or first[0] in fork_ends
            or first[-1] in fork_ends
        ):
            yield members


def _components_and_through_routes(graph, project):
    for paths in _components(graph):
        yield paths, None
    for path, approaches in mapped_through_bridge_approaches(graph, project).items():
        yield (path,), approaches


def contextual_bridge_roads(graph, project, local, extent):
    index = shapely.STRtree([line for line, _ in local])
    for paths, approaches in _components_and_through_routes(graph, project):
        layer = paths[0].attributes.domain[1]
        contact_kind = bridge_contact_kind(dict(paths[0].attributes.tags))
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
                and bridge_contact_kind(tags) == contact_kind
                and segment.length > 0
                and segment.difference(match).length < 1e-4
            ):
                owned.add(id(line))
        if owned:
            yield layer, roads, frozenset(owned), approaches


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


def joined_bridge_axes(features, graph, project):
    """Replace buffered road fragments only for complete, unambiguous bridge runs."""
    if not graph.seam_pairs:
        return features
    runs = DisjointSet()
    for a, b in graph.seam_pairs:
        path = graph.paths[a]
        if (
            path.attributes.kind in GRADE_LIMITS
            and path.attributes.domain[2] == "bridge"
        ):
            runs.add(a)
            runs.add(b)
            runs.merge(a, b)
    if not runs:
        return features
    sources = defaultdict(list)
    for i, (name, _, tags) in enumerate(features):
        if name == "transportation" and tags.get("id"):
            sources[tags["id"]].append(i)
    open_sources = {f.source for f in graph.frontiers if f.node.cut is not None}
    counts = Counter(path.source[1] for path in graph.paths)
    replaced = set()
    result = list(features)
    for run in runs.subsets():
        paths = [graph.paths[i] for i in sorted(run)]
        ids = tuple(dict.fromkeys(path.source[1] for path in paths))
        if any(len(sources[key]) != counts[key] for key in ids):
            continue
        rows = sorted(i for key in ids for i in sources[key])
        if len(rows) != len(paths) or any(
            features[i][1].geom_type != "LineString" for i in rows
        ):
            continue
        if any(p.source in open_sources for p in paths):
            continue
        pieces = [
            project(*np.asarray([geography(node.point) for node in path.nodes]).T)
            for path in paths
        ]
        line = shapely.line_merge(shapely.MultiLineString(pieces), directed=True)
        if line.geom_type != "LineString" or not line.is_simple or line.is_ring:
            continue
        name, _, tags = features[rows[0]]
        result[rows[0]] = name, line, tags | {"seam_source_ids": ids}
        replaced.update(rows[1:])
    return [row for i, row in enumerate(result) if i not in replaced]
