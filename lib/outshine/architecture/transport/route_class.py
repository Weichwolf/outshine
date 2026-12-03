"""Separate the geometry class from the construction suffix in source routes."""


def route_class(tags):
    return str(tags.get("class", "")).removesuffix("_construction")


def route_directions(tags):
    direction = tags.get("oneway")
    if direction is None and route_class(tags) == "motorway":
        direction = 1
    if direction in (1, "1", "yes", "true"):
        return (1,)
    if direction in (-1, "-1", "reverse"):
        return (-1,)
    return (1, -1)
