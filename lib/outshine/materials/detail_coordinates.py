"""Continuous, world-anchored sampling of tileable natural-material channels."""

from dataclasses import dataclass

import numpy as np

from outshine.materials.aeolian_sand import (
    BEACH_DETAIL,
    BEACH_TREAD_DETAIL,
    SAND_DETAIL,
    SLIP_FACE_DETAIL,
    TREAD_DETAIL,
)
from outshine.materials.canopy_material import CANOPY_DETAIL
from outshine.materials.cypress_litter import CYPRESS_LITTER
from outshine.materials.dry_clay import DRY_CLAY
from outshine.materials.evaporite_mat import EVAPORITE_MAT
from outshine.materials.leaf_litter import LEAF_LITTER_DETAIL, WOODLAND_RELIEF
from outshine.materials.mangrove_floor import MANGROVE_SEDIMENT
from outshine.materials.mineral_finishes import MINERAL_FINISHES
from outshine.materials.needle_litter import NEEDLE_LITTER
from outshine.materials.posidonia_matte import DEAD_MATTE
from outshine.materials.salt_crust import SALT_CRUST, SALT_TREAD
from outshine.terrain.evaporite import EVAPORITE_GROUND
from outshine.terrain.forest_roadside import ROADSIDE_AGGREGATE
from outshine.terrain.limestone_glade import LIMESTONE_GLADES
from outshine.terrain.mapped_scree import SCREE_DETAIL
from outshine.terrain.mineral_roads import SALT_ROAD
from outshine.terrain.natural_substrate import BEDROCK_DETAIL
from outshine.terrain.open_trails import FINE_GRAVEL, ROCKY_FOOTPATH
from outshine.terrain.sandstone import (
    BEDDED_SANDSTONE_DETAILS,
    KORBOUS_FRACTURE_DETAIL,
    SERRA_SANDSTONE_DETAIL,
    WADI_FRACTURE_DETAIL,
)
from outshine.terrain.shingle import SHINGLE
from outshine.terrain.stone_cover import COLONIZATION_MATERIALS
from outshine.terrain.stone_treads import QUARTZ_TREAD
from outshine.terrain.substrates.bedrock.igneous.granite import (
    GLACIATED_GRANITE_SURFACE,
)
from outshine.terrain.substrates.bedrock.metamorphic.greenschist import SCHIST
from outshine.terrain.substrates.sediment.gravel import GRANITIC_GRUS_SURFACE
from outshine.terrain.substrates.soil.mineral import OCHRE_CLAY_LOAM_SURFACE
from outshine.terrain.trail_stones import VERGE_STONE
from outshine.terrain.volcanic import (
    BASALT_BANK,
    PAHOEHOE_DETAIL,
    VOLCANIC_GRAVEL_DETAIL,
)
from outshine.vegetation.bryophytes import MOSS_MAT
from outshine.vegetation.guinean_forest import BARK as GUINEAN_BARK
from outshine.vegetation.plants.fitzroya import cupressoides
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.pinus import sylvestris
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.vachellia import erioloba
from outshine.water.optics import BED_MATERIAL
from outshine.water.surveyed_reef import REEF_STONE_MATERIAL

METRES_PER_DEGREE = np.array([111319.49, 111132.0])
WAVES = np.array(
    [[0.117, 0.405, 0.141], [0.369, -0.155, 0.245], [-0.274, 0.204, 0.363]]
)
WAVE_STRETCH = (1.0, 7.79)
WARP_METRES = np.array([0.87, 1.04, 0.72])
UNWARPED_DETAILS = frozenset((cupressoides.BARK, "bank timber", "bank timber pile"))
VARIED_DETAILS = frozenset(
    (
        "soil",
        "sandy clay loam",
        OCHRE_CLAY_LOAM_SURFACE,
        CANOPY_DETAIL,
        ROADSIDE_AGGREGATE,
        "gravelly soil",
        GRANITIC_GRUS_SURFACE,
        FINE_GRAVEL,
        ROCKY_FOOTPATH,
        SCREE_DETAIL,
        SHINGLE,
        SCHIST,
        SALT_ROAD,
        VOLCANIC_GRAVEL_DETAIL,
        BASALT_BANK,
        *COLONIZATION_MATERIALS,
        QUARTZ_TREAD,
        MOSS_MAT,
        reticulata.BARK,
        nitida.BARK,
        VERGE_STONE,
        PAHOEHOE_DETAIL,
        BED_MATERIAL,
        EVAPORITE_MAT,
        DEAD_MATTE,
        "rail ballast",
        "compacted",
        "compacted road",
        *MINERAL_FINISHES,
        EVAPORITE_GROUND,
        "granodiorite",
        BEDROCK_DETAIL,
        GLACIATED_GRANITE_SURFACE,
        LIMESTONE_GLADES,
        *BEDDED_SANDSTONE_DETAILS,
        SERRA_SANDSTONE_DETAIL,
        WADI_FRACTURE_DETAIL,
        KORBOUS_FRACTURE_DETAIL,
        "periphyton",
        REEF_STONE_MATERIAL,
        "summit granite",
        "grass",
        LEAF_LITTER_DETAIL,
        WOODLAND_RELIEF,
        CYPRESS_LITTER,
        MANGROVE_SEDIMENT,
        NEEDLE_LITTER,
        "redwood bark",
        "eucalypt fibrous bark",
        "eucalypt pale bark",
        GUINEAN_BARK,
        "mangrove bark",
        "mountain birch bark",
        sylvestris.BARK,
        sylvestris.UPPER_BARK,
        "soaptree yucca bark",
        "birch forest floor",
        "birch forest footpath",
        "sonoran gravelly soil",
        "sonoran footpath",
        SAND_DETAIL,
        SLIP_FACE_DETAIL,
        TREAD_DETAIL,
        BEACH_DETAIL,
        BEACH_TREAD_DETAIL,
        DRY_CLAY,
        SALT_CRUST,
        SALT_TREAD,
        erioloba.BARK,
        *UNWARPED_DETAILS,
    )
)


@dataclass(frozen=True)
class DetailFrame:
    origin: np.ndarray
    scale: np.ndarray

    @classmethod
    def from_source(cls, source):
        return cls(
            np.r_[METRES_PER_DEGREE * [source.lon, source.lat], source.datum],
            np.r_[METRES_PER_DEGREE / source.metres, 1.0],
        )

    def phase(self, stretch):
        return np.remainder(WAVES @ (self.origin / stretch), 2 * np.pi)

    def offset(self, span):
        return np.remainder(self.origin, span)
