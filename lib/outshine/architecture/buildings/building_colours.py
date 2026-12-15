"""Resolve mapped paint and mineral finishes on outlines and visible parts."""

from string import hexdigits
from zlib import crc32

import shapely
from PIL import ImageColor

from outshine.architecture.buildings.building_envelope import outline_matches
from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.construction import default_surface

# Reuse a bounded set of pigment mixes across mesh batches.
MINERAL_TINTS = (
    "#e3dfd2",
    "#d5d2c9",
    "#c4c1b9",
    "#aaa8a1",
    "#e5dbc3",
    "#d9c8ae",
    "#cbb99e",
    "#b4a491",
    "#d6d7cc",
    "#b7c0b9",
    "#adb3b6",
    "#9c9d97",
    "#dfcbbc",
    "#ceafa0",
    "#b28c78",
    "#c5ad88",
)


def building_seed(tags, centre, source):
    identity = tags.get("id")
    # One vector feature can cover a neighbourhood of detached buildings.
    # Use the parent centroid in geographic space, independent of the eye.
    if centre is not None and hasattr(source, "metres"):
        lon = (source.lon + centre[0] / source.metres[0] + 180) % 360 - 180
        lat = source.lat + centre[1] / source.metres[1]
        identity = f"{identity}/{round(lon * 1e6) % 360000000}/{round(lat * 1e6)}"
    return None if identity is None else crc32(str(identity).encode())


def facade_finishes(geometries, properties, source, groups):
    """Keep mapped paint, otherwise choose one mineral tint per parent."""
    colours = facade_colours(geometries, properties)
    centres = shapely.get_coordinates(shapely.centroid(geometries))
    selected = {}
    for i, colour in enumerate(colours):
        if colour is not None:
            continue
        parent = groups.get(i, i)
        tags = properties[parent]
        if tags.get("id") is None:
            continue
        if parent not in selected:
            seed = building_seed(tags, centres[parent], source)
            # Use different bits for colour and window proportions.
            selected[parent] = MINERAL_TINTS[(seed >> 8) % len(MINERAL_TINTS)]
        colours[i] = selected[parent]
    return colours


def facade_material(colour):
    return wall_material(
        default_surface("building.rendered_envelope", "facade_finish"), colour
    )


def mapped_colour(properties):
    value = properties.get("building:colour") or properties.get("colour")
    return parse_colour(value)


def parse_colour(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) == 6 and all(channel in hexdigits for channel in value):
        value = "#" + value
    try:
        rgb = ImageColor.getrgb(value)
    except ValueError:
        return None
    if len(rgb) == 4 and rgb[3] != 255:
        return None
    if not all(0 <= channel <= 255 for channel in rgb[:3]):
        return None
    return "#" + bytes(rgb[:3]).hex()


def facade_colours(geometries, properties):
    colours = [mapped_colour(p) for p in properties]
    parents = [i for i, p in enumerate(properties) if colours[i] and suppressed(p)]
    children = [
        i for i, p in enumerate(properties) if not colours[i] and not suppressed(p)
    ]
    owner = {}
    for child, parent, rank in outline_matches(geometries, parents, children):
        prior = owner.get(child)
        if prior is None or rank < prior[0]:
            owner[child] = (rank, colours[parent])
        elif rank == prior[0] and colours[parent] != prior[1]:
            owner[child] = (rank, None)
    for child, (_, colour) in owner.items():
        colours[child] = colour
    return colours


def wall_material(base, colour):
    return f"{base} {colour}" if colour else base
