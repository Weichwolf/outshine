"""Choose façade geometry by projected size while preserving the opening layout."""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely
from shapely.affinity import translate

from outshine.architecture.buildings import balcony_bays
from outshine.architecture.buildings.building_colours import building_seed
from outshine.architecture.buildings.facades import FacadeRepeat
from outshine.architecture.buildings.recessed_facades import RecessPlan, recess_surface
from outshine.architecture.buildings.sliding_shutters import draw_shutters
from outshine.architecture.buildings.structures import (
    classify_structure,
    classify_structure_marker,
)
from outshine.architecture.buildings.sunshades import draw_sunshades
from outshine.materials.palette import WINDOW_GLAZING

OPENING_PIXELS = 1.5
RELIEF_M = 0.12
RELIEF_PIXELS = 1.2
BAY_PITCH_M = 3.4
MIN_WINDOW_WALL_M = 2.0
STOREY_PITCH_M = 3.2
MIN_UPPER_STOREY_M = 2.5
SILL_MARGIN_M = 0.075
FLASHING_DEPTH_M = 0.02
FLASHING_GAP_M = 0.02
SASH_WIDTH_M = 0.055
DIVIDED_WIDTH_M = 1.05


@dataclass(frozen=True)
class FacadeView:
    eye: tuple[float, float] = (0.0, 0.0)
    focal: float = 700.0
    elevation: float = 1.7


@dataclass(frozen=True, slots=True)
class WindowProportions:
    width: float = 0.42
    height: float = 0.55
    clerestory: bool = False
    workplace: str | None = None
    pier_spacing: int = 0

    @property
    def curtains(self):
        return not self.clerestory and self.workplace is None


PORTRAIT = WindowProportions(0.36, 0.64)
STANDARD = WindowProportions()
LANDSCAPE = WindowProportions(0.58, 0.52)
RIBBON = WindowProportions(0.76, 0.50)
SCHOOL = WindowProportions(0.72, 0.60, workplace="school")
OFFICE = WindowProportions(0.56, 0.58, workplace="office")
HALL = WindowProportions(0.80, 0.36, clerestory=True)
HALL_PITCH_M = 2 * BAY_PITCH_M

TOWER_BAYS = (
    WindowProportions(0.52, 0.73, pier_spacing=2),
    WindowProportions(0.77, 0.57, pier_spacing=3),
    WindowProportions(0.68, 0.69, pier_spacing=3),
)
TOWER_OFFICE = WindowProportions(0.78, 0.71, workplace="office", pier_spacing=2)


def clerestory_bounds(height):
    head = height - 0.72
    return head - np.minimum(2.4, height * HALL.height), head


def _hall_frontage(tags, footprint):
    use = tags.get("building")
    if tags.get("render_min_height") or str(tags.get("building:levels", 1)) not in (
        "1",
        "1.0",
    ):
        return False
    if use in ("warehouse", "industrial", "hangar", "sports_hall"):
        return True
    if (
        use not in (None, "yes")
        or footprint is None
        or any(tags.get(key) for key in ("amenity", "shop", "tourism", "office"))
    ):
        return False
    # Infer a single deep floor only where several structural bays fit both ways.
    height = tags.get("render_height")
    return (
        isinstance(height, (float, int))
        and 4 <= height < 2 * STOREY_PITCH_M
        and footprint.area >= 24 * HALL_PITCH_M**2
        and footprint.area > HALL_PITCH_M * footprint.length
    )


def has_window_bays(footprint, tags):
    """Decide occupancy on the mapped plan before clipping walls to a tile."""
    marker = classify_structure_marker(tags)
    if marker and marker.kind in {
        "chimney",
        "mast",
        "antenna",
        "communications_tower",
        "water_tower",
        "cooling_tower",
        "silo",
        "storage_tank",
        "power_mast",
        "wind_turbine",
        "tower",
        "canopy",
        "shelter",
    }:
        return False
    area = footprint.area
    if area <= 45:
        return False
    height = tags.get("render_height", 0) - tags.get("render_min_height", 0)
    if height < 4.5 * np.sqrt(area):
        return True
    # Slender plans need space for a central service bay and rooms on both sides.
    if footprint.buffer(-1.5 * BAY_PITCH_M).is_empty:
        return False
    return classify_structure(footprint, tags).kind not in {
        "mast",
        "tower",
        "tower_section",
    }


