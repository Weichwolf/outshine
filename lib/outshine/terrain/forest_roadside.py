"""Mineral shoulders at natural contacts of solved at-grade pavement."""

from functools import cached_property

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import index_triangles
from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import (
    shared_edges,
    terrain_triangles,
)
from outshine.terrain.surface_partition import partition_tile
from outshine.terrain.surface_relief import indexed_boundary_distance

FOREST_ROADSIDE = "forest roadside"
ROADSIDE_AGGREGATE = "forest shoulder aggregate"
PAVEMENT_MARGIN = "mineral pavement margin"
OCHRE_PAVEMENT_MARGIN = "ochre pavement margin"
OCHRE_ROADSIDE = "ochre roadside"
OCHRE_AGGREGATE = "compacted ochre aggregate"
SHOULDER_WIDTH_M = 1.45
PAVEMENT_MARGIN_M = 0.52
WALK_DUST_MARGIN_M = 0.45
WALK_DUST_FRACTION = 0.91


def junction_margins(road, walk, excluded):
    """Continue the soil shoulder up to a walk end without following the walk."""
    road, walk = polygonal_area(road), polygonal_area(walk)
    joint = road.intersection(walk, grid_size=1e-6)
    if joint.is_empty:
        return shapely.LineString(), shapely.LineString()
    outline = polygonal_area(road.union(walk, grid_size=1e-6)).boundary
    contacts = shapely.get_parts(outline.intersection(joint))
    corners = contacts[shapely.get_dimensions(contacts) == 0]
    if not len(corners):
        return shapely.LineString(), shapely.LineString()
    ends = shapely.multipoints(corners)
    obstacles = shapely.union_all(excluded)

    def exposed(edge, radius):
        local = edge.intersection(ends.buffer(radius, quad_segs=4))
        return local.difference(obstacles.buffer(radius, quad_segs=4))

    roadside = road.boundary.difference(walk, grid_size=1e-6)
    return exposed(outline, PAVEMENT_MARGIN_M), exposed(roadside, SHOULDER_WIDTH_M)


def roadside_contacts(road, ground, reserved, *, clearance=SHOULDER_WIDTH_M):
    road = polygonal_area(road)
    if road.is_empty:
        return road
    natural = ground.difference(road.union(reserved))
    return shared_edges(road, natural, reserved.buffer(clearance, quad_segs=4))


def roadside_bands(road, ground, reserved, *, clip=None):
    """Clear each side of a shared contact by its own material reach."""
    pavement = roadside_contacts(road, ground, reserved, clearance=PAVEMENT_MARGIN_M)
    if clip is not None:
        pavement = pavement.intersection(clip)
    if pavement.is_empty:
        return pavement, pavement
    shoulder = pavement.difference(reserved.buffer(SHOULDER_WIDTH_M, quad_segs=4))
    return pavement, shoulder


def clear_paved_approaches(support, pavement):
    """Keep mineral edge blends off the final connection between asphalt surfaces."""
    if support.natural_pavement_edges is not None:
        support.natural_pavement_edges = support.natural_pavement_edges.difference(
            pavement.buffer(PAVEMENT_MARGIN_M, quad_segs=4)
        )
    if support.open_shoulder_edges is not None:
        support.open_shoulder_edges = support.open_shoulder_edges.difference(
            pavement.buffer(SHOULDER_WIDTH_M, quad_segs=4)
        )


def woodland_shoulders(shoulder, forest, grassland):
    """Restrict the fitted road contact to woodland without reopening walk gaps."""
    contacts = shoulder.intersection(forest.buffer(1e-4, quad_segs=2))
    if grassland.is_empty:
        return contacts
    return contacts.difference(grassland.buffer(SHOULDER_WIDTH_M, quad_segs=4))


def shoulder_breaks(edges, forest, road):
    outside = forest.difference(road)
    return (
        edges.buffer(width, quad_segs=4).boundary.intersection(outside)
        for width in (0.24, 0.64, SHOULDER_WIDTH_M)
    )


