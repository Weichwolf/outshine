from itertools import product

import numpy as np
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import route_area

from .horizontal import plan_horizontal_axis, settings


def _visibility_path(free, ports, vertex_limit):
    vertices = np.unique(shapely.get_coordinates(free.boundary), axis=0)
    if len(vertices) + len(ports) > vertex_limit:
        return None
    points = np.vstack((ports, vertices))
    a, b = np.triu_indices(len(points), 1)
    lines = shapely.linestrings(points[np.stack((a, b), axis=1)])
    shapely.prepare(free)
    visible = shapely.covers(free, lines)
    edges = csr_matrix(
        (shapely.length(lines[visible]), (a[visible], b[visible])),
        shape=(len(points), len(points)),
    )
    distances, parents = dijkstra(
        edges, directed=False, indices=0, return_predecessors=True
    )
    if not np.isfinite(distances[1]):
        return None
    chain = [1]
    while chain[-1]:
        chain.append(parents[chain[-1]])
    return shapely.LineString(points[chain[::-1]])


def _control_offsets(ports, width):
    along = ports[1] - ports[0]
    along /= np.linalg.norm(along)
    across = along[::-1] * [-1, 1]
    neighbors = np.array(list(product((-1, 0, 1), repeat=2)))
    return np.unique(
        (
            np.array([0.5, 1])[:, None, None] * width * (neighbors @ [along, across])
        ).reshape(-1, 2),
        axis=0,
    )


def plan_surface_detour(ports, area, occupied, *, width, horizontal, vertex_limit):
    """Find a two-bend road with a clear swept width between fixed plan positions."""
    settings(horizontal)
    ports = np.asarray(ports, dtype=float)
    if (
        ports.shape != (2, 2)
        or not np.isfinite(ports).all()
        or np.linalg.norm(ports[1] - ports[0]) <= 1e-6
        or not np.isfinite(width)
        or width <= 0
        or type(vertex_limit) is not int
        or vertex_limit < 2
    ):
        raise ValueError("two distinct ports and a bounded positive corridor required")

    free = area.difference(occupied)
    error = horizontal["error_m"]
    checks = shapely.points(ports)
    if not any(shapely.contains(part, checks).all() for part in polygons(free)):
        return None, "separated_ports"

    guide = shapely.LineString(ports)
    if free.covers(route_area(guide, width + 2 * error)):
        return guide, "straight"

    guide_space = free.buffer(-(width / 2 + error), quad_segs=2)
    component = next(
        (p for p in polygons(guide_space) if shapely.covers(p, checks).all()), None
    )
    if component is None:
        return None, "no_clear_guide"
    guide = _visibility_path(component, ports, vertex_limit)
    if guide is None:
        return None, "no_bounded_guide"
    controls = np.asarray(guide.simplify(width / 12).coords)[1:-1]
    if not len(controls):
        return None, "no_rounded_detour"

    shifts = _control_offsets(ports, width)
    first, last = controls[[0, -1]]
    shapely.prepare(free)
    best = None
    for a, b in product(first + shifts, last + shifts):
        try:
            points, _ = plan_horizontal_axis([ports[0], a, b, ports[1]], horizontal)
        except ValueError:
            continue
        path = shapely.LineString(points)
        if (best is None or path.length < best.length) and free.covers(
            route_area(path, width + 2 * error)
        ):
            best = path
    return (best, "rounded") if best is not None else (None, "no_rounded_detour")
