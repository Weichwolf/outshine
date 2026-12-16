"""Attributed route observations shared by seam, portal and graph construction."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RouteAttributes:
    kind: str
    domain: tuple[str, int | None, str, str, bool]
    directions: tuple[int, ...]
    public_modes: frozenset[str]
    tags: tuple

    def modes_in(self, direction):
        if direction in self.directions:
            return self.public_modes
        return self.public_modes & {"walk", "horse"}


@dataclass(frozen=True, slots=True)
class RouteNode:
    point: tuple[int, int]
    domain: tuple[str, int | None, str, str, bool]
    cut: tuple | None = None


@dataclass(frozen=True, slots=True)
class RoutePath:
    source: tuple[tuple[int, int, int], int]
    attributes: RouteAttributes
    nodes: tuple[RouteNode, ...]


@dataclass(frozen=True, slots=True)
class RouteContact:
    road: RouteNode
    rail: RouteNode
    shared_alignment: bool = False


@dataclass(frozen=True, slots=True)
class RouteFrontier:
    source: tuple[tuple[int, int, int], int]
    node: RouteNode
    adjacent_tiles: tuple[tuple[int, int, int], ...]