def window_proportions(tags, footprint=None, source=None):
    """Keep a single opening family on all wings of a mapped building."""
    use = tags.get("building")
    if tags.get("historic") not in (None, "no", False) or use in (
        "church",
        "cathedral",
    ):
        return PORTRAIT
    if use == "school" or tags.get("amenity") == "school":
        return SCHOOL
    height = tags.get("render_height", 0) - tags.get("render_min_height", 0)
    tower = height >= 12 * STOREY_PITCH_M
    if use == "office":
        return TOWER_OFFICE if tower else OFFICE
    if use == "commercial":
        return TOWER_BAYS[1] if tower else RIBBON
    if _hall_frontage(tags, footprint):
        return HALL
    centre = footprint.centroid.coords[0] if footprint is not None else None
    seed = building_seed(tags, centre, source)
    if tower and use in (None, "yes", "apartments", "residential", "hotel"):
        return TOWER_BAYS[(seed or 0) % len(TOWER_BAYS)]
    if seed is None:
        return STANDARD
    families = (PORTRAIT, STANDARD, LANDSCAPE, RIBBON)
    return families[seed % len(families)]


def facade_bands(width, height, columns, grounded, windows=STANDARD):
    floors = max(
        1, min(round(height / STOREY_PITCH_M), int(height / MIN_UPPER_STOREY_M))
    )
    rise = 0.0
    if grounded and floors > 1:
        rise = min(height / floors * 1.17, height - (floors - 1) * MIN_UPPER_STOREY_M)
        yield 0.0, FacadeRepeat(width, rise, columns, 1, windows.width, 0.62)
        floors -= 1
    yield (
        rise,
        FacadeRepeat(
            width, height - rise, columns, floors, windows.width, windows.height
        ),
    )


def opening_axes(repeat):
    sizes = repeat.cell_size_m
    return tuple(
        (np.arange(count)[:, None] + np.array([1 - fraction, 1 + fraction]) * 0.5)
        * size
        for count, fraction, size in zip(
            (repeat.columns, repeat.rows),
            (repeat.opening_width, repeat.opening_height),
            sizes,
            strict=True,
        )
    )


def rectangles(horizontal, vertical):
    intervals = np.concatenate(
        (
            np.repeat(horizontal, len(vertical), axis=0),
            np.tile(vertical, (len(horizontal), 1)),
        ),
        axis=1,
    )
    return intervals[:, [[0, 2], [1, 2], [1, 3], [0, 3]]]


def face_grid(count):
    return (np.arange(count)[:, None, None] * 4 + [[0, 1, 2], [0, 2, 3]]).reshape(-1, 3)


def flat_bays(repeat):
    u, v = opening_axes(repeat)
    piers = np.column_stack((np.r_[0, u[:, 1]], np.r_[u[:, 0], repeat.width_m]))
    spandrels = np.column_stack((np.r_[0, v[:, 1]], np.r_[v[:, 0], repeat.height_m]))
    wall = np.concatenate(
        (rectangles(piers, v), rectangles([[0, repeat.width_m]], spandrels))
    )
    for material, quads in (("wall", wall), ("glass", rectangles(u, v))):
        xy = quads.reshape(-1, 2)
        yield material, np.column_stack((xy, np.zeros(len(xy)))), face_grid(len(quads))


