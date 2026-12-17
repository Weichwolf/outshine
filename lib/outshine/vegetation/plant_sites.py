"""Sample tile-stable plant sites and root their geometry in the solved ground."""

import numpy as np
import shapely

from outshine.geometry.geodesy import ecef
from outshine.sources.tiles import tile_geography
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.site_cache import load_sites, site_slot, store_sites
from outshine.water.shore_grade import smoothstep


def _uniform_bits(bits):
    bits = (bits ^ (bits >> 16)) * np.uint32(0x7FEB352D)
    bits = (bits ^ (bits >> 15)) * np.uint32(0x846CA68B)
    return (bits ^ (bits >> 16)) / 2**32


def _earth_cell_rank(x, y, z, seed):
    return _uniform_bits(
        x * np.uint32(0x9E3779B9) ^ y * np.uint32(0x85EBCA6B)
        ^ z * np.uint32(0xC2B2AE35) ^ np.uint32(seed & 0xFFFFFFFF)
    )


def earth_pattern(points, seed, spacing):
    """Interpolate a metric field in Earth-centred coordinates."""
    cells = points / spacing
    lower = np.floor(cells).astype(np.int64)
    u, v, w = smoothstep(cells - lower).T
    x, y, z = lower.astype(np.uint32).T
    # Share each XY weight across both heights without expanding N x 8 x 3 arrays.
    values = np.empty((len(points), 2, 2, 2))
    for i, (cx, wx) in enumerate(((x, 1 - u), (x + 1, u))):
        for j, (cy, wy) in enumerate(((y, 1 - v), (y + 1, v))):
            weight = wx * wy
            values[:, i, j, 0] = weight * (1 - w) * _earth_cell_rank(cx, cy, z, seed)
            values[:, i, j, 1] = weight * w * _earth_cell_rank(cx, cy, z + 1, seed)
    return values.reshape(-1, 8).sum(axis=1)


def site_rank(source, xy, seed):
    """Assign a uniform rank to a fixed root in quarter-metre Earth-centred cells."""
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    lon = (lon + 180) % 360 - 180
    cells = np.rint(4 * ecef(lat, lon, 0)).astype(np.int64).astype(np.uint32)
    x, y, z = cells.T
    return _earth_cell_rank(x, y, z, seed)


def patch_density(source, xy, seed, *, scale=1.0):
    longitude_latitude = np.array([source.lon, source.lat]) + xy / source.metres
    longitude = longitude_latitude[:, 0]
    longitude[longitude >= 180] -= 360
    longitude[longitude < -180] += 360
    uv = longitude_latitude * (np.array([11600.0, 20000.0]) / scale)
    cells = np.floor(uv).astype(np.int64)
    weight = uv - cells
    weight = weight**2 * (3 - 2 * weight)
    corners = (cells[:, None, :] + [[0, 0], [1, 0], [0, 1], [1, 1]]).astype(np.uint32)
    x, y = corners[..., 0], corners[..., 1]
    bits = (
        x * np.uint32(0x9E3779B9)
        ^ y * np.uint32(0x85EBCA6B)
        ^ np.uint32(seed & 0xFFFFFFFF)
    )
    a, b, c, d = _uniform_bits(bits).T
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


def bounded_sites(plan, lower, upper):
    sites = plan.sites(lower, upper, max_cells=65536)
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
    yield from bounded_sites(plan, lower, left)
    yield from bounded_sites(plan, right, upper)


def _tile_batches(plan, lower, upper, slot):
    if slot is not None:
        cached = load_sites(slot, plan, lower, upper)
        if cached is not None:
            yield cached
            return
    count = 0
    for count, sites in enumerate(bounded_sites(plan, lower, upper), 1):
        yield sites["xy"], sites["marks"]
    if slot is not None and count == 1:
        store_sites(slot, plan, lower, upper, sites)


def tile_sites(
    source, centre, radius, seed, *, density, cell_size, receipts=None, footprint=None,
    tiles=None, cache=None,
):
    """Draw stable sites from vector coverage or an explicit geographic tile set."""
    anchor = np.array([source.lon, source.lat])
    lower = anchor + (centre - radius) / source.metres
    upper = anchor + (centre + radius) / source.metres
    component_index = (
        shapely.STRtree(shapely.get_parts(footprint))
        if footprint is not None and footprint.geom_type == "MultiPolygon" else None
    )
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
                keep = np.sum((xy - centre) ** 2, axis=1) < radius**2
                if component_index is not None:
                    candidates = np.flatnonzero(keep)
                    matches, _ = component_index.query(
                        shapely.points(xy[candidates]), predicate="within",
                    )
                    keep[:] = False
                    keep[candidates[matches]] = True
                elif footprint is not None:
                    keep &= shapely.contains_xy(footprint, *xy.T)
                if keep.any():
                    yield xy[keep], marks[keep]
