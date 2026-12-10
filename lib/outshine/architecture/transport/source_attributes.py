"""Supplement versioned OSM attributes missing from identified vector features."""

from dataclasses import dataclass
from itertools import pairwise
from math import sqrt

import numpy as np
from shapely import LineString, Point
from shapely.geometry import mapping
from shapely.ops import substring

from outshine.sources.tiles import MERCATOR_LATITUDE_LIMIT, mercator_samples

from .route_class import route_class

WAY_ATTRIBUTES = frozenset(
    (
        "access",
        "bicycle",
        "bridge:structure",
        "foot",
        "gauge",
        "lanes",
        "material",
        "motor_vehicle",
        "motorcar",
        "motorcycle",
        "oneway",
        "surface",
        "width",
    )
)


@dataclass(frozen=True, slots=True)
class WaySupplement:
    tags: dict
    coordinates: tuple = ()


def transport_attributes_by_id(records):
    by_id = {}
    for record in records:
        osm = record["osm_way"]
        identifier = record["vector_id"]
        attributes = osm["tags"]
        if (
            type(identifier) is not int
            or type(osm["id"]) is not int
            or osm["id"] <= 0
            or identifier // 10 != osm["id"]
            or type(osm["version"]) is not int
            or osm["version"] <= 0
            or not attributes
            or not WAY_ATTRIBUTES.issuperset(attributes)
        ):
            raise ValueError(
                "Transport attributes require an identified, versioned OSM way"
            )
        coordinates = ()
        if "coordinates_lon_lat" in osm:
            axis = np.asarray(osm["coordinates_lon_lat"], dtype=float)
            if (
                axis.ndim != 2
                or axis.shape[1] != 2
                or len(axis) < 2
                or not np.isfinite(axis).all()
                or np.any(np.abs(axis) > (180, MERCATOR_LATITUDE_LIMIT))
                or np.all(axis == axis[0])
            ):
                raise ValueError(
                    "Transport attribute evidence requires a geographic line"
                )
            coordinates = tuple(map(tuple, axis))
        supplement = WaySupplement(attributes, coordinates)
        if by_id.setdefault(identifier, supplement) != supplement:
            raise ValueError(
                f"Conflicting transport attributes for vector feature {identifier}"
            )
    return by_id


def _axis_in_tile(coordinates, tile, extent):
    lon, lat = np.asarray(coordinates).T
    zoom, x, y = tile
    side = 1 << zoom
    local = mercator_samples(lat, lon) * side - (x, y)
    local[:, 0] -= side * np.round((local[:, 0] - 0.5) / side)
    return LineString(local * extent)


def _way_sections(line, axis, support, radius):
    if line.length == 0:
        yield line, 0.0
        return
    stations = {0.0, line.length}
    for point in (Point(axis.coords[0]), Point(axis.coords[-1])):
        station = line.project(point)
        if (
            radius / 2 < station < line.length - radius / 2
            and line.distance(point) <= radius
        ):
            stations.add(station)
    for start, end in pairwise(sorted(stations)):
        section = (
            line if start == 0.0 and end == line.length else substring(line, start, end)
        )
        direction = 0.0
        if support.covers(section):
            start_on_way = axis.project(Point(section.coords[0]))
            stop_on_way = axis.project(Point(section.coords[-1]))
            if abs(stop_on_way - start_on_way) > radius / 2:
                direction = stop_on_way - start_on_way
        yield section, direction


def _matched_features(feature, properties, supplement, tile, extent):
    geometry = feature["geometry"]
    kind = geometry["type"]
    if kind not in {"LineString", "MultiLineString"}:
        return ()
    coordinates = geometry["coordinates"]
    parts = [coordinates] if kind == "LineString" else coordinates
    if not supplement.coordinates:
        return (
            (feature | {"properties": properties | supplement.tags},)
            if len(parts) == 1
            else ()
        )
    if tile is None:
        return ()
    axis = _axis_in_tile(supplement.coordinates, tile, extent)
    radius = sqrt(2)
    support = axis.buffer(radius)
    features = []
    any_match = False
    for vertices in parts:
        line = LineString(vertices)
        sections = tuple(_way_sections(line, axis, support, radius))
        if not any(direction for _, direction in sections):
            sections = ((line, 0.0),)
        for part, direction in sections:
            tags = properties
            if direction:
                tags = properties | supplement.tags
                if direction < 0:
                    oneway = supplement.tags.get("oneway")
                    if oneway in ("yes", "true", "1", 1):
                        tags["oneway"] = "-1"
                    elif oneway in ("-1", -1):
                        tags["oneway"] = "yes"
                any_match = True
            features.append(feature | {"geometry": mapping(part), "properties": tags})
    return tuple(features) if any_match else ()


def enrich_transportation(data, by_id, rail_designs=None, *, tile=None):
    if (not by_id and not rail_designs) or "transportation" not in data:
        return data
    layer = data["transportation"]
    features = []
    for feature in layer["features"]:
        identifier = feature.get("id")
        properties = feature["properties"]
        extra = by_id.get(identifier)
        if (
            rail_designs
            and route_class(properties) in {"rail", "transit"}
            and "gauge" not in properties
            and (design := rail_designs.get(identifier)) is not None
        ):
            properties = properties | {"gauge": str(round(1000 * design.track.gauge_m))}
        if extra and (
            matched := _matched_features(
                feature, properties, extra, tile, layer["extent"]
            )
        ):
            features.extend(matched)
            continue
        if properties is not feature["properties"]:
            feature = feature | {"properties": properties}
        features.append(feature)
    return data | {"transportation": layer | {"features": features}}
