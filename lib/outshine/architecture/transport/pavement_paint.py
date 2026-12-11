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


def painted_carriageway(vertices, faces, sections, regions):
    vertices, faces = np.asarray(vertices), np.asarray(faces)
    ground = np.concatenate([np.arange(part.start, part.stop) for part in sections])
    triangles = vertices[faces[ground]]
    xy = triangles[..., :2]
    lo, hi = shapely.total_bounds(regions).reshape(2, 2)
    near = ((xy.min(axis=1) <= hi) & (xy.max(axis=1) >= lo)).all(axis=1)
    panels = shapely.polygons(xy[near])
    valid = shapely.area(panels) > 0
    if not valid.any():
        yield "road", vertices, faces
        return
    panels = panels[valid]
    panel, marking = shapely.STRtree(regions).query(panels, "intersects")
    order = np.argsort(panel, kind="stable")
    panel, marking = panel[order], marking[order]
    hits, starts, counts = np.unique(panel, return_index=True, return_counts=True)
    regions = np.asarray(regions)
    masks = regions[marking[starts]]
    for i in np.flatnonzero(counts > 1):
        masks[i] = shapely.union_all(
            regions[marking[starts[i] : starts[i] + counts[i]]]
        )
    paint = shapely.intersection(panels[hits], masks)
    covered = shapely.area(paint) > 0
    if not covered.any():
        yield "road", vertices, faces
        return
    hits, paint = hits[covered], paint[covered]
    rows = ground[near][valid][hits]
    source = vertices[faces[rows]]
    untouched = np.ones(len(faces), dtype=bool)
    untouched[rows] = False
    if untouched.any():
        yield "road", vertices, faces[untouched]
    for material, cells in (
        ("road", shapely.difference(panels[hits], masks[covered])),
        ("pavement paint", paint),
    ):
        pieces, parents = shapely.get_parts(cells, return_index=True)
        areal = shapely.get_type_id(pieces) == shapely.GeometryType.POLYGON
        if areal.any():
            yield material, *project_triangles(pieces[areal], source[parents[areal]])
