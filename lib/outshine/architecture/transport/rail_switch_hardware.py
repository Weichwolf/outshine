"""Plan a static position and hardware for ballasted switches."""

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
import shapely

from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import clip_route_areas

from .rail_hardware import RailRecipe
from .rail_hardware._geometry import SECTION
from .rail_parameters import BALLAST_DEPTH
from .tram_rails import (
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_WIDTH_M,
    track_offsets,
    track_strips,
)

GRID_M = 1e-6
TREAD_WIDTH_M = 0.050
DEFAULT_RECIPE = RailRecipe()


@dataclass(frozen=True, slots=True)
class SwitchHardware:
    positions: tuple[bool, ...]
    tread: shapely.Geometry
    flangeways: shapely.Geometry
    heads: shapely.Geometry
    sleepers: shapely.Geometry


def _band(axes, offset, width, outline):
    if not axes:
        return shapely.Polygon()
    return clip_route_areas(
        track_strips(axes, offset, width), outline, grid_size=GRID_M
    )


def _static_positions(treads, flanges, positions=()):
    count = len(treads) - 1
    fixed = count
    required = [[] for _ in range(count)]
    forbidden = {2 * i + int(not branch) for i, branch in positions}
    a, b = shapely.STRtree(flanges).query(treads, "intersects")
    conflicts = shapely.area(shapely.intersection(treads[a], flanges[b])) > 1e-8
    for i, j in zip(a[conflicts], b[conflicts], strict=True):
        if i == j == fixed:
            return None
        if i == fixed or j == fixed or i == j:
            forbidden.add(j if i == fixed else i)
        elif i // 2 != j // 2:
            required[i].append(j ^ 1)
            required[j].append(i ^ 1)
    chosen = set()
    for i in range(0, count, 2):
        if i in chosen or i + 1 in chosen:
            continue
        for first in (i, i + 1):
            waiting = [first]
            new = set()
            while waiting:
                candidate = waiting.pop()
                if candidate in new or candidate in chosen:
                    continue
                if (
                    candidate in forbidden
                    or candidate ^ 1 in new
                    or candidate ^ 1 in chosen
                ):
                    break
                new.add(candidate)
                waiting.extend(required[candidate])
            else:
                chosen.update(new)
                break
        else:
            return None
    return tuple(i + 1 in chosen for i in range(0, count, 2))


def sleeper_footprints(axes, outline, recipe, *, direction=None):
    if direction is None:
        points, owner = shapely.get_coordinates(axes, return_index=True)
        segments = np.diff(points, axis=0)[owner[:-1] == owner[1:]]
        _, _, vectors = np.linalg.svd(segments, full_matrices=False)
        direction = vectors[0]
    side = direction[::-1] * [-1, 1]
    bounds = shapely.get_coordinates(outline) @ np.stack((direction, side)).T
    low, high = bounds.min(axis=0), bounds.max(axis=0)
    step = recipe.sleeper_spacing_m
    stations = np.arange(np.ceil(low[0] / step) * step, high[0], step)
    cross_sections = shapely.linestrings(
        stations[:, None, None] * direction
        + np.array([low[1], high[1]])[None, :, None] * side
    )
    index = shapely.STRtree(axes)
    section, track = index.query(cross_sections, "intersects")
    hits, owner = shapely.get_coordinates(
        shapely.intersection(cross_sections[section], index.geometries[track]),
        return_index=True,
    )
    rows, lateral = section[owner], hits @ side
    order = np.lexsort((lateral, rows))
    rows, lateral = rows[order], lateral[order]
    if not len(rows):
        return shapely.Polygon()
    starts = np.r_[
        0,
        1
        + np.flatnonzero(
            (rows[1:] != rows[:-1]) | (np.diff(lateral) > recipe.sleeper_length_m)
        ),
    ]
    ends = np.r_[starts[1:] - 1, len(rows) - 1]
    u = stations[rows[starts]]
    s = recipe.sleeper_width_m / 2
    v0 = lateral[starts] - recipe.sleeper_length_m / 2
    v1 = lateral[ends] + recipe.sleeper_length_m / 2
    x = np.c_[u - s, u + s, u + s, u - s]
    y = np.c_[v0, v0, v1, v1]
    rectangles = shapely.polygons(x[..., None] * direction + y[..., None] * side)
    return clip_route_areas(rectangles, outline, grid_size=GRID_M)


