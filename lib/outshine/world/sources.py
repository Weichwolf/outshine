"""Local metric source layers and elevation for a pedestrian reference scene."""

from collections import Counter
from functools import cached_property
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import box

from outshine.architecture.buildings.building_footprints import (
    building_footprint_omission,
    canonical_building_footprints,
)
from outshine.architecture.transport.access_selection import select_transport_access
from outshine.architecture.transport.bridge_approaches import (
    bridge_contact_kind,
    mapped_approaches,
    mapped_bridge_feeders,
    mapped_bridge_ramps,
    mapped_carriageway_approaches,
)
from outshine.architecture.transport.busway_bypasses import select_busway_bypasses
from outshine.architecture.transport.driveway_bypasses import select_driveway_bypasses
from outshine.architecture.transport.masonry_vaults import masonry_vaults_by_way
from outshine.architecture.transport.platform_sources import (
    join_platform_outlines,
    resolve_platform_levels,
)
from outshine.architecture.transport.rail_design import (
    index_rail_designs,
    rail_designs_by_way,
)
from outshine.architecture.transport.rail_plaza_tracks import open_light_rail_courses
from outshine.architecture.transport.rail_routes import surface_rail_courses
from outshine.architecture.transport.rail_tunnel_context import (
    extend_tunnel_graph,
    rail_layer,
)
from outshine.architecture.transport.road_bridge_components import (
    canonical_width_roads,
    joined_bridge_axes,
)
from outshine.architecture.transport.road_bridges import LowerRouteIndex
from outshine.architecture.transport.road_curves import fit_road_curves
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.route_tiles import (
    geography,
    grid_point,
    tile_local_bounds,
)
from outshine.architecture.transport.source_attributes import (
    enrich_transportation,
    transport_attributes_by_id,
)
from outshine.architecture.transport.suspension_bridges import (
    suspension_designs_by_outline,
)
from outshine.architecture.transport.transport_levels import transport_level_overlaps
from outshine.architecture.transport.viaduct_tracks import canonical_viaduct_tracks
from outshine.architecture.transport.water_span import water_bridge_profiles_by_outline
from outshine.geometry.geodesy import local_metric
from outshine.geometry.polygons import individual_polygons
from outshine.sources.coverage import check_source_pins
from outshine.sources.elevation import Elevation, ElevationDetail, dem_longitude
from outshine.sources.elevation_sources import terrain_detail_sources
from outshine.sources.esri_elevation import EsriElevation
from outshine.sources.raster_elevation import RasterElevationDetail
from outshine.sources.tiles import (
    acquire,
    covering_tiles,
    decode_vector,
    tile_geography,
    tile_source,
)
from outshine.sources.vector_geometry import tile_shapes
from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width, route_area
from outshine.terrain.horizon import HORIZON_RANGE_M
from outshine.water.connected_water import (
    WATER_CONTROL_LAYERS,
    dry_still_water,
    is_water_control,
)

from .building_seams import recover_seams
from .rail_tunnel_elevation import load_elevation_samples
from .road_terrain import (
    ROAD_LAYERS,
    VECTOR_ZOOM,
    RoadTerrain,
    crossfall_tiles,
    elevation_tiles,
    metres_at,
    terrain_halo,
    terrain_tiles,
)
from .waterway_sources import waterway_features

LOCAL_LAYERS = (*ROAD_LAYERS, "waterway", *WATER_CONTROL_LAYERS)


