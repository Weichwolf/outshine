"""Reuse fitted terrain cuts before bank grading, tile stitching and near-field refinement."""

from contextlib import suppress
from hashlib import sha256
from os import utime
from zipfile import BadZipFile

import numpy as np
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from outshine.geometry.partition_cache import cached_boundary, store_partition
from outshine.geometry.polygons import polygonal_area, simple_parts
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    at_grade_routes,
    clip_route_surface,
    metric_at_grade_features,
    partition_triangles,
    terrain_triangles,
)


def _identity(arrays, footprints, breaks, cover_base, recipe):
    digest = sha256()
    versions = (
        recipe,
        shapely.__version__,
        shapely.geos_version,
        np.__version__,
    )
    digest.update(repr((versions, tuple(footprints), cover_base)).encode())
    for values in arrays:
        digest.update(repr((values.dtype.str, values.shape)).encode())
        digest.update(np.ascontiguousarray(values))
    return _geometry_key(digest, [*footprints.values(), *breaks])


def _geometry_key(digest, shapes):
    digest.update(shapely.get_precision(shapes))
    for data in shapely.to_wkb(shapes, include_srid=True):
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)
    return digest.hexdigest()


def _read(path, key, vertices):
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            parts = [
                (label, data[f"v{i}"] if cut else vertices, data[f"f{i}"])
                for i, (label, cut) in enumerate(data["parts"])
            ]
            with suppress(OSError):
                utime(path)
            return parts
    except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError):
        return None


def _write(path, key, vertices, parts):
    arrays = {}
    labels = []
    for i, (label, points, faces) in enumerate(parts):
        labels.append((label, points is not vertices))
        if points is not vertices:
            arrays[f"v{i}"] = points
        arrays[f"f{i}"] = faces
    store_partition(path, key, parts=np.asarray(labels), **arrays)


def cached_layout(cache, recipe, shapes, build):
    if cache is None or not len(shapes):
        return build()
    key = _geometry_key(sha256(repr(recipe).encode()), shapes)
    return cached_boundary(cache, key, build)


def _repair_building_group(group):
    """Keep all touching rings together when repairing a tiled MultiPolygon."""
    if group.is_valid:
        return group
    parts = shapely.get_parts(group)
    if shapely.get_precision(group) or not shapely.is_valid(parts).all():
        return shapely.make_valid(group)
    index = shapely.STRtree(parts)
    links = []
    # Bound pair storage even for pathological stacks of coincident outlines.
    budget = 16 * len(parts)
    for start in range(0, len(parts), 64):
        pairs = index.query(parts[start:start + 64], predicate="intersects")
        budget -= pairs.shape[1]
        if budget < 0:
            return shapely.make_valid(group)
        pairs[0] += start
        links.append(pairs)
    rows, cols = np.concatenate(links, axis=1)
    graph = csr_matrix((np.ones(len(rows), bool), (rows, cols)), shape=(len(parts), len(parts)))
    count, labels = connected_components(graph, directed=False)
    if count == 1:
        return shapely.make_valid(group)
    # Isolated valid buildings need no overlay. Keep collapsed lines from
    # the other components because they also reserve ground at the bank.
    shared = np.bincount(labels)[labels] > 1
    order = np.flatnonzero(shared)
    if not len(order):
        return shapely.make_valid(group)
    order = order[np.argsort(labels[order], kind="stable")]
    indices = np.r_[0, np.cumsum(np.diff(labels[order]) != 0)]
    clusters = shapely.multipolygons(parts[order], indices=indices)
    return shapely.geometrycollections(np.r_[parts[~shared], shapely.make_valid(clusters)])


def _repair_buildings(buildings):
    buildings = np.asarray(buildings, dtype=object)
    grouped = (shapely.get_type_id(buildings) == shapely.GeometryType.MULTIPOLYGON) & (
        shapely.get_num_geometries(buildings) >= 64
    )
    repaired = np.empty_like(buildings)
    repaired[~grouped] = shapely.make_valid(buildings[~grouped])
    for i in np.flatnonzero(grouped):
        repaired[i] = _repair_building_group(buildings[i])
    return repaired


