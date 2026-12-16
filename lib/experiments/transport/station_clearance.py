"""Check passenger headroom against the surfaces emitted for the surrounding scene."""

import json

import numpy as np
import shapely
from outshine.architecture.buildings.platform_underpass import (
    CUT_MATERIALS,
    HEADROOM_M,
    WALK_WIDTH_M,
)
from outshine.architecture.buildings.station_contacts import (
    transfer_obstructions,
    verified_flight_contacts,
)
from outshine.architecture.transport.bridges import cap_mesh
from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.route_class import route_storey
from outshine.architecture.transport.stairs import GROUND_LANDING_M
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import box_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround

from .platform_transfers import _public_paths, fitted_passages, shot_view
from .street_landings import street_plan, street_profile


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
    return list(transfer_obstructions(meshes, triangles, HEADROOM_M))


def street_seated(floor, entry):
    def surface(triangles):
        return triangles.reshape(-1, 3), np.arange(triangles.size // 3).reshape(-1, 3)

    terrazzo = np.vstack((floor, tread_floor(entry.stair)))
    return verified_flight_contacts(
        {"station terrazzo": surface(terrazzo), "paving": surface(entry.triangles)},
        entry.stair,
    )


def entrance_clearance(meshes, entry):
    """Trial a door through facade finishes only within the entry apron."""
    sweep = np.vstack((entry.triangles, tread_floor(entry.stair)))
    nearby = dict(_local_surfaces(meshes, [sweep]))
    conflicts = obstructions(nearby, sweep)
    # Expand the convex apron by the contact tolerance at its nearest edge.
    # Leave the street profile and swept test volume unchanged.
    apron = entry.triangles.copy()
    centre = apron[0, 2, :2]
    radius = entry.apron.boundary.distance(shapely.Point(centre))
    apron[:, :, :2] += (apron[:, :, :2] - centre) * (CONTACT_TOLERANCE_M / radius)
    doorway = ClearanceCut(apron, HEADROOM_M)
    excavation = ClearanceCut(np.vstack((apron, tread_floor(entry.stair))), HEADROOM_M)
    for name in conflicts:
        if name in CUT_MATERIALS:
            cut = excavation
        elif name.split(" #")[0] in {"street base", "street trim", "glass"}:
            cut = doorway
        else:
            continue
        nearby[name] = cut.subtract(*nearby[name])
    return {"conflicts": conflicts, "after_trial_opening": obstructions(nearby, sweep)}


def street_contacts(features, platforms, passage, pavement):
    """Measure public surface path tips that coincide in plan with a passage."""
    tips = {}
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
            edge = shapely.LineString([tip - half, tip + half]).normalize()
            tips[edge] = direction / span
    for edge in sorted(tips, key=lambda e: e.wkb):
        # Straddle the nominal wall line. Require a full exterior landing
        # beyond the replacement apron, not just a paved line at the wall.
        offset = tips[edge] * GROUND_LANDING_M
        seam = np.asarray(edge.coords) + offset / 2
        outside = shapely.Polygon(np.vstack((seam, seam[::-1] + offset)))
        yield {
            "edge": edge.wkt,
            "support_m": pavement.height_range(edge),
            "seam": shapely.LineString(seam).wkt,
            "exterior_m": pavement.height_range(outside),
        }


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
        pavement = WallGround.cropped(
            paved, area.buffer(WALK_WIDTH_M / 2 + 1.5 * GROUND_LANDING_M).bounds
        )
        flights = [
            (i, tread_floor(result[0]))
            for (i, _, _), result in zip(
                transfer.entries, transfer.results, strict=True
            )
            if result
        ]
        contacts = list(
            street_contacts(view.source.features, platforms, area, pavement)
        )
        profiles = {}
        for contact in contacts:
            if contact["exterior_m"] is None:
                contact["rejected"] = "unsupported exterior"
            else:
                key = contact["edge"]
                profile = street_profile(paved, shapely.from_wkt(contact["seam"]))
                if profile is None:
                    contact["rejected"] = "no continuous paving profile"
                else:
                    profiles[key] = (
                        np.asarray(shapely.from_wkt(key).centroid.coords[0]),
                        profile,
                    )
        footprint, entries = street_plan(transfer, view.source.features, profiles)
        floor = flat_floor(footprint, transfer.floor)
        nearby = dict(_local_surfaces(view.local, [floor, *(t for _, t in flights)]))
        for contact in contacts:
            key = contact["edge"]
            if key not in entries:
                contact.setdefault("rejected", "no compatible stair")
                continue
            entry, destinations = entries[key]
            contact["trial"] = {
                "risers": int(np.count_nonzero(np.diff(entry.stair.heights))),
                "linked_platforms": destinations,
                "seated": bool(street_seated(floor, entry)),
                **entrance_clearance(view.local, entry),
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
