"""Supplement versioned OSM attributes missing from identified vector features."""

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


def enrich_transportation(data, by_id):
    if not by_id or "transportation" not in data:
        return data
    layer = data["transportation"]
    features = [
        feature | {"properties": feature["properties"] | extra}
        if (extra := by_id.get(feature.get("id")))
        else feature
        for feature in layer["features"]
    ]
    return data | {"transportation": layer | {"features": features}}
