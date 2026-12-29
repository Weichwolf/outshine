"""Find a width- and grade-constrained trace on emitted pavement."""

from functools import cached_property
from itertools import combinations, pairwise

import numpy as np
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree
from shapely.ops import substring

from outshine.geometry.mesh_buffers import ordered_rows
from outshine.geometry.polygons import projected_union
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    _pair_batches,
    face_height,
)
from outshine.terrain.ground_surface import indexed_surface_elevations

from .heights import _face_gradients
from .road_grade_contacts import pavement_edge_profile, surface_index


def _continuous_panels(surface, index, faces, swept):
    panels = index.geometries[faces]
    # In a valid coverage, panels meet only at shared vertices or along
    # complete edges. Height differences are linear along each such edge.
    if shapely.coverage_is_valid(panels):
        xyz = surface.vertices[surface.triangles[faces]].reshape(-1, 3)
        first, inverse = ordered_rows(xyz[:, :2])
        # Comparing every copy to one representative at half tolerance
        # also bounds the gap between any two non-representative copies.
        if np.all(abs(xyz[:, 2] - xyz[first[inverse], 2]) <= CONTACT_TOLERANCE_M / 2):
            return True
    for left, right in _pair_batches(panels, panels):
        unique = left < right
        left, right = left[unique], right[unique]
        contacts = shapely.intersection(panels[left], panels[right])
        contacts = shapely.intersection(contacts, swept)
        xy, owner = shapely.get_coordinates(contacts, return_index=True)
        a = face_height(surface, faces[left[owner]], xy)
        b = face_height(surface, faces[right[owner]], xy)
        if not np.all(np.abs(a - b) <= CONTACT_TOLERANCE_M):
            return False
    return True


def sparse_walk_sites(centre, low, high, spacing, maximum_sites):
    axes = np.argsort(-(high - low), kind="stable")
    first, last = low[axes], high[axes]
    if last[1] - first[1] + 1 > maximum_sites:
        return None
    rows = np.arange(first[1], last[1] + 1)
    sections = np.stack(
        (
            np.column_stack((np.full(len(rows), first[0]), rows)),
            np.column_stack((np.full(len(rows), last[0]), rows)),
        ),
        axis=1,
    )
    sections = shapely.linestrings(sections[..., axes] * spacing)
    pieces, owner = shapely.get_parts(
        shapely.intersection(sections, centre), return_index=True
    )
    valid = ~shapely.is_empty(pieces)
    pieces, owner = pieces[valid], owner[valid]
    ranges = shapely.bounds(pieces)[:, (axes[0], axes[0] + 2)] / spacing
    start = np.ceil(np.nextafter(ranges[:, 0], -np.inf)).astype(int)
    stop = np.floor(np.nextafter(ranges[:, 1], np.inf)).astype(int)
    counts = np.maximum(stop - start + 1, 0)
    if counts.sum() > maximum_sites:
        return None
    stops = np.cumsum(counts)
    columns = np.repeat(start - (stops - counts), counts) + np.arange(counts.sum())
    sites = np.unique(np.column_stack((np.repeat(owner, counts), columns)), axis=0)
    vertices = np.column_stack((sites[:, 1], rows[sites[:, 0]]))[:, axes] * spacing
    keep = shapely.intersects_xy(centre, *vertices.T)
    return sites[keep], vertices[keep]


def _sparse_walk_grid(centre, low, high, spacing, maximum_sites):
    sampled = sparse_walk_sites(centre, low, high, spacing, maximum_sites)
    if sampled is None:
        return None
    sites, vertices = sampled
    coordinate = np.dtype([("row", sites.dtype), ("column", sites.dtype)])
    keys = sites.view(coordinate).ravel()
    edges = []
    for shift in ((0, 1), (1, 0), (1, 1), (1, -1)):
        wanted = (sites + shift).view(coordinate).ravel()
        match = np.searchsorted(keys, wanted)
        source = np.flatnonzero(match < len(keys))
        source = source[keys[match[source]] == wanted[source]]
        edges.append(np.column_stack((source, match[source])))
    return vertices, np.concatenate(edges) + 2


