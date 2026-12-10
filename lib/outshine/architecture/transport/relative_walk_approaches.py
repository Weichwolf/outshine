from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    ground_route_source,
    path_material,
    path_width,
    route_area,
)

from .route_class import route_storey
from .route_graph import NON_PUBLIC


@dataclass(frozen=True, slots=True)
class RelativeWalkApproach:
    source: int | str | shapely.LineString
    source_layer: int
    course: shapely.LineString
    footprint: shapely.Polygon
    material: str


def relative_walk_layer(tags):
    layer = str(tags.get("layer", 0))
    if (
        layer.startswith("-")
        and layer[1:].isdecimal()
        and int(layer) < 0
        and tags.get("class") == "path"
        and tags.get("subclass") in {"footway", "pedestrian", "path"}
        and not tags.get("brunnel")
        and not any(route_storey(tags))
    ):
        return int(layer)
    return None


def relative_walk_approaches(routes, roads, extent, reserved):
    walks = shapely.union_all([roads[name] for name in PAVED_WALK_MATERIALS])
    if walks.is_empty:
        return ()
    accessible = [
        (geometry, tags)
        for geometry, tags in routes
        if geometry.intersects(extent)
        and tags.get("access") not in NON_PUBLIC
        and tags.get("foot") not in NON_PUBLIC
    ]
    port_index = shapely.STRtree(
        [
            route_area(geometry.intersection(extent), width)
            for geometry, tags in accessible
            if tags.get("class") == "path"
            and tags.get("subclass") in {"footway", "pedestrian", "path"}
            and (width := at_grade_width(tags)) is not None
            and geometry.geom_type.endswith("LineString")
        ]
    )
    contacts = walks.buffer(CONTACT_TOLERANCE_M)
    shapely.prepare(contacts)
    free = extent.difference(reserved)
    centre_space = {}
    approaches = []
    for geometry, tags in accessible:
        layer = relative_walk_layer(tags)
        if layer is None:
            continue
        width = path_width(tags)
        if width not in centre_space:
            centre_space[width] = extent.difference(
                reserved.buffer(width / 2, quad_segs=16)
            )
        for axis in shapely.get_parts(shapely.line_merge(geometry)):
            if axis.geom_type != "LineString" or axis.is_empty or axis.is_closed:
                continue
            ports = shapely.points([axis.coords[0], axis.coords[-1]])
            hits, _ = port_index.query(ports, "dwithin", distance=CONTACT_TOLERANCE_M)
            mapped = ports[np.unique(hits)]
            joined = mapped[shapely.covers(contacts, mapped)]
            if not len(joined):
                continue
            for run in shapely.get_parts(axis.intersection(centre_space[width])):
                if run.geom_type != "LineString" or run.length <= CONTACT_TOLERANCE_M:
                    continue
                attached = joined[
                    shapely.dwithin(joined, run.boundary, CONTACT_TOLERANCE_M)
                ]
                if not len(attached):
                    continue
                footprint = shapely.union_all(
                    [route_area(run, width), *shapely.buffer(attached, width / 2)]
                ).intersection(free)
                if footprint.geom_type != "Polygon" or not footprint.intersects(
                    contacts
                ):
                    continue
                approaches.append(
                    RelativeWalkApproach(
                        ground_route_source(axis, tags),
                        layer,
                        shapely.normalize(run),
                        footprint,
                        path_material(tags),
                    )
                )
    return tuple(approaches)
