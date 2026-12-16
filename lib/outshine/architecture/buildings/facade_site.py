"""Select facade projections and check solar exposure and neighbouring wings."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import shapely

from .building_colours import building_seed

Planting = Callable[[int], Iterable[tuple[str, np.ndarray, np.ndarray]]]
RESIDENTIAL = {"apartments", "residential", "hotel", "dormitory", "flats"}


@dataclass(frozen=True, slots=True)
class FacadeSite:
    buildings: shapely.STRtree
    seed: int
    entrance: float | None = None
    planting: Planting | None = None
    latitude: float | None = None
    frontage_only: bool = False

    def clear_projection(self, ends, normal, depth):
        """Keep opposing projections apart and check returns on the same footprint."""
        envelope = shapely.Polygon(
            np.vstack((ends + 0.001 * normal, ends[::-1] + 2 * depth * normal))
        )
        return not self.buildings.query(envelope, "intersects").size


def facade_site(form, tags, buildings, *, entry=None, planting=None, latitude=None):
    use = tags.get("building")
    if (
        tags.get("historic") not in (None, "no", False)
        or form.minimum_height
        or form.passages
        or form.station
    ):
        return None
    seed = building_seed(tags, None, None)
    if form.windows.workplace:
        return FacadeSite(buildings, seed or 0, latitude=latitude)
    # Unclassified compact mid-rise blocks may be residential.
    inferred = (
        use in (None, "yes")
        and seed is not None
        and form.top - form.bottom >= 9
        and form.polygon.area <= 1200
    )
    balcony = tags.get("balcony")
    if (
        form.top - form.bottom >= 6.4
        and balcony != "no"
        and (inferred or use in RESIDENTIAL or balcony == "yes")
    ):
        return FacadeSite(buildings, seed or 0, planting=planting, latitude=latitude)
    if entry is not None and (entry.public_entry or (entry.low and not entry.upper)):
        return FacadeSite(buildings, seed or 0, latitude=latitude, frontage_only=True)
    return None


@lru_cache(maxsize=16)
def _sun_samples(latitude):
    """Sample direct incidence at equinox and both solstices in local solar time."""
    lat = np.radians(latitude)
    declination = np.radians([-23.44, 0, 23.44])
    # Symmetric morning and afternoon samples at 08:00 and 16:00 plus noon.
    east = np.cos(declination) * np.sin(np.pi / 3)
    radial = np.cos(declination) * np.array([[0.5], [1.0]])
    north = np.cos(lat) * np.sin(declination) - np.sin(lat) * radial
    up = np.sin(lat) * np.sin(declination) + np.cos(lat) * radial
    horizontal = np.stack((east * np.array([[1], [0]]), north), axis=-1)
    return horizontal[up > 0]


def solar_exposure(latitude, normal):
    return (_sun_samples(latitude) @ [abs(normal[0]), normal[1]]).max(initial=0)
