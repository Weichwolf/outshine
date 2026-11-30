"""Sweep covered rail alignments from mapped nodes and a selected elevation."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles

from .bridge_passages import route_sections
from .passage_pavement import profile_triangles
from .rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    RailRecipe,
    bake_rail_sleepers,
    build_rail_hardware,
)

LINING = {"concrete": "tunnel concrete", "cast iron": "tunnel cast iron"}
MINIMUM_COVER_M = 1.0
CONFLICT_AREA_M2 = 1e-5


@dataclass(frozen=True, slots=True)
class BuriedRail:
    ways: tuple[int, ...]
    axis: shapely.LineString
    gauge_m: float
    direction: int
    bed: float
    crown: float
    footprint: shapely.Geometry
    products: tuple


def _track_source(record, project):
    ways = record["ways"]
    if not ways:
        return None
    tags = [way["tags"] for way in ways]
    domains = {
        (tag.get("railway"), tag.get("tunnel"), tag.get("layer"), tag.get("gauge"))
        for tag in tags
    }
    if len(domains) != 1:
        return None
    [(mode, tunnel, layer, gauge)] = domains
    if mode not in {"rail", "subway", "light_rail"} or tunnel != "yes":
        return None
    if (
        not isinstance(gauge, str)
        or not gauge.isdecimal()
        or not isinstance(layer, str)
        or not layer.startswith("-")
        or not layer[1:].isdecimal()
        or int(layer) >= 0
    ):
        return None
    direction_codes = {None: 0, "no": 0, "yes": 1, "-1": -1}
    directions = {direction_codes.get(tag.get("oneway")) for tag in tags}
    if len(directions) != 1 or None in directions:
        return None
    chains = [way["nodes"] for way in ways]
    if any(len(chain) < 2 for chain in chains):
        return None
    if any(left[-1] != right[0] for left, right in pairwise(chains)):
        return None
    nodes = [chains[0][0], *(node for chain in chains for node in chain[1:])]
    lat, lon = np.asarray([record["nodes"][str(node)] for node in nodes]).T
    if not np.isfinite([lat, lon]).all():
        return None
    axis = shapely.LineString(project(lon, lat))
    if axis.is_ring or not axis.is_simple:
        return None
    return axis, int(gauge) / 1000, directions.pop()


def _strip(sections, lateral, height):
    xy = sections[:, :1] + (sections[:, 1:] - sections[:, :1]) * lateral[None, :, None]
    z = np.broadcast_to(height, xy.shape[:2])
    points = np.dstack((xy, z)).reshape(-1, 3)
    return points, profile_triangles(len(sections), len(lateral))


def _lining(sections, bed, side, rise):
    theta = np.linspace(0, np.pi, 33)
    lateral = np.r_[0, 0.5 * (1 - np.cos(theta)), 1]
    vertical = np.r_[0, side + rise * np.sin(theta), 0]
    return _strip(sections, lateral, bed + vertical)


def _conductors(profile, sections, width, track, bed, recipe):
    outer = profile["outer_offset_m"] + recipe.gauge_m / 2
    outer *= {"left": 1, "right": -1}[profile["side"]]
    contact = 0.085
    head = 0.055
    sleeper_length = recipe.sleeper_length_m
    sleeper_height = recipe.sleeper_height_m
    for x, delta in ((0, profile["center_top_m"]), (outer, profile["outer_top_m"])):
        underside = RAIL_TOP_ABOVE_BED + delta - head
        lateral = 0.5 + (x + contact / 2 * np.array([-1, -1, 1, 1, -1])) / width
        if (
            not np.isfinite([x, underside]).all()
            or abs(x) + 0.07 >= sleeper_length / 2
            or min(lateral) <= 0
            or max(lateral) >= 1
            or underside <= sleeper_height
        ):
            raise ValueError(
                "Conductor rails require free width and supported insulators"
            )
        z = bed + underside + np.array([0, head, head, 0, 0])
        vertices, faces = _strip(sections, lateral, z)
        yield "conductor rail", vertices, faces[:, ::-1]

        supports = track.sleeper_transforms[::4].copy()
        supports[:, :2, 3] += x * supports[:, :2, 0] / sleeper_length
        supports[:, 2, 3] += sleeper_height
        supports[:, :, :2] *= [0.14 / sleeper_length, 0.15 / recipe.sleeper_width_m]
        supports[:, 2, 2] = underside - sleeper_height
        mesh = bake_rail_sleepers(supports)
        yield "conductor insulator", mesh.vertices, mesh.triangles


def _plan(record, project, datum, extent, ground):
    source = _track_source(record, project)
    if source is None:
        return None
    axis, gauge, direction = source
    if not 0.5 <= gauge <= 2.0:
        return None
    bed = float(record["bed_elevation_m"]) - datum
    width, side, rise = (
        float(record[name]) for name in ("width_m", "side_m", "arch_rise_m")
    )
    if not np.isfinite([bed, width, side, rise]).all() or min(width, side, rise) <= 0:
        return None
    if not axis.dwithin(extent, width):
        return None
    crown = bed + side + rise
    sectioned = route_sections(axis, width, spread_miters=True)
    if sectioned is None:
        return None
    _, sections, _, footprint = sectioned
    local = footprint.intersection(extent)
    if local.is_empty:
        return None
    minimum = ground.minimum(local)
    if not np.isfinite(minimum) or minimum - crown < MINIMUM_COVER_M:
        return None
    recipe = RailRecipe(gauge_m=gauge)
    track, _ = build_rail_hardware(np.asarray(axis.coords), bed, recipe)
    if (
        track is None
        or not shapely.covers(footprint.buffer(2e-6), track.footprints).all()
    ):
        return None
    sleepers = bake_rail_sleepers(track.sleeper_transforms)
    floor = np.column_stack((sections.reshape(-1, 2), np.full(sections.size // 2, bed)))
    meshes = (
        ("rail ballast", floor, profile_triangles(len(sections), 2)[:, ::-1]),
        (LINING[record["lining"]], *_lining(sections, bed, side, rise)),
        ("rail head", track.rails.vertices, track.rails.triangles),
        ("rail sleeper", sleepers.vertices, sleepers.triangles),
    )
    profile = record.get("conductors")
    if profile and all(
        way["tags"].get("electrified") == "4th_rail" for way in record["ways"]
    ):
        meshes += tuple(_conductors(profile, sections, width, track, bed, recipe))
    products = tuple(
        (material, *crop_triangles(vertices, faces, extent.bounds))
        for material, vertices, faces in meshes
    )
    return BuriedRail(
        tuple(way["id"] for way in record["ways"]),
        axis,
        gauge,
        direction,
        bed,
        crown,
        local,
        products,
    )


def plan_buried_rails(records, project, datum, extent, ground, *, occupied=()):
    planned = tuple(
        result
        for record in records
        if (result := _plan(record, project, datum, extent, ground)) is not None
    )
    volumes = tuple((item.footprint, item.bed, item.crown) for item in planned) + tuple(
        occupied
    )
    index = shapely.STRtree([area for area, _, _ in volumes])
    rejected = set()
    for i, item in enumerate(planned):
        for j in index.query(item.footprint, predicate="intersects"):
            if j <= i:
                continue
            area, bottom, top = volumes[j]
            if (
                min(item.crown, top) > max(item.bed, bottom)
                and item.footprint.intersection(area).area > CONFLICT_AREA_M2
            ):
                rejected.update((i, j))
    return tuple(item for i, item in enumerate(planned) if i not in rejected)
