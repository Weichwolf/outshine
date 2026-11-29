"""Regional reflectance for mapped aeolian sand and the tread through it."""

from dataclasses import dataclass

import shapely

SAND_DETAIL = "aeolian sand"
TREAD_DETAIL = "aeolian sand tread"
SAND_TRAIL_SHOULDER_M = 0.70


@dataclass(frozen=True)
class SandProfile:
    sand: str
    tread: str
    dry: tuple[float, float, float]
    wet: tuple[float, float, float] | None = None
    transition_m: float = 0.0

    @property
    def tread_margin(self):
        return f"{self.tread} margin"

    @property
    def surfaces(self):
        surfaces = {
            self.sand: (self.dry, 0.91),
            self.tread: (tuple(channel * 0.93 for channel in self.dry), 0.88),
        }
        if self.transition_m:
            surfaces[self.tread_margin] = surfaces[self.tread]
        return surfaces


SAND_PROFILES = {
    "namib-dune": SandProfile(
        "namib dune sand", "namib sand tread", (0.52, 0.220, 0.093)
    ),
    "restinga-dune": SandProfile(
        "restinga dune sand",
        "restinga sand tread",
        (0.67, 0.602, 0.485),
        (0.35, 0.285, 0.216),
    ),
    "gypsum-dune": SandProfile(
        "gypsum sand", "gypsum sand tread", (0.73, 0.704, 0.651), transition_m=9.0
    ),
    "volcaniclastic-dune": SandProfile(
        "volcaniclastic sand",
        "volcaniclastic sand tread",
        (0.46, 0.420, 0.357),
        (0.235, 0.205, 0.165),
        transition_m=3.6,
    ),
}
ECOREGION_SAND = {103: "namib-dune", 485: "restinga-dune"}


def mapped_sand(features):
    areas = []
    for layer, geometry, tags in features:
        if layer == "landcover" and tags.get("class") == "sand":
            valid = shapely.make_valid(geometry)
            areas.extend(shapely.get_parts(valid))
    return shapely.union_all([area for area in areas if area.area > 0])
