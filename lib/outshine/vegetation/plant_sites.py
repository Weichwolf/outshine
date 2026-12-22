"""Sample tile-stable plant sites and root their geometry in the solved ground."""

from contextvars import ContextVar

import numpy as np
import shapely

from outshine.geometry.geodesy import ecef
from outshine.geometry.point_grid import PolygonGrid
from outshine.sources.tiles import tile_geography
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.site_cache import load_sites, site_slot, store_sites
from outshine.water.shore_grade import smoothstep

HASH_X = np.uint32(0x9E3779B9)
HASH_Y = np.uint32(0x85EBCA6B)
HASH_Z = np.uint32(0xC2B2AE35)
PATTERN_BATCH = 8_192
pattern_kernel = ContextVar("pattern_kernel", default=None)


def _uniform_bits(bits):
    bits = (bits ^ (bits >> 16)) * np.uint32(0x7FEB352D)
    bits = (bits ^ (bits >> 15)) * np.uint32(0x846CA68B)
    return (bits ^ (bits >> 16)) / 2**32


def _earth_cell_rank(x, y, z, seed):
    return _uniform_bits(x * HASH_X ^ y * HASH_Y ^ z * HASH_Z ^ np.uint32(seed & 0xFFFFFFFF))


def earth_patterns(points, *fields):
    """Share one coordinate upload and readback across co-located fields."""
    if len(points) > PATTERN_BATCH and len(fields) > 1 and (kernel := pattern_kernel.get()) is not None:
        computed = kernel(points, *fields[0], extra=fields[1:])
        if computed is not None:
            return tuple(computed)
    return tuple(earth_pattern(points, seed, spacing) for seed, spacing in fields)


def earth_pattern(points, seed, spacing):
    """Interpolate a metric field in Earth-centred coordinates."""
    if len(points) <= PATTERN_BATCH:
        return _pattern_block(points, seed, spacing)
    kernel = pattern_kernel.get()
    if kernel is not None:
        computed = kernel(points, seed, spacing)
        if computed is not None:
            return computed
    result = np.empty(len(points))
    for first in range(0, len(points), PATTERN_BATCH):
        batch = slice(first, first + PATTERN_BATCH)
        result[batch] = _pattern_block(points[batch], seed, spacing)
    return result


def _pattern_block(points, seed, spacing):
    # Share the cell hashes across corners. Reduce adjacent pairs in the
    # same order as a contiguous eight-corner sum, without storing all eight.
    cells = np.ascontiguousarray(points.T) / spacing
    lower = np.floor(cells)
    u, v, w = smoothstep(np.subtract(cells, lower, dtype=np.result_type(cells, np.int64)))
    # A scan line often visits the same cell many times. Hash the eight
    # corners once per run, keeping each point's interpolation weights.
    runs = None
    if len(points) >= 1024:
        a, b, c = lower
        changed = np.zeros(len(points), dtype=bool)
        changed[1:] = (a[1:] != a[:-1]) | (b[1:] != b[:-1]) | (c[1:] != c[:-1])
        if np.count_nonzero(changed) < len(points) // 3:
            runs = np.cumsum(changed)
            changed[0] = True
            lower = lower[:, np.flatnonzero(changed)]
    x, y, z = lower.astype(np.int64, copy=False).astype(np.uint32)
    hx, hy, hz = x * HASH_X, y * HASH_Y, z * HASH_Z
    key = np.uint32(seed & 0xFFFFFFFF)
    low, high = hz ^ key, (hz + HASH_Z) ^ key
    bottom = 1 - w

    def column(bits, weight):
        left, right = _uniform_bits(bits ^ low), _uniform_bits(bits ^ high)
        if runs is not None:
            left, right = left[runs], right[runs]
        return weight * bottom * left + weight * w * right

    def plane(bits, weight):
        return column(bits ^ hy, weight * (1 - v)) + column(bits ^ (hy + HASH_Y), weight * v)

    return plane(hx, 1 - u) + plane(hx + HASH_X, u)


