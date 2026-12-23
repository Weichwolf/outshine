"""Reuse fitted terrain cuts before bank grading, tile stitching and near-field refinement."""

import numpy as np
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from outshine.geometry.mesh_cache import read_surface, store_surface
from outshine.geometry.partition_cache import (
    cache_digest,
    cached_boundary,
    cached_layout,
    geometry_key,
)
from outshine.geometry.polygons import (
    obstacle_union,
    polygonal_area,
    simple_parts,
    valid_parts,
)
from outshine.terrain.building_obstacles import repair_blocks
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    at_grade_routes,
    clip_route_surface,
    metric_at_grade_features,
    partition_triangles,
    terrain_triangles,
)


def _identity(arrays, footprints, breaks, cover_base, recipe):
    digest = cache_digest()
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
    return geometry_key(digest, [*footprints.values(), *breaks])


def _repair_clusters(clusters, windows=None):
    """Resolve simple pairs with a single overlay, preserving shared walls."""
    pairs = np.flatnonzero(shapely.get_num_geometries(clusters) == 2)
    if len(pairs) < 32:
        return repair_blocks(clusters, windows=windows)
    a, b = (shapely.get_geometry(clusters[pairs], i) for i in range(2))
    simple = (shapely.get_num_interior_rings(a) == 0) & (shapely.get_num_interior_rings(b) == 0)
    pairs, a, b = pairs[simple], a[simple], b[simple]
    # For two simple rings crossing twice, linework repair keeps the two
    # outer lobes and removes the doubly covered lens. A single shared
    # wall between disjoint interiors survives as a separate line.
    contact = shapely.intersection(shapely.boundary(a), shapely.boundary(b))
    kind = shapely.get_type_id(contact)
    wall = (kind == shapely.GeometryType.LINESTRING) & shapely.touches(a, b)
    lens = (kind == shapely.GeometryType.MULTIPOINT) & (shapely.get_num_geometries(contact) == 2)
    use = wall | (lens & shapely.overlaps(a, b))
    result = np.empty_like(clusters)
    result[pairs[use]] = shapely.symmetric_difference(a[use], b[use])
    result[pairs[wall]] = shapely.geometrycollections(np.column_stack((result[pairs[wall]], contact[wall])))
    other = np.ones(len(clusters), dtype=bool)
    other[pairs[use]] = False
    result[other] = repair_blocks(clusters[other], windows=windows)
    return result


