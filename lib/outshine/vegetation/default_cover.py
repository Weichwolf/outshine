"""Procedural ground vegetation rooted on the solved surface."""

from dataclasses import dataclass
from math import cos, pi

import numpy as np
import shapely

from outshine.geometry.segment_crossings import line_margin_distance
from outshine.sources.tiles import covering_tiles
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.land_cover import COVER_PRIORITY, cover_material
from outshine.terrain.rock_support import rock_support
from outshine.terrain.surface_relief import indexed_boundary_distance
from outshine.vegetation.atlas import DESERT_BIOME
from outshine.vegetation.canopy_light import grass_light_response
from outshine.vegetation.meadow import (
    coarse_tuft,
    flowering_stalk,
    meadow_forb,
    meadow_tuft,
    short_tuft,
    tall_flowering_stalk,
)
from outshine.vegetation.observed_low import FORB_LEAVES, forb_clump
from outshine.vegetation.open_ground import (
    BASAL_TURF_REACH_M,
    BASAL_TURF_ROOTS_M2,
    BASAL_TURF_SCALE_SPAN,
    FULL_GEOMETRY_REACH_M,
    GRASS_COARSE_REACH_M,
    OPEN_GROUND_REACH_M,
    OPEN_GROUND_SCALE,
    OPEN_ROOTS_M2,
    SHORT_TUFT_FRACTION,
    WOODLAND_HERB_REACH_M,
    WOODLAND_HERB_ROOTS_M2,
    WOODLAND_HERB_SCALE,
    OpenGroundHabitat,
    basal_tuft,
    basal_turf_area_fraction,
    basal_turf_geometry_share,
    basal_turf_root_fraction,
    forb_detail_share,
    open_ground_geometry_share,
    open_ground_stature,
    sample_ground_field,
    tall_grass_tuft,
    woodland_herb_geometry_share,
    woodland_herb_light,
    woodland_herb_root_multipliers,
)
from outshine.vegetation.plant_sites import scatter_mesh, scatter_vertices, tile_sites
from outshine.vegetation.woodland_herbs import woodland_herb_template
from outshine.water.shore_grade import smoothstep

REACH_M = 54.0
CANDIDATE_ROOTS_M2 = 6.0
GROUND_MATERIALS = ("ground", "scrub", "grass", "meadow")
DRY_BIOMES = (2, 7, 12, DESERT_BIOME)
MESIC_BIOMES = (1, 4, 5, 6, 9, 11, 14)
TEMPERATE_SWARD_BIOMES = (4, 5, 8)
DRY_GRASS_ABUNDANCE = 0.64
MESIC_GRASS_ABUNDANCE = 0.88
OPEN_CODES = {"grass": 30, "meadow": 30, "scrub": 20}


def ground_detail_route(path):
    if path is None:
        return None
    xy = path[:, :2]
    return shapely.LineString(xy) if len(xy) > 1 else shapely.Point(xy[0])


def ground_detail_distance(xy, eye_xy, route):
    if route is None:
        return np.linalg.norm(xy - eye_xy, axis=1)
    return shapely.distance(shapely.points(xy), route)


def ground_geometry_share(distance):
    return smoothstep(np.clip((REACH_M - distance) / 31, 0, 1))


def open_ground_distance(horizontal, elevation, eye):
    return np.hypot(horizontal, np.where(np.isfinite(elevation), eye[2] - elevation, np.inf))


def open_grass_probability(codes, abundance):
    return abundance * np.select([codes == 30, codes == 20], [0.92, 0.51])


