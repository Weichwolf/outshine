"""Conservative woodland support from contiguous ESA WorldCover tree cells."""

import numpy as np
import shapely
from scipy.ndimage import convolve

from outshine.terrain.ground_surface import at_grade_width, route_area
from outshine.terrain.land_cover import COVER_LAYERS, cover_material
from outshine.vegetation.atlas import CELLS_PER_DEGREE

TREE_COVER = 10
MAX_EDGE_EXTENSION_M = 60.0


def atlas_woodland(atlas, source, reach):
    """Fill only windows with recorded WorldCover, including across the dateline."""
    origin = np.array([source.lon, source.lat])
    radius = np.minimum(reach / source.metres, [180, 180])
    west, south = origin - radius
    east, north = origin + radius
    first = np.floor((origin - radius) * CELLS_PER_DEGREE).astype(int)
    last = np.ceil((origin + radius) * CELLS_PER_DEGREE).astype(int)
    rectangles = []
    for offset in (0, -360, 360):
        bounds = west - offset, south, east - offset, north
        if bounds[0] >= 180 or bounds[2] <= -180:
            continue
        for tile in atlas.evidence_windows(bounds, "worldcover"):
            limits = np.asarray(tile).reshape(2, 2) + [offset, 0]
            start, stop = np.rint(limits * CELLS_PER_DEGREE).astype(int)
            lower, upper = np.maximum(first, start), np.minimum(last, stop)
            rectangles.extend(tree_cell_rectangles(atlas, source, origin, lower, upper))
    return shapely.union_all(rectangles)


def tree_cell_rectangles(atlas, source, origin, lower, upper):
    """Merge runs with a sampling halo so tile borders use the same neighbours."""
    x = (np.arange(lower[0] - 1, upper[0] + 1) + 0.5) / CELLS_PER_DEGREE
    y = (np.arange(lower[1] - 1, upper[1] + 1) + 0.5) / CELLS_PER_DEGREE
    cover, _ = atlas.land_cells(
        np.clip(y, -90, 90)[:, None], ((x + 180) % 360 - 180)[None, :]
    )
    trees = cover == TREE_COVER
    neighbours = convolve(trees.astype(np.uint8), np.ones((3, 3)), mode="constant")
    coherent = (trees & (neighbours >= 6))[1:-1, 1:-1]
    row, edge = np.nonzero(np.diff(coherent, axis=1, prepend=False, append=False))
    x = ((lower[0] + edge) / CELLS_PER_DEGREE - origin[0]) * source.metres[0]
    y0 = ((lower[1] + row[::2]) / CELLS_PER_DEGREE - origin[1]) * source.metres[1]
    y1 = ((lower[1] + row[::2] + 1) / CELLS_PER_DEGREE - origin[1]) * source.metres[1]
    return shapely.box(x[::2], y0, x[1::2], y1)


def unmapped_woodland(woodland, features, protected=()):
    """Extend mapped stands locally while keeping other surface evidence intact."""
    if woodland.is_empty:
        return woodland
    shapely.prepare(woodland)
    mapped, woods = [], []
    for layer, geometry, tags in features:
        if (
            layer not in COVER_LAYERS
            or (material := cover_material(layer, tags)) is None
        ):
            continue
        if material == "wood" and woodland.dwithin(geometry, MAX_EDGE_EXTENSION_M):
            woods.append(shapely.make_valid(geometry))
        elif woodland.intersects(geometry):
            mapped.append(shapely.make_valid(geometry))
    if not woods:
        return shapely.Polygon()
    existing = shapely.union_all(woods)
    adjoining = woodland.intersection(
        existing.buffer(MAX_EDGE_EXTENSION_M, quad_segs=4)
    )
    reserved = shapely.union_all([*protected, *mapped, existing])
    return adjoining.difference(reserved)


def woodland_clearance(woodland, features):
    """Reserve the full carriageway and a root margin in new woodland."""
    shapely.prepare(woodland)
    routes = [
        route_area(geometry, width).buffer(0.6, quad_segs=2)
        for layer, geometry, tags in features
        if layer == "transportation"
        and (width := at_grade_width(tags)) is not None
        and woodland.dwithin(geometry, width / 2 + 0.6)
    ]
    return woodland.difference(shapely.union_all(routes))
