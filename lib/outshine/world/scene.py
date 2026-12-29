"""Camera-driven world products shared by both reference renderers."""

import math
from collections import deque
from dataclasses import replace
from datetime import datetime
from functools import cached_property, partial
from weakref import ref

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.transport.ground_lane_markings import WheelPolish
from outshine.architecture.transport.viaducts import DEFAULT_ROAD_CLEARANCE_M
from outshine.architecture.transport.walk_clearance import (
    WALK_FINISH_ALLOWANCE_M,
    WALK_HEADROOM_M,
)
from outshine.geometry.mesh_buffers import (
    MeshBuffers,
    SurfaceDraw,
    compact_mesh,
    index_triangles,
)
from outshine.geometry.normals import (
    face_vectors,
    vertex_normals,
    welded_vertex_normals,
)
from outshine.geometry.point_grid import PolygonGrid
from outshine.geometry.polygons import mesh_footprint, obstacle_union
from outshine.geometry.segment_crossings import line_margin_distance
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangulation import refine_near_surface
from outshine.materials.aeolian_sand import (
    BEACH_SAND_SURFACES,
    COASTAL_IRONSAND,
    ECOREGION_SAND,
    RESTINGA_SAND,
    SAND_BED_BLENDS,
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
from outshine.materials.mangrove_floor import (
    MANGROVE_FLOOR_BLENDS,
    MANGROVE_FLOOR_SURFACES,
    MangroveFloor,
)
from outshine.materials.mineral_finishes import PAINT_WHEEL_WEAR
from outshine.materials.needle_litter import NEEDLE_FLOOR, NEEDLE_TRAIL
from outshine.materials.palette import SECONDARY_GROUND_BLENDS
from outshine.materials.pavement_rain import PAVEMENT_DRY, rain_surfaces
from outshine.materials.posidonia_matte import MATTE_BED
from outshine.materials.salt_crust import SALT_CRUST
from outshine.materials.soil_palette import soil_palette
from outshine.rendering.spotlights import Spotlight
from outshine.sources.coverage import SourceCoverage
from outshine.sources.elevation import dem_longitude
from outshine.sources.raster_elevation import RasterSamples
from outshine.terrain.bank_cover import GRASS_BANK
from outshine.terrain.basalt_relief import (
    BANK_REACH_M,
    basalt_bank_relief,
    refine_block_lava,
)
from outshine.terrain.clay_badland import ClayBadland
from outshine.terrain.coastal_granite import (
    COASTAL_GRANITE,
    COASTAL_GRANITE_BASES,
    COASTAL_GRANITE_FEATHER_M,
    COASTAL_GRANITE_SURFACES,
    PLATFORM_LICHEN_FRACTION,
    SHEETED_GRANITE,
    VIC_GRANITE_SHORE,
    mapped_granite_sites,
    observed_coastal_rocks,
    sheeted_granite_blend,
    tidal_weathering,
)
from outshine.terrain.coastal_granite_relief import coastal_granite_relief
from outshine.terrain.coastal_schist import coastal_schist
from outshine.terrain.coastal_stack import coastal_stacks
from outshine.terrain.concretions import SEPTARIAN_RIND
from outshine.terrain.cover_transition import ground_cover_transition
from outshine.terrain.evaporite import (
    EVAPORITE_BLENDS,
    EVAPORITE_PATH,
    EVAPORITE_ROAD,
    EVAPORITE_SURFACES,
    EVAPORITE_UNIT,
    evaporite_weights,
)
from outshine.terrain.exposure import PolygonExposure, TerrainExposure
from outshine.terrain.forest_roadside import (
    FOREST_ROADSIDE,
    OCHRE_PAVEMENT_MARGIN,
    OCHRE_ROADSIDE,
    PAVEMENT_MARGIN,
    PAVEMENT_MARGIN_M,
    SHOULDER_WIDTH_M,
    WalkMargin,
    pavement_margin_weights,
    shoulder_weights,
    subdivide_open_shoulder,
)
from outshine.terrain.glacial_blocks import GLACIAL_BLOCK, glacial_blocks
from outshine.terrain.granite_corestones import granite_corestones
from outshine.terrain.granodiorite import GRANODIORITE_UNITS, ROCK_MATERIAL, rock_field
from outshine.terrain.ground_surface import (
    MEADOW_MARGIN_M,
    MINERAL_TRAIL_SHOULDER_M,
    PASSAGE_WIDTH_M,
    PAVED_WALK_MATERIALS,
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    dirt_road_weights,
    indexed_surface_elevations,
    margin_weights,
    terrain_triangles,
)
from outshine.terrain.horizon import HORIZON_RANGE_M, view_sector
from outshine.terrain.horizon_cover import (
    WoodlandSupport,
    cover_receipts,
    distant_cover,
)
from outshine.terrain.inferred_scree import inferred_scree_field
from outshine.terrain.jointed_granite import granite_grus_apron, jointed_granite
from outshine.terrain.land_cover import (
    CLAY_FOOTPATH,
    MAQUIS_FLOORS,
    MAQUIS_SURFACES,
    PARCEL_SURFACES,
    WEATHERED_CLAY_ROCK,
)
from outshine.terrain.lava_blocks import basalt_bank_field, lava_block_field
from outshine.terrain.ledge_slabs import ledge_slabs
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
from outshine.terrain.mineral_surfaces import (
    GRUS_BLENDS,
    MINERAL_BASES,
    MINERAL_SURFACES,
    SALT_ROAD_SURFACE,
    SALT_WORN_SURFACES,
    WEATHERED_GRANITE,
    mapped_minerals,
)
from outshine.terrain.moraine import (
    MORAINE_BLENDS,
    MORAINE_CLAST,
    MORAINE_SURFACES,
    mapped_moraine,
)
from outshine.terrain.native_tracks import (
    DRY_ROAD_MATERIALS,
    DRY_TREAD_MATERIALS,
    NATIVE_ROAD,
    NATIVE_SOIL_ROADS,
    native_track_surfaces,
    native_tracks,
)
from outshine.terrain.natural_relief import (
    BEACH_RELIEF,
    DRY_RELIEF,
    FITTED_GROUND_SURFACES,
    FOREST_RELIEF,
    SEDIMENTARY_RELIEF,
    dry_relief_field,
    dry_relief_prior,
    natural_surface_reliefs,
    relief_contacts,
    resample_fitted_ground,
)
from outshine.terrain.natural_substrate import SUBSTRATE_SURFACES, NaturalSubstrate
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
from outshine.terrain.ravine_blocks import RAVINE_GRANITE, ravine_blocks
from outshine.terrain.regional_cover import WoodlandCover
from outshine.terrain.rock_support import rock_support
from outshine.terrain.salt_tracks import REGIONAL_TREAD_FRACTION, observed_salt_wear
from outshine.terrain.sand_erosion import exposed_clay_weights, sand_scarp_relief
from outshine.terrain.sandstone import (
    COASTAL_STRATA_UNITS,
    PENINSULA_SANDSTONE_UNIT,
    SANDSTONE_BLENDS,
    SANDSTONE_OUTCROP_SURFACES,
    SANDSTONE_RECIPES,
    SERRA_SANDSTONE_UNIT,
    WADI_SANDSTONE_SURFACES,
    mapped_sandstone,
    mapped_serra_outcrop,
    sandstone_outcrop_exposures,
    sandstone_weights,
)
from outshine.terrain.sandstone_relief import (
    PENINSULA_RELIEF_REACH_M,
    SandstoneCliffs,
    coastal_strata,
    peninsula_sandstone_relief,
)
from outshine.terrain.sandstone_talus import sandstone_talus
from outshine.terrain.sedimentary_cover import sedimentary_cover
from outshine.terrain.shingle import (
    SHINGLE_BLENDS,
    SHINGLE_CLAST,
    SHINGLE_SURFACES,
    mapped_shingle,
    shingle_cobbles,
)
from outshine.terrain.slab_lava import (
    SLAB_LAVA_BASES,
    SLAB_LAVA_RELIEF,
    SLAB_LAVA_SURFACES,
    SlabLavaExposure,
    slab_lava_field,
)
from outshine.terrain.stone_cover import (
    CRUST_SURFACES,
    CRUST_SUSCEPTIBILITY,
    DAMP_STONE_SURFACES,
    MOSS_STONE_MOISTURE,
    RETAINING_RUNOFF_SURFACE,
    SHORE_STONE_SURFACES,
    SHORE_STONE_SUSCEPTIBILITY,
    STONE_BLEND_BASES,
    retaining_wall_wash,
    shore_stone_weights,
    stone_cover_weights,
    stone_moss_relief,
    stone_moss_weights,
)
from outshine.terrain.stone_treads import (
    QUARTZ_TREAD,
    trail_treads,
    tread_sediment_weight,
)
from outshine.terrain.substrates.bedrock.igneous.granite import (
    GLACIATED_GRANITE_SURFACE,
)
from outshine.terrain.substrates.bedrock.metamorphic.greenschist import (
    SCHIST_BLENDS,
    SCHIST_SURFACES,
)
from outshine.terrain.substrates.soil.mineral import OCHRE_CLAY_LOAM_SURFACE
from outshine.terrain.surface_relief import (
    indexed_boundary_distance,
    subdivide_visible_edges,
)
from outshine.terrain.trail_stones import VERGE_STONE, VOLCANIC_VERGE, trail_stones
from outshine.terrain.volcanic import (
    BASALT_BANK_BASES,
    BASALT_BANK_FORM,
    BASALT_BANK_SURFACES,
    SLAB_LAVA_FORM,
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
from outshine.terrain.window_join import join_ground_window
from outshine.terrain.woodland_floor import (
    MAX_ORGANIC_RISE_M,
    MAX_TRAIL_SHOULDER_RISE_M,
    RELIEF_REACH_M,
    conifer_floor_relief,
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
    restinga,
    restinga_shore,
    snow_tussock,
    yushan_cane,
)
from outshine.vegetation.aquatic_plants import (
    aquatic_profiles,
)
from outshine.vegetation.atlantic_bog import BLANKET_PEAT, AtlanticBlanketBog
from outshine.vegetation.atlas import DESERT_BIOME, VegetationAtlas
from outshine.vegetation.bank_moss import bank_moss_mats
from outshine.vegetation.bank_vegetation import bank_plants
from outshine.vegetation.boreal_floor import BorealFloor
from outshine.vegetation.bryophytes import (
    BANK_MOSS,
    BOREAL_MOSS_FLOOR,
    MAT_REACH_M,
    MOSS_MAT,
    stone_moss_cover,
    woodland_mats,
)
from outshine.vegetation.camelthorn import camelthorn_batches
from outshine.vegetation.canopy_light import (
    CanopyLight,
    StandGroundLight,
    mean_canopy_transmission,
)
from outshine.vegetation.canopy_survey import surveyed_regrowth
from outshine.vegetation.cerrado_woody import cerrado_woody
from outshine.vegetation.chenopod_shrubland import chenopod_shrubs
from outshine.vegetation.cliff_heath import WA_CLIFF_HEATH, CliffHeath, mainland_heath
from outshine.vegetation.coastal_floor import CoastalFloor
from outshine.vegetation.coastal_scrub import (
    SCRUB_LANDSCAPE_REACH_M,
    SCRUB_PROFILES,
    VIC_OPEN_UNITS,
    VIC_WOODLAND_STATURE,
    coastal_habitat_footprints,
    coastal_scrub_sites,
)
from outshine.vegetation.coastal_strand import coastal_strand
from outshine.vegetation.craters_woodland import craters_woodland
from outshine.vegetation.deadwood import deadwood_batches
from outshine.vegetation.deciduous_season import deciduous_leaf_fraction
from outshine.vegetation.default_cover import (
    GroundVegetationPrior,
    grass_batches,
    regional_grass_support,
)
from outshine.vegetation.eastern_redcedar import redcedar_sites
from outshine.vegetation.eucalypt import (
    EUCALYPT_FORMS,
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
from outshine.vegetation.fern_cover import near_fern_batches, riparian_fern_cover
from outshine.vegetation.floodplain_forest import FloodplainForest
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
from outshine.vegetation.forest_inventory import ForestInventory
from outshine.vegetation.forest_sorrel import ForestSorrel
from outshine.vegetation.fractional_cover import CoverFractions
from outshine.vegetation.grass_cover import GRASS_REACH_M, blades
from outshine.vegetation.grass_season import seasonal_straw
from outshine.vegetation.hawaiian_cliffs import cliff_plants, cliff_shrubland
from outshine.vegetation.herbaceous_wetland import FLOODPLAIN_FLOORS, HerbaceousWetland
from outshine.vegetation.kinabalu import (
    KINABALU_ECOREGION,
    sheltered_sites,
    summit_mask,
    summit_shrubs,
    summit_surfaces,
    summit_tufts,
)
from outshine.vegetation.landscape_cover import (
    cliff_heath_landscape,
    coastal_scrub_landscape,
    landscape_cover,
    montane_forest_cover,
    open_ground_landscape,
    raster_window,
    smooth_ramp,
)
from outshine.vegetation.lomas import LomasCover
from outshine.vegetation.mangroves import (
    MANGROVE_FORMS,
    MANGROVE_MARGIN,
    MANGROVE_REACH_M,
    mangrove_batches,
    mangrove_footprint,
    mangrove_margin,
    mangrove_mask,
)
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
from outshine.vegetation.observed_low import opening_footprint
from outshine.vegetation.open_cover import (
    RegionalOpenCover,
    cerrado_turf,
    planting_surface,
    steppe_turf,
)
from outshine.vegetation.open_ground import (
    OPEN_GROUND_SOIL_SUPPORTS,
    OpenGroundHabitat,
    small_surface_weights,
    surface_weights,
)
from outshine.vegetation.pacific_ferns import sword_fern_batches, sword_fern_habitat
from outshine.vegetation.peatland import Peatland
from outshine.vegetation.periphyton import ALGAL_FILAMENTS, lake_rock_filaments
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.plants.asplenium import africanum
from outshine.vegetation.plants.betula.pubescens import BIRCH_HEIGHT
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.oxalis import oregana
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.sequoia.sempervirens import (
    CROWN_BASE as REDWOOD_CROWN_BASE,
)
from outshine.vegetation.plants.sequoia.sempervirens import (
    CROWN_REACH as REDWOOD_CROWN_REACH,
)
from outshine.vegetation.plants.sequoia.sempervirens import HEIGHT as REDWOOD_HEIGHT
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
from outshine.vegetation.regional_canopy import (
    CROWN_HEIGHT_M,
    WOODLAND_WIDTH_M,
    CrownView,
    woodland_crown_reach,
)
from outshine.vegetation.regional_woody import savanna_woody, steppe_shrubs
from outshine.vegetation.riparian_ferns import riparian_fern_stands
from outshine.vegetation.road_clearance import RoadClearance
from outshine.vegetation.rock_ferns import ROCK_FERN, ROCK_FERN_REACH_M, fern_contacts
from outshine.vegetation.rocky_grassland import RockyGrassland
from outshine.vegetation.saldanha_strandveld import Strandveld
from outshine.vegetation.sonoran import SONORAN_PATH, sonoran_woody
from outshine.vegetation.sparse_canopy import (
    HALO_M as SPARSE_HALO_M,
)
from outshine.vegetation.sparse_canopy import (
    SITE_REACH_M as SPARSE_SITE_REACH_M,
)
from outshine.vegetation.sparse_canopy import (
    procedural_sparse_sites,
    sparse_profiles,
    sparse_trees,
    sparse_woodland_optics,
    survey_replaces_tree,
)
from outshine.vegetation.understory import woodland_cover
from outshine.vegetation.upland_heath import UplandHeath, mapped_upland_heath
from outshine.vegetation.vereda import vereda_banks, vereda_graminoids, vereda_woody
from outshine.vegetation.wadi_shrubs import wadi_shrubs
from outshine.vegetation.wax_palm_pasture import (
    PALM_PASTURE,
    WAX_PALM,
    wax_palm_pasture_batches,
)
from outshine.vegetation.white_sands import white_sands_woody
from outshine.vegetation.wind_spruce import WindSpruce
from outshine.vegetation.wood_pasture import (
    DEHESA_UNIT,
    OAK_HEIGHTS,
    pasture_batches,
    pasture_grass_patches,
    pasture_mask,
    pasture_trail_turf,
)
from outshine.vegetation.wood_pasture_shrubs import pasture_shrub_batches
from outshine.vegetation.woodland import tree_batches
from outshine.vegetation.woodland_habitat import WoodlandHabitat
from outshine.vegetation.woodland_placement import WOODLAND_WATER_SETBACK_M, habitat
from outshine.vegetation.woodland_prior import (
    atlas_woodland,
    boreal_conifers,
    dated_woodland_openings,
    mapped_woodland_openings,
    standalone_woodland,
    unmapped_woodland,
)
from outshine.vegetation.woodland_roots import TRAIL_ROOT_REACH_M, exposed_trail_roots
from outshine.vegetation.woodland_shrubs import (
    SHRUB_REACH_M,
    shrub_batches,
    woodland_shrubs,
)
from outshine.vegetation.woodland_sites import (
    CANOPY_CANDIDATES_PER_M2,
    CANOPY_SCALE,
    MIN_STEM_SPACING_M,
    stem_reservations,
)
from outshine.water.bed_outcrops import (
    OUTCROP_BED_MATERIAL,
)
from outshine.water.benthic_cover import BENTHIC_MATERIALS, benthic_covers
from outshine.water.caustics import sees_caustic_depth, water_caustics
from outshine.water.coastal_surf import CoastalWaveState, coastal_surf
from outshine.water.ocean_horizon import ocean_horizon
from outshine.water.optics import (
    body_optics,
    optics_profiles,
)
from outshine.water.river_control import control_surfaces
from outshine.water.rock_bed import (
    LAKESHORE_FILM_ROCK,
    ROCK_BED_MATERIAL,
    coat_lakeshore_rocks,
    lakeshore_periphyton_profiles,
    lakeshore_rock_material,
    rocky_habitats,
)
from outshine.water.scene_detail import AquaticView
from outshine.water.sediment_relief import SedimentRelief
from outshine.water.shingle_bed import SHINGLE_BED, shingle_beds
from outshine.water.shore_mesh import join_water_window
from outshine.water.shore_substrate import (
    DAMP_SOIL_MATERIALS,
    MINERAL_BED_BLENDS,
    SHORE_VIEW_M,
    damp_soil_shore,
    mineral_bed_deposits,
    mineral_shore,
    observed_sandy_beds,
    sandy_beds,
)
from outshine.water.surveyed_reef import REEF_BED_MATERIALS
from outshine.water.swash import fitted_swashes
from outshine.water.water_bed import (
    nearshore_bed,
)
from outshine.water.waves import (
    fitted_fetch,
    water_waves,
    whitecap_parameters,
    wind_parameters,
)
from outshine.weather.climate_normals import climate_normals
from outshine.weather.geomagnetic import GeomagneticActivity
from outshine.weather.solar import solar_disk_transport
from outshine.weather.view import view_weather
from outshine.world import LOCAL_RADIUS_M
from outshine.world.architecture_lights import (
    architecture_spotlights,
    exterior_entrance_light_level,
)
from outshine.world.celestial import celestial_bodies
from outshine.world.dry_pan import mapped_dry_pan
from outshine.world.mesh import assemble
from outshine.world.region_preparation import prepare_region
from outshine.world.regional import (
    batch_regional_water,
    beyond_region,
    join_horizon_ground,
    regional_ground_height,
    regional_marsh_features,
    regional_meshes,
    regional_stands,
    skyline_meshes,
    stand_sources,
)
from outshine.world.sand_deposits import (
    SandVegetationMargin,
    inferred_sandy_foreshore,
    observed_sand_cover,
    regional_sand,
    sand_at_observed_shore,
    sand_deposit,
    sand_margin,
)
from outshine.world.view import (
    CAMERA_CLIP_FAR_M,
    DEFAULT_CLIP_NEAR_M,
    Projection,
    fitted_support,
    locate_camera,
    overlay_height,
    submerged_view,
)


def subdivide_ground_draw(draw, projection):
    if not len(draw.faces):
        return draw
    vertices = np.asarray(draw.vertices, dtype=float)
    faces = np.asarray(draw.faces, dtype=int)
    if faces.shape[1] == 4:
        faces = terrain_triangles(faces)
    fields = (field for field in (vertices, draw.blend, draw.normals) if field is not None)
    samples, faces = subdivide_visible_edges(np.column_stack(tuple(fields)), faces, projection)
    if len(samples) == len(vertices):
        return draw
    blend = None
    if draw.blend is not None:
        shape = np.shape(draw.blend)[1:]
        blend = samples[:, 3:3 + np.prod(shape, dtype=int)].reshape(len(samples), *shape)
    normals = None if draw.normals is None else samples[:, -3:]
    return draw._replace(vertices=samples[:, :3], faces=faces, blend=blend, normals=normals)


def shade_continuous_ground(draws, materials, *, steep_rock=()):
    smooth = {}
    for i, draw in enumerate(draws):
        material = STONE_BLEND_BASES.get(draw.material, draw.material)
        if material not in materials or not len(draw.faces):
            continue
        vertices = np.asarray(draw.vertices, dtype=float)
        faces = np.asarray(draw.faces, dtype=int)
        if faces.shape[1] == 4:
            faces = terrain_triangles(faces)
        x, y, z = face_vectors(vertices, faces).T
        limit = 0.08 if material in steep_rock else 0.5
        gentle = z > limit * np.sqrt(x * x + y * y + z * z)
        if gentle.any():
            # Keep the original faces when the entire draw shares normals.
            smooth[i] = (vertices, faces, None) if gentle.all() else (vertices, faces[gentle], faces[~gentle])
    if not smooth:
        yield from draws
        return
    normals = iter(welded_vertex_normals(
        [(vertices, faces) for vertices, faces, _ in smooth.values()],
        tolerance=1e-5,
    ))
    for i, draw in enumerate(draws):
        if i not in smooth:
            yield draw
            continue
        _, faces, steep = smooth[i]
        shading = next(normals)
        yield draw._replace(faces=faces, normals=shading)
        if steep is not None:
            yield draw._replace(faces=steep)


def prepare_view(place, config):
    projection = Projection.from_camera(place, config)
    region = prepare_region(place, config, projection.fov_deg, projection.focal_pixels)
    return SceneView(region, projection, place, config)


def _walk_margin(view):
    edge = view.local.support.walk_terrain_edges
    margin = getattr(view, "_walk_margin", None)
    if margin is None or margin.edge is not edge:
        margin = view._walk_margin = WalkMargin(edge)
    return margin


class SceneView:
    deciduous_leaf_area = 1.0
    gravel_trails = ()
    rocky_trails = ()
    stone_treads = None
    clay_badland = None
    vegetation_detail_path = None
    regional_grass = None
    observed_sand_surfaces = ()
    sandy_foreshore = None
    upland_heath_area = None
    ledge_slabs = None

    def __init__(self, region, projection, place, config):
        self.utc = datetime.fromisoformat(place.get("utc", config["utc"]))
        if (detail_path := place.get("vegetation_detail_path_m")) is not None:
            points = np.asarray(detail_path, dtype=float)
            if (
                points.ndim != 2 or points.shape[1] != 3
                or not len(points) or not np.isfinite(points).all()
            ):
                raise ValueError("vegetation_detail_path_m requires finite east, north and up stations")
            self.vegetation_detail_path = points
        self.regional_ground_transitions = config.get("regional_ground_transitions", True)
        activity = place.get("geomagnetic_activity", config.get("geomagnetic_activity"))
        self.geomagnetic_activity = (
            GeomagneticActivity(**activity) if activity is not None else None
        )
        self.exposure_ev = float(place.get("exposure_ev", 0.0))
        if not math.isfinite(self.exposure_ev):
            raise ValueError("camera exposure requires finite compensation in stops")
        self.clip_near_m = float(place.get("clip_near_m", DEFAULT_CLIP_NEAR_M))
        if not 0 < self.clip_near_m < CAMERA_CLIP_FAR_M:
            raise ValueError("camera near clip must lie between zero and the far clip")
        lights = (Spotlight(**values) for values in config.get("spotlights", ()))
        self.spotlights = tuple(light for light in lights if light.intensity_cd > 0)
        self.fov, self.focal = projection.fov_deg, projection.focal_pixels
        self.canopy_seed = config["seed"]
        self.region = region
        self.source = region.source
        self.frame = region.frame
        domain = region.domain
        self.viaducts = region.viaducts
        approaches = region.approaches
        crossings = region.crossings
        self.canopy_survey = region.canopy_survey
        self.deadwood = config.get("deadwood", ())
        self.bridgeheads = region.bridgeheads
        self.far = region.far
        self.faces = region.faces
        self.skyline = region.skyline
        self._cover_place = place
        self.transport = region.transport
        self.gravel_trails = region.gravel_trails
        self.rocky_trails = region.rocky_trails
        self.water_plan = region.water_plan
        origin = np.array([self.source.lon, self.source.lat])

        def project_observed_water(xy):
            lon, lat = (xy - origin).T
            return np.column_stack(((lon + 180) % 360 - 180, lat)) * self.source.metres

        self.observed_open_water = tuple(
            shapely.transform(shape(feature["geometry"]), project_observed_water)
            for feature in config.get("observed_open_water", ())
        )
        self.coastal_survey = region.coastal_survey
        self.eye_height_m = place.get("eye_height_m", config["eye_height_m"])
        anchor = locate_camera(
            place, self.eye_height_m, self.source, self.water_plan
        )
        xy = anchor.xy
        utc = self.utc
        atlas_path = config.get("vegetation_atlas")
        atlas = VegetationAtlas(atlas_path) if atlas_path is not None else None
        self.mineral_surfaces = mapped_minerals(atlas, self.source, self.canopy_seed, HORIZON_RANGE_M)
        slab = self.mineral_surfaces.get(GLACIATED_GRANITE_SURFACE)
        self.glaciated_granite_core = slab.interior if slab is not None else None
        salt = self.mineral_surfaces.get(SALT_CRUST)
        self.salt_footprint = salt.footprint if salt is not None else None
        self.observed_salt_wear = (
            observed_salt_wear(
                self.source, config.get("salt_wear_observations", ()), utc.date().isoformat(),
                salt, domain, self.water_plan,
            )
            if salt is not None else None
        )
        self.sedimentary_cover = (
            sedimentary_cover(self.source, atlas, recipe, self.canopy_seed)
            if (recipe := config.get("sedimentary_terrain")) is not None else None
        )
        self.serra_outcrop = mapped_serra_outcrop(atlas, self.source)
        self.mineral_roads, self.gravel_tyres = (
            mapped_mineral_road_plan(self.source, atlas.mineral_road_tiles)
            if atlas is not None and atlas.mineral_road_tiles else ({}, None)
        )
        sample = atlas.sample(self.source.lat, self.source.lon) if atlas else None
        self.deciduous_leaf_area = deciduous_leaf_fraction(
            self.source.lat, utc, sample.biome_id if sample else None,
            elevation_m=self.source.datum,
        )
        self.seasonal_straw = seasonal_straw(self.source.lat, utc, sample)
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
        self.mangrove_domain = mangrove_footprint(atlas, self.source) if atlas else shapely.Polygon()
        self.mangrove_atlas = atlas if not self.mangrove_domain.is_empty else None
        self.redwood_atlas = (
            atlas
            if sample
            and REDWOOD_TAXON in sample.native_candidates
            and OLD_GROWTH_REDWOOD in atlas.observation_indices
            else None
        )
        palette = soil_palette(sample, utc)
        self.soil_surfaces = palette.surfaces
        self.mineral_roadside = self.soil_surfaces.get("ground") == OCHRE_CLAY_LOAM_SURFACE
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
        self.sand, self.sand_footprint, self.sand_vegetation = (
            sand_deposit(
                atlas,
                self.source,
                (*self.source.receipts, *self.transport.receipts),
                domain.union(view_sector(place, self.focal, HORIZON_RANGE_M)),
                local=domain,
            )
            if atlas
            else (None, None, None)
        )
        if self.sand_vegetation is not None:
            self.source.features, self.sand_footprint = observed_sand_cover(
                self.source.features, self.sand_footprint, self.sand_vegetation,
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
            self.sand_footprint = sand_at_observed_shore(
                self.sand_footprint, region.shoreline_changes,
            )
            self.sand_area = self.sand_footprint.intersection(domain.buffer(2))
        else:
            self.sand = (
                SAND_PROFILES.get(ECOREGION_SAND.get(sample.ecoregion_id))
                if sample
                else None
            )
            self.sand_area = sand_at_observed_shore(
                mapped_sand(self.source.features), region.shoreline_changes,
            )
        if self.sand_area is not None and self.sand_area.is_empty:
            self.sand_area = None
            if self.sand_footprint is None:
                self.sand = None
        substrate_breaks = []
        shingle_evidence = tuple(config.get("observed_shingle_beaches", ()))
        if atlas is not None:
            bounds = np.asarray(domain.bounds).reshape(2, 2) / self.source.metres + origin
            shingle_evidence += tuple(atlas.shingle_beaches(bounds.ravel()))
        self.shingle = mapped_shingle(self.source, shingle_evidence, self.canopy_seed)
        if self.shingle is not None:
            substrate_breaks.append(self.shingle.breaks(domain))
        if self.sand_footprint is not None and self.sand.wet is not None:
            foreshore = inferred_sandy_foreshore(
                self.source, self.sand_footprint, self.water_plan, domain,
                reservations=(
                    self.sand_vegetation,
                    atlas_woodland(atlas, self.source, LOCAL_RADIUS_M, observed=True),
                    self.shingle.footprint if self.shingle is not None else None,
                    *(exposure.footprint for exposure in self.mineral_surfaces.values()),
                    *(contact.footprint for contact in (*region.crossings, *region.approaches)),
                ),
            )
            if not foreshore.is_empty:
                self.sandy_foreshore = foreshore
                self.sand_footprint = self.sand_footprint.union(foreshore)
                self.sand_area = self.sand_footprint.intersection(domain.buffer(2))
        self.observed_sand_surfaces = (
            self.sand.margin_surfaces
            if self.sand_footprint is not None and self.sand.bed_transition_m is not None
            else ()
        )
        self.sand_vegetation_margin = (
            SandVegetationMargin(
                self.sand, self.sand_footprint, self.source, self.canopy_seed ^ 0xEA63
            )
            if self.sand_footprint is not None and self.sand.vegetation_margin_m
            else None
        )
        self.moraine_deposit = mapped_moraine(
            atlas, self.source, domain, self.canopy_seed,
            water_plan=self.water_plan, sand=self.sand_area,
        )
        self.scree_deposit = mapped_scree(
            self.source.features,
            self.sand_area,
            source=self.source,
            seed=self.canopy_seed,
            crust=coherent_lava_footprint(atlas, self.source, 250) if atlas else None,
        ) if atlas is not None else None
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
        substrate_breaks.extend(
            edge for mineral in self.mineral_surfaces.values()
            if not (edge := mineral.exposure.boundary.intersection(domain)).is_empty
        )
        if self.glaciated_granite_core is not None:
            substrate_breaks.append(self.glaciated_granite_core.boundary.intersection(domain))
        if self.observed_salt_wear is not None:
            substrate_breaks.extend(self.observed_salt_wear.breaks())
        self.woodland_prior = None
        self.woodland_habitat = None
        self.natural_substrate = (
            NaturalSubstrate(self.habitat_elevation, self.canopy_seed) if atlas is None else None
        )
        green_cover = None
        self.green_cover_receipts = ()
        green_recipe = place.get("observed_green_cover", config.get("observed_green_cover"))
        low_mixture = green_recipe is not None and green_recipe.get("low_mixture", False)
        if green_recipe is not None:
            url, digest = green_recipe["url"], green_recipe["sha256"]
            pins = config.get("source_pins")
            if pins is not None and pins.get(url) != digest:
                raise ValueError("observed green cover must match the capture source pins")
            green_cover = RasterSamples(green_recipe, config["source_cache"])
            if np.any((green_cover.values < 0) | (green_cover.values > 1)):
                raise ValueError("green cover samples must be fractions")
            self.green_cover_receipts = ({"kind": "green cover", "url": url, "sha256": digest},)
        openings = shapely.union_all([
            change.wet.buffer(WOODLAND_WATER_SETBACK_M)
            for change in region.shoreline_changes
            if change.wet.area > 0
        ])
        if self.glaciated_granite_core is not None:
            openings = openings.union(self.glaciated_granite_core)
        self.boreal_woodland = None
        self.boreal_conifers = None
        self.floodplain_forest = FloodplainForest.from_atlas(
            atlas, self.source, sample, self.focal,
        )
        floodplain_reach = self.floodplain_forest.reach_m if self.floodplain_forest else 0
        self.stand_reach = max(250, woodland_crown_reach(self.focal), floodplain_reach) + MIN_STEM_SPACING_M
        self.sparse_tree_profiles = sparse_profiles(self.source)
        if self.sparse_tree_profiles:
            self.stand_reach = max(self.stand_reach, SPARSE_SITE_REACH_M + SPARSE_HALO_M)
        self.upland_heath_area = mapped_upland_heath(atlas, self.source, self.stand_reach)
        if self.upland_heath_area is not None:
            openings = openings.union(self.upland_heath_area)
        coast = coastal_habitat_footprints(
            atlas, self.source, max(self.stand_reach, SCRUB_LANDSCAPE_REACH_M),
        )
        rocky_granite = coast.get(VIC_GRANITE_SHORE)
        self.coastal_granite_exposure = None
        if rocky_granite is not None and rocky_granite.area:
            shapely.prepare(rocky_granite)
            self.coastal_granite_exposure = PolygonExposure(
                rocky_granite, rocky_granite.boundary, COASTAL_GRANITE_FEATHER_M,
            )
        self.scrub_areas = {}
        self.heath_footprint, self.heath_shore = mainland_heath(
            coast.get(WA_CLIFF_HEATH, shapely.Polygon()), self.water_plan,
        )
        self.coastal_woodland = {}
        self.forest_inventory = ForestInventory.from_atlas(
            atlas, self.source, self.stand_reach, utc=self.utc,
        )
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
            inventoried = (
                () if self.forest_inventory is None else self.forest_inventory.observed_woodland
            )
            protected = shapely.union_all([observed_woodland, *inventoried])
            if low_mixture:
                openings = openings.union(opening_footprint(green_cover, self.source).difference(protected))
            openings = openings.union(mapped_woodland_openings(
                atlas, self.source, self.stand_reach, self.stand_sources.features,
                protected=(observed_woodland, *inventoried),
            ))
            dated_openings = dated_woodland_openings(atlas, self.source, self.stand_reach, self.utc)
            if not dated_openings.is_empty:
                openings = openings.union(dated_openings.difference(protected))
            coastal_openings = cliff_shrubland(atlas, self.source, self.stand_reach)
            self.heath_footprint = self.heath_footprint.difference(protected)
            if coast:
                coast = {profile: area.difference(protected) for profile, area in coast.items()}
                self.coastal_woodland = {
                    profile: area for profile, area in coast.items()
                    if profile in VIC_WOODLAND_STATURE
                }
                self.scrub_areas = {
                    profile: area for profile, area in coast.items()
                    if profile in SCRUB_PROFILES or profile in VIC_WOODLAND_STATURE
                }
                coastal_openings = shapely.union_all([
                    coastal_openings, *(coast.get(f"vic-evc-{code}") for code in VIC_OPEN_UNITS),
                ])
            if self.sand is not None and self.sand.sand in BEACH_SAND_SURFACES:
                coastal_openings = shapely.union_all((coastal_openings, self.sand_footprint))
            if not self.heath_footprint.is_empty:
                coastal_openings = shapely.union_all((coastal_openings, self.heath_footprint))
            if coastal_openings is not None and not coastal_openings.is_empty:
                openings = openings.union(coastal_openings.difference(protected))
            independent_cover = standalone_woodland(
                atlas, self.source, self.stand_reach,
            ).difference(openings)
            boreal = atlas_woodland(atlas, self.source, self.stand_reach, boreal=True)
            if not boreal.is_empty:
                typed = shapely.union_all([
                    shapely.make_valid(geom)
                    for layer, geom, tags in self.stand_sources.features
                    if layer == "landcover" and tags.get("class") == "wood"
                    and tags.get("leaf_type") in ("broadleaved", "mixed")
                    and boreal.intersects(geom)
                ])
                self.boreal_woodland = boreal.difference(typed)
                self.boreal_conifers = partial(
                    boreal_conifers, atlas, self.source, self.boreal_woodland,
                )
            if not all(area.is_empty for area in (
                woodland, observed_woodland, independent_cover, boreal,
            )):
                reserves = [body.footprint for body in self.water_plan]
                if self.sand_footprint is not None:
                    reserves.append(self.sand_footprint)
                if self.dry_pan is not None:
                    reserves.append(self.dry_pan.footprint)
                if self.serra_outcrop is not None:
                    reserves.append(self.serra_outcrop)
                self.woodland_prior = unmapped_woodland(
                    woodland, self.stand_sources.features, reserves,
                    observed=observed_woodland, boreal=boreal, standalone=independent_cover,
                    coastal=woodland.intersection(
                        self.mangrove_domain.buffer(MANGROVE_REACH_M)
                    ),
                    floodplain=(
                        self.floodplain_forest.clear_routes(self.stand_sources.features)
                        if self.floodplain_forest else None
                    ),
                )
        else:
            water = PolygonGrid(self.vegetation_water)

            def water_at(latitude, longitude):
                return water.test(self.source.metric(longitude, latitude))

            self.woodland_habitat = WoodlandHabitat(
                self.habitat_elevation, climate_normals(), self.canopy_seed, water_at=water_at,
                substrate=self.natural_substrate, field_source=self.source,
            )
            self.woodland_prior = self.woodland_habitat.footprint(self.source, self.stand_sources.reach)
        self.woodland_openings = None if openings.is_empty else openings
        if self.woodland_openings is not None:
            shapely.prepare(self.woodland_openings)
        self.scrub_fractions = (
            CoverFractions.from_atlas(atlas, self.source, SCRUB_LANDSCAPE_REACH_M)
            if self.scrub_areas or not self.heath_footprint.is_empty else ()
        )
        volcanic_trails = atlas is not None and volcanic_near(atlas, self.source, 250)
        self.clay_badland = ClayBadland.from_scene(
            self.source, config.get("clay_badlands", ()), self.canopy_seed, LOCAL_RADIUS_M,
            transport=self.transport, atlas=atlas,
        )
        self.local = assemble(
            self.source,
            LOCAL_RADIUS_M,
            self.viaducts,
            approaches,
            crossings=crossings,
            water_plan=(*self.water_plan, *region.pending_channel_approaches),
            facade_view=FacadeView(xy, self.focal, anchor.provisional_height),
            blend_mineral_trails=(
                palette.mineral_trails
                or self.evaporite_atlas is not None
                or volcanic_trails
            ),
            blend_open_trails=self.clay_badland is not None or not any(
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
            mineral_roadside=self.mineral_roadside,
            trail_track_observations=config.get("trail_track_observations", ()),
            sand_area=self.sand_area,
            salt_area=self.salt_footprint,
            substrate_breaks=substrate_breaks,
            woodland_prior=self.woodland_prior,
            woodland_openings=self.woodland_openings,
        )
        self.water_plan += self.local.channel_approaches
        self.natural_terrain_relief = config.get("natural_terrain_relief", True)
        self.coastal_granite_relief = None
        self.coastal_stacks = ()
        if self.natural_terrain_relief:
            self.local.geometry.update(
                resample_fitted_ground(
                    self.local, self.source, LOCAL_RADIUS_M, granite=slab, substrate=self.natural_substrate,
                )
            )
        if self.sand_area is not None and self.sand is not None and self.sand.erosion:
            self.refine_sand_scarp(domain)
        relief_anchor = anchor
        if (relief_origin := place.get("terrain_relief_origin_east_north_m")) is not None:
            relief_anchor = locate_camera(
                place | {"offset_east_north_m": relief_origin},
                self.eye_height_m, self.source, self.water_plan, water_index=self.water_index,
            )
        relief_centre = np.asarray(relief_anchor.xy)
        self.slab_lava = None
        if atlas is not None and SLAB_LAVA_FORM in atlas.geology_forms:
            lava = coherent_lava_footprint(atlas, self.source, LOCAL_RADIUS_M, form=SLAB_LAVA_FORM)
            if not lava.is_empty:
                self.slab_lava = SlabLavaExposure(lava, self.source, self.canopy_seed)
        self.refine_peninsula_sandstone(atlas, relief_centre)
        self.coastal_strata = coastal_strata(atlas, self.source, self.transport.dem, self.water_plan)
        self.sandstone_cliffs = None
        self.basalt_parent_height = None
        altitude_m = None
        if self.natural_terrain_relief:
            self.sandstone_cliffs = SandstoneCliffs.from_scene(
                atlas, self.source, self.transport.dem, self.canopy_seed,
                strata=self.coastal_strata,
            )
            self.refine_local_cliffs(domain)
            self.coastal_stacks = coastal_stacks(atlas, self.source, self.water_plan, self.canopy_seed)
            self.fit_local_coastal_stacks(domain)
            support_z = (
                relief_anchor.water[0]
                if relief_anchor.water is not None
                else self.source.height(relief_centre[None])[0]
            )
            altitude_m = max(0.0, relief_anchor.provisional_height - support_z)
            basalt = basalt_bank_relief(
                atlas, self.source, self.local, relief_centre, self.focal, altitude_m,
                self.canopy_seed,
            )
            if basalt:
                parent = planting_surface(self.local, relief_centre, basalt, reach=BANK_REACH_M + 2)
                if parent is not None:
                    self.basalt_parent_height = indexed_surface_elevations(parent)
                self.local.geometry.update(basalt)
            beach = self.beach_relief_area()
            self.refine_dry_terrain(atlas, relief_centre, altitude_m, beach)
            self.refine_beach_terrain(relief_centre, altitude_m, beach)
            self.refine_sedimentary_terrain(relief_centre, altitude_m)
            if self.clay_badland is not None:
                self.local.geometry.update(
                    self.clay_badland.refine(
                        self.source, self.local, LOCAL_RADIUS_M,
                        projection_origin=relief_centre, focal=self.focal, altitude_m=altitude_m,
                    ),
                )
        self.coastal_schist = coastal_schist(
            atlas, self.source, domain, self.water_plan, self.local.support.shore.protection.footprint,
            self.canopy_seed,
        )
        schist_support = None
        if self.coastal_schist is not None and self.natural_terrain_relief:
            self.local.geometry.update(self.coastal_schist.refine(self.local, domain))
            schist_support = self.coastal_schist.exposure.footprint
        granite_support = None
        if self.natural_terrain_relief:
            self.coastal_granite_relief = coastal_granite_relief(
                self.source, self.coastal_granite_exposure,
                (self.sand_area, self.sand_footprint), self.water_plan, self.canopy_seed,
            )
            if self.coastal_granite_relief is not None:
                granite_support = self.coastal_granite_relief.habitat
        has_verge_rock = any(
            trail.verge_rock == VOLCANIC_VERGE for trail in self.rocky_trails
        )
        slab_support = (
            self.slab_lava.footprint
            if self.slab_lava is not None and altitude_m is not None
            else None
        )
        if not has_verge_rock:
            bedrock = shapely.union_all((
                slab_support, schist_support, granite_support,
                slab.footprint if slab is not None else None,
            ))
            self.refine_woodland_floor(
                atlas, relief_centre, altitude_m=altitude_m, exclusion=bedrock,
            )
            if altitude_m is not None:
                self.refine_conifer_terrain(
                    atlas, relief_centre, altitude_m, exclusion=bedrock,
                )
        if slab_support is not None:
            self.refine_slab_lava(relief_centre, altitude_m)
        if self.coastal_granite_relief is not None:
            meshes = {name: self.local[name] for name in COASTAL_GRANITE_SURFACES if name in self.local}
            reserve, exclusion = relief_contacts(
                self.local, np.zeros(2), LOCAL_RADIUS_M, meshes, 0.0,
                exclusion=self.local.support.shore.protection.footprint,
            )
            self.local.geometry.update(self.coastal_granite_relief.refine(
                meshes, domain, exclusion=exclusion, reserve=reserve,
            ))
        if altitude_m is not None:
            self.local.geometry.update(refine_block_lava(
                atlas, self.source, self.local, relief_centre, self.focal, altitude_m,
                self.canopy_seed,
            ))
        self.stone_treads = trail_treads(
            self.local, np.asarray(xy), self.rocky_trails, self.canopy_seed,
        )
        self.viaducts = (
            *self.local.architecture.viaducts,
            *self.local.architecture.bridge_networks,
            *self.local.architecture.road_bridges,
        )
        survey = () if self.coastal_survey is None else (self.coastal_survey.recipe,)
        self.aquatic_profiles = aquatic_profiles(
            (*config.get("water_vegetation", ()), *survey)
        )
        optics_fields = {
            "secchi_depth_m", "beam_extinction_rgb_m_inv", "downwelling_rgb_m_inv",
        }
        survey_optics = tuple(row for row in survey if optics_fields.intersection(row))
        atlas_optics = () if atlas is None else atlas.water_optics
        self.water_optics = optics_profiles(
            (*atlas_optics, *config.get("water_optics", ()), *survey_optics)
        )
        self.rocky_habitats = rocky_habitats(config.get("rocky_beds", ()))
        self.benthic_covers = benthic_covers(config.get("benthic_covers", ()))
        shore = self.local.support.shore
        self.bed_deposits = (
            observed_sandy_beds(shore, self.sand, self.sand_footprint)
            | sandy_beds(self.source, config.get("sandy_beds", ()))
            | mineral_bed_deposits(self.source, config.get("mineral_bed_deposits", ()))
        )
        excluded_beds = set(self.rocky_habitats)
        if self.coastal_survey is not None:
            excluded_beds.add(self.coastal_survey.key)
        self.sediment = (
            SedimentRelief(shore.protection, frozenset(excluded_beds))
            if config.get("natural_bed_relief", altitude_m is not None)
            else None
        )
        self.look = projection.look
        self.mineral_shore = (
            mineral_shore(
                self.local.support.shore,
                atlas.shore_substrates,
                sand=self.sand,
                sand_area=self.sand_area,
            )
            if atlas
            else None
        )
        self.swashes = self.fit_swashes(config)
        wave_recipe = place.get("coastal_wave_state", config.get("coastal_wave_state"))
        self.coastal_wave_state = CoastalWaveState.from_recipe(wave_recipe) if wave_recipe else None
        self.coastal_surf = coastal_surf(
            self.source, shore, domain, self.coastal_wave_state, utc,
            sediment=self.sediment, survey=self.coastal_survey, seed=self.canopy_seed,
        )
        self.water_bed = nearshore_bed(
            shore,
            domain,
            source=self.source,
            optics=self.water_optics,
            lagoons=region.mapped_lagoons,
            sediment=self.sediment,
            seed=self.canopy_seed,
            coastal_survey=self.coastal_survey,
            swashes=self.swashes,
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
        surveys = {self.coastal_survey.key: self.coastal_survey.bottom} if self.coastal_survey else None
        self.coastal_rock_fields = {
            material: field
            for profile, material in (("granite", COASTAL_GRANITE), ("septarian", SEPTARIAN_RIND))
            if (field := observed_coastal_rocks(
                atlas, self.source, self.local, np.asarray(xy), self.water_plan, self.canopy_seed,
                profile=profile, lagoons=region.mapped_lagoons, sediment=self.sediment,
                surveyed=surveys,
            )) is not None
        }
        self.lake_films = lakeshore_periphyton_profiles(config.get("lakeshore_periphyton", ()))
        self.lakeshore_rocks = {
            id(body): coat_lakeshore_rocks(
                field, self.source, body, self.lake_films.get(body.source_id),
                body_optics(body, self.water_optics), self.canopy_seed,
            )
            for body in self.water_plan if body.water_class == "lake"
            if (field := observed_coastal_rocks(
                atlas, self.source, self.local, np.asarray(xy), self.water_plan, self.canopy_seed,
                profile="granite", lagoons=region.mapped_lagoons, sediment=self.sediment,
                surveyed=surveys, lake=body,
            )) is not None
        }
        self.coastal_granite_sites = None
        self.local_coastal_granite = None
        if rocky_granite is not None and not rocky_granite.is_empty:
            coasts = tuple(body for body in self.water_plan if body.water_class == "ocean")
            occupied = shapely.union_all([
                *(body.footprint for body in self.water_plan if body.water_class != "ocean"),
                *(field.footprints for field in self.coastal_rock_fields.values()),
            ])
            self.coastal_granite_sites = mapped_granite_sites(
                self.source, rocky_granite, np.asarray(xy), self.canopy_seed,
                receipts=self.stand_sources.receipts, features=self.stand_sources.features,
                exclusion=occupied, coasts=coasts,
            )
            if self.coastal_granite_sites is not None:
                self.local_coastal_granite = self.coastal_granite_sites.rooted(
                    ((material, *mesh) for material, mesh in self.local.items()),
                    (-LOCAL_RADIUS_M, -LOCAL_RADIUS_M, LOCAL_RADIUS_M, LOCAL_RADIUS_M),
                    self.source, np.asarray(xy), self.focal, self.canopy_seed,
                    surveyed=surveys,
                )
        exclusions = [
            footprint
            for footprint in (
                self.local.support.transport_openings,
                self.bare_shore,
                self.rocks.footprints if self.rocks is not None else None,
                self.talus.field.footprints if self.talus is not None else None,
                self.dry_pan.footprint if self.dry_pan is not None else None,
                self.serra_outcrop,
                self.glaciated_granite_core,
            )
            if footprint is not None
        ]
        if self.local is not None and not self.pedestrian_clearance.is_empty:
            exclusions.append(self.pedestrian_clearance)
        exclusions.extend(field.footprints for field in self.coastal_rock_fields.values())
        exclusions.extend(field.footprints for field in self.lakeshore_rocks.values())
        if self.local_coastal_granite is not None:
            exclusions.append(self.local_coastal_granite.footprints)
        occupied = shapely.union_all(exclusions) if exclusions else None
        self.ledge_slabs = ledge_slabs(
            self.source, self.local, np.asarray(xy), self.canopy_seed,
            exclusion=(
                occupied,
                *(body.footprint for body in self.water_plan),
                *self.local.architecture.building_footprints,
            ),
        )
        if self.ledge_slabs is not None:
            exclusions.append(self.ledge_slabs.footprints)
            occupied = shapely.union_all(exclusions)
        self.granite_corestones = granite_corestones(
            atlas, self.source, self.local, np.asarray(xy), self.canopy_seed,
            exclusion=shapely.union_all((occupied, *(body.footprint for body in self.water_plan))),
        ) if atlas is not None else None
        if self.granite_corestones is not None:
            exclusions.append(self.granite_corestones.footprints)
            occupied = shapely.union_all(exclusions)
        granite = self.mineral_surfaces.get(WEATHERED_GRANITE)
        self.jointed_granite = jointed_granite(
            atlas, granite, self.source, self.local, np.asarray(xy), self.focal, self.canopy_seed,
            exclusion=shapely.union_all((
                occupied, self.salt_footprint, *(body.footprint for body in self.water_plan),
            )),
        ) if granite is not None else None
        if self.jointed_granite is not None:
            exclusions.append(self.jointed_granite.footprints)
            occupied = shapely.union_all(exclusions)
        self.shingle_clasts = None
        if self.shingle is not None:
            shore = self.local.support.shore
            exclusion = shapely.union_all((
                occupied, shore.protection.footprint,
                *(body.footprint for body in shore.bodies
                  if body.footprint.intersects(self.shingle.footprint)),
            ))
            self.shingle_clasts = shingle_cobbles(
                self.shingle, self.source, self.local, np.asarray(xy), self.canopy_seed,
                exclusion,
            )
        if self.shingle_clasts is not None:
            exclusions.append(self.shingle_clasts.footprints)
            occupied = shapely.union_all(exclusions)
        self.moraine = scree_field(
            self.moraine_deposit, self.source, self.local, np.asarray(xy), self.canopy_seed,
            exclusion=occupied, material=MORAINE_CLAST, weathered=True,
        )
        if self.moraine is not None:
            exclusions.append(self.moraine.field.footprints)
            occupied = shapely.union_all(exclusions)
        scree_exclusion = occupied
        if self.moraine_deposit is not None:
            scree_exclusion = shapely.union_all((occupied, self.moraine_deposit.footprint))
        if self.natural_substrate is not None:
            protected = (
                scree_exclusion, self.sand_area, shore.protection.footprint,
                *(body.footprint for body in self.water_plan),
                *self.local.architecture.building_footprints,
            )
            self.scree = inferred_scree_field(
                self.natural_substrate, self.source, self.local,
                np.array([*xy, anchor.provisional_height]), self.focal, self.canopy_seed,
                exclusion=protected,
            )
        else:
            self.scree = scree_field(
                self.scree_deposit, self.source, self.local, np.asarray(xy), self.canopy_seed,
                exclusion=scree_exclusion,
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
            shore=self.local.support.shore,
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
            shore=self.local.support.shore,
        )
        if self.glacial_rocks is not None:
            exclusions.append(self.glacial_rocks.footprints)
            occupied = shapely.union_all(exclusions)
        self.ravine_rocks = ravine_blocks(
            atlas, self.source, self.local, np.asarray(xy), self.canopy_seed,
            water=self.water_plan, exclusion=occupied,
        )
        if self.ravine_rocks is not None:
            exclusions.append(self.ravine_rocks.footprints)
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
            floor_exclusion = occupied
            if schist_support is not None:
                floor_exclusion = shapely.union_all((floor_exclusion, schist_support))
            self.refine_woodland_floor(atlas, relief_centre, exclusion=floor_exclusion)
        self.plant_exclusion = (
            occupied if self.sandy_foreshore is None
            else shapely.union_all((occupied, self.sandy_foreshore))
        )
        self.open_cover = (
            RegionalOpenCover(
                atlas, self.source, utc, exclusion=self.plant_exclusion,
                woodland_openings=self.woodland_openings, green_cover=green_cover,
                low_mixture=low_mixture, water_plan=self.water_plan,
            )
            if atlas is not None
            else None
        )
        ground_centre = np.asarray(xy)
        self.vereda = vereda_banks(self.open_cover, self.water_plan)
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
            self.local.geometry["ground"] = paramo.ground_relief(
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
        self.peatland = Peatland.from_scene(self.open_cover, self.water_plan)
        self.lomas = LomasCover.from_scene(self.open_cover)
        self.strandveld = Strandveld.from_scene(self.open_cover, ground_centre, utc)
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
        self.herbaceous_wetland = (
            HerbaceousWetland.from_scene(
                self.open_cover, self.water_plan, sample,
                surveyed=GLADES_MARSH | CYPRESS_FOREST | CYPRESS_SCRUB,
            )
            if self.open_cover is not None
            and not self.open_cover.has_japanese_open_ground
            and all(habitat is None for habitat in (
                self.blanket_bog, self.peatland, self.vereda, self.marsh,
            ))
            else None
        )
        self.substrate_blends = {}
        self.gravel_blends = {}
        self.rocky_trail_blends = {}
        weather = view_weather(place, config, utc, xy)
        self.weather = weather.preset
        self.weather_state = weather.observed
        wind = place.get("water_wind", config.get("water_wind"))
        observed_wind = (
            (weather.observed.wind_east_m_s, weather.observed.wind_north_m_s)
            if weather.observed is not None else None
        )
        fetch = place.get("water_wave_fetch", config.get("water_wave_fetch"))
        self.water_wave_fetch = None
        self.water_whitecaps = (0.0, 0.0, 0.0)
        if fetch is not None:
            speed, bearing = wind_parameters(self.weather, wind, observed_wind)
            self.water_wave_fetch = fitted_fetch(self.source, self.water_plan, fetch, bearing)
        self.water_waves = water_waves(
            self.detail_frame,
            utc.timestamp(),
            self.canopy_seed,
            self.weather,
            wind,
            observed_wind=observed_wind,
            fetch=self.water_wave_fetch,
        )
        if self.water_wave_fetch is not None:
            self.water_whitecaps = whitecap_parameters(self.water_waves, speed)
        self.aerosol_extinction = weather.aerosol_extinction
        z, self.support = fitted_support(self, anchor, place)
        self.eye = np.array([*xy, z])
        self.root_trails = self.observed_root_trails(
            config.get("exposed_root_observations", ())
        )
        self.trail_roots = self.observed_trail_roots(self.root_trails)
        z = overlay_height(self, xy, z, self.support)
        self.eye[2] = z
        self.regional_terrain_projection = (
            projection.terrain_projection(
                place, self.eye, relief_anchor if relief_origin is not None else None,
            )
            if self.natural_terrain_relief and config.get("regional_terrain_tessellation", True)
            else None
        )
        self.local_terrain_projection = self.regional_terrain_projection
        self.celestial = celestial_bodies(
            place["latitude"], place["longitude"], z + self.source.datum, utc
        )
        self.sun = self.celestial.sun.direction
        self.exterior_entrance_light_level = exterior_entrance_light_level(self.sun[2])
        self.spotlights += architecture_spotlights(
            self.frame,
            self.local.architecture,
            exterior_level=self.exterior_entrance_light_level,
        )
        self.submerged = submerged_view(anchor, self.source, z, self.water_optics)
        self.clouds = weather.clouds
        self.ground_fog = weather.ground_fog
        self.visibility_layers = weather.layers
        self.solar_disk = solar_disk_transport(
            self.sun,
            self.celestial.sun.angular_radius_rad,
            z + self.source.datum,
            self.aerosol_extinction,
        )

    @cached_property
    def aquatic(self):
        return AquaticView(
            source=self.source,
            domain=self.region.domain,
            water_plan=self.water_plan,
            mapped_lagoons=self.region.mapped_lagoons,
            surface=self.local.get("water"),
            shore_exclusion=self.local.support.shore.protection.footprint,
            plant_exclusion=self.plant_exclusion,
            mineral_shore=self.mineral_shore,
            coastal_survey=self.coastal_survey,
            aquatic_profiles=self.aquatic_profiles,
            rocky_habitats=self.rocky_habitats,
            water_optics=self.water_optics,
            eye=self.eye,
            focal=self.focal,
            submerged=self.submerged,
            canopy_seed=self.canopy_seed,
            sediment=self.sediment,
            bed_deposits=self.bed_deposits,
            shingle_beds=shingle_beds(self.local.support.shore, self.shingle),
            benthic_covers=self.benthic_covers,
            swashes=self.swashes,
            land=self.local,
        )

    @cached_property
    def lakeshore_filaments(self):
        if not self.lakeshore_rocks or not any(p.filament_length_m for p in self.lake_films.values()):
            return {}
        lakes = {}
        for body, bed in self.aquatic.water_beds:
            profile = self.lake_films.get(body.source_id)
            if id(body) in self.lakeshore_rocks and profile is not None and profile.filament_length_m:
                lakes.setdefault(id(body), (body, profile.filament_length_m, []))[2].append(bed)
        result = {}
        for identity, (body, length, beds) in lakes.items():
            mesh = lake_rock_filaments(
                self.source, body, self.lakeshore_rocks[identity], beds, self.eye[:2],
                length, self.canopy_seed,
            )
            if mesh is not None:
                result[identity] = mesh
        return result

    def refine_sand_scarp(self, domain):
        if "ground" not in self.local:
            return
        centre = np.array(domain.centroid.coords[0])
        reserve = planting_surface(
            self.local, centre, (*ROUTE_MATERIALS, "water"), reach=250
        )
        self.local.geometry["ground"] = sand_scarp_relief(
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
        self.local.geometry["ground"] = peninsula_sandstone_relief(
            self.local["ground"], atlas, self.source, self.transport.dem, centre,
            self.canopy_seed, reserve=reserve,
        )

    def beach_relief_area(self, reach_m=24):
        if self.sand_area is None or (self.sand and self.sand.erosion):
            return None
        shore = self.local.support.shore
        coastal = shapely.union_all(
            [
                contact
                for body, contact in zip(shore.bodies, shore.contacts, strict=True)
                if body.water_class == "ocean"
            ]
        )
        return self.sand_area.intersection(coastal.buffer(reach_m, quad_segs=2))

    def refine_local_cliffs(self, domain):
        cliffs = self.sandstone_cliffs
        if cliffs is None or not cliffs.habitat.intersects(domain):
            return
        reserve, exclusion = relief_contacts(
            self.local, np.zeros(2), LOCAL_RADIUS_M, cliffs.materials, cliffs.maximum_rise,
            exclusion=self.local.support.shore.protection.footprint,
        )
        ground = {name: self.local[name] for name in cliffs.materials if name in self.local}
        self.local.geometry.update(cliffs.refine(
            ground, domain, reserve=reserve, exclusion=exclusion, shore=self.local.support.shore,
        ))

    def fit_local_coastal_stacks(self, domain):
        for stack in self.coastal_stacks:
            products = [(name, *mesh) for name, mesh in self.local.items()]
            parts = stack.replace(products, domain)
            if parts is products:
                continue
            for name, vertices, faces in parts[:-1]:
                self.local.geometry[name] = vertices, faces
            name, vertices, faces = parts[-1]
            if name in self.local:
                old, indices = self.local[name]
                vertices = np.vstack((old, vertices))
                faces = np.vstack((indices, faces + len(old)))
            self.local.geometry[name] = vertices, faces

    def refine_beach_terrain(self, centre, altitude_m, habitat):
        reach = BEACH_RELIEF.reach_m
        if habitat is None or not habitat.intersects(
            shapely.box(*(centre - reach), *(centre + reach))
        ):
            return
        materials = ("ground", "sand")
        reserve, exclusion = relief_contacts(
            self.local, centre, reach, materials, BEACH_RELIEF.broad_m + BEACH_RELIEF.narrow_m,
            exclusion=self.local.support.shore.protection.footprint,
        )
        substrates = {name: self.local[name] for name in materials if name in self.local}
        self.local.geometry.update(natural_surface_reliefs(
            substrates, self.source, centre, self.focal, altitude_m,
            self.canopy_seed, BEACH_RELIEF,
            reserve=reserve, exclusion=exclusion, habitat=habitat,
        ))

    def refine_sedimentary_terrain(self, centre, altitude_m):
        cover = self.sedimentary_cover
        if cover is None or cover.incision is None:
            return
        materials = ("ground", "bare rock", "scree", "scrub", "grass", "meadow")
        substrates = {name: self.local[name] for name in materials if name in self.local}
        if not substrates:
            return
        reserve, exclusion = relief_contacts(
            self.local, np.zeros(2), LOCAL_RADIUS_M, substrates, 0.0,
            exclusion=self.local.support.shore.protection.footprint,
        )
        origin = np.asarray(cover.transform[:2])
        extent = 1 / np.asarray(cover.transform[2:])
        habitat = shapely.box(*origin, *(origin + extent))
        recipe = SEDIMENTARY_RELIEF
        regional = cover.regional_incision
        if regional is not None:
            radius = LOCAL_RADIUS_M
            if regional.intersects((-radius, -radius, radius, radius)):
                recipe = replace(recipe, contact_fade_m=regional.contact_fade_m, coarse_levels=2)
            else:
                regional = None

        def incision(_source, xy, _grade, _recipe, _seed):
            depth = cover.incision.sample(xy)
            if regional is not None:
                depth += regional.local_displacement(xy, LOCAL_RADIUS_M)
            return depth

        self.local.geometry.update(natural_surface_reliefs(
            substrates, self.source, centre, self.focal, altitude_m,
            self.canopy_seed, recipe, reserve=reserve, exclusion=exclusion,
            habitat=habitat, field=incision,
        ))

    def refine_dry_terrain(self, atlas, centre, altitude_m, beach):
        support_centre = np.zeros(2)
        if atlas is None or (prior := dry_relief_prior(
            atlas, self.source, support_centre, reach_m=LOCAL_RADIUS_M,
        )) is None:
            return
        materials = ("ground", "sand", "scrub", "grass", "meadow")
        ground = planting_surface(self.local, support_centre, materials, reach=LOCAL_RADIUS_M)
        if ground is None:
            return
        exclusions = [self.local.support.shore.protection.footprint]
        if self.clay_badland is not None:
            exclusions.append(self.clay_badland.habitat)
        if self.sandstone_cliffs is not None:
            exclusions.append(self.sandstone_cliffs.habitat)
        if beach is not None:
            # A surveyed wet apron can extend beyond the beach relief band.
            wet_span = self.sand.wet_span_m if self.sand is not None else None
            exclusions.append(self.beach_relief_area(wet_span[1]) if wet_span else beach)
        if self.dry_pan is not None:
            exclusions.append(self.dry_pan.footprint)
        if self.salt_footprint is not None:
            exclusions.append(self.salt_footprint)
        if self.sand and self.sand.erosion:
            exclusions.append(self.sand_area)
        if self.serra_outcrop is not None:
            exclusions.append(self.serra_outcrop)
        reserve, exclusion = relief_contacts(
            self.local, support_centre, LOCAL_RADIUS_M, materials,
            DRY_RELIEF.broad_m + DRY_RELIEF.narrow_m,
            exclusion=shapely.union_all(exclusions), ground=ground,
        )
        substrates = {name: self.local[name] for name in materials if name in self.local}
        self.local.geometry.update(natural_surface_reliefs(
            substrates, self.source, centre, self.focal, altitude_m,
            self.canopy_seed, DRY_RELIEF, reserve=reserve, exclusion=exclusion,
            prior=prior, field=dry_relief_field, reference_ground=ground,
        ))

    def refine_woodland_floor(self, atlas, centre, *, exclusion=None, altitude_m=None):
        if (
            atlas is None
            or self.birch_atlas is not None
            or self.mangrove_atlas is not None
            or "forest floor" not in self.local
        ):
            return
        support_centre = np.zeros(2) if altitude_m is not None else centre
        reach = FOREST_RELIEF.reach_m if altitude_m is not None else RELIEF_REACH_M
        prior_reach = LOCAL_RADIUS_M if altitude_m is not None else reach
        prior = woodland_relief_prior(atlas, self.source, support_centre, reach_m=prior_reach)
        if prior is None:
            return
        maximum_rise = MAX_ORGANIC_RISE_M
        trail_edges = self.local.support.trail_litter_edges if self.natural_terrain_relief else None
        if trail_edges is not None and not trail_edges.is_empty:
            maximum_rise += MAX_TRAIL_SHOULDER_RISE_M
        coarse_contacts = None
        if altitude_m is not None:
            maximum_rise += FOREST_RELIEF.broad_m + FOREST_RELIEF.narrow_m
            coarse_contacts = relief_contacts(
                self.local, support_centre, LOCAL_RADIUS_M, ("forest floor",), maximum_rise,
                exclusion=exclusion,
            )
        reserve, exclusion = relief_contacts(
            self.local, centre, reach, ("forest floor",), maximum_rise, exclusion=exclusion,
        )
        self.local.geometry["forest floor"] = woodland_floor_relief(
            self.local["forest floor"],
            self.source,
            centre,
            self.canopy_seed,
            reserve=reserve,
            prior=prior,
            exclusion=exclusion,
            focal=self.focal if altitude_m is not None else None,
            altitude_m=altitude_m if altitude_m is not None else 0.0,
            coarse_contacts=coarse_contacts,
            trail_edges=trail_edges,
        )

    def refine_conifer_terrain(self, atlas, centre, altitude_m, *, exclusion=None):
        if atlas is None or self.birch_atlas is not None or self.mangrove_atlas is not None:
            return
        support_centre = np.zeros(2)
        reach = FOREST_RELIEF.reach_m
        prior = woodland_relief_prior(
            atlas, self.source, support_centre, reach_m=LOCAL_RADIUS_M, conifers=True,
        )
        if prior is None:
            return
        materials = ("ground", "forest floor")
        ground = planting_surface(self.local, centre, materials, reach=reach + 2)
        if ground is None:
            return
        exclusion = shapely.union_all([
            self.local.support.shore.protection.footprint, self.sand_area,
            self.dry_pan.footprint if self.dry_pan is not None else None, self.serra_outcrop,
            exclusion,
        ])
        maximum_rise = FOREST_RELIEF.broad_m + FOREST_RELIEF.narrow_m + MAX_ORGANIC_RISE_M
        coarse_contacts = relief_contacts(
            self.local, support_centre, LOCAL_RADIUS_M, materials, maximum_rise,
            exclusion=exclusion,
        )
        reserve, exclusion = relief_contacts(
            self.local, centre, reach, materials, maximum_rise, exclusion=exclusion, ground=ground,
        )
        substrates = {name: self.local[name] for name in materials if name in self.local}
        self.local.geometry.update(conifer_floor_relief(
            substrates, self.source, centre, self.focal, altitude_m, self.canopy_seed,
            reserve=reserve, prior=prior, exclusion=exclusion, ground=ground,
            coarse_contacts=coarse_contacts,
        ))

    def refine_slab_lava(self, centre, altitude_m):
        recipe = SLAB_LAVA_RELIEF
        materials = tuple(SLAB_LAVA_SURFACES)
        exclusion = self.local.support.shore.protection.footprint
        reserve, exclusion = relief_contacts(
            self.local, np.zeros(2), LOCAL_RADIUS_M, materials, recipe.broad_m,
            exclusion=exclusion,
        )
        substrates = {name: self.local[name] for name in materials if name in self.local}
        self.local.geometry.update(natural_surface_reliefs(
            substrates, self.source, centre, self.focal, altitude_m,
            self.canopy_seed, recipe, reserve=reserve, exclusion=exclusion,
            habitat=self.slab_lava.footprint, field=slab_lava_field,
        ))

    @property
    def fords(self):
        return self.local.architecture.fords

    @cached_property
    def _rendered_surface_data(self):
        crown_sites = []
        draws = deque(self.surface_draws(crown_sites=crown_sites))
        return draws, crown_sites

    @cached_property
    def rendered_crown_sites(self):
        return self._rendered_surface_data[1]

    def take_surface_draws(self, *, deferred_floor=None, deferred_tracks=None):
        """Finish generation now and release each mesh as the renderer consumes it."""
        if (deferred_floor is not None or deferred_tracks is not None) and "_rendered_surface_data" not in vars(self):
            crown_sites = []
            draws = deque(self.surface_draws(
                crown_sites=crown_sites, deferred_floor=deferred_floor, deferred_tracks=deferred_tracks,
            ))
            self.rendered_crown_sites = crown_sites
        else:
            draws, self.rendered_crown_sites = self._rendered_surface_data
            del self._rendered_surface_data
        return (draws.popleft() for _ in range(len(draws)))

    @cached_property
    def wheel_polish(self):
        if self.local is None or not self.local.support.traffic_courses:
            return None
        return WheelPolish(
            self.local.support.traffic_courses,
            self.local.ground_pavement("road"),
            self.eye,
        )

    def surface_draws(self, *, crown_sites, deferred_floor=None, deferred_tracks=None):
        cache = getattr(getattr(self, "source", None), "partition_cache", None)
        floodplain_floor = self.floodplain_forest is not None and self.herbaceous_wetland is not None
        ground = self.soil_surfaces.get("ground", "ground")
        road_edge = (
            self.local.support.open_shoulder_edges if self.local is not None else None
        )
        procedural_open = getattr(self, "specialized_landscape", None) is None
        draws = []
        projection = getattr(self, "local_terrain_projection", None)
        projected_materials = set()
        if projection is not None:
            projected_materials.update((
                "forest floor", self.soil_surfaces.get("forest floor", "forest floor"),
                FOREST_ROADSIDE, BOREAL_MOSS_FLOOR, NEEDLE_FLOOR, *SCHIST_BLENDS,
            ))
        projected_draws = set()
        surfaces = self.surfaces(crown_sites=crown_sites)
        if (tracks := getattr(self, "procedural_native_tracks", None)) is not None:
            surfaces = self.procedural_road_draws(surfaces, tracks, deferred_tracks=deferred_tracks)
        for name, verts, faces in surfaces:
            if name in BEACH_SAND_SURFACES and len(faces):
                verts, faces = index_triangles(np.asarray(verts, dtype="f4"), faces)
                if faces.shape[1] == 3:
                    valid = np.all(np.diff(np.sort(faces, axis=1), axis=1) > 0, axis=1)
                    faces = faces[valid]
            if procedural_open and name in OPEN_GROUND_SOIL_SUPPORTS:
                name = ground
            blend = self.ground_blend(name, verts)
            if (
                self.local is not None
                and name in ("road", PAVEMENT_MARGIN, OCHRE_PAVEMENT_MARGIN)
                and self.wheel_polish
            ):
                polish = self.wheel_polish.sample(np.asarray(verts))
                if polish.any():
                    margin = np.zeros_like(polish) if blend is None else blend
                    blend = np.column_stack((margin, polish))
            if name == "sidewalk" and self.local is not None:
                blend = self.local.concrete_fields(verts, blend)
            if (
                self.clay_badland is not None and name == "ground"
                and verts is self.local.get(name, (None,))[0]
            ):
                name = WEATHERED_CLAY_ROCK
            project_draw = name in projected_materials
            if name == "regional soil" or (floodplain_floor and name in FLOODPLAIN_FLOORS):
                name = ground
            elif floodplain_floor and name == "regional wood":
                name = "forest floor"
            normals = (
                vertex_normals(verts, faces)
                if name in (
                    SHEETED_GRANITE, WEATHERED_GRANITE, CRUST_SURFACES[WEATHERED_GRANITE],
                    DAMP_STONE_SURFACES[WEATHERED_GRANITE],
                )
                else None
            )
            draw = SurfaceDraw(name, verts, faces, blend, normals=normals)
            if (
                name in PAVED_WALK_MATERIALS
                and blend is not None
                and self.local is not None
                and self.local.support.walk_terrain_edges is not None
                and faces is self.local[name][1]
                and (sections := self.local.support.ground_pavement_faces.get(name))
            ):
                draws.extend(
                    _walk_margin(self).subdivide(draw, sections, cache=cache)
                )
            elif name == "ground" and blend is None and road_edge is not None:
                draws.extend(
                    draw._replace(vertices=points, faces=triangles)
                    for points, triangles in subdivide_open_shoulder(
                        verts, faces, road_edge, cache=cache
                    )
                )
            else:
                draws.append(draw)
            if project_draw:
                projected_draws.add((name, id(verts)))
        if getattr(self, "natural_terrain_relief", True):
            materials = {
                *(self.soil_surfaces.get(name, name) for name in FITTED_GROUND_SURFACES),
                *FITTED_GROUND_SURFACES,
                *BEACH_SAND_SURFACES,
                *SANDSTONE_OUTCROP_SURFACES,
                *MINERAL_BASES,
                *COASTAL_GRANITE_BASES,
                *MORAINE_BLENDS,
                *SHINGLE_BLENDS,
                *SCHIST_BLENDS,
                *MANGROVE_FLOOR_BLENDS,
                "regional wood", "distant terrain", OCHRE_ROADSIDE,
            }
            materials.update(name for name, base in VOLCANIC_BASES.items() if base in materials)
            if getattr(self, "sandstone_cliffs", None) is not None:
                materials.update(WADI_SANDSTONE_SURFACES.values())
            coastal = {
                material for unit in getattr(self, "coastal_strata", ())
                for material in SANDSTONE_RECIPES[unit][1].values()
            }
            coastal.update(stack.material for stack in getattr(self, "coastal_stacks", ()))
            finished = []
            for draw in shade_continuous_ground(
                draws, materials | coastal,
                steep_rock=coastal | {"bare rock", COASTAL_GRANITE_SURFACES["bare rock"]},
            ):
                if projection is not None and (draw.material, id(draw.vertices)) in projected_draws:
                    draw = subdivide_ground_draw(draw, projection)
                finished.append(draw)
            fitted = materials | coastal | set(ROUTE_MATERIALS) | PARCEL_SURFACES.keys()
            fitted.update(name for name, base in STONE_BLEND_BASES.items() if base in fitted)
            fitted.discard("distant terrain")
            draws = join_ground_window(finished, fitted, LOCAL_RADIUS_M)
        substrate = getattr(self, "natural_substrate", None)
        shared_floor = (
            substrate is not None
            and procedural_open
            and getattr(self, "woodland_habitat", None) is not None
        )
        if procedural_open and crown_sites is not None:
            draws = list(draws)
            self.regional_grass = regional_grass_support(
                draws, self.eye, LOCAL_RADIUS_M, ground, self.vegetation_detail_path,
            )
        surfaces = rain_surfaces(draws, self.local, self.weather_state)
        if shared_floor:
            yield from self.shared_floor_draws(surfaces, substrate, deferred_floor=deferred_floor)
        elif substrate is not None or road_edge is not None:
            for draw in surfaces:
                yield self.inferred_substrate_draw(draw, substrate)
        else:
            yield from surfaces

    def shared_floor_draws(self, surfaces, substrate, *, deferred_floor=None):
        """Sample small ground patches together while keeping the original draw order."""
        draws = list(surfaces)
        patches = {}
        for i, draw in enumerate(draws):
            if draw.material not in SUBSTRATE_SURFACES or draw.blend is not None:
                continue
            # The steep side of a shading split can retain an entire tile for
            # a handful of faces. It has no smooth normals to remap.
            if draw.normals is None and len(draw.vertices) > 4 * draw.faces.size:
                vertices, faces = compact_mesh(draw.vertices, draw.faces)
                draws[i] = draw = draw._replace(vertices=vertices, faces=faces)
            xy = draw.vertices[:, :2]
            if deferred_floor is not None and len(draw.faces):
                deferred_floor[i] = draw.material, xy
            else:
                patches[i] = xy
        sampled = small_surface_weights(self.source, patches, substrate, self.open_ground_habitat) if patches else {}
        for i, draw in enumerate(draws):
            if deferred_floor is not None and i in deferred_floor:
                # The shared floor always uses the same three-channel material.
                # Its blend affects colour only, so a depth pass can precede sampling.
                yield draw._replace(material=SUBSTRATE_SURFACES["ground"])
            else:
                yield self.inferred_substrate_draw(draw, substrate, shared_floor=True, weights=sampled.get(i))

    def visible_floor_weights(self, visible):
        """Batch small patches after all colour views have selected their receivers."""
        patches = {i: xy for i, (_, xy) in visible.items()}
        substrate = self.natural_substrate
        sampled = small_surface_weights(self.source, patches, substrate, self.open_ground_habitat)
        for i, (material, xy) in visible.items():
            yield i, self._substrate_weights(material, xy, substrate, True, sampled.get(i))

    def inferred_substrate_draw(self, draw, substrate, *, shared_floor=False, weights=None):
        if draw.material not in SUBSTRATE_SURFACES or draw.blend is not None:
            return draw
        xy = np.asarray(draw.vertices)[:, :2]
        weights = self._substrate_weights(draw.material, xy, substrate, shared_floor, weights)
        if weights is not None and (shared_floor or weights.any()):
            parent = "ground" if shared_floor else draw.material
            return draw._replace(material=SUBSTRATE_SURFACES[parent], blend=weights)
        return draw

    def _substrate_weights(self, material, xy, substrate, shared_floor, weights):
        shoulder = None
        edges = (
            self.local.support.open_shoulder_edges
            if material == "ground" and self.local is not None
            else None
        )
        if edges is not None:
            lo, hi = np.asarray(edges.bounds).reshape(2, 2)
            local = np.flatnonzero(
                ((xy >= lo - SHOULDER_WIDTH_M) & (xy <= hi + SHOULDER_WIDTH_M)).all(axis=1)
            )
            near, distance, anchors = self.open_shoulder_distance(
                xy[local], SHOULDER_WIDTH_M, project=True
            )
            if len(near):
                nearby = local[near]
                shoulder = shoulder_weights(distance, self.roadside_exposure(anchors))
        if substrate is None and shoulder is None:
            return None
        if weights is None:
            weights = surface_weights(
                self.source, xy, substrate, self.open_ground_habitat if shared_floor else None,
            )
        if shoulder is not None:
            weights[nearby, :2] *= 1 - shoulder[:, None]
            weights[nearby, 1] += shoulder
        return weights

    def understory_draws(self):
        for name, verts, faces in self.grass_and_understory(self.canopy_seed):
            yield SurfaceDraw(name, verts, faces, None, PAVEMENT_DRY)

    def understory_batches(self):
        """Yield plant meshes with XYZ anchors, yaw in radians and uniform scale."""
        def placements(mesh, anchors, yaw, scale):
            return *mesh, np.column_stack((anchors, yaw, scale))

        identity = np.array([[0., 0., 0., 0., 1.]])
        for batch in self.grass_and_understory(self.canopy_seed, scatter=placements):
            if len(batch) == 3:
                yield *batch, identity
            else:
                yield batch

    def walkable_overlays(self, name):
        if name != "unpaved path":
            return ()
        return (
            *self.trail_roots,
            *((self.stone_treads.mesh,) if self.stone_treads is not None else ()),
        )

    def surfaces(self, *, crown_sites=None):
        scrub = self.coastal_scrub if crown_sites is not None else None
        heath = self.heath_sites + self.upland_heath_sites if crown_sites is not None else ()
        if heath:
            ground = [(name, *mesh) for name, mesh in self.local.items()]
            bounds = (-LOCAL_RADIUS_M, -LOCAL_RADIUS_M, LOCAL_RADIUS_M, LOCAL_RADIUS_M)
            for species, sites in heath:
                crown_sites.extend(sites.rooted(
                    ground, bounds, self.eye[:2], batch=species, burial=0.016, max_grade=0.82,
                ))
        if scrub is not None:
            ground = ((name, *mesh) for name, mesh in self.local.items())
            crown_sites.extend(scrub.rooted(
                ground, (-LOCAL_RADIUS_M, -LOCAL_RADIUS_M, LOCAL_RADIUS_M, LOCAL_RADIUS_M),
                self.eye[:2],
            ))
        gravel = self.mineral_roads.get(PALE_GRAVEL)
        window_water = []
        markings = self.local.architecture.ground_road_markings
        if markings and self.wheel_polish:
            markings = self.wheel_polish.worn_markings(
                markings,
                lambda xy: patch_density(
                    self.source, xy, self.canopy_seed ^ 0xD137, scale=0.01
                ),
                focal=self.focal,
            )
        for name, verts, faces in self.local.material_surfaces(markings=markings):
            if name == "water":
                window_water.append((name, verts, faces))
                continue
            if (
                name in ("road", "pavement paint")
                and len(faces)
                and not self.mineral_roads
                and self.wheel_polish
            ):
                verts, faces = refine_near_surface(
                    np.asarray(verts), np.asarray(faces), self.eye
                )
            draws = self.local_material(name, verts, faces)
            if name == "unpaved path" and self.rocky_trails:
                draws = self.rocky_trail_surfaces(draws)
            if name == "unpaved path" and self.clay_badland is not None:
                shoulder = (self.local.support.trail_shoulders or {}).get(OPEN_SOIL_FOOTPATH)
                if shoulder is not None and OPEN_SOIL_FOOTPATH in self.trail_blends:
                    draws = self.clay_badland.trail_draws(draws, verts, shoulder.native)
            if gravel is not None and name in ("ground", "unpaved road"):
                tyres = self.gravel_tyres if name == "unpaved road" else None
                draws = self.gravel_road_surfaces(draws, gravel, tyres)
            for batch in self.substrate_surfaces(draws, local=True):
                for surface in self.mediterranean_surfaces(*batch, local=True):
                    for roadside in self.roadside_surfaces(*surface):
                        ground = self.boreal_floor_surface(*roadside)
                        yield from self.colonized_stone(*self.coastal_floor_surface(*ground))
        for root in self.trail_roots:
            yield nitida.ROOT, *root
        if self.stone_treads is not None:
            yield QUARTZ_TREAD, *self.stone_treads.mesh
        if (mats := self.forest_floor_moss) is not None:
            yield MOSS_MAT, mats.vertices, mats.faces
        if self.bank_moss:
            yield BANK_MOSS, *self.bank_moss[BANK_MOSS]
        if self.submerged is not None:
            for _, (vertices, faces) in self.aquatic.water_beds:
                yield self.aquatic.bed_material(vertices)[0], vertices, faces
            for group in self.aquatic.bed_rock_geometry.values():
                for field in group:
                    yield ROCK_BED_MATERIAL, field.vertices, field.faces
            for mesh in self.lakeshore_filaments.values():
                yield ALGAL_FILAMENTS, *mesh
        for above, below in self.aquatic.waterline_geometry.values():
            yield from above
            if self.submerged is not None:
                yield from below
        if self.rocks is not None:
            yield from self.colonized_stone(ROCK_MATERIAL, *self.rocks.mesh, detached=True)
        if self.granite_corestones is not None:
            yield from self.colonized_stone(
                WEATHERED_GRANITE, *self.granite_corestones.mesh, detached=True,
            )
        if self.jointed_granite is not None:
            yield from self.colonized_stone(
                WEATHERED_GRANITE, *self.jointed_granite.mesh, detached=True, allow_moss=False,
                deposit=self.jointed_granite.blend,
            )
        if self.talus is not None:
            yield from self.colonized_stone(self.talus.material, *self.talus.field.mesh, detached=True)
        if self.ledge_slabs is not None:
            yield from self.colonized_stone(
                "bare rock", *self.ledge_slabs.mesh, detached=True,
            )
        if self.scree is not None:
            yield self.scree.material, *self.scree.field.mesh
        if self.moraine is not None:
            yield self.moraine.material, *self.moraine.field.mesh
        if self.shingle_clasts is not None:
            yield SHINGLE_CLAST, *self.shingle_clasts.mesh
        if self.lava_blocks is not None:
            yield self.lava_blocks.material, *self.lava_blocks.field.mesh
        if self.basalt_blocks is not None:
            yield self.basalt_blocks.material, *self.basalt_blocks.field.mesh
        if self.glacial_rocks is not None:
            yield from self.colonized_stone(GLACIAL_BLOCK, *self.glacial_rocks.mesh, detached=True)
        if self.ravine_rocks is not None:
            yield from self.colonized_stone(RAVINE_GRANITE, *self.ravine_rocks.mesh, detached=True)
        for material, field in self.coastal_rock_fields.items():
            yield material, *field.mesh
        for field in self.lakeshore_rocks.values():
            if field.blend is not None:
                self.substrate_blends[id(field.mesh[0])] = field.blend
            yield lakeshore_rock_material(field), *field.mesh
        if self.local_coastal_granite is not None:
            yield SHEETED_GRANITE, *self.local_coastal_granite.mesh
        if self.verge_stones is not None:
            yield VERGE_STONE, *self.verge_stones.mesh
        yield from control_surfaces(self.source, self.water_plan)
        window_edge = shapely.box(
            -LOCAL_RADIUS_M, -LOCAL_RADIUS_M, LOCAL_RADIUS_M, LOCAL_RADIUS_M,
        ).boundary
        roadside_edges = {} if self.mineral_roadside else None
        regions = list(regional_meshes(
            self.source,
            self.transport,
            self.focal,
            LOCAL_RADIUS_M,
            self.water_plan,
            water_index=self.water_index,
            crown_sites=crown_sites,
            sparse_stands=self.sparse_stands if crown_sites is not None else (),
            sparse_view_path=self.vegetation_detail_path,
            redcedar=self.redcedar,
            borneo=self.borneo_forest,
            guinean=self.guinean_forest,
            floodplain_forest=self.floodplain_forest,
            coihue=self.coihue_forest,
            polylepis=self.polylepis,
            seed=self.canopy_seed,
            local_shore=self.local.support.shore,
            local_terrain=self.local.support.terrain_lattice,
            local_banks=self.local.support.bank_boundary,
            stands=self.stands if crown_sites is not None else None,
            woodland=self.woodland_cover,
            woodland_openings=self.woodland_openings,
            boreal=self.boreal_conifers,
            inventory=self.forest_inventory,
            eye_xy=self.eye[:2],
            crown_view=self.crown_view,
            sandstone_cliffs=self.sandstone_cliffs,
            coastal_granite=self.coastal_granite_relief,
            coastal_stacks=self.coastal_stacks,
            natural_terrain_relief=self.natural_terrain_relief,
            natural_substrate=self.natural_substrate,
            terrain_projection=self.regional_terrain_projection,
            roadside_edges=roadside_edges,
            salt_area=self.salt_footprint,
            sand_area=self.sand_footprint if self.sand_footprint is not None else self.sand_area,
            procedural_open=self.specialized_landscape is None,
            regional_incision=(
                self.sedimentary_cover.regional_incision
                if self.natural_terrain_relief and self.sedimentary_cover is not None else None
            ),
        ))
        covered = shapely.union_all([tile for _, tile in regions])
        terrain, ocean, extension = ocean_horizon(
            self.source, self.far, self.faces, self.region.far_elevations,
            self.water_plan, covered,
        )
        regions, distant = join_horizon_ground(
            regions, covered, beyond_region(self.far, terrain, covered),
        )
        for products, tile in regions:
            if scrub is not None and not tile.is_empty:
                crown_sites.extend(scrub.rooted(products, tile.bounds, self.eye[:2]))
            if heath and not tile.is_empty:
                for species, sites in heath:
                    crown_sites.extend(sites.rooted(
                        products, tile.bounds, self.eye[:2], batch=species, burial=0.016, max_grade=0.82,
                    ))
            if self.coastal_granite_sites is not None and not tile.is_empty:
                granite = self.coastal_granite_sites.rooted(
                    products, tile.bounds, self.source, self.eye[:2], self.focal, self.canopy_seed,
                    local_radius=LOCAL_RADIUS_M,
                    surveyed=(
                        {self.coastal_survey.key: self.coastal_survey.bottom}
                        if self.coastal_survey else None
                    ),
                )
                if granite is not None:
                    yield SHEETED_GRANITE, *granite.mesh
            pavement_distance = shoulder_distance = None
            if roadside_edges is not None and (edges := roadside_edges.get(tile.bounds)) is not None:
                pavement, shoulder = edges
                pavement_distance = indexed_boundary_distance(pavement)
                if not shoulder.is_empty:
                    shoulder_distance = indexed_boundary_distance(shoulder)
            joins_window = bool(window_water) and tile.intersects(window_edge)
            for name, verts, faces in products:
                if name == "regional water" and joins_window:
                    window_water.append((name, verts, faces))
                    continue
                if name == SALT_ROAD_SURFACE:
                    verts, faces = index_triangles(verts, faces)
                    salt = self.mineral_surfaces[SALT_CRUST].sample(verts[:, :2])
                    wear = np.full(len(verts), REGIONAL_TREAD_FRACTION, dtype="f4")
                    self.substrate_blends[id(verts)] = np.column_stack((salt, wear))
                if name == "sand" and self.sand and self.sand_footprint is None:
                    name = self.sand.sand
                batches = regional_sand(
                    name,
                    verts,
                    faces,
                    self.sand_footprint,
                    self.sand.sand if self.sand else None,
                    self.sand_inner,
                    vegetation=self.sand_vegetation,
                    observed_surfaces=self.observed_sand_surfaces,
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
                            distance = pavement_distance if surface[0] == "road" else shoulder_distance
                            for draw in self.mineral_roadside_surfaces(*surface, distance):
                                yield from self.colonized_stone(*draw)
        yield from batch_regional_water(join_water_window(window_water, self.water_plan, LOCAL_RADIUS_M))
        yield "distant terrain", *distant
        if ocean is not None:
            yield "regional water", *beyond_region(*ocean, covered)
        if extension is not None:
            yield "regional water", *extension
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

    @cached_property
    def granite_apron(self):
        field = getattr(self, "jointed_granite", None)
        if field is None:
            return None
        return granite_grus_apron(field.footprints, self.source, self.eye[:2], self.canopy_seed)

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
            if local and self.slab_lava is not None and (mixed := SLAB_LAVA_SURFACES.get(name)):
                for surface, points, triangles in self.blended_substrate(
                    name, vertices, faces, {mixed: self.slab_lava}
                ):
                    if name == "forest floor" and surface == mixed:
                        weights = self.substrate_blends[id(points)]
                        moss = self.slab_moss_weights(points, triangles)
                        self.substrate_blends[id(points)] = np.column_stack((weights, moss))
                    yield surface, points, triangles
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
            if (mixed := MORAINE_SURFACES.get(name)) is not None:
                candidates = {mixed: self.moraine_deposit, **candidates}
            if self.shingle is not None and (mixed := SHINGLE_SURFACES.get(name)) is not None:
                candidates = {mixed: self.shingle, **candidates}
            if self.coastal_schist is not None and (mixed := SCHIST_SURFACES.get(name)) is not None:
                candidates = {mixed: self.coastal_schist, **candidates}
            if self.coastal_granite_exposure is not None and (
                mixed := COASTAL_GRANITE_SURFACES.get(name)
            ) is not None:
                candidates = {mixed: self.coastal_granite_exposure, **candidates}
            candidates.update({
                mixed: exposure
                for material, exposure in self.mineral_surfaces.items()
                if (mixed := MINERAL_SURFACES.get((name, material))) is not None
            })
            candidates = {
                mixed: exposure
                for mixed, exposure in candidates.items()
                if exposure is not None
            }
            if not candidates:
                yield from self.volcanic_surfaces(name, vertices, faces)
                continue
            yield from self.blended_substrate(
                name, vertices, faces, candidates,
                salt_wear=self.observed_salt_wear if local else None,
                grus_apron=self.granite_apron if local and GRUS_BLENDS.intersection(candidates) else None,
            )

    def jointed_basalt_surface(self, name, vertices, faces):
        atlas = self.open_cover.atlas if self.open_cover is not None else None
        if (
            not len(faces)
            or atlas is None
            or BASALT_BANK_FORM not in atlas.geology_forms
            or not self.local.support.shore.contacts
        ):
            return None, faces
        points, triangles = np.asarray(vertices), np.asarray(faces)
        index, _ = self.local.support.shore.coast_segments
        weights = basalt_bank_weights(
            atlas, self.source, points, triangles, index, parent_height=self.basalt_parent_height,
        )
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

    def blended_substrate(self, name, vertices, faces, candidates, *, salt_wear=None, grus_apron=None):
        if len(faces):
            points = np.asarray(vertices)
            triangles = np.asarray(faces)
            weights = {
                mixed: exposure.sample(points[:, :2])
                for mixed, exposure in candidates.items()
            }
            if grus_apron is not None:
                for mixed in GRUS_BLENDS.intersection(weights):
                    weight = weights[mixed]
                    exposed = weight > 0
                    weight[exposed] += grus_apron(points[exposed, :2]) * (1 - weight[exposed])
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
                drawn = indices.reshape(rock.shape)
                blend = weight[used]
                if mixed in SCHIST_BLENDS:
                    moss = self.stone_moss_on("bare rock", visible, drawn, detached=False)
                    blend = np.column_stack((blend, moss))
                if mixed in COASTAL_GRANITE_BASES:
                    lichen = sheeted_granite_blend(
                        self.source, visible, self.water_plan, self.canopy_seed,
                    )[:, 1]
                    blend = np.column_stack((blend, PLATFORM_LICHEN_FRACTION * lichen))
                if salt_wear is not None and mixed in SALT_WORN_SURFACES:
                    relief, wear = salt_wear.fields(self.source, visible[:, :2], self.canopy_seed)
                    if wear.any():
                        visible[:, 2] += relief * blend
                        blend = np.column_stack((blend, wear))
                        mixed = SALT_WORN_SURFACES[mixed]
                self.substrate_blends[id(visible)] = blend
                yield mixed, visible, drawn
            if occupied.all():
                return
            faces = triangles[~occupied]
        if any(mixed in SCREE_BLENDS for mixed in candidates):
            yield from self.volcanic_surfaces(name, vertices, faces)
        else:
            yield name, vertices, faces

    def slab_moss_weights(self, vertices, faces):
        woodland = self.woodland_floor
        if woodland is None or woodland.is_empty:
            return np.zeros(len(vertices), dtype="f4")
        xy = vertices[:, :2]
        forest_edge = indexed_boundary_distance(woodland.boundary)(xy, 5.0)
        shelter = (0.40 + 0.60 * smooth_ramp(forest_edge, 0, 5.0))
        shelter *= shapely.intersects_xy(woodland, *xy.T)
        trail = self.local.support.trail_litter_edges
        if trail is not None and not trail.is_empty:
            distance = indexed_boundary_distance(trail)(xy, 0.75)
            shelter *= smooth_ramp(distance, 0.11, 0.75)
        upward = vertex_normals(vertices, faces)[:, 2]
        return stone_moss_cover(
            self.source, xy, upward, shelter,
            self.ground_vegetation_prior.stone_moisture, self.canopy_seed,
        )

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
    def mangrove_floor(self):
        return MangroveFloor(self.mangrove_domain, self.source, self.canopy_seed ^ 0xE5B1)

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
        ribbon = self.local.support.native_footpaths if name in VOLCANIC_PATHS else None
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
    def observed_sandstone_outcrops(self):
        if self.open_cover is None:
            return {}
        return sandstone_outcrop_exposures(self.open_cover.atlas, self.source)

    def exposed_sandstone(self, xy):
        exposed = np.zeros(len(xy), dtype=bool)
        for outcrop in self.observed_sandstone_outcrops.values():
            exposed |= outcrop.sample(xy) >= 0.5
        return exposed

    @cached_property
    def sandstone_exposures(self):
        if self.open_cover is None:
            return {}
        atlas = self.open_cover.atlas
        exposures = dict(self.observed_sandstone_outcrops) | getattr(self, "coastal_strata", {})
        units = tuple(
            unit for unit in SANDSTONE_RECIPES
            if unit not in COASTAL_STRATA_UNITS and mapped_sandstone(atlas, self.source, unit)
        )
        window = raster_window(self.open_cover, "geology") if units else None
        if window is None:
            return exposures
        points, pitch, _ = window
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
        if name == "unpaved road" and self.local.support.native_tracks is not None:
            return self.native_road_material, self.local.support.native_tracks.footprint
        if name == "unpaved path" and self.evaporite_atlas is not None:
            return EVAPORITE_PATH, self.local.support.native_footpaths
        return None, None

    @cached_property
    def trail_blends(self):
        vertices, _ = self.local["unpaved path"]
        xy = np.asarray(vertices)[:, :2]
        wear = patch_density(self.source, xy, self.canopy_seed ^ 0x246B, scale=0.68)
        shoulders = self.local.support.trail_shoulders or {}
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
        for track in self.local.support.paired_trails:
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
        shoulder = (self.local.support.trail_shoulders or {}).get(OPEN_SOIL_FOOTPATH)
        verge = shoulder.edges if shoulder is not None else None
        patches = pasture_grass_patches(cover, xy, seed, verge=verge)
        if material and verge is not None:
            distance = shapely.distance(shapely.points(xy), verge)
            patches *= smooth_ramp(distance, 0.02, 0.44)
        return patches

    def roadside_exposure(self, xy):
        seed = self.canopy_seed
        drift = patch_density(self.source, xy, seed ^ 0x53C7, scale=0.42)
        scatter = patch_density(self.source, xy, seed ^ 0x53C8, scale=0.07)
        return np.clip(drift + 0.78 * (scatter - 0.5), 0, 1)

    def roadside_weights(self, xy, distance, *, asphalt):
        extent = PAVEMENT_MARGIN_M if asphalt else SHOULDER_WIDTH_M
        near, edge, anchors = distance(xy, extent, project=True)
        weights = np.zeros(len(xy), dtype="f4")
        if len(near):
            blend = pavement_margin_weights if asphalt else shoulder_weights
            weights[near] = blend(edge, self.roadside_exposure(anchors))
        return weights

    @cached_property
    def forest_roadside_blend(self):
        vertices, _ = self.local["forest floor"]
        contacts = self.local.support.forest_road_contacts
        return self.roadside_weights(
            np.asarray(vertices)[:, :2],
            indexed_boundary_distance(contacts),
            asphalt=False,
        )

    @cached_property
    def open_shoulder_distance(self):
        return indexed_boundary_distance(self.local.support.open_shoulder_edges)

    @cached_property
    def pavement_edge_distance(self):
        return indexed_boundary_distance(self.local.support.natural_pavement_edges)

    def pavement_blend(self, vertices):
        xy = np.asarray(vertices)[:, :2]
        return self.roadside_weights(xy, self.pavement_edge_distance, asphalt=True)

    @cached_property
    def local_pavement_blend(self):
        return self.pavement_blend(self.local["road"][0])

    def roadside_surfaces(self, name, vertices, faces):
        if self.mineral_roadside and name in ("road", OCHRE_CLAY_LOAM_SURFACE):
            support = self.local.support
            distance = None
            if name == "road" and support.natural_pavement_edges is not None:
                distance = self.pavement_edge_distance
            elif name == OCHRE_CLAY_LOAM_SURFACE and support.open_shoulder_edges is not None:
                distance = self.open_shoulder_distance
            yield from self.mineral_roadside_surfaces(name, vertices, faces, distance)
            return
        material = weights = None
        if len(faces):
            if (
                name == "forest floor"
                and vertices is self.local.get(name, (None,))[0]
                and self.local.support.forest_road_contacts is not None
            ):
                material, weights = FOREST_ROADSIDE, self.forest_roadside_blend
            elif name == "road" and self.local.support.natural_pavement_edges is not None:
                material, weights = (
                    PAVEMENT_MARGIN,
                    self.ground_blend(PAVEMENT_MARGIN, vertices),
                )
        if weights is not None:
            faces = np.asarray(faces, dtype=int).reshape(-1, 3)
            shoulder = (weights[faces] > 0).any(axis=1)
            if shoulder.any():
                yield material, vertices, faces[shoulder]
                faces = faces[~shoulder]
        if len(faces):
            yield name, vertices, faces

    def mineral_roadside_surfaces(self, name, vertices, faces, distance):
        if distance is None or name not in ("road", "regional soil", OCHRE_CLAY_LOAM_SURFACE):
            yield name, vertices, faces
            return
        triangles = np.asarray(faces, dtype=int)
        if not len(triangles):
            return
        if triangles.shape[1] == 4:
            triangles = terrain_triangles(triangles)
        used, indices = np.unique(triangles, return_inverse=True)
        points = np.asarray(vertices)[used]
        xy = points[:, :2]
        indices = indices.reshape(triangles.shape)
        asphalt = name == "road"
        weights = self.roadside_weights(xy, distance, asphalt=asphalt)
        affected = (weights[indices] > 0).any(axis=1)
        if affected.any():
            picked, remap = np.unique(indices[affected], return_inverse=True)
            visible = points[picked]
            self.substrate_blends[id(visible)] = weights[picked]
            surface = OCHRE_PAVEMENT_MARGIN if asphalt else OCHRE_ROADSIDE
            yield surface, visible, remap.reshape(-1, 3)
        if not affected.all():
            yield name, vertices, triangles[~affected]

    def gravel_surfaces(self, vertices, faces):
        edge = self.local.support.trail_litter_edges
        batches = gravel_trail_draws(vertices, faces, self.gravel_trails)
        for name, points, triangles in batches:
            points, triangles = index_triangles(points, triangles)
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

    @cached_property
    def stone_soil_height(self):
        soil = planting_surface(self.local, self.eye[:2], SOIL_MATERIALS, reach=LOCAL_RADIUS_M)
        return indexed_surface_elevations(soil) if soil is not None else None

    @cached_property
    def stone_woodland_edge(self):
        woodland = self.woodland_canopy_domain
        if woodland is not None and not woodland.is_empty:
            return indexed_boundary_distance(woodland.boundary)

    @cached_property
    def stone_trail_edge(self):
        trail = self.local.support.trail_litter_edges
        return indexed_boundary_distance(trail) if trail is not None and not trail.is_empty else None

    @cached_property
    def water_index(self):
        return shapely.STRtree([body.footprint for body in self.water_plan])

    def stone_waters(self, points):
        """Limit detailed exposure tests to water overlapping this draw's bounds."""
        if not self.water_plan or not len(points):
            return ()
        xy = points[:, :2]
        bounds = shapely.box(*xy.min(axis=0), *xy.max(axis=0))
        return tuple(self.water_plan[i] for i in np.sort(self.water_index.query(bounds)))

    def stone_moss_on(self, name, points, faces, *, detached, wet_margin=None):
        moisture = self.ground_vegetation_prior.stone_moisture
        contact = self.local.support.shore
        xy = points[:, :2]
        shelter = soil_contact = 0.0
        disturbance = 1.0
        if moisture >= 0.18 and self.stone_woodland_edge is not None:
            wooded = shapely.intersects_xy(self.woodland_canopy_domain, *xy.T)
            edge = smooth_ramp(self.stone_woodland_edge(xy, 5.0), 0.0, 5.0)
            shelter = np.where(wooded, 0.4 + 0.6 * edge, 0.4 * (1 - edge))
        if moisture >= 0.35 and detached and self.stone_soil_height is not None:
            rise = points[:, 2] - self.stone_soil_height(xy)
            soil_contact = smooth_ramp(rise, -0.05, 0.12) * (1 - smooth_ramp(rise, 0.20, 0.95))
        if wet_margin is None:
            wet_margin = (
                shore_stone_weights(contact, self.source, points, 1.0, inland_only=True)
                if contact.contacts else 0.0
            )
        if self.stone_trail_edge is not None:
            disturbance = smooth_ramp(self.stone_trail_edge(xy, 0.60), 0.07, 0.60)
        return stone_moss_weights(
            self.source, points, np.asarray(faces), self.stone_waters(points),
            min(1.0, 1.36 * CRUST_SUSCEPTIBILITY[name]), self.canopy_seed, moisture,
            shelter=shelter, wet_margin=wet_margin, soil_contact=soil_contact,
            disturbance=disturbance,
        )

    def colonized_stone(self, name, vertices, faces, *, detached=False, allow_moss=True, deposit=None):
        if name == "bank plinth":
            name = "retaining wall"
        if name not in CRUST_SURFACES or not len(faces):
            yield name, vertices, faces
            return
        points = np.asarray(vertices)
        contact = self.local.support.shore
        if name == "retaining wall" and contact.contacts:
            film, deposit, splash = retaining_wall_wash(contact, self.source, points, faces)
            if film.any() or deposit.any():
                moss = self.stone_moss_on(name, points, faces, detached=False, wet_margin=splash)
                self.substrate_blends[id(points)] = np.column_stack((film, moss, deposit))
                yield RETAINING_RUNOFF_SURFACE, points, faces
                return
        moisture = self.ground_vegetation_prior.stone_moisture
        susceptibility = CRUST_SUSCEPTIBILITY[name]
        weights = stone_cover_weights(
            self.source, points, faces, self.stone_waters(points), susceptibility, self.canopy_seed, moisture
        )
        material = CRUST_SURFACES[name]
        if name != "retaining wall" and name in SHORE_STONE_SURFACES and contact.contacts:
            shore = shore_stone_weights(
                contact, self.source, points, SHORE_STONE_SUSCEPTIBILITY[name],
            )
            if shore.any():
                weights = np.maximum(weights, shore) if moisture >= MOSS_STONE_MOISTURE else shore
                material = SHORE_STONE_SURFACES[name]
        if allow_moss and material == CRUST_SURFACES[name]:
            moss = self.stone_moss_on(name, points, faces, detached=detached)
            if moss.any() or moisture >= MOSS_STONE_MOISTURE:
                material = DAMP_STONE_SURFACES[name]
                weights = np.column_stack((weights, moss))
                if detached and moss.any() and self.stone_soil_height is not None:
                    path = self.vegetation_detail_path
                    distance = guinean_forest.distance_to_view_path(
                        points, self.eye[None] if path is None else path,
                    )
                    points = stone_moss_relief(
                        self.source, points, np.asarray(faces), moss, distance,
                        self.canopy_seed, self.stone_soil_height,
                    )
        if deposit is not None:
            weights = np.column_stack((weights, deposit))
        if weights.any():
            self.substrate_blends[id(points)] = weights
            yield material, points, faces
        else:
            yield name, vertices, faces

    def local_material(self, name, vertices, faces):
        if name == "rail head" and (rails := self.local.support.embedded_rails):
            yield from rails.finishes(vertices, faces, self.eye, self.focal)
            return
        if name == "road" and len(faces) and self.mineral_roads:
            for material, points, indices, weight in mineral_road_draws(
                self.source,
                vertices,
                faces,
                self.local.support.road_footprint,
                self.sand_area,
                self.mineral_roads,
                self.canopy_seed ^ 0x6F24,
            ):
                if weight is not None:
                    self.substrate_blends[id(points)] = weight
                yield material, points, indices
            return
        base = self.soil_surfaces.get(name, name)
        if name == "unpaved road" and self.local.support.salt_tracks is not None and len(faces):
            tracks = self.local.support.salt_tracks
            points, triangles = np.asarray(vertices), np.asarray(faces, dtype=int)
            centres = points[triangles, :2].mean(axis=1)
            on_salt = shapely.intersects_xy(tracks.footprint, *centres.T)
            if on_salt.any():
                visible, indices = index_triangles(points, triangles[on_salt])
                relief, wear = tracks.fields(self.source, visible[:, :2], self.canopy_seed)
                salt = self.mineral_surfaces[SALT_CRUST].sample(visible[:, :2])
                visible[:, 2] += relief * salt
                self.substrate_blends[id(visible)] = np.column_stack((salt, wear))
                yield SALT_ROAD_SURFACE, visible, indices
                faces = triangles[~on_salt]
                if not len(faces):
                    return
        if (
            name == "unpaved road"
            and len(faces)
            and self.local.support.sandy_tracks is not None
        ):
            tracks = self.local.support.sandy_tracks
            triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
            points = np.asarray(vertices)
            centres = points[triangles, :2].mean(axis=1)
            loose = shapely.intersects_xy(tracks.footprint, *centres.T)
            if loose.any():
                visible, indices = index_triangles(points, triangles[loose])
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
                    visible, indices = index_triangles(vertices, triangles[worn])
                    if tread == NATIVE_ROAD:
                        visible, indices = refine_near_surface(
                            visible, indices, self.eye
                        )
                    xy = visible[:, :2]
                    pressure = track_pressure(self.source, xy, self.canopy_seed)
                    visible[:, 2] += self.local.support.native_tracks.soil_relief(
                        visible, pressure
                    )
                    if tread == NATIVE_ROAD:
                        wear = self.local.support.native_tracks.vegetation_blend(
                            xy, pressure
                        )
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
        mixed = MANGROVE_FLOOR_SURFACES.get(base)
        if self.mangrove_atlas is not None and mixed is not None and len(faces):
            parts = self.blended_substrate(base, vertices, faces, {mixed: self.mangrove_floor})
            faces = np.asarray(faces)[:0]
            for material, points, triangles in parts:
                if material == mixed:
                    yield material, points, triangles
                else:
                    faces = triangles
        sand_area = None
        if self.sand_area is not None and (
            name in ("ground", "sand") or name in self.observed_sand_surfaces
            or (name == "unpaved path" and self.sand)
        ):
            sand_area = self.sand_area
        elif name in ("forest floor", "grass", "meadow", "scrub"):
            sand_area = self.sandy_foreshore
        if sand_area is not None and len(faces):
            triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
            centres = np.asarray(vertices)[triangles, :2].mean(axis=1)
            sandy = shapely.intersects_xy(sand_area, *centres.T)
            if name == "unpaved path" and self.sand.tread_transition_m is not None:
                native = self.local.support.native_footpaths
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
        if (
            name == "unpaved path"
            and len(faces)
            and (self.local.support.trail_shoulders or self.local.support.paired_trails)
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
            and self.local.support.grass_bank is not None
        ):
            yield from self.local.support.grass_bank.surfaces(vertices, faces)
            return
        yield from summit_surfaces(
            self.summit_atlas, self.source, base, vertices, faces
        )

    @cached_property
    def crown_view(self):
        dem = self.habitat_elevation
        key = None
        if dem.detail is None and getattr(self.source, "cover_cache", None) is not None:
            key = (
                self.source.datum, tuple(self.source.metres),
                tuple(sorted((tile, row["sha256"]) for tile, row in dem.receipts.items())),
            )
        return CrownView(
            self.eye,
            partial(regional_ground_height, self.source, self.transport.dem),
            lambda xy: regional_ground_height(self.source, dem, xy),
            habitat_key=key,
        )

    @cached_property
    def terrain_cover_receipts(self):
        return cover_receipts(*self.region.terrain_cover_sources)

    @cached_property
    def terrain_cover(self):
        return self.build_terrain_cover(include_horizon=True)

    def build_terrain_cover(self, *, include_horizon, regional_window=None):
        sparse_woodland = None
        if self.sparse_tree_profiles:
            sparse_woodland = partial(
                sparse_woodland_optics, self.source, self.habitat_elevation, climate_normals(), self.canopy_seed,
                self.sparse_tree_profiles, self.eye, self.focal, LOCAL_RADIUS_M,
            )
        woodland_support = None
        if self.woodland_habitat is not None:
            sources = self.stand_sources
            woodland_support = WoodlandSupport(self.woodland_prior, sources.reach)
            if sources.receipts and self.specialized_landscape is None:
                woodland_support = WoodlandSupport(
                    self.woodland_prior, sources.reach, sources.extent, self.stands.woodland,
                )
        return distant_cover(
            self.source, self._cover_place, self.focal, self.terrain_cover_receipts,
            include_horizon=include_horizon, regional_window=regional_window,
            sand_material=self.sand.sand if self.sand else None,
            sand_footprint=self.sand_footprint,
            sand_vegetation=self.sand_vegetation,
            atlas=self.open_cover.atlas if self.open_cover is not None else None,
            vegetation_prior=self.ground_vegetation_prior,
            straw=self.seasonal_straw,
            seed=self.canopy_seed,
            woodland_stands=(self.forest_inventory.dominant_woodland if self.forest_inventory else ()),
            woodland_openings=self.woodland_openings,
            forest_structure=self.forest_inventory.structure if self.forest_inventory else None,
            open_ground=self.open_ground_habitat if self.specialized_landscape is None else None,
            ground_material=self.soil_surfaces.get("ground", "ground"),
            mineral_footprints=tuple(
                (material, exposure.footprint) for material, exposure in self.mineral_surfaces.items()
            ),
            deciduous_leaf_area=self.deciduous_leaf_area,
            woodland_habitat=self.woodland_habitat,
            crown_view=self.crown_view,
            crown_sites=self.rendered_crown_sites,
            local_crown_radius=LOCAL_RADIUS_M,
            sparse_woodland=sparse_woodland,
            woodland_support=woodland_support,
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
    def woodland_cover(self):
        return WoodlandCover(self.woodland_prior)

    @cached_property
    def ground_transition(self):
        if not self.regional_ground_transitions:
            return None
        return ground_cover_transition(
            self.source, self.transport, self.water_plan, LOCAL_RADIUS_M, self.canopy_seed,
            self.soil_surfaces, woodland=self.woodland_cover,
            woodland_openings=self.woodland_openings, floodplain=self.floodplain_forest is not None,
            procedural_open=self.specialized_landscape is None,
        )

    @cached_property
    def landscape_cover(self):
        return self.landscape_rock_margins(self.landscape_cover_base())

    def landscape_rock_margins(self, cover):
        if cover is None or not self.observed_sandstone_outcrops:
            return cover
        rock_margins = {
            mixed
            for profile in self.observed_sandstone_outcrops
            for base, mixed in SANDSTONE_RECIPES[profile][1].items()
            if base in cover.materials
        }
        return replace(cover, materials=cover.materials | rock_margins)

    def landscape_cover_base(self):
        if self.specialized_landscape is not None:
            return self.specialized_landscape
        tracks = self.procedural_native_tracks
        return open_ground_landscape(
            self.open_ground_habitat, self.eye, self.default_cover_exclusion,
            self.procedural_grass_exclusion, detail_path=self.vegetation_detail_path,
            surfaces=self.local, substrate=self.soil_surfaces.get("ground", "ground"),
            snow_depth_m=self.weather_state.snow_depth_m if self.weather_state is not None else 0.0,
            track_regrowth=tracks.footprint if tracks is not None else None,
            woodland_materials=(
                "forest floor", "regional wood", self.soil_surfaces.get("forest floor", "forest floor"),
                FOREST_ROADSIDE, NEEDLE_FLOOR, BOREAL_MOSS_FLOOR,
            ),
        )

    @cached_property
    def specialized_landscape(self):
        tussock = snow_tussock.landscape(
            self.open_cover, self.eye, self.canopy_seed, self.transport.dem, self.local,
        )
        if tussock is not None:
            return tussock
        if self.clay_badland is not None:
            return self.clay_badland.reflectance
        if self.glades_marsh or self.cypress_forest or self.cypress_scrub:
            glades = glades_landscape(self.open_cover, self.canopy_seed)
            if glades is not None:
                return glades
        if self.lomas is not None:
            lomas = self.lomas.landscape(self.canopy_seed)
            if lomas is not None:
                return lomas
        if self.strandveld is not None:
            strandveld = self.strandveld.landscape(self.canopy_seed, self.sun[2])
            if strandveld is not None:
                return strandveld
        if self.blanket_bog is not None:
            bog = self.blanket_bog.landscape(self.canopy_seed)
            if bog is not None:
                return bog
        if self.peatland is not None:
            peatland = self.peatland.landscape(self.canopy_seed)
            if peatland is not None:
                return peatland
        cover = landscape_cover(
            self.open_cover,
            self.eye,
            self.canopy_seed,
            dem=self.transport.dem,
            paramo_tufts=self.paramo_tufts,
            wet_banks=self.vereda,
        )
        if cover is None and self.forest_sorrel is not None:
            cover = self.forest_sorrel.landscape()
        if cover is None and self.marsh_month is not None:
            features = regional_marsh_features(
                self.source, self.transport, REGIONAL_MARSH_REACH_M
            )
            regional = MediterraneanMarsh.from_scene(
                self.source, self.water_plan, self.marsh_month, features=features
            )
            cover = marsh_landscape(self.marsh, regional, self.canopy_seed)
        if cover is None and self.herbaceous_wetland is not None:
            woodland_view = None if self.floodplain_forest is None else (self.eye, self.focal)
            prior = self.ground_vegetation_prior
            straw = self.seasonal_straw if self.seasonal_straw is not None else prior.straw
            cover = self.herbaceous_wetland.landscape(
                self.canopy_seed, woodland_view=woodland_view, upland_grass=(straw, prior.grass),
            )
        return cover

    @cached_property
    def yushan_cane(self):
        return yushan_cane.stand(self.open_cover, self.local, self.eye, self.canopy_seed)

    @cached_property
    def tree_fern_stands(self):
        return tuple(riparian_fern_stands(
            self.open_cover, self.local, self.water_plan, self.eye[:2], self.canopy_seed,
        ))

    @cached_property
    def understory_cover(self):
        return riparian_fern_cover(self.source, self.eye[:2], self.tree_fern_stands)

    @cached_property
    def habitat_cover(self):
        if self.yushan_cane is not None and (cane_cover := self.yushan_cane.landscape()) is not None:
            return cane_cover
        if self.has_emergent_banks and (bank_cover := self.aquatic.emergent_bank_cover) is not None:
            return bank_cover
        if self.sedimentary_cover is not None:
            return self.sedimentary_cover
        if self.upland_heath is not None:
            return self.landscape_rock_margins(self.upland_heath.landscape(self.eye[:2]))
        if (rocky := self.rocky_grassland) is not None:
            return rocky.landscape(self.eye)
        if (heath := self.cliff_heath) is not None:
            return cliff_heath_landscape(heath)
        if (inventory := self.forest_inventory) is not None and inventory.montane:
            return montane_forest_cover(
                inventory, self.eye, self.focal, self.canopy_seed,
                water=tuple(body.footprint for body in self.water_plan),
                openings=self.woodland_openings,
            )
        scrub = self.coastal_scrub
        if scrub is None:
            return None
        return coastal_scrub_landscape(
            self.open_cover, scrub.footprint, self.canopy_seed, self.scrub_fractions,
        )

    @cached_property
    def has_emergent_banks(self):
        return any(
            stand.banks for profile in getattr(self, "aquatic_profiles", {}).values()
            for stand in profile.waterline_stands
        )

    @cached_property
    def shore_appearance_reach(self):
        height = max(
            (self.eye[2] - body.level for body in self.local.support.shore.bodies), default=0
        )
        return float(np.clip(2 * height, SHORE_VIEW_M, 220))

    @cached_property
    def shore_dampness(self):
        shore = damp_soil_shore(self.local.support.shore)
        if shore is None:
            return None
        reach = self.shore_appearance_reach
        ground = planting_surface(self.local, self.eye[:2], DAMP_SOIL_MATERIALS, reach=reach)
        if ground is None:
            return None
        appearance = shore.appearance(
            self.source, self.eye, self.canopy_seed, view_reach_m=reach,
            height=indexed_surface_elevations(ground),
        )
        if appearance is None:
            return None
        materials = {
            *appearance.materials,
            *(self.soil_surfaces.get(name, name) for name in appearance.materials),
            "regional soil", "regional wood",
            *(profile.sand for profile in SAND_PROFILES.values()),
            *SAND_PARENT_BLENDS, *SAND_VEGETATION_BLENDS,
            *MORAINE_BLENDS, *SHINGLE_BLENDS, *SCHIST_BLENDS, *SCREE_BLENDS,
            *BASALT_BANK_SURFACES.values(),
        }
        parents = {"regional soil", "regional wood", *appearance.materials}
        materials.update(name for name, base in MINERAL_BASES.items() if base in parents)
        materials.update(name for name, base in VOLCANIC_BASES.items() if base in parents)
        materials.update(
            mixed for _, surfaces in SANDSTONE_RECIPES.values()
            for name, mixed in surfaces.items() if name in parents
        )
        return replace(appearance, materials=frozenset(materials))

    @cached_property
    def shore_appearance(self):
        if (shore := self.mineral_shore) is None:
            return None
        return shore.appearance(
            self.source, self.eye, self.canopy_seed, view_reach_m=self.shore_appearance_reach,
            swashes=self.swashes if self.submerged is None else (),
        )

    def fit_swashes(self, config):
        if (
            self.sand_area is None or self.mineral_shore is None
            or self.mineral_shore.wet_sand is None or "ground" not in self.local
        ):
            return ()
        records = tuple(config.get("shore_swashes", ()))
        survey = self.coastal_survey
        if survey is not None and survey.key[0] == "ocean" and "swash" in survey.recipe:
            records += (survey.recipe["swash"] | {
                "water_class": survey.key[0], "source_id": survey.key[1],
            },)
        if not records:
            return ()
        return fitted_swashes(
            self.local.support.shore, self.mineral_shore.contact, self.sand_area,
            indexed_surface_elevations(self.local["ground"]), self.utc, records,
        )

    @property
    def source_coverage(self):
        return SourceCoverage.collect(
            self.region.snapshot,
            (
                *self.source.receipts,
                *self.region.base_receipts,
                *self.green_cover_receipts,
                climate_normals().receipt,
                climate_normals().surface_receipt,
                *self.transport.receipts,
                *self.terrain_cover_receipts,
            ),
        )

    @cached_property
    def woodland_canopy_domain(self):
        return habitat(
            self.source, stems=False, woodland_prior=self.woodland_prior,
            building_footprints=self.local.architecture.building_footprints,
            woodland_openings=self.woodland_openings,
        )

    @cached_property
    def pedestrian_clearance(self):
        architecture = self.local.architecture
        areas = [platform.footprint for platform in architecture.surface_platforms]
        areas.extend(
            crossing.connected_course.buffer(PASSAGE_WIDTH_M / 2)
            for crossing in architecture.ground_crosswalks
            if crossing.connected_course is not None
        )
        for front in architecture.building_entrances.values():
            if not front.upper:
                areas.extend(front.access_areas())
        return shapely.union_all(areas)

    @cached_property
    def woodland_floor(self):
        ground = self.woodland_canopy_domain
        if ground is not None:
            if self.local is not None and not self.pedestrian_clearance.is_empty:
                ground = ground.difference(self.pedestrian_clearance)
            if self.plant_exclusion is not None:
                ground = ground.difference(self.plant_exclusion)
            if self.open_cover is not None and self.open_cover.has_japanese_open_ground:
                ground = ground.difference(self.open_cover.japanese_open_ground)
        return ground

    def _tree_root_domain(self):
        floor, verges = self.woodland_floor, self.stands.verges
        # The floor already excludes occupied ground. Only added verges
        # can bring it back into the rooting area.
        if floor is not None and verges.is_empty:
            return floor
        domain = shapely.union_all((floor, verges))
        return domain if self.plant_exclusion is None else domain.difference(self.plant_exclusion)

    @cached_property
    def surveyed_woodland(self):
        survey = self.canopy_survey
        if survey is None:
            return None
        domain = survey.planting_domain(self.source, self.woodland_floor)
        if survey.habitat is not None or survey.direct_height:
            domain = domain.difference(self.default_cover_exclusion)
        if survey.direct_height and self.observed_sandstone_outcrops:
            rock = shapely.union_all([
                exposure.footprint for exposure in self.observed_sandstone_outcrops.values()
            ])
            domain = domain.difference(rock)
        return domain

    @cached_property
    def stand_sources(self):
        return stand_sources(
            self.source, self.transport, self.stand_reach, self.dry_pan,
            complete_tiles=self.woodland_habitat is not None,
        )

    @cached_property
    def sparse_stands(self):
        if not self.sparse_tree_profiles:
            return ()
        sources = self.stand_sources
        reserved = shapely.union_all(
            (
                stem_reservations(sources.features, sources.extent, margin=0.2),
                self.pedestrian_clearance,
                self.local.support.transport_openings,
                *(body.footprint for body in self.water_plan),
            )
        )
        return tuple(procedural_sparse_sites(
            self.source, self.transport.dem, climate_normals(), self.canopy_seed,
            self.sparse_tree_profiles, reserved,
        ))

    @cached_property
    def sparse_stem_clearance(self):
        return shapely.STRtree([
            crown
            for _, xy, marks in self.sparse_stands
            for crown in shapely.buffer(shapely.points(xy), 0.5 * marks[:, 3], quad_segs=3)
        ])

    @cached_property
    def procedural_native_tracks(self):
        if self.woodland_habitat is None:
            return None
        sources = self.stand_sources
        features = ((shape, tags) for layer, shape, tags in sources.features if layer == "transportation")
        return native_tracks(features, sources.extent, tracks_only=True)

    def procedural_road_draws(self, surfaces, tracks, *, deferred_tracks=None):
        pending = deque(surfaces)
        # An eager cut can serve deferred panels too. Include every fitted
        # road window, but skip tyre lines beyond wear reach of all of them.
        meshes = ((v, f) for name, v, f in pending if name == "unpaved road")
        tracks = tracks.for_road_meshes(meshes, visible_only=True)
        if tracks is None:
            yield from pending
            return
        partition_cache = getattr(self.source, "partition_cache", None)

        # Build one set of contours for all requested panels. An eager
        # local cut must still cover every deferred panel, including mirrors.
        geometry = None

        def finish(vertices, faces, *, visible=None, hidden=None):
            nonlocal geometry
            if hidden is not None:
                yield "unpaved road", vertices, faces[hidden], None
                faces = faces[~hidden]
            if geometry is None:
                if visible is None:
                    if not tracks.meets_road(vertices, faces):
                        yield "unpaved road", vertices, faces, None
                        return
                    selected = tracks
                else:
                    selected = tracks.for_road_meshes(visible, visible_only=True)
                if selected is None:
                    geometry = None, None, None
                else:
                    edges = selected.partition_edges(cache=partition_cache)
                    distances = (
                        indexed_boundary_distance(selected.tyres),
                        indexed_boundary_distance(selected.footprint.boundary),
                    )
                    geometry = selected, edges, distances
            selected, edges, distances = geometry
            if selected is None:
                yield "unpaved road", vertices, faces, None
                return
            for material, points, indices in native_track_surfaces(
                vertices, faces, selected, edges, cache=partition_cache,
            ):
                blend = None
                if material == NATIVE_ROAD:
                    points, indices = index_triangles(points, indices)
                    points, indices = refine_near_surface(points, indices, self.eye)
                    xy = points[:, :2]
                    pressure = track_pressure(self.source, xy, self.canopy_seed)
                    wear = selected.vegetation_blend(xy, pressure, distances=distances)
                    blend = track_turf_blend(self.source, xy, self.canopy_seed, wear)
                yield material, points, indices, blend

        while pending:
            name, vertices, faces = pending.popleft()
            if name != "unpaved road" or not len(faces):
                yield name, vertices, faces
                continue
            if deferred_tracks is not None:
                # Only defer remote panels outside the window weld. The fitted
                # planes already cast shadows and the wear cuts add no relief.
                xy = vertices[faces, :2]
                lo, hi = xy.min(axis=1), xy.max(axis=1)
                outside = (lo > LOCAL_RADIUS_M + 1) | (hi < -LOCAL_RADIUS_M - 1)
                remote = (lo > self.eye[:2] + 64) | (hi < self.eye[:2] - 64)
                defer = outside.any(axis=1) & remote.any(axis=1)
                if defer.any():
                    # A gravel edge at the window seam needs welding but no
                    # track cuts. Keep connected wear at the seam on one mesh.
                    local = faces[~defer]
                    if not len(local) or not tracks.meets_road(vertices, local):
                        if len(local):
                            yield name, vertices, local
                            faces = faces[defer]
                        else:
                            # Multiple draws can share an index array.
                            faces = faces.view()
                        deferred_tracks[id(faces)] = partial(finish, vertices, faces)
                        yield name, vertices, faces
                        continue
            for material, points, indices, blend in finish(vertices, faces):
                if blend is not None:
                    self.substrate_blends[id(points)] = blend
                yield material, points, indices

    @cached_property
    def stands(self):
        return regional_stands(
            self.source,
            self.canopy_seed,
            self.stand_sources,
            exclude=partial(self.tree_exclusion, regional=True),
            redwood=self.redwood_evidence if self.redwood_atlas is not None else None,
            mangrove_atlas=self.mangrove_atlas,
            fitted_water=self.water_plan,
            observed_water=self.observed_open_water,
            birch=self.birch_evidence if self.birch_atlas is not None else None,
            dry_pan=self.dry_pan,
            eucalypt_atlas=self.eucalypt_atlas,
            woodland_prior=self.woodland_prior,
            woodland_openings=self.woodland_openings,
            wood_pasture_atlas=self.wood_pasture_atlas,
            polylepis=self.polylepis,
            cluster_habitat=(
                self.floodplain_forest.footprint if self.floodplain_forest else None
            ),
            dense_canopy=self.forest_inventory.dense_canopy if self.forest_inventory else None,
            coastal_woodland=self.coastal_woodland,
            woodland_establishment=(
                partial(self.woodland_habitat.established, self.source)
                if self.woodland_habitat is not None else None
            ),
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
    def wind_spruce(self):
        return WindSpruce.place(
            self.source, self.local, self.eye[:2], self.canopy_seed,
            exclusion=obstacle_union((
                self.plant_exclusion, *(body.footprint for body in self.water_plan),
            )),
        )

    @cached_property
    def wind_spruce_spacing(self):
        if self.wind_spruce is None:
            return None
        return self.wind_spruce.crown_reservations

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

    @cached_property
    def coastal_scrub(self):
        if not self.scrub_areas:
            return None
        return coastal_scrub_sites(
            self.source, self.scrub_areas, self.eye[:2], self.canopy_seed,
            receipts=self.stand_sources.receipts, features=self.stand_sources.features,
            exclusion=self.default_cover_exclusion, fractions=self.scrub_fractions,
        )

    @cached_property
    def cliff_heath(self):
        return CliffHeath.from_scene(
            self.source, self.heath_footprint, self.heath_shore, self.canopy_seed,
            features=self.stand_sources.features, exclusion=self.default_cover_exclusion,
            fractions=self.scrub_fractions, dem=self.transport.dem,
        )

    @cached_property
    def heath_sites(self):
        heath = self.cliff_heath
        return heath.sites(self.eye[:2], self.stand_sources.receipts) if heath else ()

    @cached_property
    def upland_heath(self):
        if self.upland_heath_area is None:
            return None
        return UplandHeath.fit(
            self.source, self.upland_heath_area, self.canopy_seed, self.deciduous_leaf_area,
            features=self.stand_sources.features, exclusion=self.default_cover_exclusion,
        )

    @cached_property
    def upland_heath_sites(self):
        heath = self.upland_heath
        return tuple(heath.sites(self.eye[:2], self.stand_sources.receipts, self.exposed_sandstone)) if heath else ()

    def woodland_exclusion(self, xy, *, regional=False):
        exclude = self.exposed_sandstone(xy)
        if (openings := self.local.support.transport_openings) is not None:
            exclude |= shapely.intersects_xy(openings, *xy.T)
        if self.upland_heath_area is not None:
            exclude |= shapely.intersects_xy(self.upland_heath_area, *xy.T)
        if self.salt_footprint is not None:
            exclude |= shapely.intersects_xy(self.salt_footprint, *xy.T)
        if self.coastal_schist is not None:
            exclude |= self.coastal_schist.sample(xy) > 0.74
        if self.serra_outcrop is not None:
            exclude |= shapely.intersects_xy(self.serra_outcrop, *xy.T)
        if self.granite_corestones is not None:
            exclude |= shapely.intersects_xy(self.granite_corestones.footprints, *xy.T)
        if self.ledge_slabs is not None:
            exclude |= shapely.intersects_xy(self.ledge_slabs.footprints, *xy.T)
        if self.woodland_prior is not None and self.plant_exclusion is not None:
            inferred = shapely.intersects_xy(self.woodland_prior, *xy.T)
            exclude |= inferred & shapely.intersects_xy(self.plant_exclusion, *xy.T)
        if self.recorded_tree_spacing is not None:
            exclude |= shapely.intersects_xy(self.recorded_tree_spacing, *xy.T)
        if self.wind_spruce_spacing is not None:
            exclude |= shapely.intersects_xy(self.wind_spruce_spacing, *xy.T)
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
        if self.peatland is not None:
            exclude |= self.peatland.contains(xy)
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
        if not self.pedestrian_clearance.is_empty:
            excluded |= shapely.intersects_xy(self.pedestrian_clearance, *xy.T)
        if self.sparse_stands:
            roots, _ = self.sparse_stem_clearance.query(shapely.points(xy), predicate="intersects")
            excluded[roots] = True
        if self.shoreline_strand is not None:
            excluded |= shapely.intersects_xy(self.shoreline_strand.replaced_woodland, *xy.T)
        if self.surveyed_woodland is not None:
            excluded |= survey_replaces_tree(
                self.canopy_survey, self.source, self.surveyed_woodland, xy,
            )
        return excluded

    def observed_understory_exclusion(self, xy, *, fallback):
        observed = survey_replaces_tree(self.canopy_survey, self.source, self.surveyed_woodland, xy)
        if fallback is not None:
            observed |= fallback(xy)
        return observed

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

    def rock_fern_growth(self, seed):
        fields = (
            (RAVINE_GRANITE, self.ravine_rocks),
            (GLACIAL_BLOCK, self.glacial_rocks),
            (WEATHERED_GRANITE, self.granite_corestones),
            ("bare rock", self.ledge_slabs),
        )
        if not any(field is not None for _, field in fields):
            return
        woodland = self.woodland_canopy_domain
        if woodland is None or woodland.is_empty or self.stone_soil_height is None:
            return
        reserves = [body.footprint for body in self.water_plan]
        routes = planting_surface(
            self.local, self.eye[:2], ROUTE_MATERIALS, reach=ROCK_FERN_REACH_M + 2.0,
        )
        if routes is not None:
            reserves.append(mesh_footprint(routes))
        reserves.extend(self.local.architecture.building_footprints)
        protected = shapely.union_all(reserves)
        for material, field in fields:
            if field is not None:
                moss = self.stone_moss_on(material, *field.mesh, detached=True)
                yield from fern_contacts(
                    field, moss, self.stone_soil_height, woodland, protected, self.eye[:2], seed,
                )

    @cached_property
    def bank_moss(self):
        meshes = MeshBuffers()
        atlas = self.open_cover.atlas if self.open_cover is not None else None
        for _, mats in bank_moss_mats(
            atlas, self.source, self.local, self.eye[:2], self.canopy_seed,
            self.ground_vegetation_prior.stone_moisture,
            exclusion=self.plant_exclusion, blocks=self.basalt_blocks,
        ):
            meshes.add(BANK_MOSS, mats.vertices, mats.faces)
        return meshes

    def grass_and_understory(self, seed, *, scatter=None):
        ferns = MeshBuffers()
        for frond in self.rock_fern_growth(seed):
            ferns.add(ROCK_FERN, frond.vertices, frond.faces)
        if ROCK_FERN in ferns:
            yield ROCK_FERN, *ferns[ROCK_FERN]
        exclude = self.ground_cover_exclusion if self.open_cover else None
        snow_depth = (
            self.weather_state.snow_depth_m if self.weather_state is not None else 0.0
        )
        if (rocky := self.rocky_grassland) is not None:
            yield from rocky.batches(self.local, self.eye, snow_depth_m=snow_depth)
        deposit = self.scree_deposit
        shared_grass = self.specialized_landscape is None
        yield from grass_batches(
            self.open_ground_habitat, self.local, self.eye,
            self.default_cover_exclusion, self.procedural_grass_exclusion,
            snow_depth_m=snow_depth,
            detail_path=self.vegetation_detail_path,
            basal_turf=shared_grass, woodland=shared_grass, regional=self.regional_grass, scatter=scatter,
        )
        if "grass" in self.local and (bank := self.local.support.grass_bank) is not None:
            def bank_density(xy):
                exposure = bank.sample(xy)
                return np.where(np.isfinite(exposure), 1 - np.maximum(exposure, 0), 0)

            yield from blades(
                self.local["grass"],
                self.source,
                self.eye,
                seed,
                exclude=exclude,
                snow_depth_m=snow_depth,
                density=bank_density,
                seasonal_straw=self.seasonal_straw,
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
        if self.open_cover is not None:
            yield from self.open_cover.batches(
                self.local, self.eye, seed, tracks=self.local.support.native_tracks
            )
            yield from cerrado_turf(
                self.open_cover,
                self.local,
                self.eye,
                seed,
                tracks=self.local.support.native_tracks,
                paired=self.local.support.paired_trails,
            )
            yield from steppe_turf(
                self.open_cover,
                self.local,
                self.eye,
                seed,
                tracks=self.local.support.native_tracks,
            )
        if self.vereda is not None:
            yield from vereda_graminoids(
                self.open_cover, self.vereda, self.local, self.eye[:2], seed,
            )
        if self.glades_marsh or self.cypress_forest or self.cypress_scrub:
            yield from wetland_graminoids(self.open_cover, self.local, self.eye, seed)
        if self.herbaceous_wetland is not None:
            yield from self.herbaceous_wetland.batches(
                self.local, self.eye, seed, snow_depth_m=snow_depth,
            )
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
        if self.peatland is not None:
            yield from self.peatland.field(self.local, self.eye, seed, snow_depth)
        if self.lomas is not None:
            yield from self.lomas.batches(
                self.local, self.eye, seed, focal_pixels=self.focal
            )
        if self.strandveld is not None:
            yield from self.strandveld.batches(self.local, self.eye, seed, self.sun[2])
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
        if self.open_cover is not None and self.sand is not None and self.sand.sand == RESTINGA_SAND:
            yield from restinga.litter_batches(
                self.open_cover, self.local, self.sand_area, self.eye[:2],
                self.canopy_seed, self.restinga_plants,
            )
        if "forest floor" in self.local:
            if self.open_cover is not None:
                yield from broadleaf_litter(
                    self.open_cover,
                    self.local,
                    self.woodland_floor,
                    self.eye,
                    self.canopy_seed,
                    trail_edges=self.local.support.trail_litter_edges,
                )
            birch = (
                partial(self.birch_evidence, field=True)
                if self.birch_atlas is not None
                else None
            )
            boreal_floor = self.boreal_floor
            paramo_ferns = self.paramo_fern_habitat if self.paramo_woodland else None
            yield from woodland_cover(
                self.local["forest floor"],
                self.source,
                self.woodland_floor,
                self.eye,
                seed,
                exclude=self.woodland_understory_exclusion,
                fern_exclude=paramo_ferns or self.sword_fern_evidence,
                grasses=not shared_grass,
                low_cover=not shared_grass,
                scatter=scatter,
            )
            if boreal_floor is not None:
                yield from boreal_floor.shrub_batches(
                    self.local, self.eye[:2], self.default_cover_exclusion,
                    snow_depth_m=snow_depth,
                )
            if self.borneo_forest is not None:
                yield from borneo_understory.understory_batches(
                    self.open_cover,
                    self.local["forest floor"],
                    self.woodland_floor,
                    self.eye,
                    seed,
                    scatter=scatter,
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
        yield from bank_plants(
            self.local,
            self.source,
            self.local.support.shore,
            self.eye,
            seed,
            grass=self.ground_vegetation_prior.grass,
            exclusion=self.plant_exclusion,
        )

    def maquis_floor_exclusion(self, xy):
        return maquis_habitat(self.open_cover, xy) > 0

    @cached_property
    def sword_fern_evidence(self):
        redwood = self.redwood_evidence if self.redwood_atlas is not None else None
        return sword_fern_habitat(self.open_cover, self.eye[:2], redwood)

    @cached_property
    def woodland_planting_floor(self):
        floor = self.woodland_floor
        if floor is not None and self.stands.redwoods is not None:
            xy, marks = self.stands.redwoods
            near = np.linalg.norm(xy - self.eye[:2], axis=1) < 84
            radius = REDWOOD_RADIUS[redwood_forms(marks[near])] * marks[near, 2] * 1.52
            stems = shapely.union_all(shapely.buffer(shapely.points(xy[near]), radius))
            floor = floor.difference(stems)
        return floor

    def sword_ferns(self, seed):
        evidence = self.sword_fern_evidence
        if evidence is None or (floor := self.woodland_planting_floor) is None:
            return
        yield from sword_fern_batches(
            self.open_cover, self.local, floor, self.eye[:2], seed, evidence,
            floor_weight=self.coastal_floor.understory_weight if self.coastal_floor is not None else None,
        )

    @cached_property
    def forest_sorrel(self):
        if self.open_cover is None or oregana.TAXON_ID not in self.open_cover.atlas.species.records:
            return None
        evidence = self.sword_fern_evidence
        if evidence is None or (floor := self.woodland_floor) is None or floor.is_empty:
            return None
        stems = self.stands.woodland[0]
        if self.stands.redwoods is not None:
            stems = np.concatenate((stems, self.stands.redwoods[0]))
        snow = self.weather_state.snow_depth_m if self.weather_state is not None else 0.0
        return ForestSorrel(
            self.open_cover, floor, evidence, stems, self.canopy_seed, snow,
            floor_weight=self.coastal_floor.understory_weight if self.coastal_floor is not None else None,
        )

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
            geometry for geometry in (self.plant_exclusion, self.sand_footprint, self.salt_footprint)
            if geometry is not None
        )
        masks.extend(self.local.architecture.building_footprints)
        return obstacle_union(masks)

    @cached_property
    def rocky_grassland(self):
        if self.open_cover is None or not self.open_cover.atlas.manifest.get("rocky_grasslands"):
            return None
        reserved = shapely.union_all((self.default_cover_exclusion, self.recorded_tree_spacing))
        return RockyGrassland.from_scene(
            self.open_cover, self.utc, self.canopy_seed, self.stand_sources.features, reserved,
        )

    @cached_property
    def boreal_floor(self):
        if self.boreal_woodland is None or self.birch_atlas is not None:
            return None
        woodland = self.woodland_floor
        if woodland is None:
            return None
        domain = woodland.intersection(self.boreal_woodland)
        if domain.is_empty:
            return None
        return BorealFloor(self.open_cover, domain, self.stands.woodland[0], self.canopy_seed)

    def boreal_floor_surface(self, name, vertices, faces):
        if name == "forest floor" and (boreal := self.boreal_floor) is not None:
            weights = boreal.moss_blend(vertices)
            if weights.any():
                self.substrate_blends[id(vertices)] = weights
                return BOREAL_MOSS_FLOOR, vertices, faces
        return name, vertices, faces

    @cached_property
    def coastal_floor(self):
        inventory = self.forest_inventory
        if inventory is None or inventory.conifer_floor.is_empty:
            return None
        return CoastalFloor(self.source, inventory.conifer_floor, self.stands.woodland[0], self.canopy_seed)

    def coastal_floor_surface(self, name, vertices, faces):
        trail = name == "unpaved path"
        if name != "forest floor" and not trail:
            return name, vertices, faces
        coastal = self.coastal_floor
        if coastal is None:
            return name, vertices, faces
        edge = self.local.support.trail_litter_edges
        if trail and edge is None:
            return name, vertices, faces
        weights = coastal.weight(np.asarray(vertices)[:, :2]).astype("f4")
        if not weights.any():
            return name, vertices, faces
        if trail:
            shoulder = trail_litter_weights(edge, vertices, self.source, self.canopy_seed)
            weights = np.column_stack((shoulder, weights))
            name = NEEDLE_TRAIL
        else:
            name = NEEDLE_FLOOR
        self.substrate_blends[id(vertices)] = weights
        return name, vertices, faces

    @cached_property
    def forest_floor_moss(self):
        centre = self.eye[:2]
        if "forest floor" not in self.local:
            return None
        radius_scale = None
        if paramo.available(self.open_cover, centre, MAT_REACH_M, taxon=None):
            habitat = partial(paramo.woodland_habitat, self.open_cover)
        elif self.coihue_forest is not None and nitida.has_stand_window(
            self.open_cover, centre, MAT_REACH_M
        ):
            habitat = partial(nitida.native_stand, self.open_cover)
        elif (boreal := self.boreal_floor) is not None:
            habitat = partial(boreal.moss_suitability, fallback=self.default_moss_habitat)
            radius_scale = boreal.moss_radius_scale
        else:
            habitat = self.default_moss_habitat
        if (coastal := self.coastal_floor) is not None:
            habitat = partial(coastal.moss_suitability, fallback=habitat)
        return woodland_mats(
            self.source, self.local, centre, self.canopy_seed, habitat,
            exclusion=self.default_cover_exclusion, radius_scale=radius_scale,
        )

    def default_moss_habitat(self, xy):
        woodland = self.woodland_floor
        if woodland is None or woodland.is_empty:
            return np.zeros(len(xy))
        inset = line_margin_distance(woodland.boundary, xy, 4.0)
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
        exclusion |= self.exposed_sandstone(xy)
        if self.upland_heath is not None:
            exclusion |= self.upland_heath.grass_exclusion(xy)
        exclusion |= snow_tussock.habitat(self.open_cover, xy)
        if (rocky := self.rocky_grassland) is not None:
            exclusion |= rocky.contains(xy)
        if self.paramo_grassland:
            exclusion |= paramo.suitability(self.open_cover, xy) > 0
        if self.foredunes is not None:
            exclusion |= shapely.intersects_xy(self.foredunes, *xy.T)
        if self.blanket_bog is not None:
            exclusion |= self.blanket_bog.contains(xy)
        if self.peatland is not None:
            exclusion |= self.peatland.contains(xy)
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
        if self.herbaceous_wetland is not None:
            exclusion |= self.herbaceous_wetland.confidence(xy) > 0.40
        if self.mangrove_atlas is not None:
            exclusion |= self.mangrove_evidence(xy)
        if self.summit_atlas is not None:
            exclusion |= self.summit_evidence(xy)
        if self.plant_exclusion is not None:
            exclusion |= shapely.intersects_xy(self.plant_exclusion, *xy.T)
        return exclusion

    @cached_property
    def woodland_understory_exclusion(self):
        redwood = self.redwood_evidence if self.redwood_atlas is not None else None
        birch = partial(self.birch_evidence, field=True) if self.birch_atlas is not None else None
        summit = self.summit_evidence if self.summit_atlas is not None else None
        maquis = self.maquis_floor_exclusion if self.maquis else None
        glades_marsh = self.glades_marsh_mask if self.glades_marsh else None
        boreal = self.boreal_floor.replaces_understory if self.boreal_floor is not None else None
        peat = self.peatland.contains if self.peatland is not None else None
        fallback = redwood or birch or summit or maquis or self.borneo_forest or glades_marsh or boreal or peat
        if (coastal := self.coastal_floor) is not None:
            return partial(coastal.generic_exclusion, fallback=fallback)
        return fallback

    @cached_property
    def vegetation_water(self):
        return obstacle_union([body.footprint for body in self.water_plan])

    @cached_property
    def habitat_elevation(self):
        return self.source.elevation([
            *self.source.receipts, *self.transport.receipts, *self.region.base_receipts,
        ])

    @cached_property
    def open_ground_habitat(self):
        source = self.source
        inland = [body.footprint for body in self.water_plan if body.water_class != "ocean"]
        inland_water = self.vegetation_water if len(inland) == len(self.water_plan) else obstacle_union(inland)

        season_month = self.utc.month + (self.utc.day - 1) / 31
        return OpenGroundHabitat(
            source, None, self.vegetation_water, self.canopy_seed, season_month, climate_normals(),
            canopy_light=self.canopy_ground_light if self.specialized_landscape is None else None,
            woodland_herb_exclusion=self.woodland_understory_exclusion,
            snow_depth_m=self.weather_state.snow_depth_m if self.weather_state is not None else 0.0,
            inland_water=inland_water,
            substrate=self.natural_substrate, field_elevation=self.habitat_elevation,
        )

    @cached_property
    def canopy_ground_light(self):
        # The same mature stem sites and representative crown dimensions as the regional trees.
        crowns = []
        for _, xy, marks in self.sparse_stands:
            crowns.append((xy, 0.5 * marks[:, 3], 0.65 * marks[:, 2], 1.55))
        crown_radius = 0.5 * WOODLAND_WIDTH_M
        crown_height = 0.54 * CROWN_HEIGHT_M
        crown_depth = 1.8
        for xy, marks in (self.stands.woodland, self.stands.riverside):
            scale = marks[:, 2]
            crowns.append((xy, crown_radius * scale, crown_height * scale, crown_depth))
        for stand, radii, heights, leaf_depth in (
            (self.stands.birches, 0.34 * np.asarray(BIRCH_HEIGHT), 0.58 * np.asarray(BIRCH_HEIGHT), 1.4),
            (self.stands.eucalypts, [form.branch_length for form in EUCALYPT_FORMS],
             [form.height * (1 + form.crown_start) / 2 for form in EUCALYPT_FORMS], 0.85),
            (self.stands.mangroves, [form.branch_length for form in MANGROVE_FORMS],
             [0.67 * form.height for form in MANGROVE_FORMS], 1.8),
            (self.stands.wood_pasture, 0.40 * np.asarray(OAK_HEIGHTS), 0.62 * np.asarray(OAK_HEIGHTS), 1.3),
        ):
            if stand is not None:
                xy, marks = stand
                variant, scale = marks[:, 0].astype(int), marks[:, 2]
                crowns.append((xy, np.asarray(radii)[variant] * scale, np.asarray(heights)[variant] * scale, leaf_depth))
        if self.stands.redwoods is not None:
            xy, marks = self.stands.redwoods
            variant, scale = redwood_forms(marks), marks[:, 2]
            height = REDWOOD_HEIGHT * (1 + np.asarray(REDWOOD_CROWN_BASE)) / 2
            crowns.append((xy, np.asarray(REDWOOD_CROWN_REACH)[variant] * scale, height[variant] * scale, 2.4))
        resolved = CanopyLight(
            crowns, frame=self.source if self.woodland_habitat is not None else None,
            cache=getattr(self.source, "canopy_site_cache", None),
        )
        if self.woodland_habitat is None:
            return resolved
        coverage = self.stand_sources.extent if self.stand_sources.receipts else shapely.Polygon()
        # Expected retained density after minimum-distance thinning. Use the
        # same crown kernel, averaged over the stand's uniform squared scale.
        spacing_area = np.pi * MIN_STEM_SPACING_M**2
        density = -np.expm1(-CANOPY_CANDIDATES_PER_M2 * spacing_area) / spacing_area
        low, high = CANOPY_SCALE
        scale = np.sqrt((low**2 + low * high + high**2) / 3)
        transmission = mean_canopy_transmission(
            density, crown_radius * scale, crown_height * scale, crown_depth,
        )
        return StandGroundLight(
            resolved, coverage, partial(self.woodland_habitat.grid_establishment, self.source),
            transmission,
        )

    def procedural_grass_exclusion(self, xy):
        excluded = self.ground_cover_exclusion(xy)
        if (bank := self.local.support.grass_bank) is not None:
            excluded |= np.isfinite(bank.sample(xy))
        if self.scree_deposit is not None:
            excluded |= shapely.intersects_xy(self.scree_deposit.turf, *xy.T)
        return excluded

    def ground_blend(self, name, vertices):
        if name == "pavement paint" and self.wheel_polish:
            return PAINT_WHEEL_WEAR * self.wheel_polish.sample(np.asarray(vertices))
        if name == SHEETED_GRANITE:
            return sheeted_granite_blend(self.source, vertices, self.water_plan, self.canopy_seed)
        if name == COASTAL_GRANITE:
            return tidal_weathering(self.source, vertices, self.water_plan)
        if name == SEPTARIAN_RIND:
            return self.coastal_rock_fields[name].blend
        if name == CHANNEL_BANK:
            return np.asarray(self.local.geometry.surface_blends[name], dtype="f4")
        if name == nitida.ROOT:
            return self.substrate_blends[id(vertices)]
        if name == MOSS_MAT:
            return self.forest_floor_moss.litter
        if name in (BOREAL_MOSS_FLOOR, NEEDLE_FLOOR, NEEDLE_TRAIL):
            return self.substrate_blends[id(vertices)]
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
            return self.local.support.grass_bank.weights(vertices)
        if name == FOREST_ROADSIDE:
            return self.forest_roadside_blend
        if name == PAVEMENT_MARGIN:
            if vertices is self.local["road"][0]:
                return self.local_pavement_blend
            return self.pavement_blend(vertices)
        if name in (OCHRE_ROADSIDE, OCHRE_PAVEMENT_MARGIN):
            return self.substrate_blends[id(vertices)]
        if name in MAQUIS_SURFACES.values() or name in MAQUIS_FLOORS.values():
            return self.substrate_blends[id(vertices)]
        if name in SAND_RUT_BASES:
            if (wear := self.substrate_blends.get(id(vertices))) is not None:
                return wear
            _, wear = self.local.support.sandy_tracks.sand_surface(
                vertices, self.source, self.canopy_seed
            )
            return wear
        if name in TRAIL_BLEND_TARGETS or name in DUNE_TRAIL_SURFACES:
            return self.trail_blends[name]
        if name == CLAY_FOOTPATH:
            return self.trail_blends[OPEN_SOIL_FOOTPATH]
        if (
            name in SAND_PARENT_BLENDS
            or name in MINERAL_ROAD_BLENDS
            or name == PALE_GRAVEL
            or name in SANDSTONE_BLENDS
            or name in EVAPORITE_BLENDS
            or name in MINERAL_BASES
            or name in COASTAL_GRANITE_BASES
            or name in GLADE_BLENDS
            or name in SCREE_BLENDS
            or name in MORAINE_BLENDS
            or name in SHINGLE_BLENDS
            or name in SCHIST_BLENDS
            or name in CYPRESS_FLOOR_BLENDS
            or name in MANGROVE_FLOOR_BLENDS
            or name in VOLCANIC_BASES
            or name in SLAB_LAVA_BASES
            or name in BASALT_BANK_BASES
            or name in STONE_BLEND_BASES
            or name == LAKESHORE_FILM_ROCK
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
                wear = self.local.support.native_tracks.vegetation_blend(xy, pressure)
                return track_turf_blend(self.source, xy, self.canopy_seed, wear)
            return self.local.support.native_tracks.wheel_wear(xy, pressure)
        if name == EVAPORITE_ROAD:
            return self.local.support.native_tracks.wear(vertices)
        if name == EVAPORITE_PATH:
            edge = self.local.support.mineral_trail_edges
            if edge is None:
                return None
            return 0.82 * (1 - margin_weights(edge, vertices, MINERAL_TRAIL_SHOULDER_M))
        if (
            name in (OUTCROP_BED_MATERIAL, MATTE_BED, SHINGLE_BED, *REEF_BED_MATERIALS)
            or name in SAND_BED_BLENDS
            or name in MINERAL_BED_BLENDS
            or name in BENTHIC_MATERIALS.values()
        ):
            return self.aquatic.bed_material_blends[id(vertices)][1]
        if name == ROCK_BED_MATERIAL:
            for group in self.aquatic.bed_rock_geometry.values():
                for field in group:
                    if field.vertices is vertices:
                        return field.periphyton
        if name == DRY_CLAY:
            return self.dry_pan.sand_weights(vertices)
        if (
            self.sand and self.sand.transition_m and name == self.sand.sand
            and not self.observed_sand_surfaces
        ):
            margin = sand_margin(
                self.sand_edge, vertices, self.sand.transition_m,
                source=self.source, seed=self.canopy_seed,
                variation_m=self.sand.transition_variation_m,
            )
            if self.sand.erosion is None or self.local.support.terrain_lattice is None:
                return margin
            clay = exposed_clay_weights(
                vertices,
                self.local.support.terrain_lattice,
                self.source,
                self.canopy_seed,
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
            edge = self.local.support.mineral_trail_edges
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
            and self.local.support.mineral_trail_edges is not None
        ):
            width = SAND_TRAIL_SHOULDER_M if sand_tread else MINERAL_TRAIL_SHOULDER_M
            return margin_weights(
                self.local.support.mineral_trail_edges, vertices, width
            )
        if name == self.soil_surfaces.get("unpaved road") or (
            sand_tread and vertices is self.local.get("unpaved road", (None,))[0]
        ):
            name = "unpaved road"
        if vertices is not self.local.get(name, (None,))[0]:
            return None
        if name == "unpaved road" and self.local.support.dirt_road_edges is not None:
            return dirt_road_weights(self.local.support.dirt_road_edges, vertices)
        if name in PAVED_WALK_MATERIALS and self.local.support.walk_terrain_edges is not None:
            points, faces = self.local.ground_pavement(name)
            if not len(faces):
                return None
            ground = np.unique(faces)
            weights = np.zeros(len(points), dtype="f4")
            weights[ground] = _walk_margin(self).weights(points[ground])
            return weights
        if name == "meadow" and self.local.support.meadow_woodland_edges is not None:
            return margin_weights(
                self.local.support.meadow_woodland_edges, vertices, MEADOW_MARGIN_M
            )
        if name == "unpaved path" and self.local.support.trail_litter_edges is not None:
            return trail_litter_weights(
                self.local.support.trail_litter_edges,
                vertices,
                self.source,
                self.canopy_seed,
            )
        return None

    def opening_shrubs(self, seed):
        openings = self.woodland_openings
        if (
            self.open_cover is None
            or openings is None
            or not openings.dwithin(shapely.Point(self.eye[:2]), SHRUB_REACH_M)
        ):
            return
        support = rock_support(
            self.local, self.eye[:2], SHRUB_REACH_M + 3, self.default_cover_exclusion,
            materials=("ground", "scrub", "grass", "meadow"),
        )
        if support is None:
            return
        heights_at, domain = support
        opening = domain.intersection(openings)
        if not self.pedestrian_clearance.is_empty:
            opening = opening.difference(self.pedestrian_clearance)

        def exclude(xy):
            cover, _ = self.open_cover.land_cells(xy)
            return (cover != 20) | self.woodland_exclusion(xy)

        yield from shrub_batches(
            heights_at, self.source, opening, self.eye, seed,
            include_saplings=False, exclude=exclude,
        )

    @cached_property
    def restinga_plants(self):
        if self.open_cover is None or self.sand is None or self.sand.sand != RESTINGA_SAND:
            return ()
        return tuple(restinga.plant_batches(
            self.open_cover, self.local, self.sand_area, self.eye[:2], self.canopy_seed
        ))

    @cached_property
    def restinga_shore_plants(self):
        return tuple(restinga_shore.plant_batches(
            self.open_cover, self.swashes, self.local, self.eye[:2], self.canopy_seed,
        ))

    @cached_property
    def raised_road_clearance(self):
        roads = tuple(self.local.raised_pavement())
        return RoadClearance(roads, DEFAULT_ROAD_CLEARANCE_M) if roads else None

    @cached_property
    def walk_headroom(self):
        surfaces = tuple(self.local.linked_walk_surfaces())
        if surfaces:
            return RoadClearance(
                surfaces,
                WALK_HEADROOM_M + WALK_FINISH_ALLOWANCE_M,
                edge_overlap_m=CONTACT_TOLERANCE_M,
            )
        return None

    def woody_plants(self, seed, *, eye_route=None, skylight=False):
        plants = self._woody_batches(seed, eye_route=eye_route, skylight=skylight)
        if self.raised_road_clearance is not None:
            plants = self.raised_road_clearance.prune(plants)
        if self.walk_headroom is not None:
            plants = self.walk_headroom.prune(plants)
        yield from plants

    def _woody_batches(self, seed, *, eye_route=None, skylight=False):
        yield from self.recorded_trees
        for sparse in self.sparse_stands:
            yield from sparse_trees(
                sparse, self.local, self.eye, LOCAL_RADIUS_M, eye_route, self.plant_exclusion,
                focal=self.focal, view_path=self.vegetation_detail_path,
            )
        if self.wind_spruce is not None:
            yield from self.wind_spruce.batches(self.eye, self.focal)
        if self.yushan_cane is not None:
            yield from self.yushan_cane.batches()
        yield from snow_tussock.batches(
            self.open_cover, self.local, self.eye, self.canopy_seed, self.transport.dem,
        )
        if self.deadwood:
            yield from deadwood_batches(
                self.deadwood, self.source, self.local, self.plant_exclusion, self.utc, seed,
            )
        if self.vereda is not None:
            yield from vereda_woody(
                self.open_cover, self.vereda, self.local, self.eye[:2], seed,
            )
        yield from self.opening_shrubs(seed)
        yield from self.sword_ferns(seed)
        if self.forest_sorrel is not None:
            yield from self.forest_sorrel.batches(self.local, self.eye[:2], self.woodland_planting_floor)
        if self.shoreline_strand is not None:
            yield from self.shoreline_strand.batches
        if self.canopy_survey is not None:
            survey_route = eye_route
            if survey_route is None and self.vegetation_detail_path is not None:
                path = self.vegetation_detail_path[:, :2]
                survey_route = shapely.LineString(path) if len(path) > 1 else shapely.Point(path[0])
            yield from surveyed_regrowth(
                self.canopy_survey,
                self.source,
                self.surveyed_woodland,
                self.open_cover,
                self.local,
                self.eye[:2],
                seed,
                eye_route=survey_route,
                focal_pixels=self.focal,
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
            yield from cliff_plants(self.open_cover, self.local, self.eye[:2], seed)
            yield from savanna_woody(self.open_cover, self.local, self.eye[:2], seed)
            if (rocky := self.rocky_grassland) is not None and rocky.scrub is not None:
                yield from rocky.scrub.woody(self.local, self.eye)
            if self.peatland is not None:
                yield from self.peatland.woody(self.local, self.eye, seed, self.focal)
                snow = self.weather_state.snow_depth_m if self.weather_state is not None else 0.0
                yield from self.peatland.shrubs(self.local, self.eye, seed, snow, self.focal)
            yield from cerrado_woody(self.open_cover, self.local, self.eye[:2], seed)
            yield from near_fern_batches(self.tree_fern_stands, self.eye[:2])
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
            yield from self.restinga_plants
            if self.sand == SAND_PROFILES["restinga-lagoon"] and self.swashes:
                yield from self.restinga_shore_plants
        yield from summit_shrubs(self.summit_sites)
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
                eye_z=self.eye[2],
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
        guinean_epiphytes = None
        if self.guinean_forest is not None and africanum.TAXON_ID in self.open_cover.atlas.species.records:
            guinean_epiphytes = partial(guinean_forest.epiphytic_fern_evidence, self.open_cover)
        epiphyte_path = self.vegetation_detail_path
        if epiphyte_path is None:
            epiphyte_path = self.eye[None]
        yield from tree_batches(
            self.source,
            250,
            seed,
            self.focal,
            self._tree_root_domain(),
            eye_xy=self.eye[:2],
            eye_z=self.eye[2],
            soil=self.local,
            eye_route=eye_route,
            mature=self.stands.woodland,
            crown_obstacles=(
                *self.local.architecture.building_footprints,
                *self.local.architecture.surface_rail_corridors,
            ),
            riverside=self.stands.riverside,
            exclude=self.tree_exclusion,
            redcedar=self.redcedar,
            borneo=self.borneo_forest,
            guinean=self.guinean_forest,
            guinean_epiphytes=guinean_epiphytes,
            epiphyte_path=epiphyte_path,
            floodplain_forest=self.floodplain_forest,
            coihue=self.coihue_forest,
            polylepis=self.polylepis,
            skylight=skylight,
            woodland_prior=self.woodland_prior,
            woodland_openings=self.woodland_openings,
            boreal=self.boreal_conifers,
            inventory=self.forest_inventory,
            deciduous_leaf_area=self.deciduous_leaf_area,
        )
        if "forest floor" in self.local:
            exclude = None
            if self.summit_atlas is not None:
                exclude = self.summit_evidence
            elif self.birch_atlas is not None:
                exclude = self.birch_evidence
            elif (
                self.cedar_glade_atlas is not None or self.maquis or self.glades_marsh
                or self.wood_pasture_atlas is not None or self.peatland is not None
            ):
                exclude = self.woodland_exclusion
            if (coastal := self.coastal_floor) is not None:
                exclude = partial(coastal.generic_exclusion, fallback=exclude)
            if self.canopy_survey is not None and self.canopy_survey.preserve_openings:
                exclude = partial(self.observed_understory_exclusion, fallback=exclude)
            shrub_domain = self.woodland_floor
            if (scrub := self.coastal_scrub) is not None:
                shrub_domain = shrub_domain.difference(scrub.footprint)
            projection = self.regional_terrain_projection
            view_path = self.vegetation_detail_path
            if view_path is None:
                view_path = (self.eye if projection is None else projection.eye)[None]
            sapling_evidence = None
            if self.guinean_forest is not None and guinean_forest.saplings_available(
                self.open_cover, view_path,
            ):
                sapling_evidence = self.guinean_forest
                yield from guinean_forest.sapling_batches(
                    self.local["forest floor"], self.source, shrub_domain, view_path,
                    seed, sapling_evidence,
                    mature=self.stands.woodland[0],
                )
            yield from woodland_shrubs(
                self.local["forest floor"],
                self.source,
                shrub_domain,
                self.eye,
                seed,
                exclude=exclude,
                sapling_exclude=sapling_evidence,
            )
