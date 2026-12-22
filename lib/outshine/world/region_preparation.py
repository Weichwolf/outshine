"""Prepare pinned sources and fitted regional context for a reference view."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from itertools import islice

import numpy as np
import shapely

from outshine.architecture.transport.bridge_approach import (
    APPROACH_SEARCH,
    bridge_approaches,
)
from outshine.architecture.transport.bridges import plan_water_crossings
from outshine.architecture.transport.viaducts import local_viaducts
from outshine.geometry.geodesy import LocalMetricFrame
from outshine.sources.coverage import check_source_pins
from outshine.sources.elevation import Elevation, dem_longitude
from outshine.sources.raster_elevation import RasterSamples
from outshine.sources.vector_geometry import tile_rect
from outshine.terrain.horizon import terrain_horizon
from outshine.terrain.lattice import terrain_grid
from outshine.terrain.open_trails import observed_trail_finishes
from outshine.vegetation.canopy_light import CROWN_LIGHT_RADIUS, STAND_LIGHT_BLEND_M
from outshine.vegetation.canopy_survey import CanopySurvey
from outshine.vegetation.landscape_cover import LANDSCAPE_REACH_M
from outshine.vegetation.regional_canopy import CROWN_HEIGHT_M
from outshine.vegetation.sparse_canopy import SPARSE_PROFILES
from outshine.vegetation.woodland_sites import CANOPY_SCALE, MIN_STEM_SPACING_M
from outshine.water.bed_soundings import with_bed_soundings
from outshine.water.channel_stage import terrain_supported_channel_stages
from outshine.water.coastal_shoreline import (
    ShorelineChange,
    refine_coastal_shorelines,
    refine_natural_shorelines,
)
from outshine.water.coastal_survey import CoastalSurvey
from outshine.water.connected_water import WATER_CONTROL_LAYERS, is_water_feature
from outshine.water.dry_channels import with_dry_channel_footprints
from outshine.water.inventory_footprints import inventory_water_features
from outshine.water.mapped_lagoon import lagoon_profiles
from outshine.water.river_control import RiverControl
from outshine.water.tidal_exposure import refine_tidal_exposure
from outshine.water.water_surface import WaterBody, water_bodies, with_still_water_beds

from . import LOCAL_RADIUS_M
from .regional import (
    RegionalTransport,
    bridgehead_sources,
    regional_sources,
    regional_transport,
    skyline_sources,
)
from .sources import LocalScene
from .waterway_sources import waterway_features

# Fine and intermediate ground cover need full crown context around every
# sample. Keep the incomplete-source taper outside this geographic window.
CANOPY_CONTEXT_M = (
    LANDSCAPE_REACH_M + STAND_LIGHT_BLEND_M + MIN_STEM_SPACING_M
    + CROWN_LIGHT_RADIUS * max(
        0.54 * CROWN_HEIGHT_M * CANOPY_SCALE[1],
        max(0.65 * profile.height[1] for profile in SPARSE_PROFILES),
    )
)


@dataclass(frozen=True, slots=True, eq=False)
class PreparedRegion:
    source: LocalScene
    snapshot: str
    frame: LocalMetricFrame
    domain: shapely.Geometry
    viaducts: Sequence
    approaches: Sequence
    crossings: Sequence
    canopy_survey: CanopySurvey | None
    bridgeheads: Callable
    far: np.ndarray
    faces: np.ndarray
    far_elevations: np.ndarray
    skyline: Sequence
    terrain_cover_sources: tuple
    base_receipts: tuple
    transport: RegionalTransport
    gravel_trails: Sequence
    rocky_trails: Sequence
    water_plan: tuple[WaterBody, ...]
    pending_channel_approaches: tuple[WaterBody, ...]
    shoreline_changes: tuple[ShorelineChange, ...]
    mapped_lagoons: dict
    coastal_survey: CoastalSurvey | None


def local_bridge_approaches(source, spans, domain, region):
    if not spans:
        return []
    features = []
    for receipt in region:
        if receipt["kind"] != "vector":
            continue
        nw, se = tile_rect(source, receipt["tile"])
        tile = shapely.box(*np.minimum(nw, se), *np.maximum(nw, se))
        if tile.intersects(domain):
            features.extend(
                (name, geom, tags)
                for name, geom, tags in source.metric_features(
                    receipt, ("transportation", "water")
                )
                if geom.intersects(domain)
            )
    water = shapely.union_all(
        [shapely.make_valid(geom) for name, geom, _ in features if name == "water"]
    )
    return bridge_approaches(spans, features, source.covered_height, water)


def fitted_water_crossings(source, domain, water_plan, owned):
    axes = [
        geom
        for name, geom, tags in source.features
        if name == "transportation"
        and tags.get("brunnel") == "bridge"
        and geom.geom_type.endswith("LineString")
        and geom.intersects(domain)
    ]
    if not axes:
        return
    routes = shapely.STRtree(axes)
    water = shapely.union_all(
        [
            body.footprint
            for body in water_plan
            if not body.pending_culvert
            and len(routes.query(body.footprint, "intersects"))
        ]
    )
    yield from plan_water_crossings(
        source.features,
        domain,
        water,
        source.covered_height,
        owned=owned,
        profiles=source.water_bridge_profiles,
        bank_context=lambda: getattr(source, "viaduct_context", ()),
        tram_context=lambda: source.tram_bridge_context,
    )


def reference_water(
    source, transport, domain, radius, controls, inventory=(), *, still_water_levels=()
):
    receipts = {
        row["url"]: row
        for row in [*source.receipts, *transport.receipts]
        if row["kind"] == "vector" and not row.get("missing")
    }

    def features():
        mapped, waterway_tiles = [], {}
        layers = ("water", "waterway", *WATER_CONTROL_LAYERS)
        for url, row in sorted(receipts.items()):
            data = transport.nearby.get(url)
            if data is None:
                data = source.vector_layers(row, layers=layers, water_controls_only=True)
                if not getattr(source, "development_land_cover", True):
                    # Stand placement consumes the same water and control features.
                    transport.water_layers[url, row["sha256"]] = {
                        name: layer for name, layer in data.items() if name != "poi"
                    }
            if "waterway" in data:
                waterway_tiles[tuple(row["tile"])] = data["waterway"]
            nw, se = tile_rect(source, row["tile"])
            bounds = shapely.box(*np.minimum(nw, se), *np.maximum(nw, se))
            features = source.metric_features(row, layers, data, select=is_water_feature)
            selected = (
                (name, shape, tags) for name, shape, tags in features
                if name != "waterway" or shape.geom_type not in ("LineString", "MultiLineString")
            )
            while batch := tuple(islice(selected, 512)):
                names, shapes, properties = zip(*batch, strict=True)
                clipped = shapely.intersection(shapely.make_valid(shapes), bounds)
                for name, local, tags in zip(names, clipped, properties, strict=True):
                    if inventory and name == "water" and local.area:
                        mapped.append(local)
                    yield name, local, tags
        yield from waterway_features(waterway_tiles, source.metric)
        if inventory:
            yield from inventory_water_features(source, inventory, domain, mapped)

    # A land-surface mosaic can contain flattened water from a different epoch.
    local_dem = source.elevation(source.receipts, for_water_level=True)
    regional_dem = source.elevation(
        [*source.receipts, *transport.receipts], for_water_level=True
    )
    coarse_dem = (
        regional_dem if regional_dem.detail is None
        else Elevation([*source.receipts, *transport.receipts])
    )

    def height(dem, points, *, allow_missing=False):
        lon, lat = (points / source.metres + [source.lon, source.lat]).T
        values, _ = dem.sample_with_zoom(
            lat, dem_longitude(lon), allow_missing=allow_missing
        )
        return values - source.datum

    samples = terrain_grid(source, radius)[0][:, :2]
    bodies = water_bodies(
        features(),
        domain,
        samples,
        lambda points: height(local_dem, points),
        lambda points: height(regional_dem, points, allow_missing=True),
        source=source,
        controls=tuple(RiverControl.from_recipe(control) for control in controls),
        still_water_levels=still_water_levels,
        coarse_height=lambda points: height(coarse_dem, points, allow_missing=True),
        batch_regional=regional_dem.detail is None,
    )
    return tuple(
        terrain_supported_channel_stages(
            source, bodies, lambda points: height(transport.dem, points, allow_missing=True),
        )
    )


def prepare_region(place, config, fov, focal):
    cache = config["source_cache"]
    pins = config.get("source_pins")
    detail_raster = place.get("terrain_detail_raster", config.get("terrain_detail_raster"))
    source = LocalScene(
        place,
        config["source_snapshot"],
        cache,
        LOCAL_RADIUS_M,
        pins=pins,
        detail_tiles=config.get("terrain_detail_tiles", ()),
        detail_provider=config.get("terrain_detail_provider", "mapterhorn"),
        detail_raster=detail_raster,
        rail_designs=config.get("rail_designs", ()),
        indoor_routes=config.get("indoor_routes", ()),
        buried_rails=config.get("buried_rails", ()),
        suspension_designs=config.get("suspension_designs", ()),
        transport_attributes=config.get("transport_attributes", ()),
        water_bridge_profiles=config.get("water_bridge_profiles", ()),
        masonry_vaults=config.get("masonry_vaults", ()),
        dry_intermittent_ids=place.get(
            "dry_intermittent_ids", config.get("dry_intermittent_ids", ())
        ),
        optimize_bridge_surfaces=config.get("optimize_bridge_surfaces", True),
    )
    canopy_survey = None
    canopy = place.get("canopy_surface_raster", config.get("canopy_surface_raster"))
    height_raster = place.get("canopy_height_raster", config.get("canopy_height_raster"))
    # Historical sparse crown rasters are retained as comparison evidence.
    if height_raster is not None and "sparse_tree_taxon" in height_raster:
        height_raster = None
    refinement_recipe = config.get("canopy_height_refinement")
    if canopy is not None and height_raster is not None:
        raise ValueError("select one canopy observation raster")
    refinement = None
    if refinement_recipe is not None:
        terrain = detail_raster
        if (
            height_raster is None
            or terrain is None
            or refinement_recipe["vertical_datum"] != terrain["elevation"]["vertical_datum"]
        ):
            raise ValueError("lidar canopy requires a direct grid and matching bare earth")
        refinement = CanopySurvey(
            None, refinement_recipe | {"ground": terrain["elevation"]}, cache, pins=pins
        )
    if height_raster is not None:
        canopy_survey = CanopySurvey(
            None, height_raster, cache, pins=pins, refinement=refinement
        )
    elif canopy is not None:
        terrain = detail_raster
        if terrain is None or (
            canopy["vertical_datum"] != terrain["elevation"]["vertical_datum"]
        ):
            raise ValueError(
                "canopy and terrain observations require the same vertical datum"
            )
        canopy_survey = CanopySurvey(
            source.terrain_detail.elevation, canopy, cache, pins=pins
        )
    domain = shapely.box(
        -LOCAL_RADIUS_M, -LOCAL_RADIUS_M, LOCAL_RADIUS_M, LOCAL_RADIUS_M
    )
    viaducts = local_viaducts(
        source.features,
        domain,
        source.covered_height,
        lower_context=lambda: source.road_bridge_context[1],
        suspension_designs=source.suspension_designs,
        datum=source.datum,
        project=source.metric,
        rail_courses=lambda: source.viaduct_rail_courses,
        water_bridge_profiles=source.water_bridge_profiles,
        bridge_context=lambda: source.viaduct_context,
    )
    water = shapely.union_all(
        [
            shapely.make_valid(geom)
            for name, geom, _ in source.features
            if name == "water"
        ]
    )
    crossings = list(
        plan_water_crossings(
            source.features,
            domain,
            water,
            source.covered_height,
            profiles=source.water_bridge_profiles,
            bank_context=lambda: getattr(source, "viaduct_context", ()),
            tram_context=lambda: source.tram_bridge_context,
        )
    )
    spans = [
        *((deck.footprint, deck) for deck in viaducts if deck.carriageways),
        *((crossing.footprint, crossing.span) for crossing in crossings),
    ]
    bridgeheads = partial(
        bridgehead_sources,
        source,
        snapshot=config["source_snapshot"],
        cache=cache,
        pins=pins,
    )
    transport_domain = shapely.union_all(
        [
            shapely.Point(end).buffer(APPROACH_SEARCH)
            for _, span in spans
            for end in (span.origin, span.origin + span.length * span.direction)
        ]
    )
    region = regional_sources(
        source,
        place,
        config["source_snapshot"],
        cache,
        fov,
        transport_domain=transport_domain,
        canopy_context_m=CANOPY_CONTEXT_M,
        pins=pins,
    )
    far, faces, far_elevations, receipts = terrain_horizon(source, cache, LOCAL_RADIUS_M, pins=pins)
    terrain_cover_sources = (
        source,
        place,
        config["source_snapshot"],
        focal,
        cache,
        pins,
    )
    skyline = skyline_sources(
        source,
        place,
        config["source_snapshot"],
        cache,
        focal,
        region,
        pins,
    )
    base_receipts = (
        *source.detail_receipts,
        *(canopy_survey.receipts if canopy_survey is not None else ()),
        *receipts,
        *region,
        *skyline,
    )
    check_source_pins((*source.receipts, *base_receipts), pins)
    approaches = local_bridge_approaches(source, spans, transport_domain, region)
    transport = regional_transport(
        source,
        region,
        focal,
        LOCAL_RADIUS_M,
        viaducts=viaducts,
        local_crossings=crossings,
        local_approaches=approaches,
        connect_bridgeheads=bridgeheads,
    )
    gravel_trails = rocky_trails = ()
    gravel_observations = config.get("gravel_trail_observations", ())
    rocky_observations = config.get("rocky_trail_observations", ())
    if gravel_observations or rocky_observations:
        route_features = [
            (geom, tags)
            for layer, geom, tags in source.features
            if layer == "transportation"
        ]
        gravel_trails = observed_trail_finishes(
            source, route_features, gravel_observations
        )
        rocky_trails = observed_trail_finishes(
            source, route_features, rocky_observations, native_only=True
        )
    still_water_levels = place.get("still_water_levels", config.get("still_water_levels", ()))
    water_plan = reference_water(
        source, transport, domain, LOCAL_RADIUS_M, config.get("water_controls", ()),
        inventory=config.get("water_inventory_footprints", ()),
        still_water_levels=still_water_levels,
    )
    pending_channel_approaches = tuple(
        body for body in water_plan if body.pending_culvert
    )
    water_plan = tuple(body for body in water_plan if not body.pending_culvert)
    shorelines = tuple(config.get("coastal_shorelines", ()))
    if config.get("natural_terrain_relief", True):
        terrain_shorelines = tuple(
            row | {"terrain_relief": True}
            for row in config.get("terrain_shorelines", ())
        )
        shorelines = terrain_shorelines + shorelines
    water_plan, shoreline_changes = refine_coastal_shorelines(
        source, water_plan, shorelines,
    )
    observed_shores = {
        (row.get("water_class", "ocean"), str(row["source_id"])) for row in shorelines
    }
    if tidal := place.get("tidal_exposure", config.get("tidal_exposure")):
        elevation = tidal["elevation"]
        receipt = {"kind": "terrain raster", "url": elevation["url"], "sha256": elevation["sha256"]}
        check_source_pins((receipt,), pins)
        if receipt not in base_receipts:
            base_receipts += (receipt,)
        water_plan, exposed = refine_tidal_exposure(
            source, water_plan, RasterSamples(elevation, cache), tidal["source_id"],
            still_water_levels, elevation["vertical_datum"],
        )
        shoreline_changes += exposed
        observed_shores.add(("ocean", str(tidal["source_id"])))
    coastal_survey = None
    if survey_id := place.get("coastal_survey"):
        coastal_survey = CoastalSurvey(
            source, config["coastal_surveys"][survey_id], cache
        )
        key = coastal_survey.key
        observed_shores.add(key)
        if any(
            (row["water_class"], str(row["source_id"])) == key for row in still_water_levels
        ):
            raise ValueError(f"Conflicting water levels for coastal survey {survey_id}")
        if not any((body.water_class, body.source_id) == key for body in water_plan):
            raise ValueError(
                f"missing mapped water body for coastal survey {survey_id}"
            )
        if shoreline := coastal_survey.recipe.get("shoreline"):
            water_plan, observed = refine_coastal_shorelines(
                source, water_plan, (shoreline | {"source_id": key[1]},),
            )
            if not observed:
                raise ValueError(f"cannot fit observed waterline for coastal survey {survey_id}")
            shoreline_changes += observed
        water_plan = tuple(
            replace(body, level=coastal_survey.level_m - source.datum)
            if (body.water_class, body.source_id) == key
            else body
            for body in water_plan
        )
    if config.get("natural_terrain_relief", True):
        water_plan, inferred = refine_natural_shorelines(
            source, water_plan, domain.buffer(180.0, quad_segs=4),
            observed=observed_shores,
            reservations=tuple(
                contact.footprint for contact in (*crossings, *approaches)
            ),
        )
        shoreline_changes += inferred
    dry_channel_footprints = place.get(
        "dry_channel_footprints", config.get("dry_channel_footprints", ())
    )
    water_plan = with_dry_channel_footprints(source, water_plan, dry_channel_footprints)
    pending_channel_approaches = with_dry_channel_footprints(
        source, pending_channel_approaches, dry_channel_footprints
    )
    water_plan = with_still_water_beds(water_plan, config.get("still_water_beds", ()))
    water_plan = with_bed_soundings(source, water_plan, config.get("bed_soundings", ()))
    crossings.extend(
        fitted_water_crossings(
            source, domain, water_plan, (*crossings, *transport.crossings)
        )
    )
    transport.build_bridges(source, water_plan)
    return PreparedRegion(
        source=source,
        snapshot=config["source_snapshot"],
        frame=LocalMetricFrame(source.lat, source.lon, source.datum, tuple(source.metres)),
        domain=domain,
        viaducts=viaducts,
        approaches=approaches,
        crossings=crossings,
        canopy_survey=canopy_survey,
        bridgeheads=bridgeheads,
        far=far,
        faces=faces,
        far_elevations=far_elevations,
        skyline=skyline,
        terrain_cover_sources=terrain_cover_sources,
        base_receipts=base_receipts,
        transport=transport,
        gravel_trails=gravel_trails,
        rocky_trails=rocky_trails,
        water_plan=water_plan,
        pending_channel_approaches=pending_channel_approaches,
        shoreline_changes=shoreline_changes,
        mapped_lagoons=lagoon_profiles(
            source, water_plan, config.get("mapped_lagoons", ()), cache
        ),
        coastal_survey=coastal_survey,
    )
