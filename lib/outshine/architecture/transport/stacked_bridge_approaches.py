"""Connect a stacked roadway to its mapped shore links."""

from dataclasses import dataclass, field, replace
from functools import cached_property

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_approaches import DESIGN_TIE_IN_M
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.bridge_lane_layout import network_lane_paint
from outshine.architecture.transport.bridges import ROAD_GUARD_SHOULDER_M
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.road_bridge_networks import fit_bridge_surface
from outshine.architecture.transport.road_bridges import BridgeGround, _lower_routes
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.architecture.transport.surface import _sorted_boundary, close_surface
from outshine.architecture.transport.viaducts import VEHICLE_CLEARANCE_M, Viaduct
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    partition_triangles,
    path_width,
    route_area,
)

BANK_TRANSITION_MARGIN_M = 3.0
ROAD_CONTACT_REACH_M = 95.0
SHORE_PATH_CROSSFALL = 0.045


@dataclass(frozen=True)
class StackedBridgeApproach:
    footprint: shapely.Polygon
    pavement: shapely.Geometry
    earthworks: shapely.Geometry
    joins: tuple
    top: Mesh
    solid: Mesh
    retaining: np.ndarray
    source_layer: int | None = None
    source_axis: shapely.LineString | None = None
    supports: tuple = ()
    slab_depth: float = SLAB_DEPTH
    relayered_axes: tuple = ()
    replaced_surface: shapely.Geometry | None = None
    walks: shapely.Geometry = field(default_factory=shapely.Polygon)
    at_grade: shapely.Geometry | None = None
    guard_runs: tuple[shapely.LineString, ...] | None = None
    road_paint: shapely.Geometry | None = None
    deck_pavement: shapely.Geometry = field(default_factory=shapely.Polygon)

    @cached_property
    def heights(self):
        return indexed_surface_elevations((self.top.vertices, self.top.triangles))

    def soffit(self, xy):
        return self.heights(xy) - self.slab_depth

    @property
    def crosses_deck(self):
        return self.replaced_surface is not None and self.replaced_surface.is_empty

    @property
    def owned_axes(self):
        if self.source_axis is None:
            return self.relayered_axes
        return (*self.relayered_axes, (self.source_layer, self.source_axis))


@dataclass(frozen=True)
class _ShoreLink:
    road: shapely.LineString
    axis: shapely.LineString
    pavement: shapely.Geometry
    anchor: shapely.LineString
    ground: shapely.LineString
    width: float
    relay: tuple[int, shapely.LineString] | None = None


def _shore_links(
    deck, rows, contacts, ramps, origin, direction, shore, *, mode="motor"
):
    for road, tags in rows:
        coords = np.asarray(road.coords)
        for end, point in enumerate(coords[[0, -1]]):
            key = deck.outline_layer, tuple(np.round(point, 6))
            direct = (
                abs((point - origin) @ direction) <= 5
                and shapely.Point(point).distance(deck.footprint.boundary) <= 1.0
            )
            contact = contacts.get(key) if direct else None
            encounter = ramps.get(key)
            relay = None
            if contact is None and encounter is not None:
                trace = shapely.LineString(encounter.points)
                start, finish = (encounter.points[[0, -1]] - origin) @ direction
                if (
                    start <= shore
                    and start - finish >= 0.9 * trace.length
                    and deck.footprint.intersection(trace).length >= 0.9 * trace.length
                ):
                    contact = encounter
                    relay = encounter.layer, trace
            if contact is None:
                continue
            one_way = tags.get("oneway")
            enters = bool(end) if one_way in (-1, "-1") else not end
            if (
                mode != "walk"
                and one_way in (1, -1, "1", "-1", "yes")
                and not (contact.entry if enters else contact.exit)
            ):
                continue
            ground = contact if relay is None else encounter.ground
            approach = shapely.LineString(ground.points)
            if mode == "motor":
                reach = ROAD_CONTACT_REACH_M if relay is None else DESIGN_TIE_IN_M
                length = min(reach, approach.length - 5)
                minimum = 20
                width = carriageway_width(tags)
            else:
                length = min(DESIGN_TIE_IN_M, approach.length - 2)
                minimum = 4
                width = path_width(tags)
            if length < minimum:
                continue
            tail = substring(approach, 0, length)
            xy = np.asarray(tail.coords)
            forward = xy[-2] - xy[-1]
            side = forward[::-1] * [-1, 1] / np.linalg.norm(forward)
            anchor = shapely.LineString(
                xy[-1] + np.outer([-width / 2, width / 2], side)
            )
            inward = coords[:: -1 if end else 1]
            if relay is not None:
                inward = np.vstack((encounter.points[:0:-1], inward))
            axis = shapely.LineString(np.vstack((xy[:0:-1], inward)))
            reach = tail.length + width + (relay[1].length if relay else 0)
            pavement = route_area(substring(axis, 0, reach), width)
            yield _ShoreLink(road, axis, pavement, anchor, tail, width, relay)
            break


