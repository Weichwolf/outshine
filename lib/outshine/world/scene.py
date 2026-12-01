"""Camera-driven world products shared by both reference renderers."""

import math
from dataclasses import replace
from datetime import datetime
from functools import cached_property, partial
from weakref import ref

import numpy as np
import shapely

from outshine.architecture.buildings.facade import FacadeView
from outshine.architecture.transport.bridge_approach import (
    APPROACH_SEARCH,
    bridge_approaches,
)
from outshine.architecture.transport.bridges import plan_water_crossings
from outshine.architecture.transport.viaducts import local_viaducts
from outshine.materials.aeolian_sand import (
    COASTAL_IRONSAND,
    ECOREGION_SAND,
    SAND_BED_BLENDS,
    SAND_BED_MATERIALS,
    SAND_PARENT_BLENDS,
    SAND_PROFILES,
    SAND_RUT_BASES,
    SAND_RUT_MATERIALS,
    SAND_TRAIL_SHOULDER_M,
    SAND_VEGETATION_BLENDS,
    WADI_VALLEY_SAND,
    mapped_sand,
)
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.materials.cypress_litter import (
    CYPRESS_FLOOR_BLENDS,
    CYPRESS_FLOOR_SURFACES,
)
from outshine.materials.detail_coordinates import DetailFrame
from outshine.materials.dry_clay import DRY_CLAY
from outshine.materials.palette import SECONDARY_GROUND_BLENDS
from outshine.materials.posidonia_matte import MATTE_BED
from outshine.rendering.solar import solar_disk_transport
from outshine.rendering.spotlights import Spotlight
from outshine.terrain.bank_cover import GRASS_BANK
from outshine.terrain.coastal_granite import (
    COASTAL_GRANITE,
    coastal_granite,
    tidal_weathering,
)
from outshine.terrain.evaporite import (
    EVAPORITE_BLENDS,
    EVAPORITE_PATH,
    EVAPORITE_ROAD,
    EVAPORITE_SURFACES,
    EVAPORITE_UNIT,
    evaporite_weights,
)
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.forest_roadside import (
    FOREST_ROADSIDE,
    SHOULDER_WIDTH_M,
    shoulder_weights,
)
from outshine.terrain.glacial_blocks import GLACIAL_BLOCK, glacial_blocks
from outshine.terrain.granodiorite import GRANODIORITE_UNITS, ROCK_MATERIAL, rock_field
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    MEADOW_MARGIN_M,
    MINERAL_TRAIL_SHOULDER_M,
    ROUTE_MATERIALS,
    SIDEWALK_DUST_FRACTION,
    SIDEWALK_DUST_MARGIN_M,
    SOIL_MATERIALS,
    dirt_road_weights,
    margin_weights,
)
from outshine.terrain.horizon import HORIZON_RANGE_M, terrain_horizon
from outshine.terrain.horizon_cover import distant_cover
from outshine.terrain.land_cover import MAQUIS_FLOORS, MAQUIS_SURFACES
from outshine.terrain.lava_blocks import basalt_bank_field, lava_block_field
from outshine.terrain.limestone_glade import (
    GLADE_BLENDS,
    GLADE_SURFACES,
    glade_exposure_weights,
    mapped_cedar_glades,
    open_glade_mask,
)
from outshine.terrain.mapped_scree import (
    SCREE_BLENDS,
    SCREE_SURFACES,
    mapped_scree,
    scree_field,
)
from outshine.terrain.mineral_roads import (
    MINERAL_ROAD_BLENDS,
    PALE_GRAVEL,
    gravel_apron_draws,
    mapped_mineral_road_plan,
    mineral_road_draws,
)
from outshine.terrain.native_tracks import (
    DRY_ROAD_MATERIALS,
    DRY_TREAD_MATERIALS,
    NATIVE_ROAD,
    NATIVE_SOIL_ROADS,
    refine_steppe_draw,
)
from outshine.terrain.open_trails import (
    DUNE_TRAIL_SHOULDERS,
    DUNE_TRAIL_SURFACES,
    OBSERVED_GRAVEL_TRAIL,
    OPEN_SOIL_FOOTPATH,
    ROCKY_TRAIL_SURFACES,
    TRAIL_BLEND_TARGETS,
    gravel_trail_draws,
    observed_trail_finishes,
)
from outshine.terrain.quartzite import BALDIM_NAMESPACE
from outshine.terrain.sand_erosion import exposed_clay_weights, sand_scarp_relief
from outshine.terrain.sandstone import (
    PENINSULA_SANDSTONE_UNIT,
    SANDSTONE_BLENDS,
    SANDSTONE_RECIPES,
    SERRA_SANDSTONE_UNIT,
    mapped_sandstone,
    mapped_serra_outcrop,
    sandstone_weights,
)
from outshine.terrain.sandstone_relief import (
    PENINSULA_RELIEF_REACH_M,
    peninsula_sandstone_relief,
)
from outshine.terrain.sandstone_talus import sandstone_talus
from outshine.terrain.stone_cover import (
    CRUST_SURFACES,
    CRUST_SUSCEPTIBILITY,
    DAMP_STONE_SURFACES,
    MOSS_STONE_MOISTURE,
    SHORE_STONE_SURFACES,
    SHORE_STONE_SUSCEPTIBILITY,
    STONE_BLEND_BASES,
    shore_stone_weights,
    stone_cover_weights,
)
from outshine.terrain.stone_treads import (
    QUARTZ_TREAD,
    trail_treads,
    tread_sediment_weight,
)
from outshine.terrain.trail_stones import VERGE_STONE, VOLCANIC_VERGE, trail_stones
from outshine.terrain.volcanic import (
    BASALT_BANK_BASES,
    BASALT_BANK_FORM,
    BASALT_BANK_SURFACES,
    VOLCANIC_BASE_MATERIALS,
    VOLCANIC_BASES,
    VOLCANIC_FORMS,
    VOLCANIC_PATHS,
    VOLCANIC_SURFACES,
    basalt_bank_weights,
    coherent_lava_footprint,
    volcanic_near,
    volcanic_weights,
)
from outshine.terrain.woodland_floor import (
    RELIEF_REACH_M,
    trail_litter_weights,
    woodland_floor_relief,
    woodland_relief_prior,
)
from outshine.vegetation import (
    borneo_understory,
    cerrado,
    fynbos,
    guinean_forest,
    paramo,
)
from outshine.vegetation.afromontane_ferns import afromontane_ferns
from outshine.vegetation.aquatic_plants import (
    REACH_M,
    aquatic_batches,
    aquatic_profiles,
    underwater_reach,
)
from outshine.vegetation.atlantic_bog import BLANKET_PEAT, AtlanticBlanketBog
from outshine.vegetation.atlas import DESERT_BIOME, VegetationAtlas
from outshine.vegetation.bank_vegetation import bank_plants
from outshine.vegetation.bryophytes import MAT_REACH_M, MOSS_MAT, woodland_mats
from outshine.vegetation.camelthorn import camelthorn_batches
from outshine.vegetation.canopy_survey import CanopySurvey, surveyed_regrowth
from outshine.vegetation.cerrado_woody import cerrado_woody
from outshine.vegetation.chenopod_shrubland import chenopod_shrubs
from outshine.vegetation.coastal_strand import coastal_strand
from outshine.vegetation.craters_woodland import craters_woodland
from outshine.vegetation.default_cover import GroundVegetationPrior, grass_batches
from outshine.vegetation.eastern_redcedar import redcedar_sites
from outshine.vegetation.eucalypt import (
    EUCALYPT_TAXA,
    eucalypt_batches,
    eucalypt_habitat,
)
from outshine.vegetation.eurasian_steppe import (
    STEPPE_ECOREGIONS,
    track_pressure,
    track_turf_blend,
)
from outshine.vegetation.fallen_branches import fallen_branches
from outshine.vegetation.floor_litter import broadleaf_litter, rooted_trail_litter
from outshine.vegetation.florida_wetlands import (
    CYPRESS_FOREST,
    CYPRESS_SCRUB,
    GLADES_MARSH,
    MARSH_GROUND,
    cypress_batches,
    cypress_floor_exposure,
    glades_landscape,
    surveyed_wetland,
    wetland_graminoids,
)
from outshine.vegetation.foredunes import foredune_batches, foredune_habitat
from outshine.vegetation.grass_cover import GRASS_REACH_M, blades
from outshine.vegetation.kelp import kelp_meshes
from outshine.vegetation.kinabalu import (
    KINABALU_ECOREGION,
    sheltered_sites,
    summit_mask,
    summit_shrubs,
    summit_surfaces,
    summit_tufts,
)
from outshine.vegetation.landscape_cover import (
    landscape_cover,
    raster_window,
    smooth_ramp,
)
from outshine.vegetation.lomas import LomasCover
from outshine.vegetation.mangroves import (
    BAHAMIAN_ANTILLEAN_MANGROVES,
    MANGROVE_GROUND,
    MANGROVE_MARGIN,
    MANGROVE_SEDIMENT,
    mangrove_batches,
    mangrove_margin,
    mangrove_mask,
)
from outshine.vegetation.meadow import meadow_cover
from outshine.vegetation.mediterranean_maquis import (
    MEDITERRANEAN_WOODLANDS,
    maquis_batches,
    maquis_floor_patches,
    maquis_habitat,
    mediterranean_grass_batches,
)
from outshine.vegetation.mediterranean_marsh import (
    MEDITERRANEAN_BIOME,
    REGIONAL_MARSH_REACH_M,
    MediterraneanMarsh,
    marsh_landscape,
)
from outshine.vegetation.mojave_sites import (
    mojave_blackbrush,
    mojave_woodland,
    mojave_yuccas,
)
from outshine.vegetation.mountain_birch import (
    BIRCH_ECOREGION,
    BIRCH_FLOOR,
    BIRCH_PATH,
    birch_batches,
    birch_field,
    birch_mask,
)
from outshine.vegetation.nz_ferns import kiokio_batches
from outshine.vegetation.open_cover import (
    ACACIA_COMMIPHORA_BUSHLANDS,
    MOJAVE_DESERT,
    SONORAN_DESERT,
    RegionalOpenCover,
    cerrado_turf,
    dry_savanna_season,
    planting_surface,
    steppe_turf,
)
from outshine.vegetation.patagonian_shrub import PATAGONIAN_COMMUNITIES
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.plants.macrocystis._detail import KelpDetail
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.sequoia.sempervirens import RADIUS as REDWOOD_RADIUS
from outshine.vegetation.plants.sequoia.sempervirens import REDWOOD_TAXON
from outshine.vegetation.plants.taxodium.distichum import POND_CYPRESS_TAXON_ID
from outshine.vegetation.plants.taxodium.distichum import TAXON_ID as CYPRESS_TAXON
from outshine.vegetation.recorded_trees import recorded_tree_batches
from outshine.vegetation.redwood import (
    OLD_GROWTH_REDWOOD,
    redwood_batches,
    redwood_forms,
    redwood_mask,
)
from outshine.vegetation.regional_canopy import crown_reach
from outshine.vegetation.regional_woody import savanna_woody, steppe_shrubs
from outshine.vegetation.sonoran import SONORAN_PATH, SONORAN_SOIL, sonoran_woody
from outshine.vegetation.understory import redwood_ferns, woodland_cover
from outshine.vegetation.wadi_shrubs import wadi_shrubs
from outshine.vegetation.waterline_plants import waterline_meshes
from outshine.vegetation.wax_palm_pasture import (
    PALM_PASTURE,
    WAX_PALM,
    wax_palm_pasture_batches,
)
from outshine.vegetation.white_sands import white_sands_woody
from outshine.vegetation.wood_pasture import (
    DEHESA_UNIT,
    pasture_batches,
    pasture_grass_patches,
    pasture_mask,
    pasture_trail_turf,
)
from outshine.vegetation.wood_pasture_shrubs import pasture_shrub_batches
from outshine.vegetation.woodland import habitat, tree_batches
from outshine.vegetation.woodland_prior import atlas_woodland, unmapped_woodland
from outshine.vegetation.woodland_roots import TRAIL_ROOT_REACH_M, exposed_trail_roots
from outshine.vegetation.woodland_shrubs import woodland_shrubs
from outshine.vegetation.woodland_sites import MIN_STEM_SPACING_M
from outshine.water.bed_outcrops import (
    OUTCROP_BED_MATERIAL,
    outcrop_regions,
    outcrop_weights,
)
from outshine.water.caustics import sees_caustic_depth, water_caustics
from outshine.water.coastal_survey import CoastalSurvey
from outshine.water.connected_water import WATER_CONTROL_LAYERS, is_water_feature
from outshine.water.mapped_lagoon import LAGOON_CAPTURE_M, lagoon_profiles
from outshine.water.optics import (
    BED_MATERIAL,
    SubmergedView,
    body_optics,
    optics_profiles,
    water_contact,
)
from outshine.water.river_control import RiverControl, control_surfaces
from outshine.water.rock_bed import (
    ROCK_BED_MATERIAL,
    ROCK_REACH_M,
    rock_beds,
    rocky_habitats,
)
from outshine.water.shore_substrate import mineral_shore
from outshine.water.surveyed_reef import (
    LAGOON_BED,
    REEF_BED_MATERIALS,
    SurveyedReef,
)
from outshine.water.water_bed import (
    inferred_beds,
    nearshore_bed,
    shallow_still_water_weight,
)
from outshine.water.water_surface import water_bodies
from outshine.water.waves import water_waves
from outshine.weather.air_profile import aerosol_extinction
from outshine.weather.cloud_profile import (
    cloud_base_km,
    cloud_profile,
    observed_cloud_profile,
)
from outshine.weather.geomagnetic import GeomagneticActivity
from outshine.weather.series import WeatherState
from outshine.weather.visibility import ground_fog, precipitation_veil
from outshine.world.celestial import celestial_bodies
from outshine.world.dry_pan import mapped_dry_pan
from outshine.world.mesh import assemble, terrain_grid
from outshine.world.regional import (
    beyond_region,
    bridgehead_sources,
    regional_marsh_features,
    regional_meshes,
    regional_sources,
    regional_stands,
    regional_transport,
    skyline_meshes,
    skyline_sources,
    stand_sources,
    tile_rect,
    view_sector,
)
from outshine.world.road_terrain import dem_longitude
from outshine.world.sand_deposits import (
    SandVegetationMargin,
    regional_sand,
    sand_deposit,
    sand_margin,
)
from outshine.world.sources import LocalScene

