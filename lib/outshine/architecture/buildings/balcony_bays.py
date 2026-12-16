"""Stack glazed balcony doors and guarded decks on clear residential bays."""

from dataclasses import replace
from functools import lru_cache
from zlib import crc32

import numpy as np

from .balconies import BalconyPlan, balcony_plates, balcony_surface
from .balcony_infill import guard_cladding, without_front
from .balcony_planters import planter_parts
from .balcony_seating import seating
from .facade_site import solar_exposure
from .guards import MAX_SPACING_M, POST_M
from .interiors import FINISHED_FLOOR_M

UPSTAND_M = 0.38
RAIL_M = 0.05


def balcony_columns(site, a, axis, normal, pitch, scale, min_pixels):
    columns = len(scale)
    if pitch < 2.7 or columns < 3:
        return {}
    plan = BalconyPlan(min(pitch - 0.36, 3.2), back_m=0.18)
    stride = 3 + site.seed % 2
    bays = {}
    for col in range((site.seed >> 4) % min(stride, columns), columns, stride):
        centre = (col + 0.5) * pitch
        if scale[col] * plan.depth_m < min_pixels or (
            site.entrance is not None
            and abs(site.entrance - centre) < plan.width_m / 2 + 1.2
        ):
            continue
        ends = a + np.outer(
            centre + np.array([-1, 1]) * (plan.width_m / 2 + plan.depth_m), axis
        )
        if site.clear_projection(ends, normal, plan.depth_m):
            bays[col] = plan
    return bays


def door_opening(centre, height):
    return centre - 1.05, FINISHED_FLOOR_M, centre + 1.05, min(2.35, height - 0.25)


@lru_cache(maxsize=64)
def deck_parts(plan):
    surface = balcony_surface(plan)
    points = surface["vertices"][:, [0, 2, 1]]
    points[:, 2] *= -1
    return points, tuple(surface["faces"][surface["roles"] == role] for role in (0, 1))


@lru_cache(maxsize=64)
def picket_guard(plan):
    """One reusable three-sided railing above a low solid upstand."""
    from .facade import members

    half = (plan.width_m - plan.guard_m) / 2
    front = plan.depth_m - plan.guard_m / 2
    top = plan.guard_height_m
    rail = RAIL_M
    post = POST_M
    lower = UPSTAND_M
    vertices, triangles = [], []

    def run(start, end, depth, side=False):
        count = int(np.ceil((end - start) / MAX_SPACING_M))
        centres = np.linspace(start, end, count + 1)
        if side:
            centres = centres[1:-1]
        bars = centres[:, None] + np.array([-post, post]) / 2
        for spans, rise, thickness in (
            (bars, [lower, top - rail], post),
            (
                [[start, end - rail / 2]]
                if side
                else [[start - rail / 2, end + rail / 2]],
                [top - rail, top],
                rail,
            ),
        ):
            points, faces = members(
                spans, [rise], depth - thickness / 2, depth + thickness / 2
            )
            if side:
                points = points[:, [2, 1, 0]]
                faces = faces[:, ::-1]
            triangles.append(faces + sum(map(len, vertices)))
            vertices.append(points)

    run(-half, half, front)
    for edge in (-half, half):
        run(0, front, edge, side=True)
    return (
        replace(plan, guard_height_m=lower),
        np.vstack(vertices),
        np.vstack(triangles),
    )


def _edge_band(plan, low, high):
    from .facade import face_grid

    half = plan.width_m / 2
    rim = np.array([[-half, 0], [-half, plan.depth_m], [half, plan.depth_m], [half, 0]])
    edges = np.stack((rim[:-1], rim[1:]), axis=1)
    panels = edges[:, [0, 1, 1, 0]].reshape(-1, 2)
    return np.column_stack(
        (panels[:, 0], np.tile([low, low, high, high], 3), panels[:, 1])
    ), face_grid(3)


