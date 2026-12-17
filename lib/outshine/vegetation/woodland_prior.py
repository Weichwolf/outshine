"""Resolve woodland and openings from mapped and satellite cover."""

from functools import partial

import numpy as np
import shapely
from scipy.ndimage import convolve

from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.terrain.ground_surface import at_grade_width, route_area
from outshine.terrain.land_cover import COVER_LAYERS, cover_material
from outshine.vegetation.plants.picea.abies import TAXON_ID as SPRUCE_TAXON
from outshine.vegetation.plants.pinus.sylvestris import TAXON_ID as PINE_TAXON

ROOT_MARGIN_M = 0.6
TREE_COVER = 10
LOW_COVER_CODES = (20, 30)
OPENING_CORNER_M = 1.5
MAX_EDGE_EXTENSION_M = 60.0
STANDALONE_HALO = 3
STANDALONE_TREE_CELLS = 34
WOODED_WETLAND_SUBCLASSES = frozenset((None, "wetland", "swamp"))


def coherent_cover(mask):
    neighbours = convolve(mask.astype(np.uint8), np.ones((3, 3)), mode="constant")
    return mask & (neighbours >= 6)


def coherent_tree_cover(cover):
    return coherent_cover(cover == TREE_COVER)


def atlas_woodland(atlas, source, reach, *, observed=False, boreal=False):
    """Read coherent satellite tree cells or inventory woodland in the scene frame."""
    if observed and not atlas.woodland_indices:
        return shapely.Polygon()
    field = "observed_vegetation" if observed else "worldcover"
    boreal_regions = [
        int(key) for key, row in atlas.manifest["ecoregions"].items() if int(row[1]) == 6
    ] if boreal else None
    if boreal and not boreal_regions:
        return shapely.Polygon()
    select = atlas.observed_woodland if observed else partial(
        tree_cells, atlas, boreal_regions=boreal_regions
    )
    return atlas_cover_regions(atlas, source, reach, field, select)


def standalone_woodland(atlas, source, reach):
    """Find tree cover strong enough to support a stand without mapped woodland."""
    def dense_tree_cells(latitude, longitude):
        cover, _ = atlas.land_cells(latitude, longitude)
        trees = cover == TREE_COVER
        width = 2 * STANDALONE_HALO + 1
        neighbours = convolve(trees.astype(np.uint8), np.ones((width, width)), mode="constant")
        return coherent_cover(trees) & (neighbours >= STANDALONE_TREE_CELLS)

    return atlas_cover_regions(
        atlas, source, reach, "worldcover", dense_tree_cells, halo=STANDALONE_HALO,
    )


def atlas_cover_regions(atlas, source, reach, field, select, *, halo=1):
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
        for tile in atlas.evidence_windows(bounds, field):
            limits = np.asarray(tile).reshape(2, 2) + [offset, 0]
            start, stop = np.rint(limits * CELLS_PER_DEGREE).astype(int)
            lower, upper = np.maximum(first, start), np.minimum(last, stop)
            rectangles.extend(
                cover_cell_rectangles(
                    source, origin, lower, upper, select, halo=halo,
                )
            )
    return shapely.union_all(rectangles)


def cover_cell_rectangles(source, origin, lower, upper, select, *, halo=1):
    """Merge runs with a sampling halo so tile borders use the same neighbours."""
    x = (np.arange(lower[0] - halo, upper[0] + halo) + 0.5) / CELLS_PER_DEGREE
    y = (np.arange(lower[1] - halo, upper[1] + halo) + 0.5) / CELLS_PER_DEGREE
    latitude = np.clip(y, -90, 90)[:, None]
    longitude = ((x + 180) % 360 - 180)[None, :]
    inner = select(latitude, longitude)[halo:-halo, halo:-halo]
    row, edge = np.nonzero(np.diff(inner, axis=1, prepend=False, append=False))
    x = ((lower[0] + edge) / CELLS_PER_DEGREE - origin[0]) * source.metres[0]
    y0 = ((lower[1] + row[::2]) / CELLS_PER_DEGREE - origin[1]) * source.metres[1]
    y1 = ((lower[1] + row[::2] + 1) / CELLS_PER_DEGREE - origin[1]) * source.metres[1]
    return shapely.box(x[::2], y0, x[1::2], y1)


def tree_cells(atlas, latitude, longitude, *, boreal_regions):
    cover, regions = atlas.land_cells(latitude, longitude)
    trees = coherent_tree_cover(cover)
    if boreal_regions is None:
        return trees
    eligible = trees & np.isin(regions, boreal_regions)
    north, east = np.broadcast_arrays(latitude, longitude)
    trees = np.zeros(cover.shape, dtype=bool)
    if eligible.any():
        trees[eligible] = (
            atlas.native_mask(north[eligible], east[eligible], PINE_TAXON)
            | atlas.native_mask(north[eligible], east[eligible], SPRUCE_TAXON)
        )
    return trees


