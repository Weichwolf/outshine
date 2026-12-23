"""Tileable PBR detail shared by the reference renderers, in metre units."""

from functools import cache, lru_cache, partial

import numpy as np
from scipy import fftpack
from scipy.fft import fft
from scipy.ndimage import gaussian_filter, gaussian_filter1d, map_coordinates

from outshine.materials.aeolian_sand import (
    BEACH_DETAIL,
    BEACH_TREAD_DETAIL,
    SAND_BED_BLENDS,
    SAND_BED_MATERIALS,
    SAND_DETAIL,
    SAND_EROSION_BLENDS,
    SAND_PARENT_BASES,
    SAND_PROFILES,
    SAND_VEGETATION_BASES,
    SAND_WEAR_MATERIALS,
    SLIP_FACE_DETAIL,
    TREAD_DETAIL,
    WADI_REGOLITH,
    WADI_VALLEY_SAND,
)
from outshine.materials.asphalt import (
    ROADSIDE_SPAN_M,
    bake_asphalt,
    bake_roadside,
    pavement_paint,
)
from outshine.materials.canopy_material import (
    CANOPY_DETAIL,
    CANOPY_HEIGHT_M,
    CANOPY_MACRO_M,
    CANOPY_TILE_M,
    bake_canopy,
)
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.materials.cypress_litter import (
    CYPRESS_FLOOR_SURFACES,
    CYPRESS_LITTER,
    CYPRESS_LITTER_SPAN_M,
    bake_cypress_litter,
)
from outshine.materials.detail_cache import material_tile
from outshine.materials.dry_clay import DRY_CLAY, bake_dry_clay
from outshine.materials.evaporite_mat import (
    EVAPORITE_MAT,
    EVAPORITE_MAT_BED,
    MAT_DETAIL_SCALE,
    MAT_TINT,
    bake_evaporite_mat,
)
from outshine.materials.leaf_litter import (
    LEAF_LITTER_DETAIL,
    WOODLAND_RELIEF,
    WOODLAND_RELIEF_SPAN_M,
    bake_litter,
    woodland_relief_texels,
)
from outshine.materials.mangrove_floor import (
    MANGROVE_DETAIL_SPAN_M,
    MANGROVE_FLOOR_SURFACES,
    MANGROVE_SEDIMENT,
    bake_mangrove_sediment,
)
from outshine.materials.meadow_material import MEADOW_TILE_M, bake_meadow
from outshine.materials.mineral_finishes import (
    MINERAL_FINISHES,
    MINERAL_RELIEF_MULTIPLIERS,
)
from outshine.materials.needle_litter import (
    NEEDLE_FLOOR,
    NEEDLE_LITTER,
    NEEDLE_LITTER_SPAN_M,
    NEEDLE_TRAIL,
    bake_needle_litter,
)
from outshine.materials.posidonia_matte import (
    DEAD_MATTE,
    MATTE_BED,
    MATTE_SPAN_M,
    bake_matte,
)
from outshine.materials.salt_crust import (
    SALT_CRUST,
    SALT_TREAD,
    bake_salt_crust,
    bake_salt_tread,
)
from outshine.terrain.bank_cover import GRASS_BANK
from outshine.terrain.coastal_granite import (
    COASTAL_GRANITE,
    COASTAL_GRANITE_BASES,
    GRANITE_LICHEN,
    SHEETED_GRANITE,
    TIDAL_GRANITE,
)
from outshine.terrain.concretions import SEPTARIAN_JOINT, SEPTARIAN_RIND
from outshine.terrain.evaporite import (
    EVAPORITE_GROUND,
    EVAPORITE_PATH,
    EVAPORITE_ROAD,
    EVAPORITE_SURFACES,
    EVAPORITE_TREAD,
)
from outshine.terrain.forest_roadside import (
    FOREST_ROADSIDE,
    OCHRE_AGGREGATE,
    OCHRE_PAVEMENT_MARGIN,
    OCHRE_ROADSIDE,
    PAVEMENT_MARGIN,
    ROADSIDE_AGGREGATE,
)
from outshine.terrain.land_cover import (
    CLAY_FOOTPATH,
    MAQUIS_COVER,
    MAQUIS_FLOOR,
    MAQUIS_FLOORS,
    MAQUIS_SURFACES,
    WEATHERED_CLAY_ROCK,
)
from outshine.terrain.lava_blocks import LAVA_BLOCK
from outshine.terrain.limestone_glade import GLADE_SURFACES, LIMESTONE_GLADES
from outshine.terrain.mapped_scree import SCREE_CLAST, SCREE_DETAIL, SCREE_SURFACES
from outshine.terrain.mineral_roads import (
    LOOSE_GRAVEL,
    PALE_GRAVEL,
    SALT_ROAD,
    SAND_ACCESS,
)
from outshine.terrain.mineral_surfaces import MINERAL_BASES, WEATHERED_GRANITE
from outshine.terrain.moraine import MORAINE_CLAST, MORAINE_GRAVEL, MORAINE_SURFACES
from outshine.terrain.native_tracks import (
    DRY_ROAD_MATERIALS,
    DRY_TREAD_MATERIALS,
    NATIVE_ROAD,
    NATIVE_TREAD,
)
from outshine.terrain.natural_substrate import BEDROCK_DETAIL
from outshine.terrain.open_trails import (
    DUNE_TRAIL_SHOULDERS,
    FINE_GRAVEL,
    OBSERVED_GRAVEL_TRAIL,
    ROCKY_FOOTPATH,
    ROCKY_TRAIL_SURFACES,
    TRAIL_BLEND_TARGETS,
)
from outshine.terrain.ravine_blocks import RAVINE_GRANITE
from outshine.terrain.sandstone import (
    FRACTURED_SANDSTONE_DETAIL,
    FRONT_RANGE_SANDSTONE_DETAIL,
    KORBOUS_FRACTURE_DETAIL,
    KORBOUS_SANDSTONE_BLOCK,
    PALE_QUARTZ_DETAIL,
    PARACAS_AMBO_DETAIL,
    PARACAS_YUMAQUE_DETAIL,
    PENINSULA_SANDSTONE_DETAIL,
    SANDSTONE_BLOCK,
    SANDSTONE_DETAIL,
    SANDSTONE_RECIPES,
    SERRA_SANDSTONE_DETAIL,
    TAMALA_DETAIL,
    TUMBLAGOODA_DETAIL,
    WADI_FRACTURE_DETAIL,
    WADI_SANDSTONE_BLOCK,
    WADI_SANDSTONE_DETAIL,
)
from outshine.terrain.shingle import SHINGLE, SHINGLE_CLAST, SHINGLE_SURFACES
from outshine.terrain.slab_lava import SLAB_LAVA_BASES
from outshine.terrain.stone_cover import (
    CLAST_COVER,
    COLONIZATION_MATERIALS,
    CRUST_COVER,
    ROCK_COLONIES,
    RUNOFF_DROP_M,
    RUNOFF_WIDTH_M,
    STONE_BLEND_BASES,
    STONE_COVER,
    WALL_RUNOFF,
    WALL_WATERLINE_FILM,
)
from outshine.terrain.stone_treads import QUARTZ_TREAD
from outshine.terrain.substrates.bedrock.igneous.granite import (
    GLACIATED_GRANITE_SURFACE,
)
from outshine.terrain.substrates.bedrock.metamorphic.greenschist import (
    SCHIST,
    SCHIST_SURFACES,
)
from outshine.terrain.substrates.sediment.carbonate import (
    MICRITE_DETAIL_SCALE,
    MICRITE_SURFACE,
    bake_micrite,
)
from outshine.terrain.substrates.sediment.gravel import GRANITIC_GRUS_SURFACE
from outshine.terrain.substrates.soil.mineral import OCHRE_CLAY_LOAM_SURFACE
from outshine.terrain.trail_stones import VERGE_STONE
from outshine.terrain.volcanic import (
    BASALT_BANK,
    BASALT_BANK_BASES,
    BASALT_GROUND,
    BASALT_TREAD,
    PAHOEHOE_DETAIL,
    PAHOEHOE_GROUND,
    SCORIA_GROUND,
    SCORIA_TREAD,
    VOLCANIC_BASES,
    VOLCANIC_GRAVEL_DETAIL,
)
from outshine.vegetation.bryophytes import (
    BANK_MOSS,
    BARK_MOSS,
    BOREAL_MOSS_FLOOR,
    MOSS_MAT,
)
from outshine.vegetation.guinean_forest import BARK as GUINEAN_BARK
from outshine.vegetation.observed_low import CURED_GROUND_FORB, DRY_GROUND_FORB
from outshine.vegetation.plant_materials import PLANT_MATERIALS
from outshine.vegetation.plants.fitzroya import cupressoides
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.vachellia import erioloba, tortilis
from outshine.vegetation.rock_ferns import ROCK_FERN
from outshine.water.optics import BED_MATERIAL
from outshine.water.rock_bed import LAKESHORE_FILM_ROCK
from outshine.water.shingle_bed import SHINGLE_BED, WET_SHINGLE
from outshine.water.shore_substrate import MINERAL_BED_BLENDS
from outshine.water.surveyed_reef import (
    CARBONATE_REEF_BED,
    CARBONATE_REEF_STONE,
    LAGOON_BED,
    LAGOON_HARDGROUND,
    REEF_BED_MATERIAL,
    REEF_STONE_MATERIAL,
)