def _dense_walk_grid(centre, low, high, spacing):
    shape = high - low + 1
    columns, rows = shape.astype(int)
    east, north = (low[0] + np.arange(columns)), (low[1] + np.arange(rows))
    lattice = spacing * np.stack(np.meshgrid(east, north), axis=2)
    flat = lattice.reshape(-1, 2)
    keep = shapely.intersects_xy(centre, *flat.T)
    numbering = np.full(len(flat), -1, dtype=int)
    numbering[keep] = np.arange(2, np.count_nonzero(keep) + 2)
    ids = numbering.reshape(rows, columns)
    edges = [
        np.column_stack((ids[:, :-1].ravel(), ids[:, 1:].ravel())),
        np.column_stack((ids[:-1].ravel(), ids[1:].ravel())),
        np.column_stack((ids[:-1, :-1].ravel(), ids[1:, 1:].ravel())),
        np.column_stack((ids[:-1, 1:].ravel(), ids[1:, :-1].ravel())),
    ]
    edges = np.concatenate(edges)
    return flat[keep], edges[(edges >= 0).all(axis=1)]


def _walk_grid(centre, ends, spacing, maximum_sites):
    # Keep the lattice fixed relative to both ports across overlapping crops.
    origin = ends.mean(axis=0)
    centre = shapely.transform(centre, lambda xy: xy - origin)
    bounds = np.asarray(centre.bounds).reshape(2, 2)
    low = np.ceil(bounds[0] / spacing).astype(int)
    high = np.floor(bounds[1] / spacing).astype(int)
    cols, rows = high - low + 1
    if min(cols, rows) <= 0:
        return None
    grid = (
        _dense_walk_grid(centre, low, high, spacing)
        if int(cols) * int(rows) <= maximum_sites
        else _sparse_walk_grid(centre, low, high, spacing, maximum_sites)
    )
    if grid is None:
        return None
    vertices, links = grid
    points = np.vstack((ends, vertices + origin))
    edges = [links]
    for endpoint in (0, 1):
        near = np.flatnonzero(
            np.linalg.norm(points[2:] - ends[endpoint], axis=1) <= spacing * np.sqrt(2)
        )
        edges.append(np.column_stack((np.full(len(near), endpoint), near + 2)))
    return points, np.concatenate(edges)


def _walk_portals(centre, ends, maximum_sites):
    """Cross shared triangle edges where a regular lattice misses a bend."""
    for part in shapely.get_parts(centre):
        if shapely.covers(part, shapely.points(ends)).all():
            break
    else:
        return None
    # A connected triangulation of T triangles needs at least T-1 portals.
    # With n distinct ring vertices and h holes, T = n + 2h - 2.
    # The coordinate count includes one closing point per ring.
    if shapely.get_num_coordinates(part) - 2 > maximum_sites:
        return None
    cells = shapely.get_parts(shapely.constrained_delaunay_triangles(part))
    if len(cells) + 1 > maximum_sites:
        return None
    nodes = list(ends)
    incident = [[] for _ in cells]
    for endpoint, point in enumerate(ends):
        for cell in np.flatnonzero(shapely.intersects_xy(cells, *point)):
            incident[cell].append(endpoint)
    owners = {}
    for cell, triangle in enumerate(cells):
        ring = list(triangle.exterior.coords)
        for a, b in pairwise(ring):
            side = (a, b) if a < b else (b, a)
            neighbour = owners.pop(side, None)
            if neighbour is None:
                owners[side] = cell
                continue
            if len(nodes) >= maximum_sites:
                return None
            incident[cell].append(len(nodes))
            incident[neighbour].append(len(nodes))
            nodes.append(np.mean(side, axis=0))
    # Every pair within a convex cell has a straight connection. Check
    # support, width and grades on the original pavement for each used edge.
    edges = [pair for ids in incident for pair in combinations(ids, 2)]
    return np.asarray(nodes), np.asarray(edges, dtype=int).reshape(-1, 2)


def _planned_lines(guides, maximum_sites):
    segments = sum(shapely.get_num_coordinates(guides)) - len(guides)
    if segments == 0 or segments * segments > maximum_sites:
        return ()
    joined = shapely.union_all(guides, grid_size=CONTACT_TOLERANCE_M)
    return shapely.get_parts(shapely.line_merge(joined))


