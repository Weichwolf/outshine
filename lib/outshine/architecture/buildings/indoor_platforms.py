"""Fit a below-grade island platform to its doorway and original rail axes."""

from dataclasses import dataclass
from math import cos, pi

import numpy as np
import shapely

from outshine.architecture.buildings.indoor_route import IndoorRoute
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.mesh_members import rectangular_member
from outshine.terrain.ground_surface import polygons
from outshine.architecture.transport.bridges import cap_mesh, slab
from outshine.architecture.transport.elevated_rail import BALLAST_WIDTH
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    RailHardware,
    RailRecipe,
    bake_rail_sleepers,
    build_rail_hardware,
)
from outshine.architecture.transport.road_tunnels import wall_panels

PORTAL_LEAD_M = 0.30
CASING_DEPTH_M = 0.24


@dataclass(frozen=True, slots=True)
class PlatformTrack:
    axis: shapely.LineString
    hardware: RailHardware
    bed: shapely.Geometry
    portals: tuple[shapely.Geometry, ...]
    stops: tuple[tuple[np.ndarray, np.ndarray], ...]


@dataclass(frozen=True, slots=True)
class IndoorPlatform:
    surface: shapely.Polygon
    hall: shapely.Polygon
    tracks: tuple[PlatformTrack, PlatformTrack]
    doorway: shapely.LineString
    crop: shapely.Polygon
    height: float
    rail_head: float
    roof: float
    boarding_offset: float
    door_head: float

    @property
    def base(self):
        return self.rail_head - RAIL_TOP_ABOVE_BED - CASING_DEPTH_M

    def clearance(self):
        points, faces = cap_mesh(self.hall, lambda xy: np.full(len(xy), self.base))
        return ClearanceCut(points[faces], self.roof + CASING_DEPTH_M - self.base)


def _door_side(edge, platform, span):
    along = edge[1] - edge[0]
    along /= np.linalg.norm(along)
    inward = along[::-1] * [-1, 1]
    center = edge.mean(axis=0)
    if inward @ (np.asarray(platform.centroid.coords[0]) - center) < 0:
        inward = -inward
    a, b = center - along * span, center + along * span
    return inward, shapely.Polygon([a, b, b + inward * span, a + inward * span])


def _source_axes(records, position, level, refs):
    axes = []
    for way in records:
        tags = way["tags"]
        if (
            tags.get("railway") != "rail"
            or tags.get("level") != level
            or tags.get("railway:track_ref") not in refs
            or not str(tags.get("gauge", "")).isdecimal()
            or len(way["nodes"]) < 2
        ):
            return ()
        axis = shapely.LineString(position(way["nodes"]))
        gauge = int(tags["gauge"])
        if not axis.is_simple or axis.length <= 0 or not 500 <= gauge <= 2500:
            return ()
        axes.append((axis, gauge, (way["nodes"][0], way["nodes"][-1])))
    return axes


def fit_indoor_platform(
    route: IndoorRoute, record, ways, position, door, extent, height, *, buffer_nodes=()
):
    """Keep the selected low-platform profile and its limits explicit."""
    outline = ways.get(record["way"])
    tracks = [ways.get(key) for key in record["tracks"]]
    offset, boarding_height, headroom = (
        record["edge_offset_m"],
        record["boarding_height_m"],
        record["track_headroom_m"],
    )
    if (
        outline is None
        or len(tracks) != 2
        or None in tracks
        or not np.isfinite([offset, boarding_height, headroom]).all()
        or not 0.5 < offset < 3.0
        or not 0 < boarding_height < 2.0
        or not 3.0 < headroom < 10.0
    ):
        return None
    tags = outline["tags"]
    ids = outline["nodes"]
    if (
        tags.get("railway") != "platform"
        or len(ids) < 4
        or door not in ids
        or ids[0] != ids[-1]
    ):
        return None
    level = min(route.transfer.start[1], route.transfer.end[1])
    if tags.get("level") != str(int(level)) or int(level) != level:
        return None
    level = tags["level"]
    refs = set(tags.get("ref", "").split(";"))
    if {w["tags"].get("railway:track_ref") for w in tracks} != refs:
        return None
    try:
        axes = _source_axes(tracks, position, level, refs)
        mapped = shapely.Polygon(position(ids))
    except KeyError:
        return None
    if not axes or not mapped.is_valid or mapped.is_empty:
        return None
    doorway = route.approach.ports[0]
    edge = np.asarray(doorway.coords)
    margin = offset + BALLAST_WIDTH / 2 + CASING_DEPTH_M
    inward, half = _door_side(edge, mapped, mapped.length + 2 * margin)
    hall = mapped.buffer(margin, join_style="mitre").intersection(half)
    arc_segments = 16
    radius = offset / cos(pi / (4 * arc_segments))
    rails = shapely.union_all(
        [axis.buffer(radius, quad_segs=arc_segments) for axis, _, _ in axes]
    )
    throat = shapely.Polygon(np.r_[edge, edge[::-1] + inward * PORTAL_LEAD_M])
    area = mapped.difference(rails, grid_size=1e-6)
    if not area.covers(shapely.LineString(edge + inward * PORTAL_LEAD_M)):
        return None
    if throat.intersection(rails).area > 1e-6:
        return None
    area = area.union(throat, grid_size=1e-6).intersection(hall, grid_size=1e-6)
    area = area.difference(route.approach.footprint, grid_size=1e-6)
    surface, local = (
        geom.intersection(extent, grid_size=1e-6) for geom in (area, hall)
    )
    if (
        not isinstance(surface, shapely.Polygon)
        or not isinstance(local, shapely.Polygon)
        or surface.boundary.intersection(doorway, grid_size=1e-6).length
        < doorway.length - 1e-5
    ):
        return None
    rail_top = route.approach.height - boarding_height
    roof = rail_top + headroom
    bounds = local.bounds
    xx, yy = np.meshgrid(
        np.arange(bounds[0], bounds[2], 3), np.arange(bounds[1], bounds[3], 3)
    )
    probes = np.c_[xx.ravel(), yy.ravel()]
    probes = np.vstack(
        (
            shapely.get_coordinates(local),
            probes[shapely.intersects_xy(local, *probes.T)],
        )
    )
    if not np.all(height(probes) >= roof + CASING_DEPTH_M):
        return None
    products = []
    for axis, gauge, endpoints in axes:
        guide = axis.intersection(hall)
        if (
            not isinstance(guide, shapely.LineString)
            or guide.intersection(extent).length < 4.0
        ):
            return None
        if axis.project(shapely.Point(guide.coords[0])) > axis.project(
            shapely.Point(guide.coords[-1])
        ):
            guide = shapely.reverse(guide)
        bed_z = rail_top - RAIL_TOP_ABOVE_BED
        hardware, _ = build_rail_hardware(
            np.asarray(guide.coords), bed_z, recipe=RailRecipe(gauge_m=gauge / 1000)
        )
        if hardware is None:
            return None
        bed = guide.buffer(BALLAST_WIDTH / 2, cap_style="flat")
        bed = bed.intersection(local).difference(surface)
        portals, stops = [], []
        for n, end, next_index in ((endpoints[0], 0, 1), (endpoints[1], -1, -2)):
            terminal = shapely.Point(guide.coords[end])
            if terminal.distance(shapely.Point(axis.coords[end])) > 1e-6:
                portals.append(
                    axis.buffer(radius).intersection(terminal.buffer(4 * radius))
                )
            elif n in buffer_nodes and extent.covers(terminal):
                point = np.asarray(guide.coords[end])
                align = np.asarray(guide.coords[next_index]) - point
                align /= np.linalg.norm(align)
                stops.append((point, align))
        products.append(
            PlatformTrack(guide, hardware, bed, tuple(portals), tuple(stops))
        )
    return IndoorPlatform(
        surface,
        local,
        tuple(products),
        doorway,
        extent,
        route.approach.height,
        rail_top,
        roof,
        offset,
        route.approach.height + route.headroom,
    )


