"""Select one finish for the entire pitched roof, from eaves to ridge."""

from dataclasses import dataclass

from .building_colours import building_seed, parse_colour, wall_material
from .clay_roof import FINISHES

CLAY_TINTS = (
    "#8b513d",
    "#975f45",
    "#86523e",
    "#764a3c",
    "#7f4936",
    "#935444",
    "#67443a",
    "#694e45",
    "#9f694e",
    "#81463c",
    "#775444",
    "#625253",
)
SHEETS = {
    "metal",
    "metal_sheet",
    "sheet_metal",
    "steel",
    "zinc",
    "aluminium",
    "tin",
    "corrugated_metal",
}


@dataclass(frozen=True)
class RoofFinish:
    field: str
    courses: tuple[str, ...]


def pitched_finish(tags, footprint=None, source=None):
    material = tags.get("roof:material") or tags.get("roof_material")
    tint = parse_colour(
        tags.get("roof:colour")
        or tags.get("roof:color")
        or tags.get("roof_colour")
        or tags.get("roof_color")
    )
    if material not in (None, "tiles", "roof_tiles", "clay_tiles"):
        base = {
            "slate": "roof slate",
            "copper": "roof copper",
            "concrete": "roof ballast",
            "glass": "roof glass",
        }.get(material, "roof sheet" if material in SHEETS else "roof")
        return RoofFinish(wall_material(base, tint), ())

    if not tint and footprint is not None and tags.get("id") is not None:
        seed = building_seed(tags, footprint.centroid.coords[0], source)
        tint = CLAY_TINTS[(seed >> 16) % len(CLAY_TINTS)]
    if not tint:
        return RoofFinish("roof tile", FINISHES)

    channels = bytes.fromhex(tint[1:])
    courses = tuple(
        base + " #" + bytes(min(255, round(value * factor)) for value in channels).hex()
        for base, factor in zip(FINISHES, (1.0, 1.085, 0.90), strict=True)
    )
    return RoofFinish(wall_material("roof tile", tint), courses)
