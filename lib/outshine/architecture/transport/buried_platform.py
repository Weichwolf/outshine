"""Fit a single-sided station platform around an original rail stop."""

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import shapely

from outshine.geometry.mesh_members import rectangular_member
from outshine.geometry.route_sections import section_strip

from .rail_hardware import RAIL_TOP_ABOVE_BED

REFUGE_DEPTH_M = 0.30
NOSING_DEPTH_M = 0.20
EDGE_STRIPE_M = 0.10


@dataclass(frozen=True, slots=True)
class BuriedPlatform:
    stop: int
    level: str
    start: float
    end: float
    transition: float
    side: int
    edge: float
    width: float
    top: float
    headroom: float
    tactile: bool

    def panels(self, station):
        return (station[:-1] >= self.start) & (station[1:] <= self.end)


def _mapped_span(edge, axis, positions, level, side):
    tags = edge["tags"]
    if (
        tags.get("railway") != "platform_edge"
        or tags.get("level", tags.get("layer")) != level
        or len(edge["nodes"]) < 2
    ):
        return None
    points = positions(edge["nodes"])
    station = shapely.line_locate_point(axis, shapely.points(points))
    if not (np.all(np.diff(station) > 0) or np.all(np.diff(station) < 0)):
        return None
    centre = shapely.get_coordinates(shapely.line_interpolate_point(axis, station))
    fore = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, np.minimum(station + 0.01, axis.length))
    )
    aft = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, np.maximum(station - 0.01, 0))
    )
    normal = (fore - aft)[:, ::-1] * [-1, 1]
    if np.any(np.einsum("ij,ij->i", points - centre, normal) * side <= 0):
        return None
    return float(station.min()), float(station.max())


def platform_at_stop(record, axis, project, bed, gauge):
    profile = record["platform"]
    stop = profile["stop"]
    tags = stop["tags"]
    tracks = [way for way in record["ways"] if stop["id"] in way["nodes"]]
    if (
        tags.get("public_transport") != "stop_position"
        or tags.get("railway") != "stop"
        or not tags.get("level", "").startswith("-")
        or not tracks
        or any(
            way["tags"].get("level", tags["level"]) != tags["level"] for way in tracks
        )
    ):
        return None
    gauge_offset = profile["edge_from_running_m"]
    rise = profile["above_rail_m"]
    width = profile["width_m"]
    headroom = profile["headroom_m"]
    transition = profile["transition_m"]
    if (
        not np.isfinite([gauge_offset, rise, width, headroom, transition]).all()
        or min(gauge_offset, rise, width, headroom, transition) <= 0
        or width <= REFUGE_DEPTH_M
        or RAIL_TOP_ABOVE_BED + rise <= NOSING_DEPTH_M
    ):
        return None

    def positions(ids):
        lat, lon = np.asarray([record["nodes"][str(node)] for node in ids]).T
        return project(lon, lat)

    station = axis.project(shapely.Point(positions([stop["id"]])[0]))
    side = {"left": 1, "right": -1}[profile["side"]]
    if edge := profile.get("edge"):
        span = _mapped_span(edge, axis, positions, tags["level"], side)
        if span is None:
            return None
        start, end = span
    else:
        length = profile["length_m"]
        if not np.isfinite(length) or length <= 0:
            return None
        start, end = station - length / 2, station + length / 2
    if not transition < start < station < end < axis.length - transition:
        return None
    return BuriedPlatform(
        stop["id"],
        tags["level"],
        start,
        end,
        transition,
        side,
        gauge / 2 + gauge_offset,
        width,
        bed + RAIL_TOP_ABOVE_BED + rise,
        headroom,
        profile.get("tactile", False),
    )