def site_rank(source, xy, seed):
    """Assign a uniform rank to a fixed root in quarter-metre Earth-centred cells."""
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    lon = (lon + 180) % 360 - 180
    cells = np.rint(4 * ecef(lat, lon, 0)).astype(np.int64).astype(np.uint32)
    x, y, z = cells.T
    return _earth_cell_rank(x, y, z, seed)


def patch_density(source, xy, seed, *, scale=1.0):
    if len(xy) > PATTERN_BATCH and (kernel := pattern_kernel.get()) is not None:
        computed = kernel(xy, seed, scale, source=source)
        if computed is not None:
            return computed
    longitude_latitude = np.array([source.lon, source.lat]) + xy / source.metres
    longitude = longitude_latitude[:, 0]
    longitude[longitude >= 180] -= 360
    longitude[longitude < -180] += 360
    uv = longitude_latitude * (np.array([11600.0, 20000.0]) / scale)
    cells = np.floor(uv).astype(np.int64)
    weight = uv - cells
    weight = weight**2 * (3 - 2 * weight)
    x, y = cells.astype(np.uint32).T
    key = np.uint32(seed & 0xFFFFFFFF)
    hx, hy = x * HASH_X, y * HASH_Y
    right = (hx + HASH_X) ^ key
    hx ^= key
    top = hy + HASH_Y
    a, b = _uniform_bits(hx ^ hy), _uniform_bits(right ^ hy)
    c, d = _uniform_bits(hx ^ top), _uniform_bits(right ^ top)
    u, v = weight.T
    return ((1 - u) * a + u * b) * (1 - v) + ((1 - u) * c + u * d) * v


def scatter_vertices(vertices, anchors, angles, scales):
    """Apply the same yaw and uniform scale to XY footprints and XYZ meshes."""
    x, y = vertices[:, :2].T
    c, s = np.cos(angles[:, None]), np.sin(angles[:, None])
    components = [c * x - s * y, s * x + c * y]
    if vertices.shape[1] == 3:
        components.append(np.broadcast_to(vertices[:, 2], components[0].shape))
    return np.stack(components, axis=-1) * scales[:, None, None] + anchors[:, None, :]


def scatter_mesh(mesh, anchors, angles, scales):
    vertices, faces = mesh
    points = scatter_vertices(vertices, anchors, angles, scales)
    offsets = np.arange(len(anchors), dtype=np.int32) * len(vertices)
    return points.reshape(-1, 3), (faces + offsets[:, None, None]).reshape(-1, 3)


def plant_windows(lo, hi, footprint, anchor, metres):
    if footprint is None:
        yield lo, hi
        return
    lower, upper = (np.array([lo, hi]) - anchor) * metres
    try:
        covered = shapely.clip_by_rect(footprint, *lower, *upper)
    except shapely.errors.GEOSException:
        # Rectangle clipping can collapse a thin ring at the window boundary.
        covered = shapely.intersection(
            shapely.make_valid(footprint), shapely.box(*lower, *upper)
        )
    if covered.is_empty:
        return
    west, south, east, north = covered.bounds
    for x in np.arange(west, east, 512.0):
        for y in np.arange(south, north, 512.0):
            end = (min(x + 512.0, east), min(y + 512.0, north))
            if shapely.intersects(covered, shapely.box(x, y, *end)):
                yield anchor + [x, y] / metres, anchor + end / metres


def bounded_sites(plan, lower, upper, *, include_ids=True):
    sites = plan.sites(lower, upper, max_cells=65536, include_ids=include_ids)
    if sites is not None:
        yield sites
        return
    cell_counts = np.ceil(upper / plan.cell_m) - np.floor(lower / plan.cell_m)
    axis = int(np.argmax(cell_counts))
    if cell_counts[axis] <= 1:
        raise RuntimeError("canonical plant cell exceeds the site query budget")
    midpoint = plan.cell_m * (
        np.floor(lower[axis] / plan.cell_m) + cell_counts[axis] // 2
    )
    left, right = upper.copy(), lower.copy()
    left[axis] = right[axis] = midpoint
    yield from bounded_sites(plan, lower, left, include_ids=include_ids)
    yield from bounded_sites(plan, right, upper, include_ids=include_ids)