@dataclass(frozen=True)
class GroundVegetationPrior:
    """Version 1 fallback for cover, stature and seasonal colour."""

    grass: float
    unknown_grass: float
    moss: float
    straw: float
    stone_moisture: float
    sward: float = 0.0

    @classmethod
    def from_site(cls, latitude, time, biome, *, elevation_m=0.0):
        poleward = smoothstep(np.clip((abs(latitude) - 48) / 22, 0, 1))
        seasonal = smoothstep(np.clip((abs(latitude) - 22) / 24, 0, 1))
        alpine = smoothstep(np.clip((elevation_m - 1800) / 2400, 0, 1))
        offset = 6 if latitude < 0 else 0
        winter = (1 + cos(pi * (time.month - 1 - offset) / 6)) / 2
        if biome == DESERT_BIOME:
            return cls(0.14, 0.0, 0.019, 0.82, 0.14)
        if biome in DRY_BIOMES:
            return cls(
                DRY_GRASS_ABUNDANCE, 0.039 * (1 - alpine), 0.085,
                0.40 + 0.28 * seasonal * winter, 0.42,
            )
        stone_moisture = 0.84 if biome in MESIC_BIOMES else 0.54
        abundance = MESIC_GRASS_ABUNDANCE - 0.64 * poleward
        sward = 0.0
        if biome in TEMPERATE_SWARD_BIOMES:
            sward = smoothstep(np.clip(
                (abundance - DRY_GRASS_ABUNDANCE) / (MESIC_GRASS_ABUNDANCE - DRY_GRASS_ABUNDANCE),
                0, 1,
            ))
        return cls(
            abundance,
            0.075 * (1 - max(poleward, alpine)),
            0.26 - 0.14 * poleward,
            0.16 + 0.56 * seasonal * winter,
            stone_moisture,
            sward,
        )


def ground_codes(source, regional, xy, footprint, *, woodland_openings=None):
    codes = np.zeros(len(xy), dtype=np.uint8)
    if regional is not None:
        lon, lat = regional.coordinates(xy)
        codes, _ = regional.atlas.land_cells(lat, lon)

    overlays = []
    boundary = footprint.envelope
    for layer, geometry, tags in source.features:
        if layer in ("landcover", "landuse") and geometry.intersects(boundary):
            name = cover_material(layer, tags)
            if name is not None:
                overlays.append((name, geometry))
    openings = (
        None if woodland_openings is None else shapely.intersects_xy(woodland_openings, *xy.T)
    )
    for name, geometry in sorted(overlays, key=lambda row: COVER_PRIORITY[row[0]]):
        selected = shapely.intersects_xy(geometry, *xy.T)
        if name == "wood" and openings is not None:
            selected &= ~openings
        codes[selected] = OPEN_CODES.get(name, 255)
    return codes


def open_ground_sites(source, centre, reach, domain, seed, density):
    lon, lat = np.array([source.lon, source.lat]) + centre / source.metres
    lon = max((lon + 180) % 360 - 180, np.nextafter(-180.0, 0))
    tiles = covering_tiles(lat, lon, reach, 14)
    sites = list(tile_sites(
        source, centre, reach, seed, density=density,
        cell_size=3, footprint=domain, tiles=tiles,
    ))
    return tuple(np.concatenate(parts) for parts in zip(*sites, strict=True)) if sites else None


def fitted_tufts(domain, xy, turn, scale, vertices, candidates, *, room=None):
    """Keep the rotated crown and its root strictly inside the planting surface."""
    radius = np.linalg.norm(vertices[:, :2], axis=1).max()
    # Sites already lie inside the domain. Only test individual outlines
    # where the bounding circle reaches a reservation or a support edge.
    limit = radius * scale
    if room is None:
        room = line_margin_distance(domain.boundary, xy, limit)
    indices = np.flatnonzero((room <= limit) & candidates)
    if not len(indices):
        return candidates
    outline = shapely.MultiPoint(np.vstack((vertices[:, :2], [0., 0.]))).convex_hull
    footprints = shapely.polygons(scatter_vertices(
        shapely.get_coordinates(outline), xy[indices], turn[indices], scale[indices],
    ))
    shapely.prepare(domain)
    fitted = candidates.copy()
    fitted[indices] = shapely.contains_properly(domain, footprints)
    return fitted


