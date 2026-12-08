import numpy as np
import shapely

from outshine.geometry.mesh_members import rectangular_member

from .bridges import edge_guards, slab
from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .pedestrian_overpasses import DECK_DEPTH_M
from .surface import close_surface

STEEL = "painted bridge steel"
GLASS = "window glazing"
FLOOR = "station terrazzo"
DOOR_HEIGHT_M = 2.15
DOOR_WIDTH_M = 1.20


def _panel(meshes, material, a, b, bottom, top):
    if top <= bottom:
        return
    points = np.array([(*a, bottom), (*b, bottom), (*b, top), (*a, top)])
    meshes.add(material, points, [(0, 1, 2), (0, 2, 3)])


def _portal_wall(meshes, a, b, bottom, top, doors):
    vector = b - a
    length = float(np.linalg.norm(vector))
    axis = vector / length
    left, right = (
        a + axis * (length - DOOR_WIDTH_M) / 2,
        b - axis * (length - DOOR_WIDTH_M) / 2,
    )
    if not doors:
        _panel(meshes, GLASS, a, b, bottom, top)
        return
    _panel(meshes, GLASS, a, left, bottom, top)
    _panel(meshes, GLASS, right, b, bottom, top)
    sill = bottom
    for level, closed in doors:
        _panel(meshes, GLASS, left, right, sill, level)
        sill = level + DOOR_HEIGHT_M
        if closed:
            middle = (left + right) / 2
            _panel(meshes, "stainless steel", left, middle - axis * 0.004, level, sill)
            _panel(meshes, "stainless steel", middle + axis * 0.004, right, level, sill)
        rectangular_member(
            meshes,
            np.r_[left, sill],
            np.r_[right, sill],
            np.array([0.0, 0.0, 1.0]),
            0.09,
            0.12,
            STEEL,
        )
    _panel(meshes, GLASS, left, right, sill, top)


def _draw_lift(meshes, landing, upper):
    shaft = shapely.orient_polygons(landing.footprint)
    points = np.asarray(shaft.exterior.coords)[:-1]
    centre = points.mean(axis=0)
    z = landing.lower_elevation
    roof = upper + PEDESTRIAN_HEADROOM_M
    slab(
        meshes,
        "bridge deck",
        shaft,
        lambda xy: np.full(len(xy), z),
        z - landing.foundation_elevation,
        walk_surfaces=((FLOOR, shaft),),
    )
    slab(meshes, STEEL, shaft, lambda xy: np.full(len(xy), roof), 0.16)
    field = landing.apron
    shell = close_surface(field, 0.22)
    meshes.add(FLOOR, field.vertices, field.triangles)
    meshes.add("bridge deck", shell.vertices, shell.triangles[len(field.triangles) :])
    for a, b in zip(points, np.roll(points, -1, axis=0), strict=True):
        wall = shapely.LineString((a, b))
        doors = tuple(
            (at, closed)
            for edge, at, closed in (
                (landing.lower_door, z, False),
                (landing.upper_door, upper, True),
            )
            if wall.buffer(2e-6).covers(edge)
        )
        _portal_wall(meshes, a, b, z, roof - 0.16, doors)
        post = a + (centre - a) * 0.07
        rectangular_member(
            meshes,
            np.r_[post, z],
            np.r_[post, roof],
            np.r_[b - a, 0],
            0.17,
            0.17,
            STEEL,
        )
    inset = centre + (points - centre) * 0.74
    low_door = np.asarray(landing.lower_door.centroid.coords[0]) - centre
    for a, b in zip(inset, np.roll(inset, -1, axis=0), strict=True):
        if ((a + b) / 2 - centre) @ low_door > 0.65:
            continue
        _panel(meshes, "stainless steel", a, b, z, z + 1.07)
        _panel(meshes, GLASS, a, b, z + 1.07, z + DOOR_HEIGHT_M)
    cabin = shapely.Polygon(inset)
    slab(
        meshes,
        STEEL,
        cabin,
        lambda xy: np.full(len(xy), z + DOOR_HEIGHT_M + 0.10),
        0.10,
    )


def draw_station_footbridge(meshes, bridge):
    slab(
        meshes,
        STEEL,
        bridge.footprint,
        bridge.height,
        DECK_DEPTH_M,
        walk_surfaces=((FLOOR, bridge.footprint),),
    )
    edge_guards(
        meshes,
        bridge.footprint,
        bridge,
        tuple(lift.upper_door for lift in bridge.lifts),
        all_edges=True,
    )
    for lift in bridge.lifts:
        _draw_lift(meshes, lift, bridge.elevation)