DETAIL_SPAN_M = 2.56
MACRO_SPAN_M = 23.0
HEIGHT_SPAN_M = 0.024
SOIL_HEIGHT_SPAN_M = 0.056
BALLAST_CHIP_SPACING_M = 0.046
BARK_BOX_BLEND = 0.35
CROWN_DETAIL = "crown sprays"
MEADOW_DETAIL = "meadow canopy"
PLANAR_DETAILS = (CANOPY_DETAIL, MEADOW_DETAIL, CYPRESS_LITTER)
SMOOTH_HEIGHT_DETAILS = frozenset((BED_MATERIAL, EVAPORITE_MAT, MICRITE_SURFACE))
# Retain the broad stains after fine grain and partings lose screen coverage.
FINE_DETAIL_FADE_M = {
    SALT_CRUST: 48.0,
    SALT_TREAD: 48.0,
    BASALT_BANK: 75.0,
    EVAPORITE_GROUND: 24.0,
    SCREE_DETAIL: 42.0,
    VOLCANIC_GRAVEL_DETAIL: 35.0,
    PAHOEHOE_DETAIL: 56.0,
    WADI_SANDSTONE_DETAIL: 145.0,
    PARACAS_AMBO_DETAIL: 480.0,
    PARACAS_YUMAQUE_DETAIL: 365.0,
}
DETAIL_SCALES = {
    **{name: finish.scale_m for name, finish in MINERAL_FINISHES.items()},
    **{
        name: recipe.detail_scale for name, recipe in PLANT_MATERIALS.items()
        if recipe.detail_scale is not None
    },
    WOODLAND_RELIEF: (WOODLAND_RELIEF_SPAN_M, WOODLAND_RELIEF_SPAN_M, 1.0),
    CANOPY_DETAIL: (CANOPY_TILE_M, CANOPY_MACRO_M, CANOPY_HEIGHT_M),
    CROWN_DETAIL: (24.8, 127.9, 0.48),
    MEADOW_DETAIL: (MEADOW_TILE_M, 31.0, HEIGHT_SPAN_M),
    **dict.fromkeys(
        ("soil", "sandy clay loam", "compacted", "compacted road"),
        (DETAIL_SPAN_M, MACRO_SPAN_M, SOIL_HEIGHT_SPAN_M),
    ),
    CYPRESS_LITTER: (CYPRESS_LITTER_SPAN_M, 8.2, 0.009),
    MANGROVE_SEDIMENT: (MANGROVE_DETAIL_SPAN_M, 17.3, 0.010),
    NEEDLE_LITTER: (NEEDLE_LITTER_SPAN_M, 7.3, 0.014),
    ROADSIDE_AGGREGATE: (ROADSIDE_SPAN_M, 15.0, HEIGHT_SPAN_M),
    "gravelly soil": (3.40, 54.0, HEIGHT_SPAN_M),
    GRANITIC_GRUS_SURFACE: (0.94, 9.7, 0.011),
    FINE_GRAVEL: (DETAIL_SPAN_M, 18.7, 0.012),
    OCHRE_CLAY_LOAM_SURFACE: (DETAIL_SPAN_M, 21.7, 0.034),
    ROCKY_FOOTPATH: (DETAIL_SPAN_M, 14.8, 0.035),
    SCREE_DETAIL: (4.72, 37.9, 0.043),
    SALT_ROAD: (5.83, 49.2, 0.072),
    VOLCANIC_GRAVEL_DETAIL: (3.92, 34.7, 0.028),
    BASALT_BANK: (6.37, 29.1, 0.18),
    STONE_COVER: (6.37, 29.1, 0.085),
    CLAST_COVER: (0.92, 3.12, 0.024),
    CRUST_COVER: (0.83, 3.68, 0.0035),
    ROCK_COLONIES: (1.42, 6.13, 0.0035),
    WALL_WATERLINE_FILM: (0.48, 2.7, 0.0013),
    MOSS_MAT: (0.57, 1.72, 0.012),
    PAHOEHOE_DETAIL: (4.20, 42.9, 0.102),
    "bank timber": (1.28, 9.0, 0.003),
    "bank timber pile": (1.28, 9.0, 0.003),
    "vault brick": (2.56, 23.0, 0.007),
    "limestone ashlar": (3.60, 23.0, 0.006),
    BED_MATERIAL: (0.81, 17.9, 0.009),
    MICRITE_SURFACE: MICRITE_DETAIL_SCALE,
    EVAPORITE_MAT: MAT_DETAIL_SCALE,
    DEAD_MATTE: (MATTE_SPAN_M, 18.3, 0.046),
    "rail ballast": (DETAIL_SPAN_M, 31.0, 0.034),
    "terrazzo": (1.28, 17.0, 0.004),
    "tactile pavers": (0.64, 23.0, 0.010),
    "granodiorite": (2.31, 38.9, 0.012),
    BEDROCK_DETAIL: (17.6, 93.4, 0.24),
    GLACIATED_GRANITE_SURFACE: (3.6, 32.0, 0.048),
    SEPTARIAN_RIND: (0.83, 7.46, 0.009),
    VERGE_STONE: (0.82, 3.09, 0.014),
    LIMESTONE_GLADES: (2.32, 17.8, 0.022),
    SANDSTONE_DETAIL: (9.83, 39.7, 0.096),
    PENINSULA_SANDSTONE_DETAIL: (7.43, 42.9, 0.102),
    FRONT_RANGE_SANDSTONE_DETAIL: (5.16, 34.7, 0.055),
    PALE_QUARTZ_DETAIL: (4.48, 23.9, 0.050),
    QUARTZ_TREAD: (0.71, 4.85, 0.026),
    SERRA_SANDSTONE_DETAIL: (4.73, 47.2, 0.058),
    WADI_SANDSTONE_DETAIL: (31.3, 367.1, 0.210),
    TUMBLAGOODA_DETAIL: (28.7, 148.0, 0.100),
    SCHIST: (1.85, 15.0, 0.024),
    TAMALA_DETAIL: (2.73, 17.4, 0.047),
    PARACAS_AMBO_DETAIL: (22.7, 147.1, 0.17),
    PARACAS_YUMAQUE_DETAIL: (13.7, 183.3, 0.092),
    WADI_FRACTURE_DETAIL: (4.79, 16.13, 0.065),
    FRACTURED_SANDSTONE_DETAIL: (3.19, 15.7, 0.046),
    KORBOUS_FRACTURE_DETAIL: (4.17, 26.8, 0.024),
    EVAPORITE_GROUND: (4.46, 137.3, 0.042),
    "periphyton": (0.32, 6.19, 0.003),
    REEF_STONE_MATERIAL: (1.67, 13.2, 0.017),
    "summit granite": (9.43, 67.3, 0.020),
    GUINEAN_BARK: (1.67, 8.4, 0.023),
    "mangrove bark": (1.21, 12.7, 0.011),
    "birch forest floor": (2.73, 29.5, 0.023),
    "birch forest footpath": (3.10, 28.3, 0.018),
    "sonoran gravelly soil": (3.06, 32.7, 0.024),
    "sonoran footpath": (2.71, 26.3, 0.016),
    SAND_DETAIL: (1.41, 34.7, 0.012),
    SLIP_FACE_DETAIL: (1.41, 34.7, 0.006),
    TREAD_DETAIL: (1.41, 34.7, 0.016),
    BEACH_DETAIL: (0.92, 38.3, 0.008),
    BEACH_TREAD_DETAIL: (0.92, 38.3, 0.008),
    DRY_CLAY: (2.81, 31.3, 0.022),
    SALT_CRUST: (4.8, 172.0, 0.044),
    SALT_TREAD: (3.5, 113.0, 0.018),
}
DETAIL_TINTS = {
    EVAPORITE_MAT: MAT_TINT,
    **{
        name: recipe.detail_tint for name, recipe in PLANT_MATERIALS.items()
        if recipe.detail_tint is not None
    },
    BASALT_BANK: (0.76, 1.025, 0.53),
    GLACIATED_GRANITE_SURFACE: (0.79, 0.93, 0.71),
    SALT_ROAD: (1.12, 1.035, 0.89),
    EVAPORITE_GROUND: (0.97, 1.11, 1.34),
    WADI_FRACTURE_DETAIL: (1.07, 0.92, 0.83),
    PARACAS_AMBO_DETAIL: (0.86, 0.95, 1.11),
    PARACAS_YUMAQUE_DETAIL: (1.05, 0.98, 0.91),
    "beech bark": (0.86, 1.0, 0.78),
    "borneo broadleaf bark": (0.68, 0.83, 0.59),
    LEAF_LITTER_DETAIL: (0.53, 1.26, 0.66),
    REEF_STONE_MATERIAL: (1.02, 0.45, 0.72),
    CARBONATE_REEF_STONE: (0.85, 1.02, 0.87),
}
SURFACE_RELIEF = {
    **MINERAL_RELIEF_MULTIPLIERS,
    **{name: recipe.relief for name, recipe in PLANT_MATERIALS.items() if recipe.relief is not None},
    **{worn: 0.12 for worn in SAND_WEAR_MATERIALS.values()},
    SAND_ACCESS: 0.44,
    WADI_VALLEY_SAND: 0.47,
    NATIVE_TREAD: 0.37,
    EVAPORITE_TREAD: 0.33,
    "mojave gravelly sand": 0.51,
    "mojave footpath": 0.64,
    "mojave unpaved road": 0.64,
    "sonoran gravelly soil": 0.78,
    "sonoran footpath": 0.62,
    SCORIA_GROUND: 0.78,
    SCORIA_TREAD: 0.38,
    BASALT_GROUND: 1.28,
    BASALT_TREAD: 0.43,
    LAVA_BLOCK: 0.62,
}
SURFACE_RELIEF.update({
    mixed: SURFACE_RELIEF[base]
    for base, mixed in MANGROVE_FLOOR_SURFACES.items()
    if base in SURFACE_RELIEF
})
SIZE = 512


SURFACE_DETAIL = {
    **{name: recipe.detail for name, recipe in PLANT_MATERIALS.items() if recipe.detail is not None},
    "road": "asphalt",
    "pavement paint": "pavement paint",
    PAVEMENT_MARGIN: "asphalt",
    OCHRE_PAVEMENT_MARGIN: "asphalt",
    SALT_ROAD: SALT_ROAD,
    PALE_GRAVEL: FINE_GRAVEL,
    LOOSE_GRAVEL: "gravelly soil",
    SAND_ACCESS: TREAD_DETAIL,
    "paving": "stone",
    "non-slip steel plate": "non-slip steel plate",
    "bridge deck": "concrete",
    "bridge structural concrete": "concrete",
    "bridge limestone": "limestone ashlar",
    "balustrade limestone": "concrete",
    "retaining wall": "concrete",
    "bank sandstone": SANDSTONE_DETAIL,
    "bank sandstone ochre": SANDSTONE_DETAIL,
    "bank plinth": "concrete",
    "bank concrete": "concrete",
    "bank timber": "bank timber",
    "bank timber pile": "bank timber pile",
    "bank coping": "cut limestone",
    "arch sandstone": SANDSTONE_DETAIL,
    "vault brick": "vault brick",
    "tunnel concrete": "concrete",
    "station terrazzo": "terrazzo",
    "platform tactile": "tactile pavers",
    "crossing tactile": "tactile pavers",
    "sidewalk": "sidewalk concrete",
    "rail ballast": "rail ballast",
    "rail sleeper": "concrete",
    "tram slab": "concrete",
    "stair limestone": "concrete",
    "foundation": "concrete",
    "portal stone": "concrete",
    "window sill": "concrete",
    "ground": "soil",
    OCHRE_CLAY_LOAM_SURFACE: OCHRE_CLAY_LOAM_SURFACE,
    OCHRE_ROADSIDE: OCHRE_CLAY_LOAM_SURFACE,
    OCHRE_AGGREGATE: "compacted road",
    WEATHERED_CLAY_ROCK: "soil",
    "regional soil": "soil",
    CHANNEL_BANK: "soil",
    "sand": SAND_DETAIL,
    SAND_WEAR_MATERIALS["sand"]: SAND_DETAIL,
    **{SAND_WEAR_MATERIALS[p.sand]: p.detail for p in SAND_PROFILES.values()},
    NATIVE_ROAD: "soil",
    NATIVE_TREAD: "soil",
    EVAPORITE_GROUND: EVAPORITE_GROUND,
    EVAPORITE_ROAD: EVAPORITE_GROUND,
    EVAPORITE_PATH: EVAPORITE_GROUND,
    EVAPORITE_TREAD: EVAPORITE_GROUND,
    MANGROVE_SEDIMENT: MANGROVE_SEDIMENT,
    "dry savanna soil": "sandy clay loam",
    "patagonian gravel soil": "gravelly soil",
    "patagonian footpath": "gravelly soil",
    BED_MATERIAL: BED_MATERIAL,
    MICRITE_SURFACE: MICRITE_SURFACE,
    **dict.fromkeys(MINERAL_BED_BLENDS, BED_MATERIAL),
    EVAPORITE_MAT_BED: BED_MATERIAL,
    EVAPORITE_MAT: EVAPORITE_MAT,
    SHINGLE_BED: BED_MATERIAL,
    WET_SHINGLE: SHINGLE,
    MATTE_BED: BED_MATERIAL,
    DEAD_MATTE: DEAD_MATTE,
    **dict.fromkeys(SAND_BED_BLENDS, BED_MATERIAL),
    **{
        SAND_BED_BLENDS[SAND_BED_MATERIALS[p.sand]]: p.detail
        for p in SAND_PROFILES.values()
        if p.wet is not None
    },
    "submerged mixed bed": BED_MATERIAL,
    "submerged bedrock": "granodiorite",
    REEF_BED_MATERIAL: BED_MATERIAL,
    REEF_STONE_MATERIAL: REEF_STONE_MATERIAL,
    CARBONATE_REEF_BED: BED_MATERIAL,
    CARBONATE_REEF_STONE: REEF_STONE_MATERIAL,
    LAGOON_BED: BED_MATERIAL,
    LAGOON_HARDGROUND: REEF_STONE_MATERIAL,
    "mojave gravelly sand": "gravelly soil",
    "mojave footpath": "compacted",
    "sonoran gravelly soil": "sonoran gravelly soil",
    "sonoran footpath": "sonoran footpath",
    "granodiorite rock": "granodiorite",
    LAKESHORE_FILM_ROCK: "granodiorite",
    COASTAL_GRANITE: "granodiorite",
    SHEETED_GRANITE: "granodiorite",
    GRANITE_LICHEN: "granodiorite",
    TIDAL_GRANITE: "granodiorite",
    SEPTARIAN_RIND: SEPTARIAN_RIND,
    SEPTARIAN_JOINT: SEPTARIAN_RIND,
    "glacial granodiorite block": "granodiorite",
    RAVINE_GRANITE: "granodiorite",
    WEATHERED_GRANITE: "granodiorite",
    GLACIATED_GRANITE_SURFACE: GLACIATED_GRANITE_SURFACE,
    GRANITIC_GRUS_SURFACE: GRANITIC_GRUS_SURFACE,
    VERGE_STONE: VERGE_STONE,
    "bare rock": BEDROCK_DETAIL,
    "scree": SCREE_DETAIL,
    SCREE_CLAST: "granodiorite",
    MORAINE_GRAVEL: SCREE_DETAIL,
    MORAINE_CLAST: "granodiorite",
    SHINGLE: SHINGLE,
    SCHIST: SCHIST,
    SHINGLE_CLAST: "granodiorite",
    SCORIA_GROUND: VOLCANIC_GRAVEL_DETAIL,
    SCORIA_TREAD: VOLCANIC_GRAVEL_DETAIL,
    PAHOEHOE_GROUND: PAHOEHOE_DETAIL,
    BASALT_GROUND: VOLCANIC_GRAVEL_DETAIL,
    BASALT_TREAD: VOLCANIC_GRAVEL_DETAIL,
    BASALT_BANK: BASALT_BANK,
    STONE_COVER: STONE_COVER,
    CLAST_COVER: CLAST_COVER,
    CRUST_COVER: CRUST_COVER,
    ROCK_COLONIES: ROCK_COLONIES,
    WALL_WATERLINE_FILM: WALL_WATERLINE_FILM,
    MOSS_MAT: MOSS_MAT,
    BARK_MOSS: MOSS_MAT,
    BANK_MOSS: MOSS_MAT,
    LAVA_BLOCK: "granodiorite",
    LIMESTONE_GLADES: LIMESTONE_GLADES,
    SANDSTONE_DETAIL: SANDSTONE_DETAIL,
    SERRA_SANDSTONE_DETAIL: SERRA_SANDSTONE_DETAIL,
    WADI_SANDSTONE_DETAIL: WADI_SANDSTONE_DETAIL,
    PARACAS_AMBO_DETAIL: PARACAS_AMBO_DETAIL,
    PARACAS_YUMAQUE_DETAIL: PARACAS_YUMAQUE_DETAIL,
    WADI_REGOLITH: "soil",
    SANDSTONE_BLOCK: FRACTURED_SANDSTONE_DETAIL,
    QUARTZ_TREAD: QUARTZ_TREAD,
    PENINSULA_SANDSTONE_DETAIL: PENINSULA_SANDSTONE_DETAIL,
    TAMALA_DETAIL: TAMALA_DETAIL,
    TUMBLAGOODA_DETAIL: TUMBLAGOODA_DETAIL,
    FRONT_RANGE_SANDSTONE_DETAIL: FRONT_RANGE_SANDSTONE_DETAIL,
    PALE_QUARTZ_DETAIL: PALE_QUARTZ_DETAIL,
    KORBOUS_SANDSTONE_BLOCK: KORBOUS_FRACTURE_DETAIL,
    WADI_SANDSTONE_BLOCK: WADI_FRACTURE_DETAIL,
    "submerged rock": "granodiorite",
    "periphyton": "periphyton",
    "summit granite": "summit granite",
    "forest floor": LEAF_LITTER_DETAIL,
    NEEDLE_FLOOR: LEAF_LITTER_DETAIL,
    NEEDLE_LITTER: NEEDLE_LITTER,
    NEEDLE_TRAIL: "compacted",
    BOREAL_MOSS_FLOOR: LEAF_LITTER_DETAIL,
    CYPRESS_LITTER: CYPRESS_LITTER,
    FOREST_ROADSIDE: LEAF_LITTER_DETAIL,
    ROADSIDE_AGGREGATE: ROADSIDE_AGGREGATE,
    "alpine heath leaves": "leaf",
    "alpine myrtle leaves": "leaf",
    "birch forest floor": "birch forest floor",
    "wetland": "soil",
    DRY_CLAY: DRY_CLAY,
    SALT_CRUST: SALT_CRUST,
    SALT_TREAD: SALT_TREAD,
    "regional wood": CANOPY_DETAIL,
    MAQUIS_COVER: CANOPY_DETAIL,
    MAQUIS_FLOOR: "meadow",
    "needle crown": CROWN_DETAIL,
    "grass": "grass",
    GRASS_BANK: "grass",
    "mangrove margin": "grass",
    "meadow": MEADOW_DETAIL,
    "green crop": "grass",
    "dry crop": "meadow",
    "field soil": "soil",
    "vineyard": "grass",
    "orchard": "grass",
    "unpaved path": "compacted",
    CLAY_FOOTPATH: "compacted",
    OBSERVED_GRAVEL_TRAIL: "compacted",
    **dict.fromkeys(ROCKY_TRAIL_SURFACES.values(), ROCKY_FOOTPATH),
    FINE_GRAVEL: FINE_GRAVEL,
    **dict.fromkeys(TRAIL_BLEND_TARGETS, "compacted"),
    **dict.fromkeys(DUNE_TRAIL_SHOULDERS.values(), "compacted"),
    "birch forest footpath": "birch forest footpath",
    "unpaved road": "compacted road",
    "savanna unpaved road": "compacted road",
    "patagonian unpaved road": "compacted road",
    "mojave unpaved road": "compacted road",
    **{profile.sand: profile.detail for profile in SAND_PROFILES.values()},
    **dict.fromkeys(SAND_EROSION_BLENDS.values(), TREAD_DETAIL),
    **{profile.tread: profile.tread_detail for profile in SAND_PROFILES.values()},
    **{
        profile.tread_margin: profile.tread_detail
        for profile in SAND_PROFILES.values()
        if profile.tread_transition_width
    },
    "wall": "plaster",
    "street base": "plaster",
    "roof ballast": "gravelly soil",
    "roof terrace": "stone",
    "street trim": "concrete",
    "oak bark": "oak bark",
    "beech bark": "beech bark",
    "borneo broadleaf bark": "beech bark",
    GUINEAN_BARK: GUINEAN_BARK,
    "chestnut bark": "chestnut bark",
    "foliage": "leaf",
    ROCK_FERN: "leaf",
    "woodland low leaves": "leaf",
    DRY_GROUND_FORB: "leaf",
    CURED_GROUND_FORB: "leaf",
    "weir overflow": "weir overflow",
}
for soil, road in DRY_ROAD_MATERIALS.items():
    tread = DRY_TREAD_MATERIALS[road]
    SURFACE_DETAIL[road] = SURFACE_DETAIL[tread] = SURFACE_DETAIL[soil]
    relief = SURFACE_RELIEF.get(soil, 1.0)
    SURFACE_RELIEF[road] = relief
    SURFACE_RELIEF[tread] = 0.37 * relief
