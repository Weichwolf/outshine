from outshine.architecture.buildings.modelling.material_schema import (
    colour,
    srgb_to_linear,
)
from outshine.materials.aeolian_sand import (
    SAND_BED_BLENDS,
    SAND_BED_MATERIALS,
    SAND_EROSION_BLENDS,
    SAND_PARENT_BASES,
    SAND_PARENT_BLENDS,
    SAND_PROFILES,
    SAND_RUT_BASES,
    SAND_VEGETATION_BASES,
    SAND_VEGETATION_BLENDS,
    SAND_WEAR_MATERIALS,
    WADI_REGOLITH,
)
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.materials.cypress_litter import (
    CYPRESS_FLOOR_BLENDS,
    CYPRESS_FLOOR_SURFACES,
    CYPRESS_LITTER,
    DAMP_TWIG,
    WEATHERED_TWIG,
)
from outshine.materials.dry_clay import DRY_CLAY
from outshine.materials.evaporite_mat import (
    EVAPORITE_MAT,
    EVAPORITE_MAT_BED,
    MAT_ALBEDO,
)
from outshine.materials.glazing import PANE_ROUGHNESS, WINDOW_GLAZING
from outshine.materials.leaf_litter import FALLEN_LEAF_SURFACES
from outshine.materials.mangrove_floor import (
    MANGROVE_FLOOR_BLENDS,
    MANGROVE_FLOOR_SURFACES,
    MANGROVE_SEDIMENT,
)
from outshine.materials.needle_litter import NEEDLE_FLOOR, NEEDLE_LITTER, NEEDLE_TRAIL
from outshine.materials.posidonia_matte import DEAD_MATTE, MATTE_BED
from outshine.materials.roofs import ROOF_SURFACES
from outshine.materials.salt_crust import SALT_CRUST, SALT_TREAD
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
    EVAPORITE_BLENDS,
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
    WALK_DUST_FRACTION,
)
from outshine.terrain.land_cover import (
    CLAY_FOOTPATH,
    MAQUIS_COVER,
    MAQUIS_FLOOR,
    MAQUIS_FLOORS,
    MAQUIS_SURFACES,
    PARCEL_SURFACES,
    WEATHERED_CLAY_ROCK,
)
from outshine.terrain.lava_blocks import LAVA_BLOCK
from outshine.terrain.limestone_glade import (
    GLADE_BLENDS,
    GLADE_SURFACES,
    LIMESTONE_GLADES,
)
from outshine.terrain.mapped_scree import SCREE_BLENDS, SCREE_CLAST, SCREE_SURFACES
from outshine.terrain.mineral_roads import (
    LOOSE_GRAVEL,
    MINERAL_ROAD_BLENDS,
    PALE_GRAVEL,
    SALT_ROAD,
    SAND_ACCESS,
)
from outshine.terrain.mineral_surfaces import (
    MINERAL_BASES,
    MINERAL_BLENDS,
    SALT_ROAD_SURFACE,
    SALT_WORN_SURFACES,
    WEATHERED_GRANITE,
)
from outshine.terrain.moraine import (
    MORAINE_BLENDS,
    MORAINE_CLAST,
    MORAINE_GRAVEL,
    MORAINE_SURFACES,
)
from outshine.terrain.native_tracks import (
    DRY_ROAD_MATERIALS,
    DRY_TREAD_MATERIALS,
    NATIVE_ROAD,
    NATIVE_TREAD,
)
from outshine.terrain.natural_substrate import SUBSTRATE_MINERALS, SUBSTRATE_PARENTS
from outshine.terrain.open_trails import (
    DUNE_TRAIL_SHOULDERS,
    FINE_GRAVEL,
    OBSERVED_GRAVEL_TRAIL,
    ROCKY_TRAIL_SURFACES,
    TRAIL_BLEND_TARGETS,
)
from outshine.terrain.ravine_blocks import RAVINE_GRANITE
from outshine.terrain.sandstone import (
    FRONT_RANGE_SANDSTONE_DETAIL,
    KORBOUS_SANDSTONE_BLOCK,
    PALE_QUARTZ_DETAIL,
    PARACAS_AMBO_DETAIL,
    PARACAS_YUMAQUE_DETAIL,
    PENINSULA_SANDSTONE_DETAIL,
    SANDSTONE_BLENDS,
    SANDSTONE_BLOCK,
    SANDSTONE_DETAIL,
    SANDSTONE_OUTCROP_SURFACES,
    SANDSTONE_RECIPES,
    SERRA_SANDSTONE_DETAIL,
    TAMALA_DETAIL,
    TUMBLAGOODA_DETAIL,
    WADI_SANDSTONE_BLOCK,
    WADI_SANDSTONE_DETAIL,
)
from outshine.terrain.shingle import (
    SHINGLE,
    SHINGLE_BLENDS,
    SHINGLE_CLAST,
    SHINGLE_SURFACES,
)
from outshine.terrain.slab_lava import SLAB_LAVA_BASES, SLAB_LAVA_SURFACES
from outshine.terrain.stone_cover import (
    CLAST_COVER,
    CRUST_BASES,
    CRUST_COVER,
    CRUST_SURFACES,
    DAMP_STONE_BASES,
    RETAINING_RUNOFF_SURFACE,
    ROCK_COLONIES,
    SHORE_STONE_BASES,
    STONE_BLEND_BASES,
    STONE_COVER,
    WALL_WATERLINE_FILM,
)
from outshine.terrain.stone_treads import QUARTZ_TREAD
from outshine.terrain.substrates.bedrock.igneous.basalt import BASALT
from outshine.terrain.substrates.bedrock.igneous.granite import (
    GLACIATED_GRANITE,
    GLACIATED_GRANITE_SURFACE,
)
from outshine.terrain.substrates.bedrock.igneous.granodiorite import GRANODIORITE
from outshine.terrain.substrates.bedrock.metamorphic.greenschist import (
    GREENSCHIST,
    SCHIST,
    SCHIST_BLENDS,
    SCHIST_SURFACES,
)
from outshine.terrain.substrates.bedrock.sedimentary.limestone import LIMESTONE
from outshine.terrain.substrates.bedrock.sedimentary.sandstone import (
    PALE_QUARTZ_SANDSTONE,
    SANDSTONE,
)
from outshine.terrain.substrates.sediment.carbonate import MICRITE, MICRITE_SURFACE
from outshine.terrain.substrates.sediment.gravel import (
    GRANITIC_GRUS,
    GRANITIC_GRUS_SURFACE,
    GRAVEL,
    ROUNDED_GRAVEL,
)
from outshine.terrain.substrates.sediment.mud import MUD
from outshine.terrain.substrates.soil.mineral import (
    COMPACTED_OCHRE,
    MINERAL,
    OCHRE_CLAY_LOAM,
    OCHRE_CLAY_LOAM_SURFACE,
)
from outshine.terrain.substrates.soil.organic import ORGANIC
from outshine.terrain.trail_stones import VERGE_STONE
from outshine.terrain.volcanic import (
    BASALT_BANK,
    BASALT_BANK_BASES,
    BASALT_GROUND,
    BASALT_TREAD,
    PAHOEHOE_GROUND,
    SCORIA_GROUND,
    SCORIA_TREAD,
    VOLCANIC_BASES,
    VOLCANIC_BLENDS,
)
from outshine.vegetation.bryophytes import (
    BANK_MOSS,
    BARK_MOSS,
    BOREAL_MOSS_FLOOR,
    MOSS_MAT,
)
from outshine.vegetation.floodplain_forest import BARK as FLOODPLAIN_BARK
from outshine.vegetation.guinean_forest import BARK as GUINEAN_BARK
from outshine.vegetation.observed_low import CURED_GROUND_FORB, DRY_GROUND_FORB
from outshine.vegetation.periphyton import ALGAL_FILAMENTS
from outshine.vegetation.plant_materials import PLANT_MATERIALS
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.rock_ferns import ROCK_FERN
from outshine.water.optics import BED_ALBEDO, BED_MATERIAL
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

