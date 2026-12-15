"""Share a service grid between photovoltaic tables and air-conditioning units."""

import numpy as np
import shapely

from ._rectangle import minimum_rectangle
from .building_colours import building_seed
from .facade import members

MODULE_M = 1.78
HALF_DEPTH_M = 1.08
GAP_M = 0.04
HALF_RUN_M = (3 * MODULE_M + 2 * GAP_M) / 2


def _stations(lo, hi, span, aisle):
    count = int((hi - lo + aisle) // (span + aisle))
    return (lo + hi) / 2 + (np.arange(count) - (count - 1) / 2) * (span + aisle)


def table_sites(bed):
    """Align with the roof, keeping whole tables clear of courts and notches."""
    rect = shapely.get_coordinates(minimum_rectangle(bed))
    edges = np.diff(rect, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    index = lengths.argmax()
    x, y = edges[index] / lengths[index]
    axes = np.array([[x, y], [-y, x]])
    points = shapely.get_coordinates(bed) @ axes.T
    (west, south), (east, north) = points.min(axis=0), points.max(axis=0)
    along = _stations(west, east, 2 * HALF_RUN_M, 0.9)
    across = _stations(south, north, 2 * HALF_DEPTH_M + GAP_M, 0.75)
    centres = np.stack(np.meshgrid(along, across), axis=-1).reshape(-1, 2) @ axes
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) * [
        HALF_RUN_M,
        HALF_DEPTH_M + GAP_M / 2,
    ]
    tables = shapely.polygons(centres[:, None, :] + corners @ axes)
    return centres[shapely.covers(bed, tables)], axes


def draw_roof_services(meshes, bed, deck, tags, workplace):
    if bed.is_empty:
        return
    seed = building_seed(tags, None, None)
    cooling = tags.get("air_conditioning")
    solar = tags.get("solar")
    panels = solar != "no" and (solar is not None or seed is None or seed % 4 != 0)
    mechanical = cooling == "yes" or (
        cooling is None and (workplace or (seed is not None and seed % 3 == 0))
    )
    if not panels and not mechanical:
        return
    centres, axes = table_sites(bed)
    if not len(centres):
        return

    if mechanical and (len(centres) > 1 or solar != "yes"):
        core = np.linalg.norm(centres - centres.mean(axis=0), axis=1).argmin()
        draw_condenser(meshes, centres[core], axes, deck)
        centres = np.delete(centres, core, axis=0)
    if panels and len(centres):
        draw_solar_tables(meshes, centres, axes, deck)


def draw_condenser(meshes, centre, axes, deck):
    """Seat a twin-fan package on two rails within one maintenance bay."""

    def emit(material, points, faces):
        points[:, :2] = points[:, :2] @ axes + centre
        points[:, 2] += deck
        meshes.add(material, points, faces)

    emit("frame", *members([[-0.82, -0.68], [0.68, 0.82]], [[-0.55, 0.55]], 0, 0.15))
    emit("street trim", *members([[-1.05, 1.05]], [[-0.52, 0.52]], 0.15, 1.05))
    emit("frame", *members([[-0.98, 0.98]], [[-0.54, -0.52], [0.52, 0.54]], 0.25, 0.94))
    angles = np.arange(16) * (2 * np.pi / 16)
    ring = np.column_stack((np.cos(angles), np.sin(angles))) * 0.41
    indices = np.arange(len(ring))
    faces = np.column_stack(
        (indices, np.roll(indices, -1), np.full(len(ring), len(ring)))
    )
    for x in (-0.52, 0.52):
        disk = np.vstack((ring, [0, 0])) + [x, 0]
        emit("frame", np.column_stack((disk, np.full(len(disk), 1.053))), faces)
        spans = (np.arange(-3, 4) * 0.10 + x)[:, None] + [-0.012, 0.012]
        emit("street trim", *members(spans, [[-0.43, 0.43]], 1.054, 1.08))


def draw_solar_tables(meshes, centres, axes, deck):
    def repeat(material, points, faces):
        points[:, :2] = points[:, :2] @ axes
        origins = np.column_stack((centres, np.full(len(centres), deck)))
        offsets = np.arange(len(centres))[:, None, None] * len(points)
        meshes.add(
            material,
            (origins[:, None, :] + points).reshape(-1, 3),
            (faces + offsets).reshape(-1, 3),
        )

    starts = np.arange(3) * (MODULE_M + GAP_M) - HALF_RUN_M
    modules = starts[:, None] + [0, MODULE_M]
    feet = (starts[:, None] + [0.28, MODULE_M - 0.28]).ravel()[:, None] + [-0.04, 0.04]
    for side in (-1, 1):

        def tilted(spans, levels, bottom, top, side=side):
            vertices, faces = members(spans, [levels], bottom, top)
            vertices[:, 2] += vertices[:, 1] * 0.15
            vertices[:, :2] *= side
            vertices[:, 1] -= side * (HALF_DEPTH_M + GAP_M / 2)
            return vertices, faces

        base, faces = tilted(feet, [0.065, HALF_DEPTH_M - 0.065], 0, 0.04)
        base.reshape(-1, 8, 3)[:, :4, 2] = 0
        repeat("frame", base, faces)
        repeat("frame", *tilted(modules, [0, HALF_DEPTH_M], 0.04, 0.075))
        repeat(
            "solar glass",
            *tilted(
                modules + [0.025, -0.025], [0.025, HALF_DEPTH_M - 0.025], 0.075, 0.081
            ),
        )