def basal_turf_batches(habitat, eye, route, centre, reach, support, exclude, snow_depth_m, *, scatter=None):
    scatter = scatter or scatter_mesh
    heights_at, domain = support
    footprint = domain
    if route is not None:
        # Pad the polygonal corridor so it contains the exact distance fade.
        footprint = domain.intersection(route.buffer(BASAL_TURF_REACH_M + 0.1, quad_segs=8))
    sites = open_ground_sites(
        habitat.source, centre, reach, footprint, habitat.seed ^ 0x34FC, BASAL_TURF_ROOTS_M2,
    )
    if sites is None:
        return
    xy, marks = sites
    horizontal = ground_detail_distance(xy, eye[:2], route)
    possible = marks[:, 2] < basal_turf_geometry_share(horizontal, snow_depth_m)
    xy, marks = xy[possible], marks[possible]
    if not len(xy):
        return
    sample = sample_ground_field(habitat, xy)
    distance = open_ground_distance(horizontal[possible], sample.elevation, eye)
    density = basal_turf_root_fraction(sample)
    kept = marks[:, 2] < density * basal_turf_geometry_share(distance, snow_depth_m)
    kept[kept] = ~exclude(xy[kept])
    xy, marks, straw_share = xy[kept], marks[kept], sample.straw[kept]
    if not len(xy):
        return
    height = heights_at(xy)
    geometry = basal_tuft()
    vertices, _ = geometry
    established_scale = 1 + BASAL_TURF_SCALE_SPAN * (marks[:, 1] - 0.5)
    scale = established_scale * np.sqrt(basal_turf_area_fraction(straw_share))
    planted = np.isfinite(height) & (vertices[:, 2].max() * scale > snow_depth_m)
    turn = marks[:, 0] * 2 * np.pi
    planted = fitted_tufts(domain, xy, turn, established_scale, vertices, planted)
    anchors = np.column_stack((xy, height - snow_depth_m))
    straw = np.mod(11 * marks[:, 0], 1) < straw_share
    for name, tone in (("grass blades", ~straw), ("steppe straw blades", straw)):
        group = planted & tone
        if group.any():
            yield name, *scatter(geometry, anchors[group], turn[group], scale[group])


def _lit_sites(habitat, xy, ranks, share, *, woodland):
    """Reject roots above the light-limited density before terrain and climate probes."""
    rows = np.flatnonzero(ranks < share)
    openness = None
    if len(rows) and type(habitat) is OpenGroundHabitat and habitat.canopy_light is not None:
        openness = np.broadcast_to(habitat.canopy_light(xy[rows]), rows.shape)
        # The horizontal fade bounds the 3D fade. Rooting, growth and all
        # remaining density factors can only reduce light-limited cover.
        limit = woodland_herb_light(openness) if woodland else grass_light_response(openness)[0]
        keep = ranks[rows] < share[rows] * limit
        rows, openness = rows[keep], openness[keep]
    return rows, openness