for mixed, base in (VOLCANIC_BASES | SLAB_LAVA_BASES).items():
    if base in SURFACE_DETAIL:
        SURFACE_DETAIL[mixed] = SURFACE_DETAIL[base]
    if base in SURFACE_RELIEF:
        SURFACE_RELIEF[mixed] = SURFACE_RELIEF[base]
SURFACE_DETAIL.update(
    {
        mixed: SURFACE_DETAIL[base]
        for base, mixed in (MAQUIS_SURFACES | MAQUIS_FLOORS).items()
        if base in SURFACE_DETAIL
    }
)
SURFACE_DETAIL.update(
    {
        mixed: SURFACE_DETAIL[base]
        for _, surfaces in SANDSTONE_RECIPES.values()
        for base, mixed in surfaces.items()
        if base in SURFACE_DETAIL
    }
)
SURFACE_DETAIL.update(
    {
        mixed: SURFACE_DETAIL[base]
        for mixed, base in (
            SAND_PARENT_BASES | SAND_VEGETATION_BASES | MINERAL_BASES | COASTAL_GRANITE_BASES
        ).items()
        if base in SURFACE_DETAIL
    }
)
SURFACE_DETAIL.update(
    {
        mixed: SURFACE_DETAIL[base]
        for base, mixed in EVAPORITE_SURFACES.items()
        if base in SURFACE_DETAIL
    }
)
SURFACE_DETAIL.update(
    {
        mixed: SURFACE_DETAIL[base]
        for base, mixed in (GLADE_SURFACES | CYPRESS_FLOOR_SURFACES | MANGROVE_FLOOR_SURFACES).items()
        if base in SURFACE_DETAIL
    }
)
SURFACE_DETAIL.update(
    {
        mixed: SURFACE_DETAIL[base]
        for surfaces in (SCREE_SURFACES, MORAINE_SURFACES, SHINGLE_SURFACES, SCHIST_SURFACES)
        for base, mixed in surfaces.items()
        if base in SURFACE_DETAIL
    }
)


SURFACE_DETAIL.update(
    {
        mixed: SURFACE_DETAIL[base]
        for mixed, base in (BASALT_BANK_BASES | STONE_BLEND_BASES).items()
        if base in SURFACE_DETAIL
    }
)


