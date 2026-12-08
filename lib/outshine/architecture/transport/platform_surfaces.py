import shapely

from outshine.geometry.mesh_buffers import boundary_edges, vertical_faces
from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import cut_terrain

from .bridge_junctions import patch_mesh

PROFILE_SPACING_M = 5.0
PLATFORM_NOSING_WIDTH_M = 0.16
PLATFORM_WARNING_WIDTH_M = 0.30


def draw_elevated_platform(meshes, platform, floor, *, openings=None):
    edge = shapely.union_all(platform.boarding_edges)
    outline = platform.footprint
    cuts = outline.intersection(openings) if openings is not None else None
    if cuts is not None and cuts.area > 1e-6:
        boundary = outline.difference(cuts).boundary
    else:
        cuts = None
        boundary = outline.boundary
    nosing = outline.intersection(
        edge.buffer(PLATFORM_NOSING_WIDTH_M, cap_style="flat"), grid_size=1e-6
    )
    warning = outline.intersection(
        edge.buffer(
            PLATFORM_NOSING_WIDTH_M + PLATFORM_WARNING_WIDTH_M, cap_style="flat"
        ),
        grid_size=1e-6,
    )
    finishes = (
        ("station terrazzo", outline.difference(warning, grid_size=1e-6)),
        ("platform tactile", warning.difference(nosing, grid_size=1e-6)),
        ("platform nosing", nosing),
    )
    for material, area in finishes:
        for part in polygons(area):
            if part.area <= 1e-6:
                continue
            top = patch_mesh(
                part,
                platform.heights,
                platform.origin,
                PROFILE_SPACING_M,
                breaks=platform.breaks,
            )
            vertices, faces = top.vertices, top.triangles
            if cuts is not None:
                vertices, faces = cut_terrain(vertices, faces, cuts)
            if not len(faces):
                continue
            meshes.add(material, vertices, faces)
            edges = vertices[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
            edges = boundary_edges(edges, boundary)
            lower = floor(edges[:, :, :2]) if callable(floor) else floor
            vertical_faces(meshes, "tunnel concrete", edges, lower)