def draw_indoor_platform(meshes, platform):
    def flat(z):
        return lambda xy: np.full(len(xy), z)

    warning = platform.surface.intersection(
        shapely.union_all(
            [
                track.axis.buffer(platform.boarding_offset + 0.35)
                for track in platform.tracks
            ]
        )
    )
    slab(
        meshes,
        "paving",
        platform.surface,
        flat(platform.height),
        platform.height - platform.base,
        walk_surfaces=(("platform warning", warning),),
    )
    slab(
        meshes,
        "bridge deck",
        platform.hall,
        flat(platform.roof + CASING_DEPTH_M),
        CASING_DEPTH_M,
    )
    slab(meshes, "bridge deck", platform.hall, flat(platform.base), CASING_DEPTH_M)
    bed_z = platform.rail_head - RAIL_TOP_ABOVE_BED
    for track in platform.tracks:
        for footprint in polygons(track.bed):
            slab(meshes, "rail ballast", footprint, flat(bed_z), CASING_DEPTH_M)
        for name, mesh in (
            ("rail head", track.hardware.rails),
            ("rail sleeper", bake_rail_sleepers(track.hardware.sleeper_transforms)),
        ):
            bounds = platform.crop.bounds
            points, faces = crop_triangles(mesh.vertices, mesh.triangles, bounds)
            if len(faces):
                meshes.add(name, points, faces)
        for point, direction in track.stops:
            across = direction[::-1] * [-1, 1]
            beam = platform.rail_head + 0.64
            for sign in (-1, 1):
                end = point + sign * 0.68 * across
                start = end + 0.74 * direction
                rectangular_member(
                    meshes,
                    np.r_[start, bed_z],
                    np.r_[end, beam],
                    np.r_[across, 0],
                    0.16,
                    0.17,
                    "bridge metal",
                )
            rectangular_member(
                meshes,
                np.r_[point - 0.88 * across, beam],
                np.r_[point + 0.88 * across, beam],
                np.r_[direction, 0],
                0.19,
                0.23,
                "rail buffer",
            )
    boundary = platform.hall.boundary.difference(
        shapely.union_all([platform.doorway, platform.crop.boundary]),
        grid_size=1e-6,
    )
    portals = shapely.union_all([p for track in platform.tracks for p in track.portals])
    if not portals.is_empty:
        boundary = boundary.difference(portals, grid_size=1e-6)
    for edge in shapely.get_parts(boundary):
        if edge.geom_type != "LineString":
            continue
        xy = np.asarray(edge.coords)
        side = np.column_stack((xy, np.full(len(xy), platform.base)))
        panels = np.stack((side[:-1], side[1:]), axis=1)
        wall_panels(meshes, panels, panels + [0, 0, platform.roof - platform.base])
    if platform.roof > platform.door_head:
        bottom = np.c_[
            np.asarray(platform.doorway.coords), np.full(2, platform.door_head)
        ][None]
        wall_panels(meshes, bottom, bottom + [0, 0, platform.roof - platform.door_head])