def _entry_courses(projected, ends, width):
    """Keep the guide bearing through steep sections when a port is off axis."""
    ports = projected[[0, -1]]
    offset = np.linalg.norm(ends - ports, axis=1)
    shifted = np.flatnonzero(offset > CONTACT_TOLERANCE_M)
    if not len(shifted):
        return
    inward = projected[[1, -2]] - ports
    lengths = np.linalg.norm(inward, axis=1)
    # Merge over one walk width. If a landing itself has no crossfall
    # to spare, leave its end cap on the original tangent first.
    for cap in (0.0, width / 2):
        reach = cap + width
        if (lengths[shifted] <= reach).any():
            continue
        if len(projected) == 2 and lengths[0] <= len(shifted) * reach:
            continue
        legs = [[ends[0]], [ends[1]]]
        for i in shifted:
            tangent = inward[i] / lengths[i]
            if cap:
                legs[i].append(ends[i] + cap * tangent)
            legs[i].append(ports[i] + reach * tangent)
        yield np.vstack((legs[0], projected[1:-1], legs[1][::-1]))


def _planned_courses(lines, centre, ends, width):
    sites = shapely.points(ends)
    candidates = set()
    for line in lines:
        if not shapely.dwithin(line, sites, width / 2).all():
            continue
        start, stop = shapely.line_locate_point(line, sites)
        section = substring(line, start, stop)
        if section.geom_type != "LineString":
            continue
        projected = shapely.get_coordinates(section)
        direct = np.vstack((ends[:1], projected[1:-1], ends[1:]))
        connected = np.vstack((ends[:1], projected, ends[1:]))
        options = [direct, connected]
        # A bend inside an end cap can make the last few millimetres
        # perpendicular to the walk. Also try joining the approach directly.
        if len(direct) > 3:
            low = 2 if np.linalg.norm(direct[1] - ends[0]) < width / 2 else 1
            high = -2 if np.linalg.norm(direct[-2] - ends[1]) < width / 2 else -1
            if low != 1 or high != -1:
                options.append(np.vstack((ends[:1], direct[low:high], ends[1:])))
        options.extend(_entry_courses(projected, ends, width))
        for points in options:
            distinct = np.r_[
                True,
                np.linalg.norm(np.diff(points, axis=0), axis=1) > CONTACT_TOLERANCE_M,
            ]
            points = points[distinct]
            if len(points) < 2:
                continue
            points[-1] = ends[1]
            candidate = shapely.LineString(points)
            if centre.covers(candidate):
                candidates.add(candidate)
    return sorted(candidates, key=lambda line: (line.length, line.wkb))


def _planned_walk_graph(lines, ends, width, maximum_sites):
    if len(lines) < 2:
        return None
    xy, parents = shapely.get_coordinates(lines, return_index=True)
    use = parents[:-1] == parents[1:]
    start, stop = xy[:-1][use], xy[1:][use]
    direction = stop - start
    squared = np.einsum("ij,ij->i", direction, direction)
    use = squared > CONTACT_TOLERANCE_M**2
    start, stop, direction, squared = (
        start[use],
        stop[use],
        direction[use],
        squared[use],
    )
    if not len(start):
        return None
    along = np.clip(
        np.einsum("fei,fi->fe", ends - start[:, None], direction) / squared[:, None],
        0,
        1,
    )
    nearest = start[:, None] + along[..., None] * direction[:, None]
    nearest = np.where(along[..., None] == 1, stop[:, None], nearest)
    near = np.linalg.norm(nearest - ends, axis=-1) <= width / 2
    if not near.any(axis=0).all():
        return None
    cuts = np.concatenate(
        (
            start[:, None],
            np.where(near[..., None], nearest, start[:, None]),
            stop[:, None],
        ),
        axis=1,
    )
    order = np.argsort(
        np.column_stack((np.zeros(len(start)), along * near, np.ones(len(start)))),
        axis=1,
    )
    cuts = np.take_along_axis(cuts, order[..., None], axis=1)
    requested = np.broadcast_to(ends, nearest.shape)
    spans = np.concatenate(
        (
            np.stack((cuts[:, :-1], cuts[:, 1:]), axis=2).reshape(-1, 2, 2),
            np.stack((nearest[near], requested[near]), axis=1),
        )
    )
    for end in ends:
        spans[np.linalg.norm(spans - end, axis=-1) <= CONTACT_TOLERANCE_M] = end
    nodes, order, ids = np.unique(
        np.vstack((ends, spans.reshape(-1, 2))),
        axis=0,
        return_index=True,
        return_inverse=True,
    )
    if len(nodes) > maximum_sites:
        return None
    order = np.argsort(order)
    rank = np.argsort(order)
    edges = np.unique(np.sort(rank[ids[2:]].reshape(-1, 2), axis=1), axis=0)
    return nodes[order], edges[edges[:, 0] != edges[:, 1]]


