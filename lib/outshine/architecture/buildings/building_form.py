"""Fit and emit building envelopes with their solved openings and foundations."""

import itertools
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
import shapely

from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.passage_trim import draw_passage_trim
from outshine.architecture.transport.platform_surfaces import draw_elevated_platform
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH
from outshine.geometry.mesh_buffers import (
    add_polygon_cap,
    boundary_edges,
    vertical_faces,
)
from outshine.geometry.polygons import polygons

from .building_colours import facade_material, wall_material
from .building_envelope import BuildingVolume, exposed_cap, exposed_wall
from .building_foundations import SINK_M, BuildingFoundation
from .building_passages import vault_panels
from .entrances import STREET_STOREY_M, door_opening, has_street_storey
from .facade import BAY_PITCH_M, STANDARD, WindowProportions, draw_facade
from .interiors.entrance_lighting import passage_light_seats
from .rail_station import StationHall
from .street_facade import draw_low_front, draw_street_storey


@dataclass(frozen=True)
class BuildingForm:
    polygon: shapely.Polygon
    bottom: float
    top: float
    foundation: BuildingFoundation | None
    passages: tuple
    wall: str
    minimum_height: float
    corridor: shapely.Polygon
    piers: tuple
    soffit: float
    group: int | None
    station: StationHall | None = None
    windows: WindowProportions = STANDARD

    def volumes(self, top):
        foot = self.foundation.sole_m if self.foundation else self.bottom
        if self.station is not None:
            hall = self.station
            return [
                *(
                    []
                    if hall.at_grade
                    else [BuildingVolume(self.polygon, foot, hall.floor)]
                ),
                *(
                    BuildingVolume(
                        pier, foot if hall.at_grade else hall.floor, hall.ceiling
                    )
                    for pier in polygons(hall.solid_below(self.polygon))
                ),
                BuildingVolume(self.polygon, hall.upper_ceiling or hall.ceiling, top),
            ]
        if self.passages:
            return [
                *(BuildingVolume(pier, foot, self.soffit) for pier in self.piers),
                BuildingVolume(self.polygon, self.soffit, top),
            ]
        return [BuildingVolume(self.polygon, foot, top)]


def fit_hillside_storeys(form, ground):
    """Use exposed retained volume when a complete downhill bay clears grade."""
    pad = form.foundation
    if (
        ground is None
        or pad is None
        or pad.apron_m
        or form.minimum_height
        or form.passages
        or form.station is not None
        or form.bottom - pad.sole_m < STREET_STOREY_M
    ):
        return form
    corners = np.asarray(form.polygon.exterior.coords)
    level = form.bottom
    for a, b in itertools.pairwise(corners):
        count = int(np.linalg.norm(b - a) / BAY_PITCH_M)
        if not count:
            continue
        edge = shapely.LineString([a, b])
        if ground.minimum(edge) > level - STREET_STOREY_M:
            continue
        for start, end in itertools.pairwise(np.linspace(a, b, count + 1)):
            grade = ground.height_range(shapely.LineString([start, end]))
            if grade is None:
                continue
            floor = max(grade[1], pad.sole_m + SINK_M)
            levels = int((form.bottom - floor) / STREET_STOREY_M)
            level = min(level, form.bottom - levels * STREET_STOREY_M)
    return form if level == form.bottom else replace(form, bottom=level, soffit=level)


def building_form(
    polygon, floor, roof, source, foundation, passages, wall, group, *, windows=STANDARD
):
    base = (
        foundation.seat_m
        if foundation
        else float(source.height(np.asarray(polygon.representative_point().coords))[0])
    )
    corridor = shapely.union_all([item.corridor for item in passages])
    piers = tuple(polygons(polygon.difference(corridor))) if passages else ()
    soffit = max((item.crown_m for item in passages), default=base + floor)
    return BuildingForm(
        polygon,
        base + floor,
        base + roof,
        foundation,
        tuple(passages),
        wall,
        floor,
        corridor,
        piers,
        soffit,
        group,
        windows=windows,
    )


