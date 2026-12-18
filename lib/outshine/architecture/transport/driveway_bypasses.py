"""Select the through street instead of an unneeded local driveway bypass."""

from collections import defaultdict

import shapely
from shapely.ops import substring

from outshine.sources.vector_geometry import tile_shapes
from outshine.terrain.ground_surface import at_grade_width

from .access_selection import AccessOmission, building_index, tile_cell_metres
from .route_graph import _attributes

THROUGH_STREETS = frozenset({"primary", "secondary", "tertiary", "minor"})
DRIVEWAY_TAGS = frozenset({"class", "service", "surface"})
QUANTIZATION_CELLS = 2**0.5
MAX_NEARBY_STREET_PARTS = 16
DRIVEWAY_MODES = frozenset({"motor", "walk", "bicycle"})


def _driveway(feature):
    tags = feature["properties"]
    return (
        feature.get("id")
        and tags.get("class") == "service"
        and tags.get("service") == "driveway"
        and tags.keys() <= DRIVEWAY_TAGS
    )


def _road_parts(features, parts, owners):
    for feature_index, line in zip(owners, parts, strict=True):
        feature = features[feature_index]
        tags = feature["properties"]
        kind = tags.get("class")
        if kind not in THROUGH_STREETS or at_grade_width(tags) is None:
            continue
        attributes = _attributes(tags)
        if not DRIVEWAY_MODES <= attributes.public_modes:
            continue
        if line.geom_type == "LineString" and line.length:
            if attributes.directions == (-1,):
                line = line.reverse()
            yield (kind, len(attributes.directions) == 1), feature.get("id"), line


def _continuous_street(ends, driveway, nearby, roads, width):
    a, b = ends
    by_kind = defaultdict(list)
    for i in nearby:
        kind, way, axis = roads[i]
        by_kind[kind].append((way, axis))
    for (_, directed), rows in by_kind.items():
        axes = [axis for _, axis in rows]
        merged = shapely.line_merge(shapely.MultiLineString(axes), directed=directed)
        for line in shapely.get_parts(merged):
            if not all(line.dwithin(end, QUANTIZATION_CELLS) for end in ends):
                continue
            start, stop = sorted((line.project(a), line.project(b)))
            if (
                start > QUANTIZATION_CELLS
                and line.length - stop > QUANTIZATION_CELLS
                and QUANTIZATION_CELLS < stop - start < driveway.length - width
            ):
                yield line, substring(line, start, stop), rows


def _connected_elsewhere(driveway, ends, access, carrier, replacement):
    area = shapely.MultiLineString((driveway, replacement))
    vertices = set(area.geoms[0].coords) | set(area.geoms[1].coords)
    for i in access.query(area, "dwithin", distance=QUANTIZATION_CELLS):
        route = access.geometries[i]
        if driveway.equals_exact(route, 0) or carrier.covers(route):
            continue
        if (
            route.geom_type != "LineString"
            or any(route.dwithin(end, QUANTIZATION_CELLS) for end in ends)
            or area.dwithin(route.boundary, QUANTIZATION_CELLS)
            or vertices.intersection(route.coords)
        ):
            return True
    return False


def _receiver(driveway, width, core, street, roads, access, buildings):
    if (
        not driveway.is_simple
        or driveway.is_ring
        or not core.covers(driveway)
        or buildings.query(driveway, "dwithin", distance=width).size
    ):
        return ()
    ends = tuple(driveway.boundary.geoms)
    if len(ends) != 2:
        return ()
    chord = shapely.LineString(ends)
    nearby = street.query(chord, "dwithin", distance=QUANTIZATION_CELLS)
    if not 0 < len(nearby) <= MAX_NEARBY_STREET_PARTS:
        return ()
    carriers = tuple(_continuous_street(ends, driveway, nearby, roads, width))
    if len(carriers) != 1:
        return ()
    ((carrier, replacement, rows),) = carriers
    if _connected_elsewhere(driveway, ends, access, carrier, replacement):
        return ()
    aligned = replacement.buffer(1e-6, cap_style="flat")
    return tuple(
        sorted(
            {
                way
                for way, axis in rows
                if way and axis.intersection(aligned).length > 1e-5
            }
        )
    )


def select_driveway_bypasses(data, tile):
    layer = data.get("transportation")
    if layer is None:
        return data, ()
    features, extent = layer["features"], layer["extent"]
    driveways = [
        (i, feature) for i, feature in enumerate(features) if _driveway(feature)
    ]
    if not driveways:
        return data, ()
    parts, owners = shapely.get_parts(
        tile_shapes([row["geometry"] for row in features]), return_index=True
    )
    roads = tuple(_road_parts(features, parts, owners))
    if not roads:
        return data, ()

    street = shapely.STRtree([axis for _, _, axis in roads])
    access = shapely.STRtree(parts)
    buildings = building_index(data, extent)
    scale = tile_cell_metres(tile, extent)
    retained, omissions = {}, []
    for i, feature in driveways:
        width = at_grade_width(feature["properties"]) / scale
        edge = width + QUANTIZATION_CELLS
        core = shapely.box(edge, edge, extent - edge, extent - edge)
        coordinates = feature["geometry"]["coordinates"]
        if feature["geometry"]["type"] == "LineString":
            coordinates = [coordinates]
        elif feature["geometry"]["type"] != "MultiLineString":
            continue
        remaining = []
        for vertices in coordinates:
            line = shapely.LineString(vertices)
            receiver = _receiver(line, width, core, street, roads, access, buildings)
            if receiver:
                omissions.append(
                    AccessOmission(
                        tile,
                        feature["id"],
                        tuple(map(tuple, vertices)),
                        "driveway bypass with a continuous through street",
                        receiver,
                    )
                )
            else:
                remaining.append(vertices)
        if not remaining:
            retained[i] = None
        elif len(remaining) != len(coordinates):
            retained[i] = feature | {
                "geometry": feature["geometry"] | {"coordinates": remaining}
            }
    if not omissions:
        return data, ()
    selected = [retained.get(i, row) for i, row in enumerate(features)]
    return (
        data | {"transportation": layer | {"features": [r for r in selected if r]}},
        tuple(omissions),
    )
