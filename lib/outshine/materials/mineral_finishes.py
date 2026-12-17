from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

AGGREGATE_TINT_SLOPE = (0.58, -0.10, -0.67)
REGIONAL_WAVE_COUNTS = ((97, 37), (53, -121), (-179, 71))
REGIONAL_WAVE_WEIGHTS = (0.62, 0.38)


class ConcreteJoint(NamedTuple):
    width_fraction: float
    darkening: float
    roughness: float
    depth_m: float


ASPHALT_SCALE_M = (2.56, 23.0, 0.024)
ASPHALT_POLISH = (0.27, 0.17)
PAINT_WHEEL_WEAR = 0.54
WALK_JOINT = ConcreteJoint(0.008, 0.67, 0.94, 0.002)


@dataclass(frozen=True)
class MineralFinish:
    scale_m: tuple[float, float, float]
    reference_roughness: float
    albedo_variation: float
    roughness_variation: float
    aggregate_variation: float
    regional_variation: tuple[float, float, float]

    def response(self, roughness: float) -> tuple[float, float, float, float]:
        return (
            2.0 - 0.5 * self.albedo_variation,
            self.albedo_variation,
            self.roughness_variation,
            roughness - self.reference_roughness,
        )


MINERAL_FINISHES = {
    "asphalt": MineralFinish(ASPHALT_SCALE_M, 0.86, 1.40, 0.20, 0.30, (.20, .36, .045)),
    "pavement paint": MineralFinish(ASPHALT_SCALE_M, 0.69, 0.78, -0.09, 0.06, (.07, .12, .025)),
    "sidewalk concrete": MineralFinish((2.67, 33.2, 0.012), 0.83, 0.76, 0.08, 0.62, (.13, .39, .060)),
    "cut limestone": MineralFinish((1.62, 13.7, 0.004), 0.81, 0.63, 0.09, 0.36, (.12, .27, .04)),
    "concrete": MineralFinish((2.56, 17.3, 0.024), 0.77, 0.52, 0.11, 0.73, (.12, .43, .055)),
    "plaster": MineralFinish((2.56, 12.7, 0.024), 0.83, 0.38, 0.07, 0.46, (.08, .20, .035)),
}

MINERAL_RELIEF_MULTIPLIERS = {
    "bridge structural concrete": 0.8,
    "foundation": 1.2,
    "retaining wall": 1.4,
    "street trim": 0.6,
    "window sill": 0.5,
}


def aggregate_tint_slope(detail):
    finish = MINERAL_FINISHES.get(detail)
    return (
        tuple(channel * finish.aggregate_variation for channel in AGGREGATE_TINT_SLOPE)
        if finish is not None else (0.0, 0.0, 0.0)
    )


def regional_variation(detail):
    finish = MINERAL_FINISHES.get(detail)
    return finish.regional_variation if finish is not None else (0.0, 0.0, 0.0)


def regional_waves(frame, metres_per_degree):
    angular = np.asarray(REGIONAL_WAVE_COUNTS) * (2 * np.pi / (360 * metres_per_degree))
    phase = np.remainder(angular @ frame.origin[:2], 2 * np.pi)
    return angular * frame.scale[:2], phase