def _diamond_sleepers(diamonds, axes, outline, recipe):
    shared = []
    remaining = dict.fromkeys(axes)
    for diamond in diamonds:
        if not all(axis in remaining for axis in diamond.axes):
            continue
        a, b = diamond.axes
        pivot = a.intersection(b)
        if pivot.geom_type != "Point":
            continue
        directions = []
        for axis in (a, b):
            at = axis.project(pivot)
            step = recipe.sleeper_spacing_m / 2
            ends = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    axis, np.clip([at - step, at + step], 0, axis.length)
                )
            )
            heading = ends[1] - ends[0]
            directions.append(heading / np.linalg.norm(heading))
        first, second = directions
        mean = first + (second if first @ second >= 0 else -second)
        mean /= np.linalg.norm(mean)
        skew = abs(first @ (mean[::-1] * [-1, 1]))
        if skew * recipe.sleeper_length_m <= recipe.sleeper_width_m:
            shared.append(sleeper_footprints((a, b), outline, recipe, direction=mean))
            del remaining[a], remaining[b]
    return shapely.union_all(
        [
            *shared,
            *(sleeper_footprints((axis,), outline, recipe) for axis in remaining),
        ],
        grid_size=GRID_M,
    )


def rail_frogs(axes, head_centre):
    first, second = track_offsets(axes, head_centre).reshape(2, 2)
    frogs = shapely.intersection(first[:, None], second)
    if not np.all(shapely.get_type_id(frogs) == shapely.GeometryType.POINT):
        return None
    return None if shapely.is_empty(frogs).any() else frogs


def _fixed_treads(layout, head_centre, flange_centre, outline):
    ordinary = _band(layout.ordinary, head_centre, TREAD_WIDTH_M, outline)
    if not layout.diamonds:
        return ordinary
    treads = [ordinary]
    for diamond in layout.diamonds:
        a, b = diamond.axes
        frogs = rail_frogs(diamond.axes, head_centre)
        if frogs is None or not shapely.contains(outline, frogs).all():
            return None
        for line, crossing in ((a, b), (b, a)):
            running = _band((line,), head_centre, TREAD_WIDTH_M, outline)
            clearance = _band((crossing,), flange_centre, FLANGEWAY_WIDTH_M, outline)
            treads.append(
                running.difference(clearance.buffer(4 * GRID_M), grid_size=GRID_M)
            )
    return shapely.union_all(treads, grid_size=GRID_M)


def plan_switch_hardware(
    layout, fitted_axes, outline, recipe=DEFAULT_RECIPE, *, required_positions=()
):
    head_centre = (recipe.gauge_m + RAIL_HEAD_WIDTH_M) / 2
    flange_centre = (recipe.gauge_m - FLANGEWAY_WIDTH_M) / 2
    fixed = _fixed_treads(layout, head_centre, flange_centre, outline)
    if fixed is None:
        return None
    options = [(path,) for turn in layout.turnouts for path in (turn.main, turn.branch)]
    treads = np.asarray(
        [
            *(_band(lines, head_centre, TREAD_WIDTH_M, outline) for lines in options),
            fixed,
        ]
    )
    options.append(layout.fixed_axes)
    channels = np.asarray(
        [_band(lines, flange_centre, FLANGEWAY_WIDTH_M, outline) for lines in options]
    )
    positions = _static_positions(treads, channels, required_positions)
    if positions is None:
        return None
    selected = [
        *(2 * i + branch for i, branch in enumerate(positions)),
        len(options) - 1,
    ]
    tread = shapely.union_all(treads[selected], grid_size=GRID_M)
    flangeways = shapely.union_all(channels[selected], grid_size=GRID_M)
    heads = _band(layout.axes, head_centre, RAIL_HEAD_WIDTH_M, outline).difference(
        flangeways.buffer(4 * GRID_M), grid_size=GRID_M
    )
    if layout.diamonds:
        sleepers = _diamond_sleepers(layout.diamonds, fitted_axes, outline, recipe)
    else:
        sleepers = sleeper_footprints(fitted_axes, outline, recipe)
    if (
        tread.is_empty
        or sleepers.is_empty
        or not heads.buffer(5 * GRID_M).covers(tread)
    ):
        return None
    return SwitchHardware(positions, tread, flangeways, heads, sleepers)


