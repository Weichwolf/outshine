"""Separate the geometry class from the construction suffix in source routes."""


def route_class(tags):
    return str(tags.get("class", "")).removesuffix("_construction")
