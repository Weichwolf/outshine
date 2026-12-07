"""Recover individual building footprints from grouped vector tile features."""

from collections import defaultdict
from dataclasses import dataclass
from math import hypot

import numpy as np
import shapely

from outshine.contracts import SourceFeature

from ._rectangle import minimum_rectangle

WALL_THICKNESS_M = 0.25
CLEAR_ROOM_WIDTH_M = 1.5
MINIMUM_ENVELOPE_WIDTH_M = CLEAR_ROOM_WIDTH_M + 2 * WALL_THICKNESS_M
MINIMUM_ROW_WIDTH_M = 2 * CLEAR_ROOM_WIDTH_M + 2 * WALL_THICKNESS_M
NARROW_ROW_ASPECT = 4
UNTYPED_BUILDING_FIELDS = frozenset(
    {"id", "render_height", "render_min_height", "colour", "hide_3d", "building"}
)


@dataclass(frozen=True, slots=True, eq=False)
class BuildingFootprintAlias:
    observation: SourceFeature
    covering: shapely.Polygon


@dataclass(frozen=True, slots=True, eq=False)
class BuildingFootprintOmission:
    observation: SourceFeature
    width_m: float
    length_m: float
    minimum_width_m: float


def building_footprint_omission(outline, tags):
    if (
        tags.keys() - UNTYPED_BUILDING_FIELDS
        or tags.get("building") not in (None, "yes")
        or tags.get("render_min_height", 0) != 0
        or outline.interiors
    ):
        return None
    x0, y0, x1, y1 = outline.bounds
    # Any enclosing rectangle side is bounded by the axis-aligned diagonal.
    if outline.area >= MINIMUM_ROW_WIDTH_M * hypot(x1 - x0, y1 - y0):
        return None
    # GEOS can set floating-point flags while still returning a finite envelope.
    with np.errstate(divide="ignore", invalid="ignore"):
        rectangle = minimum_rectangle(outline)
    if rectangle.geom_type != "Polygon":
        return None
    ring = shapely.get_coordinates(rectangle)[:3]
    width, length = sorted(np.linalg.norm(np.diff(ring, axis=0), axis=1))
    if not np.isfinite(length) or not np.isfinite(width):
        return None
    minimum = (
        MINIMUM_ROW_WIDTH_M
        if length >= NARROW_ROW_ASPECT * width
        else MINIMUM_ENVELOPE_WIDTH_M
    )
    if width >= minimum:
        return None
    identifier = tags.get("id")
    return BuildingFootprintOmission(
        SourceFeature(
            f"building:{identifier}" if identifier else "building", outline, tags
        ),
        float(width),
        float(length),
        minimum,
    )


def building_footprints(geometries):
    parts, owners = shapely.get_parts(geometries, return_index=True)
    invalid = ~shapely.is_valid(parts)
    if invalid.any():
        parts[invalid] = shapely.make_valid(parts[invalid])
        parts, parent = shapely.get_parts(parts, return_index=True)
        parts, descendant = shapely.get_parts(parts, return_index=True)
        owners = owners[parent[descendant]]
    polygon = (shapely.get_type_id(parts) == 3) & ~shapely.is_empty(parts)
    return parts[polygon], owners[polygon]


def canonical_building_footprints(footprints):
    groups = defaultdict(list)
    for index, (_, tags) in enumerate(footprints):
        if identifier := tags.get("id"):
            groups[identifier].append(index)

    aliases, replacements = [], {}
    for identifier, indices in groups.items():
        if len(indices) < 2:
            continue
        indices.sort(key=lambda i: (-footprints[i][0].area, footprints[i][0].wkb))
        shapes = [footprints[i][0] for i in indices]
        for members in _overlapping_fragments(
            shapes, [footprints[i][1] for i in indices]
        ):
            selected = members[0]
            outline = shapes[selected]
            contained = all(outline.covers(shapes[i]) for i in members[1:])
            if not contained:
                outline = shapely.orient_polygons(
                    shapely.normalize(shapely.union_all([shapes[i] for i in members]))
                )
                if outline.geom_type != "Polygon" or not outline.is_valid:
                    continue
            for i in members:
                original, tags = footprints[indices[i]]
                replacements[indices[i]] = (outline, tags) if i == selected else None
                if i != selected or not contained:
                    aliases.append(
                        BuildingFootprintAlias(
                            SourceFeature(f"building:{identifier}", original, tags),
                            outline,
                        )
                    )
    return (
        tuple(
            row
            for index, initial in enumerate(footprints)
            if (row := replacements.get(index, initial)) is not None
        ),
        tuple(aliases),
    )


def _overlapping_fragments(shapes, properties):
    links = [set() for _ in shapes]
    left, right = shapely.STRtree(shapes).query(shapes, "intersects")
    for a, b in zip(left, right, strict=True):
        if (
            a < b
            and properties[a] == properties[b]
            and shapely.relate_pattern(shapes[a], shapes[b], "2********")
        ):
            links[a].add(b)
            links[b].add(a)
    seen = set()
    for i, neighbors in enumerate(links):
        if i in seen or not neighbors:
            continue
        members = [i]
        seen.add(i)
        for member in members:
            fresh = links[member] - seen
            seen.update(fresh)
            members.extend(fresh)
        yield sorted(members)