def _retaining_wall(mesh, earthworks, ground, slab_depth=SLAB_DEPTH):
    edge = mesh.vertices[_sorted_boundary(mesh.triangles)]
    mids = shapely.points(edge[:, :, :2].mean(axis=1))
    edge = edge[shapely.dwithin(mids, earthworks.boundary, 2e-6)].copy()
    edge[:, :, 2] -= slab_depth
    bottom = edge.copy()
    bottom[:, :, 2] = ground.height(bottom[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
    valid = np.isfinite(bottom[:, :, 2]).all(axis=1)
    bottom[:, :, 2] = np.minimum(bottom[:, :, 2], edge[:, :, 2])
    valid &= (edge[:, :, 2] - bottom[:, :, 2]).max(axis=1) > 1e-3
    return np.concatenate((edge[valid], bottom[valid]), axis=1)


def shore_ground(source, footprint, vertices, quads):
    road_terrain = getattr(source, "road_terrain", None)
    extent = shapely.box(*vertices[0, :2], *vertices[-1, :2])
    if road_terrain is not None and not extent.covers(footprint):
        reach = float(np.max(np.abs(footprint.bounds))) + 3
        support = road_terrain.grid(reach)
        if support is not None:
            vertices, quads = support
    return BridgeGround(source, vertices, quads)


def _anchor_cuts(anchors, footprint):
    reach = np.linalg.norm(np.ptp(np.asarray(footprint.bounds).reshape(2, 2), axis=0))
    cuts = []
    for anchor in anchors:
        a, b = np.asarray(anchor.coords)
        step = (b - a) * (reach / anchor.length)
        cuts.append(shapely.LineString([a - step, a, b, b + step]))
    return cuts


def _fit_shore(
    source,
    deck,
    water,
    rows,
    contacts,
    context,
    ramps,
    grid,
    end,
    clearance_floors,
    active=(),
    *,
    view,
):
    origin = deck.origin + end * deck.length * deck.direction
    direction = (-1 if end else 1) * deck.direction
    shore = float(((shapely.get_coordinates(water) - origin) @ direction).min())
    shore -= BANK_TRANSITION_MARGIN_M
    if shore <= 20:
        return None
    links = tuple(_shore_links(deck, rows, contacts, ramps, origin, direction, shore))
    if not links:
        return None
    walk_links = tuple(
        link
        for (road, tags), mode, direct, mapped in active
        for link in _shore_links(
            deck, ((road, tags),), direct, mapped, origin, direction, shore, mode=mode
        )
    )
    sides = direction[::-1] * [-1, 1]
    xy = shapely.get_coordinates(deck.footprint) - origin
    lo, hi = (xy @ sides).min() - 1, (xy @ sides).max() + 1
    start = (xy @ direction).min() - 1
    frame = np.stack((direction, sides))

    def limits(start):
        box = np.array([(start, lo), (shore, lo), (shore, hi), (start, hi)])
        return origin + box @ frame

    corners = limits(start)
    dry = deck.footprint.intersection(shapely.Polygon(corners))
    seam = deck.footprint.intersection(shapely.LineString(corners[1:3]))
    if seam.geom_type != "LineString" or seam.length <= 1:
        return None
    relayered = tuple(link.relay for link in links if link.relay is not None)
    replaced = None
    if relayered:
        stops = np.array([link.ground.coords[0] for link in links])
        apron = max(link.anchor.length for link in links) * 2
        cutoff = float(((stops - origin) @ direction).max() + apron)
        if cutoff >= shore:
            return None
        replaced = dry
        dry = deck.footprint.intersection(shapely.Polygon(limits(cutoff)))
    pavement = shapely.union_all([link.pavement for link in links], grid_size=1e-6)
    road_axes = {id(road): tags for road, tags in rows}
    marked_axes = tuple(
        (link.axis, road_axes[id(link.road)], link.width) for link in links
    )
    walks = shapely.union_all(
        [link.pavement for link in walk_links], grid_size=1e-6
    ).difference(pavement)
    links += walk_links
    anchors = tuple(link.anchor for link in links)
    tails = tuple(link.ground for link in links)
    footprint = shapely.union_all([dry, pavement, walks], grid_size=1e-6)
    if footprint.geom_type != "Polygon" or not view.intersects(footprint):
        return None
    mouths = [shapely.Point(tail.coords[0]) for tail in tails]
    lower = tuple(_lower_routes(footprint, mouths, tails, context))
    lower_areas = shapely.union_all([area for area, _, _ in lower])
    continuations = {id(link.road): link.axis for link in links}
    axes = [continuations.get(id(road), road) for road, _ in rows]
    axes.extend(link.axis for link in walk_links)
    limits = np.array(
        [
            *(GRADE_LIMITS[tags["class"]] for _, tags in rows),
            *(MAXIMUM_GRADE for _ in walk_links),
        ]
    )
    ground = grid(footprint)
    try:
        breaks = _anchor_cuts(anchors, footprint) if relayered else ()
        mesh = patch_mesh(footprint, ground.height, np.zeros(2), 4.0, breaks=breaks)
        pinned = mesh.vertices.copy()
        contacts = shapely.dwithin(shapely.points(pinned[:, :2]), seam, 2e-6)
        pinned[contacts, 2] = deck.elevation
        top = fit_bridge_surface(
            Mesh(pinned, mesh.triangles),
            axes,
            limits,
            (*anchors, seam),
            lower,
            (),
            ground,
            source,
            clearance_floors=clearance_floors,
            bounded_corridors=tuple(
                (link.axis, link.width, MAXIMUM_GRADE, SHORE_PATH_CROSSFALL)
                for link in walk_links
            ),
        )
        if top is None or top.vertices[:, 2].max() > deck.elevation + 2e-6:
            return None
        solid = close_surface(top, SLAB_DEPTH)
    except ValueError:
        return None
    earthworks = shapely.union_all(
        [
            route_area(link.ground, link.anchor.length)
            if link.relay is not None
            else link.pavement
            for link in links
        ],
        grid_size=1e-6,
    ).difference(lower_areas)
    return StackedBridgeApproach(
        footprint,
        pavement,
        earthworks,
        (*anchors, seam),
        top,
        solid,
        _retaining_wall(top, earthworks, ground),
        relayered_axes=(*relayered, *(link.relay for link in walk_links if link.relay)),
        replaced_surface=replaced,
        walks=walks,
        road_paint=network_lane_paint(
            marked_axes, pavement.difference(deck.pavement), edge_lines=True
        ),
    )


def fit_stacked_bridge_approaches(
    source, deck, vertices, quads, *, clearance_floors=()
):
    if not isinstance(deck, Viaduct) or deck.stack_spacing != 0 or deck.tracks:
        return deck
    contacts, context = getattr(source, "road_bridge_context", ({}, ()))
    if not contacts:
        return deck
    rows = [
        (geom, tags)
        for name, geom, tags in source.features
        if name == "transportation"
        and id(geom) in deck.carriageways
        and tags.get("layer", 1) == deck.outline_layer
        and tags.get("class") in GRADE_LIMITS
        and geom.geom_type == "LineString"
    ]
    water = deck.water_crossing
    if water.is_empty:
        water = deck.footprint.intersection(
            shapely.union_all(
                [shapely.make_valid(g) for n, g, _ in source.features if n == "water"]
            )
        )
    if water.area <= 1e-6 or not rows:
        return deck
    ramps = getattr(source, "road_bridge_ramps", {})
    active = _path_shore_inputs(source, deck)

    def grid(footprint):
        return shore_ground(source, footprint, vertices, quads)

    profiles = []
    xy = vertices[:, :2]
    view = shapely.box(*xy.min(axis=0), *xy.max(axis=0))
    for end in (0, 1):
        args = source, deck, water, rows, contacts, context, ramps, grid, end
        profile = _fit_shore(*args, clearance_floors, active, view=view)
        if profile is None and active:
            profile = _fit_shore(*args, clearance_floors, view=view)
        if profile is not None:
            profiles.append(profile)
    return replace(deck, shore_approaches=tuple(profiles)) if profiles else deck


def _path_shore_inputs(source, deck):
    if not deck.walks:
        return ()
    mode_contacts = getattr(source, "active_bridge_approaches", {})
    mode_ramps = getattr(source, "active_bridge_ramps", {})
    walk_ids = {key for key, _ in deck.walks}
    active = []
    for name, geom, tags in source.features:
        if (
            name != "transportation"
            or id(geom) not in walk_ids
            or geom.geom_type != "LineString"
        ):
            continue
        keys = [
            (deck.outline_layer, tuple(np.round(p, 6)))
            for p in (geom.coords[0], geom.coords[-1])
        ]
        modes = (
            ("bicycle", "walk")
            if tags.get("subclass") == "cycleway"
            else ("walk", "bicycle")
        )
        for mode in modes:
            direct = mode_contacts.get(mode, {})
            mapped = mode_ramps.get(mode, {})
            if any(key in direct or key in mapped for key in keys):
                active.append(((geom, tags), mode, direct, mapped))
                break
    return tuple(active)


def stacked_approach_clearances(decks):
    for deck in decks:
        if not isinstance(deck, Viaduct) or not deck.shore_approaches:
            continue
        walks = shapely.union_all([area for _, area in deck.walks])
        for approach in deck.shore_approaches:
            vertices, faces = approach.top.vertices, approach.top.triangles
            walk = walks.intersection(approach.footprint).union(approach.walks)
            road = approach.pavement.union(deck.pavement, grid_size=1e-6)
            road = road.buffer(ROAD_GUARD_SHOULDER_M, quad_segs=1).intersection(
                approach.footprint
            )
            for role, points, indices in partition_triangles(
                vertices,
                faces,
                np.zeros(len(faces), dtype=int),
                {0: None, 1: "walk", 2: "road"},
                {1: walk, 2: road},
            ):
                if role is None or not len(indices):
                    continue
                triangles = points[indices].copy()
                triangles[:, :, 2] -= approach.slab_depth
                height = (
                    VEHICLE_CLEARANCE_M if role == "road" else LOWER_CLEARANCE["path"]
                )
                yield ClearanceCut(triangles, height + approach.slab_depth)
