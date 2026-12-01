"""Mount mapped passenger passages between separately generated rail spaces."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles

from .buried_concourse import (
    CONTACT_TOLERANCE_M,
    OVERLAP_TOLERANCE_M2,
    PORT_INSET_M,
    cut_wall_surfaces,
    join_passage_mouths,
    passage_mouth,
    passage_surfaces,
    portal_cut,
)


@dataclass(frozen=True, slots=True)
class PlatformPassage:
    way: int
    start: np.ndarray
    end: np.ndarray
    footprint: shapely.Polygon


def _platform_surface(source):
    return shapely.union_all(
        [
            facet
            for name, points, faces in source.products
            if name in {"station terrazzo", "platform nosing", "platform tactile"}
            for facet in shapely.polygons(points[faces, :2])
        ]
    )


def _mapped_passage(way, nodes, source, target, platform, project, width):
    tags = way["tags"]
    if (
        tags.get("highway") not in {"footway", "corridor"}
        or tags.get("level") != source.platform.level
        or tags.get("indoor") != "yes"
        or tags.get("access") in {"no", "private"}
        or tags.get("oneway:foot") not in {None, "no"}
        or len(way["nodes"]) < 2
    ):
        return None
    lat, lon = np.asarray([nodes[str(node)] for node in way["nodes"]]).T
    trace = shapely.LineString(project(lon, lat))
    endpoints = shapely.points(np.asarray(trace.coords)[[0, -1]])
    on_platform = shapely.covered_by(endpoints, platform)
    on_gallery = shapely.dwithin(endpoints, target.concourse.rear, CONTACT_TOLERANCE_M)
    if not ((on_platform[0] and on_gallery[1]) or (on_platform[1] and on_gallery[0])):
        return None
    boundary = source.platform_back
    crossing = trace.intersection(boundary)
    if crossing.geom_type != "Point" or crossing.is_empty:
        return None
    a = passage_mouth(boundary, boundary.project(crossing), width)
    rear = target.concourse.rear
    b = passage_mouth(rear, rear.project(endpoints[0 if on_gallery[0] else 1]), width)
    if a is None or b is None or (pair := join_passage_mouths(a, b, width)) is None:
        return None
    a, b, footprint = pair
    overlap = width * PORT_INSET_M * 2
    if any(
        footprint.intersection(area).area > overlap
        for area in (source.footprint, target.footprint)
    ):
        return None
    trimmed = footprint.difference(source.footprint.union(target.footprint))
    if trimmed.geom_type != "Polygon" or trimmed.is_empty:
        return None
    return PlatformPassage(way["id"], a, b, trimmed)


def _mount(record, source, target, project, extent, ground, cover, occupied):
    room = target.concourse
    width, headroom = record["mouth_width_m"], record["headroom_m"]
    if (
        source.platform is None
        or source.platform_back is None
        or source.platform.level != record["level"]
        or target.platform.level != record["level"]
        or abs(source.platform.top - room.floor) > CONTACT_TOLERANCE_M
        or not np.isfinite([width, headroom]).all()
        or width <= 0
        or not 0 < headroom <= min(source.platform.headroom, room.headroom)
    ):
        return source, target
    platform = _platform_surface(source)
    accepted = []
    for way in record["ways"]:
        link = _mapped_passage(
            way, record["nodes"], source, target, platform, project, width
        )
        if link is None or not extent.covers(link.footprint):
            continue
        minimum = ground.minimum(link.footprint)
        if not np.isfinite(minimum) or minimum - room.floor - headroom < cover:
            continue
        if any(
            stop > room.floor
            and start < room.floor + headroom
            and link.footprint.intersection(area).area > OVERLAP_TOLERANCE_M2
            for area, start, stop in occupied
        ) or any(link.footprint.intersects(other.footprint) for other in accepted):
            continue
        accepted.append(link)
    if not accepted:
        return source, target
    source_cuts = tuple(
        portal_cut(p.start, p.end, room.floor, headroom) for p in accepted
    )
    target_cuts = tuple(
        portal_cut(p.end, p.start, room.floor, headroom) for p in accepted
    )
    products = tuple(cut_wall_surfaces(source.products, source_cuts))
    external = (
        (material, *crop_triangles(points, faces, extent.bounds))
        for link, opening, exit in zip(accepted, source_cuts, target_cuts, strict=True)
        for material, points, faces in passage_surfaces(
            link.footprint, room.floor, headroom, (opening, exit)
        )
    )
    return (
        replace(
            source,
            footprint=shapely.union_all(
                [source.footprint, *(p.footprint for p in accepted)]
            ),
            products=(*products, *external),
            passages=tuple(accepted),
        ),
        replace(
            target, products=tuple(cut_wall_surfaces(target.products, target_cuts))
        ),
    )


def connect_platforms(records, rails, project, extent, ground, cover, occupied):
    destinations = {
        rail.concourse.source_way: i
        for i, rail in enumerate(rails)
        if rail.concourse is not None
    }
    for i, data in enumerate(records):
        if (record := data.get("transfer")) is None:
            continue
        j = destinations.get(record["concourse_edge"])
        if j is None or i == j:
            continue
        reservations = (
            (item.footprint, item.bed, item.crown)
            for k, item in enumerate(rails)
            if k not in (i, j)
        )
        rails[i], rails[j] = _mount(
            record,
            rails[i],
            rails[j],
            project,
            extent,
            ground,
            cover,
            (*occupied, *reservations),
        )
    return tuple(rails)