def _bounded_walk_profile(profile, maximum_grade):
    xyz = shapely.get_coordinates(profile, include_z=True)
    steps = np.diff(xyz, axis=0)
    lengths = np.linalg.norm(steps[:, :2], axis=1)
    if not len(lengths) or np.any(lengths == 0):
        return None
    limit = (maximum_grade + 1e-7) * lengths
    if np.all(abs(steps[:, 2]) <= limit):
        return profile

    budget = maximum_grade * np.r_[0, np.cumsum(lengths)]
    height = xyz[:, 2]
    minimum = height - CONTACT_TOLERANCE_M
    maximum = height + CONTACT_TOLERANCE_M
    minimum[[0, -1]] = maximum[[0, -1]] = height[[0, -1]]

    def lower_envelope(levels):
        forward = np.maximum.accumulate(levels + budget) - budget
        backward = np.maximum.accumulate((levels - budget)[::-1])[::-1] + budget
        return np.maximum(forward, backward)

    lower = lower_envelope(minimum)
    upper = -lower_envelope(-maximum)
    revised = np.clip((lower + upper) / 2, minimum, maximum)
    if np.any(abs(np.diff(revised)) > limit):
        return None
    xyz[:, 2] = revised
    return shapely.LineString(xyz)


def _shorten_walk(pieces, profile, maximum_grade, trace, remaining):
    """Bypass grid turns only when the full swept strip passes again."""
    result = []
    i = 0
    while i < len(pieces):
        start = pieces[i][0] if not i else pieces[i - 1][-1]
        # The direct route has already failed. Bound work on long paths.
        stop = min(len(pieces) - (i == 0), i + 64)
        while stop > i + 1 and remaining:
            end = pieces[stop - 1][-1]
            remaining -= 1
            shortcut = trace(shapely.LineString([start[:2], end[:2]]))
            if shortcut is not None:
                xyz = shapely.get_coordinates(shortcut, include_z=True)
                if np.all(
                    abs(xyz[[0, -1], 2] - [start[2], end[2]]) <= CONTACT_TOLERANCE_M
                ):
                    result.append(xyz if not i else xyz[1:])
                    i = stop
                    break
            stop -= 1
        else:
            result.append(pieces[i])
            i += 1
    candidate = shapely.LineString(np.concatenate(result))
    if candidate.length < profile.length:
        revised = _bounded_walk_profile(candidate, maximum_grade)
        if revised is not None:
            return revised, remaining
    return profile, remaining


