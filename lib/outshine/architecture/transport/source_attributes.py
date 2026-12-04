"""Supplement versioned OSM attributes missing from identified vector features."""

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
        if by_id.setdefault(identifier, attributes) != attributes:
            raise ValueError(
                f"Conflicting transport attributes for vector feature {identifier}"
            )
    return by_id


def enrich_transportation(data, by_id, rail_designs=None):
    if (not by_id and not rail_designs) or "transportation" not in data:
        return data
    layer = data["transportation"]
    features = []
    for feature in layer["features"]:
        identifier = feature.get("id")
        properties = feature["properties"]
        extra = by_id.get(identifier)
        if extra:
            properties = properties | extra
        if (
            rail_designs
            and route_class(properties) in {"rail", "transit"}
            and "gauge" not in properties
            and (design := rail_designs.get(identifier)) is not None
        ):
            properties = properties | {"gauge": str(round(1000 * design.track.gauge_m))}
        if properties is not feature["properties"]:
            feature = feature | {"properties": properties}
        features.append(feature)
    return data | {"transportation": layer | {"features": features}}