def draw_building(
    meshes,
    form,
    wall_top,
    grade,
    facade_view,
    neighbours,
    front=None,
    wall_ground=None,
    *,
    rail_enclosure: Literal["portal", "crossing"] | None = None,
    blocked_openings=None,
    entrance_light_seats=None,
):
    if wall_top == form.top:
        for roof in polygons(exposed_cap(form.polygon, form.top, neighbours)):
            add_polygon_cap(meshes, "roof", roof, lambda xy: form.top)
    if form.minimum_height > 0:
        for underside in polygons(
            exposed_cap(form.polygon, form.bottom, neighbours, underside=True)
        ):
            add_polygon_cap(
                meshes, form.wall, underside, lambda xy: form.bottom, underside=True
            )
    passages = form.passages
    if form.station is not None:
        station_envelope(meshes, form, facade_view, neighbours, front, wall_ground)
    elif passages:
        passage_ceilings(
            meshes,
            form.polygon,
            passages,
            form.corridor,
            form.soffit,
            grade,
            form.wall,
            entrance_light_seats=entrance_light_seats,
        )
        for pier in form.piers:
            building_walls(
                meshes,
                pier,
                form.bottom,
                form.soffit,
                facade_view,
                neighbours,
                form.foundation,
                bays=False,
                wall=form.wall,
            )
        building_walls(
            meshes,
            form.polygon,
            form.soffit,
            form.top,
            facade_view,
            neighbours,
            wall_ground=wall_ground,
            windows=form.windows,
            wall=form.wall,
        )
    else:
        wall = form.wall
        portal = rail_enclosure == "portal"
        if portal:
            base, _, colour = wall.partition(" #")
            if base == facade_material(None):
                wall = wall_material(
                    "tunnel concrete", f"#{colour}" if colour else None
                )
        building_walls(
            meshes,
            form.polygon,
            form.bottom,
            wall_top,
            facade_view,
            neighbours,
            form.foundation,
            grounded=form.minimum_height == 0,
            bays=rail_enclosure is None,
            windows=form.windows,
            wall=wall,
            foundation_material=wall if portal else "foundation",
            front=front,
            entrance_light_seats=entrance_light_seats,
            street=not portal
            and has_street_storey(form)
            and wall_top - form.bottom > STREET_STOREY_M,
            wall_ground=wall_ground,
            blocked_openings=blocked_openings,
        )


def station_envelope(meshes, form, view, neighbours, front, wall_ground):
    hall = form.station
    if not hall.at_grade:
        building_walls(
            meshes,
            form.polygon,
            form.bottom,
            hall.floor,
            view,
            neighbours,
            form.foundation,
            grounded=form.minimum_height == 0,
            wall=form.wall,
            front=front,
            windows=form.windows,
            street=has_street_storey(form)
            and hall.floor - form.bottom > STREET_STOREY_M,
            wall_ground=wall_ground,
        )
    for pier in polygons(hall.solid_below(form.polygon)):
        building_walls(
            meshes,
            pier,
            hall.floor,
            hall.ceiling,
            view,
            neighbours,
            form.foundation if hall.at_grade else None,
            bays=False,
            wall=form.wall,
        )
    building_walls(
        meshes,
        form.polygon,
        hall.ceiling,
        form.top,
        view,
        neighbours,
        bays=False,
        wall=form.wall,
    )
    lower_openings = form.polygon.intersection(hall.openings, grid_size=1e-6)
    if hall.concourse is not None:
        cuts = shapely.union_all([hall.concourse, hall.stairwells], grid_size=1e-6)
        lower_openings = lower_openings.difference(cuts, grid_size=1e-6)
        add_polygon_cap(
            meshes,
            "bridge deck",
            form.polygon,
            lambda xy: hall.upper_ceiling,
            underside=True,
        )
    for opening in polygons(lower_openings):
        if not hall.at_grade:
            add_polygon_cap(meshes, "bridge deck", opening, lambda xy: hall.floor)
        add_polygon_cap(
            meshes, "bridge deck", opening, lambda xy: hall.ceiling, underside=True
        )
    if hall.at_grade:
        return
    for bed in polygons(hall.ballast):
        slab(
            meshes,
            "rail ballast",
            bed,
            lambda xy: np.full(len(xy), hall.floor + BALLAST_DEPTH),
            BALLAST_DEPTH,
        )
    if hall.fitted_platforms:
        for platform in hall.fitted_platforms:
            draw_elevated_platform(meshes, platform, hall.floor)
    elif hall.platform is not None:
        for platform in polygons(hall.platform):
            slab(
                meshes,
                "paving",
                platform,
                lambda xy: np.full(len(xy), hall.platform_top),
                hall.platform_top - hall.floor,
            )


def passage_ceilings(
    meshes,
    polygon,
    passages,
    corridor,
    storey_top,
    grade,
    wall,
    *,
    entrance_light_seats=None,
):
    if sum(item.corridor.area for item in passages) - corridor.area > 1e-6:
        for cut in polygons(polygon.intersection(corridor)):
            add_polygon_cap(meshes, "wall", cut, lambda xy: storey_top, underside=True)
        return
    for item in passages:
        cut = polygon.intersection(item.corridor)
        panels = list(vault_panels(item, cut, item.crown_m))
        if panels:
            draw_passage_trim(meshes, polygon, item, grade)
            if entrance_light_seats is not None:
                entrance_light_seats.extend(passage_light_seats(item, cut))
        if not panels:
            for patch in polygons(cut):
                passage_ceiling(
                    meshes,
                    patch,
                    polygon.boundary,
                    storey_top,
                    lambda xy, z=item.crown_m: np.full(xy.shape[:-1], z),
                    wall,
                )
        for piece, normal, low, offset, slope in panels:

            def elevation(xy, low=low, normal=normal, offset=offset, slope=slope):
                return low + (xy @ normal - offset) * slope

            for panel in polygons(piece):
                passage_ceiling(
                    meshes, panel, polygon.boundary, storey_top, elevation, wall
                )


