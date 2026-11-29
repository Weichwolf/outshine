"""Optical parameters and camera contacts for the Python water reference."""

from dataclasses import dataclass

import numpy as np
import shapely


@dataclass(frozen=True, slots=True)
class WaterOptics:
    extinction: tuple[float, float, float]
    scatter: tuple[float, float, float]


DEFAULT_OPTICS = WaterOptics((0.95, 0.60, 0.44), (0.034, 0.105, 0.110))
BED_ALBEDO = (0.119, 0.102, 0.067)
BED_MATERIAL = "submerged sediment"
SKY_WINDOW_HORIZON = (0.40, 0.53, 0.66)
SKY_WINDOW_ZENITH = (0.21, 0.36, 0.58)


def optics_profiles(recipes):
    profiles = {}
    for row in recipes:
        if "beam_extinction_rgb_m_inv" in row:
            extinction = tuple(map(float, row["beam_extinction_rgb_m_inv"]))
            if (
                len(extinction) != 3
                or not np.isfinite(extinction).all()
                or min(extinction) <= 0
            ):
                raise ValueError(
                    "water beam attenuation requires three positive RGB coefficients"
                )
        else:
            secchi = float(row["secchi_depth_m"])
            if not np.isfinite(secchi) or secchi <= 0:
                raise ValueError("water clarity requires positive Secchi depth")
            extinction = tuple(
                float(value) for value in (1.7 / secchi) * np.array([1.34, 1, 1.10])
            )
        profiles[row["water_class"], str(row["source_id"])] = WaterOptics(
            extinction, (0.045, 0.140, 0.128)
        )
    return profiles


def body_optics(body, profiles):
    return profiles.get((body.water_class, body.source_id), DEFAULT_OPTICS)


def water_contact(source, bodies, xy):
    point = shapely.Point(xy)
    contacts = [
        (float(body.heights(source, np.asarray(xy)[None])[0]), body)
        for body in bodies
        if body.footprint.covers(point)
    ]
    return max(contacts, key=lambda contact: contact[0], default=None)


@dataclass(frozen=True, slots=True)
class SubmergedView:
    depth: float
    optics: WaterOptics

    def scatter_radiance(self, sun_up):
        return tuple(value * daylight(sun_up) for value in self.optics.scatter)


def daylight(sun_up):
    return float(np.clip(0.07 + 1.2 * sun_up, 0.02, 1.0))