def repaired_footprints(buildings, *, cache):
    """Keep source order and individual parts when reusing repaired obstacles."""
    if cache is None or not len(buildings):
        return _repair_buildings(buildings)
    recipe = ("obstacles-v2", shapely.__version__, shapely.geos_version)
    repaired = cached_layout(
        cache, recipe, buildings, lambda: shapely.GeometryCollection(_repair_buildings(buildings)),
    )
    return shapely.get_parts(repaired)


def route_footprints(group, nw, se, domain, focal, *, sand_area=None, cache=None):
    """Reuse the on-grade layout only for identical projected ways and tags."""
    features = list(metric_at_grade_features(group, nw, se))

    def fit():
        return at_grade_routes(features, domain, focal=focal, sand_area=sand_area)

    if cache is None or not features:
        return fit()
    recipe = ("routes-v2", shapely.__version__, shapely.geos_version, np.__version__, focal, ROUTE_MATERIALS)
    digest = sha256(repr(recipe).encode())
    digest.update(repr([props for _, props in features]).encode())
    shapes = [domain, *(geometry for geometry, _ in features)]
    if sand_area is not None:
        shapes.append(sand_area)
    key = _geometry_key(digest, shapes)

    def build():
        routes = fit()
        return shapely.GeometryCollection([routes[name] for name in ROUTE_MATERIALS])

    parts = shapely.get_parts(cached_boundary(cache, key, build))
    return dict(zip(ROUTE_MATERIALS, parts, strict=True))


def clipped_routes(routes, tile, *, cache):
    """Share tile cuts while the projected routes and clipping extent agree."""
    surfaces = [routes[name] for name in ROUTE_MATERIALS]
    inputs = [tile, *surfaces]
    # A collection can report floating precision even when its members
    # carry fixed grids that WKB would discard.
    if cache is not None and np.any(shapely.get_precision(inputs)):
        cache = None

    def clip():
        return shapely.GeometryCollection([clip_route_surface(area, tile) for area in surfaces])

    recipe = ("route-cuts-v2", shapely.__version__, shapely.geos_version, ROUTE_MATERIALS)
    return shapely.get_parts(cached_layout(cache, recipe, inputs, clip))


def _buffer_components(parts, margin):
    # Inside a polygon, each gap shrinks independently. Avoid noding all
    # courtyard offsets together with the street perimeter and other lots.
    perforated = shapely.get_num_interior_rings(parts) >= 32
    expanded = shapely.buffer(parts[~perforated], margin, quad_segs=2)
    if not perforated.any():
        return shapely.union_all(expanded)
    pieces = list(expanded)
    for area in parts[perforated]:
        rings = shapely.get_rings(area)
        outer = shapely.Polygon(rings[0]).buffer(margin, quad_segs=2)
        gaps = shapely.buffer(shapely.polygons(rings[1:]), -margin, quad_segs=2)
        # Eroding disjoint holes cannot introduce overlaps.
        if not shapely.is_empty(gaps).all():
            outer = outer.difference(shapely.coverage_union_all(gaps))
        pieces.append(outer)
    return shapely.union_all(pieces)


def _reservation_margin(obstacles, margin):
    # A positive buffer distributes over union. In dense tiles, noding all
    # offset curves together generates many crossings inside the final area.
    # Let the cascaded union discard interior edges as it merges neighbours.
    count = shapely.get_num_geometries(obstacles)
    if margin > 0 and count >= 256 and shapely.get_precision(obstacles) == 0:
        x0, y0, x1, y1 = obstacles.bounds
        # Long connected road networks can have few components. Estimate
        # offset overlap from both end caps and strips along the boundaries.
        if 8 * count * margin**2 + 2 * margin * obstacles.length >= (x1 - x0) * (y1 - y0):
            return _buffer_components(shapely.get_parts(obstacles), margin)
    return obstacles.buffer(margin, quad_segs=2)


