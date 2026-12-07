"""Retain source vertices and clip route fragments to Web Mercator tile cores."""

from dataclasses import dataclass
from math import asinh, atan, degrees, hypot, pi, sinh, sqrt, tan

from shapely import LineString, box, intersection

WORLD_CELLS = 1 << 46
THROUGH_TURN_COSINE = sqrt(3) / 2


@dataclass(frozen=True, slots=True)
class RouteVertex:
    point: tuple[int, int]
    support: tuple[tuple[int, int], tuple[int, int]] | None

    @property
    def observed(self):
        return self.support is None


@dataclass(frozen=True, slots=True)
class RouteFragment:
    tile: tuple[int, int, int]
    feature: int
    cell: float
    tags: tuple
    vertices: tuple[RouteVertex, ...]


def geography(point):
    x, y = point
    return (
        (x % WORLD_CELLS) / WORLD_CELLS * 360 - 180,
        degrees(atan(sinh(pi * (1 - 2 * y / WORLD_CELLS)))),
    )


def grid_point(longitude, latitude):
    return (
        round((longitude + 180) / 360 * WORLD_CELLS) % WORLD_CELLS,
        round((1 - asinh(tan(latitude * pi / 180)) / pi) / 2 * WORLD_CELLS),
    )


def opposing_spokes(origin, a, b, *, minimum_opposition=0.0):
    half = WORLD_CELLS // 2
    dx = (a[0] - origin[0] + half) % WORLD_CELLS - half
    ex = (b[0] - origin[0] + half) % WORLD_CELLS - half
    dy, ey = a[1] - origin[1], b[1] - origin[1]
    dot = dx * ex + dy * ey
    if minimum_opposition == 0.0:
        return dot < 0
    return dot < -minimum_opposition * hypot(dx, dy) * hypot(ex, ey)


def _clip_lines(coordinates, extent, core):
    points = tuple(
        point
        for index, point in enumerate(coordinates)
        if not index or point != coordinates[index - 1]
    )
    if len(points) < 2:
        return
    inside = [0 <= x <= extent and 0 <= y <= extent for x, y in points]
    if all(inside):
        yield tuple((point, None) for point in points)
        return
    fragment = []
    for a, b, inside_a, inside_b in zip(
        points[:-1], points[1:], inside[:-1], inside[1:]
    ):
        if inside_a and inside_b:
            start, end = a, b
        else:
            clipped = intersection(LineString((a, b)), core)
            if clipped.geom_type != "LineString" or clipped.is_empty:
                if fragment:
                    yield tuple(fragment)
                    fragment = []
                continue
            start, end = clipped.coords
        if fragment and start != fragment[-1][0]:
            yield tuple(fragment)
            fragment = []
        if not fragment:
            fragment.append((start, None if start == a else (a, b)))
        fragment.append((end, None if end == b else (a, b)))
        if not inside_b:
            yield tuple(fragment)
            fragment = []
    if fragment:
        yield tuple(fragment)


def _source_lines(geometry):
    kind, coordinates = geometry["type"], geometry["coordinates"]
    if kind == "LineString":
        yield coordinates
    elif kind == "MultiLineString":
        yield from coordinates


def tile_local_bounds(tile, extent, bounds):
    zoom, x, y = tile
    stride = WORLD_CELLS >> zoom
    cell = stride / extent
    west, north, east, south = bounds
    if east < west:
        if x * stride < WORLD_CELLS // 2:
            west -= WORLD_CELLS
        else:
            east += WORLD_CELLS
    return (
        (west - x * stride) / cell,
        (north - y * stride) / cell,
        (east - x * stride) / cell,
        (south - y * stride) / cell,
    )


def _overlaps(line, bounds):
    west, north, east, south = bounds
    xs, ys = zip(*line, strict=True)
    return max(xs) >= west and min(xs) <= east and max(ys) >= north and min(ys) <= south


def tile_fragments(tile, layer, bounds=None):
    """Decode line geometry, leaving transportation polygons to area recipes."""
    zoom, x, y = tile
    extent = layer["extent"]
    stride = WORLD_CELLS >> zoom
    cell = stride / extent
    core = box(0, 0, extent, extent)
    local = tile_local_bounds(tile, extent, bounds) if bounds is not None else None

    def grid(point):
        u, v = point
        return x * stride + round(u * cell), y * stride + round(v * cell)

    def vertex(point, support):
        if support is None:
            return RouteVertex(grid(point), None)
        a, b = (grid(p) for p in support)
        return RouteVertex(
            grid(point),
            tuple(sorted(((a[0] % WORLD_CELLS, a[1]), (b[0] % WORLD_CELLS, b[1])))),
        )

    for feature in layer["features"]:
        tags = tuple(sorted(feature["properties"].items()))
        for line in _source_lines(feature["geometry"]):
            if len(line) < 2 or (local is not None and not _overlaps(line, local)):
                continue
            for segment in _clip_lines(tuple(map(tuple, line)), extent, core):
                vertices = tuple(vertex(point, support) for point, support in segment)
                if len({v.point for v in vertices}) < 2:
                    continue
                yield RouteFragment(tile, feature.get("id") or 0, cell, tags, vertices)


def ordered_fragments(tiles, bounds=None):
    return tuple(
        fragment
        for tile, layer in sorted(tiles.items())
        for fragment in sorted(
            tile_fragments(tile, layer, bounds),
            key=lambda f: (
                f.feature,
                tuple((v.point, v.support or ()) for v in f.vertices),
                repr(f.tags),
            ),
        )
    )
