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

    aliases = {}
    for identifier, indices in groups.items():
        if len(indices) < 2:
            continue
        indices.sort(key=lambda i: (-footprints[i][0].area, footprints[i][0].wkb))
        shapes = [footprints[i][0] for i in indices]
        candidates, covering = shapely.STRtree(shapes).query(shapes, "covered_by")
        for a, b in sorted(zip(candidates, covering, strict=True)):
            if b >= a or indices[a] in aliases:
                continue
            original, tags = footprints[indices[a]]
            if tags == footprints[indices[b]][1]:
                aliases[indices[a]] = BuildingFootprintAlias(
                    SourceFeature(f"building:{identifier}", original, tags), shapes[b]
                )
    return (
        tuple(row for index, row in enumerate(footprints) if index not in aliases),
        tuple(aliases.values()),
    )