def widen_platform(platform, station, sections, width):
    knots = (
        platform.start - platform.transition,
        platform.start,
        platform.end,
        platform.end + platform.transition,
    )
    # Insert the joins without disturbing the original miter or track phase.
    distances = np.unique(np.r_[station, knots])
    sections = np.stack(
        [
            np.interp(distances, station, component)
            for component in sections.reshape(-1, 4).T
        ],
        axis=1,
    ).reshape(-1, 2, 2)
    blend = np.interp(distances, knots, [0, 1, 1, 0])
    growth = platform.edge + platform.width - width / 2
    expanded = sections.copy()
    side = 1 if platform.side > 0 else 0
    expanded[:, side] += (sections[:, side] - sections[:, 1 - side]) * (
        blend * growth / width
    )[:, None]
    cells = shapely.polygons(
        np.concatenate((expanded[:-1], expanded[1:, ::-1]), axis=1)
    )
    if not shapely.is_valid(cells).all():
        return None
    footprint = shapely.union_all(cells)
    if (
        footprint.geom_type != "Polygon"
        or footprint.area + 1e-5 < shapely.area(cells).sum()
    ):
        return None
    return distances, sections, expanded, blend, footprint


def platform_surfaces(platform, station, sections, width, bed):
    rows = sections[(station >= platform.start) & (station <= platform.end)]
    top = platform.top
    edge = platform.edge
    back = edge + platform.width
    underside = top - NOSING_DEPTH_M
    recess = edge + REFUGE_DEPTH_M

    def surface(name, offsets, height, reverse=False):
        lateral = 0.5 + platform.side * np.asarray(offsets) / width
        points, faces = section_strip(rows, lateral, height)
        return name, points, faces[:, ::-1] if reverse else faces

    stripe = edge + EDGE_STRIPE_M
    front = stripe + 0.30 if platform.tactile else stripe
    for material, a, b in (
        ("platform nosing", edge, stripe),
        ("platform tactile", stripe, front),
        ("station terrazzo", front, back),
    ):
        if b > a:
            yield surface(material, [a, b], top, platform.side > 0)
    yield surface(
        "tunnel concrete",
        [recess, recess, edge, edge],
        [bed, underside, underside, top],
        platform.side > 0,
    )
    end = np.asarray([recess, recess, edge, edge, back, back])
    ends = rows[[0, -1]]
    xy = ends[:, :1] + (ends[:, 1:] - ends[:, :1]) * (
        0.5 + platform.side * end[None, :, None] / width
    )
    z = np.broadcast_to([bed, underside, underside, top, top, bed], xy.shape[:2])
    cap = np.array([[0, 1, 4], [0, 4, 5], [1, 2, 3], [1, 3, 4]])
    if platform.side < 0:
        cap = cap[:, ::-1]
    yield (
        "tunnel concrete",
        np.dstack((xy, z)).reshape(-1, 3),
        np.vstack((cap, cap[:, ::-1] + 6)),
    )

    yield from _end_guards(rows, platform, width)


def _end_guards(rows, platform, width):
    products = []
    mesh = SimpleNamespace(add=lambda *product: products.append(product))
    for row, inner in ((rows[0], rows[1]), (rows[-1], rows[-2])):
        span = row[1] - row[0]
        edge_xy, wall_xy = (
            row[0]
            + (
                0.5
                + platform.side
                * (platform.edge + np.array([0.20, platform.width - 0.07]))
                / width
            )[:, None]
            * span
        )
        along = np.r_[wall_xy - edge_xy, 0]
        along /= np.linalg.norm(along)
        outward = np.array([-along[1], along[0], 0])
        a, b = np.r_[edge_xy, platform.top], np.r_[wall_xy, platform.top]
        # Put the outside face at the slab end and the members on the slab.
        travel = (inner - row).mean(axis=0)
        inward = np.sign(outward[:2] @ travel) * outward * 0.03
        a += inward
        b += inward
        for height in (0.12, 1.05):
            z = np.array([0, 0, height])
            rectangular_member(mesh, a + z, b + z, outward, 0.04, 0.045, "bridge metal")
        count = 1 + int(np.ceil(np.linalg.norm(b - a) / 0.13))
        for base in np.linspace(a, b, count):
            rectangular_member(
                mesh, base, base + [0, 0, 1.05], along, 0.020, 0.030, "bridge metal"
            )
    for material, vertices, faces in products:
        yield material, vertices, np.asarray(faces)
