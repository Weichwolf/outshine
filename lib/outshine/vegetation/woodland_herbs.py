"""Authored regional composition for the shared sheltered ground-cover layer."""

from collections.abc import Callable
from functools import cache
from typing import NamedTuple

import numpy as np

from outshine.vegetation.plant_sites import earth_pattern
from outshine.vegetation.plants.galium import odoratum
from outshine.vegetation.plants.oxalis import acetosella
from outshine.vegetation.tube_topology import ring_faces
from outshine.vegetation.understory import low_cover_tuft
from outshine.water.shore_grade import smoothstep


class WoodlandHerbForm(NamedTuple):
    taxon_id: str | None
    leaf: str
    geometry: Callable


def generic_herb():
    return {"woodland low leaves": low_cover_tuft()}


WOODLAND_HERB_FORMS = (
    WoodlandHerbForm(None, "woodland low leaves", generic_herb),
    WoodlandHerbForm(odoratum.TAXON_ID, odoratum.LEAF, odoratum.geometry),
    WoodlandHerbForm(acetosella.TAXON_ID, acetosella.LEAF, acetosella.geometry),
)
WOODLAND_HERB_REGION = (-14.0, 40.0, 42.0, 66.0)


@cache
def woodland_herb_template(index):
    parts = WOODLAND_HERB_FORMS[index].geometry()
    radius = max(np.linalg.norm(points[:, :2], axis=1).max() for points, _ in parts.values())
    return parts, radius


def woodland_herb_mixture(earth, latitude, longitude, openness, seed):
    """Return each form's share of projected foliage depth in the layer."""
    # Use conservative authored limits inside the native ranges. The terrain
    # habitat field still decides whether low herbs can establish at a site.
    west, south, east, north = WOODLAND_HERB_REGION
    east_west = np.minimum((longitude - west) / 8, (east - longitude) / 9)
    north_south = np.minimum((latitude - south) / 7, (north - latitude) / 7)
    support = smoothstep(np.clip(np.minimum(east_west, north_south), 0, 1))
    if not support.any():
        return None
    named = 0.78 * support
    patch = earth_pattern(earth, seed ^ 0xA436, 9.0)
    sorrel = np.clip(0.49 + 0.6 * (0.51 - openness) + 0.86 * (patch - 0.5), 0.10, 0.90)
    return np.column_stack((1 - named, named * (1 - sorrel), named * sorrel))


def probe_herb_faces(name, vertices, faces):
    """Reuse the authored vertices of each shoot in low-resolution light views."""
    if name in (odoratum.LEAF, odoratum.STEM):
        species = odoratum
    elif name in (acetosella.LEAF, acetosella.PETIOLE):
        species = acetosella
    else:
        return faces
    points, triangles = species.geometry()[name]
    if points is not vertices or triangles is not faces:
        return faces
    if name == species.LEAF:
        # Fan from the attachment, preserving both margins and the distal tips.
        border = np.asarray(species.PROBE_OUTLINE)
        unit = np.column_stack((np.full(len(border) - 2, border[0]), border[1:-1], border[2:]))
        stride = 9  # Eight perimeter points and the original fan centre.
    else:
        # Straight tapered axes need only the end rings. Triangulate the
        # planar caps from a corner instead of the extra centre vertex.
        sides = species.STEM_SIDES
        stride = 3 * sides + 2
        ends = np.arange(sides) + np.array([[0], [2 * sides]])
        wall = ring_faces(ends, 3 * sides)[:2 * sides]
        cap = np.array([(0, i, i + 1) for i in range(1, sides - 1)])
        unit = np.vstack((wall, cap, cap[:, ::-1] + 2 * sides))
    offsets = np.arange(0, len(points), stride)
    return (unit + offsets[:, None, None]).reshape(-1, 3).astype(np.int32)
