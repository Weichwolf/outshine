"""Extend an existing crossing to a fitted stair without moving the door."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.buildings.entrance_links import entrance_links
from outshine.architecture.buildings.entrance_walks import EntranceWalk
from outshine.architecture.buildings.plinth_grade_contacts import (
    DRAINAGE_MARGIN_M,
    keeps_drainage,
)
from outshine.architecture.transport.passage_guards import DROP_M
from outshine.architecture.transport.pavement_link_layouts import LINK_WIDTH_M
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.polygons import mesh_footprint
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import ROUTE_MATERIALS, SOIL_MATERIALS, cut_terrain
from outshine.terrain.wall_ground import WallGround

from .crossing_contacts import stage_crossing_link
from .pavement_grade_surfaces import grade_surfaces, publish_grade_surfaces


def _free_margin(local, crossing, layout, front):
    # Only the existing crossing landing may be replaced. The rest must be
    # clear soil up to the fitted street edge, including at the stair toe.
    start = shapely.get_point(layout.course, 0)
    parts = shapely.get_parts(mesh_footprint(local["sidewalk"]))
    touched = parts[shapely.intersects(parts, start)]
    if len(touched) != 1 or not start.buffer(crossing.width).covers(touched[0]):
        return False
    landing = touched[0]
    soil = [mesh_footprint(local[m]) for m in SOIL_MATERIALS if len(local[m][1])]
    free = shapely.union_all([landing, *soil], grid_size=1e-6)
    if not free.buffer(CONTACT_TOLERANCE_M).covers(layout.footprint):
        return False
    street = mesh_footprint(local["road"])
    return street.buffer(CONTACT_TOLERANCE_M).covers(front.walk.contact)


def _connect(front, crossing, layout, surfaces, obstacles):
    area = layout.footprint
    bounds = layout.traversal.buffer(DRAINAGE_MARGIN_M * np.sqrt(2)).bounds
    local = {name: crop_triangles(*mesh, bounds) for name, mesh in surfaces.items()}
    if not _free_margin(local, crossing, layout, front):
        return None

    def accepts(before, after, patch):
        nearby = obstacles.query(shapely.box(*bounds))
        barriers = shapely.union_all(obstacles.geometries[nearby])
        return keeps_drainage(WallGround(before), WallGround(after), patch, barriers)

    link = stage_crossing_link(crossing, layout, local, accepts)
    if link is None or np.any(abs(link.walls[0][:, :, 2] - link.walls[1]) >= DROP_M):
        return None
    start, bend = shapely.get_coordinates(layout.course)[:2]
    normal = (bend - start)[::-1] * [-1, 1]
    half = normal * (LINK_WIDTH_M / (2 * np.linalg.norm(normal)))
    contact = shapely.LineString([start - half, start + half])
    return EntranceWalk(area, link.mesh, contact, link.walls, (link.route,))


def connect_entrances(meshes, support, architecture, water):
    fronts = architecture.building_entrances
    crossings = architecture.ground_crosswalks
    ground = support.ground_pavement_faces
    if (
        not fronts
        or not crossings
        or not ground.get("sidewalk")
        or not ground.get("road")
    ):
        return
    links = entrance_links(crossings, fronts)
    surfaces = None
    cuts = []
    for key, crossing, layout in links:
        if surfaces is None:
            surfaces, raised = grade_surfaces(
                meshes, ground, (*ROUTE_MATERIALS, *SOIL_MATERIALS)
            )
            obstacles = shapely.STRtree([water, *architecture.building_footprints])
            owners, areas = zip(
                *((plot, a) for plot, f in fronts.items() for a in f.access_areas()),
                strict=True,
            )
            entries = shapely.STRtree(areas)
            reserved = shapely.STRtree(
                [
                    *architecture.surface_rail_corridors,
                    *(w.footprint for w in architecture.covered_footways),
                    *(p.approach for p in architecture.service_access),
                    *(p.lower.footprint for p in architecture.parking_stair_access),
                ]
            )
        area = layout.footprint
        if (
            obstacles.query(area, "intersects").size
            or reserved.query(area, "intersects").size
            or any(owners[i] != key for i in entries.query(area, "intersects"))
            or any(area.intersects(cut) for cut in cuts)
        ):
            continue
        walk = _connect(fronts[key], crossing, layout, surfaces, obstacles)
        if walk is None:
            continue
        fronts[key] = replace(fronts[key], walk=walk)
        cuts.append(area)
    if not cuts:
        return
    # pave_entrances will publish the entire walk once, including the stair
    # landing. Retire just the overlapping part of the old ground sidewalk.
    support.move_raised_faces_first("sidewalk")
    surfaces["sidewalk"] = cut_terrain(*surfaces["sidewalk"], shapely.union_all(cuts))
    publish_grade_surfaces(meshes, ground, surfaces, raised, {"sidewalk"})
