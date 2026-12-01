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
from outshine.materials.deadwood import BARK, HEARTWOOD
from outshine.materials.dry_clay import DRY_CLAY
from outshine.materials.leaf_litter import FALLEN_LEAF_SURFACES
from outshine.materials.posidonia_matte import DEAD_MATTE, MATTE_BED
from outshine.terrain.bank_cover import GRASS_BANK
from outshine.terrain.coastal_granite import COASTAL_GRANITE, TIDAL_GRANITE
from outshine.terrain.evaporite import (
    EVAPORITE_BLENDS,
    EVAPORITE_GROUND,
    EVAPORITE_PATH,
    EVAPORITE_ROAD,
    EVAPORITE_SURFACES,
    EVAPORITE_TREAD,
)
from outshine.terrain.forest_roadside import FOREST_ROADSIDE, ROADSIDE_AGGREGATE
from outshine.terrain.land_cover import (
    MAQUIS_COVER,
    MAQUIS_FLOOR,
    MAQUIS_FLOORS,
    MAQUIS_SURFACES,
    PARCEL_SURFACES,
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
from outshine.terrain.native_tracks import (
    DRY_ROAD_MATERIALS,
    DRY_TREAD_MATERIALS,
    NATIVE_ROAD,
    NATIVE_TREAD,
)
from outshine.terrain.open_trails import (
    DUNE_TRAIL_SHOULDERS,
    FINE_GRAVEL,
    OBSERVED_GRAVEL_TRAIL,
    ROCKY_TRAIL_SURFACES,
    TRAIL_BLEND_TARGETS,
)
from outshine.terrain.sandstone import (
    KORBOUS_SANDSTONE_BLOCK,
    PARACAS_AMBO_DETAIL,
    PARACAS_YUMAQUE_DETAIL,
    PENINSULA_SANDSTONE_DETAIL,
    SANDSTONE_BLENDS,
    SANDSTONE_BLOCK,
    SANDSTONE_DETAIL,
    SANDSTONE_RECIPES,
    SERRA_SANDSTONE_DETAIL,
    WADI_SANDSTONE_BLOCK,
    WADI_SANDSTONE_DETAIL,
)
from outshine.terrain.stone_cover import (
    CLAST_COVER,
    CRUST_BASES,
    CRUST_COVER,
    DAMP_STONE_BASES,
    ROCK_COLONIES,
    SHORE_STONE_BASES,
    STONE_BLEND_BASES,
    STONE_COVER,
)
from outshine.terrain.stone_treads import QUARTZ_TREAD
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
from outshine.vegetation.bryophytes import BARK_MOSS, BOREAL_MOSS_FLOOR, MOSS_MAT
from outshine.vegetation.guinean_forest import BARK as GUINEAN_BARK
from outshine.vegetation.plants.atriplex import lindleyi, vesicaria
from outshine.vegetation.plants.blechnum import loxense
from outshine.vegetation.plants.cinnagrostis import intermedia
from outshine.vegetation.plants.cocos import nucifera
from outshine.vegetation.plants.fitzroya import cupressoides
from outshine.vegetation.plants.hymenophyllum import umbratile
from outshine.vegetation.plants.juniperus.virginiana import REDCEDAR
from outshine.vegetation.plants.maireana import pyramidata
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.scaevola import taccada
from outshine.water.optics import BED_ALBEDO, BED_MATERIAL
from outshine.water.surveyed_reef import (
    CARBONATE_REEF_BED,
    CARBONATE_REEF_STONE,
    LAGOON_BED,
    LAGOON_HARDGROUND,
    REEF_BED_MATERIAL,
    REEF_STONE_MATERIAL,
)

GLASS_IOR = 1.52
WATER_IOR = 1.333
WATER_MATERIALS = ("water", "regional water")
PATAGONIAN_GRAVEL = ((0.139, 0.117, 0.083), 0.93)

# Linear reflectance, perceptual roughness.
SURFACES = {
    "bridge deck": ((0.23, 0.22, 0.20), 0.82),
    "bridge structural concrete": ((0.48, 0.46, 0.41), 0.84),
    "bridge stay jacket": ((0.095, 0.091, 0.087), 0.74),
    "bridge limestone": ((0.54, 0.51, 0.44), 0.76),
    "balustrade limestone": ((0.59, 0.56, 0.50), 0.72),
    "retaining wall": ((0.285, 0.247, 0.186), 0.87),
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
    "conductor rail": ((0.33, 0.31, 0.28), 0.36),
    "conductor insulator": ((0.42, 0.37, 0.28), 0.47),
    "station wall panel": ((0.61, 0.649, 0.649), 0.54),
    "station passage ceiling": ((0.48, 0.51, 0.53), 0.81),
    "station terrazzo": ((0.38, 0.387, 0.374), 0.67),
    "platform nosing": ((0.71, 0.711, 0.666), 0.83),
    "platform tactile": ((0.63, 0.45, 0.052), 0.78),
    "oak bark": ((0.135, 0.098, 0.070), 0.91),
    reticulata.BARK: ((0.218, 0.104, 0.051), 0.87),
    reticulata.FOLIAGE: ((0.064, 0.141, 0.044), 0.81),
    nitida.BARK: ((0.151, 0.139, 0.129), 0.89),
    nitida.ROOT: ((0.15, 0.104, 0.071), 0.94),
    nitida.FOLIAGE: ((0.052, 0.143, 0.040), 0.66),
    "beech bark": ((0.158, 0.150, 0.131), 0.84),
    "borneo broadleaf bark": ((0.246, 0.233, 0.203), 0.81),
    GUINEAN_BARK: ((0.263, 0.203, 0.145), 0.89),
    "eucalypt fibrous bark": ((0.169, 0.112, 0.077), 0.93),
    "eucalypt pale bark": ((0.435, 0.419, 0.377), 0.83),
    "woollybutt leaves": ((0.102, 0.198, 0.058), 0.72),
    "stringybark leaves": ((0.124, 0.192, 0.071), 0.79),
    "chestnut bark": ((0.078, 0.071, 0.063), 0.92),
    "spruce bark": ((0.078, 0.054, 0.038), 0.91),
    "Scots pine bark": ((0.144, 0.075, 0.041), 0.90),
    f"{REDCEDAR} bark": ((0.132, 0.085, 0.064), 0.91),
    "umbrella thorn bark": ((0.118, 0.102, 0.082), 0.89),
    "umbrella thorn foliage": ((0.105, 0.165, 0.045), 0.74),
    "umbrella thorn shaded foliage": ((0.067, 0.110, 0.034), 0.76),
    BARK: ((0.053, 0.045, 0.038), 0.94),
    HEARTWOOD: ((0.203, 0.172, 0.140), 0.93),
    "joshua tree bark": ((0.144, 0.116, 0.086), 0.92),
    "mojave yucca bark": ((0.133, 0.109, 0.077), 0.91),
    "joshua tree leaves": ((0.180, 0.219, 0.087), 0.75),
    "mojave yucca leaves": ((0.121, 0.156, 0.048), 0.75),
    "yucca dead leaves": ((0.242, 0.169, 0.087), 0.93),
    "soaptree yucca bark": ((0.139, 0.108, 0.073), 0.89),
    "soaptree yucca leaves": ((0.191, 0.256, 0.094), 0.76),
    "soaptree yucca stalk": ((0.164, 0.110, 0.052), 0.89),
    "dune shrub wood": ((0.163, 0.132, 0.094), 0.91),
    "saxaul bark": ((0.147, 0.112, 0.071), 0.87),
    "saxaul shoots": ((0.123, 0.150, 0.070), 0.76),
    "retama bark": ((0.127, 0.094, 0.062), 0.90),
    "retama shoots": ((0.175, 0.186, 0.092), 0.78),
    "lavender wood": ((0.118, 0.092, 0.068), 0.92),
    "lavender winter leaves": ((0.153, 0.172, 0.110), 0.92),
    "skunkbush leaves": ((0.122, 0.195, 0.073), 0.76),
    "curatella bark": ((0.254, 0.220, 0.179), 0.92),
    "curatella leaves": ((0.102, 0.188, 0.048), 0.77),
    "davilla leaves": ((0.137, 0.213, 0.068), 0.84),
    "frosted mint leaves": ((0.180, 0.225, 0.151), 0.87),
    "saltbush leaves": ((0.221, 0.260, 0.191), 0.89),
    pyramidata.FOLIAGE: ((0.154, 0.197, 0.168), 0.89),
    vesicaria.FOLIAGE: ((0.205, 0.249, 0.167), 0.89),
    lindleyi.FOLIAGE: ((0.168, 0.235, 0.120), 0.85),
    "blackbrush wood": ((0.091, 0.084, 0.075), 0.93),
    "blackbrush leaves": ((0.103, 0.123, 0.074), 0.86),
    "pinyon bark": ((0.126, 0.101, 0.076), 0.93),
    "pinyon needles": ((0.098, 0.144, 0.060), 0.76),
    "limber pine bark": ((0.150, 0.135, 0.116), 0.91),
    "limber pine needles": ((0.072, 0.136, 0.063), 0.73),
    "bald cypress bark": ((0.157, 0.142, 0.128), 0.92),
    "bald cypress foliage": ((0.118, 0.202, 0.056), 0.72),
    "wax palm stipe": ((0.515, 0.499, 0.456), 0.75),
    "wax palm leaf scars": ((0.285, 0.271, 0.238), 0.81),
    "wax palm rachis": ((0.268, 0.276, 0.149), 0.73),
    "wax palm pinnae": ((0.137, 0.203, 0.064), 0.61),
    "kentia palm bark": ((0.218, 0.216, 0.175), 0.82),
    "kentia palm leaf scars": ((0.276, 0.273, 0.221), 0.79),
    "kentia palm rachis": ((0.241, 0.295, 0.119), 0.69),
    "kentia palm pinnae": ((0.108, 0.231, 0.054), 0.53),
    nucifera.STIPE: ((0.257, 0.231, 0.174), 0.81),
    nucifera.SCARS: ((0.160, 0.134, 0.092), 0.86),
    nucifera.RACHIS: ((0.253, 0.311, 0.106), 0.61),
    nucifera.PINNAE: ((0.134, 0.220, 0.041), 0.51),
    nucifera.DRY_PINNAE: ((0.290, 0.209, 0.066), 0.74),
    taccada.FOLIAGE: ((0.080, 0.219, 0.045), 0.54),
    CYPRESS_LITTER: ((0.052, 0.046, 0.038), 0.88),
    DAMP_TWIG: ((0.069, 0.051, 0.041), 0.91),
    WEATHERED_TWIG: ((0.177, 0.143, 0.112), 0.91),
    **FALLEN_LEAF_SURFACES,
    "bitterbrush wood": ((0.156, 0.121, 0.096), 0.92),
    "bitterbrush leaves": ((0.119, 0.163, 0.086), 0.84),
    "muller oak bark": ((0.110, 0.101, 0.085), 0.90),
    "muller oak leaves": ((0.112, 0.154, 0.083), 0.82),
    "holm oak bark": ((0.097, 0.086, 0.074), 0.91),
    "holm oak leaves": ((0.094, 0.120, 0.058), 0.76),
    "cork oak bark": ((0.129, 0.101, 0.077), 0.95),
    "cork oak leaves": ((0.080, 0.118, 0.059), 0.71),
    "foliage": ((0.095, 0.205, 0.044), 0.52),
    "spruce foliage": ((0.049, 0.121, 0.032), 0.60),
    "Scots pine foliage": ((0.060, 0.126, 0.073), 0.64),
    f"{REDCEDAR} foliage": ((0.063, 0.117, 0.032), 0.64),
    "redwood bark": ((0.172, 0.084, 0.046), 0.88),
    cupressoides.BARK: ((0.204, 0.093, 0.046), 0.91),
    cupressoides.FOLIAGE: ((0.061, 0.128, 0.045), 0.72),
    umbratile.LAMINA: ((0.055, 0.198, 0.035), 0.63),
    "redwood foliage": ((0.046, 0.112, 0.039), 0.77),
    "redwood fern": ((0.061, 0.163, 0.033), 0.78),
    "red mangrove bark": ((0.108, 0.071, 0.049), 0.87),
    "black mangrove bark": ((0.087, 0.074, 0.062), 0.91),
    "red mangrove leaves": ((0.082, 0.171, 0.041), 0.48),
    "black mangrove leaves": ((0.097, 0.166, 0.057), 0.56),
    "mangrove sediment": ((0.146, 0.117, 0.075), 0.89),
    "mangrove margin": ((0.097, 0.145, 0.043), 0.90),
    "mountain birch bark": ((0.435, 0.407, 0.352), 0.93),
    "mountain birch leaves": ((0.100, 0.221, 0.047), 0.58),
    "bilberry leaves": ((0.126, 0.226, 0.057), 0.62),
    "lingonberry leaves": ((0.079, 0.177, 0.046), 0.49),
    "crowberry leaves": ((0.074, 0.143, 0.037), 0.66),
    "birch forest floor": ((0.109, 0.132, 0.052), 0.94),
    "birch forest footpath": ((0.169, 0.141, 0.099), 0.94),
    "saguaro skin": ((0.133, 0.173, 0.060), 0.78),
    "saguaro areoles": ((0.295, 0.246, 0.142), 0.91),
    "foothill palo verde wood": ((0.153, 0.169, 0.056), 0.88),
    "foothill palo verde leaves": ((0.232, 0.254, 0.040), 0.78),
    "triangleleaf bursage wood": ((0.181, 0.136, 0.082), 0.92),
    "triangleleaf bursage leaves": ((0.185, 0.208, 0.106), 0.86),
    "sonoran gravelly soil": ((0.229, 0.171, 0.117), 0.92),
    "sonoran footpath": ((0.270, 0.198, 0.126), 0.91),
    "regional soil": ((0.19, 0.16, 0.105), 0.95),
    DRY_CLAY: ((0.49, 0.445, 0.36), 0.92),
    "grass": ((0.097, 0.145, 0.043), 0.9),
    "grass blades": ((0.083, 0.165, 0.037), 0.86),
    "grass pale blades": ((0.147, 0.201, 0.058), 0.87),
    "spinifex leaves": ((0.320, 0.355, 0.239), 0.86),
    "spinifex stolons": ((0.214, 0.152, 0.081), 0.92),
    "spinifex seed heads": ((0.420, 0.348, 0.194), 0.89),
    "pingao leaves": ((0.315, 0.312, 0.079), 0.84),
    "pingao golden leaves": ((0.529, 0.268, 0.052), 0.88),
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
    intermedia.GREEN_BLADES: (intermedia.GREEN_RGB, 0.84),
    intermedia.DRY_BLADES: (intermedia.DRY_RGB, 0.91),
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
    "tree fern caudex": ((0.055, 0.044, 0.027), 0.91),
    "tree fern rachis": ((0.121, 0.084, 0.035), 0.74),
    "tree fern pinnules": ((0.063, 0.165, 0.025), 0.68),
    "kiokio rachis": ((0.234, 0.099, 0.081), 0.79),
    "kiokio sterile pinnae": ((0.082, 0.222, 0.038), 0.59),
    "kiokio fertile pinnae": ((0.124, 0.189, 0.045), 0.72),
    loxense.STOCK: ((0.071, 0.039, 0.022), 0.95),
    loxense.RACHIS: ((0.173, 0.063, 0.029), 0.84),
    loxense.STERILE: ((0.054, 0.167, 0.031), 0.66),
    loxense.FERTILE: ((0.094, 0.161, 0.041), 0.74),
    "woodland grasses": ((0.127, 0.174, 0.043), 0.89),
    "gyp grama blades": ((0.146, 0.208, 0.065), 0.81),
    "gyp grama straw": ((0.301, 0.232, 0.110), 0.91),
    "alkali sacaton blades": ((0.159, 0.219, 0.079), 0.83),
    "alkali sacaton straw": ((0.344, 0.280, 0.149), 0.90),
    "woodland low leaves": ((0.073, 0.146, 0.030), 0.73),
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
    "turtle grass": ((0.082, 0.170, 0.050), 0.66),
    "shoal grass": ((0.104, 0.203, 0.069), 0.72),
    "posidonia": ((0.064, 0.139, 0.027), 0.62),
    "posidonia old leaf": ((0.138, 0.168, 0.047), 0.73),
    "giant kelp holdfast": ((0.096, 0.061, 0.026), 0.82),
    "giant kelp stipe": ((0.197, 0.112, 0.036), 0.72),
    "giant kelp float": ((0.244, 0.158, 0.042), 0.54),
    "giant kelp blade": ((0.224, 0.152, 0.041), 0.68),
    "giant kelp canopy": ((0.169, 0.104, 0.025), 0.46),
    "giant kelp canopy underside": ((0.217, 0.135, 0.037), 0.61),
    "shrub wood": ((0.10, 0.073, 0.047), 0.83),
    "shrub leaves": ((0.067, 0.177, 0.037), 0.62),
    "patagonian shrub wood": ((0.103, 0.079, 0.060), 0.92),
    "patagonian shrub leaves": ((0.106, 0.142, 0.064), 0.75),
    "sapling leaves": ((0.102, 0.199, 0.043), 0.58),
    "regional wood": ((0.044, 0.093, 0.036), 0.89),
    "needle crown": ((0.035, 0.064, 0.025), 0.86),
    f"{REDCEDAR} crown": ((0.055, 0.088, 0.027), 0.84),
    "regional water": ((0.028, 0.084, 0.095), 0.09),
    BED_MATERIAL: (BED_ALBEDO, 0.92),
    MATTE_BED: (BED_ALBEDO, 0.92),
    DEAD_MATTE: ((0.222, 0.159, 0.109), 0.90),
    "submerged mixed bed": (BED_ALBEDO, 0.92),
    "submerged bedrock": ((0.233, 0.163, 0.083), 0.87),
    LIMESTONE_GLADES: ((0.38, 0.364, 0.332), 0.91),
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
    "ground": ((0.105, 0.073, 0.046), 0.92),
    EVAPORITE_GROUND: ((0.174, 0.108, 0.073), 0.94),
    EVAPORITE_TREAD: ((0.204, 0.133, 0.089), 0.90),
    SANDSTONE_DETAIL: ((0.163, 0.102, 0.073), 0.88),
    SERRA_SANDSTONE_DETAIL: ((0.240, 0.193, 0.156), 0.89),
    WADI_SANDSTONE_DETAIL: ((0.215, 0.126, 0.091), 0.89),
    PARACAS_AMBO_DETAIL: ((0.105, 0.102, 0.085), 0.91),
    PARACAS_YUMAQUE_DETAIL: ((0.205, 0.158, 0.109), 0.91),
    WADI_REGOLITH: ((0.285, 0.174, 0.112), 0.94),
    SANDSTONE_BLOCK: ((0.179, 0.121, 0.091), 0.92),
    QUARTZ_TREAD: ((0.308, 0.258, 0.190), 0.88),
    PENINSULA_SANDSTONE_DETAIL: ((0.333, 0.290, 0.230), 0.91),
    KORBOUS_SANDSTONE_BLOCK: ((0.278, 0.244, 0.195), 0.89),
    WADI_SANDSTONE_BLOCK: ((0.240, 0.142, 0.097), 0.90),
    "dry savanna soil": ((0.177, 0.108, 0.060), 0.94),
    "patagonian gravel soil": PATAGONIAN_GRAVEL,
    "patagonian footpath": PATAGONIAN_GRAVEL,
    "mojave gravelly sand": ((0.248, 0.193, 0.133), 0.94),
    "granodiorite rock": ((0.291, 0.252, 0.203), 0.88),
    COASTAL_GRANITE: ((0.245, 0.211, 0.192), 0.87),
    TIDAL_GRANITE: ((0.419, 0.369, 0.307), 0.81),
    "glacial granodiorite block": ((0.183, 0.191, 0.193), 0.90),
    VERGE_STONE: ((0.225, 0.222, 0.204), 0.90),
    "submerged rock": ((0.267, 0.237, 0.187), 0.86),
    "periphyton": ((0.112, 0.119, 0.048), 0.88),
    "summit granite": ((0.238, 0.234, 0.225), 0.83),
    "alpine heath leaves": ((0.070, 0.099, 0.035), 0.69),
    "alpine myrtle leaves": ((0.091, 0.114, 0.049), 0.65),
    "mojave footpath": ((0.272, 0.213, 0.151), 0.91),
    "forest floor": ((0.098, 0.073, 0.047), 0.91),
    MOSS_MAT: ((0.086, 0.142, 0.030), 0.91),
    BARK_MOSS: ((0.105, 0.136, 0.026), 0.91),
    FINE_GRAVEL: ((0.254, 0.225, 0.181), 0.91),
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
    "pavement paint": ((0.62, 0.61, 0.55), 0.77),
    "platform warning": ((0.65, 0.47, 0.065), 0.81),
    "rail buffer": ((0.55, 0.075, 0.05), 0.56),
    "sidewalk": ((0.215, 0.206, 0.188), 0.83),
    "paving": ((0.245, 0.237, 0.226), 0.74),
    "stair limestone": ((0.33, 0.30, 0.25), 0.78),
    "painted iron": ((0.055, 0.11, 0.081), 0.45),
    "rail ballast": ((0.142, 0.13, 0.113), 0.94),
    "rail sleeper": ((0.245, 0.232, 0.208), 0.85),
    "rail head": ((0.51, 0.49, 0.45), 0.25),
    "tram slab": ((0.29, 0.28, 0.255), 0.82),
    "tram flangeway": ((0.045, 0.042, 0.037), 0.88),
    "roof": ((0.20, 0.10, 0.06), 0.77),
    "roof tile": ((0.235, 0.089, 0.052), 0.82),
    "foundation": ((0.27, 0.26, 0.23), 0.85),
    "portal stone": ((0.40, 0.36, 0.30), 0.76),
    "window sill": ((0.39, 0.35, 0.28), 0.77),
    "wall": ((0.48, 0.40, 0.30), 0.82),
    "street base": ((0.35, 0.30, 0.24), 0.87),
    "street trim": ((0.34, 0.30, 0.25), 0.78),
    "frame": ((0.21, 0.18, 0.14), 0.65),
    "glass": ((0.018, 0.024, 0.028), 0.13),
    "entrance door": ((0.072, 0.048, 0.030), 0.54),
    **PARCEL_SURFACES,
    **{
        material: properties
        for profile in SAND_PROFILES.values()
        for material, properties in profile.surfaces.items()
    },
}
for _, sandstone_surfaces in SANDSTONE_RECIPES.values():
    SURFACES.update(
        {mixed: SURFACES[base] for base, mixed in sandstone_surfaces.items()}
    )
SURFACES.update({mixed: SURFACES[base] for mixed, base in SAND_PARENT_BASES.items()})
SURFACES.update({mixed: SURFACES[base] for mixed, base in SAND_VEGETATION_BASES.items()})
for profile in SAND_PROFILES.values():
    if mixed := SAND_BED_MATERIALS.get(profile.sand):
        SURFACES[mixed] = SURFACES[BED_MATERIAL]
        SURFACES[SAND_BED_BLENDS[mixed]] = (profile.wet, 0.88)
SURFACES.update({mixed: SURFACES[base] for base, mixed in EVAPORITE_SURFACES.items()})
SURFACES.update({mixed: SURFACES[base] for base, mixed in GLADE_SURFACES.items()})
SURFACES.update({mixed: SURFACES[base] for base, mixed in CYPRESS_FLOOR_SURFACES.items()})
SURFACES.update({mixed: SURFACES[base] for base, mixed in SCREE_SURFACES.items()})
SURFACES[SCREE_CLAST] = SURFACES["scree"]
SURFACES.update({worn: SURFACES[sand] for sand, worn in SAND_WEAR_MATERIALS.items()})
SURFACES[SAND_ACCESS] = (tuple(0.97 * c for c in SURFACES["sand"][0]), 0.91)
SURFACES[FOREST_ROADSIDE] = SURFACES["forest floor"]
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
SURFACES[BASALT_GROUND] = SURFACES[BASALT_TREAD] = ((0.058, 0.050, 0.046), 0.90)
SURFACES[BASALT_BANK] = ((0.129, 0.116, 0.103), 0.90)
SURFACES[PAHOEHOE_GROUND] = ((0.062, 0.059, 0.057), 0.81)
SURFACES[LAVA_BLOCK] = SURFACES[BASALT_GROUND]
SURFACES.update({mixed: SURFACES[base] for mixed, base in VOLCANIC_BASES.items()})
SURFACES.update({mixed: SURFACES[base] for mixed, base in BASALT_BANK_BASES.items()})
STONE_MOSS_RGB = (0.047, 0.077, 0.021)
SURFACES[STONE_COVER] = ((0.230, 0.240, 0.196), 0.96)
SURFACES[CLAST_COVER] = ((0.253, 0.267, 0.224), 0.96)
SURFACES[CRUST_COVER] = ((0.278, 0.290, 0.231), 0.94)
SURFACES[ROCK_COLONIES] = ((0.54, 0.54, 0.48), 0.96)
SURFACES.update({mixed: SURFACES[base] for mixed, base in STONE_BLEND_BASES.items()})
SURFACES.update(
    {mixed: SURFACES[base] for base, mixed in (MAQUIS_SURFACES | MAQUIS_FLOORS).items()}
)
SURFACES[GRASS_BANK] = SURFACES["grass"]
SURFACES[CHANNEL_BANK] = SURFACES["ground"]
SURFACES[EVAPORITE_ROAD] = SURFACES[EVAPORITE_PATH] = SURFACES[EVAPORITE_GROUND]

METALLIC = {"rail head": 1.0, "conductor rail": 1.0, "stainless steel": 1.0}
BACKFACE_REFLECTANCE = {"muller oak leaves": (0.289, 0.322, 0.261)}
BACKFACE_REFLECTANCE["holm oak leaves"] = (0.235, 0.251, 0.190)
BACKFACE_REFLECTANCE["cork oak leaves"] = (0.220, 0.243, 0.189)
BACKFACE_REFLECTANCE["bitterbrush leaves"] = (0.225, 0.252, 0.196)
BACKFACE_REFLECTANCE["woollybutt leaves"] = (0.231, 0.283, 0.137)
BACKFACE_REFLECTANCE["tree fern pinnules"] = (0.119, 0.221, 0.056)
BACKFACE_REFLECTANCE["kiokio sterile pinnae"] = (0.119, 0.243, 0.065)
BACKFACE_REFLECTANCE["kiokio fertile pinnae"] = (0.183, 0.099, 0.052)
BACKFACE_REFLECTANCE[loxense.STERILE] = (0.108, 0.197, 0.048)
BACKFACE_REFLECTANCE[loxense.FERTILE] = (0.154, 0.087, 0.036)
BACKFACE_REFLECTANCE[reticulata.FOLIAGE] = (0.213, 0.247, 0.147)
BACKFACE_REFLECTANCE[nitida.FOLIAGE] = (0.134, 0.225, 0.095)
BACKFACE_REFLECTANCE["wax palm pinnae"] = (0.305, 0.347, 0.210)
BACKFACE_REFLECTANCE["kentia palm pinnae"] = (0.163, 0.277, 0.093)
BACKFACE_REFLECTANCE[nucifera.PINNAE] = (0.210, 0.280, 0.069)
BACKFACE_REFLECTANCE[taccada.FOLIAGE] = (0.131, 0.267, 0.070)
GROUND_BLENDS = {
    FOREST_ROADSIDE: ROADSIDE_AGGREGATE,
    COASTAL_GRANITE: TIDAL_GRANITE,
    **MINERAL_ROAD_BLENDS,
    PALE_GRAVEL: "ground",
    **{rutted: SAND_WEAR_MATERIALS[sand] for rutted, sand in SAND_RUT_BASES.items()},
    **SAND_PARENT_BLENDS,
    **SAND_VEGETATION_BLENDS,
    **SAND_BED_BLENDS,
    **SANDSTONE_BLENDS,
    **EVAPORITE_BLENDS,
    **GLADE_BLENDS,
    **CYPRESS_FLOOR_BLENDS,
    **SCREE_BLENDS,
    **VOLCANIC_BLENDS,
    **dict.fromkeys(BASALT_BANK_BASES, BASALT_BANK),
    **dict.fromkeys(SHORE_STONE_BASES, STONE_COVER),
    **dict.fromkeys(DAMP_STONE_BASES, ROCK_COLONIES),
    **dict.fromkeys(CRUST_BASES, CRUST_COVER),
    VERGE_STONE: CLAST_COVER,
    MOSS_MAT: "forest floor",
    BOREAL_MOSS_FLOOR: MOSS_MAT,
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
    "birch forest footpath": "birch forest floor",
    "sonoran footpath": "sonoran gravelly soil",
    "mangrove margin": "mangrove sediment",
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
    "sidewalk": "ground",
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
SECONDARY_GROUND_BLENDS = {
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
LANDSCAPE_BLEND = {
    NATIVE_ROAD: (-1, 0),
    **dict.fromkeys(TRAIL_BLEND_TARGETS, (1, 0)),
    **{ROCKY_TRAIL_SURFACES[name]: (1, 0) for name in TRAIL_BLEND_TARGETS},
    **dict.fromkeys(SCREE_BLENDS, (-1, 1)),
}
LANDSCAPE_SUBSTRATES = frozenset((PALE_GRAVEL,))
DIFFUSE_TRANSMISSION = {
    cupressoides.FOLIAGE: 0.17,
    umbratile.LAMINA: 0.42,
    "woollybutt leaves": 0.28,
    "stringybark leaves": 0.25,
    "mountain birch leaves": 0.29,
    "bilberry leaves": 0.27,
    "lingonberry leaves": 0.19,
    "crowberry leaves": 0.20,
    "foothill palo verde leaves": 0.19,
    "triangleleaf bursage leaves": 0.15,
    "red mangrove leaves": 0.24,
    "black mangrove leaves": 0.22,
    "redwood foliage": 0.18,
    "redwood fern": 0.31,
    "foliage": 0.32,
    "spruce foliage": 0.17,
    "Scots pine foliage": 0.16,
    f"{REDCEDAR} foliage": 0.15,
    "umbrella thorn foliage": 0.30,
    "umbrella thorn shaded foliage": 0.30,
    "joshua tree leaves": 0.16,
    "mojave yucca leaves": 0.16,
    "yucca dead leaves": 0.13,
    "soaptree yucca leaves": 0.19,
    "skunkbush leaves": 0.23,
    "curatella leaves": 0.16,
    "davilla leaves": 0.19,
    "frosted mint leaves": 0.17,
    "saltbush leaves": 0.16,
    pyramidata.FOLIAGE: 0.12,
    vesicaria.FOLIAGE: 0.16,
    lindleyi.FOLIAGE: 0.22,
    "blackbrush leaves": 0.19,
    "pinyon needles": 0.16,
    "limber pine needles": 0.16,
    "bald cypress foliage": 0.19,
    "wax palm pinnae": 0.22,
    "kentia palm pinnae": 0.20,
    nucifera.PINNAE: 0.19,
    taccada.FOLIAGE: 0.16,
    "bitterbrush leaves": 0.17,
    "muller oak leaves": 0.13,
    "lavender winter leaves": 0.14,
    "holm oak leaves": 0.12,
    "cork oak leaves": 0.14,
    "grass blades": 0.34,
    "grass pale blades": 0.34,
    "spinifex leaves": 0.29,
    "pingao leaves": 0.29,
    "pingao golden leaves": 0.19,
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
    intermedia.GREEN_BLADES: 0.30,
    intermedia.DRY_BLADES: 0.18,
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
    "gyp grama blades": 0.27,
    "gyp grama straw": 0.16,
    "alkali sacaton blades": 0.29,
    "alkali sacaton straw": 0.19,
    "meadow blades": 0.42,
    "woodland ferns": 0.36,
    "tree fern pinnules": 0.37,
    "kiokio sterile pinnae": 0.30,
    "kiokio fertile pinnae": 0.17,
    loxense.STERILE: 0.26,
    loxense.FERTILE: 0.14,
    reticulata.FOLIAGE: 0.21,
    nitida.FOLIAGE: 0.23,
    "woodland grasses": 0.34,
    "woodland low leaves": 0.31,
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
    "turtle grass": 0.33,
    "shoal grass": 0.37,
    "posidonia": 0.30,
    "posidonia old leaf": 0.23,
    "giant kelp blade": 0.37,
    "giant kelp canopy underside": 0.33,
    "shrub leaves": 0.29,
    "patagonian shrub leaves": 0.21,
    "sapling leaves": 0.35,
}


def surface_properties(name):
    base, separator, encoded = name.partition(" #")
    base = SAND_RUT_BASES.get(base, base)
    rgb, roughness = SURFACES[base]
    if separator:
        rgb = tuple(srgb_to_linear(colour(("#" + encoded,))))
        if base == "street base":
            rgb = tuple(0.72 * channel + 0.025 for channel in rgb)
    return base, rgb, roughness