@lru_cache(maxsize=128)
def _wrap_response(size, sigma):
    # Transform the same truncated, periodic kernel, including overlapping tails.
    impulse = np.zeros(size)
    impulse[0] = 1
    if sigma > 1e-15:
        impulse = gaussian_filter1d(impulse, sigma, mode="wrap")
    # The packed real transform stores DC once, then real and imaginary
    # components in pairs. An even-length final Nyquist bin occurs once.
    return fft(impulse, workers=1).real[(np.arange(size) + 1) // 2]


def noise(rng, scale):
    signal = rng.standard_normal((SIZE, SIZE))
    sy, sx = (scale, scale) if np.isscalar(scale) else scale
    # Short kernels cost less than a transform pair on the 512-square tiles.
    if sy + sx < 2:
        gaussian_filter(signal, scale, mode="wrap", output=signal)
    else:
        # Symmetric kernels have real responses. Both packed components
        # receive the same weight, so both axes can reuse the input storage.
        spectrum = fftpack.rfft(signal, axis=1, overwrite_x=True)
        spectrum = fftpack.rfft(spectrum, axis=0, overwrite_x=True)
        spectrum *= _wrap_response(SIZE, sy)[:, None]
        spectrum *= _wrap_response(SIZE, sx)
        spectrum = fftpack.irfft(spectrum, axis=0, overwrite_x=True)
        signal = fftpack.irfft(spectrum, axis=1, overwrite_x=True)
    signal /= signal.std()
    return np.clip(signal, -3, 3, out=signal)


def soil_aggregate_relief(rng, grain):
    """Metre heights from irregular clods within broader deposited patches."""
    pitch_m = DETAIL_SPAN_M / SIZE
    clod_field = noise(rng, 0.014 / pitch_m)
    deposits = np.tanh(0.83 * noise(rng, 0.063 / pitch_m))
    clods = np.maximum(np.tanh(0.79 * clod_field + 0.24 * grain) + 0.15, 0) ** 2
    return 0.0080 * (0.78 + 0.22 * deposits) * clods + 0.0050 * deposits


def detail_scale(name):
    return DETAIL_SCALES.get(name, (DETAIL_SPAN_M, MACRO_SPAN_M, HEIGHT_SPAN_M))


def surface_detail_scale(detail, material):
    fine, broad, height = detail_scale(detail)
    return fine, broad, height * SURFACE_RELIEF.get(material, 1.0)


def surface_detail_tint(detail, material):
    return DETAIL_TINTS.get(material, DETAIL_TINTS.get(detail))


def detail_response(detail, roughness):
    finish = MINERAL_FINISHES.get(detail)
    return finish.response(roughness) if finish is not None else (1.68, 0.64, 0.0, 0.0)


def masonry_bond(rng, grain, rows_per_tile, columns_per_tile, *, joint_scale=1.0):
    y, x = np.indices((SIZE, SIZE), dtype=np.float32)
    y *= rows_per_tile / SIZE
    x *= columns_per_tile / SIZE
    y += 0.042 * noise(rng, 10)
    rows = np.floor(y).astype(int) % rows_per_tile
    row_shift = rng.uniform(-0.12, 0.12, rows_per_tile)
    x += 0.5 * (rows & 1) + row_shift[rows] + 0.055 * noise(rng, 9)
    ix, iy = np.floor(x).astype(int), np.floor(y).astype(int)
    edge = np.minimum.reduce([x - ix, y - iy, 1 - x + ix, 1 - y + iy])
    face = np.clip((edge - 0.025 * joint_scale) / (0.05 * joint_scale), 0, 1)
    stones = rng.uniform(-1, 1, (rows_per_tile, columns_per_tile))[
        iy % rows_per_tile, ix % columns_per_tile
    ]
    return (
        0.68 + (0.30 + 0.09 * stones) * face + 0.035 * grain,
        0.90 - (0.15 + 0.035 * stones) * face + 0.025 * grain,
        (0.0032 + 0.0010 * stones) * face + 0.0004 * grain,
    )


def _scar_profile(distance_squared):
    # The curved rim and bud occupy only a fraction of their common box.
    # Skip exponentials that would underflow even in float64.
    return np.exp(-distance_squared, out=np.zeros_like(distance_squared), where=distance_squared < 28**2)


def beech_scars(rng):
    axis = np.arange(SIZE, dtype=np.float32)
    scars = np.zeros((SIZE, SIZE))
    centres = rng.uniform(0, SIZE, (30, 2))
    dimensions = rng.uniform((4, 1.3), (17, 3.1), centres.shape)
    for centre, (width, rise) in zip(centres, dimensions, strict=True):
        across = ((axis - centre[0] + SIZE / 2) % SIZE - SIZE / 2) / width
        along = ((axis - centre[1] + SIZE / 2) % SIZE - SIZE / 2) / rise
        # exp(-28²) underflows in float64. Include both the curved rim
        # and the separate bud, including copies crossing the tile edges.
        rows = np.flatnonzero(along >= -29.)
        x2 = across**2
        cols = np.flatnonzero((1.2 * x2 <= along.max() + 28.) | (4.8 * x2 <= 28**2))
        x2 = x2[cols]
        y = along[rows, None]
        lower_rim = _scar_profile((y - 1.2 * x2) ** 2 + 1.6 * x2)
        bud = _scar_profile((y + 0.8) ** 2 + 4.8 * x2)
        active = np.ix_(rows, cols)
        scars[active] = np.maximum(scars[active], 0.72 * lower_rim + 0.44 * bud)
    return scars


def aeolian_sand(rng, fine, grain, tread, *, ripple_strength=1.0):
    y, x = np.indices((SIZE, SIZE), dtype=np.float32)
    warp = 1.7 * noise(rng, (49, 27)) + 0.62 * noise(rng, 11)
    phase = 2 * np.pi * (11 * y + 3 * x) / SIZE + warp
    offset = 2 * np.pi * (2 * y - x) / SIZE + 0.75 * noise(rng, 17)
    mixing = np.clip(0.52 + 0.33 * noise(rng, (27, 43)), 0, 1)
    # Similar wavelengths meet to form joined and interrupted crests.
    wave = (1 - mixing) * np.sin(phase) + mixing * np.sin(phase + offset)
    crests = wave + 0.32 * (wave**2 - 0.5)
    deposited = np.tanh(0.76 * noise(rng, (22, 33)) + 0.45 * noise(rng, 7))
    relief = ripple_strength * crests * (0.72 + 0.27 * deposited)
    drift = np.tanh(0.78 * noise(rng, (12, 21)) + 0.45 * noise(rng, 5))
    macro = 0.5 + 0.15 * drift
    if tread:
        depressions = np.clip(-noise(rng, (12, 6)) - 0.23, 0, 1.8)
        relief = 0.24 * relief - 0.88 * depressions
    tint = 0.98 + 0.028 * grain + 0.046 * relief + 0.035 * drift
    roughness = (0.88 if tread else 0.91) + 0.019 * grain + 0.014 * drift
    height = 0.0041 * relief + 0.00031 * fine + 0.00022 * grain
    return tint, roughness, height, macro


def beach_sand(rng, fine, grain, tread):
    sorted_grains = np.tanh(0.76 * noise(rng, 10.5) + 0.37 * noise(rng, 22))
    shell = np.maximum(grain + 0.55 * sorted_grains - 1.25, 0)
    mineral = np.maximum(-fine - 0.58 * sorted_grains - 1.40, 0)
    tint = 0.98 + 0.058 * sorted_grains + 0.095 * shell - 0.084 * mineral
    roughness = (0.86 if tread else 0.92) + 0.020 * grain - 0.023 * shell
    height = 0.0011 * sorted_grains + 0.00031 * fine + 0.00022 * grain
    if tread:
        height *= 0.44
    broad = np.tanh(0.71 * noise(rng, 26.7) + 0.41 * noise(rng, 61.2))
    return tint, roughness, height, 0.52 + 0.15 * broad


def birch_ground(rng, fine, grain, tread):
    # The ground projection maps rows to east, which the geographic frame
    # compresses at Scandinavian birch forest latitudes.
    cover = noise(rng, (18.0, 7.4))
    aggregate = noise(rng, (5.9, 2.4))
    macro = 0.5 + 0.16 * noise(rng, (29.0, 12.0))
    if tread:
        grit = np.clip(0.85 * aggregate + 0.29 * fine - 0.79, 0, 1.6)
        tint = 0.94 + 0.12 * grit + 0.046 * cover + 0.045 * grain
        roughness = 0.90 - 0.046 * grit + 0.021 * cover
        height = 0.0048 * grit + 0.00065 * fine + 0.0010 * cover
    else:
        moss = np.clip(0.44 + 0.28 * cover + 0.095 * aggregate, 0, 1)
        litter = np.clip(0.58 + 0.24 * aggregate - 0.63 * moss, 0, 1)
        tint = 0.79 + 0.35 * moss + 0.093 * fine - 0.115 * litter
        roughness = 0.79 + 0.095 * litter + 0.12 * moss
        height = 0.0034 * moss + 0.0019 * litter + 0.00060 * grain
    return tint, roughness, height, macro


def desert_gravel(rng, fine, grain, tread):
    bed = np.tanh(0.71 * noise(rng, (17.5, 15.0)) + 0.31 * noise(rng, 37))
    chips = np.clip(0.86 * noise(rng, 2.85) + 0.24 * grain - 0.78, 0, 1.65)
    chips *= np.clip((0.24 if tread else 0.68) + 0.27 * bed, 0.03, 1)
    fines = np.tanh(0.61 * grain + 0.20 * bed)
    tint = 0.98 + 0.064 * bed + 0.040 * fines - 0.25 * chips
    roughness = 0.90 - 0.065 * chips + 0.017 * fines
    height = 0.0090 * chips + 0.00060 * fines + 0.00036 * fine
    macro = 0.5 + 0.14 * noise(rng, 14.5)
    return tint, roughness, height, macro


def angular_chips(rng, cells, *, rounded=False):
    axis = (np.arange(SIZE, dtype=np.float32) + 0.5) * (cells / SIZE)
    cell = np.floor(axis).astype(np.intp)
    offsets = rng.uniform(0.10, 0.90, (2, cells, cells)).astype(np.float32)
    chips = rng.uniform(0.0, 1.0, (5, cells, cells)).astype(np.float32)
    # Include a halo of periodic copies, with centres in unwrapped coordinates.
    keys = np.arange(-1, cells + 1)
    wrapped = keys % cells
    ids = wrapped[:, None] * cells + wrapped
    cy = (keys[:, None] + offsets[0].take(ids)).ravel()
    cx = (keys + offsets[1].take(ids)).ravel()
    owner = np.empty((SIZE, SIZE), dtype=np.intp)
    gap = np.empty((SIZE, SIZE))
    # Keep the nine distance comparisons local and preserve the first site on ties.
    for start in range(0, SIZE, 32):
        block = slice(start, start + 32)
        base = cell[block, None] * (cells + 2) + cell
        nearest = second = np.inf
        best = 0
        for dy, dx in np.ndindex(3, 3):
            index = base + dy * (cells + 2) + dx
            v = axis[block, None] - cy.take(index)
            u = axis - cx.take(index)
            distance = u * u + v * v
            best = np.where(distance < nearest, index, best)
            second = np.minimum(second, np.maximum(nearest, distance))
            nearest = np.minimum(nearest, distance)
        owner[block] = best
        gap[block] = second - nearest
    axis_y = (axis[:, None] - cy.take(owner)).astype(np.float32)
    axis_x = (axis - cx.take(owner)).astype(np.float32)
    owner = ids.take(owner)
    value, relief, direction, size, tilt = chips.reshape(5, -1)[:, owner]
    bevel = np.clip((gap - 0.028) / 0.23, 0, 1)
    phase = direction * (2 * np.pi)
    face = np.cos(phase) * axis_x + np.sin(phase) * axis_y
    facet = np.abs(np.sin(phase) * axis_x - np.cos(phase) * axis_y)
    if rounded:
        hull = np.hypot(face, (1.05 + 0.55 * tilt) * facet)
    else:
        hull = np.maximum.reduce((abs(face), facet, 0.76 * (abs(face) + facet)))
    outline = np.clip((0.33 + 0.31 * size - hull) / 0.18, 0, 1)
    bevel = np.minimum(bevel, outline)
    bevel = bevel * bevel * (3 - 2 * bevel)
    return bevel, value, relief, tilt, face, facet


def crushed_ballast(rng, grain, patches):
    cells = round(DETAIL_SPAN_M / BALLAST_CHIP_SPACING_M)
    bevel, value, relief, tilt, face, facet = angular_chips(rng, cells)
    tint = 0.55 + (0.26 + 0.50 * value) * bevel + 0.055 * grain
    roughness = 0.97 - (0.025 + 0.07 * value) * bevel + 0.02 * grain
    height = bevel * (0.006 + 0.008 * relief + 0.004 * tilt * face - 0.004 * facet)
    return tint, roughness, height + 0.00028 * grain, 0.5 + 0.18 * patches


def compacted_gravel(rng, grain, patches):
    chips, colour, relief, tilt, face, _ = angular_chips(rng, 153)
    fines = np.tanh(0.73 * grain + 0.34 * patches)
    pitch_m = DETAIL_SPAN_M / SIZE
    packing = np.tanh(
        0.68 * noise(rng, 0.055 / pitch_m) + 0.39 * noise(rng, 0.18 / pitch_m)
    )
    chips *= np.clip(0.69 + 0.25 * packing + 0.08 * patches, 0.25, 1)
    tint = 0.86 + 0.14 * packing + 0.085 * fines + (0.10 + 0.42 * colour) * chips
    roughness = 0.91 + 0.022 * fines - 0.085 * chips
    height = chips * (0.0016 + 0.0028 * relief + 0.001 * tilt * face)
    height += 0.0017 * packing + 0.00038 * fines
    return tint, roughness, height, 0.50 + 0.13 * np.tanh(patches)


def shore_shingle(rng, grain, patches):
    pebbles, colour, _, _, _, _ = angular_chips(rng, 69, rounded=True)
    grit, grit_colour, _, _, _, _ = angular_chips(rng, 141, rounded=True)
    sorting = np.tanh(0.85 * noise(rng, 22) + 0.37 * patches)
    grit *= 1 - pebbles
    fines = np.tanh(grain)
    tint = 0.71 + 0.088 * sorting + 0.034 * fines
    tint += pebbles * (0.06 + 0.51 * colour) + grit * (0.05 + 0.31 * grit_colour)
    roughness = 0.93 - 0.091 * pebbles - 0.047 * grit
    height = pebbles * (0.004 + 0.009 * pebbles) + grit * 0.0034 + 0.00043 * fines
    return tint, roughness, height, 0.51 + 0.14 * sorting


def foliated_schist(rng, fine, grain, patches):
    axis = (np.arange(SIZE, dtype="f4") + 0.5) / SIZE
    distorted = 11 * axis[:, None] + 0.68 * np.sin(2 * np.pi * axis)[None, :]
    distorted = distorted + 0.76 * noise(rng, (8, 21))
    seams = np.exp(-5.8 * abs(np.sin(np.pi * distorted)))
    flakes = np.tanh(0.72 * noise(rng, (1.3, 5.0)) + 0.31 * grain)
    veins = np.exp(-12 * abs(np.sin(np.pi * (distorted / 3 + 0.66 * patches))))
    quartz = veins * np.clip(0.42 + 0.44 * noise(rng, (8, 21)), 0, 1)
    tint = 0.94 - 0.34 * seams + 0.16 * flakes + 0.73 * quartz + 0.028 * fine
    roughness = 0.79 + 0.13 * seams - 0.11 * quartz + 0.036 * flakes
    height = -0.0048 * seams + 0.0024 * flakes + 0.0019 * quartz + 0.00045 * fine
    return tint, roughness, height, 0.5 + 0.14 * np.tanh(patches)


def rocky_footpath(rng, fine, grain, patches):
    clasts, colour, relief, tilt, face, facet = angular_chips(rng, 31)
    grit, grit_colour, grit_relief, *_ = angular_chips(rng, 101)
    fines = np.tanh(0.65 * grain + 0.32 * fine)
    deposits = np.tanh(0.74 * noise(rng, 13) + 0.42 * patches)
    clasts *= np.clip(3.8 * (relief + 0.40 * deposits - 0.57), 0, 1)
    grit *= np.clip(0.34 + 0.25 * deposits, 0.08, 0.65) * (1 - clasts)
    tint = 0.80 + 0.088 * fines + 0.11 * deposits
    tint += clasts * (0.33 + 0.51 * colour) + grit * (0.25 + 0.25 * grit_colour)
    roughness = 0.90 + 0.022 * fines + 0.040 * deposits - 0.07 * clasts
    height = clasts * (0.007 + 0.011 * relief + 0.005 * tilt * face - 0.004 * facet)
    height += grit * (0.001 + 0.005 * grit_relief) + 0.0014 * deposits + 0.00044 * fines
    return tint, roughness, height, 0.50 + 0.21 * deposits


def gravelly_clay_loam(rng, fine, grain, patches):
    chips, brightness, relief, tilt, face, _ = angular_chips(rng, 34)
    grit, grit_brightness, grit_relief, *_ = angular_chips(rng, 104)
    deposits = np.tanh(0.74 * noise(rng, 19) + 0.52 * patches)
    chips *= np.clip(3.6 * (relief + 0.26 * deposits - 0.64), 0, 1)
    grit *= np.clip(0.34 + 0.20 * deposits, 0.1, 0.63) * (1 - chips)
    clods = soil_aggregate_relief(rng, grain)
    tint = 0.94 + 0.15 * deposits + 0.04 * fine + 7 * clods
    tint += chips * (0.21 + 0.65 * brightness) + grit * (0.09 + 0.38 * grit_brightness)
    roughness = 0.93 + 0.022 * deposits - 0.085 * chips - 0.043 * grit
    height = 0.42 * clods + chips * (0.0035 + 0.006 * relief + 0.003 * tilt * face)
    height += grit * (0.0005 + 0.0016 * grit_relief) + 0.00018 * fine
    # Ease sub-gravel peaks over about 3 mm while preserving the larger clasts.
    height = gaussian_filter(height, 0.65, mode="wrap")
    return tint, roughness, height, 0.50 + 0.21 * deposits


def scree_gravel(rng, fine, grain, patches):
    coarse, coarse_colour, relief, tilt, face, facet = angular_chips(rng, 49)
    chips, chip_colour, chip_relief, *_ = angular_chips(rng, 89)
    grit, grit_colour, grit_relief, *_ = angular_chips(rng, 153)
    sorting = np.tanh(1.02 * noise(rng, 27) + 0.58 * noise(rng, (10, 33)))
    # Let angular shards taper along their long axis in the coarsest fraction.
    shard_edge = np.maximum(0.70 * np.abs(face), 1.47 * facet + 0.24 * face)
    shard = np.clip((0.36 + 0.16 * tilt - shard_edge) / 0.085, 0, 1)
    coarse *= shard * shard * (3 - 2 * shard)
    coarse *= np.clip((relief + 0.58 * sorting - 0.53) * 2.7, 0, 1)
    chips *= np.clip(0.46 + 0.31 * patches + 0.17 * sorting, 0, 1) * (1 - coarse)
    grit *= (0.27 + 0.17 * sorting) * (1 - coarse - chips)

    fines = np.tanh(0.64 * grain + 0.37 * fine)
    tint = 0.89 + 0.09 * sorting + 0.064 * fines
    tint += coarse * (0.08 + 0.49 * coarse_colour)
    tint += chips * (0.05 + 0.30 * chip_colour) + grit * (0.03 + 0.20 * grit_colour)
    roughness = 0.96 + 0.018 * fines - 0.09 * coarse - 0.047 * chips
    height = coarse * (0.010 + 0.013 * relief + 0.011 * tilt * face - 0.010 * facet)
    height += chips * (0.003 + 0.006 * chip_relief)
    height += grit * (0.001 + 0.003 * grit_relief) + 0.00071 * fines
    macro = 0.50 + 0.14 * sorting + 0.08 * noise(rng, 23)
    return tint, roughness, height, macro


def volcanic_gravel(rng, fine, grain, patches):
    chips, pigment, relief, tilt, face, facet = angular_chips(rng, 61)
    grit, grit_pigment, grit_relief, *_ = angular_chips(rng, 143)
    drifts = np.tanh(0.56 * noise(rng, 34) + 0.36 * patches)
    coarse = np.clip((relief + 0.32 * drifts - 0.29) * 2.1, 0, 1)
    chips *= coarse
    grit *= (0.54 + 0.20 * drifts) * (1 - chips)
    tint = 0.89 + 0.16 * drifts + 0.06 * grain
    tint += chips * (0.43 * pigment - 0.24) + grit * (0.24 * grit_pigment - 0.11)
    roughness = 0.93 + 0.025 * drifts - 0.034 * chips - 0.020 * grit
    height = chips * (0.004 + 0.013 * relief + 0.006 * tilt * face - 0.003 * facet)
    height += grit * (0.0012 + 0.0037 * grit_relief) + 0.00075 * fine
    macro = 0.50 + 0.15 * noise(rng, (19, 23))
    return tint, roughness, height, macro


def stone_colonies(rng, fine, grain, joints=0.0, relief=0.0):
    moss_signal = (
        0.61 * noise(rng, 30) + 0.28 * noise(rng, 8) + 0.19 * joints - 0.11 * relief
    )
    moss = np.clip((moss_signal - 0.61) / 0.78, 0, 1)
    colony = 0.62 * noise(rng, 10) + 0.32 * noise(rng, 22) + 0.13 * grain
    lichen = np.clip((colony - 0.49) / 0.24, 0, 1) * (1 - 0.88 * moss)
    areoles = np.clip(0.61 + 0.22 * noise(rng, 1.6) + 0.12 * fine, 0.13, 1)
    shoots = np.clip(0.51 + 0.28 * noise(rng, 2.1) + 0.09 * fine, 0, 1)
    height = 0.028 * moss**1.4 + 0.0055 * moss * shoots + 0.0011 * lichen * areoles
    return moss, lichen, areoles, shoots, height


def _runoff_columns(x, centre, width, drift):
    # Beyond eleven widths even the widest stroke rounds to zero in
    # float32. Include the whole drift and both sides of the tile seam.
    distance = np.abs(x - centre)
    return np.flatnonzero(np.minimum(distance, RUNOFF_WIDTH_M - distance) <= 11 * width + drift)


def wall_runoff():
    """Bake irregular, gravity-aligned mineral streaks fading below the crest."""
    rng = np.random.default_rng(0x5CB721)
    x = (np.arange(SIZE) + 0.5) * RUNOFF_WIDTH_M / SIZE
    rows = (np.arange(SIZE)[:, None] + 0.5) * RUNOFF_DROP_M / SIZE
    stain = np.zeros((SIZE, SIZE))
    for _ in range(38):
        centre = rng.uniform(0, RUNOFF_WIDTH_M)
        width = rng.uniform(0.045, 0.21)
        length = rng.uniform(0.25, 4.4)
        drop = rows[:np.searchsorted(rows[:, 0], length)]
        darkness = rng.uniform(0.15, 0.88)
        drift = rng.uniform(0.008, 0.075)
        wander = drift * np.sin(drop * 1.8 + rng.uniform(0, 6.28))
        cols = _runoff_columns(x, centre, width, drift)
        offset = (x[cols] - centre + wander + RUNOFF_WIDTH_M / 2) % RUNOFF_WIDTH_M
        offset -= RUNOFF_WIDTH_M / 2
        taper = width * np.clip(1.1 - 0.67 * drop / length, 0.30, 1)
        reach = np.clip((length - drop) / (0.16 + 0.26 * length), 0, 1)
        stroke = np.exp(-((offset / taper) ** 2))
        # Broad wet patches at the lip narrow into isolated trickles.
        # Short runs lose their sediment sooner than sustained flows.
        wash = np.exp(-2.6 * drop / length)
        channel = stroke ** 5 * np.exp(-1.4 * drop / length)
        deposit = darkness * reach * (0.68 * stroke * wash + 0.32 * channel)
        band = stain[:len(drop)]
        band[:, cols] = np.maximum(band[:, cols], deposit)
    grain = np.clip(0.88 + 0.15 * noise(rng, (15, 2.2)), 0.45, 1)
    return np.repeat((stain * grain).astype("f4")[..., None], 4, axis=-1)


def jointed_basalt(rng, fine, grain, patches):
    joints = weathered_joints(rng, fine, (((48, 11), 1.0), ((14, 37), 0.64)))
    relief = np.tanh(0.80 * noise(rng, (23, 39)) + 0.42 * noise(rng, 10))
    chips, _, chip_height, *_ = angular_chips(rng, 34)
    chips *= np.clip(0.29 + 0.55 * noise(rng, 14) + 0.34 * joints, 0, 1)
    moss, lichen, areoles, shoots, growth_height = stone_colonies(
        rng, fine, grain, joints, relief
    )
    pits = np.clip(-fine - 1.04, 0, 1.2)
    tint = 0.83 + 0.21 * relief + 0.09 * patches - 0.42 * joints
    tint += 1.12 * lichen * areoles + 0.32 * moss * shoots
    tint += 0.22 * chips - 0.09 * pits + 0.052 * grain
    roughness = 0.88 + 0.072 * lichen + 0.105 * moss + 0.067 * joints
    height = 0.029 * relief - 0.030 * joints + growth_height
    height += chips * (0.007 + 0.022 * chip_height) - 0.0034 * pits + 0.0014 * grain
    return tint, roughness, height, 0.04 + 0.93 * moss


def folded_lava(rng, fine, grain):
    """Cooled lobe skin with local arcs, small folds and recessed joints."""
    cells = 5
    lobe_span = DETAIL_SCALES[PAHOEHOE_DETAIL][0] / cells
    xy = (np.indices((SIZE, SIZE), dtype=np.float32) + 0.5) * (cells / SIZE)
    xy += 0.145 * np.array([noise(rng, 33), noise(rng, 40)])
    row, col = np.floor(xy).astype(np.intp)
    positions = rng.uniform(0.15, 0.85, (2, cells, cells))
    lobes = rng.random((5, cells, cells))
    nearest = np.full_like(fine, np.inf)
    second = nearest.copy()
    owner = np.zeros_like(row)
    across, along = np.zeros_like(fine), np.zeros_like(fine)
    for dy, dx in np.ndindex(3, 3):
        j, i = row + dy - 1, col + dx - 1
        key = j % cells, i % cells
        v = xy[0] - (j + positions[0][key])
        u = xy[1] - (i + positions[1][key])
        distance = u**2 + v**2
        closer = distance < nearest
        second = np.minimum(second, np.where(closer, nearest, distance))
        nearest = np.minimum(nearest, distance)
        owner[closer] = (key[0] * cells + key[1])[closer]
        across[closer], along[closer] = u[closer], v[closer]
    direction, wavelength, height, bending, weather = lobes.reshape(5, -1)[:, owner]
    sine, cosine = np.sin(2 * np.pi * direction), np.cos(2 * np.pi * direction)
    u, v = cosine * across + sine * along, -sine * across + cosine * along
    arc = lobe_span * (u + (0.34 + 1.10 * bending) * v**2 + 0.028 * noise(rng, 9))
    major = 2 * np.pi * arc / (0.052 + 0.049 * wavelength)
    minor = 2 * np.pi * arc / (0.026 + 0.012 * wavelength) + 0.5 * np.sin(major)
    edge = np.clip((second - nearest) / 0.18, 0, 1)
    fold_mask = edge * np.clip(0.42 + 0.49 * height + 0.30 * noise(rng, 28), 0, 1)
    rolls = (0.5 + 0.5 * np.cos(major)) ** 1.38
    cracks = np.exp(-((second - nearest) / 0.031) ** 2)
    joints = cracks * (0.4 + 0.6 * weather)
    slab = np.exp(-2.1 * nearest)
    relief = 0.031 * slab + fold_mask * (0.020 * rolls + 0.0021 * np.sin(minor))
    relief -= 0.012 * joints
    tint = 0.87 + 0.23 * weather + 0.14 * fold_mask * rolls - 0.31 * joints + 0.023 * grain
    roughness = 0.79 + 0.12 * weather - 0.12 * fold_mask * rolls + 0.07 * joints
    macro = 0.50 + 0.17 * np.tanh(0.65 * noise(rng, 29))
    return tint, roughness, relief + 0.00048 * fine, macro


def weathered_joints(rng, template, directions):
    joints = np.zeros_like(template)
    for direction, age in directions:
        trace = noise(rng, direction) + 0.14 * noise(rng, (6, 8))
        width = 0.16 + 0.11 * np.tanh(noise(rng, (19, 22)))
        erosion = np.clip(0.52 + 0.44 * noise(rng, (46, 29)), 0.0, 1.0)
        joints = np.maximum(joints, age * erosion * np.exp(-((trace / width) ** 2)))
    return joints


def exposed_bedrock(rng, fine, grain):
    """Interrupted partings, weathered faces and grain of unknown lithology."""
    joints = weathered_joints(rng, fine, (((37, 8), 1.0), ((10, 29), 0.74)))
    faces = np.tanh(0.66 * noise(rng, (24, 14)) + 0.30 * noise(rng, 9))
    patina = np.tanh(0.70 * noise(rng, (44, 20)) + 0.35 * noise(rng, 13))
    pits = np.clip(-fine - 0.95, 0, 1.6)
    tint = 1 + 0.23 * faces + 0.13 * patina - 0.49 * joints - 0.064 * pits + 0.025 * grain
    tint *= 0.96 / tint.mean()
    roughness = 0.87 + 0.042 * patina + 0.078 * joints + 0.025 * pits
    height = 0.041 * faces - 0.069 * joints - 0.0036 * pits + 0.0018 * grain
    broad = 0.50 + 0.33 * np.tanh(0.68 * noise(rng, (31, 15)) + 0.40 * noise(rng, 9))
    return tint, roughness, height, broad


def serra_sandstone(rng, fine, grain):
    joints = weathered_joints(rng, fine, (((65, 8), 1.0), ((10, 42), 0.75)))
    mineral = np.clip(grain + 0.18 * fine - 0.46, 0, 1.7)
    pits = np.clip(-noise(rng, 2.1) - 0.70, 0, 1.6)
    crust = np.clip(0.58 * noise(rng, 18) + 0.43 * noise(rng, 38) - 0.16, 0, 1)
    surface = np.tanh(0.54 * noise(rng, 19) + 0.36 * noise(rng, 51))
    tint = 0.94 + 0.26 * surface - 0.42 * joints - 0.24 * crust + 0.13 * mineral
    roughness = 0.87 + 0.06 * crust + 0.066 * joints + 0.022 * pits
    height = 0.012 * surface - 0.021 * joints + 0.0020 * mineral - 0.0026 * pits
    macro = 0.51 + 0.27 * surface - 0.18 * crust
    return tint, roughness, height, macro


def summit_granite(rng, fine, grain):
    joints = weathered_joints(rng, fine, (((43, 10), 1.0), ((11, 32), 0.62)))
    feldspar = np.clip(grain - 0.2, 0, 1.6)
    mica = np.clip(-fine - 0.8, 0, 1.7)
    patina = np.tanh(0.58 * noise(rng, (97, 61)) + 0.25 * noise(rng, (25, 31)))
    tint = 0.96 + 0.09 * feldspar - 0.085 * mica - 0.32 * joints + 0.09 * patina
    roughness = 0.83 + 0.11 * joints + 0.039 * patina + 0.023 * mica
    height = 0.0009 * feldspar - 0.0065 * joints + 0.00036 * fine
    macro = 0.49 + 0.23 * np.tanh(
        0.48 * noise(rng, (15, 11)) + 0.35 * noise(rng, (6.5, 8.5))
    )
    return tint, roughness, height, macro


def bedded_sandstone(rng, fine, grain, *, fractured=False, layer_contrast=1.0):
    thickness = rng.uniform(19, 62, 14)
    boundaries = np.r_[0, np.cumsum(thickness / thickness.sum()) * SIZE]
    boundaries[-1] = SIZE
    y = np.arange(SIZE)[:, None] + 0.5
    warp = 3.1 * np.tanh(noise(rng, (15, 43)))
    phase = np.remainder(y + warp, SIZE)
    bed = np.searchsorted(boundaries, phase, side="right") - 1
    lower = phase - boundaries[bed]
    upper = boundaries[bed + 1] - phase
    shoulder = np.exp(-np.minimum(lower, upper) / 6.4)
    parting = np.exp(-np.square(np.minimum(lower, upper) / 1.8))
    layers = layer_contrast * rng.uniform(-0.18, 0.21, len(thickness))[bed]
    joints = np.clip(-noise(rng, (25, 4)) - 0.9, 0, 0.85)
    exposure = np.tanh(0.53 * noise(rng, 22) + 0.42 * noise(rng, 59))
    quartz = np.maximum(grain + 0.18 * fine - 0.85, 0)
    tint = 0.91 + layers + 0.20 * exposure + 0.10 * quartz - 0.31 * parting
    tint -= 0.16 * joints
    roughness = 0.88 + 0.037 * exposure + 0.029 * parting - 0.020 * quartz
    height = -0.030 * shoulder - 0.014 * joints + 0.0015 * quartz + 0.00065 * fine
    macro = 0.54 + 0.28 * exposure
    if fractured:
        crust = np.clip(0.55 * noise(rng, 15) + 0.37 * noise(rng, 39) - 0.11, 0, 1)
        chips = np.clip(noise(rng, 2.8) + 0.29 * grain - 0.91, 0, 1.5)
        tint = 0.75 + 0.51 * (tint - 0.75) - 0.29 * crust + 0.24 * chips + 0.085 * fine
        roughness += 0.047 * crust
        height = height * 0.59 + 0.0020 * chips + 0.0012 * fine
        macro = 0.44 + 0.28 * exposure + 0.15 * crust
    return tint, roughness, height, macro


def wadi_sandstone(rng, fine, grain):
    tint, roughness, height, _ = bedded_sandstone(rng, fine, grain)
    trace = noise(rng, (92, 15)) + 0.19 * noise(rng, (32, 12))
    continuity = np.clip(0.48 + 0.36 * noise(rng, (42, 21)), 0, 1)
    joint = continuity * np.exp(-np.square(trace / 0.12))
    shoulder = continuity * np.exp(-np.square(trace / 0.46))
    runoff = np.tanh(0.73 * noise(rng, (87, 13)) + 0.29 * noise(rng, (29, 21)))
    iron = np.tanh(0.78 * noise(rng, (6.8, 88)) + 0.24 * noise(rng, (31, 26)))
    varnish = np.clip(0.61 * runoff + 0.29 * iron, 0, 1)
    tint *= 1.05 + 0.17 * iron - 0.35 * varnish - 0.39 * joint
    roughness += 0.053 * joint - 0.073 * varnish
    height -= 0.054 * shoulder + 0.036 * joint
    macro = 0.52 + 0.24 * iron - 0.20 * runoff
    return tint, roughness, height, macro


def wadi_fracture(rng, fine, grain):
    patches = noise(rng, (17, 48)) + 0.47 * noise(rng, (31, 23))
    varnish = np.clip(0.55 * patches - 0.08, 0, 1)
    edges = noise(rng, (28, 6)) + 0.22 * noise(rng, (12, 8))
    cracks = np.exp(-np.square(edges / 0.18)) * np.clip(0.42 + 0.47 * patches, 0, 1)
    chips = np.maximum(noise(rng, (2.8, 3.9)) + 0.15 * grain - 0.65, 0)
    tint = 1.05 - 0.45 * varnish - 0.29 * cracks + 0.16 * chips + 0.047 * fine
    roughness = 0.88 - 0.11 * varnish + 0.04 * cracks + 0.022 * grain
    height = -0.018 * cracks + 0.0051 * chips + 0.0014 * fine
    macro = 0.60 - 0.34 * varnish + 0.10 * np.tanh(patches)
    return tint, roughness, height, macro


def paracas_bedrock(rng, fine, grain, *, carbonaceous):
    tint, roughness, height, macro = bedded_sandstone(rng, fine, grain)
    laminae = noise(rng, (5.7 if carbonaceous else 3.1, 111))
    laminae += 0.28 * noise(rng, (13, 54))
    recess = np.exp(-np.square((laminae + 0.62) / 0.29))
    dark_beds = np.clip((laminae - 0.38) * 1.6, 0, 1)
    joints = noise(rng, (48, 7)) + 0.37 * noise(rng, (23, 17))
    joint = np.exp(-np.square(joints / 0.19))
    lithology_contrast = 0.69 if carbonaceous else 0.30
    tint *= 1.07 - lithology_contrast * dark_beds - 0.18 * recess - 0.17 * joint
    roughness += 0.037 * recess + 0.018 * fine
    height -= 0.038 * recess + 0.033 * dark_beds + 0.024 * joint
    macro = 0.39 + 0.61 * macro - 0.45 * lithology_contrast * dark_beds
    return tint, roughness, height, macro


def salt_road(rng, fine, grain, patches):
    broken = noise(rng, 24) + 0.44 * noise(rng, 9) + 0.33 * patches
    exposed = np.clip((broken - 0.45) * 2.7, 0, 1)
    rim = np.exp(-np.square((broken - 0.42) / 0.20))
    grit = np.clip(grain + 0.31 * fine - 0.62, 0, 1.6)
    specks = np.clip(-fine - 0.72, 0, 1.3)
    tint = 0.91 + 0.32 * exposed + 0.12 * grit - 0.19 * rim - 0.25 * specks
    roughness = 0.89 + 0.064 * exposed + 0.022 * grain
    height = 0.0034 * grit - 0.015 * exposed - 0.0045 * rim - 0.0012 * specks
    macro = 0.45 + 0.24 * exposed + 0.14 * np.tanh(patches)
    return tint, roughness, height, macro


def weathered_sandstone(rng, fine, grain):
    beds, _, parting, _ = bedded_sandstone(rng, fine, grain, fractured=True)
    crust = np.clip(0.61 * noise(rng, (18, 12)) + 0.35 * noise(rng, 43), 0, 1)
    runoff = np.clip(0.54 * noise(rng, (44, 10)) + 0.35 * noise(rng, 24) - 0.12, 0, 1)
    pits = np.clip(-noise(rng, 2.6) - 0.21 * grain - 0.97, 0, 1.4)
    tint = 0.99 + 0.26 * (beds - 0.80) - 0.31 * crust - 0.22 * runoff
    tint -= 0.14 * pits - 0.048 * fine
    roughness = 0.89 + 0.041 * crust + 0.046 * pits + 0.019 * grain
    height = 0.18 * parting - 0.0023 * pits + 0.0016 * crust + 0.00061 * fine
    macro = 0.61 - 0.25 * crust - 0.15 * runoff
    return tint, roughness, height, macro


@cache
def ground_detail(name):
    return material_tile(name, _detail_side(name), _bake_detail)


def _detail_side(name):
    return SIZE // 2 if name in ("leaf", "beech bark", CROWN_DETAIL) else SIZE


def _bake_detail(name):
    if name == "pavement paint":
        return pavement_paint(ground_detail("asphalt"))
    if name == WALL_RUNOFF:
        return wall_runoff()
    if name == WOODLAND_RELIEF:
        return woodland_relief_texels()
    materials = (
        "asphalt",
        "stone",
        "concrete",
        "soil",
        "compacted",
        "plaster",
        "oak bark",
        "leaf",
        "grass",
        "beech bark",
        "weir overflow",
        "meadow",
        LEAF_LITTER_DETAIL,
        "chestnut bark",
        CANOPY_DETAIL,
        "spruce bark",
        CROWN_DETAIL,
        MEADOW_DETAIL,
        tortilis.BARK,
        "sandy clay loam",
        "compacted road",
        "gravelly soil",
        "granodiorite",
        SAND_DETAIL,
        TREAD_DETAIL,
        "redwood bark",
        "mangrove bark",
        "mountain birch bark",
        "birch forest floor",
        "birch forest footpath",
        "sonoran gravelly soil",
        "sonoran footpath",
        "summit granite",
        "rail ballast",
        DRY_CLAY,
        erioloba.BARK,
        "soaptree yucca bark",
        BED_MATERIAL,
        "periphyton",
        REEF_STONE_MATERIAL,
        "sidewalk concrete",
        SANDSTONE_DETAIL,
        "eucalypt fibrous bark",
        "eucalypt pale bark",
        FRACTURED_SANDSTONE_DETAIL,
        EVAPORITE_GROUND,
        LIMESTONE_GLADES,
        WADI_SANDSTONE_DETAIL,
        WADI_FRACTURE_DETAIL,
        SCREE_DETAIL,
        VOLCANIC_GRAVEL_DETAIL,
        PAHOEHOE_DETAIL,
        KORBOUS_FRACTURE_DETAIL,
        "terrazzo",
        "tactile pavers",
        ROCK_COLONIES,
        PARACAS_AMBO_DETAIL,
        PARACAS_YUMAQUE_DETAIL,
        SALT_ROAD,
        CYPRESS_LITTER,
        SERRA_SANDSTONE_DETAIL,
        BASALT_BANK,
        STONE_COVER,
        FINE_GRAVEL,
        ROCKY_FOOTPATH,
        VERGE_STONE,
        CLAST_COVER,
        MOSS_MAT,
        reticulata.BARK,
        DEAD_MATTE,
        GUINEAN_BARK,
        nitida.BARK,
        cupressoides.BARK,
        CRUST_COVER,
        PENINSULA_SANDSTONE_DETAIL,
        QUARTZ_TREAD,
        BEACH_DETAIL,
        NEEDLE_LITTER,
        SEPTARIAN_RIND,
        FRONT_RANGE_SANDSTONE_DETAIL,
        MANGROVE_SEDIMENT,
        WALL_WATERLINE_FILM,
        TAMALA_DETAIL,
        TUMBLAGOODA_DETAIL,
        SHINGLE,
        SCHIST,
        EVAPORITE_MAT,
        OCHRE_CLAY_LOAM_SURFACE,
        MICRITE_SURFACE,
        SALT_CRUST,
        SALT_TREAD,
        GRANITIC_GRUS_SURFACE,
        GLACIATED_GRANITE_SURFACE,
        PALE_QUARTZ_DETAIL,
        BEDROCK_DETAIL,
        ROADSIDE_AGGREGATE,
    )
    # Retain the established infrastructure seeds alongside the natural materials.
    infrastructure_seeds = {
        "terrazzo": 46,
        "tactile pavers": 47,
        "vault brick": 48,
        "non-slip steel plate": 49,
        "limestone ashlar": 50,
        "bank timber": 51,
        "bank timber pile": 52,
        "cut limestone": 53,
    }
    pattern = {
        TREAD_DETAIL: SAND_DETAIL,
        SLIP_FACE_DETAIL: SAND_DETAIL,
        BEACH_TREAD_DETAIL: BEACH_DETAIL,
    }.get(name, name)
    plant = PLANT_MATERIALS.get(name)
    seed = plant.detail_seed if plant is not None else None
    if seed is None:
        seed = (
            infrastructure_seeds[pattern]
            if pattern in infrastructure_seeds
            else materials.index(pattern)
        )
    rng = np.random.default_rng(seed)
    fine, grain, patches = (noise(rng, scale) for scale in (0.65, 1.6, 12))
    macro = 0.5 + 0.15 * patches
    if plant is not None and plant.bake_detail is not None:
        tint, roughness, height, macro = plant.bake_detail(partial(noise, rng), fine, grain, patches)
    elif name == CANOPY_DETAIL:
        tint, roughness, height, macro = bake_canopy(rng, SIZE, partial(noise, rng))
    elif name == MEADOW_DETAIL:
        tint, roughness, height, macro = bake_meadow(rng, SIZE, fine, patches)
    elif name == CROWN_DETAIL:
        sprays = np.tanh(0.54 * noise(rng, 11) + 0.47 * noise(rng, 24))
        shade = np.maximum(sprays, 0)
        tint = 0.83 + 0.25 * shade + 0.055 * grain
        roughness = 0.84 - 0.055 * shade
        height = 0.12 * sprays + 0.035 * noise(rng, 5)
    elif name == ROADSIDE_AGGREGATE:
        tint, roughness, height, macro = bake_roadside(partial(noise, rng), fine, grain, patches)
    elif name == "asphalt":
        tint, roughness, height, macro = bake_asphalt(
            rng, partial(noise, rng), fine, grain, patches
        )
    elif name == SALT_ROAD:
        tint, roughness, height, macro = salt_road(rng, fine, grain, patches)
    elif name == "stone":
        tint, roughness, height = masonry_bond(rng, fine, 20, 12)
    elif name in ("bank timber", "bank timber pile"):
        # The vertical face projects height onto the second texture axis.
        fibres = noise(rng, (1.3, 25) if name == "bank timber" else (25, 1.3))
        tint = 1 + 0.15 * fibres + 0.045 * fine + 0.08 * patches
        roughness = 0.78 - 0.045 * fibres + 0.025 * grain
        height = 0.00037 * fibres + 0.00011 * grain
    elif name == "vault brick":
        tint, roughness, height = masonry_bond(rng, fine, 32, 12)
    elif name == "cut limestone":
        # Each block already has physical joints. Resolve pores and bedding only.
        bed = noise(rng, (5, 42))
        pores = np.maximum(-grain - 1.45, 0)
        tint = 1 + 0.085 * bed + 0.044 * fine - 0.24 * pores
        roughness = MINERAL_FINISHES[name].reference_roughness + 0.05 * pores + 0.03 * patches
        height = 0.00026 * bed + 0.00011 * fine - 0.00084 * pores
    elif name == "limestone ashlar":
        tint, roughness, height = masonry_bond(rng, fine, 8, 4, joint_scale=0.30)
        tint = 0.38 + 0.62 * tint
        height *= 0.70
    elif name == "non-slip steel plate":
        grit = np.clip(0.65 * fine + 0.35 * grain - 0.2, 0, 1.4)
        tint = 0.97 + 0.06 * grit + 0.027 * patches
        roughness = 0.67 + 0.08 * grit + 0.018 * patches
        height = 0.00036 * grit
    elif name == "concrete":
        pits = np.maximum(-fine - 1.35, 0)
        tint = 1 - 0.12 * pits + 0.045 * grain
        roughness = (
            MINERAL_FINISHES[name].reference_roughness + 0.045 * pits + 0.025 * patches
        )
        height = -0.0010 * pits + 0.00030 * grain
        macro = 0.5 + 0.21 * np.tanh(0.74 * patches + 0.50 * noise(rng, 29))
    elif name == "sidewalk concrete":
        # Abrasion reveals individual aggregate faces in the cement paste.
        # Use the same exposure for reflectance, polish and relief.
        paste = np.tanh(0.62 * patches + 0.45 * noise(rng, (31, 19)))
        exposure = np.clip(0.64 - 0.32 * paste + 0.25 * noise(rng, 5), 0, 1)
        chips, mineral, rise, _, _, _ = angular_chips(rng, 96, rounded=True)
        exposed = chips * exposure
        pores = np.clip(-fine - 1.22 + 0.24 * grain, 0, 1.3) * (1 - exposed)
        matrix = 0.96 + 0.15 * paste + 0.055 * grain + 0.045 * fine
        tint = matrix + exposed * (0.27 + 1.23 * mineral - matrix) - 0.38 * pores
        roughness = (
            MINERAL_FINISHES[name].reference_roughness
            + 0.044 * paste + 0.10 * pores - 0.13 * exposed
        )
        height = (0.00065 + 0.00105 * rise) * exposed - 0.0015 * pores + 0.00021 * fine
        macro = 0.5 + 0.32 * np.tanh(0.69 * noise(rng, 27) + 0.42 * patches + 0.22 * grain)
    elif name == "rail ballast":
        tint, roughness, height, macro = crushed_ballast(rng, grain, patches)
    elif name == SCREE_DETAIL:
        tint, roughness, height, macro = scree_gravel(rng, fine, grain, patches)
    elif name == SHINGLE:
        tint, roughness, height, macro = shore_shingle(rng, grain, patches)
    elif name == SCHIST:
        tint, roughness, height, macro = foliated_schist(rng, fine, grain, patches)
    elif name == VOLCANIC_GRAVEL_DETAIL:
        tint, roughness, height, macro = volcanic_gravel(rng, fine, grain, patches)
    elif name == BASALT_BANK:
        tint, roughness, height, macro = jointed_basalt(rng, fine, grain, patches)
    elif name == WALL_WATERLINE_FILM:
        colonies = np.tanh(0.66 * noise(rng, 17) + 0.22 * patches)
        tint = 0.88 + 0.21 * colonies + 0.052 * fine
        roughness = np.zeros_like(fine)
        height = 0.00046 * colonies + 0.0001 * grain
        macro = np.clip(0.78 + 0.22 * colonies, 0, 1)
    elif name in COLONIZATION_MATERIALS:
        moss, lichen, areoles, shoots, height = stone_colonies(rng, fine, grain)
        if name in (CRUST_COVER, ROCK_COLONIES):
            moss = np.zeros_like(lichen)
            height = 0.0012 * lichen * areoles
        if name == CLAST_COVER:
            height *= 0.30
        lichen_alpha = 1.0 if name in (CRUST_COVER, ROCK_COLONIES) else 0.60
        macro = np.maximum(moss, lichen_alpha * lichen)
        # The cover blend reads the green channel as the moss colour fraction.
        roughness = moss / np.maximum(0.04, moss + lichen)
        tint = 0.64 + 0.42 * (areoles * (1 - roughness) + roughness * shoots)
    elif name == MOSS_MAT:
        cushions = np.tanh(0.68 * noise(rng, 9) + 0.43 * patches)
        shoots = np.clip(noise(rng, 3.3) + 0.31 * grain + 0.33 * cushions, -1.2, 1.4)
        tint = 0.93 + 0.22 * cushions + 0.16 * shoots + 0.048 * fine
        roughness = 0.91 - 0.038 * shoots + 0.024 * cushions
        height = 0.0020 * cushions + 0.0016 * shoots + 0.00036 * fine
        macro = 0.48 + 0.19 * patches
    elif name == PAHOEHOE_DETAIL:
        tint, roughness, height, macro = folded_lava(rng, fine, grain)
    elif name == "terrazzo":
        chips = np.clip(0.65 * fine + 0.50 * grain - 0.48, 0, 1.1)
        dark = np.clip(-fine - 0.92, 0, 1)
        tint = 0.95 + 0.27 * chips - 0.35 * dark + 0.022 * patches
        roughness = 0.63 + 0.035 * dark - 0.13 * chips
        height = 0.00012 * (chips - dark)
    elif name == "tactile pavers":
        pitch = 10 * np.arange(SIZE) / SIZE
        relative = pitch - np.floor(pitch) - 0.5
        radius2 = relative[:, None] ** 2 + relative[None, :] ** 2
        dome = np.clip(1 - radius2 / 0.205**2, 0, 1)
        height = 0.0048 * dome + 0.00008 * grain
        tint = 0.96 + 0.035 * grain + 0.072 * dome
        roughness = 0.78 - 0.065 * dome + 0.023 * patches
    elif name == "compacted":
        wear = np.tanh(0.8 * patches + 0.55 * noise(rng, (29, 19)))
        exposed = np.clip(0.45 + 0.24 * wear + 0.32 * noise(rng, 6), 0, 1)
        aggregate = exposed * np.clip(grain + 0.32 * fine - 0.75, 0, 1.7)
        clods = soil_aggregate_relief(rng, grain)
        tint = 0.88 + 0.14 * wear + 0.17 * aggregate + 0.047 * fine + 11 * clods
        roughness = 0.90 - 0.047 * aggregate + 0.023 * wear + 3 * clods
        height = 0.0030 * aggregate + 0.00045 * fine + 0.00085 * wear
        height += 0.41 * clods
    elif name == "soil":
        humus = noise(rng, 30)
        litter = np.maximum(noise(rng, (2.5, 0.95)) - 0.7, 0)
        tint = 0.97 + 0.14 * litter + 0.055 * grain + 0.075 * humus
        roughness = 0.92 - 0.065 * litter + 0.025 * patches
        height = 0.0025 * litter + 0.00070 * fine + 0.0021 * humus
        height += soil_aggregate_relief(rng, grain)
    elif name == "sandy clay loam":
        crust = np.clip(0.52 + 0.25 * patches + 0.31 * noise(rng, 5), 0, 1)
        stones = np.clip(noise(rng, 2.1) + 0.26 * grain - 1.30, 0, 1.30)
        dust = np.tanh(0.71 * noise(rng, 21) - 0.33 * patches)
        tint = 0.86 + 0.19 * dust + 0.18 * crust + 0.24 * stones + 0.055 * fine
        roughness = 0.94 + 0.015 * dust - 0.075 * stones
        height = 0.0018 * crust + 0.0058 * stones + 0.00062 * grain
        height += soil_aggregate_relief(rng, grain)
        macro = 0.5 + 0.24 * dust
    elif name == OCHRE_CLAY_LOAM_SURFACE:
        tint, roughness, height, macro = gravelly_clay_loam(rng, fine, grain, patches)
    elif name == EVAPORITE_GROUND:
        chips = np.clip(noise(rng, 2.3) + 0.35 * grain - 0.84, 0, 1.55)
        silt = np.tanh(0.67 * noise(rng, 19) + 0.32 * patches)
        chips *= np.clip(0.60 + 0.32 * noise(rng, 41) + 0.15 * patches, 0.17, 1)
        crust = np.clip(0.58 * noise(rng, 31) + 0.39 * noise(rng, 8) - 0.53, 0, 1.5)
        tint = 0.92 + 0.19 * silt + 0.30 * chips + 0.52 * crust + 0.042 * fine
        roughness = 0.94 + 0.024 * silt - 0.048 * chips - 0.034 * crust
        height = 0.0053 * chips + 0.0018 * crust + 0.0009 * silt + 0.00040 * grain
        macro = 0.46 + 0.09 * crust + 0.07 * silt
    elif name == "compacted road":
        dust = np.tanh(0.68 * noise(rng, 28) + 0.45 * patches)
        gravel = np.clip(noise(rng, 2.5) + 0.38 * grain - 1.35, 0, 1.8)
        tint = 0.94 + 0.12 * dust + 0.23 * gravel + 0.048 * grain
        roughness = 0.88 + 0.045 * dust + 0.029 * gravel
        height = 0.0039 * gravel + 0.00072 * grain + 0.00095 * dust
        height += 0.42 * soil_aggregate_relief(rng, grain)
        macro = 0.5 + 0.18 * dust
    elif name == "gravelly soil":
        beds = np.tanh(0.71 * noise(rng, 17) + 0.40 * patches)
        stones = np.clip(noise(rng, 3.7) + 0.40 * beds - 0.88, 0, 1.45)
        fines = np.tanh(0.56 * grain + 0.55 * patches)
        tint = 0.86 + 0.19 * beds + 0.25 * stones + 0.13 * fines
        roughness = 0.94 - 0.11 * stones + 0.02 * fines
        height = 0.0093 * stones + 0.0014 * beds + 0.00046 * fine
        macro = 0.5 + 0.20 * noise(rng, 24)
    elif name == GRANITIC_GRUS_SURFACE:
        matrix = np.tanh(0.68 * noise(rng, 16) + 0.50 * patches)
        clasts = np.clip(noise(rng, (3.0, 2.7)) + 0.32 * grain - 0.97, 0, 1.52)
        quartz = np.clip(noise(rng, 1.7) + 0.28 * grain - 1.01, 0, 1.61)
        mica = np.clip(-fine - 1.32, 0, 1.20)
        tint = 0.90 + 0.18 * matrix + 0.19 * clasts + 0.17 * quartz - 0.18 * mica
        roughness = 0.93 + 0.033 * matrix - 0.066 * quartz + 0.029 * grain
        height = 0.0035 * clasts + 0.0012 * quartz + 0.0007 * matrix + 0.00032 * fine
        macro = 0.50 + 0.19 * noise(rng, 18)
    elif name == FINE_GRAVEL:
        tint, roughness, height, macro = compacted_gravel(rng, grain, patches)
    elif name == ROCKY_FOOTPATH:
        tint, roughness, height, macro = rocky_footpath(rng, fine, grain, patches)
    elif name == BED_MATERIAL:
        silt = np.tanh(0.64 * noise(rng, 31) + 0.35 * patches)
        grains = np.clip(noise(rng, 2.2) + 0.28 * grain - 1.44, 0, 1.4)
        tint = 0.94 + 0.15 * silt + 0.24 * grains + 0.057 * fine
        roughness = 0.92 - 0.05 * grains + 0.018 * silt
        height = 0.0022 * grains + 0.00064 * silt + 0.00034 * fine
        macro = 0.5 + 0.18 * noise(rng, 18)
    elif name == MICRITE_SURFACE:
        tint, roughness, height, macro = bake_micrite(partial(noise, rng), fine, grain, patches)
    elif name == EVAPORITE_MAT:
        tint, roughness, height, macro = bake_evaporite_mat(partial(noise, rng), fine, grain, patches)
    elif name == DEAD_MATTE:
        tint, roughness, height, macro = bake_matte(rng, fine, grain, patches)
    elif name == "periphyton":
        film = np.tanh(0.68 * noise(rng, 12) + 0.26 * patches)
        aggregates = np.clip(grain + 0.35 * fine - 0.67, 0, 1.5)
        tint = 0.94 + 0.21 * film - 0.11 * aggregates + 0.044 * fine
        roughness = 0.87 + 0.065 * film + 0.033 * patches
        height = 0.00053 * aggregates + 0.00021 * fine + 0.00086 * film
        macro = 0.50 + 0.19 * film
    elif name == REEF_STONE_MATERIAL:
        crust = np.clip(0.58 * noise(rng, 17) + 0.34 * patches, -0.48, 1.05)
        crust = np.clip((crust + 0.31) / 0.94, 0, 1)
        chips = np.clip(noise(rng, 3.5) + 0.31 * grain - 0.78, 0, 1.8)
        tint = 0.95 + 0.20 * chips - 0.27 * crust + 0.075 * fine
        roughness = 0.86 + 0.054 * crust - 0.038 * chips
        height = 0.0031 * chips + 0.0014 * crust + 0.00063 * fine
        macro = 0.11 + 0.84 * crust
    elif name == VERGE_STONE:
        rind = np.tanh(0.85 * noise(rng, (27, 15)) + 0.46 * patches)
        crystals = np.clip(0.75 * grain + 0.38 * fine - 0.48, 0, 1.35)
        pores = np.clip(-noise(rng, 2.8) - 0.26 * fine - 0.91, 0, 1.3)
        partings = weathered_joints(rng, fine, (((23, 5), 1.0), ((9, 19), 0.64)))
        chips = np.tanh(0.74 * noise(rng, (11, 7)) + 0.37 * noise(rng, 4.2))
        tint = 0.91 + 0.20 * rind + 0.18 * crystals - 0.24 * pores + 0.052 * fine
        tint += 0.13 * chips - 0.22 * partings
        roughness = 0.89 + 0.048 * rind - 0.035 * crystals + 0.054 * pores
        roughness += 0.038 * partings
        height = 0.0031 * chips - 0.0040 * partings + 0.0015 * rind
        height += 0.0012 * crystals - 0.0015 * pores + 0.0002 * fine
        macro = 0.50 + 0.21 * patches
    elif name == BEDROCK_DETAIL:
        tint, roughness, height, macro = exposed_bedrock(rng, fine, grain)
    elif name in ("granodiorite", GLACIATED_GRANITE_SURFACE):
        quartz = np.clip(noise(rng, (1.4, 1.9)) - 0.30, 0, 1.8)
        mafic = np.clip(-noise(rng, 1.0) - 1.04, 0, 1.9)
        weathering = np.tanh(0.72 * noise(rng, 21) + 0.31 * patches)
        chips = np.clip(noise(rng, 5.4) + 0.24 * grain - 0.61, 0, 1.35)
        tint = 0.91 + 0.18 * quartz - 0.21 * mafic + 0.17 * weathering + 0.06 * grain
        roughness = 0.86 - 0.05 * quartz + 0.047 * weathering + 0.032 * mafic
        height = 0.0012 * quartz + 0.0021 * chips + 0.00028 * fine
        macro = 0.5 + 0.12 * noise(rng, 27)
        if name == GLACIATED_GRANITE_SURFACE:
            joints = weathered_joints(rng, fine, (((19, 4.5), 1.0), ((6, 18), 0.7)))
            pockets = np.tanh(0.64 * noise(rng, 16) + 0.42 * patches)
            moss, lichen, areoles, _, growth = stone_colonies(rng, fine, grain, joints, pockets)
            tint += 0.12 * pockets - 0.47 * joints - 0.58 * moss - 0.29 * lichen * areoles
            roughness += 0.11 * moss + 0.09 * lichen + 0.06 * joints
            height += 0.005 * pockets - 0.011 * joints + growth
            macro = np.clip(0.10 + 0.80 * moss + 0.48 * lichen, 0, 1)
    elif name == SEPTARIAN_RIND:
        film = np.clip(0.67 * noise(rng, 19) + 0.31 * patches + 0.19, 0, 1)
        pits = np.clip(-noise(rng, 2.4) - 0.25 * grain - 0.69, 0, 1.2)
        rind = np.tanh(0.7 * noise(rng, 4.8) + 0.30 * fine)
        tint = 0.95 + 0.13 * rind - 0.33 * film - 0.26 * pits + 0.055 * fine
        roughness = 0.86 + 0.054 * film + 0.045 * pits
        height = 0.0019 * rind - 0.0027 * pits + 0.00030 * fine
        macro = 0.52 - 0.23 * film
    elif name == LIMESTONE_GLADES:
        joint_x = np.abs(noise(rng, (28, 3.8)) + 0.35 * patches)
        joint_y = np.abs(noise(rng, (3.5, 25)) - 0.28 * patches)
        seams = np.exp(-((np.minimum(joint_x, joint_y) / 0.125) ** 2))
        gravel = np.clip(noise(rng, 2.3) + 0.22 * grain - 0.91, 0, 1.6)
        tint = 0.92 - 0.32 * seams + 0.19 * gravel + 0.07 * fine
        roughness = 0.9 + 0.05 * seams - 0.028 * gravel
        height = 0.0038 * gravel - 0.0062 * seams + 0.00044 * fine
        macro = 0.5 + 0.14 * patches
    elif name == "summit granite":
        tint, roughness, height, macro = summit_granite(rng, fine, grain)
    elif name in (SANDSTONE_DETAIL, FRACTURED_SANDSTONE_DETAIL):
        tint, roughness, height, macro = bedded_sandstone(
            rng, fine, grain, fractured=name == FRACTURED_SANDSTONE_DETAIL
        )
    elif name == PENINSULA_SANDSTONE_DETAIL:
        tint, roughness, height, macro = bedded_sandstone(rng, fine, grain)
        stain = np.clip(0.72 * patches + 0.30 * noise(rng, (26, 55)) - 0.38, 0, 1)
        tint = 1.05 * tint - 0.17 * stain
        height += 0.006 * noise(rng, (4.5, 24))
    elif name == TUMBLAGOODA_DETAIL:
        tint, roughness, height, macro = bedded_sandstone(rng, fine, grain, layer_contrast=1.55)
        oxide = np.tanh(0.81 * noise(rng, (6.5, 2.8)) + 0.37 * noise(rng, (17.0, 4.5)))
        tint = 0.28 + 0.78 * tint - 0.16 * oxide
        macro = 0.72 * macro + 0.28 * (0.5 + 0.42 * oxide)
    elif name == TAMALA_DETAIL:
        pits = np.clip(-0.68 * grain - 0.31 * fine - 0.52, 0, 1)
        crust = np.tanh(0.89 * patches + 0.28 * noise(rng, 9))
        tint = 0.92 + 0.12 * crust - 0.31 * pits + 0.031 * fine
        roughness = 0.91 + 0.059 * pits
        height = 0.017 * crust - 0.009 * pits + 0.00047 * fine
        macro = 0.51 + 0.19 * crust
    elif name == QUARTZ_TREAD:
        ridges = np.tanh(0.60 * noise(rng, (10, 4.8)) + 0.45 * noise(rng, 21))
        quartz = np.clip(0.67 * grain + 0.33 * fine - 0.60, 0, 1.3)
        stain = np.tanh(0.75 * patches + 0.35 * noise(rng, 14))
        tint = 0.98 + 0.095 * ridges + 0.20 * quartz + 0.19 * stain
        roughness = 0.91 - 0.038 * quartz + 0.035 * ridges
        height = 0.0022 * ridges + 0.0011 * quartz + 0.0005 * fine
        macro = 0.50 + 0.18 * stain
    elif name == SERRA_SANDSTONE_DETAIL:
        tint, roughness, height, macro = serra_sandstone(rng, fine, grain)
    elif name == WADI_SANDSTONE_DETAIL:
        tint, roughness, height, macro = wadi_sandstone(rng, fine, grain)
    elif name in (PARACAS_AMBO_DETAIL, PARACAS_YUMAQUE_DETAIL):
        tint, roughness, height, macro = paracas_bedrock(
            rng, fine, grain, carbonaceous=name == PARACAS_AMBO_DETAIL
        )
    elif name == WADI_FRACTURE_DETAIL:
        tint, roughness, height, macro = wadi_fracture(rng, fine, grain)
    elif name in (KORBOUS_FRACTURE_DETAIL, FRONT_RANGE_SANDSTONE_DETAIL):
        tint, roughness, height, macro = weathered_sandstone(rng, fine, grain)
    elif name == PALE_QUARTZ_DETAIL:
        tint, roughness, height, macro = weathered_sandstone(rng, fine, grain)
        joints = weathered_joints(rng, fine, (((13, 2.8), 1.0), ((4.7, 11), 0.62)))
        quartz = np.clip(0.72 * grain + 0.28 * fine - 0.79, 0, 1.8)
        _, lichen, areoles, _, _ = stone_colonies(rng, fine, grain, joints)
        crust = lichen * areoles
        tint += 0.15 * quartz - 0.34 * joints - 0.43 * crust
        roughness += 0.039 * joints + 0.061 * crust - 0.025 * quartz
        height += 0.0012 * quartz - 0.014 * joints + 0.0009 * crust
        macro += 0.16 * (quartz - crust)
    elif name == GUINEAN_BARK:
        fissures = np.clip(-0.57 * noise(rng, (42, 4)) - 0.44 * patches - 0.38, 0, 1)
        plates = np.tanh(0.75 * noise(rng, (24, 9)) + 0.22 * grain)
        patina = np.tanh(0.82 * noise(rng, (34, 15)) + 0.41 * patches)
        tint = 0.93 + 0.31 * patina + 0.15 * plates - 0.45 * fissures + 0.04 * fine
        roughness = 0.87 + 0.039 * fissures + 0.034 * patina
        height = 0.0017 * plates - 0.0043 * fissures + 0.00014 * fine
        macro = 0.48 + 0.23 * patina
    elif name == "mangrove bark":
        scales = noise(rng, (2.7, 2.1))
        seam = np.clip(0.88 - 3 * np.abs(scales), 0, 1)
        salt = np.clip(noise(rng, 7.2) - 0.65, 0, 1)
        tint = 0.92 + 0.11 * patches + 0.08 * grain + 0.17 * salt - 0.10 * seam
        roughness = 0.88 + 0.045 * fine + 0.06 * seam
        height = 0.0011 * grain - 0.0038 * seam + 0.0014 * salt
        macro = 0.5 + 0.14 * noise(rng, 26)
    elif name in ("birch forest floor", "birch forest footpath"):
        tint, roughness, height, macro = birch_ground(
            rng, fine, grain, name == "birch forest footpath"
        )
    elif name in ("sonoran gravelly soil", "sonoran footpath"):
        tint, roughness, height, macro = desert_gravel(
            rng, fine, grain, name == "sonoran footpath"
        )
    elif name in (SAND_DETAIL, SLIP_FACE_DETAIL, TREAD_DETAIL):
        tint, roughness, height, macro = aeolian_sand(
            rng, fine, grain, tread=name == TREAD_DETAIL,
            ripple_strength=0.18 if name == SLIP_FACE_DETAIL else 1.0,
        )
    elif name in (BEACH_DETAIL, BEACH_TREAD_DETAIL):
        tint, roughness, height, macro = beach_sand(
            rng, fine, grain, tread=name == BEACH_TREAD_DETAIL
        )
    elif name == DRY_CLAY:
        tint, roughness, height, macro = bake_dry_clay(
            rng,
            fine,
            grain,
            noise(rng, 4.2),
            (noise(rng, 8.2), noise(rng, 9.4)),
            noise(rng, 21),
            noise(rng, 17),
        )
    elif name == SALT_CRUST:
        tint, roughness, height, macro = bake_salt_crust(
            rng, fine, grain, (noise(rng, 8.2), noise(rng, 9.4)), patches, noise(rng, 18),
        )
    elif name == SALT_TREAD:
        tint, roughness, height, macro = bake_salt_tread(fine, grain, patches)
    elif name == LEAF_LITTER_DETAIL:
        tint, roughness, height, macro = bake_litter(
            rng, fine, grain, noise(rng, 30), noise(rng, 15), patches, DETAIL_SPAN_M
        )
    elif name == CYPRESS_LITTER:
        tint, roughness, height, macro = bake_cypress_litter(
            rng, fine, grain, noise(rng, 28), noise(rng, 10)
        )
    elif name == MANGROVE_SEDIMENT:
        tint, roughness, height, macro = bake_mangrove_sediment(
            rng, fine, grain, noise(rng, 25), noise(rng, 10)
        )
    elif name == NEEDLE_LITTER:
        tint, roughness, height, macro = bake_needle_litter(
            rng, fine, grain, noise(rng, 27), noise(rng, 9.5)
        )
    elif name == "plaster":
        pits = np.maximum(-fine - 0.9, 0)
        trowel = noise(rng, (9, 19))
        tint = 1 - 0.045 * pits + 0.022 * grain + 0.026 * trowel
        roughness = (
            MINERAL_FINISHES[name].reference_roughness + 0.028 * pits + 0.024 * trowel
        )
        height = -0.00060 * pits + 0.00035 * grain + 0.00060 * trowel
        macro = 0.5 + 0.18 * np.tanh(0.48 * patches + 0.71 * noise(rng, 25))
    elif name == "oak bark":
        y, x = np.indices((SIZE, SIZE), dtype=np.float32)
        shift = 5.2 * noise(rng, (25, 13)) + 3.2 * noise(rng, (7, 4))
        grain_flow = map_coordinates(
            noise(rng, (15, 2.2)), [y, x + shift], order=1, mode="grid-wrap"
        )
        plates = noise(rng, (9, 4.5))
        breaks = np.clip(-noise(rng, (1.8, 5)) + 0.48 * plates - 0.82, 0, 1)
        fissures = np.clip((0.32 - abs(grain_flow + 0.30 * plates)) * 3.2, 0, 1)
        raised = np.tanh(0.8 * plates + 0.65 * noise(rng, (28, 5)))
        tint = 1.01 - 0.68 * fissures - 0.32 * breaks + 0.12 * patches + 0.26 * raised
        roughness = 0.90 + 0.032 * fissures + 0.019 * grain
        height = -0.0080 * fissures - 0.0034 * breaks + 0.0030 * raised + 0.00064 * fine
    elif name == "beech bark":
        mottling = 0.65 * noise(rng, (22, 14)) + 0.35 * noise(rng, (6, 5))
        pores = np.maximum(noise(rng, (2.1, 4.3)) + 0.25 * mottling - 1.25, 0)
        lichen = np.clip(
            noise(rng, (14, 10)) + 0.38 * patches + 0.28 * grain - 0.56, 0, 1
        )
        scars = 0.36 * pores + beech_scars(rng)
        tint = 0.81 + 0.22 * mottling + 0.38 * lichen + 0.055 * grain - 0.64 * scars
        roughness = 0.86 + 0.027 * mottling + 0.015 * lichen + 0.021 * patches
        height = -0.0027 * scars + 0.00088 * lichen + 0.00034 * grain
        macro = lichen
    elif name == "chestnut bark":
        y, x = np.indices((SIZE, SIZE), dtype=np.float32)
        shift = 4.3 * noise(rng, (19, 8)) + 1.8 * noise(rng, (7, 5))
        grain_flow = map_coordinates(
            noise(rng, (18, 2.0)), [y, x + shift], order=1, mode="grid-wrap"
        )
        scales = np.tanh(0.55 * noise(rng, (7, 3.2)) + 0.35 * grain_flow)
        fissures = np.exp(-(((grain_flow + 0.24 * scales) / 0.27) ** 2))
        cross_breaks = np.clip(-noise(rng, (1.7, 4.7)) - 0.88, 0, 1)
        flecks = np.maximum(noise(rng, (2.1, 1.0)) - 0.6, 0)
        tint = 0.98 + 0.20 * scales - 0.48 * fissures - 0.21 * cross_breaks
        tint += 0.10 * patches + 0.10 * flecks
        roughness = 0.90 + 0.020 * grain + 0.034 * fissures
        height = 0.0028 * scales - 0.0050 * fissures - 0.0021 * cross_breaks
        height += 0.00062 * fine + 0.00085 * flecks
    elif name == "weir overflow":
        threads = noise(rng, (15, 1.5))
        air = np.clip(0.5 + 0.24 * threads + 0.12 * grain, 0, 1)
        tint = 0.62 + 1.0 * air
        roughness = 0.23 + 0.29 * air
        height = 0.0012 * threads + 0.00055 * fine
    elif name == "grass":
        clumps = noise(rng, (3.6, 1.8))
        tips = np.maximum(fine - 0.45, 0)
        tint = 1 + 0.12 * clumps + 0.07 * grain - 0.10 * tips
        roughness = 0.90 + 0.030 * clumps - 0.020 * tips
        height = 0.0022 * clumps + 0.0008 * tips
    elif name == "meadow":
        clumps = noise(rng, (6, 4))
        litter = np.maximum(grain + 0.8 * patches - 0.6, 0)
        tint = 1 + 0.12 * clumps - 0.10 * litter + 0.065 * fine
        roughness = 0.93 + 0.027 * clumps - 0.018 * litter
        height = 0.0019 * clumps + 0.0012 * litter
    else:  # Leaf tissue variation in the shared foliage batch.
        tint = 1 + 0.065 * grain + 0.15 * patches
        roughness = 0.57 + 0.04 * grain + 0.035 * patches
        height = 0.00016 * grain
    pixels = np.stack(
        (
            np.clip(tint * 0.5, 0, 1),
            np.clip(
                roughness, 0.0 if name in (CRUST_COVER, ROCK_COLONIES, WALL_WATERLINE_FILM) else 0.05, 1,
            ),
            np.clip(0.5 + height / detail_scale(name)[2], 0, 1),
            np.clip(macro, 0, 1),
        ),
        axis=-1, dtype=np.float32,
    )
    if _detail_side(name) != SIZE:
        half = SIZE // 2
        return pixels.reshape(half, 2, half, 2, 4).mean(axis=(1, 3))
    return pixels


@cache
def sward_tint():
    """Centre the mip-filtered canopy tint around its mean reflectance."""
    pixels = ground_detail(MEADOW_DETAIL)
    fine_gain, broad_gain = 2.5, 0.52
    centre = fine_gain * pixels[..., 0].mean() + broad_gain * pixels[..., 3].mean()
    return fine_gain, -float(centre), broad_gain
