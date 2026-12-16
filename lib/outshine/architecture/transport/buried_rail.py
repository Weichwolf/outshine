"""Sweep covered rail alignments from mapped nodes and a selected elevation."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.route_sections import (
    profile_triangles,
    route_sections,
    section_strip,
)

from .buried_concourse import (
    Concourse,
    cut_wall_surfaces,
    fit_concourse,
    passage_surfaces,
)
from .buried_connections import PlatformPassage, connect_platforms
from .buried_platform import (
    BuriedPlatform,
    platform_at_stop,
    platform_surfaces,
    widen_platform,
)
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
    platform: BuriedPlatform | None
    concourse: Concourse | None
    platform_back: shapely.LineString | None
    passages: tuple[PlatformPassage, ...] = ()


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


def bore_lining(
    sections, bed, side, rise, material, *, platform=None, blend=None, panels=None
):
    theta = np.linspace(0, np.pi, 33)
    arc = 0.5 * (1 - np.cos(theta))
    vertical = np.broadcast_to(side + rise * np.sin(theta), (len(sections), len(arc)))
    if platform is not None:
        fraction = arc if platform.side > 0 else 1 - arc
        lift = max(0.0, platform.top + platform.headroom - bed - side)
        vertical = vertical + (lift * blend[:, None]) * fraction[None, :]
    z = np.pad(vertical, ((0, 0), (1, 1)))
    lateral = np.r_[0, arc, 1]
    points, faces = section_strip(sections, lateral, bed + z)
    if platform is not None:
        index = faces[:, 0] // len(lateral)
        across = faces[:, 0] % len(lateral)
        paved = across >= len(lateral) // 2
        panel_faces = panels[index] & (paved if platform.side > 0 else ~paved)
        yield "station wall panel", points, faces[panel_faces]
        faces = faces[~panel_faces]
    yield material, points, faces


def bore_floor(sections, bed):
    vertices = np.column_stack(
        (sections.reshape(-1, 2), np.full(sections.size // 2, bed))
    )
    return "rail ballast", vertices, profile_triangles(len(sections), 2)[:, ::-1]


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
        vertices, faces = section_strip(sections, lateral, z)
        yield "conductor rail", vertices, faces[:, ::-1]

        supports = track.sleeper_transforms[::4].copy()
        supports[:, :2, 3] += x * supports[:, :2, 0] / sleeper_length
        supports[:, 2, 3] += sleeper_height
        supports[:, :, :2] *= [0.14 / sleeper_length, 0.15 / recipe.sleeper_width_m]
        supports[:, 2, 2] = underside - sleeper_height
        mesh = bake_rail_sleepers(supports)
        yield "conductor insulator", mesh.vertices, mesh.triangles


def _covered_concourse(data, platform, back, footprint, extent, project, ground):
    if data is None or platform is None:
        return None, shapely.Polygon()
    concourse = fit_concourse(data, platform, back, footprint, project)
    if concourse is None:
        return None, shapely.Polygon()
    gallery = concourse.footprint.intersection(extent)
    if not gallery.is_empty:
        cover = ground.minimum(gallery) - concourse.floor - concourse.headroom
        if not np.isfinite(cover) or cover < MINIMUM_COVER_M:
            return None, shapely.Polygon()
    return concourse, gallery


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
    if "concourse" not in record and not axis.dwithin(extent, width):
        return None
    crown = bed + side + rise
    sectioned = route_sections(axis, width, spread_miters=True)
    if sectioned is None:
        return None
    station, sections, _, footprint = sectioned
    lining_sections = sections
    platform = back = None
    blend = panels = None
    if "platform" in record:
        platform = platform_at_stop(record, axis, project, bed, gauge)
        if platform is None:
            return None
        expanded = widen_platform(platform, station, sections, width)
        if expanded is None:
            return None
        station, sections, lining_sections, blend, footprint = expanded
        panels = platform.panels(station)
        back = shapely.LineString(
            lining_sections[
                (station >= platform.start) & (station <= platform.end),
                int(platform.side > 0),
            ]
        )
        crown = max(crown, platform.top + platform.headroom + rise)
    local = footprint.intersection(extent)
    if not local.is_empty:
        minimum = ground.minimum(local)
        if not np.isfinite(minimum) or minimum - crown < MINIMUM_COVER_M:
            return None
    concourse, gallery = _covered_concourse(
        record.get("concourse"), platform, back, footprint, extent, project, ground
    )
    if not gallery.is_empty:
        local = local.union(gallery)
    if local.is_empty:
        return None
    recipe = RailRecipe(gauge_m=gauge)
    track, _ = build_rail_hardware(np.asarray(axis.coords), bed, recipe)
    if (
        track is None
        or not shapely.covers(footprint.buffer(2e-6), track.footprints).all()
    ):
        return None
    sleepers = bake_rail_sleepers(track.sleeper_transforms)
    lining = tuple(
        bore_lining(
            lining_sections,
            bed,
            side,
            rise,
            LINING[record["lining"]],
            platform=platform,
            blend=blend,
            panels=panels,
        )
    )
    if concourse is not None:
        openings = tuple(concourse.openings())
        lining = (
            *cut_wall_surfaces(lining, openings),
            *passage_surfaces(
                concourse.footprint, concourse.floor, concourse.headroom, openings
            ),
        )
    meshes = (
        bore_floor(lining_sections, bed),
        *lining,
        ("rail head", track.rails.vertices, track.rails.triangles),
        ("rail sleeper", sleepers.vertices, sleepers.triangles),
    )
    if platform is not None:
        meshes += tuple(platform_surfaces(platform, station, sections, width, bed))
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
        platform,
        concourse,
        back,
    )


def plan_buried_rails(records, project, datum, extent, ground, *, occupied=()):
    planned, sources = [], []
    for record in records:
        result = _plan(record, project, datum, extent, ground)
        if result is None and "platform" in record:
            track = dict(record)
            del track["platform"]
            result = _plan(track, project, datum, extent, ground)
        if result is not None:
            planned.append(result)
            sources.append(record)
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
    accepted = [i for i in range(len(planned)) if i not in rejected]
    return connect_platforms(
        [sources[i] for i in accepted],
        [planned[i] for i in accepted],
        project,
        extent,
        ground,
        MINIMUM_COVER_M,
        occupied,
    )