def woodland_herb_batches(habitat, eye, route, centre, reach, support, exclude, *, scatter=None):
    scatter = scatter or scatter_mesh
    heights_at, domain = support
    footprint = domain
    if route is not None:
        footprint = domain.intersection(route.buffer(WOODLAND_HERB_REACH_M + 0.1, quad_segs=8))
    multipliers = woodland_herb_root_multipliers()
    base = open_ground_sites(
        habitat.source, centre, reach, footprint, habitat.seed ^ 0x42CF, WOODLAND_HERB_ROOTS_M2,
    )
    extra_rates = np.maximum(multipliers - 1, 0)
    extra_max = extra_rates.max()
    extra = None
    if extra_max > 0 and not footprint.is_empty:
        extra = open_ground_sites(
            habitat.source, centre, reach, footprint, habitat.seed ^ 0x6E31, WOODLAND_HERB_ROOTS_M2 * extra_max,
        )
    streams = [(sites, flag) for sites, flag in ((base, False), (extra, True)) if sites is not None]
    if not streams:
        return
    xy = np.concatenate([sites[0] for sites, _ in streams])
    marks = np.concatenate([sites[1] for sites, _ in streams])
    supplemental = np.concatenate([np.full(len(sites[0]), flag) for sites, flag in streams])
    horizontal = ground_detail_distance(xy, eye[:2], route)
    possible, openness = _lit_sites(
        habitat, xy, marks[:, 2], woodland_herb_geometry_share(horizontal), woodland=True,
    )
    xy, marks, supplemental = xy[possible], marks[possible], supplemental[possible]
    if not len(xy):
        return
    sample = sample_ground_field(habitat, xy, openness=openness)
    distance = open_ground_distance(horizontal[possible], sample.elevation, eye)
    planted = marks[:, 2] < sample.woodland_herbs * woodland_herb_geometry_share(distance)
    form = np.zeros(len(xy), dtype=int)
    if sample.woodland_herb_mix is None:
        planted &= ~supplemental
    else:
        # Independent candidate streams keep the fallback anchors and let
        # smaller forms carry their cover share with more roots.
        weights = sample.woodland_herb_mix * np.minimum(multipliers, 1)
        if supplemental.any():
            weights[supplemental] = sample.woodland_herb_mix[supplemental] * (extra_rates / extra_max)
        rank = np.remainder(64.0 * marks[:, 0], 1.0)
        form = np.sum(rank[:, None] >= np.cumsum(weights, axis=1), axis=1)
        planted &= form < weights.shape[1]
    planted[planted] = ~exclude(xy[planted])
    if not planted.any():
        return
    xy, marks, form = xy[planted], marks[planted], form[planted]
    height = heights_at(xy)
    lo, hi = WOODLAND_HERB_SCALE
    scale = lo + (hi - lo) * marks[:, 1]
    positions = shapely.points(xy)
    for index in np.unique(form):
        parts, radius = woodland_herb_template(int(index))
        selected = np.flatnonzero((form == index) & np.isfinite(height))
        clear = ~shapely.dwithin(domain.boundary, positions[selected], radius * scale[selected])
        selected = selected[clear]
        if selected.size:
            anchors = np.column_stack((xy[selected], height[selected] - 0.009))
            yaw = 2 * np.pi * marks[selected, 0]
            for material, geometry in parts.items():
                yield material, *scatter(geometry, anchors, yaw, scale[selected])


def regional_grass_support(draws, eye, local_radius, ground, detail_path=None):
    """Keep only nearby regional soil panels after pavement and water partitioning."""
    path = eye[None, :2] if detail_path is None else detail_path[:, :2]
    margin = OPEN_GROUND_REACH_M + 1
    if np.abs(path).max() + margin <= local_radius:
        return None
    lo, hi = path.min(axis=0) - margin, path.max(axis=0) + margin
    parts = []
    for draw in draws:
        if draw.material not in (ground, "regional wood") or not len(draw.faces):
            continue
        vertices = np.asarray(draw.vertices)
        x, y = vertices[:, :2].T
        if x.max() < lo[0] or x.min() > hi[0] or y.max() < lo[1] or y.min() > hi[1]:
            continue
        outside = (abs(x) > local_radius) | (abs(y) > local_radius)
        if not outside.any():
            continue
        faces = np.asarray(draw.faces)
        if faces.shape[1] == 4:
            faces = terrain_triangles(faces)
        # Use triangle bounds so that large panels crossing the window survive.
        keep = outside[faces].any(axis=1)
        for coordinate, lower, upper in zip((x, y), lo, hi, strict=True):
            keep &= ~((coordinate < lower)[faces].all(axis=1) | (coordinate > upper)[faces].all(axis=1))
        if keep.any():
            parts.append(vertices[faces[keep]].reshape(-1, 3))
    if not parts:
        return None
    vertices = np.concatenate(parts)
    return vertices, np.arange(len(vertices), dtype=np.int32).reshape(-1, 3)


def _tuft_variation(marks):
    """Give each stature a full turn and each shape the same detail range."""
    # The high bits already select stature and shape. Use finer bits of
    # the same stable site marks without another random stream per root.
    phases = marks[:, :2] * 65536
    phases -= np.floor(phases)
    return phases[:, 0] * (2 * np.pi), phases[:, 1]