def members(u, v, setback, projection):
    corners = rectangles(u, v)
    planes = (
        np.broadcast_to([setback, projection], (len(corners), 4, 2))
        .transpose(0, 2, 1)
        .reshape(-1, 8, 1)
    )
    points = np.concatenate((np.tile(corners, (1, 2, 1)), planes), axis=2)
    quads = [
        [3, 2, 1, 0],
        [4, 5, 6, 7],
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [3, 0, 4, 7],
    ]
    signs = np.asarray(quads)[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    faces = np.arange(len(points))[:, None, None] * 8 + signs
    return points.reshape(-1, 3), faces.reshape(-1, 3)


def pane_dividers(width):
    panes = max(2, round(width / 0.9))
    return width * np.arange(1, panes) / panes


def flat_sashes(points, projected, repeat):
    """Retain one front face per mullion while its width affects pixel coverage."""
    width = repeat.cell_size_m[0] * repeat.opening_width
    if width <= DIVIDED_WIDTH_M:
        return None
    panes = points.reshape(-1, 4, 3)[projected * SASH_WIDTH_M >= 1 / 3]
    if not len(panes):
        return None
    divisions = pane_dividers(width)
    bars = np.repeat(panes, len(divisions), axis=0)
    mid = bars[:, :1, 0] + np.tile(divisions, len(panes))[:, None]
    bars[:, :, 0] = mid + np.array([-0.5, 0.5, 0.5, -0.5]) * SASH_WIDTH_M
    bars[:, :, 2] = RecessPlan(repeat).front_step_m
    return bars.reshape(-1, 3), face_grid(len(bars))


def detailed_bays(repeat, glazing=None):
    plan = RecessPlan(repeat)
    surface = recess_surface(plan)
    roles = surface["roles"]
    materials = [
        (name, roles == role) for role, name in enumerate(("wall", "glass", "frame"))
    ]
    if glazing is not None:
        cells = surface["cells"].T
        transparent = (roles == 1) & glazing[tuple(cells)]
        materials[1] = ("glass", (roles == 1) & ~transparent)
        materials.append((WINDOW_GLAZING, transparent))
    for name, mask in materials:
        faces = surface["faces"][mask]
        if not len(faces):
            continue
        used, inverse = np.unique(faces, return_inverse=True)
        yield name, surface["vertices"][used], inverse.reshape(-1, 3)
    u, v = opening_axes(repeat)
    ledge = v[:, :1] + [-SILL_MARGIN_M, 0.0]
    yield (
        "window sill",
        *members(u + [-SILL_MARGIN_M, SILL_MARGIN_M], ledge, -0.025, RELIEF_M),
    )
    width = u[0, 1] - u[0, 0]
    if width > DIVIDED_WIDTH_M:
        centres = u[:, :1] + pane_dividers(width)
        sash = centres.reshape(-1, 1) + np.array([-0.5, 0.5]) * SASH_WIDTH_M
        yield (
            "frame",
            *members(
                sash, v + [plan.frame_m[1], -plan.frame_m[1]], -plan.depth_m, -0.07
            ),
        )


def wall_panel(meshes, a, b, bottom, top, material):
    meshes.add(
        material,
        np.column_stack(([a, b, b, a], [bottom, bottom, top, top])),
        ((0, 1, 2), (0, 2, 3)),
    )


def placed(meshes, material, vertices, faces, a, axis, normal, bottom):
    u, v, n = vertices.T
    xy = a + u[:, None] * axis + n[:, None] * normal
    meshes.add(material, np.column_stack((xy, bottom + v)), faces)


def clipped_wall(visible, holes):
    area = visible.difference(shapely.union_all(holes)) if holes else visible
    triangles = shapely.orient_polygons(
        shapely.get_parts(shapely.constrained_delaunay_triangles(area))
    )
    points = shapely.get_coordinates(triangles).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
    return np.column_stack((points, np.zeros(len(points)))), np.arange(
        len(points)
    ).reshape(-1, 3)


def sill_depths(clear, left, right, sill, head):
    """Keep a folded sill above lower roofs where the full ledge would collide."""

    def fits(depth):
        return shapely.covers(
            clear,
            shapely.box(
                left - SILL_MARGIN_M, sill - depth, right + SILL_MARGIN_M, head
            ),
        )

    full = fits(SILL_MARGIN_M)
    depths = np.where(full, SILL_MARGIN_M, 0.0)
    if not full.all():
        depths[~full & fits(FLASHING_DEPTH_M + FLASHING_GAP_M)] = FLASHING_DEPTH_M
    return depths


def intact_windows(visible, repeat, start, rise):
    u, v = opening_axes(repeat)
    quads = rectangles(u + start, v + rise)
    x0, z0 = quads[:, 0].T
    x1, z1 = quads[:, 2].T
    depths = sill_depths(visible, x0, x1, z0, z1)
    intact = depths > 0
    holes = shapely.box(x0[intact], z0[intact], x1[intact], z1[intact])
    return intact, quads[intact], holes, depths[intact]


def opening_area(face, buried, bottom):
    if buried is None or buried.is_empty:
        return face
    return face.difference(translate(buried, yoff=-bottom))


def isolated_bays(
    repeat, intact, quads, start, rise, depths, *, detailed, glazing=None
):
    if not len(quads):
        return
    if not detailed:
        vertices = quads.reshape(-1, 2)
        yield (
            "glass",
            np.column_stack((vertices, np.zeros(len(vertices)))),
            face_grid(len(quads)),
        )
        return
    grid = np.indices((repeat.columns, repeat.rows)).reshape(2, -1).T
    offsets = grid[intact] * repeat.cell_size_m + [start, rise]
    offsets = np.column_stack((offsets, np.zeros(len(offsets))))
    cell = FacadeRepeat(
        *repeat.cell_size_m, 1, 1, repeat.opening_width, repeat.opening_height
    )
    for name, points, faces in detailed_bays(cell):
        if name == "wall":
            faces = faces[np.any(points[faces, 2] != 0.0, axis=1)]
        if name == "glass" and glazing is not None:
            transparent = glazing.ravel()[intact]
            batches = (
                ("glass", offsets[~transparent]),
                (WINDOW_GLAZING, offsets[transparent]),
            )
        else:
            batches = ((name, offsets),)
        for material, positions in batches:
            if not len(positions):
                continue
            vertices = points[None, :, :] + positions[:, None, :]
            if name == "window sill":
                vertices[:, :, 1] = np.maximum(
                    vertices[:, :, 1], (quads[:, 0, 1] - depths)[:, None]
                )
            indices = faces[None, :, :] + np.arange(len(positions))[
                :, None, None
            ] * len(points)
            yield material, vertices.reshape(-1, 3), indices.reshape(-1, 3)


def bay_detail(
    view, offset, axis, normal, pitch, columns, bottom, top, windows=STANDARD
):
    steps = np.arange(columns) * pitch
    along = offset @ axis
    cross = abs(offset @ normal)
    horizontal = along - np.clip(along, steps, steps + pitch)
    rise = view.elevation - np.clip(view.elevation, bottom, top)
    distance = np.maximum(1.0, np.sqrt(horizontal**2 + cross**2 + rise**2))
    scale = view.focal / distance
    facing = np.minimum(1.0, cross / distance)
    storey = (top - bottom) / max(1, round((top - bottom) / STOREY_PITCH_M))
    visible = (
        scale * np.minimum(pitch * windows.width * facing, storey * windows.height)
        >= OPENING_PIXELS
    )
    detailed = scale * RELIEF_M >= RELIEF_PIXELS
    return np.where(visible, np.where(detailed, 2, 1), 0), scale


def storey_glazing(
    meshes,
    repeat,
    origin,
    axis,
    normal,
    bottom,
    view,
    footprint,
    clearance,
    intact,
    detailed,
    floor_min,
    lower_footprint,
    door_columns,
    shared,
    family=STANDARD,
    lights=None,
):
    from .interiors.window_views import MAX_ROOM_WINDOWS, draw_window_rooms

    u, v = opening_axes(repeat)
    _, height = repeat.cell_size_m
    eye = np.asarray(view.eye) - origin
    cross = eye @ normal
    if cross <= 0:
        return None
    along = eye @ axis - u.mean(axis=1)
    floors = bottom + np.arange(repeat.rows) * height
    vertical = view.elevation - bottom - v.mean(axis=1)
    radius = view.focal * RELIEF_M / RELIEF_PIXELS
    near = along[:, None] ** 2 + vertical[None, :] ** 2 + cross**2 <= radius**2
    near &= detailed[:, None]
    if lower_footprint is None:
        near &= floors >= floor_min
    available = (
        np.ones_like(near)
        if intact is None
        else intact.reshape(repeat.columns, repeat.rows)
    )
    if shared:
        available[list(shared)] = False
    near &= available
    glazing = np.zeros_like(near)
    recess = RecessPlan(repeat).depth_m
    for row in np.flatnonzero(near.any(axis=0)):
        low, high = v[row] - row * height
        groups = np.unique(np.flatnonzero(near[:, row]) // MAX_ROOM_WINDOWS)
        for group in groups:
            start = group * MAX_ROOM_WINDOWS
            stop = start + MAX_ROOM_WINDOWS
            columns = start + np.flatnonzero(available[start:stop, row])
            windows = [
                balcony_bays.door_opening(u[col].mean(), height)
                if col in door_columns
                else (u[col, 0], low, u[col, 1], high)
                for col in columns
            ]
            accepted = draw_window_rooms(
                meshes,
                windows,
                origin,
                axis,
                normal,
                bottom + row * height,
                height,
                lower_footprint if floors[row] < floor_min else footprint,
                storey=row,
                family=family,
                lights=lights,
                recess=recess,
                clearance=clearance,
            )
            glazing[columns, row] = [window in accepted for window in windows]
    return glazing if glazing.any() else None


def ribbon_links(repeat, detail, doors, clear, rise):
    """Clad the wall piers between intact windows and join their sill ends."""
    active = detail > 0
    active[list(doors)] = False
    left = np.flatnonzero(active[:-1] & active[1:])
    if not len(left):
        return
    spans, levels = opening_axes(repeat)
    for sill, head in levels:
        depths = np.full(len(left), SILL_MARGIN_M)
        if clear is not None:
            depths = sill_depths(
                clear, spans[left, 0], spans[left + 1, 1], rise + sill, rise + head
            )
        pairs = left[depths > 0]
        if not len(pairs):
            continue
        gaps = np.column_stack((spans[pairs, 1], spans[pairs + 1, 0]))
        relief = (detail[pairs] == 2) & (detail[pairs + 1] == 2)
        if not relief.all():
            panels = rectangles(gaps[~relief], [[sill, head]])
            xy = panels.reshape(-1, 2)
            yield (
                "painted iron",
                (
                    np.column_stack((xy, np.full(len(xy), 0.025))),
                    face_grid(len(panels)),
                ),
            )
        if relief.any():
            detailed = gaps[relief]
            yield "painted iron", members(detailed, [[sill, head]], -0.01, 0.025)
            ledges = depths[depths > 0][relief]
            for depth in np.unique(ledges):
                yield (
                    "window sill",
                    members(
                        detailed[ledges == depth] + [SILL_MARGIN_M, -SILL_MARGIN_M],
                        [[sill - depth, sill]],
                        -0.025,
                        RELIEF_M,
                    ),
                )


def bay_layout(repeat, windows):
    from .interiors.window_views import MAX_ROOM_WINDOWS

    pitch, _ = repeat.cell_size_m
    gap = pitch * (1 - repeat.opening_width)
    half = min(0.18, (gap / 2 - SILL_MARGIN_M) / 2)
    group = windows.pier_spacing or (
        1 if windows.workplace == "office" else MAX_ROOM_WINDOWS
    )
    if half < 0.08 or repeat.columns < group:
        return
    axes = np.r_[np.arange(0, repeat.columns, group), repeat.columns]
    centres = axes * pitch
    centres[0] += half
    centres[-1] -= half
    return axes, centres, half


def pier_spans(layout, height, detail, face):
    axes, centres, half = layout
    piers = []
    for i, centre in zip(axes, centres, strict=True):
        if not (detail[max(0, i - 1) : i + 1] == 2).any():
            continue
        span = (centre - half, centre + half)
        if face is None or face.covers(shapely.box(span[0], 0, span[1], height)):
            piers.append(span)
    return piers


def bay_piers(piers, height, plinth):
    if piers:
        yield "street trim", members(piers, [[0, height]], -0.01, 0.18)
        if plinth > 0:
            yield "foundation", members(piers, [[-plinth, 0]], -0.01, 0.21)


def bay_frames(repeat, detail, face, clear, *, windows=STANDARD, plinth=0):
    """Group the windows of each room behind a shared projecting head."""
    layout = bay_layout(repeat, windows)
    if layout is None:
        return
    piers = pier_spans(layout, repeat.height_m, detail, face)
    yield from bay_piers(piers, repeat.height_m, plinth)
    if windows.pier_spacing and not windows.workplace:
        return
    axes, centres, half = layout
    _, openings = opening_axes(repeat)
    for i, (start, end) in enumerate(pairwise(axes)):
        if not (detail[start:end] == 2).any():
            continue
        left, right = centres[i] + half, centres[i + 1] - half
        heads = []
        for sill, head in openings:
            if clear is not None and not clear.covers(
                shapely.box(left, sill, right, head + 0.16)
            ):
                continue
            heads.append([head + 0.04, head + 0.16])
        if heads:
            yield "painted iron", members([[left, right]], heads, -0.01, 0.25)


def draw_facade(
    meshes,
    a,
    b,
    bottom,
    top,
    view,
    *,
    grounded,
    bays,
    wall="wall",
    exposed=None,
    buried=None,
    room_footprint=None,
    room_floor_min=-np.inf,
    room_frontage=None,
    lower_footprint=None,
    wall_opening=None,
    terrace_door=None,
    plinth=0,
    facade_site=None,
    windows=STANDARD,
    corners=None,
    side=None,
    lights=None,
):
    span = b - a
    width = np.linalg.norm(span)
    if width < 0.01:
        return
    if exposed is not None and exposed.is_empty:
        return
    axis = span / width
    normal = np.array([axis[1], -axis[0]])
    height = top - bottom
    visible = translate(exposed, yoff=-bottom) if exposed is not None else None
    holes = []
    if wall_opening is not None:
        if visible is None:
            visible = shapely.box(0, 0, width, height)
        holes.append(wall_opening)
    if not bays or width <= MIN_WINDOW_WALL_M or height <= 2:
        if visible is None:
            wall_panel(meshes, a, b, bottom, top, wall)
        else:
            vertices, faces = clipped_wall(visible, holes)
            placed(meshes, wall, vertices, faces, a, axis, normal, bottom)
        return
    if buried is not None and not buried.is_empty and buried.bounds[3] > bottom:
        if visible is None:
            visible = shapely.box(0, 0, width, height)
        clear = opening_area(visible, buried, bottom)
    else:
        clear = visible
    if wall_opening is not None:
        clear = clear.difference(wall_opening)
    offset = np.asarray(view.eye) - a
    columns = max(1, round(width / BAY_PITCH_M))
    pitch = width / columns
    detail, scale = bay_detail(
        view, offset, axis, normal, pitch, columns, bottom, top, windows
    )
    balconies = {}
    residential = facade_site is not None and not windows.workplace
    if (
        residential
        and visible is None
        and not grounded
        and height / max(1, round(height / STOREY_PITCH_M)) >= MIN_UPPER_STOREY_M
    ):
        balconies = balcony_bays.balcony_columns(
            facade_site, a, axis, normal, pitch, scale, RELIEF_PIXELS
        )
    repeats = tuple(facade_bands(width, height, columns, grounded, windows))

    if residential and visible is None and not grounded:
        draw_shutters(
            meshes,
            facade_site,
            repeats[0][1],
            a,
            axis,
            normal,
            bottom,
            np.flatnonzero(detail),
            balconies,
            view,
        )
    if room_frontage is not None or windows.workplace or windows.pier_spacing:
        # Carry piers down to the footing through grade, but never across a door.
        face = visible.difference(wall_opening) if wall_opening is not None else visible
        for rise, repeat in repeats:
            support = translate(face, yoff=-rise) if face is not None else None
            mask = translate(clear, yoff=-rise) if clear is not None else None
            if windows.workplace and facade_site is not None:
                spans, levels = opening_axes(repeat)
                draw_sunshades(
                    meshes,
                    facade_site,
                    (
                        (left, sill, right, head)
                        for left, right in spans[detail == 2]
                        for sill, head in levels
                    ),
                    a,
                    axis,
                    normal,
                    bottom + rise,
                    mask,
                    upper=not grounded or rise > 0,
                )
            for material, part in bay_frames(
                repeat,
                detail,
                support,
                mask,
                windows=windows,
                plinth=plinth if rise == 0 else 0,
            ):
                placed(meshes, material, *part, a, axis, normal, bottom + rise)

    door_columns = balconies.keys() if terrace_door is None else (terrace_door,)

    if windows.pier_spacing:
        from .tower_spandrels import FINISH, local_panels

        for rise, band in repeats:
            for part in local_panels(
                band, windows.pier_spacing, detail, door_columns, clear, rise
            ):
                placed(meshes, FINISH, *part, a, axis, normal, bottom + rise)

    if windows == RIBBON and room_frontage is None:
        for rise, band in repeats:
            for material, part in ribbon_links(band, detail, door_columns, clear, rise):
                placed(meshes, material, *part, a, axis, normal, bottom + rise)

    def emit_bays(shared):
        boundaries = np.r_[0, np.flatnonzero(detail[1:] != detail[:-1]) + 1, columns]
        if door_columns:
            selected = np.fromiter(door_columns, dtype=int)
            boundaries = np.unique(np.r_[boundaries, selected, selected + 1])
        bands = []
        detailed_columns = detail == 2
        with_rooms = (
            room_footprint is not None
            and offset @ normal > 0
            and detailed_columns.any()
        )
        if with_rooms:
            from .interiors.window_views import room_clearance

            clearance = room_clearance(room_footprint, a, b, room_frontage)
        for rise, band in repeats:
            glazing = None
            if with_rooms:
                available = (
                    None
                    if visible is None
                    else intact_windows(clear, band, 0.0, rise)[0]
                )
                glazing = storey_glazing(
                    meshes,
                    band,
                    a,
                    axis,
                    normal,
                    bottom + rise,
                    view,
                    room_footprint,
                    clearance,
                    available,
                    detailed_columns,
                    room_floor_min,
                    lower_footprint,
                    door_columns,
                    shared,
                    family=windows,
                    lights=lights,
                )
            if shared:
                if glazing is None:
                    glazing = np.zeros((band.columns, band.rows), dtype=bool)
                glazing[list(shared)] = True
            bands.append((rise, band, glazing))
        for start, stop in pairwise(boundaries):
            offset_m = start * pitch
            origin = a + offset_m * axis
            span_m = (stop - start) * pitch
            if detail[start] == 0 and start not in door_columns:
                if visible is None:
                    wall_panel(
                        meshes, origin, a + stop * pitch * axis, bottom, top, wall
                    )
                continue
            detailed = detail[start] == 2
            for rise, band, room_glazing in bands:
                repeat = replace(band, width_m=span_m, columns=int(stop - start))
                if visible is None:
                    intact = None
                else:
                    intact, quads, openings, depths = intact_windows(
                        clear, repeat, offset_m, rise
                    )
                    holes.extend(openings)
                glazing = (
                    room_glazing[start:stop]
                    if detailed and room_glazing is not None
                    else None
                )
                if start == terrace_door:
                    balcony_bays.draw_doors(
                        meshes,
                        repeat,
                        glazing,
                        origin,
                        axis,
                        normal,
                        bottom,
                        wall,
                        recess=RecessPlan(repeat).depth_m if detailed else 0,
                    )
                    continue
                if start in balconies:
                    balcony_bays.draw_stack(
                        meshes,
                        balconies[start],
                        repeat,
                        glazing,
                        origin,
                        axis,
                        normal,
                        bottom + rise,
                        wall,
                        detailed=detailed,
                        site=facade_site,
                        column=start,
                        screen_side=1 if start < columns // 2 else -1,
                    )
                    continue
                if visible is None:
                    emit = (
                        detailed_bays(repeat, glazing)
                        if detailed
                        else flat_bays(repeat)
                    )
                    anchor, base = origin, bottom + rise
                    pane_offset = (offset_m, 0)
                else:
                    emit = isolated_bays(
                        repeat,
                        intact,
                        quads,
                        offset_m,
                        rise,
                        depths,
                        detailed=detailed,
                        glazing=glazing,
                    )
                    anchor, base = a, bottom
                    pane_offset = (0, -rise)
                for name, points, faces in emit:
                    if (
                        name == "glass"
                        and not windows.clerestory
                        and room_frontage is None
                    ):
                        from .interiors.window_cover import LINEN_GLASS, covered_panes

                        if not detailed:
                            projected = np.repeat(scale[start:stop], band.rows)
                            if intact is not None:
                                projected = projected[intact]
                            sash = flat_sashes(points, projected, band)
                            if sash is not None:
                                placed(
                                    meshes, "frame", *sash, anchor, axis, normal, base
                                )
                        cloth = None
                        if windows.curtains:
                            points, cloth = covered_panes(
                                points, band, normal, pane_offset
                            )
                        if cloth is not None:
                            placed(
                                meshes,
                                LINEN_GLASS,
                                cloth,
                                face_grid(len(cloth) // 4),
                                anchor,
                                axis,
                                normal,
                                base,
                            )
                    placed(
                        meshes,
                        wall if name == "wall" else name,
                        points,
                        faces,
                        anchor,
                        axis,
                        normal,
                        base,
                    )
        if visible is not None:
            vertices, faces = clipped_wall(visible, holes)
            placed(meshes, wall, vertices, faces, a, axis, normal, bottom)

    if corners is not None and not grounded and columns >= 2:
        eligible = detail == 2
        if door_columns:
            eligible[list(door_columns)] = False
        band = repeats[0][1]
        if visible is not None and (eligible[0] or eligible[-1]):
            intact = intact_windows(clear, band, 0, 0)[0]
            eligible &= intact.reshape(columns, band.rows).all(axis=1)
        if eligible[0] or eligible[-1]:
            corners.add(
                side,
                emit_bays,
                band,
                eligible,
                bottom,
                offset @ normal > 0,
                windows.curtains,
            )
            return
    emit_bays(())
