"""Recover individual building footprints from grouped vector tile features."""

from collections import defaultdict
from dataclasses import dataclass

import shapely

from outshine.contracts import SourceFeature


@dataclass(frozen=True, slots=True, eq=False)
class BuildingFootprintAlias:
    observation: SourceFeature
    covering: shapely.Polygon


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
