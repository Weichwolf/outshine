"""Trial public stair entrances at the ends of mapped station corridors."""

import numpy as np
import shapely
from outshine.architecture.buildings.platform_underpass import WALK_WIDTH_M
from outshine.architecture.buildings.station_flights import station_flight
from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    surface_index,
)
from outshine.architecture.transport.stairs import GROUND_LANDING_M
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .platform_transfers import _public_paths, passage_level, shared_floor


def street_profile(paved, edge):
    window = edge.buffer(CONTACT_TOLERANCE_M).bounds
    patches = [
        crop_triangles(points, faces, window)
        for points, faces in paved.values()
        if len(faces)
    ]
    if not patches:
        return
    xyz = np.vstack([v[f] for v, f in patches]).reshape(-1, 3)
    mesh = Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
    return pavement_edge_profile(mesh, surface_index(mesh), edge)


def threshold(profile, section, elevation):
    """Preserve every street knot and meet the level stair across its width."""
    street = np.asarray(profile.coords)
    if np.linalg.norm(street[0, :2] - section[1]) < np.linalg.norm(
        street[0, :2] - section[0]
    ):
        street = street[::-1]
    tread = np.c_[section, [elevation, elevation]]
    centre = (street[[0, -1]].mean(axis=0) + tread.mean(axis=0)) / 2
    ring = np.vstack((street, tread[::-1]))
    return np.stack(
        (ring, np.roll(ring, -1, axis=0), np.broadcast_to(centre, ring.shape)), axis=1
    )


def approaches(features, start, level):
    for path, tags in _public_paths(features):
        if passage_level(tags) != level:
            continue
        for i, j in ((0, 1), (-1, -2)):
            if np.linalg.norm(start - path.coords[i]) <= CONTACT_TOLERANCE_M:
                yield np.subtract(path.coords[j], start)


def street_trial(profile, transfer, features):
    """Reserve both landings on the first straight corridor segment."""
    street = np.asarray(profile.coords)
    start = street[[0, -1], :2].mean(axis=0)
    level = (street[:, 2].min() + street[:, 2].max()) / 2
    support = transfer.footprint.buffer(CONTACT_TOLERANCE_M)
    fits = [(index, result) for index, result in enumerate(transfer.results) if result]
    for axis in approaches(features, start, transfer.level):
        length = np.linalg.norm(axis)
        run = length - 2 * GROUND_LANDING_M
        if run <= 0.56:
            continue
        along = axis / length
        door = start + GROUND_LANDING_M * along
        end = door + run * along
        turn = end + GROUND_LANDING_M * along
        strip = shapely.LineString([door, turn]).buffer(
            WALK_WIDTH_M / 2, cap_style="flat"
        )
        if not support.covers(strip):
            continue
        stair = station_flight(shapely.LineString([end, door]), transfer.floor, level)
        if stair is None:
            continue
        lower = shapely.LineString([end, turn]).buffer(
            WALK_WIDTH_M / 2, cap_style="flat"
        )
        triangles = threshold(profile, stair.sections[-1], level)
        apron = shapely.convex_hull(
            shapely.multipoints(triangles[:, :, :2].reshape(-1, 2))
        )
        if (
            not apron.covers(shapely.LineString(street[:, :2]))
            or apron.intersection(stair.footprint).area
            > CONTACT_TOLERANCE_M * WALK_WIDTH_M
        ):
            continue
        _, links = shared_floor(
            transfer.passage.difference(apron),
            [*(fit for _, fit in fits), (stair, lower, apron)],
        )
        destinations = sorted(
            {int(transfer.entries[fits[j][0]][0]) for j in links.get(len(fits), [])}
        )
        if destinations:
            return stair, triangles, destinations