WATER_IOR = 1.333
WATER_MATERIALS = ("water", "regional water")
TUNNEL_LIGHT_RGB = (1.0, 0.89, 0.74)
TUNNEL_LIGHT_LENS = "transit tunnel luminaire lens"
STATION_SIGN_DIFFUSER = "station sign diffuser"
ENTRANCE_LIGHT_RGB = (1.0, 0.87, 0.72)
ENTRANCE_LIGHT_LENS = "entrance luminaire diffuser"
PENDANT_DIFFUSER = "pendant diffuser"
PENDANT_RGB = (1.0, 0.69, 0.42)
EXTERIOR_ENTRANCE_LIGHT_LENS = "exterior entrance luminaire diffuser"
SURFACE_EMISSION = {
    PENDANT_DIFFUSER: tuple(0.06 * value for value in PENDANT_RGB),
    STATION_SIGN_DIFFUSER: tuple(0.14 * value for value in TUNNEL_LIGHT_RGB),
    TUNNEL_LIGHT_LENS: tuple(0.7 * value for value in TUNNEL_LIGHT_RGB),
    ENTRANCE_LIGHT_LENS: ENTRANCE_LIGHT_RGB,
    EXTERIOR_ENTRANCE_LIGHT_LENS: ENTRANCE_LIGHT_RGB,
}
GREEN_ENAMEL = ((0.055, 0.11, 0.081), 0.45)
PATAGONIAN_GRAVEL = ((0.139, 0.117, 0.083), 0.93)

