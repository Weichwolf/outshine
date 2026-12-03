"""Shared optical and relief inputs for one natural substrate."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Substrate:
    reflectance: tuple[float, float, float]
    roughness: float
    recession_m: float

    @property
    def optical(self):
        return self.reflectance, self.roughness
