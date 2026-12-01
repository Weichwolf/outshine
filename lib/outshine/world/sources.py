"""Local metric source layers and elevation for a pedestrian reference scene."""

from functools import cached_property
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import box, shape

from outshine.architecture.buildings.building_footprints import building_footprints
from outshine.architecture.transport.bridge_approaches import (
    mapped_approaches,
    mapped_bridge_feeders,
    mapped_bridge_ramps,
)
from outshine.architecture.transport.masonry_vaults import masonry_vaults_by_way
from outshine.architecture.transport.rail_design import (
    index_rail_designs,
    rail_designs_by_way,
)
from outshine.architecture.transport.rail_routes import (
    surface_rail_courses,
    surface_rail_lines,
)
from outshine.architecture.transport.rail_tunnel_context import (
    extend_tunnel_graph,
    rail_layer,
)
from outshine.architecture.transport.road_bridge_components import canonical_width_roads
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.route_tiles import geography, grid_point
from outshine.architecture.transport.source_attributes import (
    enrich_transportation,
    transport_attributes_by_id,
)
from outshine.architecture.transport.suspension_bridges import (
    suspension_designs_by_outline,
)
from outshine.architecture.transport.viaduct_tracks import canonical_viaduct_tracks
from outshine.architecture.transport.water_span import water_bridge_profiles_by_outline
from outshine.places.esri_elevation import EsriElevation
from outshine.places.height import Elevation, ElevationDetail
from outshine.places.raster_elevation import RasterElevationDetail
from outshine.places.sources import (
    acquire,
    covering_tiles,
    decode_vector,
    pinned_snapshot,
    tile_geography,
    tile_tuple,
)
from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width, route_area
from outshine.terrain.horizon import HORIZON_RANGE_M
from outshine.water.connected_water import (
    WATER_CONTROL_LAYERS,
    dry_still_water,
    is_water_control,
)

from .rail_tunnel_elevation import load_elevation_samples
from .road_terrain import (
    ROAD_LAYERS,
    VECTOR_ZOOM,
    RoadTerrain,
    crossfall_tiles,
    dem_longitude,
    elevation_tiles,
    local_metric,
    metres_at,
    terrain_halo,
    terrain_tiles,
)

LOCAL_LAYERS = (*ROAD_LAYERS, "landcover", "waterway", *WATER_CONTROL_LAYERS)
VICMAP_TILE_URL = (
    "https://tiles-ap1.arcgis.com/P744lA0wf4LlBZ84/arcgis/rest/services/"
    "Vicmap_10m_DEM/ImageServer/tile/{z}/{y}/{x}"
)


def terrain_detail_sources(tiles, cache, pins, provider="mapterhorn"):
    if not isinstance(tiles, (list, tuple)) or len(tiles) > 64:
        raise ValueError("expected up to 64 explicitly selected terrain detail tiles")
    if provider not in ("mapterhorn", "vicmap-10m"):
        raise ValueError("unknown terrain detail provider")
    if not tiles:
        return []
    tiles = sorted({tile_tuple(tile) for tile in tiles})
    if tiles[0][0] <= 12 or tiles[0][0] != tiles[-1][0]:
        raise ValueError("terrain detail requires one zoom above local terrain zoom 12")
    if provider == "vicmap-10m":
        return [vicmap_elevation_receipt(tile, cache, pins) for tile in tiles]
    receipts = []
    for tile in tiles:
        url = "https://tiles.mapterhorn.com/" + "/".join(map(str, tile)) + ".webp"
        if pins is not None and url not in pins:
            raise ValueError(f"Unpinned terrain detail source: {url}")
        receipt = acquire(("elevation", tile, url), cache, fetch=True, pins=pins)
        if pins is not None and receipt.get("sha256") != pins[url]:
            raise ValueError(f"Changed terrain detail source: {url}")
        receipts.append(receipt)
    return receipts


def vicmap_elevation_receipt(tile, cache, pins):
    z, x, y = tile
    url = VICMAP_TILE_URL.format(z=z, x=x, y=y)
    digest = pins.get(url) if pins is not None else None
    if digest is None:
        raise ValueError(f"Unpinned terrain detail source: {url}")
    data = pinned_snapshot({"url": url, "sha256": digest}, cache, max_bytes=1024**2)
    return {
        "kind": "elevation",
        "tile": list(tile),
        "url": url,
        "path": str(cache / "surveys" / digest),
        "bytes": len(data),
        "sha256": digest,
        "vertical_datum": "AHD",
    }


