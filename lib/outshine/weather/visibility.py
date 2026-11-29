"""Bulk extinction for finite layers above the terrain."""

from dataclasses import dataclass
from math import pi

# Marshall–Palmer exponential drop sizes and geometric-optics Q_ext = 2.
# Diameter is in millimetres and the resulting extinction is per kilometre.
RAIN_EXTINCTION = pi * 8 / 4.1**3
# A representative aggregate for the bulk optical estimate. Fresh deposited
# snow depth uses a water equivalent density of 100 kg/m³.
SNOW_DIAMETER_M = 0.004
SNOW_DENSITY_KG_M3 = 120.0
SNOW_FALL_SPEED_M_S = 0.9
SNOW_EXTINCTION = (
    1000
    * (0.01 * 100 / 3600)
    / SNOW_FALL_SPEED_M_S
    * (3 / (SNOW_DENSITY_KG_M3 * SNOW_DIAMETER_M))
)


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


def precipitation_veil(elevation_m, cloud_base_km, rain_mm_h, snowfall_cm_h=0.0):
    """Estimate sub-cloud extinction from the separate station rain and snow rates."""
    ground = elevation_m * 0.001
    depth = max(0.3, cloud_base_km - ground)
    return VeilLayer(
        ground - max(0.3, depth * 0.3),
        ground + depth * 1.2,
        RAIN_EXTINCTION * rain_mm_h**0.63 + SNOW_EXTINCTION * snowfall_cm_h,
    )


def ground_fog(elevation_m, depth_m, extinction_per_km):
    """Place the measured surface extinction on the flat part of the layer."""
    return VeilLayer(
        (elevation_m - depth_m / 3) * 0.001,
        (elevation_m + depth_m) * 0.001,
        extinction_per_km,
    )
