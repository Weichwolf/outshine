"""Fit rigid tram conductors and their supports to a tunnel lining."""

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.mesh_buffers import boundary_edges, vertical_faces
from outshine.terrain.ground_surface import project_triangles

CONTACT_WIDTH_M = 0.074
BEAM_DEPTH_M = 0.078
PORTAL_INSET_M = 0.15
MAX_ANCHOR_SPAN_M = 4.0
PLATE_UNDERSIDE_M = 0.014
PLATE_EMBED_M = 0.003
FIXING_OVERLAP_M = 0.002


def permits_overhead(electrified):
    return electrified in (None, "", "yes", "contact_line")


def _shapes(axis):
    first = min(1.0, axis.length / 2)
    span = axis.length - 2 * first
    anchors = np.linspace(
        first, axis.length - first, int(np.ceil(span / MAX_ANCHOR_SPAN_M)) + 1
    )
    centres = shapely.get_coordinates(shapely.line_interpolate_point(axis, anchors))
    after = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, anchors + PORTAL_INSET_M)
    )
    before = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, anchors - PORTAL_INSET_M)
    )
    forward = after - before
    forward /= np.linalg.norm(forward, axis=1)[:, None]
    across = forward[:, ::-1] * [-1, 1]
    frames = np.stack((forward, across), axis=1)
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) / 2
    stalks = shapely.polygons(centres[:, None] + (corners * [0.056, 0.066]) @ frames)
    plates = shapely.polygons(centres[:, None] + (corners * [0.13, 0.16]) @ frames)
    beam = axis.buffer(CONTACT_WIDTH_M / 2, cap_style="flat", join_style="round")
    return beam, stalks, plates


def _solid(meshes, material, area, index, floor, low, high):
    parent = index.query(area, predicate="intersects")
    cells, owner = shapely.get_parts(
        shapely.intersection(index.geometries[parent], area), return_index=True
    )
    valid = shapely.area(cells) > 1e-12
    if not valid.any():
        return
    vertices, faces = project_triangles(cells[valid], floor[parent[owner[valid]]])
    bottom = vertices + [0, 0, low]
    top = vertices + [0, 0, high]
    edges = top[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
    rim = boundary_edges(edges, area.boundary)
    vertical_faces(meshes, material, rim, rim[:, :, 2] + (low - high))
    meshes.add(material, bottom, faces[:, ::-1])
    meshes.add(material, top, faces)


def draw_tram_overhead(meshes, bore, tracks, contact):
    ceiling = bore.clearance
    if not tracks or ceiling - PLATE_UNDERSIDE_M <= contact + BEAM_DEPTH_M:
        return
    first, last = bore.lining or bore.covered
    width = bore.points.shape[1]
    lined = (bore.faces.min(axis=1) // width >= first) & (
        bore.faces.max(axis=1) // width <= last
    )
    floor = bore.points.reshape(-1, 3)[bore.faces[lined]]
    facets = shapely.polygons(floor[..., :2])
    usable = shapely.area(facets) > 1e-12
    floor, facets = floor[usable], facets[usable]
    index = shapely.STRtree(facets)
    cover = shapely.union_all(facets)
    for track in tracks:
        for span in shapely.get_parts(track.intersection(cover)):
            if span.geom_type != "LineString" or span.length <= 4 * PORTAL_INSET_M:
                continue
            axis = substring(span, PORTAL_INSET_M, span.length - PORTAL_INSET_M)
            beam, stalks, plates = _shapes(axis)
            if not cover.covers(beam) or not shapely.covers(cover, plates).all():
                continue
            _solid(
                meshes,
                "conductor rail",
                beam,
                index,
                floor,
                contact,
                contact + BEAM_DEPTH_M,
            )
            _solid(
                meshes,
                "tunnel cast iron",
                shapely.union_all(stalks),
                index,
                floor,
                contact + BEAM_DEPTH_M - FIXING_OVERLAP_M,
                ceiling - PLATE_UNDERSIDE_M + FIXING_OVERLAP_M,
            )
            _solid(
                meshes,
                "painted bridge steel",
                shapely.union_all(plates),
                index,
                floor,
                ceiling - PLATE_UNDERSIDE_M,
                ceiling + PLATE_EMBED_M,
            )
