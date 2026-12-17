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
from outshine.architecture.transport.winding_drives import WindingDrive
from outshine.geometry.mesh_buffers import (
    add_polygon_cap,
    boundary_edges,
    vertical_faces,
)
from outshine.geometry.polygons import polygons

from .building_colours import building_seed, facade_material, wall_material
from .building_envelope import FACE_EPSILON_M, BuildingVolume, exposed_cap, exposed_wall
from .building_foundations import BuildingFoundation
from .building_passages import VAULT_SLAB_M, vault_panels
from .building_use import STOREFRONT_USES
from .entrances import (
    STREET_STOREY_M,
    door_opening,
    has_street_storey,
    pier_side,
    street_room_side,
)
from .facade import draw_facade
from .facade_layout import MIN_UPPER_STOREY_M, RIBBON, STANDARD, WindowProportions
from .garage import Garage, draw_deck
from .hillside import BASEMENT_BAND_M, BASEMENT_WINDOWS, draw_retained_wall
from .interiors.corner_rooms import CornerRooms
from .interiors.entrance_lighting import passage_light_seats
from .interiors.hall import HallInterior
from .interiors.warehouse import stores_goods
from .interiors.window_views import (
    MAX_ROOM_DEPTH_M,
    ROOM_DEPTHS_M,
    ROOM_JAMB_M,
    room_clearance,
    room_strips,
)
from .loading_gate import GATE_DEPTH_M
from .plinth_stone import draw_plinth
from .rail_station import CONTACT_TOLERANCE, StationHall
from .roof_edges import draw_flat_roof, draw_roof_edge, draw_roof_terrace
from .roof_plant import draw_plant_room
from .setback import setback_storey
from .street_facade import draw_low_front, draw_street_storey
from .terrace import draw_terrace_fronts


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
    drive: WindingDrive | None = None
    garage: Garage | None = None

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
        if self.garage:
            garage = self.garage
            volumes = [
                BuildingVolume(
                    pier,
                    foot,
                    garage.level if garage.ceiling is None else garage.ceiling,
                )
                for pier in garage.piers
            ]
            volumes.append(
                BuildingVolume(
                    garage.slab.deck, garage.level - VAULT_SLAB_M, garage.level
                )
            )
            if garage.ceiling is not None:
                volumes.append(BuildingVolume(self.polygon, garage.ceiling, top))
            return volumes
        if self.passages:
            return [
                *(BuildingVolume(pier, foot, self.soffit) for pier in self.piers),
                BuildingVolume(self.polygon, self.soffit, top),
            ]
        return [BuildingVolume(self.polygon, foot, top)]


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
    facade_site=None,
    rail_enclosure: Literal["portal", "crossing"] | None = None,
    blocked_openings=None,
    service_bays=None,
    stair_access=None,
    lights=None,
    stoops=None,
    tags=None,
    source=None,
):
    garage = form.garage
    if garage:
        draw_deck(meshes, form, garage, lights)
        for pier in garage.piers:
            building_walls(
                meshes,
                pier,
                form.bottom,
                garage.level - VAULT_SLAB_M,
                facade_view,
                neighbours,
                form.foundation,
                bays=False,
                wall=form.wall,
            )
            if garage.ceiling is not None:
                building_walls(
                    meshes,
                    pier,
                    garage.level,
                    garage.ceiling,
                    facade_view,
                    neighbours,
                    bays=False,
                    wall=form.wall,
                )
        if garage.ceiling is None:
            return
        form = replace(
            form, passages=(), minimum_height=0, bottom=garage.ceiling, foundation=None
        )
    if (
        wall_top == form.top
        and tags is not None
        and form.station is None
        and rail_enclosure is None
        and (setback := setback_storey(form, tags, neighbours)) is not None
    ):
        upper, wall_top = setback.plan, setback.base
        walk = draw_roof_terrace(
            meshes, form.polygon, setback, form.wall, facade_site, facade_view
        )
        deck = draw_flat_roof(
            meshes,
            upper,
            form.top,
            tags,
            view=facade_view,
            workplace=setback.mechanical,
            source=source,
        )
        if setback.mechanical:
            draw_plant_room(meshes, upper, wall_top, form.top, facade_view, form.wall)
        else:
            draw_terrace_fronts(meshes, setback, walk, form, facade_view, deck=deck)
        draw_roof_edge(
            meshes, replace(form, polygon=upper, windows=RIBBON), facade_view, ()
        )
        draw_roof_edge(meshes, replace(form, top=wall_top), facade_view, ())
    hall_room = None
    if wall_top == form.top:
        deck = form.top
        hall = form.windows.clerestory and form.top - form.bottom >= 4
        detailed_roof = (
            tags is not None
            and form.station is None
            and rail_enclosure is None
            and not form.minimum_height
            and (
                hall
                or (
                    form.top - form.bottom >= 5.5
                    and not any(
                        abs(v.top - form.top) <= FACE_EPSILON_M for v, _ in neighbours
                    )
                )
            )
        )
        if (
            detailed_roof
            and hall
            and not form.passages
            and (blocked_openings is None or service_bays is not None)
            and form.polygon.dwithin(
                shapely.Point(facade_view.eye), facade_view.focal * 0.35
            )
        ):
            hall_room = HallInterior(
                shapely.orient_polygons(form.polygon),
                front,
                service_bays,
                stair_access=stair_access,
                storage=(
                    building_seed(tags, form.polygon.centroid.coords[0], source) or 0,
                    facade_view,
                )
                if stores_goods(tags)
                else None,
                roof_obstacles=shapely.union_all([v.footprint for v, _ in neighbours])
                if neighbours
                else None,
            )
        for roof in polygons(exposed_cap(form.polygon, form.top, neighbours)):
            if detailed_roof:
                deck = min(
                    deck,
                    draw_flat_roof(
                        meshes,
                        roof,
                        form.top,
                        tags,
                        view=facade_view,
                        hall=hall_room,
                        source=source,
                        workplace=form.windows.workplace,
                    ),
                )
            else:
                add_polygon_cap(meshes, "roof", roof, lambda xy: form.top)
        if (
            form.station is None
            and rail_enclosure is None
            and wall_top - form.bottom >= 2.75
        ):
            draw_roof_edge(meshes, form, facade_view, neighbours)
        if deck < form.top and not form.passages:
            building_walls(
                meshes,
                form.polygon,
                deck,
                form.top,
                facade_view,
                neighbours,
                bays=False,
                wall=form.wall,
            )
            wall_top = deck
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
            lights=lights,
        )
        for pier in form.piers:
            entrance = None
            if front is not None:
                ring = shapely.orient_polygons(form.polygon).exterior
                side = pier_side(pier, *ring.coords[front.side : front.side + 2])
                if side is not None:
                    entrance = replace(front, side=side)
            building_walls(
                meshes,
                pier,
                form.bottom,
                form.soffit,
                facade_view,
                neighbours,
                form.foundation,
                bays=False,
                front=entrance,
                lights=lights,
                stoops=stoops,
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
        return building_walls(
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
            lights=lights,
            stoops=stoops,
            facade_site=facade_site if rail_enclosure is None else None,
            street=not portal
            and has_street_storey(form)
            and wall_top - form.bottom > STREET_STOREY_M,
            wall_ground=wall_ground,
            blocked_openings=blocked_openings,
            service_bays=service_bays,
            interior=hall_room,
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
    frontage = form.polygon.exterior.buffer(CONTACT_TOLERANCE).difference(
        hall.openings.buffer(min(ROOM_DEPTHS_M))
    )
    shapely.prepare(frontage)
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
            frontage=frontage,
            windows=form.windows,
            wall_ground=wall_ground,
            wall=form.wall,
        )
    building_walls(
        meshes,
        form.polygon,
        hall.ceiling,
        form.top,
        view,
        neighbours,
        bays=hall.concourse is None and form.top - hall.ceiling >= STREET_STOREY_M,
        windows=form.windows,
        wall_ground=wall_ground,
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
    lights=None,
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
            if lights is not None:
                lights.extend(passage_light_seats(item, cut))
        if not panels:
            if lights is not None and (
                item.at_ground or item.properties.get("class") == "service"
            ):
                lights.extend(passage_light_seats(item, cut))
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


def _street_room_plans(polygon, room_side, front):
    """Keep other street-level rooms clear of the primary bays and lobby."""
    if room_side is None:
        return polygon, None
    exterior = np.asarray(polygon.exterior.coords)
    principal = polygon
    if front is not None and (front.side != room_side or not front.public_entry):
        a, b = exterior[front.side : front.side + 2]
        axis = (b - a) / np.linalg.norm(b - a)
        opening = door_opening(front.station, 0)
        jambs = a + np.outer([opening[0] - ROOM_JAMB_M, opening[2] + ROOM_JAMB_M], axis)
        corridor = np.vstack(
            (jambs, jambs[::-1] + axis[::-1] * [-1, 1] * MAX_ROOM_DEPTH_M)
        )
        principal = polygon.difference(shapely.Polygon(corridor))
    return principal, principal.difference(
        room_strips(exterior[None, room_side : room_side + 2])
    )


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
    frontage=None,
    wall,
    foundation_material="foundation",
    windows=STANDARD,
    front=None,
    street=False,
    facade_site=None,
    wall_ground=None,
    blocked_openings=None,
    service_bays=None,
    lights=None,
    stoops=None,
    interior=None,
):
    polygon = shapely.orient_polygons(polygon)
    room_side = (
        street_room_side(polygon, front, top - bottom, grounded) if bays else None
    )
    # Align the upper floor across all walls when it fits above the primary entry.
    if (
        grounded
        and room_side is not None
        and top - bottom >= STREET_STOREY_M + MIN_UPPER_STOREY_M
    ):
        street = True
    hall = grounded and bays and windows.clerestory and top - bottom >= STREET_STOREY_M
    if (
        hall
        and interior is None
        and (blocked_openings is None or service_bays is not None)
    ):
        interior = HallInterior(polygon, front, service_bays)
    principal, lower = (
        _street_room_plans(polygon, room_side, front)
        if grounded and interior is None
        else (polygon, None)
    )
    if service_bays is not None and interior is None:
        reservation = service_bays.buffer(GATE_DEPTH_M, join_style="mitre")
        principal = principal.difference(reservation)
        if lower is not None:
            lower = lower.difference(reservation)
    excavations = []
    for ring_index, ring in enumerate([polygon.exterior, *polygon.interiors]):
        corners = np.asarray(ring.coords)
        shared = (
            CornerRooms(polygon)
            if street and grounded and bays and not ring_index
            else None
        )
        basement = (
            foundation
            and not foundation.apron_m
            and grounded
            and bays
            and not ring_index
            and blocked_openings is None
            and wall_ground is not None
            and bottom - foundation.sole_m >= BASEMENT_BAND_M
        )
        if foundation and not neighbours and not basement:
            support = np.column_stack((corners, np.full(len(corners), bottom)))
            edges = np.stack((support[:-1], support[1:]), axis=1)
            vertical_faces(meshes, foundation_material, edges, foundation.sole_m)
        for side, (a, b) in enumerate(itertools.pairwise(corners)):
            room_footprint = (
                principal if ring_index == 0 and side == room_side else None
            )
            entry = (
                front
                if front is not None and ring_index == 0 and side == front.side
                else None
            )
            basement_windows = ()
            if foundation and (neighbours or basement):
                basement_windows = draw_retained_wall(
                    meshes,
                    a,
                    b,
                    foundation.sole_m,
                    bottom,
                    view,
                    neighbours,
                    foundation_material,
                    wall_ground if basement else None,
                    entry=entry,
                    footprint=polygon if interior is None else None,
                    excavations=excavations,
                )
            street_wing = (
                frontage is not None
                and not ring_index
                and frontage.covers(shapely.LineString((a, b)))
            )
            buried = (
                wall_ground.buried(a, b, bottom, top)
                if (bays or street_wing) and wall_ground is not None
                else None
            )
            if buried is not None and entry is not None and entry.sill is not None:
                buried = buried.difference(
                    shapely.box(*door_opening(entry.station, entry.sill))
                )
            reserved = None
            if blocked_openings is not None and ring_index == 0:
                reserved = blocked_openings(a, b)
                if reserved is not None:
                    buried = reserved if buried is None else buried.union(reserved)
            plinth = 0
            if (
                windows.workplace
                and grounded
                and foundation
                and (not basement or BASEMENT_WINDOWS.width <= windows.width)
                and blocked_openings is None
                and exposed_wall(a, b, foundation.sole_m, bottom, neighbours) is None
            ):
                plinth = bottom - foundation.sole_m
            site = (
                facade_site
                if not ring_index
                and (
                    street
                    or windows.workplace
                    or (entry and (entry.public_entry or entry.low))
                )
                else None
            )
            if site is not None and entry is not None:
                site = replace(site, entrance=entry.station)
            if (
                site is not None
                and windows.curtains
                and foundation
                and grounded
                and bays
                and (not site.frontage_only or entry is not None)
                and blocked_openings is None
                and service_bays is None
                and exposed_wall(a, b, foundation.sole_m, top, neighbours) is None
            ):
                draw_plinth(
                    meshes,
                    a,
                    b,
                    bottom,
                    foundation.sole_m,
                    view,
                    site,
                    basement_windows,
                    entry,
                )
            street_site = site
            if site is not None and site.frontage_only:
                site = None
            street_floor = hall or street or room_footprint is not None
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
                    plinth=plinth,
                    facade_site=site,
                    footprint=polygon if grounded and bays else None,
                    exposed=exposed_wall(a, b, bottom, top, neighbours),
                    grounded=grounded,
                    bays=bays,
                    room_floor_min=bottom + STREET_STOREY_M,
                    lower_footprint=lower,
                    windows=windows,
                    lights=lights,
                    stoops=stoops,
                )
                continue
            floor_top = bottom
            if street_floor:
                tall_storefront = (
                    entry is not None
                    and entry.public_use in STOREFRONT_USES
                    and top - bottom < STREET_STOREY_M + MIN_UPPER_STOREY_M
                )
                floor_top = (
                    top
                    if hall or tall_storefront
                    else min(top, bottom + STREET_STOREY_M)
                )
                extra = (
                    room_footprint is None
                    and not ring_index
                    and lower is not None
                    and (np.asarray(view.eye) - a) @ ((b - a)[::-1] * [1, -1]) > 0
                )
                draw_street_storey(
                    meshes,
                    a,
                    b,
                    bottom,
                    floor_top,
                    wall,
                    view,
                    exposed_wall(a, b, bottom, floor_top, neighbours),
                    None if entry and entry.upper else entry,
                    buried,
                    windows=windows,
                    reserved=reserved,
                    plinth=plinth,
                    facade_site=street_site,
                    wall_ground=wall_ground,
                    hall=interior,
                    footprint=lower if extra else room_footprint,
                    clearance=room_clearance(polygon, a, b) if extra else None,
                    lights=lights,
                    stoops=stoops,
                )
            if floor_top >= top:
                continue
            if entry is not None and entry.upper:
                draw_low_front(
                    meshes,
                    a,
                    b,
                    floor_top,
                    top,
                    wall,
                    view,
                    entry,
                    buried,
                    exposed=exposed_wall(a, b, floor_top, top, neighbours),
                    grounded=False,
                    windows=windows,
                    lights=lights,
                    stoops=stoops,
                    facade_site=site,
                )
                continue
            draw_facade(
                meshes,
                a,
                b,
                floor_top,
                top,
                view,
                facade_site=site,
                corners=shared,
                side=side,
                grounded=grounded and not street,
                plinth=plinth if floor_top == bottom else 0,
                windows=windows,
                bays=bays or street_wing,
                wall=wall,
                exposed=exposed_wall(a, b, floor_top, top, neighbours),
                buried=buried,
                room_footprint=polygon
                if street_wing or (ring_index == 0 and grounded and bays)
                else None,
                room_frontage=frontage,
                lights=lights,
                room_floor_min=bottom if street_wing else bottom + STREET_STOREY_M,
                lower_footprint=lower,
            )
        if shared is not None:
            shared.draw(meshes)
    if interior is not None:
        if interior.rooflights is not None:
            interior.shell(meshes, bottom, top)
        return interior.floor_plan
    if excavations:
        return shapely.union_all(excavations)
