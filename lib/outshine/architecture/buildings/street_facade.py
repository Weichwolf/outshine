"""Draw the street storey, recessed entries and low elevations."""


import numpy as np
import shapely
from shapely.affinity import translate

from outshine.architecture.buildings.entrances import (
    APPROACH_WIDTH_M,
    ENTRY_SLAB_DEPTH_M,
    STREET_STOREY_M,
    door_opening,
    edge_frame,
    entrance_treads,
)
from outshine.architecture.buildings.facade import (
    bay_detail,
    bay_layout,
    bay_piers,
    draw_facade,
    opening_area,
    pier_spans,
)
from outshine.architecture.buildings.facade_geometry import (
    clipped_wall,
    face_grid,
    members,
    placed,
)
from outshine.architecture.buildings.facade_layout import (
    BAY_PITCH_M,
    HALL_PITCH_M,
    MIN_WINDOW_WALL_M,
    RELIEF_PIXELS,
    SILL_MARGIN_M,
    STANDARD,
    clerestory_bounds,
)
from outshine.architecture.transport.bridges import slab
from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.materials.glazing import WINDOW_GLAZING

from .building_use import STOREFRONT_USES
from .display_awnings import draw_display_awnings
from .entrance_canopies import CANOPY_WIDTH_M
from .entry_stations import draw_entry_station
from .facade_coverage import FacadeRepeat
from .facade_layout import WINDOW_RECESS_M
from .facade_openings import draw_window_sill, opening_parts
from .interiors.window_views import draw_window_rooms
from .stoop_guard import StoopGuardSite, draw_stoop_guard
from .storefront import DISPLAY_SILL_M, draw_storefront
from .sunshades import draw_sunshades


def entrance_steps(front, bottom):
    """Keep tread support intact and expose only the visible riser above the next tread."""
    half = APPROACH_WIDTH_M / 2
    left, right = front.station - half, front.station + half
    rise = bottom - front.ground
    base = -rise - ENTRY_SLAB_DEPTH_M
    treads = tuple(entrance_treads(rise, front.risers))
    for i, (begin, end, drop) in enumerate(treads):
        top = -drop
        foot = -treads[i + 1][2] if i + 1 < len(treads) else base
        lip = top - min(0.045, (top - foot) / 2)

        footprint = [(left, begin), (right, begin), (right, end), (left, end)]
        rings = [[(x, y, z) for x, z in footprint] for y in (top, lip, base)]
        tread, rim, skirt = rings
        riser = [(left, foot, end), (right, foot, end)]
        core = np.array(
            [
                [tread[0], tread[3], tread[2], tread[1]],
                [rim[0], skirt[0], skirt[3], rim[3]],
                [rim[1], rim[2], skirt[2], skirt[1]],
                [rim[3], *riser, rim[2]],
            ]
        )
        nosing = np.array(
            [
                [tread[0], rim[0], rim[3], tread[3]],
                [tread[1], tread[2], rim[2], rim[1]],
                [tread[3], rim[3], rim[2], tread[2]],
            ]
        )
        yield core, nosing


def _stair_finishes(front, bottom):
    steps = list(entrance_steps(front, bottom))
    if not steps:
        return
    core, stone = map(np.stack, zip(*steps, strict=True))
    if front.public_entry:
        # Split the walking surface so the inlay sits flush without overlapping it.
        treads = core[:, 0]
        edges = treads.copy()
        treads[:, 1:3, 2] -= 0.055
        edges[:, [0, 3]] = treads[:, [1, 2]]
        yield "balustrade limestone", edges
    yield "foundation", core.reshape(-1, 4, 3)
    yield "portal stone", stone.reshape(-1, 4, 3)


def _draw_entrance_floor(meshes, front, a, axis, normal, bottom, lights, stoops):
    if front.sill is None:
        for name, panels in _stair_finishes(front, bottom):
            placed(
                meshes,
                name,
                panels.reshape(-1, 3),
                face_grid(len(panels)),
                a,
                axis,
                normal,
                bottom,
            )
        if stoops is None:
            draw_stoop_guard(meshes, front, a, axis, normal, bottom, lights)
        elif front.risers is None or front.risers >= (2 if front.public_entry else 3):
            stoops.append(StoopGuardSite(front, a, axis, normal, bottom))
    else:
        for section in front.floor:
            if front.upper:
                slab(
                    meshes,
                    "foundation",
                    section.footprint,
                    section.elevation,
                    ENTRY_SLAB_DEPTH_M,
                    pedestrian=section.footprint,
                )
            else:
                add_polygon_cap(
                    meshes, "foundation", section.footprint, section.elevation
                )


def _daylit_entry(front, threshold, detail):
    return detail and front.public_entry and abs(threshold) <= CONTACT_TOLERANCE_M