def _repair_building_group(group, windows=None):
    """Keep all touching rings together when repairing a tiled MultiPolygon."""
    if group.is_valid:
        return group
    parts = shapely.get_parts(group)
    if shapely.get_precision(group) or not valid_parts(parts).all():
        return shapely.make_valid(group)
    index = shapely.STRtree(parts)
    links = []
    # Bound pair storage even for pathological stacks of coincident outlines.
    budget = 16 * len(parts)
    batch = max(1, (1 << 16) // len(parts))
    for start in range(0, len(parts), batch):
        rows, cols = index.query(parts[start:start + batch])
        rows += start
        # The contact graph is undirected. Test each pair once, but charge
        # both directions and nonempty self contacts to the original limit.
        budget -= np.count_nonzero(rows == cols)
        upper = rows < cols
        rows, cols = rows[upper], cols[upper]
        hit = shapely.intersects(parts[rows], parts[cols])
        budget -= 2 * np.count_nonzero(hit)
        if budget < 0:
            return shapely.make_valid(group)
        links.append((rows[hit], cols[hit]))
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
    try:
        repaired = _repair_clusters(clusters, windows)
    except shapely.errors.GEOSException:
        repaired = shapely.make_valid(clusters)
    return shapely.geometrycollections(np.r_[parts[~shared], repaired])


def _repair_buildings(buildings, windows=None):
    buildings = np.asarray(buildings, dtype=object)
    grouped = (shapely.get_type_id(buildings) == shapely.GeometryType.MULTIPOLYGON) & (
        shapely.get_num_geometries(buildings) >= 16
    )
    repaired = np.empty_like(buildings)
    repaired[~grouped] = shapely.make_valid(buildings[~grouped])
    for i in np.flatnonzero(grouped):
        repaired[i] = _repair_building_group(buildings[i], windows)
    return repaired


def repaired_footprints(buildings, *, cache, windows=None):
    """Preserve source order. With windows only overlapping blocks are guaranteed."""
    if windows is not None:
        if not len(windows) or not len(buildings):
            return np.empty(0, dtype=object)
        rows = np.unique(shapely.STRtree(buildings).query(windows)[1])
        buildings = np.asarray(buildings, dtype=object)[rows]
    if cache is None or not len(buildings):
        return _repair_buildings(buildings, windows)
    recipe = ("obstacles-v7", shapely.__version__, shapely.geos_version)
    if windows is not None:
        recipe += ("sparse", len(windows))
    repaired = cached_layout(
        cache, recipe, buildings if windows is None else [*buildings, *windows],
        lambda: shapely.GeometryCollection(_repair_buildings(buildings, windows)),
    )
    return shapely.get_parts(repaired)


def route_footprints(group, nw, se, domain, focal, *, sand_area=None, cache=None):
    """Reuse the on-grade layout only for identical projected ways and tags."""
    # Zoom changes only the eligibility of linear features. Key the layout
    # on the ordered survivors so the same network can serve adjacent scales.
    features = list(metric_at_grade_features(group, nw, se, focal=focal))

    def fit():
        return at_grade_routes(features, domain, regional=focal is not None, sand_area=sand_area)

    if cache is None or not features:
        return fit()
    recipe = ("routes-v9", shapely.__version__, shapely.geos_version, np.__version__, focal is not None, ROUTE_MATERIALS)
    digest = cache_digest(repr(recipe).encode())
    digest.update(repr([props for _, props in features]).encode())
    shapes = [domain, *(geometry for geometry, _ in features)]
    if sand_area is not None:
        shapes.append(sand_area)
    key = geometry_key(digest, shapes)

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
        return shapely.GeometryCollection([clip_route_surface(area, tile, regional=True) for area in surfaces])

    recipe = ("route-cuts-v3", shapely.__version__, shapely.geos_version, ROUTE_MATERIALS)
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


def tile_reservation(shapes, *, cache, grid_size=None, margin=None, areas_only=False):
    """Reuse the exact dissolved obstacle boundary across view-dependent cuts."""
    def dissolve():
        if grid_size is None and margin is not None and margin > 0:
            result = obstacle_union(shapes)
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


def bank_obstacles(parts, *, cache):
    """Snap individual bank obstacles without overlaying their interiors."""
    grid = 1e-6
    parts = np.asarray(parts, dtype=object)
    areas = parts[shapely.get_type_id(parts) == shapely.GeometryType.POLYGON]
    if not len(areas):
        return shapely.GeometryCollection()

    def snap():
        snapped = shapely.set_precision(areas, grid)
        return shapely.GeometryCollection(shapely.set_precision(snapped, 0))

    recipe = ("bank-obstacles-v1", grid, shapely.__version__, shapely.geos_version)
    return cached_layout(cache, recipe, areas, snap)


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
    regional=False,
):
    if cells.shape[1] == 4:
        cells = terrain_triangles(cells)
        base = np.repeat(base, 2)
    if cache is None or adaptive:
        def reuse_cuts(ground, materials, rings, edges, parts):
            # Refinement can renumber vertices far from any cut. The ordered
            # rings capture shared-edge trimming independently of those IDs.
            key = _identity(
                (ground, materials, rings.xy, rings.sizes), footprints, (edges,),
                cover_base, "partition-runs-v1",
            )
            saved = read_surface(cache, key)
            if saved is not None:
                return saved
            result = list(parts)
            store_surface(cache, key, result)
            return result

        yield from partition_triangles(
            vertices, cells, base, names, footprints, breaks=breaks, cover_base=cover_base,
            regional=regional, cut_cache=reuse_cuts if cache is not None else None,
        )
        return
    recipe = "regional-partition-v3" if regional else "partition-v2"
    key = _identity((vertices, cells, base), footprints, breaks, cover_base, recipe)
    parts = read_surface(cache, key, shared_vertices=vertices)
    if parts is None:
        parts = list(
            partition_triangles(
                vertices,
                cells,
                base,
                {i: i for i in names} if isinstance(names, dict) else range(len(names)),
                footprints,
                breaks=breaks,
                cover_base=cover_base, regional=regional,
            )
        )
        store_surface(cache, key, parts, shared_vertices=vertices)
    for label, points, faces in parts:
        yield names[label], points, faces