# Linear reflectance, perceptual roughness.
SURFACES = {
    **{
        name: (recipe.colour, recipe.roughness)
        for name, recipe in PLANT_MATERIALS.items()
    },
    "bridge deck": ((0.23, 0.22, 0.20), 0.82),
    "bridge structural concrete": ((0.48, 0.46, 0.41), 0.84),
    "bridge stay jacket": ((0.095, 0.091, 0.087), 0.74),
    "bridge limestone": ((0.54, 0.51, 0.44), 0.76),
    "balustrade limestone": ((0.59, 0.56, 0.50), 0.72),
    "retaining wall": ((0.285, 0.247, 0.186), 0.87),
    "bank sandstone": ((0.47, 0.38, 0.26), 0.85),
    "bank sandstone ochre": ((0.385, 0.285, 0.18), 0.88),
    "bank concrete": ((0.38, 0.375, 0.34), 0.83),
    "bank coping": ((0.365, 0.325, 0.26), 0.81),
    "bank timber": ((0.23, 0.126, 0.064), 0.78),
    "bank timber pile": ((0.135, 0.077, 0.039), 0.83),
    "bank steel": ((0.14, 0.185, 0.19), 0.55),
    "arch sandstone": ((0.354, 0.308, 0.232), 0.85),
    "vault brick": ((0.222, 0.099, 0.068), 0.87),
    "bridge metal": ((0.085, 0.13, 0.115), 0.46),
    "painted bridge steel": ((0.24, 0.265, 0.28), 0.57),
    "non-slip steel plate": ((0.24, 0.23, 0.21), 0.69),
    "stainless steel": ((0.53, 0.54, 0.54), 0.37),
    "work zone orange": ((0.82, 0.18, 0.024), 0.55),
    "work zone white": ((0.76, 0.758, 0.72), 0.54),
    "tunnel concrete": ((0.265, 0.243, 0.211), 0.9),
    "tunnel cast iron": ((0.083, 0.072, 0.061), 0.78),
    STATION_SIGN_DIFFUSER: ((0.76, 0.72, 0.60), 0.40),
    TUNNEL_LIGHT_LENS: ((0.72, 0.69, 0.63), 0.46),
    PENDANT_DIFFUSER: ((0.72, 0.64, 0.54), 0.5),
    ENTRANCE_LIGHT_LENS: ((0.80, 0.77, 0.70), 0.43),
    EXTERIOR_ENTRANCE_LIGHT_LENS: ((0.80, 0.77, 0.70), 0.43),
    "conductor rail": ((0.33, 0.31, 0.28), 0.36),
    "contact wire": ((0.32, 0.23, 0.13), 0.42),
    "conductor insulator": ((0.42, 0.37, 0.28), 0.47),
    "station wall panel": ((0.61, 0.649, 0.649), 0.54),
    "station passage ceiling": ((0.48, 0.51, 0.53), 0.81),
    "station terrazzo": ((0.38, 0.387, 0.374), 0.67),
    "platform nosing": ((0.71, 0.711, 0.666), 0.83),
    "platform tactile": ((0.63, 0.45, 0.052), 0.78),
    "oak bark": ((0.135, 0.098, 0.070), 0.91),
    "beech bark": ((0.158, 0.150, 0.131), 0.84),
    "borneo broadleaf bark": ((0.246, 0.233, 0.203), 0.81),
    GUINEAN_BARK: ((0.263, 0.203, 0.145), 0.89),
    FLOODPLAIN_BARK: ((0.153, 0.130, 0.103), 0.89),
    "chestnut bark": ((0.078, 0.071, 0.063), 0.92),
    "dune shrub wood": ((0.163, 0.132, 0.094), 0.91),
    CYPRESS_LITTER: ((0.052, 0.046, 0.038), 0.88),
    DAMP_TWIG: ((0.069, 0.051, 0.041), 0.91),
    WEATHERED_TWIG: ((0.177, 0.143, 0.112), 0.91),
    **FALLEN_LEAF_SURFACES,
    "foliage": ((0.095, 0.205, 0.044), 0.52),
    MANGROVE_SEDIMENT: ((0.045, 0.039, 0.030), 0.68),
    "mangrove margin": ((0.097, 0.145, 0.043), 0.90),
    "birch forest floor": ((0.109, 0.132, 0.052), 0.94),
    "birch forest footpath": ((0.169, 0.141, 0.099), 0.94),
    "sonoran gravelly soil": ((0.229, 0.171, 0.117), 0.92),
    "sonoran footpath": ((0.270, 0.198, 0.126), 0.91),
    DRY_CLAY: ((0.49, 0.445, 0.36), 0.92),
    SALT_CRUST: ((0.67, 0.626, 0.526), 0.88),
    SALT_TREAD: ((0.44, 0.409, 0.348), 0.84),
    WEATHERED_GRANITE: ((0.38, 0.371, 0.356), 0.90),
    GRANITIC_GRUS_SURFACE: GRANITIC_GRUS.optical,
    "grass": ((0.097, 0.145, 0.043), 0.9),
    "grass blades": ((0.083, 0.165, 0.037), 0.86),
    "grass pale blades": ((0.147, 0.201, 0.058), 0.87),
    "marsh grass blades": ((0.111, 0.164, 0.051), 0.86),
    "marsh straw blades": ((0.220, 0.187, 0.086), 0.89),
    "maquis wood": ((0.134, 0.100, 0.065), 0.91),
    "maquis evergreen leaves": ((0.073, 0.132, 0.041), 0.66),
    "maquis green grass": ((0.124, 0.166, 0.065), 0.86),
    "maquis dry grass": ((0.232, 0.199, 0.093), 0.90),
    "fynbos wood": ((0.141, 0.109, 0.071), 0.91),
    "fynbos broad leaves": ((0.087, 0.155, 0.059), 0.71),
    "fynbos olive leaves": ((0.098, 0.148, 0.054), 0.74),
    "fynbos heath leaves": ((0.076, 0.129, 0.040), 0.83),
    "fynbos heath tips": ((0.119, 0.146, 0.042), 0.84),
    "restio culms": ((0.150, 0.191, 0.058), 0.79),
    "restio spikelets": ((0.201, 0.133, 0.053), 0.90),
    MAQUIS_COVER: ((0.067, 0.114, 0.037), 0.89),
    MAQUIS_FLOOR: ((0.101, 0.146, 0.052), 0.94),
    "savanna grass blades": ((0.123, 0.167, 0.045), 0.86),
    "savanna straw blades": ((0.262, 0.176, 0.061), 0.88),
    "tussock green blades": ((0.126, 0.158, 0.056), 0.86),
    "tussock straw blades": ((0.277, 0.159, 0.057), 0.88),
    "patagonian grass blades": ((0.143, 0.160, 0.057), 0.87),
    "patagonian straw blades": ((0.276, 0.194, 0.078), 0.89),
    "steppe grass blades": ((0.106, 0.154, 0.053), 0.86),
    "steppe straw blades": ((0.238, 0.210, 0.103), 0.88),
    "mojave grass blades": ((0.167, 0.167, 0.079), 0.89),
    "mojave straw blades": ((0.284, 0.222, 0.132), 0.91),
    "bog grass blades": ((0.104, 0.162, 0.050), 0.86),
    "bog grass straw": ((0.208, 0.171, 0.091), 0.91),
    "silvergrass blades": ((0.119, 0.186, 0.058), 0.85),
    "silvergrass straw": ((0.232, 0.193, 0.090), 0.89),
    "meadow": ((0.090, 0.135, 0.034), 0.93),
    "meadow blades": ((0.108, 0.194, 0.050), 0.86),
    "meadow stems": ((0.151, 0.216, 0.065), 0.88),
    "meadow seeds": ((0.337, 0.309, 0.126), 0.87),
    "meadow cream flowers": ((0.68, 0.63, 0.40), 0.70),
    "meadow purple flowers": ((0.34, 0.084, 0.31), 0.69),
    "woodland ferns": ((0.085, 0.195, 0.035), 0.84),
    ROCK_FERN: ((0.106, 0.235, 0.047), 0.71),
    "woodland grasses": ((0.127, 0.174, 0.043), 0.89),
    "woodland low leaves": ((0.073, 0.146, 0.030), 0.73),
    DRY_GROUND_FORB: ((0.106, 0.131, 0.058), 0.83),
    CURED_GROUND_FORB: ((0.193, 0.168, 0.091), 0.89),
    "borneo aroid": ((0.044, 0.141, 0.026), 0.55),
    "lomas herb leaves": ((0.079, 0.187, 0.032), 0.71),
    "lomas vine leaves": ((0.050, 0.145, 0.021), 0.62),
    "borneo forest sedge": ((0.069, 0.169, 0.034), 0.62),
    "bank sedge": ((0.094, 0.195, 0.045), 0.84),
    "reed culms": ((0.164, 0.211, 0.068), 0.85),
    "reed leaves": ((0.097, 0.205, 0.046), 0.78),
    "reed seed heads": ((0.217, 0.125, 0.087), 0.89),
    "submerged stems": ((0.127, 0.166, 0.059), 0.71),
    "milfoil": ((0.086, 0.174, 0.047), 0.65),
    "pondweed": ((0.134, 0.194, 0.055), 0.59),
    "stonewort": ((0.099, 0.153, 0.056), 0.70),
    "water lily": ((0.096, 0.185, 0.045), 0.36),
    "young water lily": ((0.149, 0.166, 0.053), 0.43),
    "water lily veins": ((0.125, 0.197, 0.062), 0.40),
    "water lily underside": ((0.119, 0.095, 0.049), 0.59),
    "lily petiole": ((0.135, 0.179, 0.065), 0.62),
    "bulrush culm": ((0.124, 0.203, 0.070), 0.76),
    "bulrush spikelets": ((0.205, 0.120, 0.047), 0.87),
    "shrub wood": ((0.10, 0.073, 0.047), 0.83),
    "shrub leaves": ((0.067, 0.177, 0.037), 0.62),
    "sclerophyll shrub crown": ((0.071, 0.104, 0.034), 0.77),
    "sclerophyll shrub tips crown": ((0.090, 0.121, 0.040), 0.72),
    "patagonian shrub wood": ((0.103, 0.079, 0.060), 0.92),
    "patagonian shrub leaves": ((0.106, 0.142, 0.064), 0.75),
    "sapling leaves": ((0.102, 0.199, 0.043), 0.58),
    "regional wood": ((0.044, 0.093, 0.036), 0.89),
    "needle crown": ((0.035, 0.064, 0.025), 0.86),
    "regional water": ((0.028, 0.084, 0.095), 0.09),
    BED_MATERIAL: MUD.optical,
    MICRITE_SURFACE: MICRITE.optical,
    EVAPORITE_MAT_BED: MUD.optical,
    EVAPORITE_MAT: (MAT_ALBEDO, 0.79),
    MATTE_BED: (BED_ALBEDO, 0.92),
    DEAD_MATTE: ((0.222, 0.159, 0.109), 0.90),
    "submerged mixed bed": (BED_ALBEDO, 0.92),
    "submerged bedrock": ((0.233, 0.163, 0.083), 0.87),
    LIMESTONE_GLADES: LIMESTONE.optical,
    REEF_BED_MATERIAL: (BED_ALBEDO, 0.92),
    REEF_STONE_MATERIAL: ((0.247, 0.222, 0.217), 0.86),
    # Heron Reef field spectra 79 (sand) and mean of 76 and 84 (algal cover).
    CARBONATE_REEF_BED: ((0.823, 0.779, 0.575), 0.92),
    CARBONATE_REEF_STONE: ((0.268, 0.163, 0.068), 0.86),
    LAGOON_BED: ((0.590, 0.550, 0.400), 0.92),
    LAGOON_HARDGROUND: ((0.078, 0.087, 0.055), 0.87),
    "regional deck": ((0.21, 0.20, 0.18), 0.82),
    "regional roofs": ((0.27, 0.137, 0.09), 0.79),
    "regional walls": ((0.47, 0.39, 0.31), 0.86),
    "water": ((0.028, 0.084, 0.095), 0.09),
    "weir overflow": ((0.18, 0.225, 0.195), 0.37),
    "distant terrain": ((0.11, 0.16, 0.10), 0.95),
    "ground": MINERAL.optical,
    OCHRE_CLAY_LOAM_SURFACE: OCHRE_CLAY_LOAM.optical,
    EVAPORITE_GROUND: ((0.174, 0.108, 0.073), 0.94),
    EVAPORITE_TREAD: ((0.204, 0.133, 0.089), 0.90),
    SANDSTONE_DETAIL: SANDSTONE.optical,
    SERRA_SANDSTONE_DETAIL: ((0.240, 0.193, 0.156), 0.89),
    WADI_SANDSTONE_DETAIL: ((0.215, 0.126, 0.091), 0.89),
    PARACAS_AMBO_DETAIL: ((0.105, 0.102, 0.085), 0.91),
    PARACAS_YUMAQUE_DETAIL: ((0.205, 0.158, 0.109), 0.91),
    WADI_REGOLITH: ((0.285, 0.174, 0.112), 0.94),
    SANDSTONE_BLOCK: ((0.179, 0.121, 0.091), 0.92),
    QUARTZ_TREAD: ((0.308, 0.258, 0.190), 0.88),
    PENINSULA_SANDSTONE_DETAIL: ((0.333, 0.290, 0.230), 0.91),
    TUMBLAGOODA_DETAIL: ((0.474, 0.273, 0.179), 0.90),
    TAMALA_DETAIL: ((0.51, 0.449, 0.355), 0.92),
    FRONT_RANGE_SANDSTONE_DETAIL: ((0.40, 0.166, 0.094), 0.88),
    PALE_QUARTZ_DETAIL: PALE_QUARTZ_SANDSTONE.optical,
    KORBOUS_SANDSTONE_BLOCK: ((0.278, 0.244, 0.195), 0.89),
    WADI_SANDSTONE_BLOCK: ((0.240, 0.142, 0.097), 0.90),
    "dry savanna soil": ((0.177, 0.108, 0.060), 0.94),
    "patagonian gravel soil": PATAGONIAN_GRAVEL,
    "patagonian footpath": PATAGONIAN_GRAVEL,
    "mojave gravelly sand": ((0.248, 0.193, 0.133), 0.94),
    "granodiorite rock": GRANODIORITE.optical,
    LAKESHORE_FILM_ROCK: GRANODIORITE.optical,
    GLACIATED_GRANITE_SURFACE: GLACIATED_GRANITE.optical,
    COASTAL_GRANITE: ((0.245, 0.211, 0.192), 0.87),
    SHEETED_GRANITE: ((0.245, 0.211, 0.192), 0.87),
    GRANITE_LICHEN: ((0.41, 0.135, 0.034), 0.92),
    TIDAL_GRANITE: ((0.419, 0.369, 0.307), 0.81),
    SEPTARIAN_RIND: ((0.262, 0.252, 0.222), 0.89),
    SEPTARIAN_JOINT: ((0.481, 0.400, 0.291), 0.81),
    "glacial granodiorite block": ((0.183, 0.191, 0.193), 0.90),
    RAVINE_GRANITE: ((0.205, 0.204, 0.194), 0.89),
    VERGE_STONE: ((0.225, 0.222, 0.204), 0.90),
    "submerged rock": ((0.267, 0.237, 0.187), 0.86),
    "periphyton": ((0.112, 0.119, 0.048), 0.88),
    "summit granite": ((0.238, 0.234, 0.225), 0.83),
    "alpine heath leaves": ((0.070, 0.099, 0.035), 0.69),
    "alpine myrtle leaves": ((0.091, 0.114, 0.049), 0.65),
    "mojave footpath": ((0.272, 0.213, 0.151), 0.91),
    "forest floor": ORGANIC.optical,
    MOSS_MAT: ((0.086, 0.142, 0.030), 0.91),
    BARK_MOSS: ((0.105, 0.136, 0.026), 0.91),
    BANK_MOSS: ((0.128, 0.166, 0.039), 0.91),
    FINE_GRAVEL: GRAVEL.optical,
    ROADSIDE_AGGREGATE: ((0.161, 0.122, 0.079), 0.92),
    "unpaved path": ((0.17, 0.135, 0.095), 0.89),
    "unpaved road": ((0.187, 0.140, 0.089), 0.91),
    "savanna unpaved road": ((0.120, 0.058, 0.030), 0.91),
    "patagonian unpaved road": ((0.123, 0.105, 0.079), 0.91),
    "mojave unpaved road": ((0.227, 0.180, 0.130), 0.91),
    "road": ((0.075, 0.08, 0.082), 0.82),
    SALT_ROAD: ((0.24, 0.218, 0.178), 0.91),
    PALE_GRAVEL: ((0.64, 0.577, 0.467), 0.91),
    LOOSE_GRAVEL: ((0.46, 0.376, 0.270), 0.92),
    "pavement paint": ((0.52, 0.51, 0.46), 0.69),
    "crossing tactile": ((0.54, 0.41, 0.115), 0.78),
    "platform warning": ((0.65, 0.47, 0.065), 0.81),
    "rail buffer": ((0.55, 0.075, 0.05), 0.56),
    "sidewalk": ((0.215, 0.206, 0.188), 0.83),
    "paving": ((0.245, 0.237, 0.226), 0.74),
    "stair limestone": ((0.33, 0.30, 0.25), 0.78),
    "painted iron": GREEN_ENAMEL,
    "green enamel": GREEN_ENAMEL,
    "rail ballast": ((0.142, 0.13, 0.113), 0.94),
    "rail sleeper": ((0.245, 0.232, 0.208), 0.85),
    "rail head": ((0.51, 0.49, 0.45), 0.25),
    "rail running band": ((0.48, 0.46, 0.42), 0.34),
    "rail shoulder": ((0.135, 0.105, 0.085), 0.64),
    "worn rail": ((0.28, 0.25, 0.22), 0.46),
    "tram slab": ((0.29, 0.28, 0.255), 0.82),
    "tram flangeway": ((0.045, 0.042, 0.037), 0.88),
    **ROOF_SURFACES,
    "solar glass": ((0.026, 0.049, 0.077), 0.23),
    "plinth stone": ((0.23, 0.215, 0.19), 0.78),
    "foundation": ((0.27, 0.26, 0.23), 0.85),
    "portal stone": ((0.40, 0.36, 0.30), 0.76),
    "window sill": ((0.39, 0.35, 0.28), 0.77),
    "wall": ((0.48, 0.40, 0.30), 0.82),
    "street base": ((0.35, 0.30, 0.24), 0.87),
    "street trim": ((0.34, 0.30, 0.25), 0.78),
    "frame": ((0.21, 0.18, 0.14), 0.65),
    "glass": ((0.018, 0.024, 0.028), PANE_ROUGHNESS),
    WINDOW_GLAZING: ((0.036, 0.042, 0.043), PANE_ROUGHNESS),
    "pine canvas": ((0.05, 0.16, 0.12), 0.92),
    "ochre canvas": ((0.39, 0.12, 0.04), 0.92),
    "awning canvas": ((0.64, 0.52, 0.32), 0.92),
    "linen curtain": ((0.74, 0.68, 0.56), 0.91),
    "interior plaster": ((0.62, 0.59, 0.51), 0.81),
    "interior floor": ((0.30, 0.28, 0.23), 0.58),
    "potting soil": ((0.084, 0.051, 0.025), 0.94),
    "timber louvre": ((0.36, 0.175, 0.070), 0.61),
    "kraft carton": ((0.43, 0.245, 0.112), 0.88),
    "book linen": ((0.57, 0.43, 0.26), 0.87),
    "book cloth": ((0.055, 0.135, 0.14), 0.85),
    "interior joinery": ((0.30, 0.17, 0.09), 0.59),
    "ivory enamel": ((0.76, 0.72, 0.60), 0.34),
    "entrance door": ((0.072, 0.048, 0.030), 0.54),
    **PARCEL_SURFACES,
    **{
        material: properties
        for profile in SAND_PROFILES.values()
        for material, properties in profile.surfaces.items()
    },
}
SURFACES["regional soil"] = SURFACES["ground"]
SURFACES[WEATHERED_CLAY_ROCK] = SURFACES["ground"]
SURFACES[CLAY_FOOTPATH] = SURFACES["unpaved path"]
SURFACES[ALGAL_FILAMENTS] = SURFACES["periphyton"]
for _, sandstone_surfaces in SANDSTONE_RECIPES.values():
    SURFACES.update(
        {mixed: SURFACES[base] for base, mixed in sandstone_surfaces.items()}
    )