def _sparse_envelopes(parts):
    # Stacks of coincident footprints have no useful separation. Limit
    # both the first query and total overlap before clustering in GEOS.
    tree = shapely.STRtree(parts)
    budget = 24 * len(parts)
    batch = max(1, min(64, (1 << 21) // len(parts)))
    for first in range(0, len(parts), batch):
        budget -= tree.query(parts[first:first + batch]).shape[1]
        if budget < 0:
            return False
    return True


def _margin_obstacles(shapes):
    """Dissolve touching obstacles together before expanding the combined footprint."""
    if shapely.geos_version >= (3, 12, 0):
        # Tile-wide collections hide the gaps between individual buildings.
        # Retain both polygon holes and collapsed lines from building repairs.
        parts = simple_parts(shapes)
        if len(parts) >= 512 and not np.any(shapely.get_precision(parts)) and _sparse_envelopes(parts):
            with suppress(shapely.errors.GEOSException):
                return shapely.disjoint_subset_union_all(parts)
    return shapely.union_all(shapes)


def tile_reservation(shapes, *, cache, grid_size=None, margin=None, areas_only=False):
    """Reuse the exact dissolved obstacle boundary across view-dependent cuts."""
    def dissolve():
        if grid_size is None and margin is not None and margin > 0:
            result = _margin_obstacles(shapes)
        else:
            result = shapely.union_all(shapes, grid_size=grid_size)
        if margin is not None:
            result = _reservation_margin(result, margin)
        return polygonal_area(result) if areas_only else result

    recipe = ("reservation-v1", shapely.__version__, shapely.geos_version, grid_size, margin)
    if margin is not None and margin > 0:
        recipe += ("component-buffers-v3",)
    if areas_only:
        recipe += ("areas",)
    return cached_layout(cache, recipe, shapes, dissolve)


def relief_reservation(shapes, samples, *, margin, fade, cache):
    """Keep whole obstacles within the combined protection and fade distance."""
    if not len(samples):
        return shapely.Polygon()
    parts = simple_parts(shapes)
    # Include touching obstacles without clipping artificial edges into the fade.
    reach = np.nextafter(margin + fade, np.inf)
    nearby = shapely.dwithin(shapely.multipoints(samples), parts, reach)
    return tile_reservation(parts[nearby], cache=cache, margin=margin)


def partition_tile(
    vertices, cells, base, names, footprints, *, breaks=(), cover_base=None, cache=None, adaptive=False,
):
    if cells.shape[1] == 4:
        cells = terrain_triangles(cells)
        base = np.repeat(base, 2)
    if cache is None or adaptive:
        def reuse_cuts(ground, materials, rings, edges, parts):
            # Refinement can renumber vertices far from any cut. The ordered
            # rings capture shared-edge trimming independently of those IDs.
            key = _identity(
                (ground, materials), footprints, (edges, shapely.geometrycollections(rings)),
                cover_base, "partition-cuts-v1",
            )
            path = cache / f"{key}.npz"
            saved = _read(path, key, None)
            if saved is not None:
                return saved
            result = list(parts)
            _write(path, key, None, result)
            return result

        yield from partition_triangles(
            vertices, cells, base, names, footprints, breaks=breaks, cover_base=cover_base,
            cut_cache=reuse_cuts if cache is not None else None,
        )
        return
    key = _identity((vertices, cells, base), footprints, breaks, cover_base, "partition-v1")
    path = cache / f"{key}.npz"
    parts = _read(path, key, vertices)
    if parts is None:
        parts = list(
            partition_triangles(
                vertices,
                cells,
                base,
                {i: i for i in names} if isinstance(names, dict) else range(len(names)),
                footprints,
                breaks=breaks,
                cover_base=cover_base,
            )
        )
        _write(path, key, vertices, parts)
    for label, points, faces in parts:
        yield names[label], points, faces
