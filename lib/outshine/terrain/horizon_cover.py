"""Bake filtered vegetation and terrain into shared geodetic cover maps."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import cached_property

import numpy as np
import pyproj
import shapely
from PIL import Image
from pyproj import Proj
from shapely.geometry.base import BaseGeometry

from outshine.colour import V_LUMA
from outshine.geometry.geodesy import axes, ecef, orthographic_ecef
from outshine.geometry.mesh_buffers import ordered_rows
from outshine.materials.canopy_material import WOODLAND_LUMA_SCALE
from outshine.materials.far_vegetation import (
    BARE_BRANCH_AREA_RATIO,
    FAR_LAYER_COVER,
    SPARSE_COVER_LIMIT,
    SPARSE_VEGETATION,
    filtered_litter_optics,
    filtered_vegetation_surface,
    needle_fraction,
    unresolved_canopy_cover,
    vegetation_fractions,
    woodland_floor_channels,
    woodland_optics,
)
from outshine.materials.palette import SURFACES
from outshine.sources.tiles import acquire, covering_tiles, decode_vector
from outshine.sources.vector_geometry import tile_rect
from outshine.terrain.cover_cache import (
    cached_cover,
    cover_key,
    regional_projection,
    update_projection,
)
from outshine.terrain.horizon import HORIZON_RANGE_M, view_sector
from outshine.terrain.land_cover import (
    COVER_LAYERS,
    COVER_ORDER,
    GENERIC_OPEN_COVER,
    cover_material,
    paint_cover,
)
from outshine.terrain.native_tracks import NATIVE_ROAD
from outshine.terrain.natural_substrate import SUBSTRATE_MINERALS
from outshine.vegetation.canopy_footprint import (
    CROWN_FOOTPRINT_RADIUS_M,
    CrownEnvelope,
    CrownFloor,
    CrownPlan,
    omitted_crown_roots,
)
from outshine.vegetation.canopy_light import STAND_LIGHT_BLEND_M
from outshine.vegetation.default_cover import ground_geometry_share
from outshine.vegetation.forest_inventory import (
    DLR_FORMS,
    SCANFI_RECIPES,
    STRUCTURE_HEIGHTS_M,
)
from outshine.vegetation.landscape_cover import (
    OPEN_GROUND_REGIONAL_BLEND_M,
    LandscapeCover,
    open_ground_optics,
    open_ground_optics_recipe,
    smooth_ramp,
)
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.plants.abies import kawakamii
from outshine.vegetation.regional_canopy import (
    CROWN_HEIGHT_M,
    WOODLAND_WIDTH_M,
    ordinary_crown_area,
    ordinary_crown_depth,
    ordinary_crown_height,
    ordinary_crown_normal_lengths,
    ordinary_crown_projection,
    unresolved_woodland_share,
    woodland_crown_reach,
    woodland_visibility,
)
from outshine.vegetation.woodland_habitat import (
    WOODLAND_CLOSED_SCORE,
    WOODLAND_THRESHOLD,
    woodland_establishment,
    woodland_stocking_ecef,
)
from outshine.vegetation.woodland_sites import WOODLAND_SCALE_SAMPLES

horizon_kernel = ContextVar("horizon_projection", default=None)
projection_kernel = ContextVar("woodland_projection", default=None)
woodland_pixels_kernel = ContextVar("woodland_pixels_kernel", default=None)

COVER_TILE_ZOOM = 10
COVER_SIZE = 2048
REGIONAL_MATERIALS = frozenset(("regional wood", "ground", "grass", "meadow", "scrub", "wetland"))
REGIONAL_TEXEL_M = 12.0
REGIONAL_MIP_SPAN = 64
REGIONAL_SWARD_TEXEL_M = 2 * REGIONAL_TEXEL_M
SUBPIXEL_BATCH = 4_096
WOODLAND_STANDS = {
    f"wood with {species}": species
    for species in (*DLR_FORMS.values(), kawakamii.SPECIES, *SCANFI_RECIPES)
}
WOODLAND_STANDS.update({
    "wood with evergreen conifer": "evergreen conifer",
    "wood with broadleaf": "broadleaf",
})
COVER_MATERIALS = {
    "distant terrain": SURFACES["distant terrain"],
    **{
        name: SURFACES["regional wood" if name == "wood" else name]
        for name in COVER_ORDER
    },
    "water": SURFACES["distant terrain"],
    "woodland opening": SURFACES["distant terrain"],
    SPARSE_VEGETATION: SURFACES["ground"],
    "mangrove": SURFACES["wetland"],
    "moss and lichen": SURFACES["ground"],
    **dict.fromkeys(WOODLAND_STANDS, SURFACES["regional wood"]),
}
COVER_CODES = {name: i for i, name in enumerate(COVER_MATERIALS)}
MAPPED_COVER_CODES = frozenset(COVER_CODES[name] for name in COVER_ORDER)
SPARSE_CODE = COVER_CODES[SPARSE_VEGETATION]
OPEN_GROUND_CODES = frozenset(
    COVER_CODES[name]
    for name in (*GENERIC_OPEN_COVER, "woodland opening", SPARSE_VEGETATION)
)
SPARSE_CANOPY_EXCLUSIONS = tuple(COVER_CODES[name] for name in ("water", "settlement", "sand", "ice"))
VEGETATION_CODES = tuple(COVER_CODES[name] for name in (*FAR_LAYER_COVER, *WOODLAND_STANDS))
CANOPY_CODES = {
    COVER_CODES["wood"]: None,
    COVER_CODES["mangrove"]: None,
    **{COVER_CODES[name]: species for name, species in WOODLAND_STANDS.items()},
}
WORLDCOVER_CODES = np.zeros(256, dtype=np.uint8)
BACKGROUND_FOREST_CODES = np.array(
    (0, COVER_CODES["wood with evergreen conifer"], COVER_CODES["wood with broadleaf"]),
    dtype=np.uint8,
)
for code, name in {
    10: "wood", 20: "scrub", 30: "grass", 40: "green crop", 50: "settlement",
    60: SPARSE_VEGETATION, 70: "ice", 80: "water", 90: "wetland",
    95: "mangrove", 100: "moss and lichen",
}.items():
    WORLDCOVER_CODES[code] = COVER_CODES[name]


@dataclass(frozen=True, slots=True)
class RegionalWindow:
    """Maximum absolute receiver coordinate and coarsest sampled mip span."""

    radius_m: float
    mip_span: int

    @property
    def lighting_radius_m(self):
        # Crown light texels are half the regional pitch. The same physical
        # footprint reaches twice as many of them at the top sampled mip.
        return self.radius_m + 4 * self.mip_span * REGIONAL_TEXEL_M


@dataclass(frozen=True)
class HorizonCover:
    pixels: np.ndarray | None
    transform: tuple[float, float, float, float]
    receipts: tuple[dict, ...] = ()
    regional: LandscapeCover | None = None
    woodland_profile: np.ndarray | None = None
    crown_side_ratio: float = 1.0
    crown_envelope: CrownEnvelope | None = None
    reserved_size: int | None = None


@dataclass(frozen=True)
class WoodlandSupport:
    footprint: BaseGeometry
    reach_m: float
    coverage: BaseGeometry | None = None
    stand: tuple[np.ndarray, np.ndarray] | None = None


def cover_source_specs(source, place, snapshot, focal):
    sector = view_sector(place, focal, HORIZON_RANGE_M)
    for tile in covering_tiles(
        source.lat, source.lon, HORIZON_RANGE_M, COVER_TILE_ZOOM
    ):
        nw, se = tile_rect(source, tile)
        if sector.intersects(shapely.box(nw[0], se[1], se[0], nw[1])):
            path = "/".join(map(str, tile))
            url = f"https://tiles.openfreemap.org/planet/{snapshot}/{path}.pbf"
            yield "vector", tile, url


def tile_cover(source, receipt, project):
    layers = (
        (*COVER_LAYERS, "water") if getattr(source, "development_land_cover", True) else ("water",)
    )
    data = decode_vector(receipt, layers=layers)
    nw, se = tile_rect(source, receipt["tile"])
    bounds = shapely.box(nw[0], se[1], se[0], nw[1])
    for layer in layers:
        if layer not in data:
            continue
        codes, geometries = [], []
        decoded = source.metric_features(receipt, (layer,), data)
        for (_, geometry, tags), feature in zip(
            decoded, data[layer]["features"], strict=True
        ):
            material = "water" if layer == "water" else cover_material(layer, tags, feature.get("id"))
            if material is not None:
                codes.append(COVER_CODES[material])
                geometries.append(geometry)
        if geometries:
            clipped = shapely.intersection(shapely.make_valid(geometries), bounds)
            projected = shapely.make_valid(shapely.transform(clipped, project))
            yield from zip(codes, projected, strict=True)


def estimated_crown_omission(xy, scale, view, focal):
    return 1 - woodland_visibility(
        WOODLAND_WIDTH_M * scale, view.distance(xy), focal,
        coverage_distance=np.linalg.norm(xy, axis=1),
    )


def crown_floor(xy, scale, area, view, focal, latitude, leaf_area, *, omitted=None):
    if omitted is None:
        omitted = estimated_crown_omission(xy, scale, view, focal)
    needles = needle_fraction(latitude, None)
    season = needles + (1 - needles) * (leaf_area + (1 - leaf_area) * BARE_BRANCH_AREA_RATIO)
    unresolved = area * omitted * season
    grade = np.zeros_like(xy)
    active = unresolved > 0
    if active.any():
        height = view.habitat_height or view.ground_height
        probe = CROWN_HEIGHT_M
        east, north = np.eye(2) * probe
        points = xy[active]
        right, left, up, down = height(np.concatenate(
            (points + east, points - east, points + north, points - north),
        )).reshape(4, -1)
        slopes = np.column_stack((right - left, up - down)) / (2 * probe)
        grade[active] = np.where(np.isfinite(slopes), slopes, 0.0)
    return CrownFloor(unresolved, grade)


def cover_receipts(source, place, snapshot, focal, cache, pins):
    """Resolve the source manifest independently of the requested texture layers."""
    specs = list(cover_source_specs(source, place, snapshot, focal))
    if pins is not None:
        for _, _, url in specs:
            if url not in pins:
                raise ValueError(f"Unpinned horizon land cover source: {url}")
    with ThreadPoolExecutor(max_workers=6) as workers:
        receipts = list(workers.map(lambda row: acquire(row, cache, fetch=True), specs))
    for receipt in receipts:
        if pins is not None and pins[receipt["url"]] != receipt["sha256"]:
            raise ValueError(f"Changed horizon land cover source: {receipt['url']}")
    return tuple(receipts)


def distant_cover(
    source,
    place,
    focal,
    receipts,
    *,
    include_horizon=True, regional_window=None,
    sand_material=None,
    sand_footprint=None,
    sand_vegetation=None,
    mineral_footprints=(),
    woodland_stands=(),
    woodland_openings=None,
    forest_structure=None,
    atlas=None,
    vegetation_prior=None,
    straw=None,
    seed=0,
    deciduous_leaf_area=1.0,
    open_ground=None,
    ground_material="ground",
    woodland_habitat=None,
    woodland_support=None,
    crown_view=None,
    sparse_woodland=None,
    crown_sites=None,
    local_crown_radius=0.0,
):
    anchor = ecef(source.lat, source.lon, source.datum)
    horizontal = axes(source.lat, source.lon)[:2].T

    def project_points(points):
        lon, lat = (points / source.metres + [source.lon, source.lat]).T
        lon = np.where(lon > 180, lon - 360, np.where(lon < -180, lon + 360, lon))
        return (ecef(lat, lon, source.datum) - anchor) @ horizontal

    def project(xy):
        # Ring closure needs bit-identical coordinates even across vectorized tails.
        first, inverse = ordered_rows(xy)
        return project_points(xy[first])[inverse]

    footprints = []
    for receipt in receipts:
        footprints.extend(tile_cover(source, receipt, project))
    if sand_footprint is not None:
        sand_footprint = shapely.make_valid(shapely.transform(sand_footprint, project))
    if sand_vegetation is not None:
        vegetation = shapely.make_valid(shapely.transform(sand_vegetation, project))
        footprints = [
            (code, geometry.difference(vegetation) if code == COVER_CODES["sand"] else geometry)
            for code, geometry in footprints
        ]
    mineral_footprints = tuple(
        (name, shapely.make_valid(shapely.transform(footprint, project)))
        for name, footprint in mineral_footprints
    )
    woodland_stands = tuple(
        (species, shapely.make_valid(shapely.transform(footprint, project)))
        for species, footprint in woodland_stands
    )
    if woodland_openings is not None:
        woodland_openings = shapely.make_valid(shapely.transform(woodland_openings, project))
    rooted_cover = omitted_fraction = crown_envelope = None
    if woodland_support is not None:
        footprint = shapely.make_valid(shapely.transform(woodland_support.footprint, project))
        if woodland_support.stand is not None and woodland_support.coverage is not None:
            xy, marks = woodland_support.stand
            coverage = shapely.make_valid(shapely.transform(woodland_support.coverage, project))
            if not coverage.is_empty:
                # Individual roots have no ring closure or shared edge constraints.
                roots, scale = project_points(xy), marks[:, 2]
                area = ordinary_crown_area() * scale**2
                plan = CrownPlan(roots, area)
                rooted_cover = plan.cover(coverage)
                if crown_sites is not None and forest_structure is None and crown_view is not None:
                    omitted_fraction = omitted_crown_roots(xy, crown_sites).astype(np.float32)
                    # Detailed trees inside the local window use a separate geometry path.
                    local = np.max(np.abs(xy), axis=1) < local_crown_radius
                    omitted_fraction[local] = estimated_crown_omission(
                        xy[local], scale[local], crown_view, focal,
                    )
                lit_area = coverage.intersection(
                    view_sector(place, focal, regional_reach(focal)).buffer(STAND_LIGHT_BLEND_M),
                )
                if len(roots) and lit_area.area > 0:
                    floor = None
                    if crown_view is not None and forest_structure is None:
                        floor = crown_floor(
                            xy, scale, area, crown_view, focal, source.lat, deciduous_leaf_area,
                            omitted=omitted_fraction,
                        )
                    crown_envelope = plan.envelope(ordinary_crown_height() * scale, lit_area, floor=floor)
        woodland_support = replace(woodland_support, footprint=footprint)
    cover = rasterize_cover(
        footprints,
        view_sector(place, focal, HORIZON_RANGE_M).bounds,
        include_horizon=include_horizon, regional_window=regional_window,
        sand_material=sand_material,
        sand_footprint=sand_footprint,
        mineral_footprints=mineral_footprints,
        woodland_stands=woodland_stands,
        woodland_openings=woodland_openings,
        forest_structure=forest_structure,
        source=source, atlas=atlas, vegetation_prior=vegetation_prior, straw=straw, seed=seed,
        focal=focal, regional_texel_m=REGIONAL_TEXEL_M,
        deciduous_leaf_area=deciduous_leaf_area, open_ground=open_ground,
        ground_material=ground_material,
        woodland_habitat=woodland_habitat,
        woodland_support=woodland_support,
        crown_view=crown_view,
        rooted_cover=rooted_cover,
        omitted_fraction=omitted_fraction,
        sparse_woodland=sparse_woodland,
    )
    return replace(cover, receipts=tuple(receipts), crown_envelope=crown_envelope)


def atlas_indices(mask, strip=96):
    for first in range(0, len(mask), strip):
        rows, cols = np.nonzero(mask[first:first + strip])
        if len(rows):
            yield rows + first, cols


def atlas_cells(mask, source, lower, upper):
    pitch = (upper - lower) / np.array(mask.shape[::-1])
    inverse = Proj(proj="ortho", lon_0=source.lon, lat_0=source.lat, ellps="WGS84")
    for rows, cols in atlas_indices(mask):
        xy = lower + (np.column_stack((cols, rows)) + 0.5) * pitch
        lon, lat = inverse(*xy.T, inverse=True)
        yield rows, cols, lat, lon


def fill_generated_woodland(codes, source, habitat, lower, upper, spacing, support=None, *, seed=0):
    """Sample the rooted woodland footprint where available, then the coarser habitat."""
    grid = np.maximum(2, np.ceil((upper - lower) / spacing).astype(int))
    step = (upper - lower) / grid
    x, y = (start + (np.arange(n) + 0.5) * d for start, n, d in zip(lower, grid, step, strict=True))
    inverse = Proj(proj="ortho", lon_0=source.lon, lat_0=source.lat, ellps="WGS84")
    lon, lat = inverse(*np.meshgrid(x, y), inverse=True)
    woodland = habitat.sample(lat, lon)
    if getattr(source, "cover_cache", None) is None:
        return _woodland_pixels(codes, source, woodland, lower, upper, spacing, support, seed)

    recipe = (
        "woodland-v1" if woodland_pixels_kernel.get() is None else "woodland-compute-v1",
        spacing, seed, WOODLAND_THRESHOLD, WOODLAND_CLOSED_SCORE,
        COVER_CODES["wood with evergreen conifer"], COVER_CODES["wood with broadleaf"],
        support.reach_m if support is not None else None,
    )
    inputs = [lower, upper, codes, woodland.score, woodland.conifer_share]
    if support is not None:
        inputs.append(np.frombuffer(support.footprint.wkb, dtype=np.uint8))

    def build():
        stocking = _woodland_pixels(codes, source, woodland, lower, upper, spacing, support, seed)
        return np.stack((codes, stocking))

    labels, stocking = cached_cover(source, recipe, inputs, (2, *codes.shape), np.uint8, build)
    codes[:] = labels
    return stocking


def _habitat_axis(length, nodes):
    """Linear samples at quarter-texel centres with nearest edge extension."""
    coordinate = (np.arange(length) + 0.5) * nodes / length - 0.5
    first = np.floor(coordinate).astype(int)
    weight = 1 - (coordinate - first)
    return first.clip(0, nodes - 1), (first + 1).clip(0, nodes - 1), weight, 1 - weight


def _habitat_strip(field, horizontal, vertical, batch):
    # Weight each habitat row before expanding it across the image. Accumulate
    # the four corners in the same order as linear map_coordinates.
    left, right, west, east = horizontal
    low, high, south, north = vertical
    row = field[low[batch]] * south[batch, None]
    values = row.take(left, axis=1) * west
    values += row.take(right, axis=1) * east
    row = field[high[batch]] * north[batch, None]
    values += row.take(left, axis=1) * west
    values += row.take(right, axis=1) * east
    return values.astype(field.dtype, copy=False)


def _support_columns(footprint, east, north, strip):
    """Mark vertical sample runs that might cross a fitted boundary."""
    if footprint.geom_type not in ("Polygon", "MultiPolygon"):
        return None
    xy, ring = shapely.get_coordinates(shapely.get_parts(footprint.boundary), return_index=True)
    # Include both endpoints, since a sample on the boundary also counts.
    edges = ring[:-1] == ring[1:]
    a, b = xy[:-1][edges], xy[1:][edges]
    low, high = np.minimum(a, b), np.maximum(a, b)
    left = np.searchsorted(east, low[:, 0])
    right = np.searchsorted(east, high[:, 0], side="right")
    bottom = np.searchsorted(north, low[:, 1]) // strip
    top = np.searchsorted(north, high[:, 1], side="right") // strip + 1
    delta = np.zeros((len(north) // strip + 2, len(east) + 1), dtype=np.int32)
    for rows, cols, sign in ((bottom, left, 1), (bottom, right, -1), (top, left, -1), (top, right, 1)):
        np.add.at(delta, (rows, cols), sign)
    return delta.cumsum(axis=0).cumsum(axis=1)[:, :-1] > 0


def _woodland_pixels(codes, source, woodland, lower, upper, spacing, support, seed):
    grid = woodland.score.shape[::-1]
    height, width = codes.shape
    stocking = np.zeros(codes.shape, dtype=np.uint8)
    subpixel_rank = np.array(((0.125, 0.625), (0.875, 0.375)))
    pixel_step = (upper - lower) / (width, height)
    x = np.arange(width) + 0.5
    y = np.arange(height) + 0.5
    east = lower[0] + x * pixel_step[0]
    north = lower[1] + y * pixel_step[1]
    horizontal = _habitat_axis(width, grid[0])
    vertical = _habitat_axis(height, grid[1])
    kernel = woodland_pixels_kernel.get()
    pixels = None if kernel is None else kernel(
        source, woodland, horizontal, vertical, east, north, seed,
    )
    species = np.array([COVER_CODES["wood with broadleaf"], COVER_CODES["wood with evergreen conifer"]], dtype=np.uint8)
    strip = 16
    species_rank = np.tile(subpixel_rank[:, np.arange(width) % 2], (strip // 2, 1))
    if support is not None:
        shapely.prepare(support.footprint)
        crossings = _support_columns(support.footprint, east, north, strip)
        # The support transition ranks quarters by column then row, while
        # the species mix below uses row then column.
        edge_rank = np.tile(subpixel_rank[np.arange(width) % 2].T, (strip // 2, 1)) * spacing
    for first in range(0, height, strip):
        batch = slice(first, first + strip)
        labels = codes[batch]
        missing = labels == 0
        if not missing.any():
            continue
        if pixels is None:
            score = _habitat_strip(woodland.score, horizontal, vertical, batch)
            selected = score >= WOODLAND_THRESHOLD
        else:
            selected = (pixels[batch, :, 0] & 1) != 0
        if support is not None and np.any(np.abs(north[batch]) < support.reach_m):
            boundary = support.reach_m - np.maximum(np.abs(east), np.abs(north[batch, None]))
            resolved = missing & (boundary > edge_rank[:len(labels)])
            if resolved.any():
                if crossings is not None:
                    # One hit classifies the whole column unless a boundary
                    # can pass between its first and last sample.
                    check = crossings[first // strip]
                    same = resolved.any(axis=0) & ~check
                    inside = shapely.intersects_xy(support.footprint, east[same], north[first])
                    selected[:, same] = np.where(resolved[:, same], inside, selected[:, same])
                    resolved &= check
                r, c = np.nonzero(resolved)
                selected[r, c] = shapely.intersects_xy(support.footprint, east[c], north[first + r])
        selected &= missing
        if pixels is not None:
            # The packed bytes carry the habitat decision, species and stocking.
            np.copyto(labels, species[pixels[batch, :, 0] >> 1], where=selected)
            np.copyto(stocking[batch], pixels[batch, :, 1], where=selected)
            continue
        count = np.count_nonzero(selected)
        if not count:
            continue
        share = _habitat_strip(woodland.conifer_share, horizontal, vertical, batch)
        ranks = species_rank[:len(labels)]
        needle_share = share[selected]
        labels[selected] = np.where(needle_share > ranks[selected], species[1], species[0])
        # Dense strips share projected axes. Gather only wooded points for the
        # stocking pattern, and avoid projecting whole strips for sparse stands.
        if count >= 0.9 * selected.size:
            earth = orthographic_ecef(source.lat, source.lon, east, north[batch, None])
            earth = earth.reshape(-1, 3).take(np.flatnonzero(selected), axis=0)
        else:
            rows, cols = np.nonzero(selected)
            earth = orthographic_ecef(source.lat, source.lon, east[cols], north[first + rows])
        density = woodland_establishment(score[selected]) * woodland_stocking_ecef(earth, seed, needle_share)
        stocking[batch][selected] = np.rint(255 * density)
    return stocking


def fill_atlas_cover(values, source, atlas, lower, upper, *, subpixels=False):
    """Fill unmapped subpixels from the atlas without overwriting vector evidence."""
    if subpixels:
        missing = values == 0
        samples = values
    else:
        height, width = values.shape
        coarse = values.reshape(height // 2, 2, width // 2, 2)
        missing = (coarse == 0).any(axis=(1, 3))
        samples = np.zeros(missing.shape, dtype=np.uint8)
    background = bool(getattr(atlas, "background_cover", ()))
    for rows, cols, lat, lon in atlas_cells(missing, source, lower, upper):
        codes, _ = atlas.land_cells(lat, lon)
        if background and (unknown := codes == 0).any():
            codes[unknown], _ = atlas.background_cells(lat[unknown], lon[unknown])
        samples[rows, cols] = WORLDCOVER_CODES[codes]
    if not subpixels:
        np.copyto(coarse, samples[:, None, :, None], where=coarse == 0)


def classify_background_woodland(values, source, atlas, lower, upper, *, subpixels):
    wood = COVER_CODES["wood"]
    height, width = values.shape
    step = 1 if subpixels else 2
    grid = values.reshape(height // step, step, width // step, step)
    generic = grid == wood
    species = np.zeros((height // step, width // step), dtype=np.uint8)
    for rows, cols, lat, lon in atlas_cells(generic.any(axis=(1, 3)), source, lower, upper):
        cover, groups = atlas.background_cells(lat, lon)
        species[rows, cols] = BACKGROUND_FOREST_CODES[np.where(cover == 10, groups, 0)]
    typed = species[:, None, :, None]
    np.copyto(grid, typed, where=generic & (typed > 0))


def regional_reach(focal):
    return np.clip(12 * focal, 6000, 15000) + 3500


@dataclass(frozen=True)
class TerrainField:
    nodes: np.ndarray
    shape: tuple[int, int]
    sampled_litter: bool = False

    def filtered(self):
        return np.stack(self.filtered_planes(), axis=-1)

    def filtered_planes(self):
        """Integrate premultiplied responses over shared geographic cells."""
        nodes = self.nodes
        cells = nodes[:-1, :-1] + nodes[1:, :-1]
        cells += nodes[:-1, 1:]
        cells += nodes[1:, 1:]
        cells *= 0.25
        if cells.shape[:2] == self.shape:
            return np.moveaxis(cells, -1, 0)
        height, width = self.shape
        return [
            np.asarray(Image.fromarray(channel).resize((width, height), Image.Resampling.BILINEAR))
            for channel in np.moveaxis(cells, 2, 0)
        ]

    @cached_property
    def _axes(self):
        """Share quarter-texel addresses and weights across every species and batch."""
        def axis(size, nodes):
            position = (np.arange(size * 2) + 0.5) * 0.5 * ((nodes - 1) / size)
            base = position.astype(int)
            return base, (position - base).astype(np.float32)

        return axis(self.shape[0], self.nodes.shape[0]), axis(self.shape[1], self.nodes.shape[1])

    def required_nodes(self, occupied):
        """Find the bilinear corners used by any quarter of an occupied texel."""
        cells = occupied
        for axis, (base, _) in enumerate(self._axes):
            # The grid never exceeds the texel count. Each quarter therefore
            # visits every cell in order, with possibly different run lengths.
            if self.nodes.shape[axis] == self.shape[axis] + 1:
                continue
            runs = []
            for offset in (0, 1):
                starts = np.flatnonzero(np.diff(base[offset::2], prepend=-1))
                runs.append(np.logical_or.reduceat(cells, starts, axis=axis))
            cells = runs[0] | runs[1]
        nodes = np.zeros(self.nodes.shape[:2], dtype=bool)
        nodes[:-1, :-1] = cells
        nodes[:-1, 1:] |= cells
        nodes[1:] |= nodes[:-1]
        return nodes

    def changed_cells(self, previous):
        """Find texels whose quarter samples can see a changed bilinear corner."""
        changed = self.nodes[..., 0] != previous[..., 0]
        pairs = changed[:, :-1] | changed[:, 1:]
        cells = pairs[:-1] | pairs[1:]
        for axis, (base, _) in enumerate(self._axes):
            cells = cells.take(base[::2], axis=axis) | cells.take(base[1::2], axis=axis)
        return cells

    def at_subpixels(self, rows, cols):
        """Interpolate at the same four cell centres used by the cover labels."""
        (row, dy), (col, dx) = self._axes
        y = row.reshape(-1, 2)[rows, :, None]
        x = col.reshape(-1, 2)[cols, None, :]
        return self._interpolate(
            y * self.nodes.shape[1] + x,
            dx.reshape(-1, 2)[cols, None, :, None],
            dy.reshape(-1, 2)[rows, :, None, None],
        )

    def scalar_sampler(self, occupied):
        """Share a dense view-path raster across species, or gather sparse cells on demand."""
        height, width = self.shape
        if occupied * 4 < height * width:
            return lambda rows, cols: self.at_subpixels(rows, cols)[..., 0]

        (row, dy), (col, dx) = self._axes
        nodes = self.nodes[..., 0]
        horizontal = (1 - dx) * nodes.take(col, axis=1)
        horizontal += dx * nodes.take(col + 1, axis=1)
        paths = np.empty((2 * height, 2 * width), dtype=horizontal.dtype)
        for first in range(0, len(row), 128):
            batch = slice(first, first + 128)
            weight = dy[batch, None]
            paths[batch] = (1 - weight) * horizontal[row[batch]]
            paths[batch] += weight * horizontal[row[batch] + 1]
        cells = paths.reshape(height, 2, width, 2)
        return lambda rows, cols: cells[rows, :, cols, :]

    def woodland_sampler(self, occupied):
        """Share horizontal interpolation when several quarters use each row."""
        width = self.shape[1]
        nodes = self.nodes
        if occupied < 2 * width * len(nodes):
            return self.selected_subpixels
        (row, dy), (col, dx) = self._axes
        stride = 2 * width
        strips = np.empty((len(nodes), stride, nodes.shape[-1]), dtype=np.result_type(nodes, dx))
        for first in range(0, len(nodes), 16):
            batch = slice(first, first + 16)
            strips[batch] = (1 - dx[:, None]) * nodes[batch].take(col, axis=1)
            strips[batch] += dx[:, None] * nodes[batch].take(col + 1, axis=1)
        samples = strips.reshape(-1, nodes.shape[-1])

        def read(rows, cols, selected):
            y, x = _quarter_coordinates(rows, cols, selected)
            address = row[y] * stride + x
            weight = dy[y, None]
            values = (1 - weight) * samples.take(address, axis=0)
            values += weight * samples.take(address + stride, axis=0)
            return values

        return read

    def selected_subpixels(self, rows, cols, selected):
        """Interpolate only the quarters that contribute to this material."""
        (row, dy), (col, dx) = self._axes
        y, x = _quarter_coordinates(rows, cols, selected)
        return self._interpolate(row[y] * self.nodes.shape[1] + col[x], dx[x, None], dy[y, None])

    def _interpolate(self, start, dx, dy):
        # Reuse linear addresses across all material channels.
        stride = self.nodes.shape[1]
        nodes = self.nodes.reshape(-1, self.nodes.shape[-1])

        def horizontal(indices):
            values = (1 - dx) * nodes.take(indices, axis=0)
            values += dx * nodes.take(indices + 1, axis=0)
            return values

        values = horizontal(start)
        values *= 1 - dy
        values += dy * horizontal(start + stride)
        return values


def _quarter_coordinates(rows, cols, selected):
    pixel, quarter = selected >> 2, selected & 3
    return 2 * rows[pixel] + (quarter >> 1), 2 * cols[pixel] + (quarter & 1)


def _terrain_grid(lower, upper, shape, texel_m, channels, occupied):
    height, width = shape
    grid = np.clip(np.ceil((upper - lower) / texel_m).astype(int), 1, (width, height))
    step = (upper - lower) / grid
    sampled = np.zeros((grid[1] + 1, grid[0] + 1, channels), dtype=np.float32)
    field = TerrainField(sampled, shape)
    enabled = np.ones(sampled.shape[:2], dtype=bool) if occupied is None else field.required_nodes(occupied)
    return field, enabled, (lower - 0.5 * step, upper + 0.5 * step)


def terrain_field(source, sample, lower, upper, shape, texel_m, channels, *, occupied=None, recipe=None):
    field, enabled, bounds = _terrain_grid(lower, upper, shape, texel_m, channels, occupied)

    def build():
        for rows, cols, lat, lon in atlas_cells(enabled, source, *bounds):
            field.nodes[rows, cols] = sample(source.metric(lon, lat))
        return field.nodes

    if recipe is None:
        build()
        return field
    key = (recipe, pyproj.__version__, pyproj.proj_version_str)
    nodes = cached_cover(source, key, (*bounds, enabled), field.nodes.shape, field.nodes.dtype, build)
    return replace(field, nodes=nodes)


def _crown_receivers(source, view, enabled, bounds):
    """Reuse stationary metric positions and heights across moving sight lines."""
    recipe = ("crown-receivers-v1", pyproj.__version__, pyproj.proj_version_str, view.habitat_key)
    shape = (np.count_nonzero(enabled), 3)

    def build():
        points = np.empty(shape)
        start = 0
        for _, _, lat, lon in atlas_cells(enabled, source, *bounds):
            xy = source.metric(lon, lat)
            block = points[start:start + len(xy)]
            block[:, :2] = xy
            block[:, 2] = view.habitat_height(xy)
            start += len(xy)
        return points

    points = cached_cover(source, recipe, (*bounds, enabled), shape, np.float64, build)
    start = 0
    for rows, cols in atlas_indices(enabled):
        yield rows, cols, points[start:start + len(rows)]
        start += len(rows)


def open_ground_field(habitat, lower, upper, shape, texel_m, *, regional=False, soil=None, occupied=None):
    """Sample shade-dependent plants and the mineral response visible through them."""
    mineral_optics = None
    if soil is not None:
        mineral_optics = np.array([(*SURFACES[name][0], SURFACES[name][1]**4) for name in SUBSTRATE_MINERALS])
        soil_optics = np.r_[soil[:3], soil[3]**4]
    sampled_litter = mineral_optics is not None and getattr(habitat, "canopy_light", None) is not None
    litter_optics = filtered_litter_optics() if sampled_litter else None

    def sample(xy):
        radius = np.max(np.abs(xy), axis=1)
        share = smooth_ramp(radius, *OPEN_GROUND_REGIONAL_BLEND_M) if regional else 1.0
        ground = habitat.sample(xy)
        cover = open_ground_optics(ground, share=share)
        if mineral_optics is None:
            return cover
        base = soil_optics
        if sampled_litter:
            base = soil_optics + ground.litter[:, None] * (litter_optics - soil_optics)
        substrate = base * (1 - ground.minerals.sum(axis=1, keepdims=True)) + ground.minerals @ mineral_optics
        substrate[:, 3] **= 0.25
        exposed = (1 - cover[:, 3, None]) * substrate
        return np.column_stack((cover, exposed))

    channels = 8 if mineral_optics is not None else 4
    # This grid only feeds filtered terrain. Keep its exact float32 nodes
    # instead of retaining all plant attributes for every sampling strip.
    recipe = None
    if getattr(habitat, "field_key", None) is not None:
        recipe = (
            "ground-nodes-v1", habitat.field_key, open_ground_optics_recipe(),
            OPEN_GROUND_REGIONAL_BLEND_M if regional else None,
            tuple(soil_optics) if soil is not None else None,
            tuple(map(tuple, mineral_optics)) if mineral_optics is not None else None,
            tuple(litter_optics) if sampled_litter else None,
        )
    field = terrain_field(habitat.source, sample, lower, upper, shape, texel_m, channels, recipe=recipe, occupied=occupied)
    return replace(field, sampled_litter=sampled_litter)


def subpixel_mean(values):
    """Average four byte or mask samples per texel without reducing strided axes."""
    total = values[:, 0, :, 0].astype(np.float32)
    total += values[:, 0, :, 1]
    total += values[:, 1, :, 0]
    total += values[:, 1, :, 1]
    total *= 0.25
    return total


def _woodland_cells(subpixels, woodland):
    """Test all four corners without a strided reduction over the full atlas."""
    lookup = np.zeros(256, dtype=bool)
    lookup[list(woodland)] = True
    return (
        lookup[subpixels[:, 0, :, 0]] | lookup[subpixels[:, 0, :, 1]]
        | lookup[subpixels[:, 1, :, 0]] | lookup[subpixels[:, 1, :, 1]]
    )


def open_ground_strips(field, mask):
    """Keep mixed edges and optical responses together without full atlas temporaries."""
    planes = field.filtered_planes()
    for first in range(0, len(mask), 32):
        strip = slice(first, first + 32)
        values = np.stack([plane[strip] for plane in planes])
        fraction = subpixel_mean(mask[strip])
        values[:, fraction == 0] = 0
        rows, cols = np.nonzero((fraction > 0) & (fraction < 1))
        for start in range(0, len(rows), SUBPIXEL_BATCH):
            batch = slice(start, start + SUBPIXEL_BATCH)
            row, col = rows[batch], cols[batch]
            samples = field.at_subpixels(first + row, col)
            values[:, row, col] = (samples * mask[first + row, :, col, :, None]).mean(axis=(1, 2)).T
        yield strip, values, fraction


def sparse_woodland_pixels(source, sparse_woodland, subpixels, lower, upper, texel_m):
    shape = subpixels.shape[::2]
    optics = terrain_field(source, sparse_woodland, lower, upper, shape, texel_m, 5).filtered()
    eligible = subpixel_mean(~np.isin(subpixels, SPARSE_CANOPY_EXCLUSIONS))
    return optics * eligible[..., None]


def woodland_view_field(source, view, lower, upper, occupied, side_ratio):
    shape = occupied.shape
    pitch = (upper - lower) / shape[::-1]
    probe = max(2 * CROWN_HEIGHT_M, max(pitch))

    def sample(xy):
        return view.ground_path(xy, probe, side_ratio)[:, None]

    count = np.count_nonzero(occupied)
    # Bilinear footprints overlap heavily on nearly continuous stands.
    mask = occupied if count < 0.9 * occupied.size else None
    if getattr(view, "habitat_key", None) is None or view.habitat_height is None:
        return terrain_field(source, sample, lower, upper, shape, 2 * probe, 1, occupied=mask)
    field, enabled, bounds = _terrain_grid(lower, upper, shape, 2 * probe, 1, mask)
    for rows, cols, xyz in _crown_receivers(source, view, enabled, bounds):
        field.nodes[rows, cols, 0] = view.ground_path(xyz[:, :2], probe, side_ratio, middle=xyz[:, 2])
    return field


def _quarter_sum(values, pixel, selected, count):
    # The selected quarters are in row-major order. Sum in that order, using
    # the original precision for fields narrower than bincount's doubles.
    if values.dtype == np.float64:
        return np.bincount(pixel, weights=values, minlength=count)
    quarters = np.zeros(4 * count, dtype=values.dtype)
    quarters[selected] = values
    return quarters.reshape(count, 4).sum(axis=1)


def sampled_woodland(
    stocking, mask, optics, unresolved, *, ground=None, pixels=None, soil=None, moss_suitability=0.0,
    rooted=None, rooted_is_omitted=False, stocked_depth=None, view_path=None, read_ground=None,
):
    """Project only the quarters belonging to this species, in bounded batches."""
    unresolved = np.asarray(unresolved).reshape(-1)
    occupied = np.empty(len(mask))
    vertical = occupied if view_path is None else np.empty_like(occupied)
    floor = optics.ground if ground is None else np.zeros((len(mask), 4))
    if ground is not None and read_ground is None:
        read_ground = ground.selected_subpixels
    if view_path is not None:
        view_path = np.broadcast_to(view_path, mask.shape)
    for start in range(0, len(mask), SUBPIXEL_BATCH):
        batch = slice(start, start + SUBPIXEL_BATCH)
        count = len(mask[batch])
        selected = np.flatnonzero(mask[batch])
        pixel = selected // 4
        density = stocking[batch].ravel()[selected] / np.float32(255)
        transfer = unresolved if unresolved.size == 1 else unresolved[batch][pixel]
        if stocked_depth is None:
            nadir = canopy = unresolved_canopy_cover(optics.closure, density * transfer * optics.area_ratio)
        else:
            residual = density * stocked_depth * transfer
            if rooted is not None:
                actual, support = (field[batch].ravel()[selected] for field in rooted)
                if not rooted_is_omitted:
                    actual = actual * transfer
                residual = (1 - support) * residual + support * actual
            residual = residual * optics.area_ratio
            nadir = canopy = -np.expm1(-residual)
            if view_path is not None:
                canopy = -np.expm1(-residual * view_path[batch].ravel()[selected])
        gaps = 1 - canopy
        visible = _quarter_sum(gaps, pixel, selected, count)
        cells = np.bincount(pixel, minlength=count)
        # Dense strips may include a texel belonging entirely to another
        # species. Its zero area must contribute neither crown nor floor.
        divisor = np.maximum(cells, 1)
        occupied[batch] = (cells > 0) - visible / divisor
        if view_path is not None:
            vertical[batch] = _quarter_sum(nadir, pixel, selected, count) / divisor
        if ground is None:
            continue

        rows, cols = pixels
        samples = read_ground(rows[batch], cols[batch], selected)
        response = woodland_floor_channels(
            samples, density, soil, moss_suitability,
            sampled_litter=ground.sampled_litter,
        )
        for channel, values in enumerate(response):
            reflected = _quarter_sum(values * gaps, pixel, selected, count)
            np.divide(reflected, visible, out=floor[batch, channel], where=visible > 0)
    return occupied, floor, vertical


def _dense_roots(pitch, shape, occupied):
    return pitch[0] == pitch[1] and pitch[0] >= REGIONAL_TEXEL_M and occupied >= shape[0] * shape[1]


def _local_crowns(field, omitted, origin, pitch, first, size, rows, cols):
    """Keep contributing roots in stand order for a cropped receiver grid."""
    radius = CROWN_FOOTPRINT_RADIUS_M
    stop = first + size
    corner = origin + first * pitch
    low = corner - radius
    high = origin + stop * pitch + radius
    x, y = field.plan.xy.T
    nearby = (x >= low[0]) & (x <= high[0]) & (y >= low[1]) & (y <= high[1])
    keep = np.flatnonzero(nearby & (omitted > 0))
    block = int(np.ceil(radius / pitch[0])) + 1
    if len(rows) * block**2 < size.prod():
        # A root can reach only its own block and its eight neighbours.
        active = np.zeros(size[::-1] // block + 3, dtype=bool)
        i, j = rows // block + 1, cols // block + 1
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                active[i + dy, j + dx] = True
        span = block * pitch[0]
        u = np.floor((x[keep] - corner[0]) / span).astype(int)
        v = np.floor((y[keep] - corner[1]) / span).astype(int)
        keep = keep[active[v + 1, u + 1]]
    return CrownPlan(field.plan.xy[keep], field.plan.area[keep] * omitted[keep])


def _root_grid(field, origin, pitch, shape, omitted=None, previous=None):
    """Rebuild only crown kernels that can reach changed receiver quarters."""
    h, w = shape
    step = pitch[0] / 2
    radius = CROWN_FOOTPRINT_RADIUS_M
    if previous is None:
        size = np.array([2 * w, 2 * h])
        x, y = [offset + (np.arange(n) + 0.5) * step for offset, n in zip(origin, size, strict=True)]
        weights = field.support.grid_weights(x, y).reshape(h, 2, w, 2)
        if omitted is not None:
            field = field.weighted(omitted)
        values, _ = field.plan.grid_moments(origin, np.zeros(2, dtype=int), size, step, radius)
        return values.reshape(h, 2, w, 2), weights

    depth, weights, dirty = previous
    rows, cols = np.divmod(np.flatnonzero(dirty), w)
    if not len(rows):
        return depth, weights
    # Keep the original quarter-grid origin and summation order. Nearby
    # roots can extend beyond the receiver window by one crown radius.
    left, top = cols.min(), rows.min()
    first = np.array([left, top])
    stop = np.array([cols.max() + 1, rows.max() + 1])
    size = stop - first
    local = _local_crowns(field, omitted, origin, pitch, first, size, rows - top, cols - left)
    values, _ = local.grid_moments(origin, 2 * first, 2 * size, step, radius)
    samples = values.reshape(size[1], 2, size[0], 2)
    depth[rows, :, cols, :] = samples[rows - top, :, cols - left, :]
    return depth, weights


def _rooted_sampler(field, origin, pitch, shape, occupied, *, grid=None):
    """Scatter crowns once for dense woodland at the regional sampling pitch."""
    def sparse(rows, cols, mask):
        return field.subpixels(rows, cols, origin, pitch, mask=mask)

    if not _dense_roots(pitch, shape, occupied):
        return sparse
    samples, weights = grid if grid is not None else _root_grid(field, origin, pitch, shape)

    def dense(rows, cols, mask):
        return samples[rows, :, cols, :], weights[rows, :, cols, :]

    return dense


def _project_stand(
    subpixels, density, ground, paths, grid, crown_distance, distance, near, focal, woodland,
    soil, moss_suitability, stocked_depth, active,
):
    """The two generated woodland classes share the ordinary crown width."""
    kernel = projection_kernel.get()
    if kernel is None or not ground.sampled_litter:
        return None
    codes = BACKGROUND_FOREST_CODES[1:]
    if not all(code in woodland for code in codes):
        return None
    transfer = np.ones(distance.shape)
    if active is not None:
        # Unlabelled quarters contribute neither colour nor crown light.
        subpixels = np.where(active[:, None, :, None], subpixels, 0)
    transfer[near] = unresolved_woodland_share(
        crown_distance[near], focal, coverage_distance=distance[near],
    )
    return kernel(
        subpixels, density, ground.nodes, paths.nodes, grid, transfer, codes,
        tuple(woodland[code] for code in codes), soil, moss_suitability, stocked_depth,
    )


def regional_vegetation(
    codes, palette, contrast, lower, pitch, focal, *, woodland, sparse_cover=0.0,
    source=None, structure=None, open_ground=None, crown_view=None, stocking=None,
    moss_suitability=0.0, sparse_woodland=None, rooted_cover=None, omitted_fraction=None,
    stocked_depth=None, crown_side_ratio=1.0, radius=None, mip_span=REGIONAL_MIP_SPAN,
):
    size = np.array(contrast.shape[::-1])
    reach = regional_reach(focal)
    start = np.maximum(0, np.floor((-reach - lower) / pitch).astype(int))
    stop = np.minimum(size, np.ceil((reach - lower) / pitch).astype(int))
    if np.any(stop - start < 3):
        return None
    box = np.s_[start[1]:stop[1], start[0]:stop[0]]
    origin = lower + start * pitch
    x, y = [
        origin + (np.arange(a, b) + 0.5) * step
        for origin, a, b, step in zip(lower, start, stop, pitch, strict=True)
    ]
    distance = np.hypot(x[None, :], y[:, None])
    active = None
    if radius is not None:
        # UVs clamp to the nearest edge even for points outside the sector.
        # Four coarse texels cover bilinear taps, odd mip sizes and the
        # underlying terrain interpolation stencil.
        axes = [
            np.abs(axis) <= max(radius, np.abs(axis).min()) + 4 * mip_span * step
            for axis, step in zip((x, y), pitch, strict=True)
        ]
        active = axes[1][:, None] & axes[0][None, :]
    texel = max(pitch)
    low = (1 - ground_geometry_share(distance)) * smooth_ramp(distance, 3 * texel, 6 * texel)
    sparse = low * sparse_cover
    patch = codes[2 * start[1]:2 * stop[1], 2 * start[0]:2 * stop[0]]
    h, w = distance.shape
    subpixels = patch.reshape(h, 2, w, 2)
    present = np.bincount(patch.ravel(), minlength=256)
    density = (
        stocking[2 * start[1]:2 * stop[1], 2 * start[0]:2 * stop[0]].reshape(subpixels.shape)
        if stocking is not None else None
    )
    ground = None
    soil = palette[0].astype(np.float32) / 255
    if open_ground is not None and (present[0] or density is not None):
        ground = open_ground_field(
            open_ground, origin, lower + stop * pitch,
            (h, w), REGIONAL_SWARD_TEXEL_M, regional=True, occupied=active,
            soil=soil if getattr(open_ground, "substrate", None) is not None else None,
        )
    inverse = (
        Proj(proj="ortho", lon_0=source.lon, lat_0=source.lat, ellps="WGS84")
        if source is not None and (structure is not None or crown_view is not None) else None
    )
    paths = view_field = None
    crown_distance = distance
    if crown_view is not None and woodland:
        occupied = _woodland_cells(subpixels, woodland)
        if active is not None:
            occupied &= active
        if density is not None and structure is None and occupied.any():
            paths = woodland_view_field(
                source, crown_view, origin, lower + stop * pitch, occupied, crown_side_ratio,
            )
        near_crowns = occupied & (distance < woodland_crown_reach(focal))
        rows, cols = np.nonzero(near_crowns)
        if len(rows):
            xy = np.column_stack((x[cols], y[rows]))
            if inverse is not None:
                lon, lat = inverse(*xy.T, inverse=True)
                xy = source.metric(lon, lat)
            crown_distance = distance.copy()
            crown_distance[rows, cols] = crown_view.distance(xy)
    read_roots = read_ground = None
    sums = changed = previous = save = None
    quarters = sum(present[code] for code in woodland)
    if (
        paths is not None and ground is not None and rooted_cover is not None and omitted_fraction is not None
        and getattr(source, "cover_cache", None) is not None and stocked_depth is not None
        and _dense_roots(pitch, (h, w), quarters)
        and all(code in woodland and code in CANOPY_CODES for code in VEGETATION_CODES if present[code])
    ):
        # Only the regular scatter preserves summation order outside a
        # changed root's footprint. Sparse tree queries repaint in full.
        key = _projection_key(
            source, (origin, pitch, distance), patch, woodland, occupied, density, ground, soil,
            moss_suitability, rooted_cover, stocked_depth, regional_focal=focal,
        )
        sums, changed, previous, save = regional_projection(
            source, key, paths, crown_distance, near_crowns, omitted_fraction, rooted_cover.plan.xy,
            origin, pitch, CROWN_FOOTPRINT_RADIUS_M,
        )
    grid = None
    repaint = changed is None or changed.any()
    if save is not None:
        grid = _root_grid(rooted_cover, origin, pitch, (h, w), omitted_fraction, previous)
        # Sparse camera updates keep the existing local CPU gather.
        if changed is None and all(
            not present[code] or code in BACKGROUND_FOREST_CODES for code in VEGETATION_CODES
        ):
            sums = _project_stand(
                subpixels, density, ground, paths, grid, crown_distance, distance, near_crowns, focal,
                woodland, soil, moss_suitability, stocked_depth, active,
            )
            repaint = sums is None
    if sums is None:
        alpha = np.zeros(distance.shape, dtype=np.float32)
        woodland_profile = np.zeros((*distance.shape, 4), dtype=np.float32)
        optical = np.zeros((*distance.shape, 4), dtype=np.float32)
    else:
        alpha, optical, woodland_profile = sums
    if repaint and density is not None and structure is None:
        if paths is not None:
            view_field = paths.scalar_sampler(np.count_nonzero(occupied))
        if rooted_cover is not None:
            root_field = rooted_cover
            if grid is None and omitted_fraction is not None:
                root_field = rooted_cover.weighted(omitted_fraction)
            read_roots = _rooted_sampler(root_field, origin, pitch, (h, w), quarters, grid=grid)
        if ground is not None:
            read_ground = ground.woodland_sampler(quarters)
    for code in VEGETATION_CODES:
        if not repaint or not present[code]:
            continue
        transfer = sparse if code == SPARSE_CODE else low
        fraction = subpixel_mean(subpixels == code)
        if active is not None:
            fraction[~active] = 0
        if code in CANOPY_CODES:
            species = CANOPY_CODES[code]
            if changed is not None:
                fraction[~changed] = 0
            rows, cols = np.nonzero(fraction)
            if not len(rows):
                continue
            use_crown_view = code in woodland and crown_view is not None
            source_range = distance[rows, cols]
            view_range = crown_distance[rows, cols] if use_crown_view else source_range
            if structure is not None:
                lon, lat = inverse(x[cols], y[rows], inverse=True)
            if structure is not None and species in STRUCTURE_HEIGHTS_M:
                sizes = structure.scales(
                    lon[:, None], lat[:, None], species, WOODLAND_SCALE_SAMPLES,
                )
                transfer = unresolved_woodland_share(
                    view_range, focal, species, sizes=sizes, coverage_distance=source_range,
                )
            else:
                # Beyond the geometry limit the source fade is exactly zero
                # for every crown size. All foliage belongs to the raster.
                near = source_range < woodland_crown_reach(focal)
                transfer = np.ones(len(rows))
                if near.any():
                    transfer[near] = unresolved_woodland_share(
                        view_range[near], focal, species, coverage_distance=source_range[near],
                    )
            if code in woodland:
                optics = woodland[code]
                floor = optics.ground
                if density is not None and structure is None:
                    mask = subpixels[rows, :, cols, :] == code
                    canopy, floor, nadir = sampled_woodland(
                        density[rows, :, cols, :], mask,
                        optics, transfer, ground=ground, pixels=(rows, cols), soil=soil,
                        moss_suitability=moss_suitability, stocked_depth=stocked_depth, rooted=(
                            read_roots(rows, cols, mask) if read_roots is not None else None
                        ),
                        rooted_is_omitted=omitted_fraction is not None,
                        read_ground=read_ground,
                        view_path=view_field(rows, cols) if view_field is not None else None,
                    )
                else:
                    closure = optics.closure if structure is None else structure.closure(lon, lat, optics.closure)
                    nadir = canopy = unresolved_canopy_cover(closure, transfer * optics.area_ratio)
                floor_weight = (1 - canopy) * transfer
                amount = canopy + floor_weight
                mixture = canopy[:, None] * optics.crown + floor_weight[:, None] * floor
                roughness = np.divide(
                    mixture[:, 3], amount, out=np.zeros_like(amount), where=amount > 0,
                )
                mixture[:, 3] = amount * roughness**0.25
                area = fraction[rows, cols]
                alpha[rows, cols] += area * amount
                woodland_profile[rows, cols] += area[:, None] * crown_profile(
                    canopy, floor_weight, optics, floor=floor, nadir=nadir,
                )
                optical[rows, cols] += 255 * area[:, None] * mixture
                continue
            fraction[rows, cols] *= transfer
            weight = fraction
        else:
            weight = fraction * transfer
        alpha += weight
        optical += weight[..., None] * palette[code]
    if save is not None:
        save(alpha, optical, woodland_profile, grid)
    if ground is not None and present[0]:
        for strip, sward, _ in open_ground_strips(ground, subpixels == 0):
            amount = sward[3]
            alpha[strip] += amount
            optical[strip, :, :3] += np.moveaxis(255 * sward[:3], 0, -1)
            optical[strip, :, 3] += 255 * amount * SURFACES["grass blades"][1]
    if sparse_woodland is not None:
        crowns = sparse_woodland_pixels(
            source, sparse_woodland, subpixels, lower + start * pitch, lower + stop * pitch, 110,
        )
        remaining = 1 - crowns[..., 4]
        optical = optical * remaining[..., None] + 255 * crowns[..., :4]
        alpha = alpha * remaining + crowns[..., 4]
        woodland_profile *= remaining[..., None]
    alpha[[0, -1], :] = alpha[:, [0, -1]] = 0
    if not alpha.any():
        return None
    optical[[0, -1], :] = optical[:, [0, -1]] = 0
    woodland_profile[[0, -1], :] = woodland_profile[:, [0, -1]] = 0
    optical[..., :3] *= contrast[box][..., None]
    woodland_profile[..., 1:3] *= contrast[box][..., None]
    rgba = np.rint(optical).astype(np.uint8)
    roughness = rgba[..., 3].copy()
    rgba[..., 3] = np.rint(alpha * 255)
    materials = REGIONAL_MATERIALS
    if stocking is not None and ground is not None:
        materials |= {NATIVE_ROAD}
    return LandscapeCover(
        rgba, (*origin, *(1 / ((stop - start) * pitch))),
        materials,
        roughness=roughness,
        woodland_profile=pack_crown_profile(woodland_profile) if woodland_profile[..., 0].any() else None,
    )


def crown_profile(crown, ground, optics, *, floor=None, nadir=None):
    """Vertical closure for light transfer, view-weighted luma and eligible area."""
    floor = optics.ground if floor is None else floor
    return np.stack((
        crown if nadir is None else nadir,
        crown * (optics.crown[:3] @ V_LUMA),
        ground * (floor[..., :3] @ V_LUMA),
        np.ones_like(crown),
    ), axis=-1)


def pack_crown_profile(profile):
    encoded = profile * np.array((1., WOODLAND_LUMA_SCALE, WOODLAND_LUMA_SCALE, 1.), dtype=np.float32)
    return np.rint(255 * np.clip(encoded, 0, 1)).astype(np.uint8)


def _projection_key(
    source, grid, codes, woodland, stands, stocking, ground, soil,
    moss_suitability, rooted, stocked_depth, *, regional_focal=None,
):
    """Identify the stationary inputs of a generated woodland projection."""
    # Bump when changing floor optics, interpolation or the closure equations.
    recipe = (
        "horizon-closure-v1", ground.sampled_litter, CROWN_FOOTPRINT_RADIUS_M,
        STAND_LIGHT_BLEND_M, WOODLAND_LUMA_SCALE, tuple(woodland), rooted is not None,
    )
    if regional_focal is None:
        recipe += (horizon_kernel.get() is not None,)
    else:
        recipe += ("regional-woodland-v1", regional_focal, projection_kernel.get() is not None)
    inputs = [
        *grid, codes, stands, stocking, ground.nodes, soil,
        moss_suitability, stocked_depth, V_LUMA,
    ]
    for optics in woodland.values():
        inputs.extend(optics)
    if rooted is not None:
        inputs.extend((
            rooted.plan.xy, rooted.plan.area,
            shapely.get_precision(rooted.support.coverage),
            np.frombuffer(rooted.support.coverage.wkb, dtype=np.uint8),
        ))
    return cover_key(source, recipe, inputs)


def _project_horizon(
    pixels, profile, labels, lower, upper, woodland, stands, stocking, ground, soil,
    moss_suitability, rooted_cover, stocked_depth, paths,
):
    """Return only the texels that still need individual crown samples."""
    kernel = horizon_kernel.get()
    codes = BACKGROUND_FOREST_CODES[1:]
    if (
        kernel is None or paths is None or ground is None or not ground.sampled_litter
        or stocked_depth is None or np.count_nonzero(stands) < 65536
        or not all(code in woodland for code in codes)
    ):
        return stands
    present = np.bincount(labels.ravel(), minlength=256)
    if any(present[code] and code not in codes for code in woodland):
        return stands

    # Keep all four quarters together at the boundary of the root plan.
    remaining = None
    if rooted_cover is not None:
        pitch = (upper - lower) / stands.shape[::-1]
        bounds = np.asarray(rooted_cover.support.coverage.bounds).reshape(2, 2)
        start, stop = np.clip((bounds - lower) / pitch, 0, stands.shape[::-1])
        x, y = np.floor(start).astype(int)
        right, top = np.ceil(stop).astype(int)
        remaining = np.zeros_like(stands)
        remaining[y:top, x:right] = stands[y:top, x:right]
        labels = labels.copy()
        labels[2 * y:2 * top, 2 * x:2 * right] = 0
    if kernel(
        labels, stocking, ground.nodes, paths.nodes, pixels, profile, codes,
        tuple(woodland[code] for code in codes), soil, moss_suitability, stocked_depth,
    ):
        return remaining
    return stands


def apply_horizon_closure(
    pixels, profile, codes, lower, upper, source, woodland, stands, *, structure, stocking, ground, soil,
    moss_suitability, rooted_cover=None, stocked_depth=None, crown_view=None, crown_side_ratio=1.0,
):
    """Apply local stand closure to the material-only horizon."""
    paths = None
    if stocking is not None and crown_view is not None and structure is None:
        paths = woodland_view_field(source, crown_view, lower, upper, stands, crown_side_ratio)

    def paint(active):
        if active is stands:
            active = _project_horizon(
                pixels, profile, codes, lower, upper, woodland, stands, stocking, ground, soil,
                moss_suitability, rooted_cover, stocked_depth, paths,
            )
            if active is None or not active.any():
                return
        _paint_closure(
            pixels, profile, codes, lower, upper, source, woodland, active, structure,
            stocking, ground, soil, moss_suitability, rooted_cover, stocked_depth, paths,
        )

    if (
        paths is None or getattr(source, "cover_cache", None) is None
        or ground is None or stocked_depth is None
    ):
        paint(stands)
        return
    key = _projection_key(
        source, (lower, upper, pixels), codes, woodland, stands, stocking, ground, soil,
        moss_suitability, rooted_cover, stocked_depth,
    )
    update_projection(source, key, paths, stands, pixels, profile, paint)


def _paint_closure(
    pixels, profile, codes, lower, upper, source, woodland, stands, structure,
    stocking, ground, soil, moss_suitability, rooted_cover, stocked_depth, view_grid,
):
    height, width = pixels.shape[:2]
    pitch = (upper - lower) / (width, height)
    subpixels = codes.reshape(height, 2, width, 2)
    density = stocking.reshape(subpixels.shape) if stocking is not None else None
    count = np.count_nonzero(stands)
    read_ground = ground.woodland_sampler(count) if ground is not None and structure is None else None
    view_field = view_grid.scalar_sampler(count) if view_grid is not None else None
    # Keep the shared quarters and the two RGBA accumulators in short strips.
    batches = atlas_indices(stands, strip=8) if structure is None else atlas_cells(stands, source, lower, upper)
    for rows, cols, *geography in batches:
        if structure is not None:
            lat, lon = geography
            west, south, east, north = structure.bounds
            used = (lon >= west) & (lon <= east) & (lat >= south) & (lat <= north)
            if not used.any():
                continue
            rows, cols, lat, lon = (field[used] for field in (rows, cols, lat, lon))
        else:
            # A mixed pixel uses the same four densities and sight lines for
            # every species. Gather each quartet once before selecting rows.
            densities = density[rows, :, cols, :]
            paths = view_field(rows, cols) if view_field is not None else None
        labels = subpixels[rows, :, cols, :]
        delta = np.zeros((len(rows), 4))
        projected = np.zeros((len(rows), 4))
        present = np.bincount(labels.ravel(), minlength=256)
        for code, optics in woodland.items():
            if not present[code]:
                continue
            match = labels == code
            fraction = subpixel_mean(match[:, :, None, :])[:, 0]
            # Gather sparse species only. On dense mixed stands a few empty
            # texels cost less than copying almost every quartet and both
            # accumulators for each species.
            used = np.count_nonzero(fraction)
            dense = used == len(rows) or (structure is None and used * 5 >= len(rows) * 4)
            selected = slice(None) if dense else np.flatnonzero(fraction)
            if structure is not None:
                closure = structure.closure(lon[selected], lat[selected], optics.closure)
                nadir = occupied = optics.effective_closure(closure)
                floor = optics.ground
            else:
                row, col = rows[selected], cols[selected]
                mask = match[selected]
                occupied, floor, nadir = sampled_woodland(
                    densities[selected], mask, optics, 1.0,
                    ground=ground, pixels=(row, col), soil=soil, moss_suitability=moss_suitability,
                    stocked_depth=stocked_depth, read_ground=read_ground,
                    rooted=(
                        rooted_cover.subpixels(row, col, lower, pitch, mask=mask)
                        if rooted_cover is not None else None
                    ),
                    view_path=paths[selected] if paths is not None else None,
                )
            difference = optics.crown - optics.ground
            old = optics.ground + optics.effective_closure(optics.closure) * difference
            new = floor * (1 - occupied[:, None]) + optics.crown * occupied[:, None]
            projected[selected] += fraction[selected, None] * crown_profile(
                occupied, 1 - occupied, optics, floor=floor, nadir=nadir,
            )
            old[3] = old[3]**0.25
            new[:, 3] = new[:, 3]**0.25
            delta[selected] += fraction[selected, None] * (new - old)
        pixels[rows, cols] = np.rint(np.clip(pixels[rows, cols] + 255 * delta, 0, 255))
        profile[rows, cols] = pack_crown_profile(projected)


def rasterize_samples(
    footprints, lower, upper, size, *, source, atlas, woodland_stands, woodland_openings,
    subpixels=False, procedural_open=False, woodland_habitat=None, woodland_support=None, seed=0,
):
    scale = 1.0 / (upper - lower)
    span = 2 * np.asarray(size)
    values = Image.new("L", tuple(span))
    extent = shapely.box(*lower, *upper)

    def coordinates(ring):
        points = (np.asarray(ring.coords) - lower) * scale
        return np.floor(points * span).astype(int)

    def paint(image, geometry, code):
        if not geometry.intersects(extent):
            return
        for polygon in shapely.get_parts(shapely.get_parts(geometry)):
            if polygon.geom_type == "Polygon" and not polygon.is_empty:
                paint_cover(
                    image,
                    coordinates(polygon.exterior),
                    [coordinates(hole) for hole in polygon.interiors],
                    code,
                )

    if atlas is not None:
        for code, geometry in footprints:
            if code == COVER_CODES["wood"] and geometry.intersects(extent):
                for part in shapely.get_parts(shapely.get_parts(geometry)):
                    if part.geom_type != "Polygon":
                        continue
                    for opening in part.interiors:
                        paint_cover(values, coordinates(opening), [], COVER_CODES["woodland opening"])
    for code, geometry in sorted(footprints, key=lambda row: row[0]):
        if woodland_habitat is not None and code in MAPPED_COVER_CODES:
            continue
        if procedural_open and code in OPEN_GROUND_CODES:
            continue
        paint(values, geometry, code)

    codes = np.array(values)
    stocking = None
    if atlas is not None:
        fill_atlas_cover(codes, source, atlas, lower, upper, subpixels=subpixels)
    if woodland_habitat is not None:
        stocking = fill_generated_woodland(
            codes, source, woodland_habitat, lower, upper, 80 if subpixels else 320,
            woodland_support, seed=seed,
        )
    if woodland_stands or woodland_openings is not None:
        stand_map = Image.new("L", tuple(span))
        # On overlap use the same first-record priority as ForestInventory.classify.
        for species, footprint in reversed(woodland_stands):
            paint(stand_map, footprint, COVER_CODES[f"wood with {species}"])
        if woodland_openings is not None:
            paint(stand_map, woodland_openings, COVER_CODES["woodland opening"])
        stands = np.asarray(stand_map)
        np.copyto(codes, stands, where=(codes == COVER_CODES["wood"]) & (stands > 0))
    if atlas is not None and getattr(atlas, "background_cover", ()):
        classify_background_woodland(codes, source, atlas, lower, upper, subpixels=subpixels)
    if procedural_open:
        lookup = np.arange(256, dtype=np.uint8)
        lookup[list(OPEN_GROUND_CODES)] = 0
        codes = lookup[codes]
    return codes, stocking


def vegetation_contrast(codes, source, lower, pitch, seed, sparse_cover):
    weights = np.zeros(256, dtype=np.uint8)
    weights[list(VEGETATION_CODES)] = 255
    weights[SPARSE_CODE] = round(255 * sparse_cover)
    shape = tuple(n // 2 for n in codes.shape)
    return cached_cover(
        source, ("contrast-v1", seed), (source.metres, lower, pitch, codes, weights),
        shape, np.float32, lambda: _contrast_pixels(codes, source, lower, pitch, seed, weights),
    )


def _contrast_pixels(codes, source, lower, pitch, seed, weights):
    width, height = np.array(codes.shape[::-1]) // 2
    density = subpixel_mean(weights[codes].reshape(height, 2, width, 2)) / 255
    contrast = np.ones_like(density)
    for first in range(0, height, 128):
        rows, cols = np.nonzero(density[first:first + 128])
        rows += first
        xy = lower + (np.column_stack((cols, rows)) + 0.5) * pitch
        patch = patch_density(source, xy, seed ^ 0xA8C1, scale=30)
        contrast[rows, cols] = 1 + 0.24 * (patch - 0.5) * density[rows, cols]
    return contrast


def regional_grid(lower, upper, focal, texel_m):
    reach = regional_reach(focal)
    lo, hi = np.maximum(lower, -reach), np.minimum(upper, reach)
    if np.any(hi <= lo):
        return None
    # Bound the reference map size for long lenses and cover its filter gutter.
    step = max(texel_m, np.max(hi - lo) / (COVER_SIZE - 4))
    first = np.floor(lo / step).astype(int) - 1
    stop = np.ceil(hi / step).astype(int) + 1
    return first * step, stop * step, stop - first


def _horizon_pixels(
    source, lower, upper, size, codes, stocking, palette, woodland, forest_structure, open_ground,
    vegetation_prior, rooted_cover, stocked_depth, crown_view, crown_side_ratio, sparse_woodland, contrast,
):
    values = Image.fromarray(codes)
    # Filter material channels independently. The fourth channel is roughness.
    channels = [
        values.point(channel.tolist()).resize((size, size), Image.Resampling.BOX)
        for channel in palette.T
    ]
    pixels = np.asarray(Image.merge("RGBA", channels)).copy()
    ground = None
    soil = palette[0].astype(np.float32) / 255
    is_open = codes == 0
    if open_ground is not None and (is_open.any() or stocking is not None):
        ground = open_ground_field(
            open_ground, lower, upper, (size, size), 320,
            soil=soil if getattr(open_ground, "substrate", None) is not None else None,
        )
        if is_open.any():
            base = soil[:, None, None]
            for strip, samples, fraction in open_ground_strips(ground, is_open.reshape(size, 2, size, 2)):
                opacity = samples[3]
                revealed = samples[4:] if len(samples) == 8 else (fraction - opacity) * base
                difference = samples[:4] + revealed - fraction * base
                difference[3] += opacity * (SURFACES["grass blades"][1] - 1)
                target = np.moveaxis(pixels[strip], -1, 0)
                target[:] = np.rint(np.clip(target + 255 * difference, 0, 255))
    woodland_profile = None
    if woodland:
        stands = _woodland_cells(codes.reshape(size, 2, size, 2), woodland)
        if stands.any():
            if stocking is not None and forest_structure is None:
                # Generated closure overwrites every wooded cell. Inventory
                # closure below only overwrites cells inside its own bounds.
                woodland_profile = np.zeros_like(pixels)
            else:
                profiles = np.zeros((256, 4), dtype=np.uint8)
                for code, optics in woodland.items():
                    occupied = optics.effective_closure(optics.closure)
                    profiles[code] = pack_crown_profile(crown_profile(occupied, 1 - occupied, optics))
                woodland_profile = np.stack([
                    np.asarray(values.point(channel.tolist()).resize((size, size), Image.Resampling.BOX))
                    for channel in profiles.T
                ], axis=-1)
            if forest_structure is not None or stocking is not None:
                apply_horizon_closure(
                    pixels, woodland_profile, codes, lower, upper, source, woodland, stands,
                    structure=forest_structure, stocking=stocking, ground=ground, soil=soil,
                    moss_suitability=vegetation_prior.moss, rooted_cover=rooted_cover, stocked_depth=stocked_depth,
                    crown_view=crown_view, crown_side_ratio=crown_side_ratio,
                )
            woodland_profile[[0, -1], :] = woodland_profile[:, [0, -1]] = 0
    if contrast is not None:
        pixels[..., :3] = np.rint(pixels[..., :3] * contrast[..., None])
        if woodland_profile is not None:
            scaled = woodland_profile[..., 1:3] * contrast[..., None]
            woodland_profile[..., 1:3] = np.rint(np.minimum(scaled, 255))
    if sparse_woodland is not None:
        crowns = sparse_woodland_pixels(
            source, sparse_woodland, codes.reshape(size, 2, size, 2), lower, upper, 200,
        )
        pixels[:] = np.rint(pixels * (1 - crowns[..., 4:]) + 255 * crowns[..., :4])
        if woodland_profile is not None:
            woodland_profile[:] = np.rint(woodland_profile * (1 - crowns[..., 4:]))
    pixels[[0, -1], :, :] = palette[0]
    pixels[:, [0, -1], :] = palette[0]
    return pixels, woodland_profile


def rasterize_cover(
    footprints, bounds, size=COVER_SIZE, *, include_horizon=True, regional_window=None,
    sand_material=None, sand_footprint=None,
    mineral_footprints=(), woodland_stands=(), woodland_openings=None, source=None, atlas=None,
    vegetation_prior=None, straw=None, seed=0, focal=None, forest_structure=None,
    regional_texel_m=None, deciduous_leaf_area=1.0, open_ground=None, ground_material="ground",
    woodland_habitat=None, woodland_support=None, crown_view=None, sparse_woodland=None, rooted_cover=None,
    omitted_fraction=None,
):
    lower, upper = np.asarray(bounds).reshape(2, 2)
    scale = 1.0 / (upper - lower)
    surfaces = COVER_MATERIALS.copy()
    if open_ground is not None:
        surfaces["distant terrain"] = SURFACES[ground_material]
    if sand_footprint is not None:
        footprints = [*footprints, (len(COVER_MATERIALS), sand_footprint)]
    if sand_material is not None:
        surfaces[sand_material if sand_footprint is not None else "sand"] = SURFACES[sand_material]
    if mineral_footprints:
        footprints = list(footprints)
        for material, footprint in mineral_footprints:
            footprints.append((len(surfaces), footprint))
            surfaces[material] = SURFACES[material]
    raster_options = {
        "source": source,
        "atlas": atlas,
        "procedural_open": open_ground is not None,
        "woodland_stands": woodland_stands if vegetation_prior is not None else (),
        "woodland_openings": woodland_openings if vegetation_prior is not None else None,
        "woodland_habitat": woodland_habitat,
        "woodland_support": woodland_support,
        "seed": seed,
    }
    grid = None
    if vegetation_prior is not None and focal is not None and regional_texel_m is not None:
        grid = regional_grid(lower, upper, focal, regional_texel_m)
    stocked_depth = ordinary_crown_depth() if woodland_habitat is not None else None
    crown_side_ratio = 1.0
    crown_normal_lengths = None
    if woodland_habitat is not None and forest_structure is None:
        overhead, side = ordinary_crown_projection()
        crown_side_ratio = side / overhead
        crown_normal_lengths = ordinary_crown_normal_lengths()
    palette = np.zeros((256, 4), dtype=np.uint8)
    woodland = {}
    if vegetation_prior is not None:
        vegetation_straw = vegetation_prior.straw if straw is None else straw
        for name in FAR_LAYER_COVER:
            if name == "wood":
                continue
            substrate = SURFACES["forest floor"] if name == "mangrove" else surfaces[name]
            surfaces[name] = filtered_vegetation_surface(
                name, substrate, vegetation_prior, vegetation_straw, source.lat,
            )
        woodland = {
            COVER_CODES[name]: woodland_optics(
                vegetation_prior, vegetation_straw, source.lat, species,
                deciduous_leaf_area=deciduous_leaf_area,
                crown_normal_lengths=(
                    crown_normal_lengths if species in (None, "broadleaf", "evergreen conifer") else None
                ),
            )
            for name, species in {"wood": None, **WOODLAND_STANDS}.items()
        }
        for name in ("wood", *WOODLAND_STANDS):
            optics = woodland[COVER_CODES[name]]
            closure = optics.effective_closure(optics.closure)
            material = (1 - closure) * optics.ground + closure * optics.crown
            surfaces[name] = material[:3], material[3]**0.25
    for code, (colour, roughness) in enumerate(surfaces.values()):
        palette[code] = np.rint(np.asarray((*colour, roughness)) * 255)
    sparse_cover = 0.0
    if vegetation_prior is not None:
        amount = vegetation_fractions(SPARSE_VEGETATION, vegetation_prior)[:-1].sum()
        # The 8-bit cover map cannot represent exactly ten percent.
        sparse_cover = min(round(255 * amount), int(255 * SPARSE_COVER_LIMIT)) / 255

    def samples():
        codes, stocking = rasterize_samples(footprints, lower, upper, (size, size), **raster_options)
        contrast = None
        if vegetation_prior is not None:
            contrast = vegetation_contrast(codes, source, lower, (upper - lower) / size, seed, sparse_cover)
        return codes, stocking, contrast

    # Without a separate regional grid both layers need the same samples.
    shared = samples() if grid is None else None
    regional = None
    if vegetation_prior is not None and focal is not None:
        # The regional surface retains its own substrate under the sparse plants.
        foliage, roughness = filtered_vegetation_surface(
            SPARSE_VEGETATION, None, vegetation_prior, vegetation_straw, source.lat,
        )
        regional_palette = palette.copy()
        regional_palette[SPARSE_CODE] = np.rint(np.asarray((*foliage, roughness)) * 255)
        if grid is not None:
            lower_regional, upper_regional, regional_size = grid
            pitch = (upper_regional - lower_regional) / regional_size
            codes, stocking = rasterize_samples(
                footprints, lower_regional, upper_regional, regional_size,
                **raster_options, subpixels=True,
            )
            contrast = vegetation_contrast(codes, source, lower_regional, pitch, seed, sparse_cover)
        else:
            lower_regional = lower
            pitch = (upper - lower) / size
            codes, stocking, contrast = shared

        def project(window):
            return regional_vegetation(
                codes, regional_palette, contrast, lower_regional, pitch, focal, sparse_cover=sparse_cover,
                source=source, structure=forest_structure, woodland=woodland, open_ground=open_ground,
                crown_view=crown_view, stocking=stocking,
                moss_suitability=vegetation_prior.moss,
                sparse_woodland=sparse_woodland, rooted_cover=rooted_cover, stocked_depth=stocked_depth,
                omitted_fraction=omitted_fraction,
                crown_side_ratio=crown_side_ratio,
                radius=window.radius_m if window else None,
                mip_span=window.mip_span if window else REGIONAL_MIP_SPAN,
            )

        regional = project(regional_window if grid is not None else None)
        # A missing profile can change global lighting and atlas allocation.
        if grid is not None and regional_window is not None and (regional is None or regional.woodland_profile is None):
            regional = project(None)
    # A regional canopy profile ensures that canopy lighting stays enabled
    # regardless of the distant stand mask. Preserve atlas slots and UVs.
    if not include_horizon and shared is None and regional is not None and regional.woodland_profile is not None:
        return HorizonCover(
            None, (*lower, *scale), regional=regional, crown_side_ratio=crown_side_ratio, reserved_size=size,
        )
    codes, stocking, contrast = shared if shared is not None else samples()
    pixels, woodland_profile = _horizon_pixels(
        source, lower, upper, size, codes, stocking, palette, woodland, forest_structure, open_ground,
        vegetation_prior, rooted_cover, stocked_depth, crown_view, crown_side_ratio, sparse_woodland, contrast,
    )
    return HorizonCover(
        pixels, (*lower, *scale), regional=regional, woodland_profile=woodland_profile,
        crown_side_ratio=crown_side_ratio,
    )