SURFACES.update({mixed: SURFACES[base] for mixed, base in SAND_PARENT_BASES.items()})
SURFACES.update({mixed: SURFACES[base] for mixed, base in SAND_VEGETATION_BASES.items()})
SURFACES.update({mixed: SURFACES[base] for mixed, base in MINERAL_BASES.items()})
SURFACES.update(dict.fromkeys(MINERAL_BED_BLENDS, SURFACES[BED_MATERIAL]))
for profile in SAND_PROFILES.values():
    if mixed := SAND_BED_MATERIALS.get(profile.sand):
        SURFACES[mixed] = SURFACES[BED_MATERIAL]
        SURFACES[SAND_BED_BLENDS[mixed]] = (profile.wet, 0.88)
SURFACES.update({mixed: SURFACES[base] for base, mixed in EVAPORITE_SURFACES.items()})
SURFACES.update({mixed: SURFACES[base] for base, mixed in GLADE_SURFACES.items()})
SURFACES.update({mixed: SURFACES[base] for base, mixed in CYPRESS_FLOOR_SURFACES.items()})
SURFACES.update({mixed: SURFACES[base] for base, mixed in MANGROVE_FLOOR_SURFACES.items()})
SURFACES.update({mixed: SURFACES[base] for base, mixed in SCREE_SURFACES.items()})
SURFACES[SCREE_CLAST] = SURFACES["scree"]
SURFACES[MORAINE_GRAVEL] = ((0.126, 0.131, 0.136), 0.94)
SURFACES[MORAINE_CLAST] = ((0.173, 0.176, 0.181), 0.93)
SURFACES.update({mixed: SURFACES[base] for base, mixed in MORAINE_SURFACES.items()})
SURFACES[SHINGLE] = ROUNDED_GRAVEL.optical
SURFACES[SHINGLE_CLAST] = ((0.358, 0.345, 0.321), 0.84)
SURFACES[SHINGLE_BED] = SURFACES[BED_MATERIAL]
SURFACES[WET_SHINGLE] = (tuple(0.63 * channel for channel in ROUNDED_GRAVEL.reflectance), 0.82)
SURFACES.update({mixed: SURFACES[base] for base, mixed in SHINGLE_SURFACES.items()})
SURFACES[SCHIST] = GREENSCHIST.optical
SURFACES.update({mixed: SURFACES[base] for base, mixed in SCHIST_SURFACES.items()})
SURFACES.update({worn: SURFACES[sand] for sand, worn in SAND_WEAR_MATERIALS.items()})
SURFACES[SAND_ACCESS] = (tuple(0.97 * c for c in SURFACES["sand"][0]), 0.91)
SURFACES[FOREST_ROADSIDE] = SURFACES["forest floor"]
SURFACES[PAVEMENT_MARGIN] = SURFACES["road"]
SURFACES[OCHRE_PAVEMENT_MARGIN] = SURFACES["road"]
SURFACES[OCHRE_ROADSIDE] = OCHRE_CLAY_LOAM.optical
SURFACES[OCHRE_AGGREGATE] = COMPACTED_OCHRE.optical
SURFACES[NEEDLE_FLOOR] = SURFACES["forest floor"]
SURFACES[NEEDLE_LITTER] = ((0.154, 0.087, 0.043), 0.90)
SURFACES[NEEDLE_TRAIL] = SURFACES["unpaved path"]
SURFACES[BOREAL_MOSS_FLOOR] = SURFACES["forest floor"]
SURFACES[OBSERVED_GRAVEL_TRAIL] = SURFACES["unpaved path"]
SURFACES.update(
    dict.fromkeys(ROCKY_TRAIL_SURFACES.values(), ((0.098, 0.084, 0.068), 0.91))
)
SURFACES[NATIVE_ROAD] = SURFACES["ground"]
SURFACES[NATIVE_TREAD] = (SURFACES["ground"][0], 0.88)
for soil, road in DRY_ROAD_MATERIALS.items():
    SURFACES[road] = SURFACES[DRY_TREAD_MATERIALS[road]] = SURFACES[soil]
