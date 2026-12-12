"""Infer missing platform layers from adjacent boarding tracks."""

from collections import defaultdict

import shapely

from outshine.geometry.polygons import polygons

from .rail_parameters import PLATFORM_REACH_M
from .route_seams import joined_lines


def join_platform_outlines(features, tiles, project):
    """Recover closed platforms across tile cores before fitting roofs and tracks."""
    if len(tiles) < 2:
        return features
    groups = defaultdict(list)
    for i, (name, geometry, tags) in enumerate(features):
        if (
            name == "transportation"
            and tags.get("subclass") == "platform"
            and tags.get("id")
            and geometry.geom_type.endswith("LineString")
        ):
            groups[tuple(sorted(tags.items()))].append(i)
    repeated = {key for key, indices in groups.items() if len(indices) > 1}
    if not repeated:
        return features
    layers = {
        tile: {
            "extent": layer["extent"],
            "features": [
                f
                for f in layer["features"]
                if f["properties"].get("subclass") == "platform"
            ],
        }
        for tile, layer in tiles.items()
    }
    lines = defaultdict(list)
    for line, tags in joined_lines(layers, project):
        key = tuple(sorted(tags.items()))
        if key in repeated:
            lines[key].append(line)
    result = list(features)
    for key, parts in lines.items():
        indices = groups[key]
        merged = shapely.line_merge(shapely.MultiLineString(parts))
        original = sum(
            part.is_ring for i in indices for part in shapely.get_parts(features[i][1])
        )
        if sum(part.is_ring for part in shapely.get_parts(merged)) <= original:
            continue
        name, _, tags = features[indices[0]]
        result[indices[0]] = name, merged, tags
        for i in indices[1:]:
            result[i] = None
    return [row for row in result if row is not None]


def platform_outlines(geometry):
    if geometry.geom_type.endswith("Polygon"):
        yield from polygons(shapely.make_valid(geometry))
    elif geometry.geom_type.endswith("LineString"):
        rings = [part for part in shapely.get_parts(geometry) if part.is_ring]
        if rings:
            yield from polygons(shapely.build_area(shapely.union_all(rings)))


def platform_ground_parts(geometry):
    if geometry.geom_type.endswith("LineString") and (
        areas := tuple(platform_outlines(geometry))
    ):
        yield from areas
        yield from (line for line in shapely.get_parts(geometry) if not line.is_ring)
    else:
        yield geometry


def _boarding_length(platform, lines):
    outside = shapely.difference(lines, platform)
    reach = shapely.union_all(
        shapely.buffer(outside, PLATFORM_REACH_M, cap_style="flat")
    )
    return platform.exterior.intersection(reach).length


def _tunnel_layer(platform, tracks, layers):
    nearby = defaultdict(list)
    for i in tracks.query(platform, predicate="dwithin", distance=PLATFORM_REACH_M):
        nearby[layers[i]].append(tracks.geometries[i])
    if not any(nearby):
        return None
    majority = platform.exterior.length / 2
    matches = [
        layer
        for layer, lines in nearby.items()
        if _boarding_length(platform, lines) > majority
    ]
    return matches[0] if len(matches) == 1 else None


def resolve_platform_levels(features):
    """Retain explicit levels and require an unambiguous tunnel edge majority."""
    axes, layers, platforms = [], [], []
    for index, (name, geometry, tags) in enumerate(features):
        if name != "transportation":
            continue
        kind = tags.get("subclass")
        if kind == "platform":
            if not any(
                key in tags for key in ("layer", "level", "brunnel", "location")
            ):
                platforms.append(index)
        elif kind in {"rail", "subway", "light_rail", "tram"}:
            layer = tags.get("layer")
            tunnel = tags.get("brunnel") == "tunnel"
            for line in shapely.get_parts(geometry):
                if line.geom_type == "LineString":
                    axes.append(line)
                    layers.append(layer if tunnel and layer else None)
    if not platforms or not any(layers):
        return features
    tracks = shapely.STRtree(axes)
    result = list(features)
    for index in platforms:
        name, geometry, tags = features[index]
        if geometry.geom_type.endswith("LineString") and not all(
            part.is_ring for part in shapely.get_parts(geometry)
        ):
            continue
        matches = {
            _tunnel_layer(outline, tracks, layers)
            for outline in platform_outlines(geometry)
        }
        if len(matches) == 1 and None not in matches:
            (layer,) = matches
            result[index] = name, geometry, dict(tags, layer=layer, brunnel="tunnel")
    return result
