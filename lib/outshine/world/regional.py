"""Georeferenced medium-distance relief built from pinned vector tiles and DEM."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
from itertools import chain, groupby, islice, pairwise

import numpy as np
import shapely
from PIL import Image, ImageDraw
from scipy.interpolate import RegularGridInterpolator
from shapely.geometry import box

from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.transport.bridge_approach import (
    APPROACH_SEARCH,
    bridge_approaches,
    earthwork_meshes,
)
from outshine.architecture.transport.bridge_contacts import bank_cuts
from outshine.architecture.transport.bridges import (
    cap_mesh,
    draw_water_crossings,
    owns_crossing_outline,
    plan_water_crossings,
)
from outshine.architecture.transport.viaducts import elevated_outline
from outshine.architecture.transport.walk_wall_guards import draw_bank_guards
from outshine.geometry.mesh_buffers import (
    GrowingMeshBuffers,
    MeshBuffers,
    SurfaceDraw,
    cap_coordinates,
    combine_meshes,
    compact_mesh,
    face_polygons,
    index_triangles,
)
from outshine.geometry.mesh_cache import read_surface, store_surface
from outshine.sources.elevation import Elevation, dem_longitude
from outshine.sources.tile_rings import TileRings
from outshine.sources.tiles import (
    acquire,
    covering_tiles,
    decode_vector,
    tile_source,
)
from outshine.sources.vector_geometry import (
    metric_polygons,
    metric_tile_features,
    tile_rect,
)
from outshine.terrain.bedrock_face import (
    ROCK_FACE_CONTACT_M,
    rock_face_exposure,
    rock_face_recess,
)
from outshine.terrain.coastal_granite import COASTAL_GRANITE_SURFACES
from outshine.terrain.forest_roadside import (
    SHOULDER_WIDTH_M,
    pavement_margin_breaks,
    roadside_bands,
    shoulder_breaks,
)
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    ROUTE_MATERIALS,
    indexed_surface_elevations,
    metric_at_grade_features,
    terrain_triangles,
)
from outshine.terrain.horizon import view_sector
from outshine.terrain.land_cover import (
    COVER_LAYERS,
    COVER_PRIORITY,
    PARCEL_SURFACES,
    paint_cover,
)
from outshine.terrain.lattice import boundary_stations, terrain_grid, terrain_height
from outshine.terrain.mineral_surfaces import SALT_ROAD_SURFACE
from outshine.terrain.regional_cover import (
    REGIONAL_CODES,
    REGIONAL_GROUND,
    REGIONAL_LAND,
    WoodlandCover,
    mapped_cover_features,
    regional_cover_footprints,
)
from outshine.terrain.regional_incision import (
    ReliefObstacles,
    protect_regional_relief,
    regional_hillslope_relief,
    reserved_points,
)
from outshine.terrain.regional_tessellation import (
    EDGE_TARGET_PX,
    block_distances,
    compact_grid,
    refine_regional_triangles,
    stitch_tile_edges,
)
from outshine.terrain.salt_tracks import salt_road_wear
from outshine.terrain.surface_partition import (
    bank_obstacles,
    clipped_routes,
    partition_tile,
    relief_reservation,
    repaired_footprints,
    route_footprints,
    tile_reservation,
)
from outshine.terrain.window_join import join_ground_boundaries
from outshine.vegetation.camelthorn import (
    CamelthornStand,
    camelthorn_stands,
    regional_camelthorn,
)
from outshine.vegetation.coastal_scrub import coastal_woodland_stand
from outshine.vegetation.eucalypt import EUCALYPT_PROFILE, eucalypt_sites
from outshine.vegetation.mangroves import MANGROVE_PROFILE, mangrove_sites
from outshine.vegetation.mountain_birch import birch_sites
from outshine.vegetation.plants.betula.pubescens import BIRCH_PROFILE
from outshine.vegetation.plants.sequoia.sempervirens import REDWOOD_PROFILE
from outshine.vegetation.redwood import redwood_sites
from outshine.vegetation.regional_canopy import (
    StandRows,
    rooted_crowns,
    woodland_crown_reach,
)
from outshine.vegetation.river_park_trees import riverside_verges, verge_tree_sites
from outshine.vegetation.sparse_canopy import regional_sparse_crowns
from outshine.vegetation.wood_pasture import WOOD_PASTURE_PROFILE, pasture_sites
from outshine.vegetation.woodland_placement import habitat, regional_woodland
from outshine.water.connected_water import is_water_control
from outshine.water.shore_grade import (
    SHORE_QUERY_M,
    SHORE_REACH_M,
    ShoreProtection,
    bank_reservations,
    bank_walks,
    join_revetments,
    paved_revetments,
    shore_grade,
    smoothstep,
)
from outshine.water.shore_mesh import (
    RegionalBanks,
    water_stage_contacts,
)
from outshine.water.water_bed import bed_contact_height
from outshine.water.water_surface import WaterBody, clipped_water, project_still_caps
from outshine.world.regional_cache import surface_key
from outshine.world.regional_detail import building_shells


@dataclass
class RegionalTransport:
    receipts: list
    dem: Elevation
    nearby: dict
    approaches: list
    crossings: list
    elevated: set
    water: shapely.Geometry
    bridges: MeshBuffers = field(default_factory=MeshBuffers)
    surface_layers: dict = field(default_factory=dict)
    water_layers: dict = field(default_factory=dict)

    def build_bridges(self, source, water_plan):
        if not self.crossings:
            return
        area = shapely.union_all([crossing.footprint for crossing in self.crossings])
        terrain = partial(regional_ground_height, source, self.dem)
        self.bridges = MeshBuffers()
        draw_water_crossings(
            self.bridges,
            self.crossings,
            self.water,
            terrain,
            self.approaches,
            footing_height=bed_contact_height(source, water_plan, area, terrain),
        )


@dataclass(frozen=True)
class RegionalStands:
    woodland: tuple[np.ndarray, np.ndarray]
    riverside: tuple[np.ndarray, np.ndarray]
    verges: shapely.Geometry
    redwoods: tuple[np.ndarray, np.ndarray] | None = None
    mangroves: tuple[np.ndarray, np.ndarray] | None = None
    birches: tuple[np.ndarray, np.ndarray] | None = None
    camelthorns: tuple[CamelthornStand, ...] = ()
    eucalypts: tuple[np.ndarray, np.ndarray] | None = None
    wood_pasture: tuple[np.ndarray, np.ndarray] | None = None


@dataclass(frozen=True)
class StandSources:
    reach: float
    extent: shapely.Geometry
    receipts: list
    features: list


def partition_bank_cover(parts, names, cover, *, cache=None, adaptive=False):
    """Node land-cover cuts on fitted banks and their at-grade route edges together."""
    natural = REGIONAL_CODES["regional soil"]
    by_name = {name: i for i, name in enumerate(names)}
    # A short road cut can reference only a few stations of an entire tile.
    meshes = [
        compact_mesh(v, f) if len(v) > f.size else (v, f) for _, v, f in parts
    ]
    # The bank cut needs shared edge IDs, independent of coordinate order.
    vertices, faces = index_triangles(*combine_meshes(meshes), sorted_rows=False)
    base = np.concatenate([
        np.full(len(faces), natural if name in REGIONAL_GROUND else by_name[name], dtype=int)
        for name, _, faces in parts
    ])
    for name, points, triangles in partition_tile(
        vertices, faces, base, names, cover, cover_base=natural, cache=cache, adaptive=adaptive,
    ):
        if points is vertices:
            points, triangles = compact_mesh(vertices, triangles)
        yield name, points, triangles


def batch_regional_water(products):
    """Join consecutive water draws after fitting each basin and its boundary."""
    def water_corners(row):
        return row[2].shape[1] if row[0] == "regional water" else None

    for corners, group in groupby(products, water_corners):
        if corners is None:
            yield from group
            continue
        meshes = [(vertices, faces) for _, vertices, faces in group]
        mesh = meshes[0] if len(meshes) == 1 else combine_meshes(meshes)
        yield "regional water", *mesh


def _compact_decks(products):
    # A few deck faces can retain a whole tile through caching and upload.
    for i, (name, vertices, faces) in enumerate(products):
        if name == "regional deck" and len(vertices) > faces.size:
            products[i] = name, *compact_mesh(vertices, faces, copy=False)


def join_regional_tiles(tiles):
    """Share the rim stations introduced by independent fitted tile cuts."""
    boundaries = []
    for _, tile in tiles:
        west, south, east, north = tile.bounds
        boundaries.append((
            (0, west, south, north, -1), (0, east, south, north, -1),
            (1, south, west, east, -1), (1, north, west, east, -1),
        ))
    occurrences = Counter(chain.from_iterable(boundaries))
    materials = REGIONAL_GROUND | set(ROUTE_MATERIALS) | {SALT_ROAD_SURFACE}
    draws, rims = [], []
    for (products, _), borders in zip(tiles, boundaries, strict=True):
        shared = tuple(edge for edge in borders if occurrences[edge] > 1)
        for name, vertices, faces in products:
            draws.append(SurfaceDraw(name, vertices, faces))
            rims.append(shared if name in materials else ())
    joined = join_ground_boundaries(draws, rims)
    for products, tile in tiles:
        yield [
            (draw.material, draw.vertices, draw.faces)
            for draw in islice(joined, len(products))
        ], tile


def join_horizon_ground(regions, covered, horizon):
    """Use the fitted regional rim as the height and station source for the horizon."""
    borders = []
    domain = shapely.orient_polygons(covered.simplify(0))
    for ring in shapely.get_rings(shapely.get_parts(domain)):
        xy = shapely.get_coordinates(ring)
        for a, b in pairwise(xy):
            axis = int(a[1] == b[1])
            along = 1 - axis
            low, high = sorted((a[along], b[along]))
            inward = b[0] - a[0] if axis else a[1] - b[1]
            borders.append((axis, a[axis], low, high, 1 if inward > 0 else -1))
    materials = REGIONAL_GROUND | set(ROUTE_MATERIALS) | {SALT_ROAD_SURFACE}
    draws, rims = [], []
    for products, tile in regions:
        tile_rims = borders
        if not tile.is_empty:
            bounds = np.asarray(tile.bounds).reshape(2, 2)
            tile_rims = [
                edge for edge in borders
                if bounds[0, edge[0]] <= edge[1] <= bounds[1, edge[0]]
                and bounds[0, 1 - edge[0]] < edge[3]
                and edge[2] < bounds[1, 1 - edge[0]]
            ]
        for name, points, faces in products:
            draws.append(SurfaceDraw(name, points, faces))
            rims.append(tile_rims if name in materials else ())
    draws.append(SurfaceDraw("distant terrain", *horizon))
    rims.append(borders)
    joined = join_ground_boundaries(draws, rims, fit_adjacent=True)
    regions = [
        ([(d.material, d.vertices, d.faces) for d in islice(joined, len(products))], tile)
        for products, tile in regions
    ]
    distant = next(joined)
    return regions, (distant.vertices, distant.faces)


def regional_grid_size(bounds, focal):
    # Nested grids let the coarser side inherit the fine boundary exactly.
    west, south, east, north = bounds
    distance = np.hypot(max(west, -east, 0), max(south, -north, 0))
    desired = (east - west) * focal / (2 * max(distance, 500))
    return 64 * 2 ** np.searchsorted((96, 192), desired, side="right").item()


def regional_tile_grid(source, tile_id, bounds, focal):
    zoom, x, y = tile_id
    directions = ((-1, 0), (0, 1), (1, 0), (0, -1))
    raw = {(x, y): regional_grid_size(bounds, focal)}

    def grid_size(i, j):
        if not (0 <= i < 1 << zoom and 0 <= j < 1 << zoom):
            return 0
        if (i, j) not in raw:
            nw, se = tile_rect(source, (zoom, i, j))
            raw[i, j] = regional_grid_size((nw[0], se[1], se[0], nw[1]), focal)
        return raw[i, j]

    def balanced_size(i, j):
        own = grid_size(i, j)
        if own != 64:
            return own
        # A 64-cell tile alongside a 256-cell tile needs the intermediate level.
        return max(own, max(grid_size(i + dx, j + dy) for dx, dy in directions) // 2)

    size = balanced_size(x, y)
    edges = []
    for column, (dx, dy) in enumerate(directions):
        axis = column % 2
        side = bounds[column]
        along = 1 - axis
        edge_size = max(size, balanced_size(x + dx, y + dy))
        stations = np.linspace(bounds[along], bounds[along + 2], edge_size + 1)
        edges.append((column, axis, side, stations))
    return size, edges


def _grid_heights(xy, size, shared_edges, sample):
    """Sample the interior and the four shared profiles in one terrain query."""
    if not shared_edges:
        return sample(xy.reshape(-1, 2)).reshape(xy.shape[:2]), []

    # The local cutout can insert extra rows and columns. Its edge vertices
    # must interpolate the same stations as the tile on the other side.
    interior = xy[1:-1, 1:-1]
    count = interior.size // 2
    points = np.empty((count + sum(len(stations) for *_, stations in shared_edges), 2))
    points[:count].reshape(interior.shape)[:] = interior
    profiles = []
    start = count
    for _, axis, side, stations in shared_edges:
        span = slice(start, start + len(stations))
        profiles.append(span)
        points[span, axis] = side
        points[span, 1 - axis] = stations
        start = span.stop

    values = sample(points)
    z = np.empty(xy.shape[:2], dtype=values.dtype)
    z[1:-1, 1:-1] = values[:count].reshape(interior.shape[:2])
    borders = (np.s_[:, 0], np.s_[-1, :], np.s_[:, -1], np.s_[0, :])
    tile_edges = []
    for edge, span in zip(shared_edges, profiles, strict=True):
        column, axis, side, stations = edge
        heights = values[span]
        border = borders[column]
        z[border] = np.interp(xy[border][:, 1 - axis], stations, heights)
        if len(stations) > size + 1:
            tile_edges.append((*edge, heights))
    return z, tile_edges


def regional_marsh_features(source, transport, reach):
    extent = box(-reach, -reach, reach, reach)
    receipts = {
        tuple(row["tile"]): row
        for row in (*source.receipts, *transport.receipts)
        if row["kind"] == "vector" and not row.get("missing")
    }
    layers = ("landcover", "landuse", "water", "building")
    for tile, receipt in sorted(receipts.items()):
        nw, se = tile_rect(source, tile)
        core = extent.intersection(box(nw[0], se[1], se[0], nw[1]))
        if core.is_empty:
            continue
        shapely.prepare(core)
        data = transport.nearby.get(receipt["url"])
        if data is None:
            data = decode_vector(receipt, layers=layers)
        if not any(
            feature["properties"].get("class") == "wetland"
            for feature in data.get("landcover", {}).get("features", ())
        ):
            continue
        for layer, geometry, tags in source.metric_features(receipt, layers, data):
            if geometry.geom_type.endswith("Polygon") and core.intersects(geometry):
                clipped = shapely.make_valid(geometry).intersection(core)
                if clipped.area > 0:
                    yield layer, clipped, tags


def regional_dem_sources(vector_tiles):
    side = 1 << 14
    tiles = {
        (12, ((x + i) % side) >> 2, (y + j) >> 2)
        for _, x, y in vector_tiles
        for i in (-1, 0, 1)
        for j in (-1, 0, 1)
        if 0 <= y + j < side
    }
    return [tile_source("elevation", tile) for tile in sorted(tiles)]


def regional_sources(
    source, place, snapshot, cache, fov, *, transport_domain=None, canopy_context_m=0.0, pins=None
):
    focal = 360 / np.tan(np.deg2rad(fov) / 2)
    reach = np.clip(12 * focal, 6000, 15000)
    sector = view_sector(place, focal, reach)
    canopy_context = box(-canopy_context_m, -canopy_context_m, canopy_context_m, canopy_context_m)
    tiles = []
    canopy_tiles = []
    for t in covering_tiles(source.lat, source.lon, reach, 14):
        bounds = tile_rect(source, t)
        tile = box(*bounds.min(axis=0), *bounds.max(axis=0))
        url = tile_source("vector", t, snapshot)[2]
        eligible = pins is None or url in pins
        needs_transport = transport_domain is not None and transport_domain.intersects(tile)
        if sector.intersects(tile) or (eligible and needs_transport):
            tiles.append(t)
        elif eligible and canopy_context_m > 0 and canopy_context.intersects(tile):
            canopy_tiles.append(t)
    sources = [tile_source("vector", t, snapshot) for t in (*tiles, *canopy_tiles)]
    sources.extend(regional_dem_sources(tiles))
    sources.extend(
        spec for spec in regional_dem_sources(canopy_tiles)
        if pins is None or spec[2] in pins
    )
    sources = list(dict.fromkeys(sources))
    with ThreadPoolExecutor(max_workers=6) as workers:
        return list(workers.map(lambda s: acquire(s, cache, fetch=True), sources))


def skyline_source_specs(source, place, snapshot, focal, region):
    reach = place.get("skyline_range_m", 0)
    if not reach:
        return []
    owned = {tuple(row["tile"]) for row in region if row["kind"] == "vector"}
    sector = view_sector(place, focal, reach)
    tiles = []
    for tile in covering_tiles(source.lat, source.lon, reach, 14):
        if tile in owned:
            continue
        bounds = tile_rect(source, tile)
        if sector.intersects(box(*bounds.min(axis=0), *bounds.max(axis=0))):
            tiles.append(tile)
    return [
        tile_source("vector", tile, snapshot) for tile in tiles
    ] + regional_dem_sources(tiles)


def skyline_sources(source, place, snapshot, cache, focal, region, pins):
    specs = skyline_source_specs(source, place, snapshot, focal, region)
    known = {row["url"]: row for row in region}
    if pins is not None:
        for _, _, url in specs:
            if url not in pins:
                raise ValueError(f"Unpinned skyline source: {url}")

    def load(spec):
        return known.get(spec[2]) or acquire(spec, cache, fetch=True)

    with ThreadPoolExecutor(max_workers=6) as workers:
        return list(workers.map(load, specs))


def bridgehead_sources(source, spans, receipts, snapshot, cache, pins):
    known = {row["url"] for row in receipts}
    needed = set()
    for _, span in spans:
        for position in (span.origin, span.origin + span.length * span.direction):
            lon, lat = position / source.metres + [source.lon, source.lat]
            needed.update(covering_tiles(lat, lon, APPROACH_SEARCH, 14))
    vectors = []
    for tile in sorted(needed):
        _, x, y = tile
        vector = tile_source("vector", tile, snapshot)
        dem = tile_source("elevation", (12, x >> 2, y >> 2))[2]
        if vector[2] in known or (
            pins is not None and (vector[2] not in pins or dem not in pins)
        ):
            continue
        vectors.append(vector)
    elevations = regional_dem_sources(tile for _, tile, _ in vectors)
    nearby = []
    for kind, tile, url in [*elevations, *vectors]:
        if url in known or (pins is not None and url not in pins):
            continue
        receipt = acquire((kind, tile, url), cache, fetch=True)
        if pins is not None and receipt.get("sha256") != pins[url]:
            raise ValueError(f"Changed bridgehead source: {url}")
        nearby.append(receipt)
    return nearby


def paint(image, feature, extent, value, *, preserve_holes=False):
    geom = feature["geometry"]
    polygons = geom["coordinates"]
    if geom["type"] == "Polygon":
        polygons = [polygons]
    elif geom["type"] != "MultiPolygon":
        return
    draw = ImageDraw.Draw(image)
    factor = image.width / extent
    if isinstance(polygons, TileRings):
        if not preserve_holes:
            pixels = (polygons.xy * factor).astype(int).ravel().tolist()
            shells = np.zeros(len(polygons.rings) - 1, dtype=bool)
            shells[polygons.polygons[:-1]] = True
            start = 0
            for end, shell in zip((2 * polygons.rings[1:]).tolist(), shells, strict=True):
                draw.polygon(pixels[start:end], fill=value if shell else 0)
                start = end
            return
        polygons = polygons.coordinates()
    for poly in polygons:
        rings = [ring for ring in poly if len(ring) >= 3]
        if not rings:
            continue
        if preserve_holes:
            scaled = [(np.asarray(ring) * factor).astype(int) for ring in rings]
            paint_cover(image, scaled[0], scaled[1:], value)
        else:
            # Pillow accepts flat coordinates. Avoid a NumPy array and a
            # second conversion to Python tuples for every small building.
            for i, ring in enumerate(rings):
                pixels = [int(v * factor) for point in ring for v in point]
                draw.polygon(pixels, fill=value if i == 0 else 0)


def class_fields(data, size, elevated, detail, *, raster_cover=True, procedural_open=False):
    land, structures = Image.new("L", (size, size)), Image.new("F", (size, size))
    if raster_cover:
        for name, extent, feature in sorted(
            mapped_cover_features(data, procedural_open=procedural_open),
            key=lambda item: COVER_PRIORITY[item[0]],
        ):
            value = REGIONAL_CODES["regional wood" if name == "wood" else name]
            paint(land, feature, extent, value, preserve_holes=True)
    if group := data.get("transportation"):
        for feature in group["features"]:
            if (
                feature["properties"].get("class") == "bridge"
                and id(feature) not in elevated
            ):
                paint(land, feature, group["extent"], REGIONAL_CODES["regional deck"])
    if not detail and (group := data.get("building")):
        features = sorted(
            group["features"],
            key=lambda item: item["properties"].get("render_height", 0),
        )
        for feature in features:
            props = feature["properties"]
            height = props.get("render_height", 0)
            if height > 0 and not suppressed(props):
                paint(structures, feature, group["extent"], float(height))
    return np.asarray(land), np.asarray(structures)


def _seam_stations(stations, extra):
    extra = np.unique(extra)
    index = np.searchsorted(stations, extra)
    left = stations[np.maximum(0, index - 1)]
    right = stations[np.minimum(len(stations) - 1, index)]
    keep = np.minimum(abs(left - extra), abs(right - extra)) > 1e-6
    return np.sort(np.r_[stations, extra[keep]])


class TerrainSeam:
    def __init__(self, vertices, radius, banks):
        self.vertices = vertices
        east, north = boundary_stations(vertices, radius)
        self.bank_height = None
        if banks:
            triangles = np.concatenate(
                [mesh.vertices[mesh.triangles] for mesh in banks]
            )
            points = triangles.reshape(-1, 3)
            boundary = np.abs(np.abs(points[:, :2]) - radius) <= 1e-6
            east = _seam_stations(east, points[boundary[:, 1], 0])
            north = _seam_stations(north, points[boundary[:, 0], 1])
            self.bank_height = indexed_surface_elevations(
                (points, np.arange(len(points)).reshape(-1, 3))
            )
        self.stations = east, north

    def height(self, xy):
        z = terrain_height(self.vertices, xy)
        if self.bank_height is not None:
            banks = self.bank_height(xy)
            keep = np.isfinite(banks)
            z[keep] = banks[keep]
        return z

    def blend_retained_banks(self, vertices, radius, walls, regional_height):
        """Ease a difference in base elevation across the dry side of a retained seam."""
        xy = vertices[:, :2]
        foot = xy.clip(-radius, radius)
        distance = np.linalg.norm(xy - foot, axis=1)
        rows = np.flatnonzero((distance > 0) & (distance < SHORE_REACH_M))
        if not len(rows):
            return
        # Apply one correction to the pavement, wall crest and adjoining soil
        # before partitioning. Leave the fitted seam stations untouched.
        along = shapely.distance(shapely.points(foot[rows]), walls)
        nearby = along < 2 * SHORE_REACH_M
        rows = rows[nearby]
        if not len(rows):
            return
        weight = 1 - smoothstep(distance[rows] / SHORE_REACH_M)
        weight *= 1 - smoothstep(np.maximum(along[nearby] / SHORE_REACH_M - 1, 0))
        delta = self.height(foot[rows]) - regional_height(foot[rows])
        vertices[rows, 2] += weight * delta

    def join(self, vertices, triangles, labels, radius):
        """Insert fitted seam stations only into triangles that border the local surface."""
        xy = vertices[:, :2]
        on_seam = np.abs(xy).max(axis=1) == radius
        border = np.flatnonzero(np.count_nonzero(on_seam[triangles], axis=1) >= 2)
        boundary_triangles = triangles[border]
        replaced = np.zeros(len(triangles), dtype=bool)
        stations = []
        new_faces, parents = [], []
        next_vertex = len(vertices)
        for order in ((0, 1, 2), (1, 2, 0), (2, 0, 1)):
            a, b, opposite = boundary_triangles[:, order].T
            for along, values in enumerate(self.stations):
                across = 1 - along
                side = xy[a, across]
                aligned = (abs(side) == radius) & (side == xy[b, across])
                eligible = aligned & on_seam[a] & on_seam[b]
                for index in np.flatnonzero(eligible):
                    start, end = xy[[a[index], b[index]], along]
                    low, high = sorted((start, end))
                    lo = np.searchsorted(values, low + 1e-8, side="right")
                    hi = np.searchsorted(values, high - 1e-8, side="left")
                    if lo >= hi:
                        continue
                    points = np.full((hi - lo, 2), side[index])
                    points[:, along] = values[lo:hi] if start < end else values[lo:hi][::-1]
                    ids = np.r_[a[index], np.arange(next_vertex, next_vertex + len(points)), b[index]]
                    next_vertex += len(points)
                    stations.append(points)
                    new_faces.append(np.column_stack((
                        ids[:-1], ids[1:], np.full(len(points) + 1, opposite[index]),
                    )))
                    parent = border[index]
                    parents.extend([parent] * (len(points) + 1))
                    replaced[parent] = True
        if not stations:
            return vertices, triangles, labels
        inserted = np.concatenate(stations)
        vertices = np.vstack((vertices, np.column_stack((inserted, self.height(inserted)))))
        return (
            vertices,
            np.concatenate([triangles[~replaced], *new_faces]),
            np.r_[labels[~replaced], labels[parents]],
        )


def _tile_water(bodies, index, tile):
    """Keep the plan order and the full shore grading halo across tile seams."""
    if index is None:
        return bodies
    west, south, east, north = tile.bounds
    bounds = box(west - SHORE_QUERY_M, south - SHORE_QUERY_M, east + SHORE_QUERY_M, north + SHORE_QUERY_M)
    return tuple(bodies[i] for i in np.sort(index.query(bounds)))


def _wet_patch(vertices, triangles):
    """Dissolve uncut water triangles on the conforming regional grid."""
    if len(triangles) >= 128:
        start = triangles.ravel().astype(np.int64, copy=False)
        end = triangles[:, [1, 2, 0]].ravel()
        keys = np.minimum(start, end) * len(vertices) + np.maximum(start, end)
        order = keys.argsort()
        shared = np.diff(keys[order]) == 0
        rim = order[~(np.r_[False, shared] | np.r_[shared, False])]
        if len(rim) <= len(triangles):
            patch = _water_rings(vertices, start, end, rim)
            if patch is not None and patch.is_valid:
                return patch
    # Small or fragmented patches and ambiguous junctions use the full coverage.
    return shapely.coverage_union_all(face_polygons(vertices[triangles, :2]))


def _water_rings(vertices, start, end, rim):
    rim.sort()
    # A run of exposed edges within a triangle is reversed as one chain.
    adjacent = np.flatnonzero((np.diff(rim) == 1) & (rim[1:] % 3 != 0))
    if np.any(np.diff(adjacent) == 1):  # Isolated triangle with all three edges exposed.
        return None
    rim[adjacent], rim[adjacent + 1] = rim[adjacent + 1], rim[adjacent]
    # One incoming and one outgoing edge per vertex gives disjoint cycles.
    links = dict(zip(start[rim].tolist(), end[rim].tolist()))
    if len(links) != len(rim) or links.keys() != set(links.values()):
        return None
    rings = []
    for first in tuple(links):
        if first not in links:
            continue
        path = [first]
        while path[-1] in links:
            path.append(links.pop(path[-1]))
        # Match the coverage union's winding and first exposed station. The
        # starting vertex breaks ties in the constrained triangulation.
        rings.append(shapely.LinearRing(vertices[path[::-1], :2]))
    holes = shapely.is_ccw(rings)
    if not len(rings) or holes[0]:
        return None
    if holes[1:].all():
        return shapely.Polygon(rings[0], rings[1:])
    if not holes.any():
        return shapely.multipolygons(shapely.polygons(rings))
    return None


def _raster_buildings(height, ground, faces, outside):
    """Extrude distant roof cells and just their exposed wall edges."""
    mask = (height > 0) & outside
    cells = np.flatnonzero(mask)
    if not len(cells):
        return
    grid = faces.reshape(-1, 4)
    top = ground.take(grid.take(cells, axis=0), axis=0)
    a, b, c, d = top[:, :, 2].T
    z = (a + b + c + d) * 0.25 + height.take(cells)
    top[:, :, 2] = z[:, None]
    indices = np.arange(len(cells) * 4).reshape(-1, 4)
    yield "regional roofs", top.reshape(-1, 3), indices

    padded = np.pad(height, 1)
    neighbours = padded[1:-1, :-2], padded[2:, 1:-1], padded[1:-1, 2:], padded[:-2, 1:-1]
    elevations = np.empty(height.shape, dtype=z.dtype)
    elevations.ravel()[cells] = z
    for i, neighbour in enumerate(neighbours):
        use = np.flatnonzero(mask & (height > neighbour))
        if not len(use):
            continue
        j = (i + 1) % 4
        ends = grid.take(use, axis=0).take([i, j, j, i], axis=1)
        wall = ground.take(ends, axis=0)
        wall[:, :2, 2] = elevations.take(use)[:, None]
        wall[:, 2:, 2] += neighbour.take(use)[:, None]
        yield "regional walls", wall.reshape(-1, 3), indices[:len(use)]


def tile_surface(
    source,
    receipt,
    dem,
    focal,
    radius,
    data,
    elevated,
    approaches,
    seam=None,
    crossings=(),
    *,
    water_plan,
    water_index=None,
    stage_contacts=None,
    local_shore=None,
    woodland_prior=None,
    woodland_openings=None,
    floodplain_forest=None,
    sandstone_cliffs=None,
    coastal_granite=None,
    regional_incision=None,
    natural_terrain_relief=False,
    natural_substrate=None,
    terrain_projection=None,
    roadside_edges=None,
    salt_area=None,
    sand_area=None,
    procedural_open=False,
):
    woodland = woodland_prior if isinstance(woodland_prior, WoodlandCover) else WoodlandCover(woodland_prior)
    woodland_prior = woodland.prior
    tile_id = receipt["tile"]
    nw, se = tile_rect(source, tile_id)
    tile = box(nw[0], se[1], se[0], nw[1])
    d = tile.distance(shapely.Point(0, 0))
    size, shared_edges = regional_tile_grid(source, tile_id, tile.bounds, focal)
    detail = d < 2.5 * focal
    granite_relief = (
        detail and coastal_granite is not None and coastal_granite.habitat.intersects(tile)
    )
    land, height = class_fields(
        data, size, elevated, detail, raster_cover=not detail, procedural_open=procedural_open,
    )
    x = np.linspace(nw[0], se[0], size + 1)
    y = np.linspace(nw[1], se[1], size + 1)
    # Clip at the four local bounds. Insert intermediate stations along the
    # meeting edges after the regular cells have been built.
    local = box(-radius, -radius, radius, radius)
    use_seam = seam is not None and tile.intersects(local.boundary)
    if tile.intersects(local):
        edges = np.array([-radius, radius])
        xx = np.unique(np.r_[x, edges[(x[0] < edges) & (edges < x[-1])]])
        yy = np.unique(np.r_[y, edges[(y[-1] < edges) & (edges < y[0])]])[::-1]
    else:
        xx, yy = x, y
    xc = (xx[1:] + xx[:-1]) / 2
    yc = (yy[1:] + yy[:-1]) / 2
    ix = np.clip(np.searchsorted(x, xc) - 1, 0, size - 1)
    iy = np.clip(np.searchsorted(-y, -yc) - 1, 0, size - 1)
    land = land[np.ix_(iy, ix)]
    height = height[np.ix_(iy, ix)]
    if not detail and woodland_prior is not None and woodland_prior.intersects(tile):
        available = land == REGIONAL_CODES["regional soil"]
        if floodplain_forest is not None:
            available |= land == REGIONAL_CODES["wetland"]
        selected = shapely.contains_xy(woodland_prior, xc[None, :], yc[:, None])
        land[available & selected] = REGIONAL_CODES["regional wood"]
    if not detail and woodland_openings is not None and woodland_openings.intersects(tile):
        opening = shapely.contains_xy(woodland_openings, xc[None, :], yc[:, None])
        land[opening & (land == REGIONAL_CODES["regional wood"])] = REGIONAL_CODES["regional soil"]
    gx, gy = np.meshgrid(xx, yy)
    xy = np.stack((gx, gy), axis=-1)

    def terrain_height_at(points):
        lon, lat = (points / source.metres + [source.lon, source.lat]).T
        elevation = dem.sample(lat.clip(-85, 85), lon)
        if roads := getattr(source, "road_terrain", None):
            elevation = roads.grade_promenades(tuple(tile_id), lon, lat, elevation)
        return (
            elevation - source.datum
            - (points * points).sum(axis=1) / (2 * 6371000.0)
        )

    z, tile_edges = _grid_heights(xy, size, shared_edges, terrain_height_at)
    if use_seam:
        boundary = (np.abs(gx) <= radius) & (np.abs(gy) <= radius)
        boundary &= (np.abs(gx) == radius) | (np.abs(gy) == radius)
        z[boundary] = seam.height(xy[boundary])
    ground = np.dstack((xy, z)).reshape(-1, 3)
    side = len(xx)
    a = np.arange(len(ground)).reshape(gx.shape)[:-1, :-1]
    faces = np.stack((a, a + side, a + side + 1, a + 1), axis=-1)
    outside = (abs(xc)[None, :] >= radius) | (abs(yc)[:, None] >= radius)
    products = []
    names = (*REGIONAL_LAND, *ROUTE_MATERIALS)
    nearby_water = _tile_water(water_plan, water_index, tile)
    tile_water = dict(enumerate(clipped_water(nearby_water, tile.difference(local)), len(names)))
    if stage_contacts is None:
        stage_contacts = water_stage_contacts(water_plan, index=water_index)
    footprints = {i: footprint for i, (_, footprint) in tile_water.items()}

    @lru_cache(maxsize=1)
    def water_area():
        # Distant tiles can fit individual basins without a combined mask.
        return shapely.union_all([area for _, area in tile_water.values()])

    graded = {}
    salt_route = {}
    cache = getattr(source, "partition_cache", None)
    protected = shapely.Polygon()
    has_incision = regional_incision is not None and regional_incision.intersects(tile.bounds)
    has_hillslope_relief = natural_terrain_relief and detail
    rock_face = (
        rock_face_exposure(source, tile.bounds, natural_substrate)
        if natural_terrain_relief and natural_substrate is not None else None
    )
    tessellate = (has_hillslope_relief or rock_face is not None) and terrain_projection is not None
    needs_reservations = detail or has_incision or rock_face is not None
    neighborhood = tile.buffer(SHORE_REACH_M, quad_segs=2) if needs_reservations else tile
    routes = route_footprints(
        data.get("transportation", {}), nw, se, neighborhood, focal, sand_area=sand_area, cache=cache,
    ) if needs_reservations else {}
    shore_contacts = detail and any(body.footprint.intersects(neighborhood) for body in nearby_water)
    buildings = ()
    full_obstacles = shore_contacts or has_incision or has_hillslope_relief or granite_relief
    if full_obstacles or rock_face is not None:
        full_obstacles = full_obstacles or roadside_edges is not None
        buildings, _ = metric_polygons(data.get("building", {}), nw, se, lambda _: 1)
        if full_obstacles:
            buildings = repaired_footprints(buildings, cache=cache)
    if detail:
        adjoining = [a for a in approaches if tile.intersects(a.footprint)]
        earthworks = [(a, "road") for a in adjoining] + [
            (cut, "regional soil")
            for cut in bank_cuts(
                ground, faces, crossings, tile, approaches=adjoining, grid=(xx, yy, outside)
            )
        ]
        graded = dict(enumerate(earthworks, start=len(names) + len(tile_water)))
        footprints.update(
            {i: work.footprint.intersection(tile) for i, (work, _) in graded.items()}
        )
        footprints.update(enumerate(clipped_routes(routes, tile, cache=cache), len(REGIONAL_LAND)))
        if salt_area is not None and salt_area.intersects(tile):
            native_code = names.index("unpaved road")
            native = footprints[native_code]
            reserved = shapely.union_all((water_area(), *(work.footprint for work, _ in earthworks)))
            wear = salt_road_wear(
                metric_at_grade_features(data.get("transportation", {}), nw, se),
                native.difference(reserved), salt_area,
            )
            if wear is not None:
                footprints[native_code] = native.difference(wear.footprint)
                salt_code = len(names) + len(graded)
                footprints[salt_code] = wear.footprint
                salt_route = {salt_code: SALT_ROAD_SURFACE}
        if shore_contacts or granite_relief:
            obstacles = [
                *routes.values(),
                *(work.footprint for work, _ in earthworks),
                *buildings,
            ]
            if not granite_relief:
                water_shapes = water_index if water_index is not None else [body.footprint for body in water_plan]
                obstacles = bank_reservations(obstacles, water_shapes)
            # Only the clearance is needed for ordinary bank grading. Keep
            # a dissolved exclusion for rock refinement and small layouts.
            if not granite_relief and len(obstacles) >= 16 and not shapely.get_precision(obstacles).any():
                protected = ShoreProtection(bank_obstacles(obstacles, cache=cache), independent=True)
            else:
                protected = tile_reservation(
                    obstacles, cache=cache, grid_size=1e-6, areas_only=not granite_relief,
                )
    if has_incision or has_hillslope_relief or rock_face is not None:
        # A parent triangle crossing a reservation must keep the entire
        # fitted plane, even if the feature falls between its grid vertices.
        diagonal = np.hypot(np.diff(xx).max(), np.abs(np.diff(yy)).max())
        wet = water_area()

        def relief_obstacles(samples=None):
            lots = buildings
            if not full_obstacles:
                windows = None
                if samples is not None:
                    reach = np.nextafter(diagonal + ROCK_FACE_CONTACT_M, np.inf)
                    x, y = samples.T
                    windows = shapely.box(x - reach, y - reach, x + reach, y + reach)
                lots = repaired_footprints(lots, cache=cache, windows=windows)
            return wet, *routes.values(), *lots, *(work.footprint for work, _ in graded.values())

        @lru_cache(maxsize=1)
        def reservation():
            obstacles = relief_obstacles()
            indexed = ReliefObstacles.build(obstacles, diagonal, source=source)
            if indexed is not None:
                return indexed
            return tile_reservation(obstacles, cache=cache, margin=float(diagonal))

        def hillslope_displacement(points, gradient):
            return regional_hillslope_relief(
                source, points, gradient, spacing, reserve=reservation(),
                bounds=tile.bounds, local_radius=radius,
            )

        def face_displacement(points, height, *, sparse=False):
            elevation = height + (points * points).sum(axis=1) / (2 * 6371000.0)
            recess = rock_face_recess(source, points, elevation, rock_face)
            if sparse and np.count_nonzero(recess) <= 256:
                samples = points[recess != 0]
                protection = relief_reservation(
                    relief_obstacles(samples), samples, margin=float(diagonal),
                    fade=ROCK_FACE_CONTACT_M, cache=cache,
                )
            else:
                protection = reservation()
            return protect_regional_relief(
                points, recess, tile.bounds, radius, protection, ROCK_FACE_CONTACT_M,
            )

        if rock_face is not None:
            ground[:, 2] += face_displacement(
                ground[:, :2], ground[:, 2], sparse=not (has_incision or has_hillslope_relief),
            )
        if has_hillslope_relief:
            north, east = np.gradient(z, yy, xx)
            gradient = np.stack((east, north), axis=-1)
            spacing = max(x[1] - x[0], y[0] - y[1])
            ground[:, 2] += hillslope_displacement(ground[:, :2], gradient.reshape(-1, 2))
        if has_incision:
            ground[:, 2] += regional_incision.displacement(
                ground[:, :2], tile.bounds, radius, reservation(),
            )
    # The blend may extend across another vector tile before it reaches zero.
    near_bank = None
    if seam is not None and local_shore is not None and tile.distance(local.boundary) < SHORE_REACH_M:
        near_bank = local_shore.protection, local.boundary

    def retaining_height(points):
        lon, lat = (points / source.metres + [source.lon, source.lat]).T
        return dem.sample(lat, lon) - source.datum

    shore = shore_grade(
        nearby_water,
        tile,
        protected,
        neighbor=near_bank,
        retaining_height=retaining_height,
    )
    if detail and shore.contacts:
        walls = paved_revetments(shore, source, crossings, routes, terrain_height_at)
        if near_bank is not None:
            walls = join_revetments(walls, local_shore, local)
        shore = replace(shore, revetments=walls)
    bank_cover = {}
    if detail:
        domain = tile.difference(local)
        decks = outside & (land == REGIONAL_CODES["regional deck"])
        if decks.any():
            # These are intact cells of one rectilinear grid, including
            # inserted seam rows. Their shared edges already match exactly.
            deck_cells = face_polygons(ground[faces[decks], :2])
            domain = domain.difference(shapely.coverage_union_all(deck_cells))
        cover = regional_cover_footprints(
            data, nw, se, domain, woodland, woodland_openings,
            infer_floodplain_wood=floodplain_forest is not None,
            procedural_open=procedural_open,
        )
        # A land-cover edge can subdivide the bank but must interpolate the
        # fitted heights, including the nonlinear pullback to the shoreline.
        if shore.contacts:
            bank_cover = cover
        else:
            footprints.update(cover)
    # Use a conservative range from any eye in the local window. Camera
    # rotation and movement inside the window leave the grid unchanged.
    distance = d - np.sqrt(2.) * radius
    block_span = 2 * np.linalg.norm(se - nw) / size
    distant = not graded and block_span * focal <= EDGE_TARGET_PX * distance
    if (
        size >= 128 and terrain_projection is not None
        and (detail or (tile_water and distant)) and not granite_relief
        and rock_face is None and not has_incision
    ):
        if not distant:
            distance = block_distances(
                xx, yy, radius, focal, (work.footprint.bounds for work, _ in graded.values()),
            )
        fixed = (height != 0) | (land == REGIONAL_CODES["regional deck"])
        terrain, cells, labels = compact_grid(
            ground, faces, land, fixed, shore, distance, focal, tile_edges, outside=outside,
        )
    else:
        terrain, cells, labels = ground, faces[outside], land[outside]
        if tile_edges:
            terrain, cells, labels = stitch_tile_edges(terrain, cells, labels, tile_edges)
        elif tessellate or use_seam:
            cells, labels = terrain_triangles(cells), np.repeat(labels, 2)
    refined = False
    if tessellate:
        gradients_at = RegularGridInterpolator((yy, xx), gradient) if has_hillslope_relief else None

        def refined_height(points):
            height = terrain_height_at(points)
            if rock_face is not None:
                height += face_displacement(points, height)
            if gradients_at is not None:
                height += hillslope_displacement(points, gradients_at(points[:, ::-1]))
            if has_incision:
                height += regional_incision.displacement(points, tile.bounds, radius, reservation())
            return height

        def movable(points):
            limits = np.array(tile.bounds).reshape(2, 2)
            edge = np.minimum(points - limits[0], limits[1] - points).min(axis=1)
            allowed = (edge > 1e-6) & (np.abs(points).max(axis=1) > radius + 1e-6)
            # Refinement can move vertices between exposed rock samples.
            allowed &= ~reserved_points(reservation(), points)
            if shore.contacts:
                bank = tile_reservation(
                    shore.contacts, cache=cache, margin=float(SHORE_REACH_M + diagonal),
                )
                allowed &= ~shapely.intersects_xy(bank, *points.T)
            return allowed

        eligible = np.isin(labels, [REGIONAL_CODES[name] for name in REGIONAL_GROUND])
        original_count = len(terrain)
        terrain, cells, labels = refine_regional_triangles(
            terrain, cells, labels, eligible, refined_height, terrain_projection, movable=movable,
        )
        refined = len(terrain) > original_count
    if use_seam:
        terrain, cells, labels = seam.join(terrain, cells, labels, radius)
    if near_bank is not None and local_shore.revetments is not None:
        seam.blend_retained_banks(terrain, radius, local_shore.revetments, terrain_height_at)
    mesh_cache = getattr(source, "regional_cache", None)
    mesh_key = None
    if detail or tile_water:
        shore_parts = GrowingMeshBuffers()
        fitting = RegionalBanks(shore_parts, source, shore)
        wet_edges, patch_ends, still_caps = [], [], []

        def flush_banks():
            if still_caps:
                project_still_caps(source, still_caps)
                still_caps.clear()
            if wet_edges:
                edges = wet_edges[0] if len(wet_edges) == 1 else np.concatenate(wet_edges)
                fitting.walls(edges, patch_ends)
                wet_edges.clear()
                patch_ends.clear()

        banks = []
        seam_band = local.boundary.buffer(SHORE_REACH_M, quad_segs=2)
        seam_band = seam_band.intersection(tile.difference(local))
        breaks = shore.breaks(water_area(), seam_band) if detail and seam is not None and not seam_band.is_empty else []
        if roadside_edges is not None and detail and not routes["road"].is_empty:
            road = routes["road"]
            reserved = tile_reservation((
                water_area(), *buildings,
                *(area for name, area in routes.items() if name != "road"),
                *(work.footprint for work, _ in graded.values()),
            ), cache=cache)
            pavement, shoulder = roadside_bands(
                road, neighborhood, reserved, clip=tile.buffer(SHOULDER_WIDTH_M, quad_segs=2)
            )
            if not pavement.is_empty:
                roadside_edges[tile.bounds] = pavement, shoulder
                breaks.extend(pavement_margin_breaks(pavement, road))
            if not shoulder.is_empty:
                breaks.extend(shoulder_breaks(shoulder, neighborhood.difference(reserved), road))
        # Fitted terrain already includes the current view, local seam and
        # elevation data. Keep the inter-tile join and crown placement live.
        if (
            mesh_cache is not None and not salt_route
            and not granite_relief and sandstone_cliffs is None
        ):
            mesh_key = surface_key(
                source, dem, tile_id, radius, focal, data.get("building") if detail else None,
                terrain, cells, labels,
                footprints, bank_cover, breaks, shore, tile_water, stage_contacts, routes, crossings,
                graded=graded, detail=detail,
            )
            if mesh_key is not None:
                cached = read_surface(mesh_cache, mesh_key)
                if cached is not None:
                    _compact_decks(cached)
                    if not detail:
                        cached.extend(_raster_buildings(height, ground, faces, outside))
                    return cached, tile
        # A finished tile already contains the fitted cuts. Keep a second
        # cache of reusable cut runs only when view refinement split cells.
        # Without a finished mesh key the partition is still the only cache.
        adaptive = refined and mesh_key is not None
        cut_cache = cache if mesh_key is None or adaptive else None
        parts = partition_tile(
            terrain,
            cells,
            labels.astype(int, copy=False),
            dict(enumerate(names)) | {i: i for i in (*tile_water, *graded)} | salt_route,
            footprints,
            breaks=breaks, cache=cut_cache, adaptive=adaptive, regional=True,
        )
        for name, vertices, triangles in parts:
            if name in graded:
                work, material = graded[name]
                products.extend(earthwork_meshes(vertices, triangles, work, material))
            elif name in tile_water:
                # Reuse the partition's bank stations on both sides of the
                # waterline. A separately capped footprint forms T-junctions.
                body, _ = tile_water[name]
                stages = stage_contacts.get(id(body), ())
                if vertices is terrain:
                    # Uncut wet faces share the original grid exactly. Remove
                    # its interior edges while preserving the cut patch's rim.
                    patch = _wet_patch(vertices, triangles)
                    surface = cap_mesh(patch, partial(body.heights, source))
                else:
                    edges = vertices[triangles[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
                    wet_edges.append(edges)
                    patch_ends.append((patch_ends[-1] if patch_ends else 0) + len(edges))
                    xy, faces_at_water = compact_mesh(vertices[:, :2], triangles)
                    # Level changes need the projected cap immediately. Other
                    # still basins can share the bounded bank projection pass.
                    if type(body) is WaterBody and body.profile is None and not stages:
                        cap = np.empty((len(xy), 3))
                        cap[:, :2], cap[:, 2] = xy, body.level
                        still_caps.append(cap)
                    else:
                        cap = np.column_stack((xy, body.heights(source, xy)))
                    surface = cap, faces_at_water
                products.append(("regional water", *surface))
                # Bound the edge working set and preserve material order at stage walls.
                if stages or (patch_ends and patch_ends[-1] >= 65536):
                    flush_banks()
                if stages:
                    fitting.stage(surface, stages)
            elif shore.contacts and name in REGIONAL_GROUND:
                points, triangles = compact_mesh(vertices, triangles)
                fitted = fitting.ground(points)
                if bank_cover:
                    banks.append((name, fitted, triangles))
                else:
                    products.append((name, fitted, triangles))
            elif bank_cover and name in ROUTE_MATERIALS:
                banks.append((name, vertices, triangles))
            else:
                products.append((name, vertices, triangles))
        flush_banks()
        fitting.flush()
        if banks:
            products.extend(partition_bank_cover(
                banks, names, bank_cover, cache=cut_cache, adaptive=adaptive,
            ))
        if granite_relief:
            meshes = {
                index: (v, f) for index, (name, v, f) in enumerate(products)
                if name in COASTAL_GRANITE_SURFACES
            }
            refined = coastal_granite.refine(meshes, tile.difference(local), exclusion=protected)
            for index, mesh in refined.items():
                products[index] = products[index][0], *mesh
        if fitting.crests:
            walks = bank_walks(routes, fitting.crests)
            land = tile.difference(local).difference(water_area())
            draw_bank_guards(shore_parts, fitting.crests, walks, land, crossings)
        shore_parts.pack()
        products.extend((name, *mesh) for name, mesh in shore_parts.items())
    else:
        for i, name in enumerate(REGIONAL_LAND):
            mask = labels == i
            if mask.any():
                products.append((name, terrain, cells[mask]))
    surface_count = len(products)
    if not detail:
        products.extend(_raster_buildings(height, ground, faces, outside))
    if sandstone_cliffs is not None and sandstone_cliffs.habitat.intersects(tile):
        buildings, _ = metric_polygons(data.get("building", {}), nw, se, lambda _: 1)
        exclusion = shapely.union_all(shapely.make_valid(buildings))
        products = sandstone_cliffs.regional(products, tile, exclusion, shore)
    if detail and data.get("building"):
        ground_materials = REGIONAL_GROUND | set(ROUTE_MATERIALS) | {SALT_ROAD_SURFACE}
        fitted = [(v, f) for name, v, f in products if name in ground_materials]
        products.extend(
            building_shells(
                data,
                nw,
                se,
                source,
                dem,
                radius,
                focal,
                ground=fitted,
                tile_id=tile_id,
            )
        )
    _compact_decks(products)
    if mesh_key is not None:
        # The current grid already describes every distant roof and wall.
        # Keep only fitted surfaces and the detailed building shells on disk.
        store_surface(mesh_cache, mesh_key, products if detail else products[:surface_count])
    return products, tile


def regional_ground_height(source, dem, xy):
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    z, _ = dem.sample_with_zoom(
        np.clip(lat, -85.051128779, 85.051128779), dem_longitude(lon), allow_missing=True,
    )
    return z - source.datum - np.sum(xy * xy, axis=1) / (2 * 6371000.0)


def regional_transport(
    source,
    receipts,
    focal,
    radius,
    *,
    viaducts=(),
    local_crossings=(),
    local_approaches=(),
    connect_bridgeheads=None,
):
    dem = source.elevation(receipts)
    features, water_shapes, originals = [], [], []
    nearby = {}
    reach = 2.5 * focal

    def collect(row):
        if row["kind"] != "vector":
            return
        nw, se = tile_rect(source, row["tile"])
        data = nearby[row["url"]] = source.vector_layers(row, water_controls_only=True)
        for name in ("water", "transportation"):
            group = data.get(name)
            if not group:
                continue
            selected = []
            for f in group["features"]:
                props = f["properties"]
                if (
                    name == "transportation"
                    and props.get("brunnel") != "bridge"
                    and (
                        props.get("brunnel")
                        or props.get("class") not in ROAD_WIDTH
                        or props.get("class") == "path"
                        or props.get("layer", 0) != 0
                        or not f["geometry"]["type"].endswith("LineString")
                    )
                ):
                    continue
                selected.append(f)
            if not selected:
                continue
            for geom, f in metric_tile_features(selected, group["extent"], nw, se):
                props = f["properties"]
                if name == "water":
                    water_shapes.append(shapely.make_valid(geom))
                else:
                    if props.get("class") == "bridge":
                        layer = props.get("layer", 1)
                        if f.get("id") and "id" not in props:
                            props = props | {"id": f["id"]}
                        originals.append((id(f), geom, layer, props.get("id")))
                        if elevated_outline(geom, layer, viaducts):
                            continue
                    features.append((name, geom, props))

    for row in receipts:
        if row["kind"] != "vector":
            continue
        nw, se = tile_rect(source, row["tile"])
        if (
            box(*np.minimum(nw, se), *np.maximum(nw, se)).distance(shapely.Point(0, 0))
            <= reach
        ):
            collect(row)

    def terrain(xy):
        return regional_ground_height(source, dem, xy)

    water = shapely.union_all(water_shapes)
    crossings = list(
        plan_water_crossings(
            features,
            box(-reach, -reach, reach, reach),
            water,
            terrain,
            exclude=box(-radius, -radius, radius, radius),
            owned=local_crossings,
            profiles=getattr(source, "water_bridge_profiles", None),
        )
    )
    spans = [(crossing.footprint, crossing.span) for crossing in crossings]
    if connect_bridgeheads is not None:
        extra = connect_bridgeheads(spans, receipts)
        if extra:
            receipts = [*receipts, *extra]
            dem = source.elevation(receipts)
            for row in extra:
                collect(row)
            water = shapely.union_all(water_shapes)
    approaches = [
        *local_approaches,
        *bridge_approaches(spans, features, terrain, water),
    ]
    solved = {
        layer: shapely.union_all([c.footprint for c in crossings if c.layer == layer])
        for layer in {c.layer for c in crossings}
    }
    elevated = {
        k
        for k, g, l, outline_id in originals
        if (l in solved and solved[l].covers(g.representative_point()))
        or owns_crossing_outline(g, l, local_crossings, outline_id=outline_id)
        or elevated_outline(g, l, viaducts)
    }
    return RegionalTransport(
        receipts, dem, nearby, approaches, crossings, elevated, water
    )


SURFACE_LAYERS = ("building", "transportation", "landuse")


def stand_sources(source, transport, reach, dry_pan=None, *, complete_tiles=False):
    extent = box(-reach, -reach, reach, reach)
    if dry_pan is not None and dry_pan.standing_dead:
        extent = extent.union(dry_pan.footprint)
    shapely.prepare(extent)
    sources = {
        tuple(row["tile"]): row
        for row in (*source.receipts, *transport.receipts)
        if row["kind"] == "vector" and not row.get("missing")
    }
    development = getattr(source, "development_land_cover", True)
    cover = COVER_LAYERS if development else ("landuse",)
    layers = (*cover, "building", "water", "waterway", "transportation")
    receipts, features = [], []
    coverage = []
    for tile, receipt in sources.items():
        nw, se = tile_rect(source, tile)
        footprint = box(nw[0], se[1], se[0], nw[1])
        if not complete_tiles and not extent.intersects(footprint):
            continue
        coverage.append(footprint)
        receipts.append(receipt)
        data = transport.nearby.get(receipt["url"])
        if data is None:
            if development:
                data = decode_vector(receipt, layers=layers)
            else:
                water = transport.water_layers.pop((receipt["url"], receipt["sha256"]), None)
                if water is None:
                    data = decode_vector(
                        receipt, layers=layers, filters={"landuse": is_water_control}, compact_paths=True,
                        packed_polygons=("building",),
                    )
                else:
                    data = water | decode_vector(
                        receipt, layers=("building", "transportation"), compact_paths=True,
                        packed_polygons=("building",),
                    )
                # Retain only the raw layers needed for the subsequent surface pass.
                transport.surface_layers[receipt["sha256"]] = {
                    name: data[name] for name in SURFACE_LAYERS if name in data
                }
        features.extend(
            (layer, geometry, tags)
            for layer, geometry, tags in source.metric_features(receipt, layers, data)
            if complete_tiles or extent.intersects(geometry)
        )
    if complete_tiles and coverage:
        # Match the generation boundary to complete input tiles. The draw
        # reach can fall anywhere inside a tile, including across gaps.
        extent = shapely.union_all(coverage)
        reach = np.max(np.abs(extent.bounds))
        shapely.prepare(extent)
    return StandSources(reach, extent, receipts, features)


def regional_stands(
    source,
    seed,
    inputs,
    *,
    exclude=None,
    redwood=None,
    mangrove_atlas=None,
    fitted_water=(),
    observed_water=(),
    birch=None,
    dry_pan=None,
    eucalypt_atlas=None,
    woodland_prior=None,
    woodland_openings=None,
    wood_pasture_atlas=None,
    polylepis=None,
    cluster_habitat=None,
    dense_canopy=None,
    coastal_woodland=None,
    woodland_establishment=None,
):
    reach, extent = inputs.reach, inputs.extent
    receipts, features = inputs.receipts, inputs.features
    woodland = regional_woodland(
        source, features, reach, seed, receipts, woodland_prior, woodland_openings,
        polylepis=polylepis, cluster_habitat=cluster_habitat, dense_canopy=dense_canopy,
        woodland_establishment=woodland_establishment,
    )
    woodland = coastal_woodland_stand(woodland, coastal_woodland)
    redwoods = None
    if redwood is not None:
        planting = habitat(source, stems=False, features=features)
        open_ground = shapely.union_all(
            [
                shapely.make_valid(geometry)
                for name, geometry, tags in features
                if name == "landcover" and tags.get("class") in ("grass", "farmland")
            ]
        )
        if planting is not None:
            planting = planting.difference(open_ground)
        redwoods = redwood_sites(source, planting, reach, seed, redwood, receipts)
    verges = riverside_verges(features, extent)
    riverside = verge_tree_sites(source, verges, seed, receipts)
    if exclude is not None:
        retained = []
        for xy, marks in (woodland, riverside):
            keep = ~exclude(xy)
            retained.append((xy[keep], marks[keep]))
        woodland, riverside = retained
    mangroves = (
        mangrove_sites(
            mangrove_atlas, source, features, reach, seed, receipts,
            fitted_water=fitted_water,
            observed_water=observed_water,
        )
        if mangrove_atlas is not None
        else None
    )
    birches = (
        birch_sites(
            source,
            habitat(source, stems=False, features=features),
            reach,
            seed,
            birch,
            receipts,
        )
        if birch is not None
        else None
    )
    camelthorns = (
        tuple(camelthorn_stands(source, dry_pan, receipts, features, seed))
        if dry_pan is not None and dry_pan.standing_dead
        else ()
    )
    eucalypts = (
        eucalypt_sites(eucalypt_atlas, source, features, receipts, reach, seed)
        if eucalypt_atlas is not None
        else None
    )
    wood_pasture = (
        pasture_sites(wood_pasture_atlas, source, features, receipts, reach, seed)
        if wood_pasture_atlas is not None
        else None
    )
    return RegionalStands(
        woodland,
        riverside,
        verges,
        redwoods,
        mangroves,
        birches,
        camelthorns,
        eucalypts,
        wood_pasture,
    )


def regional_meshes(
    source,
    transport,
    focal,
    radius,
    water_plan,
    *,
    seed,
    water_index=None,
    local_shore=None,
    local_terrain=None,
    local_banks=(),
    crown_sites=None,
    sparse_stands=(),
    sparse_view_path=None,
    stands=None,
    redcedar=None,
    borneo=None,
    guinean=None,
    floodplain_forest=None,
    coihue=None,
    polylepis=None,
    woodland=None,
    woodland_openings=None,
    boreal=None,
    inventory=None,
    eye_xy=(0, 0),
    crown_view=None,
    sandstone_cliffs=None,
    coastal_stacks=(),
    coastal_granite=None,
    regional_incision=None,
    natural_terrain_relief=False,
    natural_substrate=None,
    terrain_projection=None,
    roadside_edges=None,
    salt_area=None,
    sand_area=None,
    procedural_open=False,
):
    local = box(-radius, -radius, radius, radius)
    boundary = local.boundary
    align_seam = any(
        a.footprint.intersects(boundary) for a in transport.approaches
    ) or any(body.footprint.distance(boundary) <= SHORE_REACH_M for body in water_plan)
    if local_terrain is None and (align_seam or local_banks):
        local_terrain = terrain_grid(source, radius)[0]
    seam = (
        TerrainSeam(local_terrain, radius, local_banks)
        if local_terrain is not None
        else None
    )
    reach = woodland_crown_reach(focal)
    if floodplain_forest is not None:
        reach = max(reach, floodplain_forest.reach_m)
    origin = shapely.Point(0, 0)
    parcels = {}
    tiles = []
    terrain_focal = focal if terrain_projection is None else terrain_projection.focal
    if water_index is None:
        water_index = shapely.STRtree([body.footprint for body in water_plan])
    stage_contacts = water_stage_contacts(water_plan, index=water_index)
    sparse_regional = []
    stand_rows = {}
    sparse_eye = crown_view.eye if crown_view is not None else np.r_[eye_xy, 0]
    if crown_sites is not None:
        for taxon, xy, marks in sparse_stands:
            outside = np.max(abs(xy), axis=1) >= radius
            sparse_regional.append((taxon, StandRows(xy[outside], marks[outside])))
    for receipt in transport.receipts:
        if receipt["kind"] == "vector":
            nearby = transport.nearby.get(receipt["url"])
            data = nearby
            if data is None:
                if getattr(source, "development_land_cover", True):
                    data = decode_vector(receipt)
                else:
                    data = transport.surface_layers.pop(receipt["sha256"], None)
                    if data is None:
                        data = source.vector_layers(receipt, layers=SURFACE_LAYERS)
            products, tile = tile_surface(
                source,
                receipt,
                transport.dem,
                terrain_focal,
                radius,
                data,
                transport.elevated if nearby is not None else (),
                transport.approaches,
                seam,
                transport.crossings,
                water_plan=water_plan,
                stage_contacts=stage_contacts,
                water_index=water_index,
                local_shore=local_shore,
                woodland_prior=woodland,
                woodland_openings=woodland_openings,
                floodplain_forest=floodplain_forest,
                sandstone_cliffs=sandstone_cliffs,
                coastal_granite=coastal_granite,
                regional_incision=regional_incision,
                natural_terrain_relief=natural_terrain_relief,
                natural_substrate=natural_substrate,
                terrain_projection=terrain_projection,
                roadside_edges=roadside_edges,
                salt_area=salt_area,
                sand_area=sand_area,
                procedural_open=procedural_open,
            )
            if coastal_stacks:
                domain = tile.difference(local)
                for stack in coastal_stacks:
                    products = stack.replace(products, domain)
            if sparse_regional:
                for taxon, rows in sparse_regional:
                    xy, marks = rows.select(tile.bounds)
                    crown_sites.extend(regional_sparse_crowns(
                        taxon, xy, marks, products, focal, sparse_eye,
                        view_path=sparse_view_path,
                    ))
            if crown_sites is not None and stands.camelthorns:
                crown_sites.extend(
                    regional_camelthorn(stands.camelthorns, tile, products, radius)
                )
            if crown_sites is not None and tile.distance(origin) < reach:
                for sites, materials, profile in (
                    (stands.woodland, ("regional wood",), None),
                    (stands.riverside, ("grass", "regional soil"), None),
                    (stands.redwoods, ("regional wood",), REDWOOD_PROFILE),
                    (stands.birches, ("regional wood",), BIRCH_PROFILE),
                    (
                        stands.wood_pasture,
                        ("regional soil", "regional wood", "grass", "scrub", "meadow"),
                        WOOD_PASTURE_PROFILE,
                    ),
                    (
                        stands.eucalypts,
                        ("regional soil", "regional wood", "grass", "scrub"),
                        EUCALYPT_PROFILE,
                    ),
                    (
                        stands.mangroves,
                        (
                            "grass",
                            "regional soil",
                            "regional wood",
                            "wetland",
                            "scrub",
                            "sand",
                        ),
                        MANGROVE_PROFILE,
                    ),
                ):
                    if sites is None or not len(sites[0]):
                        continue
                    ground = [
                        (vertices, faces)
                        for name, vertices, faces in products
                        if name in materials
                    ]
                    if not ground:
                        continue
                    if id(sites) not in stand_rows:
                        stand_rows[id(sites)] = StandRows(*sites)
                    for key, placements in rooted_crowns(
                        source,
                        receipt,
                        data,
                        ground,
                        focal,
                        seed,
                        stand_rows[id(sites)],
                        tile.bounds,
                        profile=profile,
                        redcedar=redcedar,
                        borneo=borneo,
                        guinean=guinean,
                        floodplain_forest=floodplain_forest,
                        coihue=coihue,
                        polylepis=polylepis,
                        boreal=boreal,
                        inventory=inventory,
                        eye_xy=eye_xy,
                        distant_woodland=sites is stands.woodland,
                        crown_view=crown_view,
                    ):
                        if len(placements):
                            crown_sites.append((key, placements))
            # Keep local seam pieces separate until their split faces are ordered.
            if not tile.intersects(boundary):
                products = list(batch_regional_water(products))
            tiles.append((products, tile))
    for products, tile in join_regional_tiles(tiles):
        tile_products = []
        for name, vertices, faces in products:
            if name not in PARCEL_SURFACES:
                tile_products.append((name, vertices, faces))
                continue
            if faces.shape[1] == 4:
                faces = terrain_triangles(faces)
            parcels.setdefault(name, []).append(compact_mesh(vertices, faces))
        yield tile_products, tile
    parcel_meshes = []
    for name, parts in parcels.items():
        parcel_meshes.append((name, *combine_meshes(parts)))
    yield parcel_meshes, shapely.Polygon()
    yield [(n, *mesh) for n, mesh in transport.bridges.items()], shapely.Polygon()


def skyline_meshes(source, receipts, focal, radius):
    if not receipts:
        return
    dem = source.elevation(receipts)
    for receipt in receipts:
        if receipt["kind"] == "vector":
            nw, se = tile_rect(source, receipt["tile"])
            data = decode_vector(receipt, layers=("building",))
            yield from building_shells(
                data, nw, se, source, dem, radius, focal, distant=True
            )


def beyond_region(vertices, faces, domain):
    # Consecutive faces follow the horizon rings. Only blocks straddling
    # the regional rim need individual triangle polygons.
    block = 32
    starts = np.arange(0, faces.size, block * 3)
    x, y = vertices[faces.ravel(), :2].T
    boxes = shapely.box(
        np.minimum.reduceat(x, starts), np.minimum.reduceat(y, starts),
        np.maximum.reduceat(x, starts), np.maximum.reduceat(y, starts),
    )
    shapely.prepare(domain)
    inside = shapely.covers(domain, boxes)
    partial = ~inside & shapely.intersects(domain, boxes)
    touched = np.repeat(inside, block)[:len(faces)]
    candidates = np.flatnonzero(np.repeat(partial, block)[:len(faces)])
    footprint = face_polygons(vertices[faces[candidates], :2])
    hit = shapely.intersects(footprint, domain)
    touched[candidates] = hit
    border = np.flatnonzero(hit & ~shapely.covered_by(footprint, domain))
    extra = []
    for i in border:
        clipped = footprint[i].difference(domain)
        xy = cap_coordinates(clipped)
        if not len(xy):
            continue
        xyz = vertices[faces[candidates[i]]]
        normal = np.cross(xyz[1] - xyz[0], xyz[2] - xyz[0])
        if abs(normal[2]) < 1e-12:
            continue
        extra.append(np.c_[xy, xyz[0, 2] - (xy - xyz[0, :2]) @ normal[:2] / normal[2]])
    if not extra:
        return vertices, faces[~touched]
    extra = np.concatenate(extra)
    new = np.arange(len(vertices), len(vertices) + len(extra)).reshape(-1, 3)
    return np.vstack((vertices, extra)), np.vstack((faces[~touched], new))