def drape_section(triangles, index, outline, low, high):
    if outline.geom_type == "GeometryCollection":
        parts = shapely.get_parts(outline)
        outline = shapely.union_all(parts[shapely.get_dimensions(parts) == 2])
    parent = index.query(outline, "intersects")
    overlap = shapely.intersection(index.geometries[parent], outline, grid_size=GRID_M)
    cells, owner = shapely.get_parts(overlap, return_index=True)
    select = (shapely.get_type_id(cells) == 3) & (shapely.area(cells) > 1e-10)
    points, faces = project_triangles(cells[select], triangles[parent[owner[select]]])
    points[:, 2] += high(points[:, :2]) if callable(high) else high
    if low is None:
        return points, faces
    edges = points[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
    rim = outline.boundary
    shapely.prepare(rim)
    xy = edges[:, :, :2]
    hit = shapely.dwithin(rim, shapely.points(xy.mean(axis=1)), 2 * GRID_M)
    on_rim = shapely.dwithin(rim, shapely.points(xy[hit]), 2 * GRID_M)
    edges = edges[hit][on_rim.all(axis=1)]
    base = edges.copy()
    top = (
        high(edges[:, :, :2].reshape(-1, 2)).reshape(-1, 2) if callable(high) else high
    )
    base[:, :, 2] += low - top
    sides = np.concatenate((edges, base), axis=1).reshape(-1, 3)
    side_faces = len(points) + 4 * np.arange(len(edges))[:, None] + [0, 2, 1, 1, 2, 3]
    return np.vstack((points, sides)), np.vstack((faces, side_faces.reshape(-1, 3)))


class SwitchMeshes(NamedTuple):
    sleepers: tuple
    feet: tuple
    webs: tuple
    heads: tuple

    def with_running_heads(self, hardware, mesh, recipe):
        triangles = mesh.vertices[mesh.triangles]
        tree = shapely.STRtree(shapely.polygons(triangles[:, :, :2]))
        return self._replace(
            heads=_heads(hardware, triangles, tree, recipe.sleeper_height_m)
        )


def _heads(hardware, triangles, tree, stem):
    return (
        "rail head",
        *drape_section(
            triangles, tree, hardware.heads, stem + SECTION[5, 1], stem + SECTION[6, 1]
        ),
    )


def switch_meshes(
    hardware, layout, outline, mesh, recipe=DEFAULT_RECIPE, *, ballast_infill=None
):
    triangles = mesh.vertices[mesh.triangles]
    tree = shapely.STRtree(shapely.polygons(triangles[:, :, :2]))
    stem = recipe.sleeper_height_m
    centre = (recipe.gauge_m + RAIL_HEAD_WIDTH_M) / 2
    foot = _band(layout.axes, centre, SECTION[1, 0] - SECTION[0, 0], outline)
    web = _band(layout.axes, centre, 2 * SECTION[3, 0], outline)
    parts = SwitchMeshes(
        ("rail sleeper", *drape_section(triangles, tree, hardware.sleepers, 0.0, stem)),
        (
            "rail head",
            *drape_section(triangles, tree, foot, stem, stem + SECTION[2, 1]),
        ),
        (
            "rail head",
            *drape_section(
                triangles, tree, web, stem + SECTION[2, 1], stem + SECTION[5, 1]
            ),
        ),
        _heads(hardware, triangles, tree, stem),
    )
    if ballast_infill is None or ballast_infill.is_empty:
        return parts
    infill = drape_section(triangles, tree, ballast_infill, -BALLAST_DEPTH, 0.0)
    return (*parts, ("rail ballast", *infill))
