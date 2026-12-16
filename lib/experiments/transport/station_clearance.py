"""Check passenger headroom against the surfaces emitted for the surrounding scene."""

import json

import numpy as np
import shapely
from outshine.architecture.buildings.platform_underpass import HEADROOM_M, WALK_WIDTH_M
from outshine.architecture.transport.bridges import cap_mesh
from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.route_class import route_storey
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import box_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround

from .platform_transfers import _public_paths, fitted_passages, shot_view
from .street_landings import street_profile, street_trial


def flat_floor(area, elevation):
    points, faces = cap_mesh(area, lambda xy: np.full(len(xy), elevation))
    return points[faces]


def tread_floor(stair):
    sections = stair.sections
    xy = np.stack((sections[:-1], sections[1:]), axis=1).reshape(-1, 4, 2)
    z = np.broadcast_to(stair.heights[:, None], xy.shape[:2])
    return np.dstack((xy, z))[:, [[0, 2, 3], [0, 3, 1]]].reshape(-1, 3, 3)


def _local_surfaces(meshes, floors):
    low = np.min([floor.min(axis=(0, 1)) for floor in floors], axis=0)
    high = np.max([floor.max(axis=(0, 1)) for floor in floors], axis=0) + (
        0,
        0,
        HEADROOM_M,
    )
    for name, (points, faces) in meshes.items():
        if len(faces):
            nearby = box_faces(points, faces, low, high)
            if len(nearby):
                vertices = points[nearby].reshape(-1, 3)
                yield name, (vertices, np.arange(len(vertices)).reshape(-1, 3))


def obstructions(meshes, triangles):
    """Look above the walking surface. Flush paving is support, not intrusion."""
    if not len(triangles):
        return []
    bottom = triangles.astype(float)
    bottom[:, :, 2] += CONTACT_TOLERANCE_M
    headroom = HEADROOM_M - 2 * CONTACT_TOLERANCE_M
    cut = ClearanceCut(bottom, headroom)
    low = bottom.min(axis=(0, 1))
    high = bottom.max(axis=(0, 1)) + (0, 0, headroom)
    hits = []
    for material, (points, faces) in meshes.items():
        if not len(faces):
            continue
        nearby = box_faces(points, faces, low, high)
        if cut.intersects_surface(points, nearby):
            hits.append(material)
    return sorted(hits)


def street_contacts(features, platforms, passage, pavement):
    """Measure public surface path tips that coincide in plan with a passage."""
    tips = set()
    for path, tags in _public_paths(features):
        if not public_footway(tags) or any(route_storey(tags)):
            continue
        if tags.get("brunnel") or tags.get("layer") not in (None, "", 0, "0"):
            continue
        for i, j in ((0, 1), (-1, -2)):
            point = shapely.Point(path.coords[i])
            if not passage.covers(point) or platforms.intersects(point):
                continue
            direction = np.subtract(path.coords[j], path.coords[i])
            span = np.linalg.norm(direction)
            if span <= CONTACT_TOLERANCE_M:
                continue
            half = direction[::-1] * [-1, 1] * (WALK_WIDTH_M / 2 / span)
            tip = np.array(point.coords[0])
            tips.add(shapely.LineString([tip - half, tip + half]).normalize())
    for edge in sorted(tips, key=lambda e: e.wkb):
        yield {"edge": edge.wkt, "support_m": pavement.height_range(edge)}


def review_clearance(view):
    platforms = shapely.union_all(
        [p.footprint for p in view.local.architecture.surface_platforms]
    )
    paved = {
        name: view.local[name]
        for name in ("sidewalk", "paving", "unpaved path")
        if name in view.local
    }
    for group, transfer in enumerate(fitted_passages(view)):
        area = transfer.footprint
        pavement = WallGround.cropped(paved, area.buffer(WALK_WIDTH_M).bounds)
        floor = flat_floor(area, transfer.floor)
        flights = [
            (i, tread_floor(result[0]))
            for (i, _, _), result in zip(
                transfer.entries, transfer.results, strict=True
            )
            if result
        ]
        nearby = dict(_local_surfaces(view.local, [floor, *(t for _, t in flights)]))
        contacts = list(
            street_contacts(view.source.features, platforms, area, pavement)
        )
        for contact in contacts:
            if contact["support_m"] is None:
                continue
            profile = street_profile(paved, shapely.from_wkt(contact["edge"]))
            if profile is None:
                continue
            trial = street_trial(profile, transfer, view.source.features)
            if trial is not None:
                stair, apron, destinations = trial
                sweep = np.vstack((apron, tread_floor(stair)))
                contact["trial"] = {
                    "risers": int(np.count_nonzero(np.diff(stair.heights))),
                    "linked_platforms": destinations,
                    "conflicts": obstructions(view.local, sweep),
                }
        yield {
            "group": group,
            "floor_m": transfer.floor,
            "passage_conflicts": obstructions(nearby, floor),
            "street_contacts": contacts,
            "stair_conflicts": [
                {
                    "platform": int(i),
                    "materials": obstructions(nearby, treads),
                }
                for i, treads in flights
            ],
        }


if __name__ == "__main__":
    print(json.dumps(list(review_clearance(shot_view(__doc__)))))
