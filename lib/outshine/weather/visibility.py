"""Bulk extinction for finite layers above the terrain."""

from dataclasses import dataclass
from math import pi

# Marshall–Palmer exponential drop sizes and geometric-optics Q_ext = 2.
# Diameter is in millimetres and the resulting extinction is per kilometre.
RAIN_EXTINCTION = pi * 8 / 4.1**3


@dataclass(frozen=True, slots=True)
class VeilLayer:
    bottom_km: float
    top_km: float
    extinction_per_km: float

    def parameters(self, eye_m):
        thickness = self.top_km - self.bottom_km
        return (
            (eye_m * 0.001 - self.bottom_km) / thickness,
            1 / thickness,
            self.extinction_per_km,
        )


def rain_veil(elevation_m, cloud_base_km, rate_mm_h):
    """Estimate sub-cloud rain extinction using the station rate."""
    ground = elevation_m * 0.001
    depth = max(0.3, cloud_base_km - ground)
    return VeilLayer(
        ground - max(0.3, depth * 0.3),
        ground + depth * 1.2,
        RAIN_EXTINCTION * rate_mm_h**0.63,
    )
