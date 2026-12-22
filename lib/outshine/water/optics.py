"""Optical parameters and camera contacts for the Python water reference."""

from dataclasses import dataclass

import numpy as np
import shapely


@dataclass(frozen=True, slots=True)
class WaterOptics:
    extinction: tuple[float, float, float]
    scatter: tuple[float, float, float]
    downwelling: tuple[float, float, float] | None = None

    @property
    def diffuse_extinction(self):
        if self.downwelling is not None:
            return self.downwelling
        return tuple(0.55 * value for value in self.extinction)


DEFAULT_OPTICS = WaterOptics((0.95, 0.60, 0.44), (0.034, 0.105, 0.110))
PROFILE_SCATTER = (0.045, 0.140, 0.128)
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
        downwelling = None
        if "downwelling_rgb_m_inv" in row:
            downwelling = tuple(map(float, row["downwelling_rgb_m_inv"]))
            if (
                len(downwelling) != 3
                or not np.isfinite(downwelling).all()
                or min(downwelling) <= 0
            ):
                raise ValueError(
                    "water downwelling attenuation requires three positive RGB coefficients"
                )
        scatter = tuple(map(float, row.get("scatter_rgb", PROFILE_SCATTER)))
        if len(scatter) != 3 or not np.isfinite(scatter).all() or not all(
            0 <= value <= 1 for value in scatter
        ):
            raise ValueError("water scatter requires three finite linear fractions")
        profiles[row["water_class"], str(row["source_id"])] = WaterOptics(
            extinction, scatter, downwelling
        )
    return profiles


def body_optics(body, profiles):
    return profiles.get((body.water_class, body.source_id), DEFAULT_OPTICS)


def water_contact(source, bodies, xy, *, index=None):
    point = shapely.Point(xy)
    if index is not None:
        # Preserve plan order when overlapping surfaces tie in height.
        bodies = [bodies[i] for i in np.sort(index.query(point))]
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
    surface_slope: tuple[float, float] = (0.0, 0.0)

    def scatter_radiance(self, sun_up):
        return tuple(value * daylight(sun_up) for value in self.optics.scatter)


def daylight(sun_up):
    return float(np.clip(0.07 + 1.2 * sun_up, 0.02, 1.0))


def caustic_decay(optics, refracted_sun_up):
    """Residual loss of focused light per vertical metre after diffuse attenuation."""
    beam = np.asarray(optics.extinction) / refracted_sun_up
    return tuple(np.maximum(beam - optics.diffuse_extinction, 0))


def water_path_terms(distance, eye_depth, hit_depth, optics):
    """Return view transmission, incident light and integrated veil in RGB."""
    eye_depth = np.maximum(0, np.asarray(eye_depth))
    hit_depth = np.maximum(0, np.asarray(hit_depth))
    distance = np.maximum(0, np.asarray(distance))
    diffuse = np.asarray(optics.diffuse_extinction)
    extinction = np.asarray(optics.extinction)
    # Process long ray batches in contiguous colour planes. The transposed
    # views below preserve the trailing RGB axis without interleaving copies.
    planes = distance.ndim == hit_depth.ndim == 1 and eye_depth.ndim == 0
    if planes:
        extinction, diffuse = extinction[:, None], diffuse[:, None]
    else:
        eye_depth = eye_depth[..., None]
        hit_depth = hit_depth[..., None]
        distance = distance[..., None]
    optical_length = distance * extinction
    transmission = np.exp(-optical_length)
    attenuation = hit_depth * diffuse
    incident = np.exp(-attenuation)
    if planes and eye_depth == 0:
        # Surface rays start at unit intensity. Reuse the optical depths
        # and take the limiting square root only for near-zero paths.
        delta = optical_length + attenuation
        end = transmission * incident
        mean = (1 - end) / np.maximum(delta, 1e-4)
        np.sqrt(end, out=mean, where=delta < 1e-4)
        return transmission.T, incident.T, (optical_length * mean).T
    start = np.exp(-eye_depth * diffuse)
    end = transmission * incident
    delta = np.abs(optical_length + (hit_depth - eye_depth) * diffuse)
    # This is the integral of the depth-dependent source along the ray.
    # At equal endpoint integrands its mean tends to their common value.
    mean = np.where(
        delta < 1e-4,
        np.sqrt(start * end),
        np.abs(start - end) / np.maximum(delta, 1e-4),
    )
    veil = optical_length * mean
    if planes:
        return transmission.T, incident.T, veil.T
    return transmission, incident, veil