class LocalScene:
    def __init__(
        self,
        place,
        snapshot,
        cache,
        radius,
        *,
        pins=None,
        detail_tiles=(),
        detail_provider="mapterhorn",
        detail_raster=None,
        rail_designs=(),
        indoor_routes=(),
        buried_rails=(),
        suspension_designs=(),
        transport_attributes=(),
        water_bridge_profiles=(),
        masonry_vaults=(),
        dry_intermittent_ids=(),
    ):
        self.lat, self.lon = place["latitude"], place["longitude"]
        self.metres = metres_at(self.lat)
        self.receipts = []
        self.features = []
        self.dry_intermittent_ids = frozenset(map(str, dry_intermittent_ids))
        self._radius = radius
        self._snapshot, self._cache, self._pins = snapshot, Path(cache), pins
        self._rail_designs = rail_designs_by_way(rail_designs)
        self.indoor_routes = tuple(indoor_routes)
        self.buried_rails = tuple(buried_rails)
        self.suspension_designs = suspension_designs_by_outline(suspension_designs)
        self.water_bridge_profiles = water_bridge_profiles_by_outline(
            water_bridge_profiles
        )
        self.masonry_vaults = masonry_vaults_by_way(masonry_vaults)
        self._transport_attributes = transport_attributes_by_id(transport_attributes)
        self._tunnel_receipts = {}
        self.detail_receipts = terrain_detail_sources(
            detail_tiles, Path(cache), pins, detail_provider
        )
        self.terrain_detail = None
        self.surveyed_bank_weight = None
        if self.detail_receipts:
            if detail_provider == "vicmap-10m":
                self.terrain_detail = ElevationDetail(
                    self.detail_receipts,
                    dem=EsriElevation(self.detail_receipts),
                    feather_fraction=1 / 8,
                )
            else:
                self.terrain_detail = ElevationDetail(self.detail_receipts)
        self.water_level_detail = self.terrain_detail
        if detail_raster is not None:
            self.terrain_detail = RasterElevationDetail(
                detail_raster, self._cache, pins=pins, fallback=self.terrain_detail
            )
            self.detail_receipts.extend(self.terrain_detail.receipts)
            if detail_raster.get("preserve_surveyed_banks", False):
                self.surveyed_bank_weight = self._bank_raster_coverage
        transport_tiles = {}
        vectors = {}
        ground_tiles = terrain_halo(terrain_tiles(self.lat, self.lon, radius))
        support = {
            "elevation": elevation_tiles(ground_tiles, 12),
            "vector": crossfall_tiles(ground_tiles),
        }
        extent = box(-radius, -radius, radius, radius)
        shapely.prepare(extent)
        for kind, zoom in (("elevation", 12), ("vector", VECTOR_ZOOM)):
            local = set(covering_tiles(self.lat, self.lon, radius, zoom))
            tiles = local | support[kind]
            for tile in sorted(tiles):
                key = "/".join(map(str, tile))
                url = (
                    f"https://tiles.mapterhorn.com/{key}.webp"
                    if kind == "elevation"
                    else f"https://tiles.openfreemap.org/planet/{snapshot}/{key}.pbf"
                )
                if tile not in local and pins is not None and url not in pins:
                    continue
                receipt = acquire(
                    (kind, tile, url),
                    Path(cache),
                    fetch=True,
                    optional=tile not in local,
                )
                self.receipts.append(receipt)
                if kind == "vector":
                    if tile not in local and receipt.get("missing"):
                        continue
                    data = self.vector_layers(
                        receipt, layers=LOCAL_LAYERS if tile in local else ROAD_LAYERS
                    )
                    data = enrich_transportation(data, self._transport_attributes)
                    vectors[tile] = {
                        name: data[name] for name in ROAD_LAYERS if name in data
                    }
                    if tile in local:
                        if "transportation" in data:
                            transport_tiles[tile] = data["transportation"]
                        self.add_features(receipt, extent, data)
            if kind == "elevation":
                self.dem = self.elevation(self.receipts)
        if detail_raster is not None and "route_protection" in detail_raster:
            corridors = shapely.union_all(
                [
                    route_area(geometry, width)
                    for layer, geometry, tags in self.features
                    if layer == "transportation" and (width := at_grade_width(tags))
                ]
            )
            origin = np.array([self.lon, self.lat])
            footprint = shapely.transform(
                corridors, lambda xy: xy / self.metres + origin
            )
            self.terrain_detail.protect_routes(
                footprint, **detail_raster["route_protection"]
            )
        self.datum = float(self.dem.sample(self.lat, self.lon))
        east, north = (radius + max(ROAD_WIDTH.values()) / 2) / self.metres
        bounds = (
            *grid_point(self.lon - east, self.lat + north),
            *grid_point(self.lon + east, self.lat - north),
        )
        self.transport_graph = route_graph(transport_tiles, bounds=bounds)
        self.road_terrain = RoadTerrain(self, vectors)

    def elevation(self, receipts, *, for_water_level=False):
        detail = self.water_level_detail if for_water_level else self.terrain_detail
        return Elevation(receipts, detail=detail)

    def _bank_raster_coverage(self, xy):
        lon, lat = (np.asarray(xy) / self.metres + [self.lon, self.lat]).T
        return self.terrain_detail.coverage(dem_longitude(lon), lat)

    def height(self, xy):
        return self._height(xy, allow_missing=False)

    def covered_height(self, xy):
        return self._height(xy, allow_missing=True)

    def _height(self, xy, *, allow_missing):
        lon, lat = (np.asarray(xy) / self.metres + [self.lon, self.lat]).T
        height, _ = self.dem.sample_with_zoom(
            lat, dem_longitude(lon), allow_missing=allow_missing
        )
        return height - self.datum

    def add_features(self, receipt, extent, data=None):
        for name, geometry, properties in self.metric_features(
            receipt,
            LOCAL_LAYERS,
            data,
            select=lambda name, tags: (
                name not in WATER_CONTROL_LAYERS or is_water_control(tags)
            ),
        ):
            if not extent.intersects(geometry):
                continue
            if name == "building":
                footprints, _ = building_footprints(geometry)
                nearby = footprints[shapely.intersects(extent, footprints)]
                self.features.extend(
                    (name, footprint, properties) for footprint in nearby
                )
            else:
                self.features.append((name, geometry, properties))

    def buildings_in(self, extent):
        radius = max(abs(bound) for bound in extent.bounds)
        tiles = covering_tiles(self.lat, self.lon, radius, VECTOR_ZOOM)
        shapely.prepare(extent)
        for tile in tiles:
            data = self.road_terrain.vectors.get(tile)
            if not data:
                continue
            for _, geometry, _ in self.metric_features(
                {"tile": tile}, ("building",), data
            ):
                if extent.intersects(geometry):
                    footprints, _ = building_footprints(geometry)
                    yield from footprints[shapely.intersects(extent, footprints)]

    @cached_property
    def road_tunnel_approaches(self):
        approaches = {}
        for portal in self.transport_graph.portals:
            if portal.structure.domain[2] != "tunnel" or "motor" not in (
                portal.enter_modes | portal.exit_modes
            ):
                continue
            mouth, lead = self.metric(
                *np.asarray(
                    [geography(portal.ground.point), geography(portal.ground_next)]
                ).T
            )
            approaches[tuple(np.round(mouth, 6))] = tuple(lead)
        return approaches

    @cached_property
    def _road_transport(self):
        return {
            tile: layers["transportation"]
            for tile, layers in self.road_terrain.vectors.items()
            if "transportation" in layers
        }

    @cached_property
    def _road_route_graph(self):
        return route_graph(self._road_transport)

    @property
    def road_bridge_graph(self):
        return self._road_route_graph

    @cached_property
    def tram_bridge_context(self):
        return tuple(
            feature
            for tile, layer in self._road_transport.items()
            for feature in self.metric_features(
                {"tile": tile},
                ("transportation",),
                {"transportation": layer},
                select=lambda _, tags: (
                    tags.get("subclass") == "tram" or tags.get("class") == "path"
                ),
            )
        )

    @cached_property
    def viaduct_rail_courses(self):
        return canonical_viaduct_tracks(self.road_bridge_graph, self.metric)

    @cached_property
    def viaduct_context(self):
        features = tuple(
            feature
            for tile, layers in self.road_terrain.vectors.items()
            for feature in self.metric_features(
                {"tile": tile}, ("transportation", "water"), layers, preserve_ids=True
            )
        )
        return canonical_width_roads(features, self.road_bridge_graph, self.metric)

    @cached_property
    def road_bridge_context(self):
        approaches = mapped_approaches(self._road_route_graph, self.metric)
        features = [
            (line, tags)
            for tile, layer in self._road_transport.items()
            for _, line, tags in self.metric_features(
                {"tile": tile}, ("transportation",), {"transportation": layer}
            )
            if not tags.get("brunnel")
            and not tags.get("layer", 0)
            and tags.get("class") in (*ROAD_WIDTH, "rail", "transit")
            and "LineString" in line.geom_type
        ]
        features.extend((line, {"class": "transit"}) for line in self.street_tram_lines)
        return approaches, features

    @cached_property
    def road_bridge_ramps(self):
        return mapped_bridge_ramps(
            self._road_route_graph, self.metric, self.road_bridge_context[0]
        )

    @cached_property
    def active_bridge_ramps(self):
        graph = self._road_route_graph
        return {
            mode: mapped_bridge_ramps(
                graph,
                self.metric,
                mapped_approaches(graph, self.metric, mode=mode),
                mode=mode,
            )
            for mode in ("walk", "bicycle")
        }

    def road_bridge_feeders(self, layer, outline, *, include_single=False):
        return mapped_bridge_feeders(
            self._road_route_graph,
            self.metric,
            self.road_bridge_context[0],
            layer,
            outline,
            include_single=include_single,
        )

    @cached_property
    def _shared_bridge_contacts(self):
        return mapped_approaches(self._road_route_graph, self.metric, mode="bicycle")

    def shared_bridge_feeders(self, layer, outline):
        return mapped_bridge_feeders(
            self._road_route_graph,
            self.metric,
            self._shared_bridge_contacts,
            layer,
            outline,
            include_single=True,
            mode="bicycle",
        )

    @cached_property
    def _rail_context_layers(self):
        return {tile: rail_layer(layer) for tile, layer in self._road_transport.items()}

    @cached_property
    def rail_context_graph(self):
        return route_graph(self._rail_context_layers)

    def _tunnel_source(self, kind, tile):
        key = kind, tile
        if key not in self._tunnel_receipts:
            zxy = "/".join(map(str, tile))
            url = (
                f"https://tiles.mapterhorn.com/{zxy}.webp"
                if kind == "elevation"
                else f"https://tiles.openfreemap.org/planet/{self._snapshot}/{zxy}.pbf"
            )
            if self._pins is not None and url not in self._pins:
                return None
            receipt = acquire(
                (kind, tile, url),
                self._cache,
                fetch=True,
                optional=True,
                pins=self._pins,
            )
            if self._pins is not None and receipt.get("sha256") != self._pins[url]:
                raise ValueError(f"Changed tunnel source: {url}")
            self.receipts.append(receipt)
            self._tunnel_receipts[key] = None if receipt.get("missing") else receipt
        return self._tunnel_receipts[key]

    @cached_property
    def rail_tunnel_graph(self):
        def read(tile):
            receipt = self._tunnel_source("vector", tile)
            if receipt is None:
                return None
            data = decode_vector(receipt, layers=("transportation",))
            return enrich_transportation(data, self._transport_attributes).get(
                "transportation"
            )

        return extend_tunnel_graph(
            self.rail_context_graph,
            self._rail_context_layers,
            self.transport_graph,
            read,
            lambda point: (
                np.linalg.norm(self.metric(*geography(point))) <= HORIZON_RANGE_M
            ),
        )

    @cached_property
    def _rail_tunnel_dem(self):
        return self.elevation(list(self.dem.receipts.values()))

    @cached_property
    def rail_design_for(self):
        graph = self.rail_tunnel_graph if self._rail_designs else self.transport_graph
        return index_rail_designs(self._rail_designs, graph, self.metric)

    def rail_tunnel_height(self, xy):
        lon, lat = (np.asarray(xy) / self.metres + [self.lon, self.lat]).T
        lon = dem_longitude(lon)
        dem = self._rail_tunnel_dem
        load_elevation_samples(
            dem, lat, lon, lambda tile: self._tunnel_source("elevation", tile)
        )
        height, _ = dem.sample_with_zoom(lat, lon, allow_missing=True)
        return height - self.datum

    @cached_property
    def ground_tile_joins(self):
        graph = self.transport_graph
        joined = []
        for first, second in graph.seam_pairs:
            a, b = graph.paths[first], graph.paths[second]
            if a.attributes.domain != ("land", 0, "", "", False):
                continue
            tags = dict(a.attributes.tags)
            width = at_grade_width(tags)
            if width is None:
                continue
            ports = {a.nodes[0], a.nodes[-1]} & {b.nodes[0], b.nodes[-1]}
            if not any(
                np.abs(self.metric(*geography(port.point))).max()
                <= self._radius + width / 2
                for port in ports
            ):
                continue
            coords = [
                self.metric(
                    *np.asarray([geography(node.point) for node in path.nodes]).T
                )
                for path in (a, b)
            ]
            axis = shapely.line_merge(shapely.MultiLineString(coords))
            if axis.geom_type == "LineString":
                joined.append((axis, tags))
        return tuple(joined)

    @cached_property
    def surface_rail_courses(self):
        return tuple(surface_rail_courses(self.transport_graph, self.metric))

    @cached_property
    def surface_rail_lines(self):
        if self.transport_graph.rail_geometry is not None:
            return tuple(
                surface_rail_lines(self.transport_graph, self.metric, source_only=True)
            )
        return tuple(line for _, line in self.surface_rail_courses)

    @cached_property
    def street_tram_formation(self):
        return self.road_terrain.tram_formation(self.transport_graph, self.metric)

    @cached_property
    def street_tram_lines(self):
        return self.street_tram_formation.axes

    def metric(self, longitude, latitude):
        return local_metric(longitude, latitude, (self.lon, self.lat), self.metres)

    def vector_layers(self, receipt, *, layers=None):
        data = decode_vector(receipt, layers=layers)
        if self.dry_intermittent_ids and "water" in data:
            water = data["water"]
            water["features"] = [
                feature for feature in water["features"]
                if not dry_still_water(feature, self.dry_intermittent_ids)
            ]
        return data

    @cached_property
    def dry_basin_footprint(self):
        if not self.dry_intermittent_ids:
            return None
        basins = []
        for receipt in self.receipts:
            if (
                receipt["kind"] != "vector"
                or receipt.get("missing")
                or receipt["tile"][0] != VECTOR_ZOOM
            ):
                continue
            water = decode_vector(receipt, layers=("water",)).get("water")
            if water is None:
                continue
            dry = [
                feature
                for feature in water["features"]
                if dry_still_water(feature, self.dry_intermittent_ids)
            ]
            data = {"water": water | {"features": dry}}
            basins.extend(
                shapely.make_valid(geometry)
                for _, geometry, _ in self.metric_features(
                    receipt, ("water",), data, include_dry=True
                )
            )
        return shapely.union_all(basins) if basins else None

    def metric_features(
        self,
        receipt,
        names,
        data=None,
        *,
        project=None,
        select=None,
        preserve_ids=False,
        include_dry=False,
    ):
        project = self.metric if project is None else project
        tile = receipt["tile"]
        if data is None:
            data = (
                decode_vector(receipt, layers=names)
                if include_dry
                else self.vector_layers(receipt, layers=names)
            )
        for name in names:
            if name not in data:
                continue
            layer = data[name]

            def local(points, extent=layer["extent"]):
                lat, lon = tile_geography(points, extent, tile)
                return project(lon, lat)

            for feature in layer["features"]:
                tags = feature["properties"]
                if (
                    name == "water"
                    and not include_dry
                    and self.dry_intermittent_ids
                    and dry_still_water(feature, self.dry_intermittent_ids)
                ):
                    continue
                if select is not None and not select(name, tags):
                    continue
                geom = shapely.transform(shape(feature["geometry"]), local)
                preserves_id = name in {"water", "waterway"} or (
                    name == "transportation"
                    and (
                        tags.get("class") == "bridge"
                        or (
                            tags.get("class") == "path"
                            and tags.get("brunnel") == "bridge"
                        )
                    )
                )
                if (
                    (preserve_ids or preserves_id)
                    and "id" not in tags
                    and feature.get("id")
                ):
                    tags = tags | {"id": feature["id"]}
                yield name, geom, tags