def draw_low_front(
    meshes,
    a,
    b,
    bottom,
    top,
    wall,
    view,
    front,
    buried=None,
    *,
    plinth=0,
    facade_site=None,
    footprint=None,
    exposed=None,
    grounded=True,
    bays=True,
    room_floor_min=-np.inf,
    lower_footprint=None,
    windows=STANDARD,
    lights=None,
    stoops=None,
):
    width, axis, normal = edge_frame(a, b)
    height = top - bottom
    distance = np.linalg.norm(a + axis * front.station - np.asarray(view.eye))
    detail = view.focal * WINDOW_RECESS_M >= RELIEF_PIXELS * max(1.0, distance)
    threshold = 0.0 if front.sill is None else front.sill - bottom
    door = door_opening(front.station, threshold)
    face = (
        shapely.box(0, 0, width, height)
        if exposed is None
        else translate(exposed, yoff=-bottom)
    )
    aperture = shapely.box(*door)
    entry_visible = opening_area(face, buried, bottom).covers(aperture)
    draw_facade(
        meshes,
        a,
        b,
        bottom,
        top,
        view,
        grounded=grounded,
        bays=bays,
        wall=wall,
        exposed=exposed,
        buried=buried,
        room_footprint=footprint,
        room_floor_min=room_floor_min,
        lower_footprint=lower_footprint,
        windows=windows,
        lights=lights,
        plinth=plinth,
        facade_site=facade_site,
        wall_opening=aperture if entry_visible else None,
    )
    if entry_visible:
        rooms = (
            draw_window_rooms(
                meshes,
                (door,),
                a,
                axis,
                normal,
                bottom,
                height,
                footprint,
                doorway=door,
                lights=lights,
            )
            if _daylit_entry(front, threshold, detail)
            else ()
        )
        for name, vertices, faces in opening_parts(
            door,
            "entrance door",
            detail,
            continuous_floor=front.sill is not None,
            glazed_entry=door in rooms,
        ):
            placed(meshes, name, vertices, faces, a, axis, normal, bottom)
        _draw_entrance_floor(meshes, front, a, axis, normal, bottom, lights, stoops)


def _display_bay(entry, windows, u):
    return (
        entry is not None
        and entry.public_use in STOREFRONT_USES
        and not windows.clerestory
        and abs(u - entry.station) <= 2 * BAY_PITCH_M
    )


def street_openings(width, height, detail, entry, bottom, windows=STANDARD):
    pitch = width / len(detail)
    stations = (np.arange(len(detail)) + 0.5) * pitch
    half_window = pitch * windows.width / 2
    sill = min(0.91, height * (1 - windows.height) / 2 + 0.15)
    head = height - 0.72
    if windows.clerestory:
        sill, head = clerestory_bounds(height)
    if entry is not None:
        threshold = 0.0 if entry.sill is None else entry.sill - bottom
        door = door_opening(entry.station, threshold)
        near = np.argmin(abs(stations - entry.station))
        yield door, "entrance door", detail[near] == 2
    for u, lod in zip(stations, detail, strict=True):
        if not lod:
            continue
        display = _display_bay(entry, windows, u)
        half = pitch / 2 - 0.31 if display else half_window
        if entry is not None:
            # Preserve the bay axis alongside an off-centre entrance.
            half = min(
                half, abs(u - entry.station) - CANOPY_WIDTH_M / 2 - SILL_MARGIN_M
            )
        if half >= 0.35:
            yield (
                (u - half, DISPLAY_SILL_M if display else sill, u + half, head),
                "glass",
                lod == 2,
            )