@lru_cache(maxsize=64)
def _plate_parts(plan, open_guard):
    base = replace(plan, guard_height_m=UPSTAND_M) if open_guard else plan
    plates = balcony_plates(base)
    points = plates["vertices"][:, [0, 2, 1]]
    points[:, 2] *= -1
    parts = []
    for role, material in enumerate(("street trim", "wall")):
        faces = plates["faces"][plates["roles"] == role]
        if role == 1 and not open_guard:
            faces = without_front(points, faces, plan.depth_m)
        used, indices = np.unique(faces, return_inverse=True)
        parts.append((material, points[used], indices.reshape(-1, 3)))
    parts.append(("street trim", *_edge_band(plan, -plan.slab_m, 0)))
    if open_guard:
        # Fold projected picket area into the handrail when the bars are subpixel.
        span = plan.width_m - plan.guard_m
        posts = np.ceil(span / MAX_SPACING_M) + 1
        height = plan.guard_height_m
        coverage = RAIL_M + (height - RAIL_M - UPSTAND_M) * posts * POST_M / span
        parts.append(("painted iron", *_edge_band(plan, height - coverage, height)))
    return tuple(parts)


@lru_cache(maxsize=64)
def _flat_door(pitch, height):
    from .facade import face_grid, rectangles

    left, sill, right, head = door_opening(pitch / 2, height)
    edges = rectangles([[0, left], [right, pitch]], [[0, height]])
    bands = rectangles([[left, right]], [[0, sill], [head, height]])
    pane = rectangles([[left, right]], [[sill, head]])

    def surface(quads):
        xy = quads.reshape(-1, 2)
        return np.column_stack((xy, np.zeros(len(xy)))), face_grid(len(quads))

    return surface(np.vstack((edges, bands))), surface(pane)


def _draw_plates(
    meshes, plan, repeat, a, axis, normal, bottom, wall, open_guard, cladding
):
    from .facade import placed

    pitch, height = repeat.cell_size_m
    panel, glass = _flat_door(pitch, height)
    centre = a + axis * (pitch / 2)
    floors = np.arange(repeat.rows)[:, None, None] * [0, height, 0]

    def stack(material, vertices, faces, origin):
        points = (vertices + floors).reshape(-1, 3)
        indices = faces + np.arange(repeat.rows)[:, None, None] * len(vertices)
        placed(
            meshes,
            material,
            points,
            indices.reshape(-1, 3),
            origin,
            axis,
            normal,
            bottom,
        )

    stack(wall, *panel, a)
    stack("glass", *glass, a)
    for material, vertices, faces in (*_plate_parts(plan, open_guard), *cladding):
        stack(wall if material == "wall" else material, vertices, faces, centre)


@lru_cache(maxsize=64)
def privacy_screen(plan, height, side):
    """Vertical fins inside the guard, spanning between stacked slabs."""
    from .facade import members

    outer = plan.width_m / 2 - plan.guard_m - 0.025
    inner = outer - 0.085
    if inner <= door_opening(0, height)[2]:
        return None
    reach = plan.depth_m - plan.guard_m - 0.08
    centres = np.linspace(0.10, reach, 8)
    fins = centres[:, None] + [-0.035, 0.035]
    points, faces = members(
        fins, [[0, height - plan.slab_m]], *sorted((side * inner, side * outer))
    )
    return points[:, [2, 1, 0]], faces[:, ::-1]


@lru_cache(maxsize=128)
def balcony_blind(plan, height, drop, stripe):
    """Hang a weighted exterior roller blind from the slab above the rail."""
    from .facade import members

    soffit = height - plan.slab_m
    roll = soffit - 0.11
    half = plan.width_m / 2 - 0.24
    if roll < 2.1 or half <= 0:
        return ()
    front = plan.depth_m - 0.065
    case = members([[-half, half]], [[roll, soffit]], front - 0.055, front + 0.055)
    parts = [("painted iron", *case)]
    edge = roll - (roll - max(1.95, plan.guard_height_m + 0.75)) * drop
    if roll - edge > 0.06:
        from .facade import face_grid, rectangles

        width = half - 0.03
        count = max(1, round(2 * width / 0.32))
        breaks = np.linspace(-width, width, count + 1)
        bands = breaks[:-1, None] + (2 * width / count) * np.array([0.35, 0.65])
        gaps = np.r_[-width, bands.ravel(), width].reshape(-1, 2)
        for fabric, spans in (("awning canvas", gaps), (stripe, bands)):
            cloth = rectangles(spans, [[edge, roll]]).reshape(-1, 2)
            points = np.column_stack((cloth, np.full(len(cloth), front)))
            parts.append((fabric, points, face_grid(len(spans))))
        bar = members(
            [[-half + 0.02, half - 0.02]],
            [[edge - 0.04, edge]],
            front - 0.018,
            front + 0.018,
        )
        parts.append(("painted iron", *bar))
    return tuple(parts)


