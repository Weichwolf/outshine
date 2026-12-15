"""Draw the street storey, recessed entries and low elevations."""

import numpy as np
import shapely
from shapely.affinity import translate

from outshine.architecture.buildings.entrances import (
    APPROACH_WIDTH_M,
    ENTRY_SLAB_DEPTH_M,
    TREAD_DEPTH_M,
    door_opening,
    edge_frame,
    entrance_treads,
)
from outshine.architecture.buildings.facade import (
    BAY_PITCH_M,
    HALL_PITCH_M,
    MIN_WINDOW_WALL_M,
    RELIEF_M,
    RELIEF_PIXELS,
    SILL_MARGIN_M,
    STANDARD,
    bay_detail,
    clerestory_bounds,
    clipped_wall,
    draw_facade,
    face_grid,
    members,
    opening_area,
    pane_dividers,
    placed,
    rectangles,
)
from outshine.geometry.mesh_buffers import add_polygon_cap
from outshine.geometry.mesh_members import rectangular_member
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.materials.palette import WINDOW_GLAZING

from .entrance_canopies import CANOPY_WIDTH_M
from .interiors.dining import DINING_USES
from .interiors.window_views import WINDOW_RECESS_M, draw_window_rooms
from .stoop_lighting import draw_stoop_luminaire

STOOP_HANDRAIL_HEIGHT_M = 0.92
STOOP_HANDRAIL_INSET_M = 0.12


