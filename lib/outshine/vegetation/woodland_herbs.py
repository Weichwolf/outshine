"""Climate and light response for the shared sheltered ground-cover layer."""

from collections.abc import Callable
from functools import cache
from typing import NamedTuple

import numpy as np

from outshine.vegetation.plant_sites import earth_pattern
from outshine.vegetation.plants.galium import odoratum
from outshine.vegetation.plants.oxalis import acetosella
from outshine.vegetation.shoot_proxy import SmallShoot, crossed_stems, folded_blades
from outshine.vegetation.tube_topology import ring_faces
from outshine.vegetation.understory import fern, low_cover_tuft, small_fern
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


def woodland_herb_mixture(earth, warmth, growth, openness, seed):
    """Return projected foliage shares for the established woodland herb layer."""
    # Fade temperate forms into generic foliage in short, hot or dry growing
    # seasons. The habitat already accounts for elevation and root-zone water.
    temperate = np.minimum((warmth - 6.) / 6., (30. - warmth) / 6.)
    support = growth * smoothstep(np.clip(temperate, 0, 1))
    if not support.any():
        return None
    named = np.broadcast_to(0.78 * support, (len(earth),))
    patch = earth_pattern(earth, seed ^ 0xA436, 9.0)
    sorrel = np.clip(0.49 + 0.6 * (0.51 - openness) + 0.86 * (patch - 0.5), 0.10, 0.90)
    return np.column_stack((1 - named, named * (1 - sorrel), named * sorrel))


def _source_shoot(name, vertices, faces):
    if name in (odoratum.LEAF, odoratum.STEM):
        species = odoratum
    elif name in (acetosella.LEAF, acetosella.PETIOLE):
        species = acetosella
    else:
        return None
    points, triangles = species.geometry()[name]
    return species if points is vertices and triangles is faces else None


def small_herb(name, vertices, faces):
    """Use one distance scale for the blades and their supporting stems."""
    if name == "woodland ferns":
        points, triangles = fern()
        return small_fern() if vertices is points and faces is triangles else None
    species = _source_shoot(name, vertices, faces)
    if species is None:
        return None
    if name == species.LEAF:
        points, indices = folded_blades(vertices, faces, **species.LEAF_FOLD)
    else:
        points, indices = crossed_stems(vertices, species.STEM_SIDES)
    blade_length = odoratum.LEAF_LENGTH_M if species is odoratum else acetosella.LEAFLET_LENGTH_M
    return SmallShoot(np.ascontiguousarray(points, dtype="f4"), indices, blade_length[1] / 6.)


def probe_herb_faces(name, vertices, faces):
    """Reuse the authored vertices of each shoot in low-resolution light views."""
    species = _source_shoot(name, vertices, faces)
    if species is None:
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
    offsets = np.arange(0, len(vertices), stride)
    return (unit + offsets[:, None, None]).reshape(-1, 3).astype(np.int32)