def _tile_batches(plan, lower, upper, slot):
    if slot is not None:
        cached = load_sites(slot, plan, lower, upper)
        if cached is not None:
            yield cached
            return
    count = 0
    for count, sites in enumerate(bounded_sites(plan, lower, upper, include_ids=False), 1):
        yield sites["xy"], sites["marks"]
    if slot is not None and count == 1:
        store_sites(slot, plan, lower, upper, sites)


def tile_sites(
    source, centre, radius, seed, *, density, cell_size, receipts=None, footprint=None,
    tiles=None, cache=None, half_extent=None,
):
    """Draw stable sites from vector coverage or an explicit geographic tile set."""
    anchor = np.array([source.lon, source.lat])
    # Clip the cell query before drawing any sites. Leave room for the
    # geographic round trip and test the exact square in local metres.
    # Preserve the partition and order of footprint-based plant windows.
    extent = radius
    if half_extent is not None and footprint is None:
        extent = min(radius, half_extent + 1e-6)
    lower = anchor + (centre - extent) / source.metres
    upper = anchor + (centre + extent) / source.metres
    component_index = None
    if isinstance(footprint, shapely.MultiPolygon):
        # A prepared point-in-area query shares the ring index across batches.
        # Overlapping components still require independent interior tests.
        if shapely.is_valid(footprint):
            shapely.prepare(footprint)
        else:
            component_index = shapely.STRtree(shapely.get_parts(footprint))
    grid = PolygonGrid(footprint) if footprint is not None and component_index is None else None
    if tiles is None:
        receipts = source.receipts if receipts is None else receipts
        tiles = (receipt["tile"] for receipt in receipts if receipt["kind"] == "vector")
    for tile in tiles:
        lat, lon = tile_geography([[0, 1], [1, 0]], 1, tile)
        # Unwrap the whole tile in the query's longitude frame.
        span = 360 / (1 << tile[0])
        offset = 360 * np.floor((anchor[0] - lon[0] - span / 2 + 180) / 360)
        sw = np.array([lon[0] + offset, lat[0]])
        ne = np.array([sw[0] + span, lat[1]])
        metres = np.array([111319.49 * np.cos(np.deg2rad(lat.mean())), 111132.0])
        lo, hi = np.maximum(sw, lower), np.minimum(ne, upper)
        if np.any(hi <= lo):
            continue
        plan = GroundCoverPlan(
            seed ^ (tile[1] << 24) ^ tile[2], density_m2=density, cell_m=cell_size
        )
        slot = None
        if (
            cache is not None and footprint is None
            and np.array_equal(lo, sw) and np.array_equal(hi, ne)
        ):
            slot = site_slot(cache, tile)
        for first, last in plant_windows(lo, hi, footprint, anchor, source.metres):
            local_lo, local_hi = (np.array([first, last]) - sw) * metres
            for positions, marks in _tile_batches(plan, local_lo, local_hi, slot):
                xy = (sw - anchor + positions / metres) * source.metres
                dx, dy = (xy - centre).T
                keep = dx**2 + dy**2 < radius**2
                if half_extent is not None:
                    keep &= (abs(dx) < half_extent) & (abs(dy) < half_extent)
                if component_index is not None:
                    candidates = np.flatnonzero(keep)
                    matches, _ = component_index.query(
                        shapely.points(xy[candidates]), predicate="within",
                    )
                    keep[:] = False
                    keep[candidates[matches]] = True
                elif grid is not None and len(xy) >= 65536 and np.count_nonzero(keep) >= len(xy) // 2:
                    keep &= grid.test(xy, strict=True)
                elif footprint is not None:
                    shapely.contains_xy(footprint, *xy.T, out=keep, where=keep)
                if len(keep) and keep.all():
                    yield xy, marks
                elif keep.any():
                    yield xy[keep], marks[keep]
