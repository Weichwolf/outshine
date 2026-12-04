"""Follow open tile seams from locally observed rail tunnel paths."""

from collections import defaultdict

from outshine.sources.tiles import SOURCE_WINDOW_TILE_LIMIT

from .route_graph import route_graph
from .route_portals import is_rail_cut


def is_rail_tunnel(domain):
    return domain[0] == "rail" and domain[2] == "tunnel"


def rail_layer(layer):
    return dict(
        layer,
        features=[
            f for f in layer["features"] if f["properties"].get("class") == "rail"
        ],
    )


def _connected_nodes(graph, seeds):
    joined = defaultdict(set)
    for a, b in (
        *((join.lower, join.upper) for join in graph.rail_layer_joins),
        *((link.ground, link.structure) for link in graph.rail_cut_links),
    ):
        joined[a].add(b)
        joined[b].add(a)
    incidence = defaultdict(list)
    pending = []
    for path in graph.paths:
        domain = path.attributes.domain
        if not (is_rail_tunnel(domain) or is_rail_cut(domain)):
            continue
        for node in path.nodes:
            incidence[node].append(path)
        if path.source in seeds:
            pending.append(path)
    nodes, visited = set(), set()
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        for node in path.nodes:
            if node not in nodes:
                nodes.add(node)
                pending.extend(incidence[node])
                for peer in joined.get(node, ()):
                    pending.extend(incidence[peer])
    return nodes


def extend_tunnel_graph(graph, layers, local_graph, read, within_range):
    seeds = {
        p.source
        for p in local_graph.paths
        if is_rail_tunnel(p.attributes.domain) or is_rail_cut(p.attributes.domain)
    }
    if not seeds:
        return graph
    layers = dict(layers)
    seen = set(layers)
    while len(seen) < SOURCE_WINDOW_TILE_LIMIT:
        nodes = _connected_nodes(graph, seeds)
        adjacent = {
            tile
            for frontier in graph.frontiers
            if frontier.node in nodes and within_range(frontier.node.point)
            for tile in frontier.adjacent_tiles
        }
        pending = sorted(adjacent - seen)[: SOURCE_WINDOW_TILE_LIMIT - len(seen)]
        if not pending:
            break
        seen.update(pending)
        count = len(layers)
        for tile in pending:
            layer = read(tile)
            if layer is not None:
                layers[tile] = rail_layer(layer)
        if len(layers) == count:
            break
        graph = route_graph(layers)
    return graph