SUPPORT_MATERIALS = {
    "ground": ("ground", "forest floor", "grass"),
    "sidewalk": ("sidewalk", "paving", "unpaved path"),
    "street": ("sidewalk", "paving", "unpaved path", *CARRIAGEWAY_MATERIALS),
    "road": CARRIAGEWAY_MATERIALS,
}
SAVANNA_SURFACES = {
    "ground": "dry savanna soil",
    "grass": "dry savanna soil",
    "unpaved road": "savanna unpaved road",
}
PATAGONIAN_SURFACES = {
    "ground": "patagonian gravel soil",
    "grass": "patagonian gravel soil",
    "unpaved path": "patagonian footpath",
    "unpaved road": "patagonian unpaved road",
}
MOJAVE_SURFACES = {
    "ground": "mojave gravelly sand",
    "grass": "mojave gravelly sand",
    "unpaved path": "mojave footpath",
    "unpaved road": "mojave unpaved road",
}
SONORAN_SURFACES = {
    "ground": SONORAN_SOIL,
    "grass": SONORAN_SOIL,
    "scrub": SONORAN_SOIL,
    "unpaved path": SONORAN_PATH,
}


def soil_surfaces(sample, time):
    if sample is None:
        return {}
    soil = sample.soil
    if soil is None or soil.sand_g_kg is None:
        return {}
    if (
        sample.ecoregion_id == ACACIA_COMMIPHORA_BUSHLANDS
        and dry_savanna_season(time)
        and soil.clay_g_kg is not None
        and 450 <= soil.sand_g_kg <= 650
        and 200 <= soil.clay_g_kg <= 380
    ):
        return SAVANNA_SURFACES
    if (
        sample.potential_community in PATAGONIAN_COMMUNITIES
        and soil.coarse_fragments_pct is not None
        and 450 <= soil.sand_g_kg <= 750
        and soil.coarse_fragments_pct >= 5
    ):
        return PATAGONIAN_SURFACES
    if (
        sample.ecoregion_id == MOJAVE_DESERT
        and soil.sand_g_kg >= 490
        and soil.coarse_fragments_pct is not None
        and soil.coarse_fragments_pct >= 5
    ):
        return MOJAVE_SURFACES
    if (
        sample.ecoregion_id == SONORAN_DESERT
        and 400 <= soil.sand_g_kg <= 800
        and soil.coarse_fragments_pct is not None
        and soil.coarse_fragments_pct >= 5
    ):
        return SONORAN_SURFACES
    return {}


def direction(bearing, altitude):
    yaw, pitch = np.deg2rad([bearing, altitude])
    return np.array(
        [np.sin(yaw) * np.cos(pitch), np.cos(yaw) * np.cos(pitch), np.sin(pitch)]
    )


def support_height(mesh, xy=(0.0, 0.0)):
    vertices, faces = mesh
    if not len(faces):
        return np.empty(0)
    tri = np.asarray(vertices)[np.asarray(faces, dtype=int)]
    a, b, c = tri.transpose(1, 0, 2)
    edge = b - a
    side = c - a
    cross = lambda p, q: p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]
    det = cross(edge, side)
    keep = abs(det) > 1e-12
    point = np.asarray(xy) - a[keep, :2]
    w = cross(point, side[keep]) / det[keep]
    v = cross(edge[keep], point) / det[keep]
    hits = (w >= -1e-7) & (v >= -1e-7) & (w + v <= 1 + 1e-7)
    return (a[keep, 2] + w * edge[keep, 2] + v * side[keep, 2])[hits]


def track_draw_mesh(vertices, triangles):
    """Keep shared vertices within the draw batch and leave route support intact."""
    points = np.asarray(vertices)[triangles].reshape(-1, 3)
    visible, indices = np.unique(points, axis=0, return_inverse=True)
    return visible, indices.reshape(triangles.shape)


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


def reference_water(source, transport, domain, radius, controls):
    receipts = {
        row["url"]: row
        for row in [*source.receipts, *transport.receipts]
        if row["kind"] == "vector"
    }

    def features():
        for url, row in receipts.items():
            nw, se = tile_rect(source, row["tile"])
            bounds = shapely.box(*np.minimum(nw, se), *np.maximum(nw, se))
            for name, shape, tags in source.metric_features(
                row,
                ("water", "waterway", *WATER_CONTROL_LAYERS),
                transport.nearby.get(url),
                select=is_water_feature,
            ):
                yield name, shapely.make_valid(shape).intersection(bounds), tags

    # A land-surface mosaic can contain flattened water from a different epoch.
    local_dem = source.elevation(source.receipts, for_water_level=True)
    regional_dem = source.elevation(
        [*source.receipts, *transport.receipts], for_water_level=True
    )

    def height(dem, points, *, allow_missing=False):
        lon, lat = (points / source.metres + [source.lon, source.lat]).T
        values, _ = dem.sample_with_zoom(
            lat, dem_longitude(lon), allow_missing=allow_missing
        )
        return values - source.datum

    samples = terrain_grid(source, radius)[0][:, :2]
    return tuple(
        water_bodies(
            features(),
            domain,
            samples,
            lambda points: height(local_dem, points),
            lambda points: height(regional_dem, points, allow_missing=True),
            source=source,
            controls=tuple(RiverControl.from_recipe(control) for control in controls),
        )
    )