@lru_cache(maxsize=64)
def balcony_shade(plan, height):
    """Cantilever a timber sunbreak above the last uncovered glazed door."""
    from .sunshades import timber_pergola

    bearing = min(height - 0.30, 2.80)
    if bearing - 0.12 < door_opening(0, height)[3] + 0.10:
        return ()
    half = plan.width_m / 2
    supports = np.array([-1, 1])[:, None] * (half - 0.22) + [-0.04, 0.04]
    return timber_pergola(half, plan.depth_m, bearing, supports)


def draw_doors(meshes, repeat, glazing, a, axis, normal, bottom, wall, *, recess):
    """Share the glazed threshold and frame across balcony and terrace bays."""
    from outshine.materials.palette import WINDOW_GLAZING

    from .facade import placed
    from .street_facade import opening_parts

    pitch, height = repeat.cell_size_m
    panel, pane = _flat_door(pitch, height)
    opening = door_opening(pitch / 2, height)
    for row in range(repeat.rows):
        floor = bottom + row * height
        placed(meshes, wall, *panel, a, axis, normal, floor)
        if not recess:
            placed(meshes, "glass", *pane, a, axis, normal, floor)
            continue
        glass = WINDOW_GLAZING if glazing is not None and glazing[0, row] else "glass"
        for material, vertices, faces in opening_parts(
            opening, glass, True, recess=recess
        ):
            placed(meshes, material, vertices, faces, a, axis, normal, floor)


def draw_stack(
    meshes,
    plan,
    repeat,
    glazing,
    a,
    axis,
    normal,
    bottom,
    wall,
    *,
    detailed,
    screen_side,
    site,
    column,
):
    from .facade import placed

    pitch, height = repeat.cell_size_m
    open_guard = repeat.opening_width < repeat.opening_height
    centre = a + axis * (pitch / 2)
    if open_guard:
        upper_floor = bottom + (repeat.rows - 1) * height
        for material, points, faces in balcony_shade(plan, height):
            placed(meshes, material, points, faces, centre, axis, normal, upper_floor)
    cladding = () if open_guard else tuple(guard_cladding(plan, site.seed, detailed))
    if not detailed:
        _draw_plates(
            meshes,
            plan,
            repeat,
            a,
            axis,
            normal,
            bottom,
            wall,
            open_guard,
            cladding,
        )
        return
    draw_doors(
        meshes, repeat, glazing, a, axis, normal, bottom, wall, recess=plan.back_m
    )
    base = plan
    if open_guard:
        base, bars, indices = picket_guard(plan)
    deck, (slab, guard) = deck_parts(base)
    if not open_guard:
        guard = without_front(deck, guard, plan.depth_m)
    screen = privacy_screen(plan, height, screen_side) if repeat.rows > 1 else None
    blinds = (
        repeat.rows > 1
        and site.latitude is not None
        and solar_exposure(site.latitude, normal) >= 0.5
    )
    for row in range(repeat.rows):
        floor = bottom + row * height
        if blinds and row + 1 < repeat.rows:
            identity = crc32(
                f"blind/{site.seed}/{column}/{row}/{np.arctan2(*normal):.3f}".encode()
            )
            drop = (0, 0, 0.35, 0.65, 1.0)[identity % 5]
            stripe = "pine canvas" if site.seed & 1 else "ochre canvas"
            for material, points, faces in balcony_blind(plan, height, drop, stripe):
                placed(meshes, material, points, faces, centre, axis, normal, floor)
        placed(meshes, "street trim", deck, slab, centre, axis, normal, floor)
        placed(meshes, wall, deck, guard, centre, axis, normal, floor)
        for material, points, faces in cladding:
            placed(
                meshes,
                wall if material == "wall" else material,
                points,
                faces,
                centre,
                axis,
                normal,
                floor,
            )
        if screen is not None and row + 1 < repeat.rows:
            placed(meshes, "timber louvre", *screen, centre, axis, normal, floor)
        if open_guard:
            placed(meshes, "painted iron", bars, indices, centre, axis, normal, floor)
        for material, points, faces in seating(plan, site.seed, column, row, normal):
            placed(meshes, material, points, faces, centre, axis, normal, floor)
        for material, points, faces in planter_parts(
            plan, site, column, row, normal, RAIL_M if open_guard else None
        ):
            placed(meshes, material, points, faces, centre, axis, normal, floor)
