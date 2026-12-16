"""Join a side platform to a retained underground gallery."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import nearest_points, substring

from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridges import cap_mesh

PORT_INSET_M = 0.01
OVERLAP_TOLERANCE_M2 = 1e-5


@dataclass(frozen=True, slots=True)
class Concourse:
    source_way: int
    rear: shapely.LineString
    footprint: shapely.Polygon
    links: tuple
    floor: float
    headroom: float

    def openings(self):
        for mouth, destination, _ in self.links:
            yield portal_cut(mouth, destination, self.floor, self.headroom)


def portal_cut(mouth, destination, floor, headroom):
    advance = destination.mean(axis=0) - mouth.mean(axis=0)
    inset = advance * (PORT_INSET_M / np.linalg.norm(advance))
    door = shapely.Polygon(np.r_[mouth - inset, mouth[::-1] + inset])
    xyz, faces = cap_mesh(door, lambda xy: np.full(len(xy), floor))
    return ClearanceCut(xyz[faces], headroom)


def passage_mouth(line, station, width):
    start, end = station - width / 2, station + width / 2
    if not 0 < start < end < line.length:
        return None
    path = substring(line, start, end)
    endpoints = np.asarray(path.coords)[[0, -1]]
    if path.length - np.linalg.norm(endpoints[1] - endpoints[0]) > CONTACT_TOLERANCE_M:
        return None
    return endpoints


def _gallery(source, width, platform_back):
    offsets = [
        source.offset_curve(side * width, join_style="mitre") for side in (-1, 1)
    ]
    if any(line.geom_type != "LineString" or line.is_empty for line in offsets):
        return None
    near = min(offsets, key=platform_back.distance)
    left, right = np.asarray(source.coords), np.asarray(near.coords)
    if np.linalg.norm(left[0] - right[-1]) < np.linalg.norm(left[0] - right[0]):
        right = right[::-1]
    area = shapely.Polygon(np.r_[left, right[::-1]])
    return (near, area) if area.is_valid else None


def _link(platform, gallery, fraction, width):
    station = platform.length * fraction
    near = platform.interpolate(station)
    far = nearest_points(near, gallery)[1]
    a = passage_mouth(platform, station, width)
    b = passage_mouth(gallery, gallery.project(far), width)
    if a is None or b is None:
        return None
    return join_passage_mouths(a, b, width)


def join_passage_mouths(a, b, width):
    if (a[1] - a[0]) @ (b[1] - b[0]) < 0:
        b = b[::-1]
    advance = b.mean(axis=0) - a.mean(axis=0)
    length = np.linalg.norm(advance)
    if length <= width:
        return None
    inset = advance * (PORT_INSET_M / length)
    join = shapely.Polygon(np.r_[a - inset, b[::-1] + inset])
    return (a, b, join) if join.is_valid else None


def fit_concourse(record, platform, back, rail_space, project):
    source = record["former_edge"]
    tags = source["tags"]
    if (
        tags.get("railway") != "platform_edge"
        or tags.get("level", tags.get("layer")) != platform.level
        or record["level"] != platform.level
        or len(source["nodes"]) < 2
    ):
        return None
    width, link_width, headroom = (
        record["width_m"],
        record["mouth_width_m"],
        record["headroom_m"],
    )
    fractions = record["mouth_fractions"]
    if (
        not np.isfinite([width, link_width, headroom, *fractions]).all()
        or not 0 < link_width <= width
        or not 0 < headroom <= platform.headroom
        or not fractions
        or any(not 0 < value < 1 for value in fractions)
    ):
        return None
    coordinates = np.asarray([record["nodes"][str(node)] for node in source["nodes"]])
    line = shapely.LineString(project(coordinates[:, 1], coordinates[:, 0]))
    if line.is_ring or not line.is_simple:
        return None
    gallery = _gallery(line, width, back)
    if gallery is None:
        return None
    near, area = gallery
    if area.intersection(rail_space).area > OVERLAP_TOLERANCE_M2:
        return None
    links = []
    for fraction in fractions:
        link = _link(back, near, fraction, link_width)
        if link is None:
            return None
        _, _, space = link
        if space.intersection(rail_space).area > link_width * PORT_INSET_M * 2:
            return None
        if any(space.intersects(other) for _, _, other in links):
            return None
        links.append(link)
    joined = shapely.union_all([area, *(link for _, _, link in links)])
    floor = joined.difference(rail_space)
    if floor.geom_type != "Polygon" or floor.is_empty:
        return None
    return Concourse(source["id"], line, floor, tuple(links), platform.top, headroom)


def passage_surfaces(footprint, elevation, headroom, openings=(), *, open_edges=()):
    """Omit full boundary edges at doors before cutting any crossing volumes."""
    mouths = tuple(shapely.LineString(edge) for edge in open_edges)

    def plane(xy):
        return np.full(len(xy), elevation)

    floor, faces = cap_mesh(footprint, plane)
    yield "station terrazzo", floor, faces
    yield "station passage ceiling", floor + [0, 0, headroom], faces[:, ::-1]

    area = shapely.orient_polygons(footprint)
    for ring in (area.exterior, *area.interiors):
        xy = np.asarray(ring.coords)
        low = np.c_[xy, plane(xy)]
        length = len(low)
        row = np.arange(length - 1)[:, None]
        # A swept cut also trims perpendicular returns at the jambs.
        # Keep those panels intact, including their shared end vertices.
        if mouths:
            points = shapely.points(xy)
            omit = np.zeros(length - 1, dtype=bool)
            for mouth in mouths:
                on = shapely.dwithin(points, mouth, CONTACT_TOLERANCE_M)
                omit |= on[:-1] & on[1:]
            row = row[~omit]
        faces = row + [0, 1, length + 1, 0, length + 1, length]
        walls = np.vstack((low, low + [0, 0, headroom]))
        faces = faces.reshape(-1, 3)[:, ::-1]
        for opening in openings:
            walls, faces = opening.subtract(walls, faces)
        yield "station wall panel", walls, faces


def cut_wall_surfaces(products, openings):
    for material, points, faces in products:
        if material == "station wall panel":
            for cut in openings:
                points, faces = cut.subtract(points, faces)
        yield material, points, faces