SURFACES.update(dict.fromkeys(TRAIL_BLEND_TARGETS, SURFACES["unpaved path"]))
SURFACES.update(dict.fromkeys(DUNE_TRAIL_SHOULDERS.values(), SURFACES["unpaved path"]))
SURFACES[SCORIA_GROUND] = SURFACES[SCORIA_TREAD] = ((0.066, 0.052, 0.047), 0.94)
SURFACES[BASALT_GROUND] = SURFACES[BASALT_TREAD] = BASALT.optical
SURFACES[BASALT_BANK] = ((0.129, 0.116, 0.103), 0.90)
SURFACES[PAHOEHOE_GROUND] = ((0.062, 0.059, 0.057), 0.81)
SURFACES[LAVA_BLOCK] = SURFACES[BASALT_GROUND]
SURFACES.update({mixed: SURFACES[base] for mixed, base in (VOLCANIC_BASES | SLAB_LAVA_BASES).items()})
SURFACES.update({mixed: SURFACES[base] for mixed, base in BASALT_BANK_BASES.items()})
STONE_MOSS_RGB = (0.047, 0.077, 0.021)
SURFACES[STONE_COVER] = ((0.230, 0.240, 0.196), 0.96)
SURFACES[CLAST_COVER] = ((0.253, 0.267, 0.224), 0.96)
SURFACES[CRUST_COVER] = ((0.278, 0.290, 0.231), 0.94)
SURFACES[ROCK_COLONIES] = ((0.54, 0.54, 0.48), 0.96)
SURFACES[WALL_WATERLINE_FILM] = ((0.088, 0.092, 0.071), 0.89)
SURFACES["bank plinth"] = SURFACES["retaining wall"]
SURFACES.update({mixed: SURFACES[base] for mixed, base in STONE_BLEND_BASES.items()})
SURFACES.update({mixed: SURFACES[base] for mixed, base in COASTAL_GRANITE_BASES.items()})
SURFACES.update(
    {mixed: SURFACES[base] for base, mixed in (MAQUIS_SURFACES | MAQUIS_FLOORS).items()}
)
SURFACES[GRASS_BANK] = SURFACES["grass"]
SURFACES[CHANNEL_BANK] = SURFACES["ground"]
SURFACES[EVAPORITE_ROAD] = SURFACES[EVAPORITE_PATH] = SURFACES[EVAPORITE_GROUND]

