"""Project pavement finishes onto the emitted driving and walking surfaces."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import project_triangles


def draw_pavement_finish(meshes, regions, vertices, faces, *, material, offset_m):
    if len(regions) == 0 or len(faces) == 0:
        return
    triangles = vertices[faces]
    xy = triangles[..., :2]
    lo, hi = shapely.total_bounds(regions).reshape(2, 2)
    near = ((xy.min(axis=1) <= hi) & (xy.max(axis=1) >= lo)).all(axis=1)
    triangles = triangles[near]
    index = shapely.STRtree(shapely.polygons(xy[near]))
    paint, surface = index.query(regions, "intersects")
    cells, parents = shapely.get_parts(
        shapely.intersection(index.geometries[surface], np.asarray(regions)[paint]),
        return_index=True,
    )
    polygons = shapely.get_type_id(cells) == shapely.GeometryType.POLYGON
    if polygons.any():
        vertices, faces = project_triangles(
            cells[polygons], triangles[surface[parents[polygons]]]
        )
        vertices[:, 2] += offset_m
        meshes.add(material, vertices, faces)


def draw_projected_paint(meshes, regions, vertices, faces, *, offset_m=0.008):
    draw_pavement_finish(
        meshes, regions, vertices, faces, material="pavement paint", offset_m=offset_m
    )