def passage_ceiling(meshes, panel, boundary, storey_top, elevation, wall):
    add_polygon_cap(meshes, "wall", panel, elevation, underside=True)
    for ring in [panel.exterior, *panel.interiors]:
        xy = np.asarray(ring.coords)
        top = np.column_stack((xy, np.full(len(xy), storey_top)))
        edges = boundary_edges(np.stack((top[:-1], top[1:]), axis=1), boundary)
        vertical_faces(meshes, wall, edges, elevation(edges[:, :, :2]))


def building_walls(
    meshes,
    polygon,
    bottom,
    top,
    view,
    neighbours,
    foundation=None,
    *,
    grounded=False,
    bays=True,
    wall,
    foundation_material="foundation",
    windows=STANDARD,
    front=None,
    street=False,
    wall_ground=None,
    blocked_openings=None,
    entrance_light_seats=None,
):
    polygon = shapely.orient_polygons(polygon)
    room_side = None
    if bays and front is not None and not front.low:
        room_side = front.side
    elif grounded and bays and top - bottom >= 2.75:
        exterior = np.asarray(polygon.exterior.coords)
        room_side = int(np.argmax(np.linalg.norm(np.diff(exterior, axis=0), axis=1)))
    for ring_index, ring in enumerate([polygon.exterior, *polygon.interiors]):
        corners = np.asarray(ring.coords)
        if foundation and not neighbours:
            support = np.column_stack((corners, np.full(len(corners), bottom)))
            edges = np.stack((support[:-1], support[1:]), axis=1)
            vertical_faces(meshes, foundation_material, edges, foundation.sole_m)
        for side, (a, b) in enumerate(itertools.pairwise(corners)):
            room_footprint = polygon if ring_index == 0 and side == room_side else None
            if foundation and neighbours:
                sole = foundation.sole_m
                draw_facade(
                    meshes,
                    a,
                    b,
                    sole,
                    bottom,
                    view,
                    grounded=False,
                    bays=False,
                    wall=foundation_material,
                    exposed=exposed_wall(a, b, sole, bottom, neighbours),
                )
            entry = (
                front
                if front is not None and ring_index == 0 and side == front.side
                else None
            )
            buried = (
                wall_ground.buried(a, b, bottom, top)
                if bays and wall_ground is not None
                else None
            )
            if buried is not None and entry is not None and entry.sill is not None:
                buried = buried.difference(
                    shapely.box(*door_opening(entry.station, entry.sill))
                )
            if blocked_openings is not None and ring_index == 0:
                reserved = blocked_openings(a, b)
                if reserved is not None:
                    buried = reserved if buried is None else buried.union(reserved)
            street_floor = street or room_footprint is not None
            if entry is not None and entry.low and not street_floor:
                draw_low_front(
                    meshes,
                    a,
                    b,
                    bottom,
                    top,
                    wall,
                    view,
                    entry,
                    buried,
                    footprint=polygon if grounded and bays else None,
                    exposed=exposed_wall(a, b, bottom, top, neighbours),
                    grounded=grounded,
                    bays=bays,
                    room_floor_min=bottom + STREET_STOREY_M,
                    windows=windows,
                    entrance_light_seats=entrance_light_seats,
                )
                continue
            floor_top = min(top, bottom + STREET_STOREY_M) if street_floor else bottom
            if street_floor:
                draw_street_storey(
                    meshes,
                    a,
                    b,
                    bottom,
                    floor_top,
                    wall,
                    view,
                    exposed_wall(a, b, bottom, floor_top, neighbours),
                    entry,
                    buried,
                    footprint=room_footprint,
                    entrance_light_seats=entrance_light_seats,
                )
            if floor_top >= top:
                continue
            draw_facade(
                meshes,
                a,
                b,
                floor_top,
                top,
                view,
                grounded=grounded and not street,
                windows=windows,
                bays=bays,
                wall=wall,
                exposed=exposed_wall(a, b, floor_top, top, neighbours),
                buried=buried,
                room_footprint=polygon
                if ring_index == 0 and grounded and bays
                else None,
                room_floor_min=bottom + STREET_STOREY_M
                if not street_floor
                else floor_top,
            )