def opening_parts(
    opening,
    material,
    detail,
    *,
    continuous_floor=False,
    glazed_entry=False,
    recess=WINDOW_RECESS_M,
):
    x0, z0, x1, z1 = opening
    depth = recess if detail else 0.0
    profile = rectangles([[x0, x1]], [[z0, z1]])[0]
    panel = np.column_stack((profile, np.full(4, -depth)))
    if glazed_entry:
        glass = (x0 + 0.105, z0 + 0.24, x1 - 0.24, z1 - 0.095)
        leaf, faces = clipped_wall(shapely.box(*opening), [shapely.box(*glass)])
        leaf[:, 2] = -depth
        yield material, leaf, faces
        x0_glass, z0_glass, x1_glass, z1_glass = glass
        pane = rectangles([[x0_glass, x1_glass]], [[z0_glass, z1_glass]])[0]
        yield WINDOW_GLAZING, np.column_stack((pane, np.full(4, -depth))), face_grid(1)
    else:
        yield material, panel, face_grid(1)
    if detail:
        reveal = np.vstack((panel, np.column_stack((profile, np.zeros(4)))))
        sides = np.array([[0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])
        if continuous_floor:
            sides = sides[1:]
        yield "window sill", reveal, sides[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        vertical = [[x0, x0 + 0.055], [x1 - 0.055, x1]]
        if material in ("glass", WINDOW_GLAZING) and x1 - x0 >= 1.25:
            centres = x0 + pane_dividers(x1 - x0)
            vertical.extend(centres[:, None] + [-0.023, 0.023])
        yield "frame", *members(vertical, [[z0, z1]], -depth, -0.045)
        yield "frame", *members([[x0, x1]], [[z1 - 0.055, z1]], -depth, -0.045)
        if material == "entrance door":
            yield from _entry_leaf(opening, depth, glazed_entry)


def _entry_leaf(opening, depth, glazed):
    """Mount the infill and hardware on the recessed door backing."""
    x0, z0, x1, z1 = opening
    left, right = x0 + 0.075, x1 - 0.075
    yield (
        "stainless steel",
        *members([[left, right]], [[z0 + 0.035, z0 + 0.205]], -depth, -depth + 0.006),
    )
    latch = x1 - 0.19
    height = z0 + 1.03
    if not glazed:
        # Leave a full-height lock stile beside the timber facing.
        edges = np.linspace(left, latch - 0.06, 9)
        slats = np.column_stack((edges[:-1], edges[1:] - 0.008))
        yield (
            "timber louvre",
            *members(slats, [[z0 + 0.23, z1 - 0.08]], -depth, -depth + 0.022),
        )
    yield (
        "stainless steel",
        *members(
            [[latch - 0.025, latch + 0.025]],
            [[height - 0.12, height + 0.04]],
            -depth,
            -depth + 0.008,
        ),
    )
    yield (
        "stainless steel",
        *members(
            [[latch - 0.012, latch + 0.012]],
            [[height - 0.014, height + 0.014]],
            -depth + 0.008,
            -depth + 0.082,
        ),
    )
    yield (
        "stainless steel",
        *members(
            [[latch - 0.13, latch + 0.012]],
            [[height - 0.012, height + 0.012]],
            -depth + 0.082,
            -depth + 0.104,
        ),
    )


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


def _draw_stoop_handrails(meshes, front, a, axis, normal, bottom, entrance_light_seats):
    treads = tuple(entrance_treads(bottom - front.ground, front.risers))
    if len(treads) < 3:
        return
    inset = APPROACH_WIDTH_M / 2 - STOOP_HANDRAIL_INSET_M
    outward = np.array([treads[0][1], treads[-1][1]]) - TREAD_DEPTH_M / 2
    heights = bottom - np.array([treads[0][2], treads[-1][2]])
    transverse = np.r_[axis, 0.0]
    for side in (-inset, inset):
        centre = a + (front.station + side) * axis
        seats = np.c_[centre + outward[:, None] * normal, heights]
        tops = seats + [0.0, 0.0, STOOP_HANDRAIL_HEIGHT_M]
        rectangular_member(meshes, *tops, transverse, 0.044, 0.045, "painted iron")
        for seat, top in zip(seats, tops, strict=True):
            rectangular_member(
                meshes,
                seat - [0.0, 0.0, 0.004],
                seat + [0.0, 0.0, 0.014],
                transverse,
                0.09,
                0.09,
                "painted iron",
            )
            rectangular_member(
                meshes, seat, top, transverse, 0.035, 0.035, "painted iron"
            )
        if side > 0 and front.public_entry and entrance_light_seats is not None:
            target = a + front.station * axis + (treads[-1][1] + 0.23) * normal
            if front.approach.covers(shapely.Point(target)):
                entrance_light_seats.append(
                    draw_stoop_luminaire(
                        meshes, seats[-1], transverse, normal, (*target, front.ground)
                    )
                )


def _draw_entrance_floor(meshes, front, a, axis, normal, bottom, entrance_light_seats):
    if front.sill is None:
        flights = zip(*entrance_steps(front, bottom), strict=True)
        for name, group in zip(("foundation", "portal stone"), flights):
            panels = np.concatenate(group)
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
        _draw_stoop_handrails(
            meshes, front, a, axis, normal, bottom, entrance_light_seats
        )
    else:
        for section in front.floor:
            add_polygon_cap(meshes, "foundation", section.footprint, section.elevation)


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
    footprint=None,
    exposed=None,
    grounded=True,
    bays=True,
    room_floor_min=-np.inf,
    lower_footprint=None,
    windows=STANDARD,
    entrance_light_seats=None,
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
                entrance_light_seats=entrance_light_seats,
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
        _draw_entrance_floor(
            meshes, front, a, axis, normal, bottom, entrance_light_seats
        )


def _dining_bay(entry, windows, u):
    return (
        entry is not None
        and entry.public_use in DINING_USES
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
        display = _dining_bay(entry, windows, u)
        half = pitch / 2 - 0.31 if display else half_window
        if entry is not None:
            # Preserve the bay axis alongside an off-centre entrance.
            half = min(
                half, abs(u - entry.station) - CANOPY_WIDTH_M / 2 - SILL_MARGIN_M
            )
        if half >= 0.35:
            yield (
                (u - half, 0.32 if display else sill, u + half, head),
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
    footprint=None,
    clearance=None,
    entrance_light_seats=None,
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
    openings = [
        (opening, material, relief)
        for opening, material, relief in street_openings(
            width, height, detail, entry, bottom, windows
        )
        if clear.covers(shapely.box(*opening))
    ]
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
            entrance_light_seats,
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
            curtains=not windows.clerestory,
            dining_windows={
                opening
                for opening, material, _ in openings
                if material == "glass"
                and _dining_bay(entry, windows, (opening[0] + opening[2]) / 2)
            },
            entrance_light_seats=entrance_light_seats,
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
        ):
            placed(meshes, name, vertices, faces, a, axis, normal, bottom)
        if is_entry:
            _draw_entrance_floor(
                meshes, entry, a, axis, normal, bottom, entrance_light_seats
            )
        elif relief:
            x0, z0, x1, _ = opening
            ledge = (x0 - SILL_MARGIN_M, z0 - SILL_MARGIN_M, x1 + SILL_MARGIN_M, z0)
            if clear.covers(shapely.box(*ledge)):
                sill = members([[ledge[0], ledge[2]]], [[ledge[1], z0]], 0, RELIEF_M)
                placed(meshes, "window sill", *sill, a, axis, normal, bottom)
    base = wall.replace("wall", "street base", 1)
    holes = [shapely.box(*opening) for opening, _, _ in openings]
    placed(meshes, base, *clipped_wall(face, holes), a, axis, normal, bottom)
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