def _search_grid(
    points, edges, centre, heights, maximum_grade, trace, remaining, *, shorten=True
):
    if not len(edges):
        return None, remaining
    candidates, distances = [], []
    for start in range(0, len(edges), 8192):
        links = edges[start : start + 8192]
        spans = points[links]
        lengths = np.linalg.norm(spans[:, 1] - spans[:, 0], axis=1)
        levels = heights[links]
        with np.errstate(invalid="ignore"):
            rises = abs(levels[:, 1] - levels[:, 0])
        possible = (lengths > CONTACT_TOLERANCE_M) & (
            rises <= maximum_grade * lengths + CONTACT_TOLERANCE_M
        )
        usable = shapely.covers(centre, shapely.linestrings(spans[possible]))
        candidates.append(links[possible][usable])
        distances.append(lengths[possible][usable])
    edges, lengths = np.concatenate(candidates), np.concatenate(distances)
    open_edges = np.ones(len(edges), dtype=bool)
    edge_ids = {tuple(pair): i for i, pair in enumerate(edges)}
    profiles = {}
    while remaining:
        source, target = edges[open_edges].T
        graph = csr_matrix(
            (lengths[open_edges], (source, target)), shape=(len(points), len(points))
        )
        distance, parent = dijkstra(
            graph, directed=False, indices=0, return_predecessors=True
        )
        if not np.isfinite(distance[1]):
            return None, remaining
        nodes = [1]
        while nodes[-1] != 0:
            nodes.append(parent[nodes[-1]])
        pieces = []
        for a, b in zip(nodes[:0:-1], nodes[-2::-1], strict=True):
            forward = (a, b) in edge_ids
            edge = edge_ids[(a, b) if forward else (b, a)]
            if edge not in profiles:
                remaining -= 1
                profiles[edge] = trace(shapely.LineString(points[edges[edge]]))
            profile = profiles[edge]
            if profile is None:
                open_edges[edge] = False
                break
            xyz = shapely.get_coordinates(profile, include_z=True)
            if not forward:
                xyz = xyz[::-1]
            if pieces and abs(pieces[-1][-1, 2] - xyz[0, 2]) > CONTACT_TOLERANCE_M:
                open_edges[(edges == a).any(axis=1)] = False
                break
            pieces.append(xyz if not pieces else xyz[1:])
            if remaining <= 0 and b != 1:
                return None, remaining
        else:
            profile = shapely.LineString(np.concatenate(pieces))
            bounded = _bounded_walk_profile(profile, maximum_grade)
            if shorten and bounded is not None and remaining and len(pieces) > 2:
                return _shorten_walk(pieces, bounded, maximum_grade, trace, remaining)
            return bounded, remaining
    return None, remaining


class PavedWalkSurface:
    """Share the plan and slopes across route trials on one immutable mesh."""

    def __init__(self, mesh):
        self.mesh = mesh

    @cached_property
    def index(self):
        return surface_index(self.mesh)

    @cached_property
    def usable(self):
        return shapely.area(self.index.geometries) > CONTACT_TOLERANCE_M**2

    @cached_property
    def footprint(self):
        # Round only the footprint overlay. Near-coincident rotated corners
        # can drop whole panels during union.
        corners = self.mesh.vertices[self.mesh.triangles[self.usable], :2]
        return projected_union(shapely.polygons(np.round(corners, 9)), None)

    @cached_property
    def gradients(self):
        vertices = self.mesh.vertices
        slopes = np.zeros((len(self.usable), 2))
        slopes[self.usable] = _face_gradients(
            vertices[:, :2], self.mesh.triangles[self.usable], vertices[:, 2]
        )
        return slopes


