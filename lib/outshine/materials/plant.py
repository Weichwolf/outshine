"""Renderer-independent appearance parameters for one botanical surface."""

from collections.abc import Callable
from dataclasses import dataclass

from numpy.typing import NDArray

Rgb = tuple[float, float, float]
Noise = Callable[[float | tuple[float, float]], NDArray]
DetailBaker = Callable[
    [Noise, NDArray, NDArray, NDArray], tuple[NDArray, NDArray, NDArray, NDArray]
]


@dataclass(frozen=True, slots=True)
class PlantMaterial:
    colour: Rgb
    roughness: float
    transmission: float | None = None
    backface: Rgb | None = None
    detail: str | None = None
    detail_scale: tuple[float, float, float] | None = None
    detail_tint: Rgb | None = None
    relief: float | None = None
    bake_detail: DetailBaker | None = None
    detail_seed: int | None = None
    blend_to: str | None = None
    smooth: bool = False