def grass_batches(
    habitat, surfaces, eye, blocked, exclude, *, snow_depth_m=0.0, detail_path=None, basal_turf=True,
    woodland=False, regional=None, scatter=None,
):
    """Fit each plant once, then emit either expanded meshes or template placements."""
    scatter = scatter or scatter_mesh
    source = habitat.source
    centre, path_radius = eye[:2], 0.0
    route = ground_detail_route(detail_path)
    if route is not None:
        path = detail_path[:, :2]
        centre = path.mean(axis=0)
        path_radius = np.linalg.norm(path - centre, axis=1).max()
    reach = OPEN_GROUND_REACH_M + path_radius
    materials = (*GROUND_MATERIALS, "forest floor") if woodland else GROUND_MATERIALS
    if regional is not None:
        # One candidate stream and one clearance domain avoid a bare seam
        # or duplicate roots where a tuft straddles the local window.
        surfaces = dict(surfaces, **{"regional soil": regional})
        materials = (*materials, "regional soil")
    # Each tuft reserves its own footprint against the route.
    support = rock_support(surfaces, centre, reach, blocked, materials=materials, route_margin_m=0.0)
    if support is None:
        return
    heights_at, domain = support
    if basal_turf and basal_turf_geometry_share(0.0, snow_depth_m) > 0:
        yield from basal_turf_batches(
            habitat, eye, route, centre, BASAL_TURF_REACH_M + path_radius, support, exclude, snow_depth_m,
            scatter=scatter,
        )
    if woodland and habitat.canopy_light is not None and habitat.snow_depth_m < 0.14:
        yield from woodland_herb_batches(
            habitat, eye, route, centre, WOODLAND_HERB_REACH_M + path_radius, support, exclude,
            scatter=scatter,
        )
    sites = open_ground_sites(source, centre, reach, domain, habitat.seed ^ 0xC773, OPEN_ROOTS_M2)
    if sites is None:
        return
    xy, marks = sites
    horizontal = ground_detail_distance(xy, eye[:2], route)
    possible, openness = _lit_sites(
        habitat, xy, marks[:, 2], open_ground_geometry_share(horizontal), woodland=False,
    )
    xy, marks = xy[possible], marks[possible]
    if not len(xy):
        return
    sample = sample_ground_field(habitat, xy, openness=openness)
    abundance, straw_share, herb_share = sample.abundance, sample.straw, sample.herbs
    tall_grass = np.broadcast_to(sample.tall_grass, abundance.shape)
    distance = open_ground_distance(horizontal[possible], sample.elevation, eye)
    kept = marks[:, 2] < abundance * open_ground_geometry_share(distance)
    kept[kept] = ~exclude(xy[kept])
    if not kept.any():
        return
    xy, marks, distance, straw_share, herb_share, abundance, tall_grass = (
        values[kept] for values in (xy, marks, distance, straw_share, herb_share, abundance, tall_grass)
    )
    height = heights_at(xy)
    kept = np.isfinite(height)
    if not kept.any():
        return
    xy, marks, distance, height, straw_share, herb_share, abundance, tall_grass = (
        values[kept] for values in (xy, marks, distance, height, straw_share, herb_share, abundance, tall_grass)
    )
    # A lower bound suffices to accept small crowns. Larger crowns still
    # receive the full rotated footprint test, even outside the query band.
    reach = 1.0
    room = np.minimum(indexed_boundary_distance(domain.boundary)(xy, reach), reach)
    variants = np.floor(marks[:, 1] * 3).astype(int)
    lo, hi = OPEN_GROUND_SCALE
    scale = lo + (hi - lo) * np.mod(marks[:, 0] * 11, 1)
    scale *= open_ground_stature(abundance)
    anchors = np.column_stack((xy, height - snow_depth_m))
    turn, detail = _tuft_variation(marks)
    straw = np.mod(marks[:, 1] * 17, 1) < straw_share
    herbs = np.mod(marks[:, 0] * 31, 1) < herb_share
    short = marks[:, 0] < SHORT_TUFT_FRACTION
    detailed_herbs = np.mod(marks[:, 1] * 37, 1) < forb_detail_share(distance)
    tall_grass = (np.mod(marks[:, 1] * 29, 1) < tall_grass) & ~herbs
    blooms = herbs & (np.mod(marks[:, 0] * 23, 1) < 0.22 * (1 - straw_share))
    blooms &= distance < 14 + 6 * np.mod(marks[:, 1] * 13, 1)
    flat = distance > FULL_GEOMETRY_REACH_M
    start, end = GRASS_COARSE_REACH_M
    coarse = distance > start + (end - start) * detail
    ordinary = ~tall_grass & ~herbs

    def reserve(selected, *shapes):
        # Widened distant blades can extend past the detailed crown. Reserve
        # their combined outline once, before selecting detail or straw colour.
        if not selected.any():
            return selected
        vertices = np.concatenate([points for points, _ in shapes])
        return fitted_tufts(domain, xy, turn, scale, vertices, selected, room=room)

    low = ordinary & short
    for variant in np.unique(variants[low]):
        selected = low & (variants == variant)
        fitted = reserve(selected, short_tuft(int(variant)), coarse_tuft())
        low[selected] = fitted[selected]
    high = reserve(ordinary & ~short, *meadow_tuft(True)[:2], coarse_tuft(True))
    tall_grass = reserve(tall_grass, tall_grass_tuft(False), tall_grass_tuft(True))
    stalks = straw & high & (marks[:, 1] < 0.17) & ~flat

    def blades(selected, shape):
        selected = selected & (shape[0][:, 2].max() * scale > snow_depth_m)
        for name, tone in (("grass blades", ~straw), ("steppe straw blades", straw)):
            group = selected & tone
            if group.any():
                yield name, *scatter(shape, anchors[group], turn[group], scale[group])

    yield from blades(coarse & low, coarse_tuft())
    yield from blades(coarse & high, coarse_tuft(True))
    yield from blades(~coarse & high & flat, meadow_tuft(True)[1])
    yield from blades(high & ~flat, meadow_tuft(True)[0])
    yield from blades(coarse & tall_grass, tall_grass_tuft(True))
    yield from blades(~coarse & tall_grass, tall_grass_tuft(False))
    for variant in np.unique(variants[low & ~coarse]):
        yield from blades(low & ~coarse & (variants == variant), short_tuft(int(variant)))
    for short_form in (True, False):
        stature = herbs & (short == short_form)
        for variant in np.unique(variants[stature]):
            rosettes = stature & (variants == variant)
            # Reserve the same outline at both resolutions beside paths and water.
            fine = forb_clump(short_form, int(variant), detailed=True)
            fitted = fitted_tufts(domain, xy, turn, scale, fine[0], rosettes, room=room)
            # A flowering stem supplements the basal leaves at the same root.
            blooms[rosettes] &= fitted[rosettes]
            fitted = fitted & (fine[0][:, 2].max() * scale > snow_depth_m)
            for detailed in (True, False):
                group = fitted & (detailed_herbs == detailed)
                if group.any():
                    shape = fine if detailed else forb_clump(short_form, int(variant))
                    yield FORB_LEAVES, *scatter(shape, anchors[group], turn[group], scale[group])
    tall_stalks = tall_grass & ~coarse & (np.mod(marks[:, 0] * 19, 1) < 0.16 + 0.26 * straw_share)
    seasonal_shapes = (
        (stalks, flowering_stalk),
        (tall_stalks, tall_flowering_stalk),
        (blooms & (marks[:, 1] < 0.68), lambda: meadow_forb(False)),
        (blooms & (marks[:, 1] >= 0.68), lambda: meadow_forb(True)),
    )
    for group, meshes in seasonal_shapes:
        if not group.any():
            continue
        products = meshes()
        vertices = np.concatenate([points for points, _ in products.values()])
        group &= vertices[:, 2].max() * scale > snow_depth_m
        group = fitted_tufts(domain, xy, turn, scale, vertices, group, room=room)
        if group.any():
            for name, shape in products.items():
                yield name, *scatter(shape, anchors[group], turn[group], scale[group])
