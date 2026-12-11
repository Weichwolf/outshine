from dataclasses import dataclass

AGGREGATE_TINT_SLOPE = (0.58, -0.10, -0.67)


@dataclass(frozen=True)
class MineralFinish:
    scale_m: tuple[float, float, float]
    reference_roughness: float
    albedo_variation: float
    roughness_variation: float
    aggregate_variation: float

    def response(self, roughness: float) -> tuple[float, float, float, float]:
        return (
            2.0 - 0.5 * self.albedo_variation,
            self.albedo_variation,
            self.roughness_variation,
            roughness - self.reference_roughness,
        )


MINERAL_FINISHES = {
    "asphalt": MineralFinish((2.56, 23.0, 0.024), 0.86, 0.80, 0.12, 0.30),
    "sidewalk concrete": MineralFinish((2.67, 33.2, 0.012), 0.83, 0.76, 0.08, 0.62),
    "concrete": MineralFinish((2.56, 17.3, 0.024), 0.77, 0.52, 0.11, 0.73),
    "plaster": MineralFinish((2.56, 12.7, 0.024), 0.83, 0.38, 0.07, 0.46),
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
