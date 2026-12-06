"""Separate the geometry class from the construction suffix in source routes."""


def route_class(tags):
    return str(tags.get("class", "")).removesuffix("_construction")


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
