"""Authored regional composition for the shared sheltered ground-cover layer."""

from collections.abc import Callable
from functools import cache
from typing import NamedTuple

import numpy as np

from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.plants.galium import odoratum
from outshine.vegetation.plants.oxalis import acetosella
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


@cache
def woodland_herb_template(index):
    parts = WOODLAND_HERB_FORMS[index].geometry()
    radius = max(np.linalg.norm(points[:, :2], axis=1).max() for points, _ in parts.values())
    return parts, radius


def woodland_herb_mixture(source, xy, latitude, longitude, openness, seed):
    """Blend a temperate European core recipe into the generic woodland layer."""
    # Use conservative authored limits inside the native ranges. The terrain
    # habitat field still decides whether low herbs can establish at a site.
    east_west = np.minimum((longitude + 14) / 8, (42 - longitude) / 9)
    north_south = np.minimum((latitude - 40) / 7, (66 - latitude) / 7)
    support = smoothstep(np.clip(np.minimum(east_west, north_south), 0, 1))
    if not support.any():
        return None
    named = 0.78 * support
    patch = patch_density(source, xy, seed ^ 0xA436, scale=1.4)
    sorrel = np.clip(0.49 + 0.6 * (0.51 - openness) + 0.86 * (patch - 0.5), 0.10, 0.90)
    return np.column_stack((1 - named, named * (1 - sorrel), named * sorrel))
