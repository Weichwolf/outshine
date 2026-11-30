"""Authored constraints for a mapped water crossing's road approaches."""

from dataclasses import dataclass, fields
from math import isfinite


@dataclass(frozen=True, slots=True)
class BridgeheadRecipe:
    ground_relief_m: float
    mesh_spacing_m: float
    deck_seat_inset_m: float
    lower_approach_reach_m: float
    shoulder_reach_m: float
    pier_lateral_reserve_m: float
    pier_radius_m: float
    pier_span_m: float
    footing_depth_m: float
    minimum_exposed_m: float
    road_clearance_m: float
    clearance_reserve_m: float

    def __post_init__(self):
        if (
            any(
                not isfinite(value) or value <= 0
                for value in (getattr(self, key.name) for key in fields(self))
            )
            or self.pier_span_m <= 2 * self.pier_radius_m
        ):
            raise ValueError(
                "bridgehead dimensions require positive finite values and a clear span"
            )
