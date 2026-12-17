"""Project pavement finishes onto the emitted driving and walking surfaces."""

import numpy as np
import shapely

from outshine.geometry.triangle_projection import project_triangles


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
    cells = shapely.intersection(index.geometries[surface], np.asarray(regions)[paint])
    vertices, faces = project_triangles(cells, triangles[surface])
    if len(faces):
        vertices[:, 2] += offset_m
        meshes.add(material, vertices, faces)


def draw_projected_paint(meshes, regions, vertices, faces, *, offset_m=0.008):
    draw_pavement_finish(
        meshes, regions, vertices, faces, material="pavement paint", offset_m=offset_m
    )


def painted_carriageway(vertices, faces, sections, regions, tram_panels=()):
    if tram_panels:
        ground = np.zeros(len(faces), dtype=bool)
        for part in sections:
            ground[part] = True
        faces = np.asarray(faces)
        if not ground.all():
            yield "road", vertices, faces[~ground]
        for material, points, cells in surface_inlays(
            vertices,
            faces[ground],
            (slice(0, ground.sum()),),
            tram_panels,
            "road",
            "tram slab",
        ):
            if len(regions):
                yield from surface_inlays(
                    points,
                    cells,
                    (slice(0, len(cells)),),
                    regions,
                    material,
                    "pavement paint",
                )
            else:
                yield material, points, cells
        return
    yield from surface_inlays(
        vertices, faces, sections, regions, "road", "pavement paint"
    )


def surface_inlays(vertices, faces, sections, regions, base, finish):
    """Split the finish on the original triangle planes without adding a layer."""
    vertices, faces = np.asarray(vertices), np.asarray(faces)
    ground = np.concatenate([np.arange(part.start, part.stop) for part in sections])
    triangles = vertices[faces[ground]]
    xy = triangles[..., :2]
    lo, hi = shapely.total_bounds(regions).reshape(2, 2)
    near = ((xy.min(axis=1) <= hi) & (xy.max(axis=1) >= lo)).all(axis=1)
    panels = shapely.polygons(xy[near])
    valid = shapely.area(panels) > 0
    if not valid.any():
        yield base, vertices, faces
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
        yield base, vertices, faces
        return
    hits, paint = hits[covered], paint[covered]
    rows = ground[near][valid][hits]
    source = vertices[faces[rows]]
    untouched = np.ones(len(faces), dtype=bool)
    untouched[rows] = False
    if untouched.any():
        yield base, vertices, faces[untouched]
    for material, cells in (
        (base, shapely.difference(panels[hits], masks[covered])),
        (finish, paint),
    ):
        points, indices = project_triangles(cells, source)
        if len(indices):
            yield material, points, indices