def find_paved_walk(
    surface,
    domain,
    start,
    finish,
    *,
    width,
    maximum_grade,
    maximum_sites,
    maximum_traces,
    maximum_crossfall=None,
    guides=(),
    verified_guides=(),
    allow_detours=True,
):
    """Trace a supported walk. With a crossfall limit, check both grades across its width."""
    ends = np.asarray([start, finish], dtype=float)
    if (
        ends.shape != (2, 2)
        or not np.isfinite(ends).all()
        or not np.isfinite([width, maximum_grade]).all()
        or width <= 0
        or maximum_grade < 0
        or (
            maximum_crossfall is not None
            and not (np.isfinite(maximum_crossfall) and maximum_crossfall >= 0)
        )
        or type(maximum_sites) is not int
        or maximum_sites < 2
        or type(maximum_traces) is not int
        or maximum_traces < 1
    ):
        raise ValueError(
            "finite walk endpoints, dimensions and positive work limits required"
        )
    support = surface if isinstance(surface, PavedWalkSurface) else PavedWalkSurface(surface)
    surface = support.mesh
    if not len(surface.triangles) or domain.is_empty:
        return None
    if np.linalg.norm(ends[1] - ends[0]) <= CONTACT_TOLERANCE_M:
        return None
    segments_per_quadrant = 16
    radius = width / (2 * np.cos(np.pi / (4 * segments_per_quadrant)))
    index, usable = support.index, support.usable
    coverage = domain.intersection(support.footprint).buffer(CONTACT_TOLERANCE_M)
    centre = coverage.buffer(-radius, quad_segs=segments_per_quadrant)
    if centre.is_empty or not shapely.covers(centre, shapely.points(ends)).all():
        return None
    shapely.prepare(coverage)
    gradients = None
    if maximum_crossfall is not None:
        grade_limits = np.array([maximum_grade, maximum_crossfall]) + 1e-7
        gradients = support.gradients
        caps = shapely.buffer(shapely.points(ends), width / 2)
        cap, face = index.query(caps, "intersects")
        steep = usable[face] & (
            np.linalg.norm(gradients[face], axis=1) > np.linalg.norm(grade_limits)
        )
        if np.any(
            shapely.area(
                shapely.intersection(index.geometries[face[steep]], caps[cap[steep]])
            )
            > 0
        ):
            return None

    def trace(edge):
        swept = edge.buffer(radius, quad_segs=segments_per_quadrant)
        if not coverage.covers(swept):
            return None
        if gradients is not None:
            faces = index.query(swept, "intersects")
            faces = faces[usable[faces]]
            xy = shapely.get_coordinates(edge)
            along = (xy[1] - xy[0]) / edge.length
            axes = np.column_stack((along, along[::-1] * [-1, 1]))
            steep = np.any(abs(gradients[faces] @ axes) > grade_limits, axis=1)
            # Only a steep panel with positive overlap can reject this edge.
            if steep.any() and shapely.relate_pattern(
                index.geometries[faces[steep]], swept, "2********"
            ).any():
                return None
        profile = pavement_edge_profile(surface, index, edge)
        if profile is None:
            return None
        if gradients is not None and not _continuous_panels(surface, index, faces, swept):
            # Continuity of all contacts implies continuity of the interior
            # subset. On failure retry without boundary-only neighbours.
            inside = shapely.relate_pattern(index.geometries[faces], swept, "2********")
            if inside.all() or not _continuous_panels(surface, index, faces[inside], swept):
                return None
        return _bounded_walk_profile(profile, maximum_grade)

    direct = trace(shapely.LineString(ends))
    if direct is not None:
        return direct
    remaining = maximum_traces - 1
    if not remaining:
        return None
    planned_lines = _planned_lines(guides, maximum_sites)
    candidates = _planned_courses(
        (*verified_guides, *planned_lines), centre, ends, width
    )
    for candidate in candidates:
        points = shapely.get_coordinates(candidate)
        edges = shapely.linestrings(np.stack((points[:-1], points[1:]), axis=1))
        if len(edges) > remaining:
            continue
        sections = []
        for edge in edges:
            remaining -= 1
            profile = trace(edge)
            if profile is None:
                break
            xyz = shapely.get_coordinates(profile, include_z=True)
            if sections and abs(sections[-1][-1, 2] - xyz[0, 2]) > CONTACT_TOLERANCE_M:
                break
            sections.append(xyz if not sections else xyz[1:])
        else:
            profile = shapely.LineString(np.concatenate(sections))
            if (bounded := _bounded_walk_profile(profile, maximum_grade)) is not None:
                return bounded
    if not allow_detours or not remaining:
        return None
    sample = indexed_surface_elevations((surface.vertices, surface.triangles))
    shapely.prepare(centre)
    planned = _planned_walk_graph(planned_lines, ends, width, maximum_sites)
    if planned is not None:
        points, edges = planned
        profile, remaining = _search_grid(
            points,
            edges,
            centre,
            sample(points),
            maximum_grade,
            trace,
            remaining,
            shorten=False,
        )
        if profile is not None:
            return profile
    if not remaining:
        return None
    grid = _walk_grid(centre, ends, width / 2, maximum_sites)
    if grid is not None:
        points, edges = grid
        heights = sample(points)
        profile, remaining = _search_grid(
            points, edges, centre, heights, maximum_grade, trace, remaining
        )
        if profile is not None or not remaining:
            return profile
        if gradients is not None:
            # Additional bearings allow travel along a sloping strip.
            links = cKDTree(points).query_pairs(4 * width, output_type="ndarray")
            profile, remaining = _search_grid(
                points, links, centre, heights, maximum_grade, trace, remaining
            )
            if profile is not None or not remaining:
                return profile
    portals = _walk_portals(centre, ends, maximum_sites)
    if portals is None:
        return None
    points, edges = portals
    profile, _ = _search_grid(
        points, edges, centre, sample(points), maximum_grade, trace, remaining
    )
    return profile
