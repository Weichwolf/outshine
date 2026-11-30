"""Bounded horizontal/affine-bed metric profiles and shared sleeper instances."""

from ._build import (
    RAIL_SECTION_HEIGHT,
    RAIL_TOP_ABOVE_BED,
    build_rail_hardware,
    rail_foot_reach,
    rail_recipe_from_tags,
)
from ._geometry import bake_rail_sleepers
from ._planar import build_planar_rail_hardware, rail_bed_frame
from ._planar_types import PlanarRailHardware
from ._sections import rail_hardware_sections
from ._types import RailBudget, RailHardware, RailRecipe

__all__ = [
    "RAIL_SECTION_HEIGHT",
    "RAIL_TOP_ABOVE_BED",
    "PlanarRailHardware",
    "RailBudget",
    "RailHardware",
    "RailRecipe",
    "bake_rail_sleepers",
    "build_planar_rail_hardware",
    "build_rail_hardware",
    "rail_bed_frame",
    "rail_foot_reach",
    "rail_hardware_sections",
    "rail_recipe_from_tags",
]
