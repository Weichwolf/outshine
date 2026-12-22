"""Fit a crowned carriageway to mapped road axes on a shared world lattice."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from scipy.ndimage import map_coordinates
from scipy.spatial import cKDTree

from outshine.geometry.segment_crossings import segment_distance
from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width

from .crown_constraints import crown_constraints
from .grade_constraints import PAVEMENT_CROSS_SLOPE
from .road_grades import GRADE_LIMITS
from .route_tiles import WORLD_CELLS

MERCATOR_RADIUS_M = 6378137
WORLD_METRES = 2 * np.pi * MERCATOR_RADIUS_M
METRES_PER_CELL = WORLD_METRES / WORLD_CELLS
EARTHWORK_TAPER_M = 18.0
CROSSFALL_ONSET = 0.08
CROSSFALL_FULL = 0.25
GRADE_TRANSITION = 0.04
MAX_ROAD_WIDTH_M = max(ROAD_WIDTH.values())
BEND_COSINE = np.cos(np.deg2rad(15.0))
GROUND = ("land", 0, "", "", False)


def _unwrap(east, centre, period):
    return centre + (east - centre + period / 2) % period - period / 2


@dataclass(frozen=True, slots=True)
class MercatorTile:
    tile: tuple[int, int, int]

    @property
    def west(self):
        return self.tile[1] * (WORLD_METRES / (1 << self.tile[0]))

    @property
    def span(self):
        return WORLD_METRES / (1 << self.tile[0])

    def project(self, longitude, latitude):
        east = (longitude + 180) * (WORLD_METRES / 360)
        east = _unwrap(east, self.west + self.span / 2, WORLD_METRES)
        south = MERCATOR_RADIUS_M * (np.pi - np.arcsinh(np.tan(np.deg2rad(latitude))))
        return np.column_stack((east, south))

    def route_points(self, coordinates):
        projected = np.asarray(coordinates, dtype=float) * METRES_PER_CELL
        projected[..., 0] = _unwrap(
            projected[..., 0], self.west + self.span / 2, WORLD_METRES
        )
        return projected

    def grid(self, shape):
        rows, columns = shape
        zoom, x, y = self.tile
        stride = WORLD_CELLS >> zoom
        east = (x * stride + np.linspace(0, stride, columns)) * METRES_PER_CELL
        south = (y * stride + np.linspace(stride, 0, rows)) * METRES_PER_CELL
        xy = np.stack(np.meshgrid(east, south), axis=-1).reshape(-1, 2)
        diagonal = self.span * np.hypot(1 / (rows - 1), 1 / (columns - 1))
        return xy, diagonal

    def box(self, tile):
        zoom, x, y = tile
        span = WORLD_METRES / (1 << zoom)
        west = _unwrap(x * span, self.west + self.span / 2, WORLD_METRES)
        return shapely.box(west, y * span, west + span, (y + 1) * span)


def geodetic(xy):
    east, south = np.moveaxis(np.asarray(xy), -1, 0)
    longitude = (east / WORLD_METRES % 1) * 360 - 180
    latitude = np.rad2deg(np.arctan(np.sinh(np.pi - south / MERCATOR_RADIUS_M)))
    return longitude, latitude


def _road_edges(graph):
    edges = {}
    for path in graph.paths:
        if path.attributes.domain != GROUND:
            continue
        grade = GRADE_LIMITS.get(path.attributes.kind)
        width = (
            at_grade_width(dict(path.attributes.tags)) if grade is not None else None
        )
        if width is None:
            continue
        for a, b in zip(path.nodes[:-1], path.nodes[1:], strict=True):
            if a.point != b.point:
                pair = tuple(sorted((a.point, b.point)))
                before = edges.get(pair, (0, 1))
                edges[pair] = max(before[0], width), min(before[1], grade)
    return edges


def _support_nodes(graph):
    # Paths without a grade limit can still form a junction with a road.
    neighbours = defaultdict(set)
    for path in graph.paths:
        if path.attributes.domain != GROUND:
            continue
        for a, b in zip(path.nodes[:-1], path.nodes[1:], strict=True):
            if a.point != b.point:
                neighbours[a.point].add(b.point)
                neighbours[b.point].add(a.point)
    junctions = {node for node, adjacent in neighbours.items() if len(adjacent) != 2}
    junctions.update(contact.road.point for contact in graph.contacts)
    # Evaluate all degree-two nodes together. Unwrap each arm relative
    # to its own centre so paths crossing the date line retain their bend.
    pairs = [(node, *adjacent) for node, adjacent in neighbours.items() if len(adjacent) == 2]
    bends = []
    if pairs:
        points = np.asarray(pairs, dtype=float)
        direction = points[:, 1:] - points[:, :1]
        direction[:, :, 0] = _unwrap(direction[:, :, 0], 0, WORLD_CELLS)
        direction /= np.linalg.norm(direction, axis=2, keepdims=True)
        cosine = np.vecdot(direction[:, 0], direction[:, 1])
        bends = [pairs[i][0] for i in np.flatnonzero(cosine > -BEND_COSINE)]
    approaches = {
        tuple(sorted((portal.ground.point, portal.ground_next)))
        for portal in graph.portals
    }
    return sorted(junctions), sorted(bends), approaches


def _smooth(weight):
    weight = np.clip(weight, 0, 1)
    return weight * weight * (3 - 2 * weight)


def _support_weight(xy, scale, diagonal, geometries, margin, taper, nodes=()):
    distance = np.full(len(xy), np.inf)
    if len(nodes):
        distance, _ = cKDTree(nodes).query(xy)
    if len(geometries):
        # Contacts already inside a node exclusion cannot regain any weight.
        active = distance * scale - diagonal * scale > margin
        points = shapely.points(xy[active])
        tree = shapely.STRtree(geometries)
        nearest = tree.geometries[tree.nearest(points)]
        distance[active] = np.minimum(distance[active], shapely.distance(points, nearest))
    return _smooth((distance * scale - diagonal * scale - margin) / taper)


def _axis_height(xy, vertex, anchor, scale, solved, raw):
    """Follow fitted road heights, retaining the shared DEM datum at tile seams."""
    span = xy[-1] - xy[0]
    uv = (anchor - xy[0]) / span
    indices = uv[:, ::-1].T * (np.array(solved.shape) - 1)[:, None]
    fitted = map_coordinates(solved, indices, order=1, mode="nearest")
    edge = np.minimum(abs(xy[vertex] - xy[0]), abs(xy[vertex] - xy[-1])).min(axis=1)
    interior = (np.minimum(uv, 1 - uv) * abs(span)).min(axis=1)
    weight = _smooth(np.minimum(edge, interior) * scale / EARTHWORK_TAPER_M)
    return raw + weight * (fitted - raw)


def _road_owners(xy, columns, segments, index, reach):
    """Visit only grid rectangles within reach, breaking ties by sorted road key."""
    east = xy[:columns, 0]
    north = -xy[::columns, 1]
    low = np.nextafter(segments.min(axis=1) - reach, -np.inf)
    high = np.nextafter(segments.max(axis=1) + reach, np.inf)
    left = east.searchsorted(low[:, 0])
    top = north.searchsorted(-high[:, 1])
    width = east.searchsorted(high[:, 0], side="right") - left
    height = north.searchsorted(-low[:, 1], side="right") - top
    counts = width * height
    # Many long diagonals can cover the same tile. Bound temporary pair storage.
    if counts.sum() > min(16 * len(xy), 1 << 20):
        vertex, owner = index.query_nearest(shapely.points(xy), max_distance=reach)
        order = np.lexsort((owner, vertex))
        unique = order[np.r_[True, np.diff(vertex[order]) != 0]] if len(order) else order
        return vertex[unique], owner[unique]

    owner = np.repeat(np.arange(len(counts)), counts)
    offset = np.arange(len(owner)) - (counts.cumsum() - counts)[owner]
    row, column = np.divmod(offset, width[owner])
    vertex = (top[owner] + row) * columns + left[owner] + column
    (x0, y0), (x1, y1) = segments.transpose(1, 2, 0)
    distance = segment_distance(
        xy[vertex, 0], xy[vertex, 1], x0[owner], y0[owner], x1[owner], y1[owner],
    )
    best = np.full(len(xy), np.inf)
    np.minimum.at(best, vertex, distance)
    nearest = distance == best[vertex]
    selected = np.full(len(xy), len(counts))
    np.minimum.at(selected, vertex[nearest], owner[nearest])
    active = np.flatnonzero(best <= reach)
    return active, selected[active]


def grade_crossfall(tile, latitude, solved, graph, elevation, reserved=(), absent=()):
    edges = _road_edges(graph)
    if not edges:
        return solved, None
    keys = sorted(edges)
    segments = tile.route_points(keys)
    ways = shapely.linestrings(segments)
    index = shapely.STRtree(ways)
    widths, limits = np.array([edges[key] for key in keys]).T
    xy, diagonal = tile.grid(solved.shape)
    scale = np.repeat(np.cos(np.deg2rad(latitude)), solved.shape[1])
    reach = diagonal + (EARTHWORK_TAPER_M + widths.max() / 2) / scale.min()
    vertex, owner = _road_owners(xy, solved.shape[1], segments, index, reach)
    if not len(vertex):
        return solved, None
    start, end = segments[owner].transpose(1, 0, 2)
    direction = end - start
    length = np.linalg.norm(direction, axis=1)
    direction /= length[:, None]
    along = np.clip(((xy[vertex] - start) * direction).sum(axis=1), 0, length)
    anchor = start + along[:, None] * direction
    local_scale = scale[vertex]
    offset = np.linalg.norm(xy[vertex] - anchor, axis=1) * local_scale
    half_width = widths[owner] / 2
    blend = _smooth(
        1 - (offset - half_width - diagonal * local_scale) / EARTHWORK_TAPER_M
    )
    normal = direction[:, [1, 0]] * [-1, 1]
    shoulder = normal * (half_width / local_scale)[:, None]
    fore = direction * (half_width / local_scale)[:, None]
    lateral, centre, far, back, forward = elevation(
        np.stack(
            (anchor - shoulder, anchor, anchor + shoulder, anchor - fore, anchor + fore)
        )
    )
    width = 2 * half_width
    crossfall = np.abs(far - lateral) / width
    grade = np.abs(forward - back) / width
    # Test the two slope factors before building obstacle geometry or
    # searching for junctions. Neither protection nor taper can add weight.
    lateral_weight = _smooth((crossfall - CROSSFALL_ONSET) / (CROSSFALL_FULL - CROSSFALL_ONSET))
    axial_weight = _smooth(1 - (grade - limits[owner]) / GRADE_TRANSITION)
    keep = (blend > 0) & (lateral_weight > 0) & (axial_weight > 0)
    if not keep.any():
        return solved, None
    vertex, local_scale, blend = vertex[keep], local_scale[keep], blend[keep]
    junctions, bends, approaches = _support_nodes(graph)
    # Only approaches and crossings within the support taper can alter
    # a surviving sample. Keep whole segments, including both endpoints.
    reach = diagonal + (MAX_ROAD_WIDTH_M + EARTHWORK_TAPER_M) / local_scale.min()
    samples = xy[vertex]
    lower = np.nextafter(samples.min(axis=0) - reach, -np.inf)
    upper = np.nextafter(samples.max(axis=0) + reach, np.inf)
    nearby = index.query(shapely.box(*lower, *upper))
    blocked = [*reserved, *(ways[i] for i in nearby if keys[i] in approaches)]
    rows, b = index.query(ways[nearby], predicate="crosses")
    a = nearby[rows]
    unique_crossings = a < b
    if unique_crossings.any():
        blocked.extend(
            shapely.intersection(ways[a[unique_crossings]], ways[b[unique_crossings]])
        )
    for geometries, nodes, margin, taper in (
        (blocked, junctions, MAX_ROAD_WIDTH_M, EARTHWORK_TAPER_M),
        ((), bends, 2 * MAX_ROAD_WIDTH_M, EARTHWORK_TAPER_M),
        (absent, (), EARTHWORK_TAPER_M + MAX_ROAD_WIDTH_M / 2, MAX_ROAD_WIDTH_M),
    ):
        if not len(geometries) and not nodes:
            continue
        active = blend > 0
        blend[active] *= _support_weight(
            xy[vertex[active]], local_scale[active], diagonal, geometries, margin,
            taper, tile.route_points(nodes) if nodes else (),
        )
    # Preserve the original multiplication order at shared tile edges.
    blend *= lateral_weight[keep]
    blend *= axial_weight[keep]
    centre = _axis_height(xy, vertex, anchor[keep], local_scale, solved, centre[keep])
    offset = offset[keep]
    valid = np.isfinite(blend) & np.isfinite(centre) & (blend > 0)
    result = solved.copy().ravel()
    selected = vertex[valid]
    crown = centre[valid] - PAVEMENT_CROSS_SLOPE * offset[valid]
    result[selected] += blend[valid] * (crown - result[selected])
    target = result.reshape(solved.shape)
    return target, crown_constraints(
        xy, latitude, solved, target, segments, widths, limits
    )
