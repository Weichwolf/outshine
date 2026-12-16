"""Share a service grid between photovoltaic tables and air-conditioning units."""

import numpy as np
import shapely

from ._rectangle import minimum_rectangle
from .facade_geometry import members
from .facade_site import RESIDENTIAL
from .roof_access import draw_stair_head, draw_walk_pads, service_rows

MODULE_M = 1.78
HALF_DEPTH_M = 1.08
GAP_M = 0.04
AISLE_M = 0.75
HALF_RUN_M = (3 * MODULE_M + 2 * GAP_M) / 2


def _stations(lo, hi, span, aisle):
    count = int((hi - lo + aisle) // (span + aisle))
    return (lo + hi) / 2 + (np.arange(count) - (count - 1) / 2) * (span + aisle)


def table_sites(bed):
    """Align with the roof, keeping whole tables clear of courts and notches."""
    # Resolve equal-area orientations in roof-local coordinates. Keep the
    # original polygon for all clearance tests.
    points = shapely.get_coordinates(bed)
    local = np.round(points - points.min(axis=0), 6)
    if np.any(np.ptp(local, axis=0) < 2 * HALF_DEPTH_M):
        return np.empty((0, 2)), np.empty((0, 2)), np.eye(2)
    rect = shapely.get_coordinates(minimum_rectangle(shapely.MultiPoint(local), local))
    edges = np.diff(rect, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    index = lengths.argmax()
    x, y = edges[index] / lengths[index]
    axes = np.array([[x, y], [-y, x]])
    if axes[0, np.abs(axes[0]).argmax()] < 0:
        axes = -axes
    layouts = (
        _layout(bed, direction) for direction in (axes, np.array([axes[1], -axes[0]]))
    )
    return max(
        layouts, key=lambda plan: (3 * len(plan[0]) + len(plan[1]), len(plan[0]))
    )


def _layout(bed, axes):
    points = shapely.get_coordinates(bed) @ axes.T
    (west, south), (east, north) = points.min(axis=0), points.max(axis=0)
    along = _stations(west, east, 2 * HALF_RUN_M, 0.9)
    across = _stations(south, north, 2 * HALF_DEPTH_M + GAP_M, AISLE_M)
    centres = np.stack(np.meshgrid(along, across), axis=-1).reshape(-1, 2) @ axes

    def fits(sites, half_run):
        corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) * [
            half_run,
            HALF_DEPTH_M + GAP_M / 2,
        ]
        return shapely.covers(bed, shapely.polygons(sites[:, None, :] + corners @ axes))

    full = fits(centres, HALF_RUN_M)
    # Short rows share the aisle grid but cannot host the access bay.
    ends = np.empty((0, 2))
    if full.any() and not full.all():
        candidates = _pairs(centres[~full], axes)
        ends = candidates[fits(candidates, MODULE_M / 2)]
    return centres[full], ends, axes


def _pairs(centres, axes):
    offsets = np.arange(-1, 2)[:, None] * (MODULE_M + GAP_M) * axes[0]
    return (centres[:, None, :] + offsets).reshape(-1, 2)


def _solar_field(sites, axes, centre, seed, partial):
    """Group opposing pairs in banks, leaving cross aisles on large decks."""
    if len(sites) < 4:
        return sites
    along, across = ((sites - centre) @ axes.T).T
    rows = np.round(across, 4)
    if partial:
        bands = rows if np.ptp(rows) else np.round(along, 4)
        direction = 1 if seed & 16 else -1
        order = np.unique(bands)[::direction]
        # Reserve a strip of free deck without reducing large roofs to one row.
        count = len(order) - (seed >> 5) % (1 + len(order) * 2 // 3)
        keep = np.isin(bands, order[:count])
        sites, along, rows = sites[keep], along[keep], rows[keep]

    # Break long runs at a module pair and deep fields at a whole row.
    def aisles(values, bank):
        stations, index = np.unique(values, return_inverse=True)
        groups = (len(stations) + bank) // (bank + 1)
        cuts = np.arange(1, groups) * len(stations) // groups
        return np.isin(index, cuts)

    clear = aisles(np.round(along, 4), 9) | aisles(rows, 6)
    return sites[~clear] if not clear.all() else sites


def draw_roof_services(
    meshes,
    bed,
    deck,
    tags,
    workplace,
    *,
    seed=None,
    latitude=None,
    above=True,
    walkable=None,
):
    if bed.is_empty:
        return
    cooling = tags.get("air_conditioning")
    solar = tags.get("solar")
    panels = solar != "no" and (
        solar is not None or seed is None or workplace or seed % 4 != 0
    )
    mechanical = cooling == "yes" or (
        cooling is None and (workplace or (seed is not None and seed % 3 == 0))
    )
    if not panels and not mechanical:
        return
    stairs = (
        panels
        and not mechanical
        and not workplace
        and tags.get("building") in RESIDENTIAL | {None, "yes"}
        and tags.get("render_height", 0) >= 6.4
    )
    if not above and not stairs:
        return
    centres, ends, axes = table_sites(bed)
    if not len(centres):
        return

    core = np.linalg.norm(centres - centres.mean(axis=0), axis=1).argmin()
    stairs = stairs and len(centres) > 1
    direction = axes
    if stairs:
        # Keep the taller volume on the poleward edge of the array.
        if latitude:
            core = (centres[:, 1] * np.sign(latitude)).argmax()
        inward = centres.mean(axis=0) - centres[core]
        direction = -axes if inward @ axes[0] < -1e-6 else axes
        draw_stair_head(meshes, centres[core], direction, deck)
    if not above:
        return
    centre = centres[core]
    remaining = np.delete(centres, core, axis=0)
    shared = mechanical and not (len(remaining) or len(ends)) and solar == "yes"
    access = None
    if not stairs:
        hatch = -2.19 if shared else -1.75
        draw_access(meshes, centre + hatch * axes[0], axes, deck, shared)
        obstacles = shapely.box(hatch - 0.51, -0.66, hatch + 0.50, 0.66)
        landing = shapely.Point(hatch + (0.92 if shared else 1.06), 0)
        if mechanical:
            fans = 2 if not shared and (workplace or len(centres) > 3) else 1
            x = -0.30 if shared else 1.18
            half = 0.52 * fans + 0.01
            draw_condenser(meshes, centre + x * axes[0], axes, deck, fans, half)
            obstacles = obstacles.union(shapely.box(x - half, -0.56, x + half, 0.56))
        access = obstacles, landing
    if panels:
        pairs = [_pairs(remaining, axes), ends]
        if not stairs and (not mechanical or shared):
            end = centre + (HALF_RUN_M - MODULE_M / 2) * axes[0]
            pairs.append(end[None, :])
        sites = np.concatenate(pairs)
        sites = _solar_field(
            sites,
            axes,
            centre,
            seed,
            solar is None and not workplace and seed is not None,
        )
        if len(sites):
            served, pads = service_rows(
                bed if walkable is None else walkable,
                centre,
                direction,
                sites,
                MODULE_M,
                HALF_DEPTH_M + GAP_M / 2,
                AISLE_M,
                access=access,
            )
            sites = sites[served]
            draw_walk_pads(meshes, centre, direction, deck, pads, MODULE_M)
            if len(sites):
                draw_solar_tables(meshes, sites, axes, deck)


def draw_access(meshes, origin, axes, deck, shared):
    """A closed, hinged roof hatch with a clear landing on its latch side."""
    def box(material, x, y, bottom, top):
        points, faces = members([x], [y], bottom, top)
        points[:, :2] = points[:, :2] @ axes + origin
        points[:, 2] += deck
        meshes.add(material, points, faces)

    box("roof", [-0.45, 0.45], [-0.61, 0.61], 0, 0.28)
    box("painted iron", [-0.50, 0.50], [-0.66, 0.66], 0.28, 0.36)
    for y in (-0.44, 0.44):
        box("frame", [-0.51, -0.36], [y - 0.05, y + 0.05], 0.36, 0.40)
    for y in (-0.15, 0.15):
        box("frame", [0.37, 0.41], [y - 0.02, y + 0.02], 0.36, 0.44)
    box("frame", [0.37, 0.41], [-0.17, 0.17], 0.44, 0.47)
    for y in (-0.72, 0, 0.72):
        box(
            "roof terrace",
            [0.52, 1.32 if shared else 1.60],
            [y - 0.35, y + 0.35],
            0,
            0.05,
        )


def draw_condenser(meshes, centre, axes, deck, fans, half):
    """Seat a compact or twin-fan package on two rails."""
    def emit(material, points, faces):
        points[:, :2] = points[:, :2] @ axes + centre
        points[:, 2] += deck
        meshes.add(material, points, faces)

    top = 0.83 if fans == 1 else 1.05
    rails = np.array([-1, 1])[:, None] * (half - 0.20) + [-0.07, 0.07]
    emit("frame", *members(rails, [[-0.55, 0.55]], 0, 0.15))
    emit("street trim", *members([[-half, half]], [[-0.52, 0.52]], 0.15, top))
    grille = [[-half + 0.07, half - 0.07]]
    emit("roof", *members(grille, [[-0.54, -0.52], [0.52, 0.54]], 0.25, top - 0.11))
    for z in np.arange(0.30, top - 0.13, 0.09):
        emit("frame", *members(grille, [[-0.56, -0.54], [0.54, 0.56]], z, z + 0.025))
    angles = np.arange(16) * (2 * np.pi / 16)
    ring = np.column_stack((np.cos(angles), np.sin(angles))) * 0.41
    indices = np.arange(len(ring))
    faces = np.column_stack(
        (indices, np.roll(indices, -1), np.full(len(ring), len(ring)))
    )
    for x in (np.arange(fans) - (fans - 1) / 2) * 1.04:
        disk = np.vstack((ring, [0, 0])) + [x, 0]
        emit("roof", np.column_stack((disk, np.full(len(disk), top + 0.003))), faces)
        spans = (np.arange(-3, 4) * 0.10 + x)[:, None] + [-0.012, 0.012]
        emit("street trim", *members(spans, [[-0.43, 0.43]], top, top + 0.03))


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

    modules = np.array([[-MODULE_M / 2, MODULE_M / 2]])
    feet = (modules[0] + [0.28, -0.28])[:, None] + [-0.04, 0.04]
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
