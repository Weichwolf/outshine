"""Select storeys, opening proportions and metrical facade axes."""

from dataclasses import dataclass

import numpy as np

from outshine.architecture.buildings.building_colours import building_seed
from outshine.architecture.buildings.facade_coverage import FacadeRepeat
from outshine.architecture.buildings.structures import (
    classify_structure,
    classify_structure_marker,
)

WINDOW_RECESS_M = 0.135
OPENING_PIXELS = 1.5
RELIEF_M = 0.12
RELIEF_PIXELS = 1.2
BAY_PITCH_M = 3.4
MIN_WINDOW_WALL_M = 2.0
STOREY_PITCH_M = 3.2
MIN_UPPER_STOREY_M = 2.5
SILL_MARGIN_M = 0.075
FLASHING_DEPTH_M = 0.02
FLASHING_GAP_M = 0.02
SASH_WIDTH_M = 0.055
DIVIDED_WIDTH_M = 1.05


@dataclass(frozen=True)
class FacadeView:
    eye: tuple[float, float] = (0.0, 0.0)
    focal: float = 700.0
    elevation: float = 1.7


@dataclass(frozen=True, slots=True)
class WindowProportions:
    width: float = 0.42
    height: float = 0.55
    clerestory: bool = False
    workplace: str | None = None
    pier_spacing: int = 0

    @property
    def curtains(self):
        return not self.clerestory and self.workplace is None


PORTRAIT = WindowProportions(0.36, 0.64)
STANDARD = WindowProportions()
LANDSCAPE = WindowProportions(0.58, 0.52)
RIBBON = WindowProportions(0.76, 0.50)
SCHOOL = WindowProportions(0.72, 0.60, workplace="school")
OFFICE = WindowProportions(0.56, 0.58, workplace="office")
HALL = WindowProportions(0.80, 0.36, clerestory=True)
HALL_PITCH_M = 2 * BAY_PITCH_M

TOWER_BAYS = (
    WindowProportions(0.52, 0.73, pier_spacing=2),
    WindowProportions(0.77, 0.57, pier_spacing=3),
    WindowProportions(0.68, 0.69, pier_spacing=3),
)
TOWER_OFFICE = WindowProportions(0.78, 0.71, workplace="office", pier_spacing=2)


def clerestory_bounds(height):
    head = height - 0.72
    return head - np.minimum(2.4, height * HALL.height), head


def _hall_frontage(tags, footprint):
    use = tags.get("building")
    if tags.get("render_min_height") or str(tags.get("building:levels", 1)) not in (
        "1",
        "1.0",
    ):
        return False
    if use in ("warehouse", "industrial", "hangar", "sports_hall"):
        return True
    if (
        use not in (None, "yes", "train_station")
        or footprint is None
        or any(tags.get(key) for key in ("amenity", "shop", "tourism", "office"))
    ):
        return False
    # Infer a single deep floor only where several structural bays fit both ways.
    height = tags.get("render_height")
    return (
        isinstance(height, (float, int))
        and 4 <= height < 2 * STOREY_PITCH_M
        and footprint.area >= 24 * HALL_PITCH_M**2
        and footprint.area > HALL_PITCH_M * footprint.length
    )


def has_window_bays(footprint, tags):
    """Decide occupancy on the mapped plan before clipping walls to a tile."""
    marker = classify_structure_marker(tags)
    if marker and marker.kind in {
        "chimney",
        "mast",
        "antenna",
        "communications_tower",
        "water_tower",
        "cooling_tower",
        "silo",
        "storage_tank",
        "power_mast",
        "wind_turbine",
        "tower",
        "canopy",
        "shelter",
    }:
        return False
    area = footprint.area
    if area <= 45:
        return False
    height = tags.get("render_height", 0) - tags.get("render_min_height", 0)
    if height < 4.5 * np.sqrt(area):
        return True
    # Slender plans need space for a central service bay and rooms on both sides.
    if footprint.buffer(-1.5 * BAY_PITCH_M).is_empty:
        return False
    return classify_structure(footprint, tags).kind not in {
        "mast",
        "tower",
        "tower_section",
    }


def window_proportions(tags, footprint=None, source=None):
    """Keep a single opening family on all wings of a mapped building."""
    use = tags.get("building")
    if tags.get("historic") not in (None, "no", False) or use in (
        "church",
        "cathedral",
    ):
        return PORTRAIT
    if use == "school" or tags.get("amenity") == "school":
        return SCHOOL
    height = tags.get("render_height", 0) - tags.get("render_min_height", 0)
    tower = height >= 12 * STOREY_PITCH_M
    if use == "office":
        return TOWER_OFFICE if tower else OFFICE
    if use == "commercial":
        return TOWER_BAYS[1] if tower else RIBBON
    if _hall_frontage(tags, footprint):
        return HALL
    centre = footprint.centroid.coords[0] if footprint is not None else None
    seed = building_seed(tags, centre, source)
    if tower and use in (None, "yes", "apartments", "residential", "hotel"):
        return TOWER_BAYS[(seed or 0) % len(TOWER_BAYS)]
    if seed is None:
        return STANDARD
    families = (PORTRAIT, STANDARD, LANDSCAPE, RIBBON)
    return families[seed % len(families)]


def facade_bands(width, height, columns, grounded, windows=STANDARD):
    floors = max(
        1, min(round(height / STOREY_PITCH_M), int(height / MIN_UPPER_STOREY_M))
    )
    rise = 0.0
    if grounded and floors > 1:
        rise = min(height / floors * 1.17, height - (floors - 1) * MIN_UPPER_STOREY_M)
        yield 0.0, FacadeRepeat(width, rise, columns, 1, windows.width, 0.62)
        floors -= 1
    yield (
        rise,
        FacadeRepeat(
            width, height - rise, columns, floors, windows.width, windows.height
        ),
    )


def opening_axes(repeat):
    sizes = repeat.cell_size_m
    return tuple(
        (np.arange(count)[:, None] + np.array([1 - fraction, 1 + fraction]) * 0.5)
        * size
        for count, fraction, size in zip(
            (repeat.columns, repeat.rows),
            (repeat.opening_width, repeat.opening_height),
            sizes,
            strict=True,
        )
    )
