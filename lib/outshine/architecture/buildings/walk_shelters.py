"""Open roofs over stair junctions that leave little enclosed floor space."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.terrain.ground_surface import at_grade_width, path_width, route_area
from outshine.terrain.wall_ground import WallGround

from .building_footprints import untyped_ground_lot
from .shelter_frames import SHELTER_HEIGHT_M, draw_shelter_frame, shelter_layout


@dataclass(frozen=True, slots=True, eq=False)
class WalkShelter:
    footprint: shapely.Polygon
    height: float
    across: np.ndarray
    frames: tuple


def walk_shelters(features, footprints, canopies):
    routes = []
    occupants = []
    protected = []
    for layer, geometry, tags in features:
        if layer == "poi":
            occupants.append(geometry)
        if layer != "transportation" or tags.get("class") != "path":
            continue
        width = at_grade_width(tags)
        if (
            not width
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
        ):
            # A stair labelled for a different level can still meet this
            # walkway. Reserve it for posts without counting it as floor use.
            if width or tags.get("subclass") == "steps":
                protected.extend(
                    (line, width or path_width(tags))
                    for line in shapely.get_parts(geometry)
                    if line.geom_type == "LineString"
                )
            continue
        routes.extend(
            (line, tags.get("subclass"), width)
            for line in shapely.get_parts(geometry)
            if line.geom_type == "LineString"
        )
    stairs = [line for line, kind, _ in routes if kind == "steps"]
    if not stairs:
        return {}
    steps = shapely.STRtree(stairs)
    paths = shapely.STRtree([line for line, _, _ in routes])
    occupied = shapely.STRtree(occupants)
    other = shapely.STRtree([line for line, _ in protected])
    shelters = {}
    for outline, tags in footprints:
        height = tags.get("render_height", 0)
        if (
            outline in canopies
            or not SHELTER_HEIGHT_M[0] <= height <= SHELTER_HEIGHT_M[1]
            or not untyped_ground_lot(outline, tags)
        ):
            continue
        if not len(steps.query(outline, "covers")) or len(
            occupied.query(outline, "intersects")
        ):
            continue
        near = [routes[i] for i in paths.query(outline, "intersects")]
        if not any(
            kind in ("footway", "pedestrian")
            and not line.is_ring
            and line.crosses(outline)
            and line.boundary.disjoint(outline)
            for line, kind, _ in near
        ):
            continue
        walks = shapely.union_all([route_area(line, width) for line, _, width in near])
        if outline.intersection(walks).area <= outline.area / 2:
            continue
        obstacles = [
            route_area(*protected[i]) for i in other.query(outline, "intersects")
        ]
        reserved = shapely.union_all([walks, *obstacles]) if obstacles else walks
        layout = shelter_layout(outline, outline, outline, reserved, True)
        if layout is not None:
            _, _, across, frames = layout
            shelters[outline] = WalkShelter(outline, height, across, tuple(frames))
    return shelters


def draw_walk_shelters(meshes, shelters, wall_ground=None):
    for shelter in shelters:
        roof = shelter.footprint
        ground = wall_ground or WallGround.cropped(meshes, roof.bounds)
        levels = ground.height_range(roof)
        if levels is None:
            continue
        slope = 0.02 * shelter.across
        datum = (
            levels[1] + shelter.height - np.min(shapely.get_coordinates(roof) @ slope)
        )

        def top(xy, datum=datum, slope=slope):
            return datum + xy @ slope

        depth = 0.4
        lengths = [
            np.max(top(shapely.get_coordinates(post)))
            - depth
            + 0.04
            - ground.minimum(post)
            for post, _ in shelter.frames
        ]
        if np.all(np.isfinite(lengths)):
            draw_shelter_frame(meshes, roof, top, depth, shelter.frames, lengths)