def pavement_margin_breaks(edges, road):
    return (
        edges.buffer(width, quad_segs=4).boundary.intersection(road)
        for width in (0.14, 0.30, PAVEMENT_MARGIN_M)
    )


class WalkMargin:
    """Share the fitted walk boundary across pavement materials in one view."""

    def __init__(self, edge):
        self.edge = edge
        self.distance = indexed_boundary_distance(edge)

    @cached_property
    def cut(self):
        # Keep contour error within one percent of the blend width.
        return self.edge.buffer(WALK_DUST_MARGIN_M, quad_segs=4).boundary.simplify(
            0.01 * WALK_DUST_MARGIN_M
        )

    def weights(self, points):
        gap = self.distance(points[:, :2], WALK_DUST_MARGIN_M)
        return (
            WALK_DUST_FRACTION * np.maximum(0, 1 - gap / WALK_DUST_MARGIN_M)
        ).astype("f4")

    def subdivide(self, draw, sections, *, cache=None):
        """Cut the finish on its solved planes, retaining the concrete panel stations."""
        faces = np.asarray(draw.faces)
        ground = np.zeros(len(faces), dtype=bool)
        for part in sections:
            ground[part] = True
        points = np.asarray(draw.vertices)
        panels = draw.blend.ndim == 2
        if panels:
            points = np.column_stack((points, draw.blend[:, 1]))
        fixed = [faces[~ground]]
        for _, samples, triangles in partition_tile(
            points,
            faces[ground],
            np.zeros(ground.sum(), dtype=int),
            (draw.material,),
            {},
            breaks=(self.cut,),
            cache=cache,
        ):
            if samples is points:
                fixed.append(triangles)
                continue
            samples, triangles = index_triangles(samples, triangles)
            margin = self.weights(samples)
            if panels:
                margin = np.column_stack((margin, samples[:, 3])).astype("f4")
            yield draw._replace(vertices=samples[:, :3], faces=triangles, blend=margin)
        if any(map(len, fixed)):
            yield draw._replace(faces=np.concatenate(fixed))


def subdivide_open_shoulder(vertices, faces, edge, *, cache=None):
    vertices, faces = np.asarray(vertices), np.asarray(faces, dtype=int)
    if not len(faces):
        yield vertices, faces
        return
    if faces.shape[1] == 4:
        faces = terrain_triangles(faces)
    bounds = np.asarray(edge.bounds) + SHOULDER_WIDTH_M * np.array([-1, -1, 1, 1])
    lo, hi = bounds.reshape(2, 2)
    xy = vertices[:, :2]
    if ((xy.max(axis=0) < lo) | (xy.min(axis=0) > hi)).any():
        yield vertices, faces
        return
    corners = xy[faces]
    nearby = ((corners.max(axis=1) >= lo) & (corners.min(axis=1) <= hi)).all(axis=1)
    if not nearby.any():
        yield vertices, faces
        return
    fixed = faces[~nearby]
    cuts = tuple(
        edge.buffer(width, quad_segs=4).boundary for width in (0.64, SHOULDER_WIDTH_M)
    )
    for _, points, triangles in partition_tile(
        vertices,
        faces[nearby],
        np.zeros(nearby.sum(), dtype=int),
        ("ground",),
        {},
        breaks=cuts,
        cache=cache,
    ):
        if points is vertices:
            fixed = np.vstack((fixed, triangles))
        else:
            yield points, triangles
    if len(fixed):
        yield vertices, fixed


def _contact_coverage(exposure):
    """Loose aggregate collects in patches on both sides of the same edge."""
    return exposure * exposure * (3 - 2 * exposure)


def shoulder_weights(distance, exposure):
    width = 0.72 + (SHOULDER_WIDTH_M - 0.72) * exposure
    aggregate = _contact_coverage(exposure)
    return (aggregate * np.clip(1 - distance / width, 0, 1)).astype("f4")


def pavement_margin_weights(distance, exposure):
    width = 0.07 + (PAVEMENT_MARGIN_M - 0.07) * exposure
    fade = np.clip(1 - distance / width, 0, 1)
    return (_contact_coverage(exposure) * fade**2 * (3 - 2 * fade)).astype("f4")