def draw_street_storey(
    meshes,
    a,
    b,
    bottom,
    top,
    wall,
    view,
    exposed,
    entry,
    buried=None,
    *,
    windows=STANDARD,
    reserved=None,
    hall=None,
    plinth=0,
    facade_site=None,
    wall_ground=None,
    footprint=None,
    clearance=None,
    lights=None,
    stoops=None,
):
    if np.linalg.norm(b - a) < 0.01:
        return
    width, axis, normal = edge_frame(a, b)
    height = top - bottom
    face = (
        shapely.box(0, 0, width, height)
        if exposed is None
        else translate(exposed, yoff=-bottom)
    )
    if face.is_empty:
        return
    clear = opening_area(face, buried, bottom)
    pitch = HALL_PITCH_M if windows.clerestory else BAY_PITCH_M
    columns = max(1, round(width / pitch))
    detail, _ = bay_detail(
        view,
        np.asarray(view.eye) - a,
        axis,
        normal,
        width / columns,
        columns,
        bottom,
        top,
        windows,
    )
    if width <= MIN_WINDOW_WALL_M:
        detail.fill(0)
    if entry is not None:
        sill = 0.0 if entry.sill is None else entry.sill - bottom
        if not clear.covers(shapely.box(*door_opening(entry.station, sill))):
            entry = None
    openings = []
    display_windows = {}
    door_head = None
    ordinary_height = height if windows.clerestory else min(height, STREET_STOREY_M)
    for opening, material, relief in street_openings(
        width, ordinary_height, detail, entry, bottom, windows
    ):
        if not clear.covers(shapely.box(*opening)):
            continue
        x0, sill, x1, head = opening
        if material == "entrance door":
            door_head = head
        elif material == "glass" and _display_bay(entry, windows, (x0 + x1) / 2):
            raised = (x0, sill, x1, head + (height - ordinary_height))
            if height > ordinary_height and clear.covers(shapely.box(*raised)):
                opening = raised
            display_windows[opening] = entry.public_use
        openings.append((opening, material, relief))
    doorway = next(
        (
            opening
            for opening, material, relief in openings
            if material == "entrance door" and _daylit_entry(entry, opening[1], relief)
        ),
        None,
    )
    daylit = (
        opening
        for opening, material, relief in openings
        if relief and (material == "glass" or opening == doorway)
    )
    if hall is not None:
        glazed = hall.glaze(
            meshes,
            daylit,
            a,
            axis,
            normal,
            bottom,
            height,
            doorway,
            lights,
        )
    else:
        glazed = draw_window_rooms(
            meshes,
            daylit,
            a,
            axis,
            normal,
            bottom,
            height,
            footprint,
            doorway=doorway,
            clearance=clearance,
            family=windows,
            display_windows=display_windows,
            lights=lights,
        )
    for opening, material, relief in openings:
        if material == "glass" and opening in glazed:
            material = WINDOW_GLAZING
        is_entry = material == "entrance door"
        for name, vertices, faces in opening_parts(
            opening,
            material,
            relief,
            continuous_floor=is_entry and entry.sill is not None,
            glazed_entry=is_entry and opening in glazed,
            transom=door_head if opening in display_windows else None,
        ):
            placed(meshes, name, vertices, faces, a, axis, normal, bottom)
        if is_entry:
            if (
                relief
                and windows.curtains
                and not entry.public_entry
                and facade_site is not None
            ):
                draw_entry_station(
                    meshes, opening, clear, a, axis, normal, bottom, facade_site
                )
            _draw_entrance_floor(meshes, entry, a, axis, normal, bottom, lights, stoops)
        elif relief:
            draw_window_sill(meshes, opening, clear, a, axis, normal, bottom)
    portal_clear = clear
    base = wall.replace("wall", "street base", 1)
    holes = [shapely.box(*opening) for opening, _, _ in openings]
    placed(meshes, base, *clipped_wall(face, holes), a, axis, normal, bottom)
    if windows.workplace and (detail == 2).any():
        draw_sunshades(
            meshes,
            facade_site,
            (
                opening
                for opening, material, relief in openings
                if material == "glass" and relief
            ),
            a,
            axis,
            normal,
            bottom,
            clear,
            upper=False,
        )
    if (windows.workplace or windows.pier_spacing) and (detail == 2).any():
        repeat = FacadeRepeat(width, height, columns, 1, windows.width, windows.height)
        layout = bay_layout(repeat, windows)
        if layout is not None:
            bearing = opening_area(face, reserved, bottom)
            if entry is not None:
                half = CANOPY_WIDTH_M / 2
                holes.append(
                    shapely.box(entry.station - half, 0, entry.station + half, height)
                )
            bearing = bearing.difference(shapely.union_all(holes))
            piers = pier_spans(layout, height, detail, bearing)
            if piers and entry is not None and entry.public_use in STOREFRONT_USES:
                portal_clear = clear.difference(
                    shapely.union_all(
                        [shapely.box(left, 0, right, height) for left, right in piers]
                    )
                )
            for material, part in bay_piers(piers, height, plinth):
                placed(meshes, material, *part, a, axis, normal, bottom)
    if not windows.workplace:
        draw_display_awnings(
            meshes,
            facade_site,
            wall_ground,
            {
                opening: display_windows[opening]
                for opening, _, detail in openings
                if detail and opening in display_windows
            },
            portal_clear,
            a,
            axis,
            normal,
            bottom,
        )
    draw_storefront(
        meshes,
        entry,
        openings,
        portal_clear,
        a,
        axis,
        normal,
        bottom,
        seed=facade_site.seed if facade_site is not None else 0,
    )
    if windows.clerestory and (detail == 2).any():
        # Pilasters may embed in terrain but must leave service portals clear.
        bearing = opening_area(face, reserved, bottom)
        piers = []
        for i in np.flatnonzero((detail[:-1] == 2) | (detail[1:] == 2)) + 1:
            u = width * i / columns
            if entry is not None and abs(u - entry.station) < CANOPY_WIDTH_M / 2 + 0.18:
                continue
            if bearing.covers(shapely.box(u - 0.18, 0, u + 0.18, height - 0.20)):
                piers.append([u - 0.18, u + 0.18])
        if piers:
            ribs = members(piers, [[0, height - 0.20]], 0, 0.18)
            placed(meshes, "street trim", *ribs, a, axis, normal, bottom)
    if (detail == 2).any():
        belt = shapely.LineString([(0, height - 0.20), (width, height - 0.20)])
        spans = [
            [part.bounds[0], part.bounds[2]]
            for part in shapely.get_parts(clear.intersection(belt))
            if part.length > 0.01
        ]
        if spans:
            trim = members(spans, [[height - 0.20, height - 0.06]], 0.001, 0.085)
            placed(meshes, "street trim", *trim, a, axis, normal, bottom)
