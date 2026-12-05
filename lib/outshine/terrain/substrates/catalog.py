"""Stable identifiers for the physical substrate recipes."""

from .bedrock.igneous.basalt import BASALT
from .bedrock.igneous.granite import GLACIATED_GRANITE
from .bedrock.igneous.granodiorite import GRANODIORITE
from .bedrock.metamorphic.greenschist import GREENSCHIST
from .bedrock.metamorphic.slate import SLATE
from .bedrock.sedimentary.limestone import LIMESTONE
from .bedrock.sedimentary.marl import MARL
from .bedrock.sedimentary.mudstone import MUDSTONE, RED_MUDSTONE
from .bedrock.sedimentary.sandstone import (
    FERRUGINOUS_SANDSTONE,
    PALE_QUARTZ_SANDSTONE,
    SANDSTONE,
)
from .bedrock.sedimentary.siltstone import GREY_GREEN_SILTSTONE, SILTSTONE
from .sediment.gravel import ANGULAR_GRAVEL, GRANITIC_GRUS, GRAVEL, ROUNDED_GRAVEL
from .sediment.mud import MUD
from .sediment.sand import COLLUVIAL_SAND, SAND
from .soil.mineral import COMPACTED_OCHRE, MINERAL, OCHRE_CLAY_LOAM
from .soil.organic import ORGANIC

SUBSTRATES = {
    "bedrock.igneous.basalt": BASALT,
    "bedrock.igneous.granodiorite": GRANODIORITE,
    "bedrock.igneous.granite.glaciated": GLACIATED_GRANITE,
    "bedrock.metamorphic.greenschist": GREENSCHIST,
    "bedrock.metamorphic.slate": SLATE,
    "bedrock.sedimentary.limestone": LIMESTONE,
    "bedrock.sedimentary.marl": MARL,
    "bedrock.sedimentary.mudstone": MUDSTONE,
    "bedrock.sedimentary.mudstone.red": RED_MUDSTONE,
    "bedrock.sedimentary.sandstone": SANDSTONE,
    "bedrock.sedimentary.sandstone.ferruginous": FERRUGINOUS_SANDSTONE,
    "bedrock.sedimentary.sandstone.pale_quartz": PALE_QUARTZ_SANDSTONE,
    "bedrock.sedimentary.siltstone": SILTSTONE,
    "bedrock.sedimentary.siltstone.grey_green": GREY_GREEN_SILTSTONE,
    "sediment.gravel": GRAVEL,
    "sediment.gravel.angular": ANGULAR_GRAVEL,
    "sediment.gravel.granitic_grus": GRANITIC_GRUS,
    "sediment.gravel.rounded": ROUNDED_GRAVEL,
    "sediment.mud": MUD,
    "sediment.sand": SAND,
    "sediment.sand.colluvial": COLLUVIAL_SAND,
    "soil.mineral": MINERAL,
    "soil.mineral.clay_loam.gravelly.ochre": OCHRE_CLAY_LOAM,
    "soil.mineral.clay_loam.gravelly.ochre.compacted": COMPACTED_OCHRE,
    "soil.organic": ORGANIC,
}
