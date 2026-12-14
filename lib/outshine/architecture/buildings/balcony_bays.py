"""Stack glazed balcony doors and guarded decks on clear residential bays."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import shapely

from .balconies import BalconyPlan, balcony_surface
from .building_colours import building_seed

RESIDENTIAL = {"apartments", "residential", "hotel", "dormitory", "flats"}


@dataclass(frozen=True, slots=True)
class BalconySite:
    buildings: shapely.STRtree
    seed: int
    entrance: float | None = None


def balcony_site(form, tags, buildings):
    use = tags.get("building")
    if (
        tags.get("balcony") == "no"
        or tags.get("historic") not in (None, "no", False)
        or form.minimum_height
        or form.passages
        or form.station
        or form.top - form.bottom < 6.4
    ):
        return None
    seed = building_seed(tags, None, None)
    # Unclassified compact mid-rise blocks may be residential.
    inferred = (
        use in (None, "yes")
        and seed is not None
        and form.top - form.bottom >= 9
        and form.polygon.area <= 1200
    )
    if not inferred and use not in RESIDENTIAL and tags.get("balcony") != "yes":
        return None
    return BalconySite(buildings, seed or 0)


def balcony_columns(site, a, axis, normal, pitch, columns, detailed):
    if pitch < 2.7 or columns < 3:
        return {}
    plan = BalconyPlan(min(pitch - 0.36, 3.2), back_m=0.18)
    stride = 3 + site.seed % 2
    bays = {}
    for col in range((site.seed >> 4) % min(stride, columns), columns, stride):
        centre = (col + 0.5) * pitch
        if not detailed[col] or (
            site.entrance is not None
            and abs(site.entrance - centre) < plan.width_m / 2 + 1.2
        ):
            continue
        ends = a + np.outer(
            centre + np.array([-1, 1]) * (plan.width_m / 2 + plan.depth_m), axis
        )
        # Keep opposing decks apart and check returns on this same footprint.
        envelope = shapely.Polygon(
            np.vstack((ends + 0.001 * normal, ends[::-1] + 2 * plan.depth_m * normal))
        )
        if not site.buildings.query(envelope, "intersects").size:
            bays[col] = plan
    return bays


def door_opening(centre, height):
    return centre - 1.05, 0.015, centre + 1.05, min(2.35, height - 0.25)


@lru_cache(maxsize=64)
def deck_parts(plan):
    surface = balcony_surface(plan)
    points = surface["vertices"][:, [0, 2, 1]]
    points[:, 2] *= -1
    return points, tuple(surface["faces"][surface["roles"] == role] for role in (0, 1))


def draw_stack(meshes, plan, repeat, glazing, a, axis, normal, bottom, wall):
    from outshine.materials.palette import WINDOW_GLAZING

    from .facade import clipped_wall, placed
    from .street_facade import opening_parts

    pitch, height = repeat.cell_size_m
    opening = door_opening(pitch / 2, height)
    panel = clipped_wall(shapely.box(0, 0, pitch, height), [shapely.box(*opening)])
    deck, (slab, guard) = deck_parts(plan)
    centre = a + axis * (pitch / 2)
    for row in range(repeat.rows):
        floor = bottom + row * height
        placed(meshes, wall, *panel, a, axis, normal, floor)
        glass = WINDOW_GLAZING if glazing is not None and glazing[0, row] else "glass"
        for material, vertices, faces in opening_parts(
            opening, glass, True, recess=plan.back_m
        ):
            placed(meshes, material, vertices, faces, a, axis, normal, floor)
        placed(meshes, "street trim", deck, slab, centre, axis, normal, floor)
        placed(meshes, wall, deck, guard, centre, axis, normal, floor)