METALLIC = {
    "rail running band": 1.0,
    "rail shoulder": 0.55,
    "worn rail": 0.75,
    "rail head": 1.0,
    "conductor rail": 1.0,
    "contact wire": 1.0,
    "stainless steel": 1.0,
}
SPECULAR_WEIGHT = {
    name: recipe.specular for name, recipe in PLANT_MATERIALS.items() if recipe.specular != 1.0
}
BACKFACE_REFLECTANCE = {
    name: recipe.backface for name, recipe in PLANT_MATERIALS.items()
    if recipe.backface is not None
}
GROUND_BLENDS = {
    **{name: recipe.blend_to for name, recipe in PLANT_MATERIALS.items() if recipe.blend_to},
    **dict.fromkeys(SUBSTRATE_PARENTS, SUBSTRATE_MINERALS[0]),
    FOREST_ROADSIDE: ROADSIDE_AGGREGATE,
    PAVEMENT_MARGIN: ROADSIDE_AGGREGATE,
    OCHRE_PAVEMENT_MARGIN: OCHRE_AGGREGATE,
    OCHRE_ROADSIDE: OCHRE_AGGREGATE,
    CLAY_FOOTPATH: WEATHERED_CLAY_ROCK,
    COASTAL_GRANITE: TIDAL_GRANITE,
    SHEETED_GRANITE: TIDAL_GRANITE,
    **dict.fromkeys(COASTAL_GRANITE_BASES, COASTAL_GRANITE),
    SEPTARIAN_RIND: SEPTARIAN_JOINT,
    **MINERAL_ROAD_BLENDS,
    PALE_GRAVEL: "ground",
    **{rutted: SAND_WEAR_MATERIALS[sand] for rutted, sand in SAND_RUT_BASES.items()},
    **SAND_PARENT_BLENDS,
    **SAND_VEGETATION_BLENDS,
    **SAND_BED_BLENDS,
    **MINERAL_BED_BLENDS,
    **MINERAL_BLENDS,
    **SANDSTONE_BLENDS,
    **EVAPORITE_BLENDS,
    **GLADE_BLENDS,
    **CYPRESS_FLOOR_BLENDS,
    **MANGROVE_FLOOR_BLENDS,
    **SCREE_BLENDS,
    **MORAINE_BLENDS,
    **SHINGLE_BLENDS,
    **SCHIST_BLENDS,
    SHINGLE_BED: WET_SHINGLE,
    EVAPORITE_MAT_BED: EVAPORITE_MAT,
    **VOLCANIC_BLENDS,
    **dict.fromkeys(SLAB_LAVA_BASES, BASALT_BANK),
    **dict.fromkeys(BASALT_BANK_BASES, BASALT_BANK),
    **dict.fromkeys(SHORE_STONE_BASES, STONE_COVER),
    RETAINING_RUNOFF_SURFACE: WALL_WATERLINE_FILM,
    **dict.fromkeys(DAMP_STONE_BASES, ROCK_COLONIES),
    **dict.fromkeys(CRUST_BASES, CRUST_COVER),
    VERGE_STONE: CLAST_COVER,
    MOSS_MAT: "forest floor",
    BOREAL_MOSS_FLOOR: MOSS_MAT,
    NEEDLE_FLOOR: NEEDLE_LITTER,
    NEEDLE_TRAIL: "forest floor",
    nitida.ROOT: "unpaved path",
    **dict.fromkeys(MAQUIS_SURFACES.values(), MAQUIS_COVER),
    **dict.fromkeys(MAQUIS_FLOORS.values(), MAQUIS_FLOOR),
    NATIVE_ROAD: NATIVE_TREAD,
    **DRY_TREAD_MATERIALS,
    EVAPORITE_ROAD: EVAPORITE_TREAD,
    EVAPORITE_PATH: EVAPORITE_TREAD,
    "submerged mixed bed": "submerged bedrock",
    MATTE_BED: DEAD_MATTE,
    REEF_BED_MATERIAL: REEF_STONE_MATERIAL,
    CARBONATE_REEF_BED: CARBONATE_REEF_STONE,
    LAGOON_BED: LAGOON_HARDGROUND,
    "submerged rock": "periphyton",
    LAKESHORE_FILM_ROCK: "periphyton",
    "birch forest footpath": "birch forest floor",
    "sonoran footpath": "sonoran gravelly soil",
    "mangrove margin": MANGROVE_SEDIMENT,
    "meadow": "forest floor",
    GRASS_BANK: "ground",
    "unpaved path": "forest floor",
    OBSERVED_GRAVEL_TRAIL: FINE_GRAVEL,
    **dict.fromkeys(ROCKY_TRAIL_SURFACES.values(), "unpaved path"),
    **TRAIL_BLEND_TARGETS,
    **{
        name: TRAIL_BLEND_TARGETS[material]
        for (_, material), name in DUNE_TRAIL_SHOULDERS.items()
    },
    "pavement paint": "road",
    "sidewalk": "ground",
    "paving": "ground",
    "unpaved road": "ground",
    "savanna unpaved road": "dry savanna soil",
    "patagonian unpaved road": "patagonian gravel soil",
    "mojave unpaved road": "mojave gravelly sand",
    "mojave footpath": "mojave gravelly sand",
    DRY_CLAY: SAND_PROFILES["namib-dune"].sand,
    **{profile.tread: profile.sand for profile in SAND_PROFILES.values()},
    **{
        profile.sand: profile.margin_ground or "ground"
        for profile in SAND_PROFILES.values()
        if profile.transition_m
    },
    **{
        profile.tread_margin: "unpaved path"
        for profile in SAND_PROFILES.values()
        if profile.tread_transition_width
    },
}
SHOULDER_TARGET_BLEND = 1
TREAD_EDGE_BLEND = 2
SUBSTRATE_AREA_BLEND = 3
SECONDARY_GROUND_BLENDS = {
    **dict.fromkeys(SUBSTRATE_PARENTS, (SUBSTRATE_MINERALS[1], SUBSTRATE_AREA_BLEND)),
    **dict.fromkeys(
        (*SALT_WORN_SURFACES.values(), SALT_ROAD_SURFACE),
        (SALT_TREAD, SHOULDER_TARGET_BLEND),
    ),
    SHEETED_GRANITE: (GRANITE_LICHEN, TREAD_EDGE_BLEND),
    **dict.fromkeys(COASTAL_GRANITE_BASES, (GRANITE_LICHEN, SHOULDER_TARGET_BLEND)),
    CRUST_SURFACES[WEATHERED_GRANITE]: (GRANITIC_GRUS_SURFACE, TREAD_EDGE_BLEND),
    **dict.fromkeys(DAMP_STONE_BASES, (MOSS_MAT, TREAD_EDGE_BLEND)),
    RETAINING_RUNOFF_SURFACE: (MOSS_MAT, TREAD_EDGE_BLEND),
    **dict.fromkeys(SCHIST_BLENDS, (MOSS_MAT, SHOULDER_TARGET_BLEND)),
    SLAB_LAVA_SURFACES["forest floor"]: (MOSS_MAT, SHOULDER_TARGET_BLEND),
    NEEDLE_TRAIL: (NEEDLE_LITTER, SHOULDER_TARGET_BLEND),
    OBSERVED_GRAVEL_TRAIL: ("forest floor", TREAD_EDGE_BLEND),
    PALE_GRAVEL: (LOOSE_GRAVEL, TREAD_EDGE_BLEND),
    **{sand: (clay, TREAD_EDGE_BLEND) for sand, clay in SAND_EROSION_BLENDS.items()},
    **{
        material: (GROUND_BLENDS[base], TREAD_EDGE_BLEND)
        for base, material in ROCKY_TRAIL_SURFACES.items()
    },
    **{
        name: (sand, SHOULDER_TARGET_BLEND)
        for (sand, _), name in DUNE_TRAIL_SHOULDERS.items()
    },
    **{
        profile.tread_margin: (profile.sand, TREAD_EDGE_BLEND)
        for profile in SAND_PROFILES.values()
        if profile.vegetation_margin_m and profile.tread_transition_m
    },
}
# Fade the adjacent low cover over the outer third of a dusty walk margin.
# The fitted soil contact supplies the mask. Hard joints have zero dust.
WALK_COVER = dict.fromkeys(("sidewalk", "paving"), (3 / WALK_DUST_FRACTION, -2))
# Dust persists around raised soil grains and in patches of loose material.
# Exponent at zero texture value, texture gain, relief gain per metre, lower bound.
WALK_DUST_FALLOFF = (3.95, -3.6, -138., 0.55)
LANDSCAPE_BLEND = {
    **WALK_COVER,
    CLAY_FOOTPATH: (0.19, 0.81),
    NATIVE_ROAD: (-1, 0),
    **dict.fromkeys(TRAIL_BLEND_TARGETS, (1, 0)),
    **{ROCKY_TRAIL_SURFACES[name]: (1, 0) for name in TRAIL_BLEND_TARGETS},
    **dict.fromkeys(SCREE_BLENDS, (-1, 1)),
    **dict.fromkeys(SANDSTONE_OUTCROP_SURFACES, (-1, 1)),
}
LANDSCAPE_SUBSTRATES = frozenset((PALE_GRAVEL,))
DIFFUSE_TRANSMISSION = {
    "linen curtain": 0.24,
    **{
        name: recipe.transmission for name, recipe in PLANT_MATERIALS.items()
        if recipe.transmission is not None
    },
    "foliage": 0.32,
    "grass blades": 0.34,
    "grass pale blades": 0.34,
    "marsh grass blades": 0.31,
    "marsh straw blades": 0.18,
    "maquis evergreen leaves": 0.18,
    "fynbos broad leaves": 0.20,
    "fynbos olive leaves": 0.17,
    "fynbos heath leaves": 0.24,
    "fynbos heath tips": 0.24,
    "restio culms": 0.22,
    "maquis green grass": 0.29,
    "maquis dry grass": 0.17,
    "savanna grass blades": 0.34,
    "savanna straw blades": 0.19,
    "tussock green blades": 0.32,
    "tussock straw blades": 0.19,
    "patagonian grass blades": 0.31,
    "patagonian straw blades": 0.20,
    "steppe grass blades": 0.31,
    "steppe straw blades": 0.18,
    "mojave grass blades": 0.23,
    "mojave straw blades": 0.17,
    "bog grass blades": 0.30,
    "bog grass straw": 0.16,
    "silvergrass blades": 0.32,
    "silvergrass straw": 0.18,
    "meadow blades": 0.42,
    "woodland ferns": 0.36,
    ROCK_FERN: 0.41,
    "woodland grasses": 0.34,
    "woodland low leaves": 0.31,
    DRY_GROUND_FORB: 0.23,
    CURED_GROUND_FORB: 0.13,
    "borneo aroid": 0.35,
    "lomas herb leaves": 0.28,
    "lomas vine leaves": 0.34,
    "borneo forest sedge": 0.34,
    "bank sedge": 0.39,
    "reed leaves": 0.42,
    "milfoil": 0.37,
    "pondweed": 0.32,
    "water lily": 0.20,
    "young water lily": 0.24,
    "water lily underside": 0.16,
    "shrub leaves": 0.29,
    "sclerophyll shrub crown": 0.14,
    "sclerophyll shrub tips crown": 0.20,
    "patagonian shrub leaves": 0.21,
    "sapling leaves": 0.35,
}


def surface_emission(name, exterior_entrance_light_level=1.0):
    emission = SURFACE_EMISSION.get(name, (0.0, 0.0, 0.0))
    if name == EXTERIOR_ENTRANCE_LIGHT_LENS:
        return tuple(value * exterior_entrance_light_level for value in emission)
    return emission


def surface_properties(name):
    base, separator, encoded = name.partition(" #")
    base = SAND_RUT_BASES.get(base, base)
    base = SUBSTRATE_PARENTS.get(base, base)
    rgb, roughness = SURFACES[base]
    if separator:
        rgb = tuple(srgb_to_linear(colour(("#" + encoded,))))
        if base == "street base":
            rgb = tuple(0.72 * channel + 0.025 for channel in rgb)
    return base, rgb, roughness
