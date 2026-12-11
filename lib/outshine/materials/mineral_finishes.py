from dataclasses import dataclass


@dataclass(frozen=True)
class MineralFinish:
    scale_m: tuple[float, float, float]
    albedo_variation: float
    roughness_variation: float

    @property
    def response(self) -> tuple[float, float, float]:
        return (
            2.0 - 0.5 * self.albedo_variation,
            self.albedo_variation,
            self.roughness_variation,
        )


MINERAL_FINISHES = {
    "asphalt": MineralFinish((2.56, 23.0, 0.024), 0.80, 0.12),
    "sidewalk concrete": MineralFinish((2.67, 33.2, 0.012), 0.76, 0.08),
    "concrete": MineralFinish((2.56, 17.3, 0.024), 0.52, 0.11),
    "plaster": MineralFinish((2.56, 12.7, 0.024), 0.38, 0.07),
}