class ReferenceScene:
    gravel_trails = ()
    rocky_trails = ()
    stone_treads = None

    def __init__(self, place, config):
        cache = config["source_cache"]
        self.utc = datetime.fromisoformat(place.get("utc", config["utc"]))
        activity = place.get("geomagnetic_activity", config.get("geomagnetic_activity"))
        self.geomagnetic_activity = (
            GeomagneticActivity(**activity) if activity is not None else None
        )
        self.exposure_ev = float(place.get("exposure_ev", 0.0))
        if not math.isfinite(self.exposure_ev):
            raise ValueError("camera exposure requires finite compensation in stops")
        lights = (Spotlight(**values) for values in config.get("spotlights", ()))
        self.spotlights = tuple(light for light in lights if light.intensity_cd > 0)
        pins = config.get("source_pins")
        self.source = LocalScene(
            place,
            config["source_snapshot"],
            cache,
            250,
            pins=pins,
            detail_tiles=config.get("terrain_detail_tiles", ()),
            detail_provider=config.get("terrain_detail_provider", "mapterhorn"),
            detail_raster=config.get("terrain_detail_raster"),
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
        )
        self.canopy_survey = None
        if (canopy := config.get("canopy_surface_raster")) is not None:
            terrain = config.get("terrain_detail_raster")
            if terrain is None or (
                canopy["vertical_datum"] != terrain["elevation"]["vertical_datum"]
            ):
                raise ValueError(
                    "canopy and terrain observations require the same vertical datum"
                )
            self.canopy_survey = CanopySurvey(
                self.source.terrain_detail.elevation, canopy, cache, pins=pins
            )
        domain = shapely.box(-250, -250, 250, 250)
        self.viaducts = local_viaducts(
            self.source.features,
            domain,
            self.source.covered_height,
            lower_context=lambda: self.source.road_bridge_context[1],
            suspension_designs=self.source.suspension_designs,
            datum=self.source.datum,
            project=self.source.metric,
            rail_courses=lambda: self.source.viaduct_rail_courses,
            water_bridge_profiles=self.source.water_bridge_profiles,
            truss_context=lambda: self.source.viaduct_context,
        )
        water = shapely.union_all(
            [
                shapely.make_valid(geom)
                for name, geom, _ in self.source.features
                if name == "water"
            ]
        )
        crossings = list(
            plan_water_crossings(
                self.source.features,
                domain,
                water,
                self.source.covered_height,
                profiles=self.source.water_bridge_profiles,
                tram_context=lambda: self.source.tram_bridge_context,
            )
        )
        spans = [
            *((deck.footprint, deck) for deck in self.viaducts if deck.carriageways),
            *((crossing.footprint, crossing.span) for crossing in crossings),
        ]
        self.fov = place.get("vertical_fov_deg", config["vertical_fov_deg"])
        self.focal = 360 / math.tan(math.radians(self.fov) / 2)
        self.canopy_seed = config["seed"]
        self.bridgeheads = partial(
            bridgehead_sources,
            self.source,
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
            self.source,
            place,
            config["source_snapshot"],
            cache,
            self.fov,
            transport_domain=transport_domain,
            pins=pins,
        )
        self.far, self.faces, receipts = terrain_horizon(
            self.source, cache, 250, pins=pins
        )
        self.terrain_cover_sources = (
            self.source,
            place,
            config["source_snapshot"],
            self.focal,
            cache,
            pins,
        )
        self.skyline = skyline_sources(
            self.source,
            place,
            config["source_snapshot"],
            cache,
            self.focal,
            region,
            pins,
        )
        self._base_receipts = (
            *self.source.detail_receipts,
            *((self.canopy_survey.receipt,) if self.canopy_survey is not None else ()),
            *receipts,
            *region,
            *self.skyline,
        )
        if pins is not None:
            for row in (*self.source.receipts, *self._base_receipts):
                url = row["url"]
                if url not in pins or pins[url] != row.get("sha256"):
                    raise ValueError(f"Unpinned or changed reference source: {url}")
        approaches = local_bridge_approaches(
            self.source, spans, transport_domain, region
        )
        self.transport = regional_transport(
            self.source,
            region,
            self.focal,
            250,
            viaducts=self.viaducts,
            local_crossings=crossings,
            local_approaches=approaches,
            connect_bridgeheads=self.bridgeheads,
        )
        gravel_observations = config.get("gravel_trail_observations", ())
        rocky_observations = config.get("rocky_trail_observations", ())
        if gravel_observations or rocky_observations:
            route_features = [
                (geom, tags)
                for layer, geom, tags in self.source.features
                if layer == "transportation"
            ]
            self.gravel_trails = observed_trail_finishes(
                self.source, route_features, gravel_observations
            )
            self.rocky_trails = observed_trail_finishes(
                self.source, route_features, rocky_observations, native_only=True
            )
        self.water_plan = reference_water(
            self.source, self.transport, domain, 250, config.get("water_controls", ())
        )
        self.coastal_survey = None
        if survey_id := place.get("coastal_survey"):
            self.coastal_survey = CoastalSurvey(
                self.source, config["coastal_surveys"][survey_id], cache
            )
            key = self.coastal_survey.key
            if not any(
                (body.water_class, body.source_id) == key for body in self.water_plan
            ):
                raise ValueError(
                    f"missing mapped water body for coastal survey {survey_id}"
                )
            self.water_plan = tuple(
                replace(body, level=self.coastal_survey.level_m - self.source.datum)
                if (body.water_class, body.source_id) == key
                else body
                for body in self.water_plan
            )
        self.transport.build_bridges(self.source, self.water_plan)
        xy = place.get("offset_east_north_m", (0.0, 0.0))
        contact = water_contact(self.source, self.water_plan, xy)
        water_offset = place.get("water_eye_offset_m")
        if water_offset is not None:
            if (
                contact is None
                or not math.isfinite(water_offset)
                or "absolute_eye_m" in place
            ):
                raise ValueError(
                    f"{place['id']}: water-relative camera needs a water contact"
                )
            view_z = contact[0] + water_offset
        elif "absolute_eye_m" in place:
            view_z = place["absolute_eye_m"] - self.source.datum
        else:
            view_z = self.source.height(np.array([xy]))[0] + config["eye_height_m"]
        utc = self.utc
        atlas_path = config.get("vegetation_atlas")
        atlas = VegetationAtlas(atlas_path) if atlas_path is not None else None
        self.serra_outcrop = mapped_serra_outcrop(atlas, self.source)
        self.mineral_roads, self.gravel_tyres = (
            mapped_mineral_road_plan(self.source, atlas.mineral_road_tiles)
            if atlas is not None and atlas.mineral_road_tiles else ({}, None)
        )
        sample = atlas.sample(self.source.lat, self.source.lon) if atlas else None
        self.ground_vegetation_prior = GroundVegetationPrior.from_site(
            self.source.lat, utc, sample.biome_id if sample else None,
            elevation_m=self.source.datum,
        )
        self.birch_atlas = (
            atlas if sample and sample.ecoregion_id == BIRCH_ECOREGION else None
        )
        self.eucalypt_atlas = (
            atlas
            if sample
            and any(taxon in sample.native_candidates for taxon in EUCALYPT_TAXA)
            else None
        )
        self.summit_atlas = (
            atlas if sample and sample.ecoregion_id == KINABALU_ECOREGION else None
        )
        self.mangrove_atlas = (
            atlas
            if sample and sample.ecoregion_id == BAHAMIAN_ANTILLEAN_MANGROVES
            else None
        )
        self.redwood_atlas = (
            atlas
            if sample
            and REDWOOD_TAXON in sample.native_candidates
            and OLD_GROWTH_REDWOOD in atlas.observation_indices
            else None
        )
        self.soil_surfaces = soil_surfaces(sample, utc)
        self.cedar_glade_atlas = (
            atlas if mapped_cedar_glades(atlas, self.source) else None
        )
        self.redcedar = (
            partial(redcedar_sites, self.cedar_glade_atlas, self.source)
            if self.cedar_glade_atlas is not None
            else None
        )
        self.evaporite_atlas = (
            atlas
            if sample and sample.geology and sample.geology.map_unit == EVAPORITE_UNIT
            else None
        )
        self.native_road_material = None
        if self.evaporite_atlas is not None:
            self.native_road_material = EVAPORITE_ROAD
        elif sample and sample.ecoregion_id in (
            *STEPPE_ECOREGIONS, *cerrado.OPEN_SAVANNA_REGIONS
        ):
            self.native_road_material = NATIVE_ROAD
        elif sample and sample.biome_id == DESERT_BIOME:
            self.native_road_material = DRY_ROAD_MATERIALS[
                self.soil_surfaces.get("ground", "ground")
            ]
        self.sand, self.sand_footprint = (
            sand_deposit(
                atlas,
                self.source,
                (*self.source.receipts, *self.transport.receipts),
                domain.union(view_sector(place, self.focal, HORIZON_RANGE_M)),
            )
            if atlas
            else (None, None)
        )
        self.dry_pan = (
            mapped_dry_pan(
                self.source,
                (*self.source.receipts, *self.transport.receipts),
                atlas.dry_pans,
            )
            if atlas and atlas.dry_pans
            else None
        )
        if self.sand_footprint is not None:
            self.sand_area = self.sand_footprint.intersection(domain.buffer(2))
        else:
            self.sand = (
                SAND_PROFILES.get(ECOREGION_SAND.get(sample.ecoregion_id))
                if sample
                else None
            )
            self.sand_area = mapped_sand(self.source.features)
        if self.sand_area is not None and self.sand_area.is_empty:
            self.sand_area = None
            if self.sand_footprint is None:
                self.sand = None
        self.sand_vegetation_margin = (
            SandVegetationMargin(
                self.sand, self.sand_footprint, self.source, self.canopy_seed ^ 0xEA63
            )
            if self.sand_footprint is not None and self.sand.vegetation_margin_m
            else None
        )
        substrate_breaks = []
        self.scree_deposit = mapped_scree(
            self.source.features,
            self.sand_area,
            source=self.source,
            seed=self.canopy_seed,
            crust=coherent_lava_footprint(atlas, self.source, 250) if atlas else None,
        )
        if self.scree_deposit is not None:
            substrate_breaks.extend(self.scree_deposit.breaks(domain))
        self.sand_edge = self.sand_core = self.sand_inner = None
        if self.sand_footprint is not None and (
            self.sand.transition_m or self.sand.tread_transition_width
        ):
            tread_width = self.sand.tread_transition_width
            self.sand_edge = self.sand_footprint.boundary
            if tread_width:
                self.sand_core = self.sand_footprint.buffer(-tread_width, quad_segs=2)
                substrate_breaks.append(self.sand_core.boundary)
            if self.sand.transition_m:
                self.sand_inner = (
                    self.sand_core.boundary
                    if tread_width == self.sand.transition_m
                    else self.sand_footprint.buffer(
                        -self.sand.transition_m, quad_segs=2
                    ).boundary
                )
                if tread_width != self.sand.transition_m:
                    substrate_breaks.append(self.sand_inner)
        if self.dry_pan is not None:
            substrate_breaks.extend((self.dry_pan.edge, self.dry_pan.inner_edge))
        self.woodland_prior = None
        self.stand_reach = max(250, crown_reach(self.focal)) + MIN_STEM_SPACING_M
        self.wood_pasture_atlas = None
        if atlas is not None and DEHESA_UNIT in atlas.observation_indices:
            delta = self.stand_reach / self.source.metres
            origin = np.array([self.source.lon, self.source.lat])
            bounds = (*(origin - delta), *(origin + delta))
            if atlas.contains_observations(bounds, (DEHESA_UNIT,)):
                self.wood_pasture_atlas = atlas
        if atlas is not None:
            woodland = atlas_woodland(atlas, self.source, self.stand_reach)
            observed_woodland = atlas_woodland(
                atlas, self.source, self.stand_reach, observed=True
            )
            if not (woodland.is_empty and observed_woodland.is_empty):
                reserves = [body.footprint for body in self.water_plan]
                if self.sand_footprint is not None:
                    reserves.append(self.sand_footprint)
                if self.dry_pan is not None:
                    reserves.append(self.dry_pan.footprint)
                if self.serra_outcrop is not None:
                    reserves.append(self.serra_outcrop)
                self.woodland_prior = unmapped_woodland(
                    woodland, self.stand_sources.features, reserves,
                    observed=observed_woodland,
                )
        volcanic_trails = atlas is not None and volcanic_near(atlas, self.source, 250)
        self.local = assemble(
            self.source,
            250,
            self.viaducts,
            approaches,
            crossings=crossings,
            water_plan=self.water_plan,
            facade_view=FacadeView(tuple(xy), self.focal, view_z),
            blend_mineral_trails=(
                self.soil_surfaces is MOJAVE_SURFACES
                or self.soil_surfaces is SONORAN_SURFACES
                or self.evaporite_atlas is not None
                or volcanic_trails
            ),
            blend_open_trails=not any(
                (
                    self.soil_surfaces,
                    self.sand_footprint is not None and self.sand.transition_m,
                    self.dry_pan is not None,
                    self.birch_atlas is not None,
                    self.mangrove_atlas is not None,
                    self.cedar_glade_atlas is not None,
                    self.summit_atlas is not None,
                    sample
                    and sample.geology
                    and sample.geology.map_unit not in (*BLANKET_PEAT, PENINSULA_SANDSTONE_UNIT)
                    and not sample.geology.map_unit.startswith(f"{BALDIM_NAMESPACE}:"),
                )
            ),
            blend_dune_trails=(
                self.sand_vegetation_margin is not None
                and self.sand.tread_transition_m is not None
            ),
            native_dirt=self.native_road_material in (EVAPORITE_ROAD, NATIVE_ROAD),
            native_trails=volcanic_trails
            or (
                self.sand_area is not None
                and self.sand is not None
                and self.sand.tread_transition_m is not None
            ),
            dryland_tracks=self.native_road_material in DRY_TREAD_MATERIALS,
            trail_track_observations=config.get("trail_track_observations", ()),
            sand_area=self.sand_area,
            substrate_breaks=substrate_breaks,
            woodland_prior=self.woodland_prior,
        )
        if self.sand_area is not None and self.sand is not None and self.sand.erosion:
            self.refine_sand_scarp(domain)
        self.refine_peninsula_sandstone(atlas, np.asarray(xy))
        self.stone_treads = trail_treads(
            self.local, np.asarray(xy), self.rocky_trails, self.canopy_seed,
        )
        has_verge_rock = any(
            trail.verge_rock == VOLCANIC_VERGE for trail in self.rocky_trails
        )
        if not has_verge_rock:
            self.refine_woodland_floor(atlas, np.asarray(xy))
        replaced = {
            network.outline
            for network in self.local.bridge_networks
            if network.outline is not None
        }
        self.viaducts = (
            *(deck for deck in self.viaducts if deck.footprint not in replaced),
            *self.local.bridge_networks,
            *self.local.road_bridges,
        )
        survey = () if self.coastal_survey is None else (self.coastal_survey.recipe,)
        self.aquatic_profiles = aquatic_profiles(
            (*config.get("water_vegetation", ()), *survey)
        )
        self.water_optics = optics_profiles((*config.get("water_optics", ()), *survey))
        self.mapped_lagoons = lagoon_profiles(
            self.source, self.water_plan, config.get("mapped_lagoons", ()), cache
        )
        self.rocky_habitats = rocky_habitats(config.get("rocky_beds", ()))
        self.water_bed = nearshore_bed(
            self.local.shore, domain, source=self.source, optics=self.water_optics
        )
        self.look = direction(place["heading_deg"], place["pitch_deg"])
        self.mineral_shore = (
            mineral_shore(
                self.local.shore,
                atlas.shore_substrates,
                sand=self.sand,
                sand_area=self.sand_area,
            )
            if atlas
            else None
        )
        if (
            self.sand_edge is not None
            and self.mineral_shore
            and self.sand.wet is not None
        ):
            self.sand_edge = self.sand_edge.difference(
                self.mineral_shore.contact.buffer(
                    max(self.sand.transition_m, self.sand.tread_transition_width),
                    quad_segs=2,
                )
            )
        self.bare_shore = self.mineral_shore.bare if self.mineral_shore else None
        self.rocks = (
            rock_field(
                atlas,
                self.source,
                self.local,
                np.asarray(xy),
                self.canopy_seed,
                exclusion=self.bare_shore,
            )
            if atlas is not None
            and GRANODIORITE_UNITS.intersection(atlas.geology_indices)
            else None
        )
        self.talus = sandstone_talus(
            atlas,
            self.source,
            self.local,
            np.asarray(xy),
            self.canopy_seed,
            exclusion=self.bare_shore,
        )
        self.coastal_rocks = coastal_granite(
            atlas, self.source, self.local, np.asarray(xy), self.water_plan, self.canopy_seed,
            lagoons=self.mapped_lagoons,
        )
        exclusions = [
            footprint
            for footprint in (
                self.bare_shore,
                self.rocks.footprints if self.rocks is not None else None,
                self.talus.field.footprints if self.talus is not None else None,
                self.coastal_rocks.footprints if self.coastal_rocks is not None else None,
                self.dry_pan.footprint if self.dry_pan is not None else None,
                self.serra_outcrop,
            )
            if footprint is not None
        ]
        occupied = shapely.union_all(exclusions) if exclusions else None
        self.scree = scree_field(
            self.scree_deposit,
            self.source,
            self.local,
            np.asarray(xy),
            self.canopy_seed,
            exclusion=occupied,
        )
        if self.scree is not None:
            exclusions.append(self.scree.field.footprints)
            occupied = shapely.union_all(exclusions)
        self.lava_blocks = lava_block_field(
            atlas,
            self.source,
            self.local,
            np.asarray(xy),
            self.canopy_seed,
            exclusion=occupied,
            sand=self.sand_area,
        )
        if self.lava_blocks is not None:
            exclusions.append(self.lava_blocks.field.footprints)
            occupied = shapely.union_all(exclusions)
        self.basalt_blocks = basalt_bank_field(
            atlas,
            self.source,
            self.local,
            np.asarray(xy),
            self.canopy_seed,
            exclusion=occupied,
        )
        if self.basalt_blocks is not None:
            exclusions.append(self.basalt_blocks.field.footprints)
            occupied = shapely.union_all(exclusions)
        self.glacial_rocks = glacial_blocks(
            atlas,
            self.source,
            self.local,
            np.asarray(xy),
            self.canopy_seed,
            exclusion=occupied,
        )
        if self.glacial_rocks is not None:
            exclusions.append(self.glacial_rocks.footprints)
            occupied = shapely.union_all(exclusions)
        self.verge_stones = trail_stones(
            self.source,
            self.local,
            np.asarray(xy),
            self.rocky_trails,
            self.canopy_seed,
            exclusion=occupied,
        )
        if self.verge_stones is not None:
            occupied = (
                self.verge_stones.footprints
                if occupied is None
                else occupied.union(self.verge_stones.footprints)
            )
        if has_verge_rock:
            self.refine_woodland_floor(atlas, np.asarray(xy), exclusion=occupied)
        self.plant_exclusion = occupied
        self.open_cover = (
            RegionalOpenCover(atlas, self.source, utc, exclusion=self.plant_exclusion)
            if atlas is not None
            else None
        )
        ground_centre = np.asarray(xy)
        self.fynbos = fynbos.available(self.open_cover, ground_centre, fynbos.REACH_M)
        self.paramo_grassland = paramo.available(
            self.open_cover, ground_centre, paramo.GEOMETRY_REACH_M
        )
        self.polylepis = (
            self.polylepis_evidence
            if paramo.available(self.open_cover, ground_centre, 250, taxon=reticulata.TAXON_ID)
            else None
        )
        self.paramo_woodland = "forest floor" in self.local and paramo.available(
            self.open_cover,
            ground_centre,
            paramo.WOODLAND_FERN.reach,
            taxon=paramo.WOODLAND_FERN.taxon,
        )
        if self.paramo_grassland and "ground" in self.local:
            self.local["ground"] = paramo.ground_relief(
                self.open_cover, self.local, ground_centre, self.canopy_seed
            )
        self.foredunes = (
            foredune_habitat(self.open_cover, self.sand_footprint, self.water_plan)
            if (
                self.open_cover is not None
                and self.sand_vegetation_margin is not None
                and self.sand.sand == COASTAL_IRONSAND
            )
            else None
        )
        self.glades_marsh = atlas is not None and bool(
            GLADES_MARSH.intersection(atlas.observation_indices)
        )
        self.cypress_forest = (
            atlas is not None
            and CYPRESS_TAXON in atlas.species.records
            and bool(CYPRESS_FOREST.intersection(atlas.observation_indices))
        )
        self.cypress_scrub = (
            atlas is not None
            and POND_CYPRESS_TAXON_ID in atlas.species.records
            and bool(CYPRESS_SCRUB.intersection(atlas.observation_indices))
        )
        self.wax_palm_pasture = (
            atlas is not None
            and WAX_PALM.taxon in atlas.species.records
            and PALM_PASTURE in atlas.observation_indices
        )
        self.blanket_bog = AtlanticBlanketBog.from_scene(self.open_cover, self.water_plan)
        self.lomas = LomasCover.from_scene(self.open_cover)
        self.maquis = sample is not None and sample.ecoregion_id == MEDITERRANEAN_WOODLANDS
        self.borneo_forest = (
            partial(borneo_understory.forest_evidence, self.open_cover)
            if sample is not None and sample.botanical_region == "BOR"
            else None
        )
        self.guinean_forest = (
            partial(guinean_forest.forest_evidence, self.open_cover)
            if self.open_cover is not None
            else None
        )
        self.coihue_forest = (
            partial(nitida.stand_evidence, self.open_cover)
            if atlas is not None
            and nitida.TAXON_ID in atlas.species.records
            and any(unit in atlas.observation_indices for unit in nitida.CONAF_UNITS)
            else None
        )
        self.marsh_month = (
            utc.month if sample is not None and sample.biome_id == MEDITERRANEAN_BIOME
            else None
        )
        self.marsh = (
            MediterraneanMarsh.from_scene(self.source, self.water_plan, self.marsh_month)
            if self.marsh_month is not None else None
        )
        self.substrate_blends = {}
        self.gravel_blends = {}
        self.rocky_trail_blends = {}
        self.weather = place.get("weather", config.get("weather", "clear"))
        observed = place.get("observed_weather")
        weather_state = WeatherState(**observed) if observed is not None else None
        self.weather_state = weather_state
        self.water_waves = water_waves(
            self.detail_frame,
            utc.timestamp(),
            self.canopy_seed,
            self.weather,
            place.get("water_wind", config.get("water_wind")),
            observed_wind=(weather_state.wind_east_m_s, weather_state.wind_north_m_s)
            if weather_state is not None
            else None,
        )
        self.aerosol_extinction = (
            aerosol_extinction(self.weather)
            if weather_state is None
            else aerosol_extinction(
                self.weather,
                weather_state.aerosol_optical_depth_550,
                weather_state.aerosol_elevation_m
                if weather_state.aerosol_elevation_m is not None
                else weather_state.elevation_m,
            )
        )
        if water_offset is not None or "absolute_eye_m" in place:
            self.support = "absolute station"
            z = view_z
        else:
            support = place.get("support")
            names = (
                SUPPORT_MATERIALS.get(support, (support,))
                if support is not None
                else (*SOIL_MATERIALS, *ROUTE_MATERIALS, "bridge deck", "water")
            )
            hits = [
                (h, n)
                for n in names
                if n in self.local
                for h in support_height(self.local[n], xy)
            ]
            if not hits:
                raise ValueError(f"{place['id']}: no walkable surface under camera")
            z, self.support = max(hits)
            z += config["eye_height_m"]
        self.eye = np.array([*xy, z])
        self.root_trails = self.observed_root_trails(
            config.get("exposed_root_observations", ())
        )
        self.trail_roots = self.observed_trail_roots(self.root_trails)
        for overlay in self.walkable_overlays(self.support):
            hits = support_height(overlay, xy)
            if len(hits):
                z = max(z, hits.max() + config["eye_height_m"])
        self.eye[2] = z
        self.celestial = celestial_bodies(
            place["latitude"], place["longitude"], z + self.source.datum, utc
        )
        self.sun = self.celestial.sun.direction
        self.submerged = None
        if contact is not None and z < contact[0]:
            level, body = contact
            probes = np.asarray(xy) + np.array(
                ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
            )
            grades = body.heights(self.source, probes).reshape(2, 2)
            slope = tuple(0.5 * (grades[:, 0] - grades[:, 1]))
            self.submerged = SubmergedView(
                level - z, body_optics(body, self.water_optics), slope
            )
        surface_weather = place.get("surface_weather", config.get("surface_weather"))
        self.visibility_layers = []
        self.ground_fog = None
        if weather_state is None:
            self.clouds = cloud_profile(
                self.weather,
                place["longitude"],
                place["latitude"],
                xy,
                (utc - datetime.fromisoformat(config["utc"])).total_seconds(),
                config["seed"],
                surface_weather=surface_weather,
            )
            if self.weather == "overcast" and surface_weather is not None:
                self.visibility_layers.append(self.clouds.veil_layer())
        else:
            self.clouds = observed_cloud_profile(
                weather_state, place["longitude"], place["latitude"], xy, config["seed"]
            )
            layer = self.clouds.veil_layer()
            if layer.extinction_per_km > 0:
                self.visibility_layers.append(layer)
            if weather_state.fog_extinction_per_km > 0:
                self.ground_fog = ground_fog(
                    weather_state.elevation_m,
                    weather_state.fog_depth_m,
                    weather_state.fog_extinction_per_km,
                )
                self.visibility_layers.append(self.ground_fog)
            if weather_state.rain_mm_h > 0 or weather_state.snowfall_cm_h > 0:
                self.visibility_layers.append(
                    precipitation_veil(
                        weather_state.elevation_m,
                        cloud_base_km(**weather_state.surface_weather),
                        weather_state.rain_mm_h,
                        weather_state.snowfall_cm_h,
                    )
                )
        self.solar_disk = solar_disk_transport(
            self.sun,
            self.celestial.sun.angular_radius_rad,
            z + self.source.datum,
            self.aerosol_extinction,
        )

    @cached_property
    def water_beds(self):
        domain = shapely.box(-250, -250, 250, 250)
        surveyed = (
            {self.coastal_survey.key: self.coastal_survey.bottom}
            if self.coastal_survey is not None
            else None
        )
        options = {
            "surveyed": surveyed,
            "outcrops": self.bed_outcrops,
            "reefs": self.surveyed_reefs,
            "lagoons": self.mapped_lagoons,
            "seed": self.canopy_seed,
            "water_surface": self.local.get("water"),
        }
        if self.submerged is not None:
            return tuple(inferred_beds(self.source, self.water_plan, domain, **options))
        waterline = {
            key
            for key, profile in self.aquatic_profiles.items()
            if profile.waterline_stands
        }
        nearby = shapely.Point(self.eye[:2])
        # Refraction samples the local aperture and its neighbours, not the far floor.
        reach = max(REACH_M + 13, ROCK_REACH_M + 5)
        mapped = tuple(
            body for body in self.water_plan
            if (body.water_class, body.source_id) in self.mapped_lagoons
            and nearby.dwithin(body.footprint, LAGOON_CAPTURE_M)
        )
        lagoon_reach = LAGOON_CAPTURE_M + 9
        lagoon_domain = shapely.box(*np.r_[self.eye[:2] - lagoon_reach, self.eye[:2] + lagoon_reach])
        broad = tuple(
            inferred_beds(self.source, self.water_plan, lagoon_domain, selected=mapped, **options)
        ) if mapped else ()
        lower, upper = self.eye[:2] - reach, self.eye[:2] + reach
        domain = domain.intersection(shapely.box(*lower, *upper))
        bodies = tuple(
            body
            for body in self.water_plan
            if (body.water_class, body.source_id) not in self.mapped_lagoons
            if (
                (body.water_class, body.source_id) in self.rocky_habitats
                and nearby.dwithin(body.footprint, ROCK_REACH_M)
            )
            or (
                nearby.dwithin(body.footprint, REACH_M)
                and (
                    (body.water_class, body.source_id) in waterline
                    or (
                        body.profile is None
                        and (body.water_class, body.source_id) in self.water_optics
                    )
                )
            )
            or shallow_still_water_weight(body, nearby) > 0
        )
        if not bodies:
            return broad
        return tuple(
            inferred_beds(
                self.source, self.water_plan, domain, selected=bodies, **options
            )
        ) + broad

    @cached_property
    def aquatic_exclusion(self):
        exclusion = self.local.shore.protection.footprint
        if self.plant_exclusion is not None:
            exclusion = exclusion.union(self.plant_exclusion)
        return exclusion

    @cached_property
    def bed_outcrops(self):
        return {
            key: outcrop_regions(self.source, habitats, self.aquatic_exclusion)
            for key, habitats in self.rocky_habitats.items()
            if any(habitat.outcrop is not None for habitat in habitats)
        }

    @cached_property
    def surveyed_reefs(self):
        survey = self.coastal_survey
        if survey is None or "reef" not in survey.recipe:
            return {}
        return {
            survey.key: SurveyedReef.from_recipe(
                self.source,
                survey.substrate,
                survey.recipe["reef"],
                self.aquatic_exclusion,
            )
        }

    @cached_property
    def bed_material_blends(self):
        survey = self.coastal_survey
        shore = self.mineral_shore
        sand = SAND_BED_MATERIALS.get(shore.sand_material) if shore else None
        matte = survey.dead_matte if survey is not None else None
        if (
            sand is None
            and matte is None
            and not self.bed_outcrops
            and not self.mapped_lagoons
            and (survey is None or survey.substrate is None)
        ):
            return {}
        result = {}
        for body, (vertices, _) in self.water_beds:
            key = body.water_class, body.source_id
            blend = None
            if regions := self.bed_outcrops.get(key):
                blend = outcrop_weights(
                    self.source, body, vertices, regions, self.canopy_seed
                )
            if (
                survey is not None
                and survey.key == key
                and survey.substrate is not None
            ):
                mapped = survey.substrate.sample(self.source, vertices[:, :2])
                blend = mapped if blend is None else np.maximum(mapped, blend)
            if blend is not None:
                reef = self.surveyed_reefs.get(key)
                material = reef.bed_material if reef else OUTCROP_BED_MATERIAL
                result[id(vertices)] = material, blend
                continue
            if lagoon := self.mapped_lagoons.get(key):
                result[id(vertices)] = LAGOON_BED, lagoon.substrate(
                    self.source, vertices[:, :2], self.canopy_seed
                )
                continue
            if matte is not None and survey.key == key:
                blend = matte.sample(self.source, vertices[:, :2])
                if blend.any():
                    result[id(vertices)] = MATTE_BED, blend
                    continue
            if sand is not None:
                blend = shore.submerged_sand(body, vertices)
                if blend is not None and blend.any():
                    result[id(vertices)] = sand, blend
        return result

    def bed_material(self, vertices):
        return self.bed_material_blends.get(id(vertices), (BED_MATERIAL, None))

    def bed_plants(self, body, mesh):
        key = body.water_class, body.source_id
        profile = self.aquatic_profiles.get(key)
        if profile is None or not profile.forms:
            return
        cover = (
            self.coastal_survey.plant_cover
            if self.coastal_survey is not None and self.coastal_survey.key == key
            else None
        )
        yield from aquatic_batches(
            self.source,
            body,
            mesh,
            self.rooted_water_exclusion(body),
            self.eye[:2],
            self.canopy_seed,
            profile.forms,
            body_optics(body, self.water_optics),
            cover_zones=profile.cover_zones,
            cover=cover,
            reach_m=underwater_reach(self.submerged.optics)
            if self.submerged
            else REACH_M,
        )

    def aquatic_plants(self):
        if self.submerged is not None:
            for body, mesh in self.water_beds:
                yield from self.bed_plants(body, mesh)

    @cached_property
    def bed_rock_geometry(self):
        if not self.rocky_habitats:
            return {}
        result = {}
        for body, mesh in self.water_beds:
            key = body.water_class, body.source_id
            if habitats := self.rocky_habitats.get(key):
                result[id(body)] = tuple(
                    rock_beds(
                        self.source,
                        body,
                        mesh,
                        self.aquatic_exclusion,
                        self.eye[:2],
                        self.canopy_seed,
                        habitats,
                        body_optics(body, self.water_optics),
                    )
                )
        return result

    def rooted_water_exclusion(self, body):
        rocks = self.bed_rock_geometry.get(id(body), ())
        if not rocks:
            return self.aquatic_exclusion
        return shapely.union_all(
            [self.aquatic_exclusion, *(rock.footprint for rock in rocks)]
        )

    @cached_property
    def waterline_geometry(self):
        result = {}
        survey = self.coastal_survey
        kelp_key = (
            survey.key if survey is not None and "kelp" in survey.recipe else None
        )
        if kelp_key is None and not any(
            profile.waterline_stands for profile in self.aquatic_profiles.values()
        ):
            return result
        for body, mesh in self.water_beds:
            key = body.water_class, body.source_id
            profile = self.aquatic_profiles.get(key)
            if key == kelp_key:
                parts = kelp_meshes(
                    self.source,
                    body,
                    mesh,
                    self.rooted_water_exclusion(body),
                    self.eye[:2],
                    self.canopy_seed,
                    survey,
                    detail=KelpDetail(
                        self.eye,
                        self.focal,
                        min(self.submerged.optics.extinction),
                    )
                    if self.submerged is not None
                    else None,
                )
            elif profile and profile.waterline_stands:
                parts = waterline_meshes(
                    self.source,
                    body,
                    mesh,
                    self.rooted_water_exclusion(body),
                    self.eye[:2],
                    self.canopy_seed,
                    profile.waterline_stands,
                )
            else:
                continue
            result[id(body)] = tuple(
                tuple(
                    (name, np.asarray(v), np.asarray(f))
                    for name, (v, f) in part.items()
                )
                for part in parts
            )
        return result

    def refine_sand_scarp(self, domain):
        if "ground" not in self.local:
            return
        centre = np.array(domain.centroid.coords[0])
        reserve = planting_surface(
            self.local, centre, (*ROUTE_MATERIALS, "water"), reach=250
        )
        self.local["ground"] = sand_scarp_relief(
            self.local["ground"],
            self.source,
            self.sand_area,
            domain,
            self.canopy_seed,
            self.sand.erosion,
            reserve,
        )

    def refine_peninsula_sandstone(self, atlas, centre):
        if "ground" not in self.local or not mapped_sandstone(
            atlas, self.source, PENINSULA_SANDSTONE_UNIT
        ):
            return
        reserve = planting_surface(
            self.local, centre, (*ROUTE_MATERIALS, "water", "foundation"),
            reach=PENINSULA_RELIEF_REACH_M,
        )
        self.local["ground"] = peninsula_sandstone_relief(
            self.local["ground"], atlas, self.source, self.transport.dem, centre,
            self.canopy_seed, reserve=reserve,
        )

    def refine_woodland_floor(self, atlas, centre, *, exclusion=None):
        if (
            atlas is None
            or self.birch_atlas is not None
            or self.mangrove_atlas is not None
            or "forest floor" not in self.local
        ):
            return
        prior = woodland_relief_prior(atlas, self.source, centre)
        if prior is None:
            return
        reserve = planting_surface(
            self.local, centre, (*ROUTE_MATERIALS, "water"), reach=RELIEF_REACH_M
        )
        self.local["forest floor"] = woodland_floor_relief(
            self.local["forest floor"], self.source, centre, self.canopy_seed,
            reserve=reserve, prior=prior, exclusion=exclusion,
        )

    def walkable_overlays(self, name):
        if name != "unpaved path":
            return ()
        return (
            *self.trail_roots,
            *((self.stone_treads.mesh,) if self.stone_treads is not None else ()),
        )

    def surfaces(self, *, crown_sites=None):
        gravel = self.mineral_roads.get(PALE_GRAVEL)
        for name, (verts, faces) in self.local.items():
            draws = self.local_material(name, verts, faces)
            if name == "unpaved path" and self.rocky_trails:
                draws = self.rocky_trail_surfaces(draws)
            if gravel is not None and name in ("ground", "unpaved road"):
                tyres = self.gravel_tyres if name == "unpaved road" else None
                draws = self.gravel_road_surfaces(draws, gravel, tyres)
            for batch in self.substrate_surfaces(draws, local=True):
                for surface in self.mediterranean_surfaces(*batch, local=True):
                    for roadside in self.roadside_surfaces(*surface):
                        yield from self.colonized_stone(*roadside)
        for root in self.trail_roots:
            yield nitida.ROOT, *root
        if self.stone_treads is not None:
            yield QUARTZ_TREAD, *self.stone_treads.mesh
        if (mats := self.forest_floor_moss) is not None:
            yield MOSS_MAT, mats.vertices, mats.faces
        if self.submerged is not None:
            for _, (vertices, faces) in self.water_beds:
                yield self.bed_material(vertices)[0], vertices, faces
            for group in self.bed_rock_geometry.values():
                for field in group:
                    yield ROCK_BED_MATERIAL, field.vertices, field.faces
        for above, below in self.waterline_geometry.values():
            yield from above
            if self.submerged is not None:
                yield from below
        if self.rocks is not None:
            yield from self.colonized_stone(ROCK_MATERIAL, *self.rocks.mesh)
        if self.talus is not None:
            yield from self.colonized_stone(self.talus.material, *self.talus.field.mesh)
        if self.scree is not None:
            yield self.scree.material, *self.scree.field.mesh
        if self.lava_blocks is not None:
            yield self.lava_blocks.material, *self.lava_blocks.field.mesh
        if self.basalt_blocks is not None:
            yield self.basalt_blocks.material, *self.basalt_blocks.field.mesh
        if self.glacial_rocks is not None:
            yield from self.colonized_stone(GLACIAL_BLOCK, *self.glacial_rocks.mesh)
        if self.coastal_rocks is not None:
            yield COASTAL_GRANITE, *self.coastal_rocks.mesh
        if self.verge_stones is not None:
            yield VERGE_STONE, *self.verge_stones.mesh
        yield from control_surfaces(self.source, self.water_plan)
        bounds = []
        for products, tile in regional_meshes(
            self.source,
            self.transport,
            self.focal,
            250,
            self.water_plan,
            crown_sites=crown_sites,
            redcedar=self.redcedar,
            borneo=self.borneo_forest,
            guinean=self.guinean_forest,
            coihue=self.coihue_forest,
            polylepis=self.polylepis,
            seed=self.canopy_seed,
            local_shore=self.local.shore.protection,
            local_terrain=self.local.terrain_lattice,
            local_banks=self.local.bank_boundary,
            stands=self.stands if crown_sites is not None else None,
            woodland_prior=self.woodland_prior,
        ):
            for name, verts, faces in products:
                if name == "sand" and self.sand and self.sand_footprint is None:
                    name = self.sand.sand
                batches = regional_sand(
                    name,
                    verts,
                    faces,
                    self.sand_footprint,
                    self.sand.sand if self.sand else None,
                    self.sand_inner,
                )
                for material, vertices, triangles in batches:
                    for batch in self.substrate_surfaces(
                        summit_surfaces(
                            self.summit_atlas,
                            self.source,
                            material,
                            vertices,
                            triangles,
                        )
                    ):
                        for surface in self.mediterranean_surfaces(*batch):
                            yield from self.colonized_stone(*surface)
            bounds.append(tile)
        yield "distant terrain", *beyond_region(self.far, self.faces, bounds)
        yield from skyline_meshes(self.source, self.skyline, self.focal, 250)

    def mediterranean_floor_weights(self, xy):
        distance = np.linalg.norm(xy - self.eye[:2], axis=1)
        near = distance < 122
        weight = np.zeros(len(xy))
        if near.any():
            points = xy[near]
            patches = np.zeros(len(points))
            if self.maquis:
                patches = maquis_floor_patches(self.open_cover, points, self.canopy_seed)
            if self.wood_pasture_atlas is not None:
                pasture = self.pasture_ground_patches(
                    self.open_cover, points, self.canopy_seed, material=True
                )
                patches = np.maximum(pasture, patches)
            weight[near] = 0.84 * patches * (1 - smooth_ramp(distance[near], 73, 122))
        return weight

    def mediterranean_surfaces(self, name, vertices, faces, *, local=False):
        mixed = (MAQUIS_FLOORS if local else MAQUIS_SURFACES).get(name)
        active = self.maquis or (local and self.wood_pasture_atlas is not None)
        if active and mixed is not None and len(faces):
            points = np.asarray(vertices)
            xy = points[:, :2]
            weight = (
                self.mediterranean_floor_weights(xy) if local
                else maquis_habitat(self.open_cover, xy)
            )
            selected = weight > 0
            if not local:
                weight[selected] *= 0.55 + 0.45 * patch_density(
                    self.source, xy[selected], self.canopy_seed ^ 0xE828, scale=2.35
                )
            triangles = np.asarray(faces)
            occupied = selected[triangles].any(axis=1)
            if occupied.any():
                marked = triangles[occupied]
                used, indices = np.unique(marked, return_inverse=True)
                split = points[used]
                self.substrate_blends[id(split)] = weight[used].astype("f4")
                yield mixed, split, indices.reshape(marked.shape)
                if occupied.all():
                    return
                faces = triangles[~occupied]
        yield name, vertices, faces

    def substrate_surfaces(self, surfaces, *, local=False):
        if self.dry_pan is not None:
            apply = (
                self.dry_pan.local_surfaces if local else self.dry_pan.regional_surfaces
            )
            for name, vertices, faces in surfaces:
                yield from apply(name, vertices, faces)
            return
        batches = (
            batch
            for surface in surfaces
            for batch in self.sand_parent_surfaces(*surface)
        )
        if (
            local
            and self.scree_deposit is not None
            and not self.scree_deposit.turf.is_empty
        ):
            batches = (
                part for surface in batches for part in self.scree_turf_surface(*surface)
            )
        for name, vertices, faces in batches:
            if self.sand_vegetation_margin and name in self.sand.vegetation_surfaces:
                yield from self.sand_vegetation_margin.surfaces(name, vertices, faces)
                continue
            if local and name in BASALT_BANK_SURFACES:
                bank, faces = self.jointed_basalt_surface(name, vertices, faces)
                if bank is not None:
                    yield bank
                if not len(faces):
                    continue
            if self.cedar_glade_atlas is not None:
                mixed = GLADE_SURFACES.get(name)
                candidates = {mixed: self.cedar_glade_exposure} if mixed else {}
            elif self.evaporite_atlas is not None:
                mixed = EVAPORITE_SURFACES.get(name)
                candidates = {mixed: self.evaporite_exposure} if mixed else {}
            elif self.sandstone_exposures:
                candidates = {
                    surfaces[name]: exposure
                    for unit, exposure in self.sandstone_exposures.items()
                    if name in (surfaces := SANDSTONE_RECIPES[unit][1])
                }
            elif local and self.cypress_forest and (mixed := CYPRESS_FLOOR_SURFACES.get(name)):
                candidates = {mixed: self.cypress_litter_exposure}
            elif local and (mixed := SCREE_SURFACES.get(name)) is not None:
                candidates = {mixed: self.scree_deposit}
            else:
                candidates = {}
            candidates = {
                mixed: exposure
                for mixed, exposure in candidates.items()
                if exposure is not None
            }
            if not candidates:
                yield from self.volcanic_surfaces(name, vertices, faces)
                continue
            yield from self.blended_substrate(name, vertices, faces, candidates)

    def jointed_basalt_surface(self, name, vertices, faces):
        atlas = self.open_cover.atlas if self.open_cover is not None else None
        if (
            not len(faces)
            or atlas is None
            or BASALT_BANK_FORM not in atlas.geology_forms
            or not self.local.shore.contacts
        ):
            return None, faces
        points, triangles = np.asarray(vertices), np.asarray(faces)
        index, _ = self.local.shore.coast_segments
        weights = basalt_bank_weights(atlas, self.source, points, triangles, index)
        rock = (weights[triangles] > 0).any(axis=1)
        if not rock.any():
            return None, faces
        used, indices = np.unique(triangles[rock], return_inverse=True)
        visible = points[used]
        self.substrate_blends[id(visible)] = weights[used]
        return (
            (BASALT_BANK_SURFACES[name], visible, indices.reshape(-1, 3)),
            triangles[~rock],
        )

    def scree_turf_surface(self, name, vertices, faces):
        if name == "ground" and len(faces):
            faces = np.asarray(faces)
            turf = self.scree_deposit.turf_faces(vertices, faces)
            if turf.any():
                yield "grass", vertices, faces[turf]
                faces = faces[~turf]
        if len(faces):
            yield name, vertices, faces

    def blended_substrate(self, name, vertices, faces, candidates):
        if len(faces):
            points = np.asarray(vertices)
            triangles = np.asarray(faces)
            weights = {
                mixed: exposure.sample(points[:, :2])
                for mixed, exposure in candidates.items()
            }
            scores = np.array([weight[triangles].mean(axis=1) for weight in weights.values()])
            owners = scores.argmax(axis=0)
            occupied = (scores > 0).any(axis=0)
            for index, (mixed, weight) in enumerate(weights.items()):
                exposed = occupied & (owners == index)
                if not exposed.any():
                    continue
                rock = triangles[exposed]
                used, indices = np.unique(rock, return_inverse=True)
                visible = points[used]
                self.substrate_blends[id(visible)] = weight[used]
                yield mixed, visible, indices.reshape(rock.shape)
            if occupied.all():
                return
            faces = triangles[~occupied]
        if any(mixed in SCREE_BLENDS for mixed in candidates):
            yield from self.volcanic_surfaces(name, vertices, faces)
        else:
            yield name, vertices, faces

    def sand_parent_surfaces(self, name, vertices, faces):
        mixed = self.sand.parent_surfaces.get(name) if self.sand else None
        if mixed is None or self.sand_footprint is None or not len(faces):
            yield name, vertices, faces
            return
        points = np.asarray(vertices)
        distance = shapely.distance(shapely.points(points[:, :2]), self.sand_footprint)
        weights = np.clip((2800 - distance) / 450, 0, 1).astype("f4")
        triangles = np.asarray(faces)
        inside = (weights[triangles] == 1).all(axis=1)
        outside = (weights[triangles] == 0).all(axis=1)
        if inside.any():
            yield self.sand.margin_ground, vertices, triangles[inside]
        if outside.any():
            yield name, vertices, triangles[outside]
        margin = ~(inside | outside)
        if margin.any():
            faces = triangles[margin]
            used, indices = np.unique(faces, return_inverse=True)
            visible = points[used]
            self.substrate_blends[id(visible)] = weights[used]
            yield mixed, visible, indices.reshape(faces.shape)

    @cached_property
    def cypress_litter_exposure(self):
        return cypress_floor_exposure(self.open_cover, self.canopy_seed)

    @cached_property
    def volcanic_exposures(self):
        if self.open_cover is None:
            return {}
        atlas = self.open_cover.atlas
        if not atlas.geology_forms.keys() & VOLCANIC_FORMS:
            return {}
        window = raster_window(self.open_cover, "geology")
        if window is None:
            return {}
        points, pitch, _ = window
        return {
            form: TerrainExposure(weights, points[0, 0], pitch)
            for form, weights in volcanic_weights(atlas, self.source, points).items()
        }

    def volcanic_surfaces(self, name, vertices, faces):
        if (
            not len(faces)
            or name not in VOLCANIC_BASE_MATERIALS
            or not self.volcanic_exposures
        ):
            yield name, vertices, faces
            return
        margin = None
        if name == "sidewalk":
            margin = self.ground_blend(name, vertices)
            if margin is None:
                yield name, vertices, faces
                return
        ribbon = self.local.native_footpaths if name in VOLCANIC_PATHS else None
        if name in VOLCANIC_PATHS and ribbon is None:
            yield name, vertices, faces
            return
        points, triangles = np.asarray(vertices), np.asarray(faces)
        forms = tuple(self.volcanic_exposures)
        weights = np.stack(
            [self.volcanic_exposures[form].sample(points[:, :2]) for form in forms]
        )
        if margin is not None:
            weights *= margin
        coverage = np.clip(weights.sum(axis=0), 0, 1)
        scores = weights[:, triangles].mean(axis=2)
        owners = scores.argmax(axis=0)
        eligible = (scores > 0).any(axis=0)
        if ribbon is not None:
            centres = points[triangles, :2].mean(axis=1)
            eligible &= shapely.intersects_xy(ribbon, *centres.T)
        for index, form in enumerate(forms):
            exposed = eligible & (owners == index)
            if exposed.any():
                rock = triangles[exposed]
                used, indices = np.unique(rock, return_inverse=True)
                visible = points[used]
                self.substrate_blends[id(visible)] = coverage[used]
                yield (
                    VOLCANIC_SURFACES[form][name],
                    visible,
                    indices.reshape(rock.shape),
                )
        if not eligible.all():
            yield name, vertices, triangles[~eligible]

    @cached_property
    def sandstone_exposures(self):
        if self.open_cover is None:
            return {}
        atlas = self.open_cover.atlas
        units = tuple(
            unit for unit in SANDSTONE_RECIPES if mapped_sandstone(atlas, self.source, unit)
        )
        window = raster_window(self.open_cover, "geology") if units else None
        if window is None:
            return {}
        points, pitch, _ = window
        exposures = {}
        for unit in units:
            weights = sandstone_weights(
                atlas,
                self.source,
                self.transport.dem,
                points.reshape(-1, 2),
                unit,
                outcrop=self.serra_outcrop if unit == SERRA_SANDSTONE_UNIT else None,
            )
            if weights.any():
                exposures[unit] = TerrainExposure(
                    weights.reshape(points.shape[:2]), points[0, 0], pitch
                )
        return exposures

    @cached_property
    def evaporite_exposure(self):
        if self.evaporite_atlas is None or self.open_cover is None:
            return None
        window = raster_window(self.open_cover, "geology")
        if window is None:
            return None
        points, pitch, _ = window
        weights = evaporite_weights(self.evaporite_atlas, self.source, points)
        return TerrainExposure(weights, points[0, 0], pitch) if weights.any() else None

    @cached_property
    def cedar_glade_exposure(self):
        window = raster_window(self.open_cover, "observed_vegetation")
        if window is None:
            return None
        points, pitch, _ = window
        weights = glade_exposure_weights(
            self.cedar_glade_atlas, self.source, points, self.canopy_seed
        )
        return TerrainExposure(weights, points[0, 0], pitch) if weights.any() else None

    def native_route(self, name):
        if name == "unpaved road" and self.local.native_tracks is not None:
            return self.native_road_material, self.local.native_tracks.footprint
        if name == "unpaved path" and self.evaporite_atlas is not None:
            return EVAPORITE_PATH, self.local.native_footpaths
        return None, None

    @cached_property
    def trail_blends(self):
        vertices, _ = self.local["unpaved path"]
        xy = np.asarray(vertices)[:, :2]
        wear = patch_density(self.source, xy, self.canopy_seed ^ 0x246B, scale=0.68)
        shoulders = self.local.trail_shoulders or {}
        turf = (
            pasture_trail_turf(self.open_cover, xy, self.canopy_seed)
            if self.wood_pasture_atlas is not None and OPEN_SOIL_FOOTPATH in shoulders
            else None
        )
        weights = {
            material: shoulder.weights(
                vertices, wear, turf=turf if material == OPEN_SOIL_FOOTPATH else None
            )
            for material, shoulder in shoulders.items()
        }
        for track in self.local.paired_trails:
            _, turf, confidence = track.fields(self.source, xy)
            base = weights.setdefault(OPEN_SOIL_FOOTPATH, np.zeros(len(xy), dtype="f4"))
            base += (turf - base) * confidence
        if self.sand_vegetation_margin is None:
            return weights
        sand = self.sand_vegetation_margin.sand_fraction(xy)
        for material in tuple(weights):
            dune = DUNE_TRAIL_SHOULDERS.get((self.sand.sand, material))
            if dune is not None:
                weights[dune] = np.column_stack((weights.pop(material), sand))
        return weights

    def pasture_ground_patches(self, cover, xy, seed, *, material=False):
        shoulder = (self.local.trail_shoulders or {}).get(OPEN_SOIL_FOOTPATH)
        verge = shoulder.edges if shoulder is not None else None
        patches = pasture_grass_patches(cover, xy, seed, verge=verge)
        if material and verge is not None:
            distance = shapely.distance(shapely.points(xy), verge)
            patches *= smooth_ramp(distance, 0.02, 0.44)
        return patches

    @cached_property
    def forest_roadside_blend(self):
        vertices, _ = self.local["forest floor"]
        xy = np.asarray(vertices)[:, :2]
        points = shapely.points(xy)
        contacts = self.local.forest_road_contacts
        nearby = shapely.dwithin(points, contacts, SHOULDER_WIDTH_M)
        weights = np.zeros(len(xy), dtype="f4")
        if nearby.any():
            distance = shapely.distance(points[nearby], contacts)
            exposure = patch_density(
                self.source, xy[nearby], self.canopy_seed ^ 0x53C7, scale=0.42
            )
            weights[nearby] = shoulder_weights(distance, exposure)
        return weights

    def roadside_surfaces(self, name, vertices, faces):
        if (
            name == "forest floor"
            and len(faces)
            and self.local.forest_road_contacts is not None
            and vertices is self.local["forest floor"][0]
        ):
            faces = np.asarray(faces, dtype=int).reshape(-1, 3)
            shoulder = (self.forest_roadside_blend[faces] > 0).any(axis=1)
            if shoulder.any():
                yield FOREST_ROADSIDE, vertices, faces[shoulder]
                faces = faces[~shoulder]
        if len(faces):
            yield name, vertices, faces

    def gravel_surfaces(self, vertices, faces):
        edge = self.local.trail_litter_edges
        batches = gravel_trail_draws(vertices, faces, self.gravel_trails)
        for name, points, triangles in batches:
            points, triangles = track_draw_mesh(points, triangles)
            litter = (
                trail_litter_weights(edge, points, self.source, self.canopy_seed)
                if edge is not None
                else np.zeros(len(points), dtype="f4")
            )
            if name == OBSERVED_GRAVEL_TRAIL:
                gravel = np.maximum.reduce(
                    [trail.weight(points) for trail in self.gravel_trails]
                )
                litter = np.column_stack((gravel, litter)).astype("f4")
            # Regional path draws can reuse IDs of discarded local buffers.
            self.gravel_blends[id(points)] = ref(points), litter
            yield name, points, triangles

    @cached_property
    def rocky_trail_coverage(self):
        vertices, _ = self.local["unpaved path"]
        return np.maximum.reduce([
            tread_sediment_weight(
                self.source, vertices, trail, self.stone_treads, self.canopy_seed
            )
            if trail.tread_rock == QUARTZ_TREAD and self.stone_treads is not None
            else trail.weight(vertices)
            for trail in self.rocky_trails
        ])

    def rocky_trail_surfaces(self, draws):
        for name, vertices, faces in draws:
            material = ROCKY_TRAIL_SURFACES.get(name)
            if material is not None and vertices is self.local["unpaved path"][0]:
                faces = np.asarray(faces).reshape(-1, 3)
                confidence = self.rocky_trail_coverage
                observed = (confidence[faces] > 0).any(axis=1)
                if observed.any():
                    shoulder = self.ground_blend(name, vertices)
                    if shoulder is None:
                        shoulder = np.zeros(len(vertices), dtype="f4")
                    self.rocky_trail_blends[material] = np.column_stack(
                        (1 - confidence, shoulder)
                    ).astype("f4")
                    yield material, vertices, faces[observed]
                    faces = faces[~observed]
            if len(faces):
                yield name, vertices, faces

    def gravel_road_surfaces(self, draws, tread, tyres=None):
        for name, points, faces in draws:
            for material, vertices, indices, weights in gravel_apron_draws(
                self.source, points, faces, name, tread, self.canopy_seed ^ 0x2049,
                tyres=tyres,
            ):
                if weights is not None:
                    self.substrate_blends[id(vertices)] = weights
                yield material, vertices, indices

    def colonized_stone(self, name, vertices, faces):
        if name not in CRUST_SURFACES or not len(faces):
            yield name, vertices, faces
            return
        points = np.asarray(vertices)
        moisture = self.ground_vegetation_prior.stone_moisture
        weights = stone_cover_weights(
            self.source, points, faces, self.water_plan, CRUST_SUSCEPTIBILITY[name],
            self.canopy_seed, moisture,
        )
        material = (
            DAMP_STONE_SURFACES[name] if moisture >= MOSS_STONE_MOISTURE else CRUST_SURFACES[name]
        )
        if name in SHORE_STONE_SURFACES and self.local.shore.contacts:
            shore = shore_stone_weights(
                self.local.shore, self.source, points, SHORE_STONE_SUSCEPTIBILITY[name],
            )
            if shore.any():
                weights = np.maximum(weights, shore) if moisture >= MOSS_STONE_MOISTURE else shore
                material = SHORE_STONE_SURFACES[name]
        if weights.any():
            self.substrate_blends[id(points)] = weights
            yield material, points, faces
        else:
            yield name, vertices, faces

    def local_material(self, name, vertices, faces):
        if name == "road" and len(faces) and self.mineral_roads:
            for material, points, indices, weight in mineral_road_draws(
                self.source, vertices, faces, self.local.road_footprint,
                self.sand_area, self.mineral_roads, self.canopy_seed ^ 0x6F24,
            ):
                if weight is not None:
                    self.substrate_blends[id(points)] = weight
                yield material, points, indices
            return
        base = self.soil_surfaces.get(name, name)
        if (
            name == "unpaved road"
            and len(faces)
            and self.local.sandy_tracks is not None
        ):
            tracks = self.local.sandy_tracks
            triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
            points = np.asarray(vertices)
            centres = points[triangles, :2].mean(axis=1)
            loose = shapely.intersects_xy(tracks.footprint, *centres.T)
            if loose.any():
                visible, indices = track_draw_mesh(points, triangles[loose])
                visible, indices = tracks.refine_sand_draw(visible, indices, self.eye)
                relief, wear = tracks.sand_surface(
                    visible, self.source, self.canopy_seed
                )
                visible[:, 2] += relief
                sand = self.sand.sand if self.sand else "sand"
                self.substrate_blends[id(visible)] = wear
                yield SAND_RUT_MATERIALS[sand], visible, indices
                if loose.all():
                    return
                faces = triangles[~loose]
        tread, native = self.native_route(name)
        if native is not None and not native.is_empty and len(faces):
            triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
            centres = np.asarray(vertices)[triangles, :2].mean(axis=1)
            worn = shapely.intersects_xy(native, *centres.T)
            if worn.any():
                if tread in NATIVE_SOIL_ROADS:
                    visible, indices = track_draw_mesh(vertices, triangles[worn])
                    if tread == NATIVE_ROAD:
                        visible, indices = refine_steppe_draw(
                            visible, indices, self.eye
                        )
                    xy = visible[:, :2]
                    pressure = track_pressure(self.source, xy, self.canopy_seed)
                    visible[:, 2] += self.local.native_tracks.soil_relief(
                        visible, pressure
                    )
                    if tread == NATIVE_ROAD:
                        wear = self.local.native_tracks.vegetation_blend(xy, pressure)
                        self.substrate_blends[id(visible)] = track_turf_blend(
                            self.source, xy, self.canopy_seed, wear
                        )
                    yield tread, visible, indices
                else:
                    yield tread, vertices, triangles[worn]
                if worn.all():
                    return
                faces = triangles[~worn]
        if self.birch_atlas is not None:
            if name == "forest floor":
                base = BIRCH_FLOOR
            elif name == "unpaved path":
                base = BIRCH_PATH
        if self.mangrove_atlas is not None and name == "grass":
            base = MANGROVE_MARGIN
        elif self.mangrove_atlas is not None and name in MANGROVE_GROUND and len(faces):
            triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
            centres = np.asarray(vertices)[triangles, :2].mean(axis=1)
            tidal = self.mangrove_evidence(centres)
            if tidal.any():
                yield MANGROVE_SEDIMENT, vertices, triangles[tidal]
                faces = triangles[~tidal]
        if (
            self.sand_area is not None
            and len(faces)
            and (name in ("ground", "sand") or (name == "unpaved path" and self.sand))
        ):
            triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
            centres = np.asarray(vertices)[triangles, :2].mean(axis=1)
            sandy = shapely.intersects_xy(self.sand_area, *centres.T)
            if name == "unpaved path" and self.sand.tread_transition_m is not None:
                native = self.local.native_footpaths
                sandy &= shapely.intersects_xy(native, *centres.T)
            if sandy.any():
                faces = triangles[~sandy]
                if name == "unpaved path" and self.sand.tread_transition_width:
                    margin = sandy & ~shapely.intersects_xy(self.sand_core, *centres.T)
                    if margin.any():
                        yield self.sand.tread_margin, vertices, triangles[margin]
                        sandy &= ~margin
                if sandy.any():
                    material = "sand"
                    if self.sand is not None:
                        material = (
                            self.sand.tread
                            if name == "unpaved path"
                            else self.sand.sand
                        )
                    yield material, vertices, triangles[sandy]
        if name == "unpaved path" and len(faces) and (
            self.local.trail_shoulders or self.local.paired_trails
        ):
            faces = np.asarray(faces, dtype=int).reshape(-1, 3)
            for material, weights in self.trail_blends.items():
                coverage = weights if weights.ndim == 1 else weights[:, 0]
                shoulder = (coverage[faces] > 0).any(axis=1)
                if shoulder.any():
                    yield material, vertices, faces[shoulder]
                    faces = faces[~shoulder]
        if base == "unpaved path" and self.gravel_trails and len(faces):
            yield from self.gravel_surfaces(vertices, faces)
            return
        if (
            base == "grass"
            and self.summit_atlas is None
            and self.local.grass_bank is not None
        ):
            yield from self.local.grass_bank.surfaces(vertices, faces)
            return
        yield from summit_surfaces(
            self.summit_atlas, self.source, base, vertices, faces
        )

    @cached_property
    def terrain_cover(self):
        return distant_cover(
            *self.terrain_cover_sources,
            sand_material=self.sand.sand if self.sand else None,
            sand_footprint=self.sand_footprint,
        )

    @cached_property
    def detail_frame(self):
        return DetailFrame.from_source(self.source)

    @cached_property
    def caustics(self):
        if not sees_caustic_depth(self.submerged, self.look, self.focal):
            return None
        return water_caustics(
            self.eye[:2], self.detail_frame, self.water_waves,
            self.sun, self.celestial.sun.angular_radius_rad,
        )

    @cached_property
    def landscape_cover(self):
        if self.glades_marsh or self.cypress_forest or self.cypress_scrub:
            glades = glades_landscape(self.open_cover, self.canopy_seed)
            if glades is not None:
                return glades
        if self.lomas is not None:
            lomas = self.lomas.landscape(self.canopy_seed)
            if lomas is not None:
                return lomas
        if self.blanket_bog is not None:
            bog = self.blanket_bog.landscape(self.canopy_seed)
            if bog is not None:
                return bog
        cover = landscape_cover(
            self.open_cover,
            self.eye,
            self.canopy_seed,
            dem=self.transport.dem,
            paramo_tufts=self.paramo_tufts,
        )
        if cover is None and self.marsh_month is not None:
            features = regional_marsh_features(
                self.source, self.transport, REGIONAL_MARSH_REACH_M
            )
            regional = MediterraneanMarsh.from_scene(
                self.source, self.water_plan, self.marsh_month, features=features
            )
            return marsh_landscape(self.marsh, regional, self.canopy_seed)
        return cover

    @cached_property
    def shore_appearance(self):
        if self.mineral_shore is None:
            return None
        return self.mineral_shore.appearance(self.source, self.eye, self.canopy_seed)

    @property
    def source_receipts(self):
        """Report the terrain and vector inputs used by the reference scene."""
        return (
            *self.source.receipts,
            *self._base_receipts,
            *self.transport.receipts,
            *self.terrain_cover.receipts,
        )

    @cached_property
    def woodland_floor(self):
        ground = habitat(self.source, stems=False, woodland_prior=self.woodland_prior)
        if ground is not None:
            if self.plant_exclusion is not None:
                ground = ground.difference(self.plant_exclusion)
            if self.open_cover is not None and self.open_cover.has_japanese_open_ground:
                ground = ground.difference(self.open_cover.japanese_open_ground)
        return ground

    @cached_property
    def stand_sources(self):
        return stand_sources(
            self.source, self.transport, self.stand_reach, self.dry_pan
        )

    @cached_property
    def stands(self):
        return regional_stands(
            self.source,
            self.canopy_seed,
            self.stand_sources,
            exclude=partial(self.tree_exclusion, regional=True),
            redwood=self.redwood_evidence if self.redwood_atlas is not None else None,
            mangrove_atlas=self.mangrove_atlas,
            birch=self.birch_evidence if self.birch_atlas is not None else None,
            dry_pan=self.dry_pan,
            eucalypt_atlas=self.eucalypt_atlas,
            woodland_prior=self.woodland_prior,
            wood_pasture_atlas=self.wood_pasture_atlas,
            polylepis=self.polylepis,
        )

    def redwood_evidence(self, xy):
        return redwood_mask(self.redwood_atlas, self.source, xy)

    def mangrove_evidence(self, xy):
        return mangrove_mask(self.mangrove_atlas, self.source, xy)

    def birch_evidence(self, xy, *, field=False):
        return birch_mask(self.birch_atlas, self.source, xy, field=field)

    def summit_evidence(self, xy, *, regional=False):
        heights = None
        if regional:
            source = self.source
            lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
            absolute, _ = self.transport.dem.sample_with_zoom(
                lat, dem_longitude(lon), allow_missing=True
            )
            heights = absolute - source.datum
        return summit_mask(self.summit_atlas, self.source, xy, heights)

    @cached_property
    def summit_sites(self):
        if self.summit_atlas is None:
            return None
        return sheltered_sites(self.open_cover, self.local, self.eye, self.canopy_seed)

    @cached_property
    def recorded_trees(self):
        return tuple(recorded_tree_batches(self.open_cover, self.local, self.eye[:2]))

    @cached_property
    def recorded_tree_spacing(self):
        if not self.recorded_trees:
            return None
        return shapely.union_all([
            shapely.Point(placement[0, :2]).buffer(
                getattr(meshes, "recorded_clearance_m", 1.5)
            )
            for _, _, meshes, placement in self.recorded_trees
        ])

    @cached_property
    def shoreline_strand(self):
        return coastal_strand(
            self.open_cover.atlas if self.open_cover is not None else None,
            self.source, self.local, self.eye[:2], self.canopy_seed,
            self.water_plan, self.plant_exclusion,
        )

    def woodland_exclusion(self, xy, *, regional=False):
        exclude = np.zeros(len(xy), dtype=bool)
        if self.serra_outcrop is not None:
            exclude |= shapely.intersects_xy(self.serra_outcrop, *xy.T)
        if self.woodland_prior is not None and self.plant_exclusion is not None:
            inferred = shapely.intersects_xy(self.woodland_prior, *xy.T)
            exclude |= inferred & shapely.intersects_xy(self.plant_exclusion, *xy.T)
        if self.recorded_tree_spacing is not None:
            exclude |= shapely.intersects_xy(self.recorded_tree_spacing, *xy.T)
        if self.maquis:
            exclude |= maquis_habitat(self.open_cover, xy) > 0
        if self.fynbos:
            exclude |= fynbos.habitat(self.open_cover, xy) > 0.45
        if self.cedar_glade_atlas is not None:
            exclude |= open_glade_mask(self.cedar_glade_atlas, self.source, xy)
        if self.open_cover is not None and self.open_cover.has_japanese_open_ground:
            exclude |= self.open_cover.japanese_woodland_exclusion(xy)
        if self.glades_marsh:
            exclude |= self.glades_marsh_mask(xy)
        if self.cypress_forest:
            exclude |= surveyed_wetland(self.open_cover, xy, CYPRESS_FOREST)
        if self.cypress_scrub:
            exclude |= surveyed_wetland(self.open_cover, xy, CYPRESS_SCRUB)
        if self.redwood_atlas is not None:
            exclude |= self.redwood_evidence(xy)
        if self.mangrove_atlas is not None:
            exclude |= self.mangrove_evidence(xy)
        if self.birch_atlas is not None:
            exclude |= self.birch_evidence(xy)
        if self.eucalypt_atlas is not None:
            exclude |= eucalypt_habitat(self.eucalypt_atlas, self.source, xy)[1]
        if self.wood_pasture_atlas is not None:
            exclude |= pasture_mask(self.wood_pasture_atlas, self.source, xy)
        if self.summit_atlas is not None:
            exclude |= self.summit_evidence(xy, regional=regional)
        return exclude

    def tree_exclusion(self, xy, *, regional=False):
        excluded = self.woodland_exclusion(xy, regional=regional)
        if self.shoreline_strand is not None:
            excluded |= shapely.intersects_xy(self.shoreline_strand.replaced_woodland, *xy.T)
        if self.canopy_survey is not None and self.woodland_floor is not None:
            confidence, _ = self.canopy_survey.sample(self.source, xy)
            excluded |= (confidence >= 0.43) & shapely.contains_xy(
                self.woodland_floor, *xy.T
            )
        return excluded

    def observed_root_trails(self, observations):
        if (
            not observations
            or self.coihue_forest is None
            or "unpaved path" not in self.local
            or "forest floor" not in self.local
        ):
            return ()
        features = (
            (geometry, tags)
            for layer, geometry, tags in self.source.features
            if layer == "transportation" and not tags.get("brunnel")
        )
        return observed_trail_finishes(self.source, features, observations)

    def observed_trail_roots(self, trails):
        if not trails:
            return ()
        roots = []
        xy, marks = self.stands.woodland
        for trail in trails:
            reach = trail.reach_m + TRAIL_ROOT_REACH_M
            anchor = np.array(trail.anchor.coords[0])
            near = np.linalg.norm(xy - anchor, axis=1) < reach
            near &= shapely.dwithin(shapely.points(xy), trail.axis, TRAIL_ROOT_REACH_M)
            positions, ranks = xy[near], marks[near]
            native = self.coihue_forest(positions, ranks[:, 1])
            if not native.any():
                continue
            positions, ranks = positions[native], ranks[native]
            forms = nitida.cohort(ranks[:, 0], canopy=True)
            radii = np.array([nitida.plan(int(form)).radii(())[0] for form in forms])
            radii *= nitida.site_scale(ranks[:, 2])
            support = planting_surface(
                self.local, anchor, ("forest floor", "unpaved path"), reach=reach
            )
            if support is None:
                continue
            for mesh, soil in exposed_trail_roots(
                self.source, trail, support, positions, radii, ranks[:, 1],
                self.plant_exclusion,
            ):
                roots.append(mesh)
                self.substrate_blends[id(mesh[0])] = soil
        return tuple(roots)

    def grass_and_understory(self, seed):
        exclude = self.ground_cover_exclusion if self.open_cover else None
        snow_depth = (
            self.weather_state.snow_depth_m if self.weather_state is not None else 0.0
        )
        deposit = self.scree_deposit
        yield from grass_batches(
            self.source, self.local, self.eye, seed, self.ground_vegetation_prior,
            self.open_cover, self.default_cover_exclusion, self.ground_cover_exclusion,
            snow_depth_m=snow_depth,
        )
        if "grass" in self.local:
            grass = self.local["grass"]
            bank = self.local.grass_bank
            density = (
                bank.density(grass)
                if bank is not None
                else deposit.turf_density
                if deposit is not None
                else None
            )
            if self.sand_vegetation_margin:
                dune_density = self.sand_vegetation_margin.grass_density
                density = (
                    dune_density
                    if density is None
                    else (lambda xy, base=density: base(xy) * dune_density(xy))
                )
            yield from blades(
                grass,
                self.source,
                self.eye,
                seed,
                exclude=exclude,
                snow_depth_m=snow_depth,
                density=density,
            )
        if (
            deposit is not None
            and "ground" in self.local
            and shapely.dwithin(deposit.turf, shapely.Point(self.eye[:2]), GRASS_REACH_M)
        ):
            vertices, faces = self.local["ground"]
            turf = deposit.turf_faces(vertices, faces)
            if turf.any():
                yield from blades(
                    (vertices, np.asarray(faces)[turf]),
                    self.source,
                    self.eye,
                    seed,
                    exclude=exclude,
                    snow_depth_m=snow_depth,
                    density=deposit.turf_density,
                )
        if "meadow" in self.local:
            yield from meadow_cover(
                self.local["meadow"],
                self.source,
                self.eye,
                seed,
                focal_pixels=self.focal,
                woodland_edges=self.local.meadow_woodland_edges,
                exclude=exclude,
                snow_depth_m=snow_depth,
            )
        if self.open_cover is not None:
            yield from self.open_cover.batches(self.local, self.eye, seed)
            yield from cerrado_turf(self.open_cover, self.local, self.eye, seed)
            yield from steppe_turf(self.open_cover, self.local, self.eye, seed)
        if self.glades_marsh or self.cypress_forest or self.cypress_scrub:
            yield from wetland_graminoids(self.open_cover, self.local, self.eye, seed)
        if self.cypress_forest:
            yield from fallen_branches(
                self.open_cover,
                self.local,
                self.eye,
                seed,
                eligible=partial(surveyed_wetland, self.open_cover, classes=CYPRESS_FOREST),
                materials=MARSH_GROUND,
            )
        if self.blanket_bog is not None:
            yield from self.blanket_bog.batches(
                self.local, self.eye, seed, snow_depth_m=snow_depth
            )
        if self.lomas is not None:
            yield from self.lomas.batches(
                self.local, self.eye, seed, focal_pixels=self.focal
            )
        if self.maquis:
            yield from mediterranean_grass_batches(
                self.open_cover, self.local, self.eye, seed, snow_depth_m=snow_depth
            )
        if self.wood_pasture_atlas is not None:
            yield from mediterranean_grass_batches(
                self.open_cover, self.local, self.eye, seed, snow_depth_m=snow_depth,
                patches=self.pasture_ground_patches,
            )
        if self.marsh is not None:
            yield from self.marsh.batches(
                self.open_cover, self.local, self.eye, seed, snow_depth_m=snow_depth
            )
        yield from summit_tufts(self.summit_sites, self.eye)
        if self.trail_roots:
            yield from rooted_trail_litter(
                self.source, self.local, self.root_trails, self.trail_roots,
                self.eye, self.canopy_seed, exclusion=self.plant_exclusion,
            )
        if "forest floor" in self.local:
            if self.open_cover is not None:
                yield from broadleaf_litter(
                    self.open_cover, self.local, self.woodland_floor,
                    self.eye, self.canopy_seed,
                )
            redwood = self.redwood_evidence if self.redwood_atlas is not None else None
            summit = self.summit_evidence if self.summit_atlas is not None else None
            birch = (
                partial(self.birch_evidence, field=True)
                if self.birch_atlas is not None
                else None
            )
            maquis = self.maquis_floor_exclusion if self.maquis else None
            glades_marsh = self.glades_marsh_mask if self.glades_marsh else None
            paramo_ferns = self.paramo_fern_habitat if self.paramo_woodland else None
            yield from woodland_cover(
                self.local["forest floor"],
                self.source,
                self.woodland_floor,
                self.eye,
                seed,
                exclude=redwood or birch or summit or maquis or self.borneo_forest or glades_marsh,
                fern_exclude=paramo_ferns,
            )
            if self.borneo_forest is not None:
                yield from borneo_understory.understory_batches(
                    self.open_cover,
                    self.local["forest floor"],
                    self.woodland_floor,
                    self.eye,
                    seed,
                )
            if birch is not None:
                yield from birch_field(
                    self.local["forest floor"],
                    self.source,
                    self.woodland_floor,
                    self.eye,
                    seed,
                    birch,
                )
            if redwood is not None and self.stands.redwoods is not None:
                xy, marks = self.stands.redwoods
                near = np.linalg.norm(xy - self.eye[:2], axis=1) < 84
                centres, marks = xy[near], marks[near]
                radius = REDWOOD_RADIUS[redwood_forms(marks)] * marks[:, 2] * 1.52
                stems = shapely.union_all(
                    shapely.buffer(shapely.points(centres), radius)
                )
                floor = self.woodland_floor
                if floor is not None:
                    yield from redwood_ferns(
                        self.local["forest floor"],
                        self.source,
                        floor.difference(stems),
                        self.eye,
                        seed,
                        redwood,
                    )
        yield from bank_plants(
            self.local,
            self.source,
            self.local.shore,
            self.eye,
            seed,
            exclusion=self.plant_exclusion,
        )

    def maquis_floor_exclusion(self, xy):
        return maquis_habitat(self.open_cover, xy) > 0

    def glades_marsh_mask(self, xy):
        return surveyed_wetland(self.open_cover, xy, GLADES_MARSH)

    def paramo_fern_habitat(self, xy):
        return (
            paramo.woodland_habitat(
                self.open_cover, xy, taxon=paramo.WOODLAND_FERN.taxon
            )
            > 0
        )

    def polylepis_evidence(self, xy):
        return paramo.woodland_habitat(self.open_cover, xy, taxon=reticulata.TAXON_ID) > 0.15

    @cached_property
    def default_cover_exclusion(self):
        masks = [body.footprint for body in self.water_plan]
        masks.extend(
            geometry for geometry in (self.plant_exclusion, self.sand_footprint)
            if geometry is not None
        )
        masks.extend(
            geometry for layer, geometry, _ in self.source.features if layer == "building"
        )
        return shapely.union_all(masks)

    @cached_property
    def forest_floor_moss(self):
        centre = self.eye[:2]
        if "forest floor" not in self.local:
            return None
        if paramo.available(self.open_cover, centre, MAT_REACH_M, taxon=None):
            habitat = partial(paramo.woodland_habitat, self.open_cover)
        elif self.coihue_forest is not None and nitida.has_stand_window(
            self.open_cover, centre, MAT_REACH_M
        ):
            habitat = partial(nitida.native_stand, self.open_cover)
        else:
            habitat = self.default_moss_habitat
        return woodland_mats(
            self.source, self.local, centre, self.canopy_seed, habitat,
            exclusion=self.default_cover_exclusion,
        )

    def default_moss_habitat(self, xy):
        woodland = self.woodland_floor
        if woodland is None or woodland.is_empty:
            return np.zeros(len(xy))
        inset = shapely.distance(woodland.boundary, shapely.points(xy))
        shelter = np.clip(inset / 4.0, 0, 1)
        return self.ground_vegetation_prior.moss * (0.31 + 0.69 * shelter)

    @cached_property
    def paramo_tufts(self):
        if self.paramo_grassland:
            return tuple(
                paramo.tuft_instances(
                    self.open_cover, self.local, self.eye, self.canopy_seed
                )
            )
        return ()

    def ground_cover_exclusion(self, xy):
        exclusion = (
            np.zeros(len(xy), dtype=bool)
            if self.open_cover is None else self.open_cover.replaces(xy)
        )
        if self.paramo_grassland:
            exclusion |= paramo.suitability(self.open_cover, xy) > 0
        if self.foredunes is not None:
            exclusion |= shapely.intersects_xy(self.foredunes, *xy.T)
        if self.blanket_bog is not None:
            exclusion |= self.blanket_bog.contains(xy)
        if self.lomas is not None:
            exclusion |= self.lomas.contains(xy)
        if self.maquis:
            exclusion |= self.maquis_floor_exclusion(xy)
        if self.fynbos:
            exclusion |= fynbos.habitat(self.open_cover, xy) > 0.45
        if self.marsh is not None:
            exclusion |= shapely.intersects_xy(self.marsh.footprint, *xy.T)
        if self.glades_marsh:
            exclusion |= self.glades_marsh_mask(xy)
        if self.mangrove_atlas is not None:
            exclusion |= self.mangrove_evidence(xy)
        if self.summit_atlas is not None:
            exclusion |= self.summit_evidence(xy)
        if self.plant_exclusion is not None:
            exclusion |= shapely.intersects_xy(self.plant_exclusion, *xy.T)
        return exclusion

    def ground_blend(self, name, vertices):
        if name == COASTAL_GRANITE:
            return tidal_weathering(self.source, vertices, self.water_plan)
        if name == CHANNEL_BANK:
            return np.asarray(self.local.surface_blends[name], dtype="f4")
        if name == nitida.ROOT:
            return self.substrate_blends[id(vertices)]
        if name == MOSS_MAT:
            return self.forest_floor_moss.litter
        if name == VERGE_STONE:
            return self.verge_stones.colonization
        if name in ROCKY_TRAIL_SURFACES.values():
            return self.rocky_trail_blends[name]
        if name == OBSERVED_GRAVEL_TRAIL or (name == "unpaved path" and self.gravel_trails):
            weights = self.gravel_blends.get(id(vertices))
            if weights is not None and weights[0]() is vertices:
                return weights[1]
        if name in SAND_VEGETATION_BLENDS:
            return self.sand_vegetation_margin.sand_fraction(np.asarray(vertices)[:, :2])
        if name == GRASS_BANK:
            return self.local.grass_bank.weights(len(vertices))
        if name == FOREST_ROADSIDE:
            return self.forest_roadside_blend
        if name in MAQUIS_SURFACES.values() or name in MAQUIS_FLOORS.values():
            return self.substrate_blends[id(vertices)]
        if name in SAND_RUT_BASES:
            if (wear := self.substrate_blends.get(id(vertices))) is not None:
                return wear
            _, wear = self.local.sandy_tracks.sand_surface(
                vertices, self.source, self.canopy_seed
            )
            return wear
        if name in TRAIL_BLEND_TARGETS or name in DUNE_TRAIL_SURFACES:
            return self.trail_blends[name]
        if (
            name in SAND_PARENT_BLENDS
            or name in MINERAL_ROAD_BLENDS
            or name == PALE_GRAVEL
            or name in SANDSTONE_BLENDS
            or name in EVAPORITE_BLENDS
            or name in GLADE_BLENDS
            or name in SCREE_BLENDS
            or name in CYPRESS_FLOOR_BLENDS
            or name in VOLCANIC_BASES
            or name in BASALT_BANK_BASES
            or name in STONE_BLEND_BASES
        ):
            return self.substrate_blends[id(vertices)]
        if name in NATIVE_SOIL_ROADS:
            if (
                name == NATIVE_ROAD
                and (blend := self.substrate_blends.get(id(vertices))) is not None
            ):
                return blend
            xy = np.asarray(vertices)[:, :2]
            pressure = track_pressure(self.source, xy, self.canopy_seed)
            if name == NATIVE_ROAD:
                wear = self.local.native_tracks.vegetation_blend(xy, pressure)
                return track_turf_blend(self.source, xy, self.canopy_seed, wear)
            return self.local.native_tracks.wheel_wear(xy, pressure)
        if name == EVAPORITE_ROAD:
            return self.local.native_tracks.wear(vertices)
        if name == EVAPORITE_PATH:
            edge = self.local.mineral_trail_edges
            if edge is None:
                return None
            return 0.82 * (1 - margin_weights(edge, vertices, MINERAL_TRAIL_SHOULDER_M))
        if (
            name in (OUTCROP_BED_MATERIAL, MATTE_BED, *REEF_BED_MATERIALS)
            or name in SAND_BED_BLENDS
        ):
            return self.bed_material_blends[id(vertices)][1]
        if name == ROCK_BED_MATERIAL:
            for group in self.bed_rock_geometry.values():
                for field in group:
                    if field.vertices is vertices:
                        return field.periphyton
        if name == DRY_CLAY:
            return self.dry_pan.sand_weights(vertices)
        if (
            self.sand
            and self.sand.transition_m
            and name == self.sand.sand
        ):
            margin = sand_margin(self.sand_edge, vertices, self.sand.transition_m)
            if self.sand.erosion is None or self.local.terrain_lattice is None:
                return margin
            clay = exposed_clay_weights(
                vertices, self.local.terrain_lattice, self.source, self.canopy_seed
            )
            if margin is None:
                margin = np.zeros_like(clay)
            return np.column_stack((margin, (1 - margin) * clay))
        if (
            self.sand
            and self.sand.tread_transition_width
            and name == self.sand.tread_margin
        ):
            width = self.sand.tread_transition_width
            weights = sand_margin(self.sand_edge, vertices, width)
            if name not in SECONDARY_GROUND_BLENDS:
                return weights
            if weights is None:
                weights = np.zeros(len(vertices), dtype="f4")
            edge = self.local.mineral_trail_edges
            shoulders = (
                margin_weights(edge, vertices, SAND_TRAIL_SHOULDER_M)
                if edge is not None
                else np.zeros_like(weights)
            )
            return np.column_stack((weights, shoulders))
        if name == MANGROVE_MARGIN:
            return mangrove_margin(
                self.mangrove_atlas, self.source, np.asarray(vertices)[:, :2]
            )
        if name == BIRCH_PATH:
            name = "unpaved path"
        sand_tread = self.sand is not None and name == self.sand.tread
        if (
            (name in ("mojave footpath", SONORAN_PATH) or sand_tread)
            and vertices is self.local.get("unpaved path", (None,))[0]
            and self.local.mineral_trail_edges is not None
        ):
            width = SAND_TRAIL_SHOULDER_M if sand_tread else MINERAL_TRAIL_SHOULDER_M
            return margin_weights(self.local.mineral_trail_edges, vertices, width)
        if name == self.soil_surfaces.get("unpaved road") or (
            sand_tread and vertices is self.local.get("unpaved road", (None,))[0]
        ):
            name = "unpaved road"
        if vertices is not self.local.get(name, (None,))[0]:
            return None
        if name == "unpaved road" and self.local.dirt_road_edges is not None:
            return dirt_road_weights(self.local.dirt_road_edges, vertices)
        if name == "sidewalk" and self.local.sidewalk_terrain_edges is not None:
            return SIDEWALK_DUST_FRACTION * margin_weights(
                self.local.sidewalk_terrain_edges, vertices, SIDEWALK_DUST_MARGIN_M
            )
        if name == "meadow" and self.local.meadow_woodland_edges is not None:
            return margin_weights(
                self.local.meadow_woodland_edges, vertices, MEADOW_MARGIN_M
            )
        if name == "unpaved path" and self.local.trail_litter_edges is not None:
            return trail_litter_weights(
                self.local.trail_litter_edges, vertices, self.source, self.canopy_seed
            )
        return None

    def woody_plants(self, seed, *, eye_route=None, skylight=False):
        yield from self.recorded_trees
        if self.shoreline_strand is not None:
            yield from self.shoreline_strand.batches
        if self.canopy_survey is not None:
            yield from surveyed_regrowth(
                self.canopy_survey,
                self.source,
                self.woodland_floor,
                self.open_cover,
                self.local,
                self.eye[:2],
                seed,
                eye_route=eye_route,
            )
        if self.wax_palm_pasture:
            yield from wax_palm_pasture_batches(
                self.open_cover, self.local, self.eye[:2], seed
            )
        if self.cypress_forest:
            yield from cypress_batches(self.open_cover, self.local, self.eye[:2], seed)
        if self.cypress_scrub:
            yield from cypress_batches(
                self.open_cover, self.local, self.eye[:2], seed, dwarf=True
            )
        if self.maquis:
            yield from maquis_batches(self.open_cover, self.local, self.eye[:2], seed)
        if self.fynbos:
            yield from fynbos.fynbos_batches(
                self.open_cover, self.local, self.eye[:2], self.canopy_seed,
                self.default_cover_exclusion,
            )
        if self.dry_pan is not None and self.dry_pan.standing_dead:
            yield from camelthorn_batches(
                self.stands.camelthorns,
                self.local,
                self.eye[:2],
                250,
                eye_route=eye_route,
            )
        if self.open_cover is not None:
            yield from savanna_woody(self.open_cover, self.local, self.eye[:2], seed)
            yield from cerrado_woody(self.open_cover, self.local, self.eye[:2], seed)
            yield from afromontane_ferns(
                self.open_cover, self.local, self.water_plan, self.eye[:2], seed
            )
            yield from kiokio_batches(
                self.open_cover, self.local, self.water_plan, self.eye[:2], seed
            )
            if self.paramo_woodland:
                yield from paramo.woodland_ferns(
                    self.open_cover, self.local, self.eye[:2], seed
                )
            yield from steppe_shrubs(self.open_cover, self.local, self.eye[:2], seed)
            yield from craters_woodland(self.open_cover, self.local, self.eye[:2], seed)
            yield from mojave_yuccas(self.open_cover, self.local, self.eye[:2], seed)
            yield from mojave_blackbrush(
                self.open_cover, self.local, self.eye[:2], seed
            )
            yield from mojave_woodland(self.open_cover, self.local, self.eye[:2], seed)
            yield from sonoran_woody(self.open_cover, self.local, self.eye[:2], seed)
            yield from white_sands_woody(
                self.open_cover, self.local, self.eye[:2], seed
            )
            yield from chenopod_shrubs(
                self.open_cover, self.local, self.eye[:2], seed,
                gravel_tread=self.mineral_roads.get(PALE_GRAVEL),
            )
            if self.foredunes is not None:
                yield from foredune_batches(
                    self.open_cover, self.local, self.foredunes, self.eye[:2], seed
                )
            if self.sand is not None and self.sand.sand == WADI_VALLEY_SAND:
                yield from wadi_shrubs(
                    self.open_cover, self.local, self.sand_area, self.eye[:2], seed
                )
        yield from summit_shrubs(self.summit_sites)
        root_domain = shapely.union_all((self.woodland_floor, self.stands.verges))
        if self.plant_exclusion is not None:
            root_domain = root_domain.difference(self.plant_exclusion)
        if self.stands.redwoods is not None:
            yield from redwood_batches(
                self.local, self.stands.redwoods, self.eye[:2], 250, eye_route=eye_route
            )
        if self.stands.mangroves is not None:
            yield from mangrove_batches(
                self.local,
                self.stands.mangroves,
                self.eye[:2],
                250,
                eye_route=eye_route,
            )
        if self.stands.birches is not None:
            yield from birch_batches(
                self.local, self.stands.birches, self.eye[:2], 250, eye_route=eye_route
            )
        if self.stands.eucalypts is not None:
            yield from eucalypt_batches(
                self.local,
                self.stands.eucalypts,
                self.eye[:2],
                250,
                eye_route=eye_route,
                exclusion=self.plant_exclusion,
            )
        if self.stands.wood_pasture is not None:
            yield from pasture_batches(
                self.local,
                self.stands.wood_pasture,
                self.eye[:2],
                250,
                self.focal,
                exclusion=self.plant_exclusion,
                eye_route=eye_route,
            )
            yield from pasture_shrub_batches(self.open_cover, self.local, self.eye, seed)
        yield from tree_batches(
            self.source,
            250,
            seed,
            self.focal,
            root_domain,
            eye_xy=self.eye[:2],
            eye_z=self.eye[2],
            soil=self.local,
            eye_route=eye_route,
            mature=self.stands.woodland,
            riverside=self.stands.riverside,
            exclude=self.tree_exclusion,
            redcedar=self.redcedar,
            borneo=self.borneo_forest,
            guinean=self.guinean_forest,
            coihue=self.coihue_forest,
            polylepis=self.polylepis,
            skylight=skylight,
            woodland_prior=self.woodland_prior,
        )
        if "forest floor" in self.local:
            exclude = None
            if self.summit_atlas is not None:
                exclude = self.summit_evidence
            elif self.birch_atlas is not None:
                exclude = self.birch_evidence
            elif (
                self.cedar_glade_atlas is not None or self.maquis or self.glades_marsh
                or self.wood_pasture_atlas is not None
            ):
                exclude = self.woodland_exclusion
            yield from woodland_shrubs(
                self.local["forest floor"],
                self.source,
                self.woodland_floor,
                self.eye,
                seed,
                exclude=exclude,
            )