def mapped_woodland_openings(atlas, source, reach, features, *, protected=()):
    """Retain coherent open cover inside untyped mapped woods."""
    general, typed = [], []
    for layer, geometry, tags in features:
        if layer == "landcover" and tags.get("class") == "wood":
            areas = typed if tags.get("leaf_type") not in (None, "", "unknown") else general
            areas.append(shapely.make_valid(geometry))
    if not general:
        return shapely.Polygon()

    def open_cells(latitude, longitude):
        cover, _ = atlas.land_cells(latitude, longitude)
        return coherent_cover(np.isin(cover, LOW_COVER_CODES))

    openings = atlas_cover_regions(atlas, source, reach, "worldcover", open_cells)
    # Round raster corners without extending the evidence area.
    openings = openings.buffer(-OPENING_CORNER_M, quad_segs=4).buffer(
        OPENING_CORNER_M, quad_segs=4
    ).intersection(openings)
    return openings.intersection(shapely.union_all(general)).difference(
        shapely.union_all([*typed, *protected])
    )


def dated_woodland_openings(atlas, source, reach, utc):
    origin = np.array([source.lon, source.lat])
    delta = reach / source.metres
    extent = shapely.box(*(origin - delta), *(origin + delta))
    footprints = shapely.union_all(list(atlas.woodland_openings(extent, utc)))
    def metric(xy):
        return (xy - origin) * source.metres
    openings = shapely.transform(footprints, metric)
    surveyed = shapely.union_all(list(atlas.surveyed_woodland_openings(extent)))
    if not surveyed.is_empty:
        def open_cells(latitude, longitude):
            cover, _ = atlas.land_cells(latitude, longitude)
            return coherent_cover(np.isin(cover, LOW_COVER_CODES))

        # Confirm old survey polygons against the available satellite cover.
        low = atlas_cover_regions(atlas, source, reach, "worldcover", open_cells)
        openings = openings.union(shapely.transform(surveyed, metric).intersection(low))
    return openings


def unmapped_woodland(
    woodland, features, protected=(), *,
    observed=None, boreal=None, coastal=None, floodplain=None, standalone=None,
):
    """Extend mapped stands and fill gaps supported by independent cover evidence."""
    independent = shapely.union_all([observed, boreal, coastal, floodplain, standalone])
    candidates = woodland if independent.is_empty else woodland.union(independent)
    if candidates.is_empty:
        return candidates
    shapely.prepare(candidates)
    mapped, woods = [], []
    for layer, geometry, tags in features:
        if layer in ("water", "building") and independent.intersects(geometry):
            mapped.append(shapely.make_valid(geometry))
        if (
            layer not in COVER_LAYERS
            or (material := cover_material(layer, tags)) is None
        ):
            continue
        if material == "wood" and candidates.dwithin(geometry, MAX_EDGE_EXTENSION_M):
            woods.append(shapely.make_valid(geometry))
        elif candidates.intersects(geometry):
            reserve = shapely.make_valid(geometry)
            if (
                floodplain is not None
                and material == "wetland"
                and tags.get("subclass") in WOODED_WETLAND_SUBCLASSES
            ):
                # Flooding and woody cover can occupy the same patch of soil.
                reserve = reserve.difference(floodplain)
            mapped.append(reserve)
    if not woods and independent.is_empty:
        return shapely.Polygon()
    existing = shapely.union_all(woods)
    adjoining = woodland.intersection(
        existing.buffer(MAX_EDGE_EXTENSION_M, quad_segs=4)
    )
    reserved = shapely.union_all([*protected, *mapped, existing])
    additions = adjoining if independent.is_empty else adjoining.union(independent)
    return additions.difference(reserved)


def boreal_conifers(atlas, source, footprint, xy, rank):
    use = shapely.intersects_xy(footprint, *xy.T)
    pine, spruce = np.zeros((2, len(xy)), dtype=bool)
    if use.any():
        east, north = (np.array([source.lon, source.lat]) + xy[use] / source.metres).T
        has_pine = atlas.native_mask(north, east, PINE_TAXON)
        has_spruce = atlas.native_mask(north, east, SPRUCE_TAXON)
        pine[use] = has_pine & (~has_spruce | (rank[use] < 0.67))
        spruce[use] = has_spruce & ~pine[use]
    return pine, spruce


def woodland_route_reservations(woodland, features, margin=ROOT_MARGIN_M):
    shapely.prepare(woodland)
    return (
        route_area(geometry, width).buffer(margin, quad_segs=2)
        for layer, geometry, tags in features
        if layer == "transportation"
        and (width := at_grade_width(tags)) is not None
        and woodland.dwithin(geometry, width / 2 + margin)
    )


def woodland_clearance(woodland, features, margin=ROOT_MARGIN_M):
    """Reserve the full at-grade route and a root margin in woodland."""
    return woodland.difference(
        shapely.union_all(list(woodland_route_reservations(woodland, features, margin)))
    )
