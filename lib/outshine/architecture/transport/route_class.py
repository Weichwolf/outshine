"""Separate the geometry class from the construction suffix in source routes."""

NON_PUBLIC = {
    "no",
    "private",
    "destination",
    "customers",
    "delivery",
    "agricultural",
    "forestry",
}

_VEHICLE_ACCESS_KEYS = frozenset(
    {
        "vehicle",
        "motor_vehicle",
        "motorcar",
        "motorcycle",
        "moped",
        "mofa",
        "goods",
        "hgv",
        "hgv_articulated",
        "bus",
        "psv",
        "taxi",
        "emergency",
        "agricultural",
        "forestry",
    }
)


def route_class(tags):
    return str(tags.get("class", "")).removesuffix("_construction")


def closed_service_road(tags):
    if route_class(tags) != "service" or tags.get("access") != "no":
        return False
    return not any(
        value not in (None, "", "no")
        for key, value in tags.items()
        if key.partition(":")[0] in _VEHICLE_ACCESS_KEYS or key.startswith("access:")
    )


def route_storey(tags):
    indoor = tags.get("subclass") == "corridor" or tags.get("indoor") in (
        1,
        "1",
        "yes",
        "true",
    )
    value = tags.get("level")
    storey = "" if value is None else str(value).strip()
    if storey in {"0", "0.0"} and not indoor:
        storey = ""
    return storey, indoor


def route_directions(tags):
    direction = tags.get("oneway")
    if direction is None and route_class(tags) == "motorway":
        direction = 1
    if direction in (1, "1", "yes", "true"):
        return (1,)
    if direction in (-1, "-1", "reverse"):
        return (-1,)
    return (1, -1)
