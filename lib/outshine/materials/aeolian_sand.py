"""Regional reflectance for mapped aeolian sand and the tread through it."""

from dataclasses import dataclass

import shapely

SAND_DETAIL = "aeolian sand"
SLIP_FACE_DETAIL = "dune slip face"
TREAD_DETAIL = "aeolian sand tread"
BEACH_DETAIL = "beach sand grains"
BEACH_TREAD_DETAIL = "compacted beach sand grains"
SAND_WHEEL_WEAR = "sand with flattened ripples"
SAND_TRAIL_SHOULDER_M = 0.70
WADI_VALLEY_SAND = "wadi valley sand"
WADI_REGOLITH = "wadi sandstone regolith"
COASTAL_IRONSAND = "coastal ironsand"
RESTINGA_SAND = "restinga dune sand"
SAND_PARENT_MATERIALS = ("ground", "regional soil", "sand", "bare rock", "scree")


@dataclass(frozen=True)
class SandErosion:
    anchor_lonlat: tuple[float, float]
    downslope_deg: float
    channel_spacing_m: float
    incision_m: float
    min_grade: float
    exposed_material: str
    exposed_reflectance: tuple[float, float, float]


@dataclass(frozen=True)
class SandProfile:
    sand: str
    tread: str
    dry: tuple[float, float, float]
    wet: tuple[float, float, float] | None = None
    transition_m: float = 0.0
    margin_ground: str | None = None
    vegetation_margin_m: float = 0.0
    wet_roughness: float = 0.68
    tread_transition_m: float | None = None
    erosion: SandErosion | None = None
    detail: str = SAND_DETAIL
    tread_detail: str = TREAD_DETAIL
    transition_variation_m: float = 0.0
    wet_span_m: tuple[float, float] | None = None
    tread_reflectance_scale: float = 0.93
    margin_surfaces: tuple[str, ...] = ("grass", "meadow", "scrub")
    bed_transition_m: float | None = None

    @property
    def parent_surfaces(self):
        if self.margin_ground is None:
            return {}
        return {
            name: f"{name} with {self.margin_ground}" for name in SAND_PARENT_MATERIALS
        }

    @property
    def tread_margin(self):
        return f"{self.tread} margin"

    @property
    def tread_transition_width(self):
        if self.tread_transition_m is None:
            return self.transition_m
        return self.tread_transition_m

    @property
    def vegetation_surfaces(self):
        if not self.vegetation_margin_m:
            return {}
        return {
            name: f"{name} with {self.sand}" for name in self.margin_surfaces
        }

    @property
    def surfaces(self):
        surfaces = {
            self.sand: (self.dry, 0.91),
            self.tread: (tuple(channel * self.tread_reflectance_scale for channel in self.dry), 0.88),
        }
        if self.tread_transition_width:
            surfaces[self.tread_margin] = surfaces[self.tread]
        if self.erosion is not None:
            surfaces[self.erosion.exposed_material] = self.erosion.exposed_reflectance, 0.87
        return surfaces