class LocalScene:
    development_land_cover = False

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
        rail_route=None,
        street_tram_route=None,
        indoor_routes=(),
        buried_rails=(),
        suspension_designs=(),
        transport_attributes=(),
        water_bridge_profiles=(),
        masonry_vaults=(),
        dry_intermittent_ids=(),
        optimize_bridge_surfaces=True,
    ):
        self.lat, self.lon = place["latitude"], place["longitude"]
        self.metres = metres_at(self.lat)
        self.receipts = []
        self.features = []
        self.optimize_bridge_surfaces = optimize_bridge_surfaces
        self.dry_intermittent_ids = frozenset(map(str, dry_intermittent_ids))
        self._radius = radius
        self._snapshot, self._cache, self._pins = snapshot, Path(cache), pins
        self.road_cache = self._cache / "derived" / "road-terrain"
        self.partition_cache = self._cache / "derived" / "regional-partitions"
        self.regional_cache = self._cache / "derived" / "regional-meshes"
        self.relief_cache = self._cache / "derived" / "fitted-relief"
        self.cover_cache = self._cache / "derived" / "terrain-cover"
        self.canopy_site_cache = self._cache / "derived" / "canopy-sites"
        self._route_window_options = {
            "detail_tiles": detail_tiles,
            "detail_provider": detail_provider,
            "detail_raster": detail_raster,
            "rail_designs": rail_designs,
            "transport_attributes": transport_attributes,
            "dry_intermittent_ids": dry_intermittent_ids,
            "optimize_bridge_surfaces": optimize_bridge_surfaces,
        }
        self.rail_route = rail_route
        self.street_tram_route = street_tram_route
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
                self.surveyed_bank_weight = self.raster_coverage
        transport_tiles, waterway_tiles = {}, {}
        self._observed_transport_tiles = {}
        self._regional_road_layers = {}
        access_omissions = []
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
                spec = tile_source(kind, tile, snapshot)
                if tile not in local and pins is not None and spec[2] not in pins:
                    continue
                receipt = acquire(
                    spec,
                    self._cache,
                    fetch=True,
                    optional=tile not in local,
                )
                self.receipts.append(receipt)
                if kind == "vector":
                    if tile not in local and receipt.get("missing"):
                        continue
                    data = self.vector_layers(
                        receipt,
                        layers=LOCAL_LAYERS if tile in local else (*ROAD_LAYERS, "poi"),
                    )
                    # Regional fitting uses the surveyed ways before local access
                    # selection and enrichment replace the transportation layer.
                    self._regional_road_layers[receipt["url"], receipt["sha256"]] = {
                        name: data[name] for name in ROAD_LAYERS if name in data
                    }
                    data = enrich_transportation(
                        data, self._transport_attributes, self._rail_designs, tile=tile
                    )
                    if tile in local and "transportation" in data:
                        self._observed_transport_tiles[tile] = data["transportation"]
                    data, omitted = select_transport_access(data, tile)
                    access_omissions.extend(omitted)
                    data, bypasses = select_driveway_bypasses(data, tile)
                    access_omissions.extend(bypasses)
                    data, busways = select_busway_bypasses(data, tile)
                    access_omissions.extend(busways)
                    vectors[tile] = {
                        name: data[name] for name in ROAD_LAYERS if name in data
                    }
                    if tile in local:
                        if "transportation" in data:
                            transport_tiles[tile] = data["transportation"]
                        if "waterway" in data:
                            waterway_tiles[tile] = data["waterway"]
                        self.add_features(receipt, extent, data)
            if kind == "elevation":
                self.dem = self.elevation(self.receipts)
        self.access_omissions = tuple(access_omissions)
        self.features.extend(
            row
            for row in waterway_features(waterway_tiles, self.metric)
            if extent.intersects(row[1])
        )
        self.features = resolve_platform_levels(
            join_platform_outlines(self.features, transport_tiles, self.metric)
        )
        self.features = fit_road_curves(self.features, radius)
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
        self.transport_bounds = bounds
        self.road_terrain = RoadTerrain(self, vectors)
        self.transport_graph = self.road_terrain.route_graph(transport_tiles, bounds=bounds)
        self.features = joined_bridge_axes(
            self.features, self.transport_graph, self.metric
        )

    @cached_property
    def source_level_overlaps(self):
        extent = box(-self._radius, -self._radius, self._radius, self._radius)
        overlaps = []
        for tile, layer in self._observed_transport_tiles.items():

            def project(xy, tilesize=layer["extent"], key=tile):
                latitude, longitude = tile_geography(xy, tilesize, key)
                return self.metric(longitude, latitude)

            window = tile_local_bounds(tile, layer["extent"], self.transport_bounds)
            for observed in transport_level_overlaps(layer, tile, window=window):
                area = shapely.transform(observed.footprint, project).intersection(
                    extent
                )
                if area.area > 0:
                    x, y = area.representative_point().coords[0]
                    overlaps.append(
                        {
                            "tile": tile,
                            "at": (
                                self.lat + y / self.metres[1],
                                float(dem_longitude(self.lon + x / self.metres[0])),
                            ),
                            "overlap_m2": area.area,
                            "sources_by_level": observed.sources_by_level,
                        }
                    )
        return tuple(overlaps)

    def elevation(self, receipts, *, for_water_level=False):
        detail = self.water_level_detail if for_water_level else self.terrain_detail
        return Elevation(receipts, detail=detail)

    def route_window(self, point, radius):
        lon, lat = np.asarray(point) / self.metres + [self.lon, self.lat]
        lon = float(dem_longitude(lon))
        if self._pins is not None and any(
            tile_source(kind, tile, self._snapshot)[2] not in self._pins
            for kind, zoom in (("elevation", 12), ("vector", VECTOR_ZOOM))
            for tile in covering_tiles(lat, lon, radius, zoom)
        ):
            return None
        window = LocalScene(
            {"latitude": lat, "longitude": lon},
            self._snapshot,
            self._cache,
            radius,
            pins=self._pins,
            **self._route_window_options,
        )
        receipts = (*window.receipts, *window.detail_receipts)
        check_source_pins(receipts, self._pins)
        existing = {row["url"] for row in self.receipts}
        self.receipts.extend(row for row in receipts if row["url"] not in existing)
        return window

    def raster_coverage(self, xy):
        lon, lat = (np.asarray(xy) / self.metres + [self.lon, self.lat]).T
        return self.terrain_detail.coverage(dem_longitude(lon), lat)

    def height(self, xy):
        return self._height(xy, allow_missing=False)

    def covered_height(self, xy):
        return self._height(xy, allow_missing=True)

    @cached_property
    def coarse_elevation(self):
        return self.dem if self.dem.detail is None else Elevation(self.receipts)

    def coarse_height(self, xy):
        return self._height(xy, allow_missing=True, dem=self.coarse_elevation)

    def _height(self, xy, *, allow_missing, dem=None):
        lon, lat = (np.asarray(xy) / self.metres + [self.lon, self.lat]).T
        dem = self.dem if dem is None else dem
        height, _ = dem.sample_with_zoom(
            lat, dem_longitude(lon), allow_missing=allow_missing
        )
        return height - self.datum

    def add_features(self, receipt, extent, data=None):
        for name, geometry, properties in self.metric_features(
            receipt, LOCAL_LAYERS, data
        ):
            if name == "waterway" and geometry.geom_type in (
                "LineString",
                "MultiLineString",
            ):
                continue
            if not extent.intersects(geometry):
                continue
            if name == "building":
                footprints, _ = individual_polygons(geometry)
                nearby = footprints[shapely.intersects(extent, footprints)]
                self.features.extend(
                    (name, footprint, properties) for footprint in nearby
                )
            elif (
                name == "transportation"
                and geometry.geom_type == "MultiLineString"
                and properties.get("brunnel") == "bridge"
                and properties.get("class") in GRADE_LIMITS
                and properties.get("layer", 0) > 0
            ):
                axes = shapely.get_parts(shapely.line_merge(geometry, directed=True))
                self.features.extend(
                    (name, axis, properties)
                    for axis in axes[shapely.intersects(extent, axes)]
                )
            else:
                self.features.append((name, geometry, properties))

    def _tile_building_rows(self, tile, data, *, select, ids=None):
        for _, geometry, tags in self.metric_features(
            {"tile": tile}, ("building",), data, select=select, ids=ids
        ):
            footprints, _ = individual_polygons(geometry)
            yield from ((footprint, tags) for footprint in footprints)

    def building_observations(self, extent, *, select=None):
        radius = max(abs(bound) for bound in extent.bounds)
        vectors = self.road_terrain.vectors
        shapely.prepare(extent)
        if radius <= self._radius:
            seeds = [
                (footprint, tags)
                for name, footprint, tags in self.features
                if name == "building"
                and (select is None or select(name, tags))
                and extent.intersects(footprint)
            ]
        else:
            seeds = [
                (footprint, tags)
                for tile in covering_tiles(self.lat, self.lon, radius, VECTOR_ZOOM)
                if tile in vectors
                for footprint, tags in self._tile_building_rows(
                    tile, vectors[tile], select=select
                )
                if extent.intersects(footprint)
            ]
        ids = {tags["id"] for _, tags in seeds if tags.get("id")}
        if not ids or len(vectors) < 2:
            return tuple(seeds)
        occurrences = Counter(
            feature_id
            for data in vectors.values()
            for feature in data.get("building", {}).get("features", ())
            if (feature_id := feature["properties"].get("id", feature.get("id"))) in ids
        )
        repeated = {
            feature_id for feature_id, count in occurrences.items() if count > 1
        }
        if not repeated:
            return recover_seams(self, tuple(seeds), select)
        copies = [
            row
            for tile, data in sorted(vectors.items())
            for row in self._tile_building_rows(tile, data, select=select, ids=repeated)
        ]
        recovered = {tags["id"] for _, tags in copies}
        rows = (*copies, *(row for row in seeds if row[1].get("id") not in recovered))
        return recover_seams(self, rows, select)

    def buildings_in(self, extent, *, select=None):
        outlines, _ = canonical_building_footprints(
            self.building_observations(extent, select=select)
        )
        yield from (
            outline
            for outline, tags in outlines
            if extent.intersects(outline)
            and building_footprint_omission(outline, tags) is None
        )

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
        return self.road_terrain.route_graph(self._road_transport)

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
        graph = self._road_route_graph
        approaches = mapped_approaches(graph, self.metric)
        features = [
            (line, tags)
            for tile, layer in self._road_transport.items()
            for _, line, tags in self.metric_features(
                {"tile": tile}, ("transportation",), {"transportation": layer}
            )
            if not tags.get("brunnel")
            and not tags.get("layer", 0)
            and bridge_contact_kind(tags) == "motor"
            and tags.get("class") in (*ROAD_WIDTH, "rail", "transit")
            and "LineString" in line.geom_type
        ]
        features.extend(
            (
                shapely.LineString(
                    self.metric(*np.asarray([geography(n.point) for n in path.nodes]).T)
                ),
                dict(path.attributes.tags)
                | ({"id": path.source[1]} if path.source[1] else {}),
            )
            for path in graph.paths
            if path.attributes.domain == ("land", 0, "", "", False)
            and bridge_contact_kind(dict(path.attributes.tags)) != "motor"
        )
        features.extend(
            (line, {"class": "transit", "subclass": "tram"})
            for line in self.street_tram_lines
        )
        return approaches, features

    @cached_property
    def road_clearance_index(self):
        return LowerRouteIndex(self.road_bridge_context[1])

    @cached_property
    def busway_bridge_approaches(self):
        return mapped_carriageway_approaches(
            self._road_route_graph, self.metric, "busway"
        )

    @cached_property
    def service_bridge_approaches(self):
        return mapped_carriageway_approaches(
            self._road_route_graph, self.metric, "service"
        )

    @cached_property
    def road_bridge_ramps(self):
        return mapped_bridge_ramps(
            self._road_route_graph, self.metric, self.road_bridge_context[0]
        )

    @cached_property
    def active_bridge_approaches(self):
        return {
            mode: mapped_approaches(self._road_route_graph, self.metric, mode=mode)
            for mode in ("walk", "bicycle")
        }

    @cached_property
    def active_bridge_ramps(self):
        return {
            mode: mapped_bridge_ramps(
                self._road_route_graph,
                self.metric,
                contacts,
                mode=mode,
            )
            for mode, contacts in self.active_bridge_approaches.items()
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

    def shared_bridge_feeders(self, layer, outline):
        return mapped_bridge_feeders(
            self._road_route_graph,
            self.metric,
            self.active_bridge_approaches["bicycle"],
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
            spec = tile_source(kind, tile, self._snapshot)
            url = spec[2]
            if self._pins is not None and url not in self._pins:
                return None
            receipt = acquire(
                spec,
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
            return enrich_transportation(
                data, self._transport_attributes, self._rail_designs, tile=tile
            ).get("transportation")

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
                source_ids = tuple(
                    dict.fromkeys(p.source[1] for p in (a, b) if p.source[1])
                )
                if source_ids:
                    tags["seam_source_ids"] = source_ids
                joined.append((axis, tags))
        return tuple(joined)

    @cached_property
    def open_light_rail_courses(self):
        return open_light_rail_courses(self.transport_graph, self.metric, self.features)

    @cached_property
    def surface_rail_courses(self):
        return (
            *surface_rail_courses(self.transport_graph, self.metric),
            *self.open_light_rail_courses,
        )

    @cached_property
    def surface_rail_lines(self):
        if self.transport_graph.rail_geometry is None:
            courses = self.surface_rail_courses
        else:
            courses = (
                *surface_rail_courses(
                    self.transport_graph, self.metric, source_only=True
                ),
                *self.open_light_rail_courses,
            )
        return tuple(line for _, line in courses)

    @cached_property
    def street_tram_formation(self):
        return self.road_terrain.tram_formation(
            self.transport_graph, self.metric, self.features
        )

    @cached_property
    def street_tram_lines(self):
        return self.street_tram_formation.axes

    def metric(self, longitude, latitude):
        return local_metric(longitude, latitude, (self.lon, self.lat), self.metres)

    def vector_layers(self, receipt, *, layers=LOCAL_LAYERS, water_controls_only=False):
        filters = {"landuse": is_water_control}
        shared = {}
        if water_controls_only:
            filters["poi"] = is_water_control
            if layers == LOCAL_LAYERS:
                key = receipt.get("url"), receipt.get("sha256")
                shared = getattr(self, "_regional_road_layers", {}).pop(key, {})
                if shared:
                    layers = tuple(name for name in layers if name not in ROAD_LAYERS)
        data = shared | decode_vector(
            receipt, layers=layers, filters=filters, compact_paths=True,
            packed_polygons=("building",) if water_controls_only else (),
        )
        data = {name: layer for name, layer in data.items() if name != "landcover"}
        landuse = data.pop("landuse", None)
        if landuse is not None:
            controls = [
                feature
                for feature in landuse["features"]
                if is_water_control(feature["properties"])
            ]
            if controls:
                data["landuse"] = landuse | {"features": controls}
        if self.dry_intermittent_ids and "water" in data:
            water = data["water"]
            water["features"] = [
                feature
                for feature in water["features"]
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
        ids=None,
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
            if name == "landcover":
                continue
            if name not in data:
                continue
            layer = data[name]

            def local(points, extent=layer["extent"]):
                lat, lon = tile_geography(points, extent, tile)
                return project(lon, lat)

            # Amortize the geographic projection across a bounded group of
            # features, keeping multipart geometry and source ordering intact.
            geometries, properties = [], []

            for feature in layer["features"]:
                tags = feature["properties"]
                if ids is not None and tags.get("id", feature.get("id")) not in ids:
                    continue
                if name == "landuse" and not is_water_control(tags):
                    continue
                if (
                    name == "water"
                    and not include_dry
                    and self.dry_intermittent_ids
                    and dry_still_water(feature, self.dry_intermittent_ids)
                ):
                    continue
                if select is not None and not select(name, tags):
                    continue
                preserves_id = name in {
                    "building",
                    "transportation",
                    "water",
                    "waterway",
                } or (name in WATER_CONTROL_LAYERS and is_water_control(tags))
                if (
                    (preserve_ids or preserves_id)
                    and "id" not in tags
                    and feature.get("id")
                ):
                    tags = tags | {"id": feature["id"]}
                geometries.append(feature["geometry"])
                properties.append(tags)
                if len(geometries) == 256:
                    yield from _projected_batch(name, geometries, properties, local)
                    geometries.clear()
                    properties.clear()
            if geometries:
                yield from _projected_batch(name, geometries, properties, local)


def _projected_batch(name, geometries, properties, local):
    for geometry, tags in zip(tile_shapes(geometries, project=local), properties, strict=True):
        yield name, geometry, tags
