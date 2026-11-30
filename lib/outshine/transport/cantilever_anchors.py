"""Fit the land bearings of a cantilever arm and verify its swept clearances."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.terrain.ground_surface import project_triangles

from .balanced_cantilever import deck_band, draw_cantilever_arm
from .bridgehead_walks import _panel
from .road_bridge_networks import face_height, surface_overlay
from .road_cut import _soil_patch
from .stacked_bridge_approaches import shore_ground
from .supports import SupportVolumeBuilder
from .surface import close_surface

BEARING_EXPOSURE_M = 0.25
WALK_HEADROOM_M = 2.0
CONTACT_TOLERANCE_M = 2e-6


@dataclass(frozen=True, slots=True)
class CantileverBank:
    steel: Mesh
    footings: tuple[Mesh, ...]
    bearings: tuple[Mesh, ...]

    def draw(self, meshes):
        meshes.add("bridge metal", self.steel.vertices, self.steel.triangles)
        for mesh in (*self.bearings, *self.footings):
            meshes.add("bridge deck", mesh.vertices, mesh.triangles)


class _Steel:
    def __init__(self):
        self.vertices = []
        self.faces = []

    def add(self, _material, vertices, faces):
        self.faces.extend(np.asarray(faces) + len(self.vertices))
        self.vertices.extend(vertices)

    def mesh(self):
        return Mesh(np.asarray(self.vertices), np.asarray(self.faces))


def _bank_ground(ground, head, work_area):
    extended = shore_ground(ground.source, work_area, ground.vertices, ground.quads)
    outside = _soil_patch(
        extended, work_area.difference(head.cut.footprint), shapely.Polygon()
    )
    if outside is None:
        return None
    local = head.terrain.mesh
    return Mesh(
        np.vstack((outside.vertices, local.vertices)),
        np.vstack((outside.triangles, local.triangles + len(outside.vertices))),
    )


def _bearing(span, footprint, ground, depth):
    xy = np.asarray(footprint.exterior.coords)[:-1]
    top = Mesh(np.c_[xy, span.height(xy)], np.array([[0, 1, 2], [0, 2, 3]]))
    points, _, owners = surface_overlay(top, ground, footprint)
    if not len(points):
        return None
    elevation = max(
        top.vertices[:, 2].mean(),
        face_height(ground, owners, points).max() + BEARING_EXPOSURE_M,
    )
    top = Mesh(np.c_[xy, np.full(len(xy), elevation)], top.triangles)
    body, _ = SupportVolumeBuilder(ground, top).build(
        footprint, minimum_height_m=BEARING_EXPOSURE_M - CONTACT_TOLERANCE_M
    )
    if body is None:
        return None
    return elevation, body.body, close_surface(body.lower_contact, depth)


def _cuts(head, ground, reserved, recipe):
    for road in head.surfaces:
        yield road.vertices[road.triangles], recipe.road_clearance_m
    for walk in head.walks:
        for floor in (
            *(_panel(stair) for stair in walk.stairs),
            *(p.mesh for p in walk.platforms),
        ):
            yield floor.vertices[floor.triangles], WALK_HEADROOM_M
    faces = ground.vertices[ground.triangles]
    overlap = shapely.intersection(shapely.polygons(faces[:, :, :2]), reserved)
    parts, owners = shapely.get_parts(overlap, return_index=True)
    valid = shapely.area(parts) > 1e-9
    if valid.any():
        points, triangles = project_triangles(parts[valid], faces[owners[valid]])
        yield points[triangles], recipe.road_clearance_m


def fit_cantilever_bank(crossing, head, ground, protected, inward):
    span, design, recipe = crossing.span, crossing.cantilever, crossing.road_access
    bank = 0 if inward > 0 else 1
    end = 0 if bank == 0 else span.length
    reach = (span.length - design.main_span_m) / 2
    seat = design.truss_seat_m
    half = design.steel_band * 0.75
    margin = half + recipe.mesh_spacing_m
    work_area = deck_band(
        span,
        min(end, end + inward * reach) - margin,
        max(end, end + inward * reach) + margin,
        -seat - margin,
        seat + margin,
    )
    pads = tuple(
        deck_band(span, end - half, end + half, side * seat - half, side * seat + half)
        for side in (-1, 1)
    )
    walls = getattr(ground.source, "buildings_in", None)
    buildings = (
        shapely.union_all(list(walls(work_area))) if walls else shapely.Polygon()
    )
    obstructed = shapely.union_all(
        [
            protected,
            buildings,
            head.upper_pavement,
            head.lower_pavement,
            *(
                p.footprint
                for walk in head.walks
                for p in (*walk.stairs, *walk.platforms)
            ),
        ]
    )
    if any(obstructed.intersection(pad).area > 1e-8 for pad in pads):
        return None
    terrain = _bank_ground(ground, head, work_area)
    if terrain is None:
        return None
    ties = tuple(_bearing(span, pad, terrain, recipe.footing_depth_m) for pad in pads)
    if any(tie is None for tie in ties):
        return None
    heights, bearings, footings = zip(*ties, strict=True)
    builder = _Steel()
    draw_cantilever_arm(builder, span, design, crossing.thickness, bank, heights)
    steel = builder.mesh()
    if (
        not buildings.is_empty
        and shapely.intersects(
            shapely.polygons(steel.vertices[steel.triangles, :2]), buildings
        ).any()
    ):
        return None
    nearby = protected.difference(buildings).intersection(work_area)
    for floor, height in _cuts(head, terrain, nearby, recipe):
        floor = floor.copy()
        floor[:, :, 2] += CONTACT_TOLERANCE_M
        check = ClearanceCut(floor, height - CONTACT_TOLERANCE_M)
        if any(
            check.intersects_surface(mesh.vertices, mesh.triangles)
            for mesh in (steel, *bearings)
        ):
            return None
    return CantileverBank(steel, footings, bearings)