SAND_PROFILES = {
    "namib-dune": SandProfile(
        "namib dune sand", "namib sand tread", (0.52, 0.220, 0.093)
    ),
    "restinga-dune": SandProfile(
        RESTINGA_SAND,
        "restinga sand tread",
        (0.67, 0.602, 0.485),
        (0.35, 0.285, 0.216),
        transition_m=4.5,
        vegetation_margin_m=5.0,
        margin_surfaces=("ground", "regional soil", "grass", "meadow", "scrub"),
        detail=BEACH_DETAIL,
        tread_detail=BEACH_TREAD_DETAIL,
        transition_variation_m=1.2,
    ),
    "restinga-lagoon": SandProfile(
        "restinga lagoon sand",
        "restinga lagoon sand tread",
        (0.66, 0.545, 0.386),
        (0.292, 0.194, 0.101),
        transition_m=2.0,
        vegetation_margin_m=2.6,
        margin_surfaces=("ground", "regional soil", "grass", "scrub", "forest floor"),
        wet_roughness=0.64,
        detail=BEACH_DETAIL,
        tread_detail=BEACH_TREAD_DETAIL,
        transition_variation_m=0.90,
    ),
    "jalapao-dune": SandProfile(
        "Jalapão dune sand",
        "Jalapão dune tread",
        (0.445, 0.265, 0.142),
        transition_m=9.0,
        tread_transition_m=1.0,
        transition_variation_m=3.0,
        detail=SLIP_FACE_DETAIL,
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
    "coastal-ironsand": SandProfile(
        COASTAL_IRONSAND,
        "coastal ironsand tread",
        (0.105, 0.097, 0.083),
        (0.047, 0.044, 0.041),
        vegetation_margin_m=18.0,
        wet_roughness=0.90,
        tread_transition_m=3.8,
    ),
    "quartz-beach": SandProfile(
        "quartz beach sand",
        "quartz beach tread",
        (0.487, 0.436, 0.373),
        (0.209, 0.187, 0.160),
        transition_m=3.6,
        wet_roughness=0.70,
        detail=BEACH_DETAIL,
        tread_detail=BEACH_TREAD_DETAIL,
        transition_variation_m=1.2,
    ),
    "granitic-shore": SandProfile(
        "granitic shore sand",
        "granitic sand tread",
        (0.50, 0.437, 0.347),
        (0.295, 0.250, 0.192),
        transition_m=2.5,
        vegetation_margin_m=2.8,
        margin_surfaces=("ground", "regional soil", "grass", "meadow", "scrub"),
        wet_roughness=0.69,
        detail=BEACH_DETAIL,
        tread_detail=BEACH_TREAD_DETAIL,
        transition_variation_m=0.72,
        bed_transition_m=6.0,
    ),
    "pale-mixed-beach": SandProfile(
        "pale mixed beach sand",
        "pale mixed beach tread",
        (0.65, 0.57, 0.45),
        (0.44, 0.37, 0.285),
        transition_m=4.8,
        wet_roughness=0.63,
        detail=BEACH_DETAIL,
        tread_detail=BEACH_TREAD_DETAIL,
        transition_variation_m=1.85,
    ),
    "koekohe-beach": SandProfile(
        "Koekohe beach sand",
        "Koekohe beach tread",
        (0.48, 0.46, 0.38),
        (0.215, 0.222, 0.187),
        transition_m=3.6,
        wet_roughness=0.71,
        detail=BEACH_DETAIL,
        tread_detail=BEACH_TREAD_DETAIL,
        transition_variation_m=1.2,
        wet_span_m=(24.0, 58.0),
        tread_reflectance_scale=1.0,
    ),
    "wadi-valley": SandProfile(
        WADI_VALLEY_SAND,
        "wadi sand tread",
        (0.42, 0.232, 0.133),
        transition_m=54.0,
        margin_ground=WADI_REGOLITH,
    ),
    "mungo-lunette": SandProfile(
        "Mungo lunette sand",
        "Mungo lunette tread",
        (0.52, 0.414, 0.298),
        transition_m=32.0,
        erosion=SandErosion(
            anchor_lonlat=(143.13, -33.74),
            downslope_deg=252,
            channel_spacing_m=10.5,
            incision_m=1.85,
            min_grade=0.023,
            exposed_material="lunette sandy clay",
            exposed_reflectance=(0.369, 0.192, 0.102),
        ),
    ),
}
ECOREGION_SAND = {103: "namib-dune", 485: "restinga-dune"}
BEACH_SAND_SURFACES = frozenset(
    name
    for profile in SAND_PROFILES.values()
    if profile.detail == BEACH_DETAIL
    for name in profile.surfaces
)
SAND_EROSION_BLENDS = {
    profile.sand: profile.erosion.exposed_material
    for profile in SAND_PROFILES.values()
    if profile.erosion is not None
}
SAND_BED_MATERIALS = {
    profile.sand: f"sediment with {profile.sand}"
    for profile in SAND_PROFILES.values()
    if profile.wet is not None
}
SAND_BED_BLENDS = {
    mixed: f"submerged {sand}" for sand, mixed in SAND_BED_MATERIALS.items()
}
SAND_PARENT_BASES = {
    mixed: name
    for profile in SAND_PROFILES.values()
    for name, mixed in profile.parent_surfaces.items()
}
SAND_PARENT_BLENDS = {
    mixed: profile.margin_ground
    for profile in SAND_PROFILES.values()
    for mixed in profile.parent_surfaces.values()
}
SAND_VEGETATION_BASES = {
    mixed: name
    for profile in SAND_PROFILES.values()
    for name, mixed in profile.vegetation_surfaces.items()
}
SAND_VEGETATION_BLENDS = {
    mixed: profile.sand
    for profile in SAND_PROFILES.values()
    for mixed in profile.vegetation_surfaces.values()
}
SAND_RUT_MATERIALS = {
    sand: f"{sand} with tyre ruts"
    for sand in ("sand", *(profile.sand for profile in SAND_PROFILES.values()))
}
SAND_RUT_BASES = {rutted: sand for sand, rutted in SAND_RUT_MATERIALS.items()}
SAND_WEAR_MATERIALS = {
    "sand": SAND_WHEEL_WEAR,
    **{
        profile.sand: f"{profile.sand} with flattened ripples"
        for profile in SAND_PROFILES.values()
    },
}


def mapped_sand(features):
    areas = []
    for layer, geometry, tags in features:
        if layer == "landcover" and tags.get("class") == "sand":
            valid = shapely.make_valid(geometry)
            areas.extend(shapely.get_parts(valid))
    return shapely.union_all([area for area in areas if area.area > 0])
