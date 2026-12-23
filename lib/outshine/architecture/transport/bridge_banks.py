"""Grade the open bank beside a mapped route without moving its pavement."""

from dataclasses import dataclass, replace
from itertools import chain
from typing import TYPE_CHECKING

import numpy as np
import shapely

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.bridge_passages import Passage
from outshine.architecture.transport.heights import (
    HeightBudget,
    fit_surface_heights,
    harmonic_interior,
)
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.surface import _sorted_boundary
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import weld_triangle_corners
from outshine.geometry.polygons import (
    FootprintIndex,
    occupied_in,
    polygonal_area,
    polygons,
)
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.triangulation import split_edges, triangle_edge_index
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    boundary_contact,
    carriageway_footprint,
)

if TYPE_CHECKING:
    from outshine.architecture.transport.rail_formation import RailFormation
    from outshine.architecture.transport.road_bridge_networks import RoadBridgeNetwork

BANK_REACH_M = 8.0
RAIL_BANK_REACH_M = 2 * BANK_REACH_M
BANK_OVERLAY_GRID_M = 1e-6
MOUTH_REACH_M = 12.0
END_TAPER_M = 3.0
TRANSPORT_MARGIN_M = 0.2
APPROACH_CUT_MIN_M = 0.40
APPROACH_BANK_GRADE = 0.75
RAIL_DAYLIGHT_GRADE = 0.50
BANK_MESH_ERROR_M = 0.02
BANK_MESH_MIN_EDGE_M = 0.125
BANK_MESH_REFINEMENT_PASSES = 6


@dataclass(frozen=True, slots=True)
class RoadBankContact:
    footprint: shapely.Geometry
    retaining_edge: shapely.Geometry
    surface: SurfaceSampler
    breaks: np.ndarray

    @classmethod
    def from_network(cls, road: "RoadBridgeNetwork"):
        supported = road.ground_pavement
        if supported is None or supported.is_empty:
            return None
        seams = shapely.union_all((*road.pavement_contacts, *road.ground_seams))
        edge = road.footprint.boundary.intersection(supported.buffer(2e-6))
        edge = edge.difference(seams.buffer(2e-6))
        if edge.length < END_TAPER_M:
            return None
        top = road.top
        breaks = shapely.linestrings(top.vertices[_sorted_boundary(top.triangles), :2])
        return cls(
            road.footprint,
            edge,
            SurfaceSampler(top, xy_tolerance_m=2e-6, height_tolerance_m=3e-6),
            breaks,
        )


@dataclass(frozen=True)
class BankSlope:
    footprint: shapely.Geometry
    contact: shapely.Geometry
    exterior: shapely.Geometry
    ends: shapely.Geometry
    approach: "Passage | RailFormation | RoadBankContact"
    surface: SurfaceSampler | None = None
    allow_fill: bool = False
    end_taper_m: float = END_TAPER_M
    adjacent: tuple["RailFormation", ...] = ()

    def borders(self, work):
        return self.approach is work or any(bed is work for bed in self.adjacent)

    def rim_heights(self, xy):
        if not self.adjacent:
            return self.approach.surface.partition_heights(xy)
        beds = (self.approach, *self.adjacent)
        index = shapely.STRtree([bed.footprint for bed in beds])
        owners = index.nearest(shapely.points(xy))
        heights = np.empty(len(xy))
        for i in np.unique(owners):
            hit = owners == i
            heights[hit] = beds[i].surface.partition_heights(xy[hit])
        return heights

    @property
    def retaining_edge(self):
        return shapely.LineString()

    @property
    def breaks(self):
        if self.surface is not None:
            mesh = self.surface.mesh
            return shapely.linestrings(
                mesh.vertices[_sorted_boundary(mesh.triangles), :2]
            )
        bands = shapely.buffer(self.contact, [1.25, 2.5, 5.0], quad_segs=2)
        return shapely.intersection(shapely.boundary(bands), self.footprint)

    def taper(self, points):
        if self.ends.is_empty:
            return np.ones(len(points))
        fraction = np.clip(shapely.distance(points, self.ends) / self.end_taper_m, 0, 1)
        return fraction * fraction * (3 - 2 * fraction)

    def heights(self, ground):
        if self.surface is not None:
            z = self.surface.partition_heights(ground[:, :2])
            if not np.isfinite(z).all():
                raise ValueError("Bank grade does not cover the assigned ground")
            return z
        points = shapely.points(ground[:, :2])
        blend = self.taper(points)
        if not self.exterior.is_empty:
            inside = shapely.distance(points, self.contact)
            outside = shapely.distance(points, self.exterior)
            span = inside + outside
            rim = np.divide(outside, span, out=np.zeros_like(span), where=span > 1e-6)
            blend *= rim * rim * (3 - 2 * rim)
        nearest = shapely.get_coordinates(
            shapely.get_point(shapely.shortest_line(points, self.contact), -1)
        )
        edge = self.rim_heights(nearest)
        if not np.isfinite(edge).all():
            raise ValueError("Bank slope must meet the solved pavement")
        delta = edge - ground[:, 2]
        return ground[:, 2] + blend * (
            delta if self.allow_fill else np.minimum(delta, 0)
        )


def refine_bank_surface(bank, ground, faces):
    vertices, triangles = weld_triangle_corners(ground[faces].reshape(-1, 3), 1e-6)
    valid = np.all(np.diff(np.sort(triangles, axis=1), axis=1) != 0, axis=1)
    triangles = triangles[valid]
    heights = bank.heights(vertices)
    for _ in range(BANK_MESH_REFINEMENT_PASSES):
        pairs, edges, counts = triangle_edge_index(vertices, triangles)
        lengths = np.linalg.norm(
            vertices[pairs[:, 0], :2] - vertices[pairs[:, 1], :2], axis=1
        )
        shared = (counts == 2) & (lengths > BANK_MESH_MIN_EDGE_M)
        if not shared.any():
            break
        middle = vertices[pairs[shared]].mean(axis=1)
        marked = np.zeros(len(pairs), dtype=bool)
        marked[shared] = (
            abs(bank.heights(middle) - heights[pairs[shared]].mean(axis=1))
            > BANK_MESH_ERROR_M
        )
        centre = bank.heights(vertices[triangles].mean(axis=1))
        off_profile = abs(centre - heights[triangles].mean(axis=1)) > BANK_MESH_ERROR_M
        longest = np.argmax(np.where(shared[edges], lengths[edges], 0), axis=1)
        chosen = edges[np.arange(len(edges)), longest]
        marked[chosen[off_profile & shared[chosen]]] = True
        if not marked.any():
            break
        first = len(vertices)
        vertices, triangles = split_edges(
            vertices, triangles, marked[edges], prefer_compact=True
        )
        heights = np.r_[heights, bank.heights(vertices[first:])]
    return Mesh(np.c_[vertices[:, :2], heights], triangles)


def bank_edges(route, water):
    xy = route.sections.mean(axis=1)
    points = shapely.points(xy)
    nearest = shapely.get_coordinates(
        shapely.get_point(shapely.shortest_line(points, water), -1)
    )
    lateral = route.sections[:, 1] - route.sections[:, 0]
    side = np.sign(((nearest - xy) * lateral).sum(axis=1))
    under = np.unique(np.concatenate([nodes for _, nodes, _ in route.ceilings]))
    distance = np.min(abs(route.station[:, None] - route.station[under]), axis=1)
    side[distance >= MOUTH_REACH_M] = 0
    changes = np.flatnonzero(np.diff(side)) + 1
    for part in np.split(np.arange(len(side)), changes):
        if len(part) < 2 or not side[part[0]]:
            continue
        direction = int(side[part[0]])
        yield shapely.LineString(route.sections[part, int(direction > 0)]), direction


def bank_slopes(passages, water, protected, extent):
    if not passages:
        return []
    occupied = shapely.union_all([p.footprint for p in passages], grid_size=1e-6)
    result = []
    for passage in passages:
        for edge, side in bank_edges(passage.route, water):
            band = edge.buffer(
                side * BANK_REACH_M, single_sided=True, join_style="mitre"
            )
            available = extent.difference(protected.union(occupied), grid_size=1e-6)
            band = band.intersection(available, grid_size=1e-6)
            for part in shapely.get_parts(band):
                if part.geom_type != "Polygon" or part.area < 1:
                    continue
                contact = part.boundary.intersection(edge, grid_size=1e-6)
                runs = shapely.get_parts(shapely.line_merge(contact))
                lines = [line for line in runs if line.geom_type == "LineString"]
                if not lines or sum(line.length for line in lines) < 2 * END_TAPER_M:
                    continue
                contact = shapely.union_all(lines)
                exterior = part.boundary.difference(contact, grid_size=1e-6)
                ends = shapely.union_all([line.boundary for line in lines])
                result.append(BankSlope(part, contact, exterior, ends, passage))
                occupied = occupied.union(part, grid_size=1e-6)
    return result


def approach_bands(path, ground, occupied, abutment=None):
    sections = path.route.sections
    heights = path.surface.partition_heights(sections.reshape(-1, 2)).reshape(-1, 2)
    reaches = np.arange(0.5, BANK_REACH_M + 0.1, 0.5)
    shapely.prepare(occupied)
    for side in (0, 1):
        edge = sections[:, side]
        outward = edge - sections[:, 1 - side]
        outward /= np.linalg.norm(outward, axis=1)[:, None]
        toe = edge[:, None] + outward[:, None] * reaches[None, :, None]
        z = ground.heights(toe.reshape(-1, 2)).reshape(toe.shape[:-1])
        cut = ground.heights(edge) - heights[:, side]
        crossfall = abs(z - heights[:, side, None]) / reaches
        starts = np.broadcast_to((edge + 1e-3 * outward)[:, None], toe.shape)
        rays = shapely.linestrings(np.stack((starts, toe), axis=2).reshape(-1, 2, 2))
        blocked = shapely.intersects(occupied, rays).reshape(crossfall.shape)
        if abutment is not None:
            blocked &= ~shapely.covers(abutment, rays).reshape(crossfall.shape)
        open_ground = ~blocked & (cut[:, None] >= APPROACH_CUT_MIN_M)
        feasible = open_ground & (crossfall <= RAIL_DAYLIGHT_GRADE)
        widths = np.where(feasible.any(axis=1), reaches[feasible.argmax(axis=1)], 0)
        if abutment is not None:
            feasible = open_ground & (crossfall <= 0.8 * APPROACH_BANK_GRADE)
            widths = np.where(
                widths > 0, widths, np.max(np.where(feasible, reaches, 0), axis=1)
            )
        toe = edge + widths[:, None] * outward
        active = np.flatnonzero((widths[:-1] > 0) & (widths[1:] > 0))
        for run in np.split(active, np.flatnonzero(np.diff(active) != 1) + 1):
            if not len(run):
                continue
            ids = slice(run[0], run[-1] + 2)
            contact = shapely.LineString(edge[ids])
            if contact.length >= END_TAPER_M:
                cells = shapely.polygons(
                    np.stack((edge[run], edge[run + 1], toe[run + 1], toe[run]), axis=1)
                )
                strip = shapely.union_all(shapely.make_valid(cells))
                yield contact, strip


def _bank_breaks(lines, footprint):
    # A shared embankment can touch a small fraction of each rail mesh.
    # Keep the original cut order and let fixed grids snap nearby contacts.
    if len(lines) >= 128 and not shapely.get_precision(footprint) and not shapely.get_precision(lines).any():
        shapely.prepare(footprint)
        lines = lines[shapely.intersects(footprint, lines)]
    parts = shapely.get_parts(shapely.intersection(lines, footprint))
    return parts[shapely.get_type_id(parts) == shapely.GeometryType.LINESTRING]


def fit_approach_bank(
    path, ground, footprint, contact, *, allow_fill=False, abutment=None, adjacent=()
):
    outline = footprint.boundary
    exterior = outline.difference(contact, grid_size=1e-6)
    ends = contact.boundary
    if abutment is not None:
        exterior = exterior.difference(abutment)
        ends = ends.difference(abutment)
    lines = np.concatenate([bed.breaks for bed in (path, *adjacent)]) if adjacent else path.breaks
    breaks = np.r_[ground.breaks_in(footprint), _bank_breaks(lines, footprint)]
    shapely.prepare(outline)
    spacing = 0.5
    if allow_fill:
        spacing = np.clip(footprint.area / (4 * contact.length), 0.5, 2.0)
        breaks = breaks[shapely.dwithin(outline, breaks, 2e-6)]
    mesh = patch_mesh(
        footprint,
        ground.heights,
        ground.lattice_origin,
        spacing,
        breaks=breaks,
    )
    budget = HeightBudget(time_limit_s=float("inf"))
    if (
        len(mesh.vertices) > budget.max_vertices
        or len(mesh.triangles) > budget.max_faces
    ):
        return None
    xy = mesh.vertices[:, :2]
    sites = shapely.points(xy)
    boundary = shapely.dwithin(outline, sites, 2e-6)
    shapely.prepare(contact)
    rim = shapely.dwithin(contact, sites, 2e-6, where=boundary, out=np.zeros_like(boundary))
    supported = np.zeros(len(xy), dtype=bool)
    if abutment is not None:
        supported = (
            boundary
            & shapely.contains(abutment, sites)
            & ~shapely.dwithin(sites, exterior, 4e-6)
        )
    seed = BankSlope(
        footprint,
        contact,
        exterior,
        ends,
        path,
        allow_fill=allow_fill,
        adjacent=adjacent,
    )
    if allow_fill:
        edge_z = seed.rim_heights(xy[rim])
        change = abs(edge_z - mesh.vertices[rim, 2]).max(initial=0.0)
        along_grade = np.sqrt(APPROACH_BANK_GRADE**2 - RAIL_DAYLIGHT_GRADE**2)
        seed = replace(seed, end_taper_m=max(END_TAPER_M, 1.5 * change / along_grade))
    native = boundary & ~supported
    if allow_fill and contact.length >= 2 * exterior.length and not supported.any():
        heights = mesh.vertices[:, 2].copy()
        heights[rim] += seed.taper(sites[rim]) * (edge_z - heights[rim])
        heights = harmonic_interior(xy, mesh.triangles, heights, boundary)
    else:
        heights = seed.heights(mesh.vertices)
        heights[native] = mesh.vertices[native, 2]
        heights[rim] = approach_rim(seed, mesh.vertices[rim])
    flexible = rim & allow_fill
    ranges = {
        i: (min(ground_z, target_z), max(ground_z, target_z))
        for i, ground_z, target_z in zip(
            np.flatnonzero(flexible),
            mesh.vertices[flexible, 2],
            heights[flexible],
            strict=True,
        )
    }
    fixed = native & ~flexible
    axes = np.broadcast_to(np.eye(2) / APPROACH_BANK_GRADE, (len(mesh.triangles), 2, 2))
    fitted = fit_surface_heights(
        Mesh(np.c_[xy, heights], mesh.triangles),
        axes,
        fixed=dict(zip(np.flatnonzero(fixed), heights[fixed], strict=True)),
        ranges=ranges,
        area_weighted=allow_fill,
        budget=budget,
    ).mesh
    if fitted is not None:
        return replace(
            seed,
            surface=SurfaceSampler(
                fitted, xy_tolerance_m=2e-6, height_tolerance_m=3e-6
            ),
        )
    return None


def approach_rim(slope, ground):
    points = shapely.points(ground[:, :2])
    nearest = shapely.get_coordinates(
        shapely.get_point(shapely.shortest_line(points, slope.contact), -1)
    )
    pavement = slope.rim_heights(nearest)
    taper = slope.taper(shapely.points(nearest))
    original = ground[:, 2]
    delta = pavement - original
    return original + taper * (delta if slope.allow_fill else np.minimum(delta, 0))


def daylight_bands(path, ground, occupied, reach):
    shapely.prepare(occupied)
    reaches = np.arange(0.5, reach + 0.5, 0.5)
    for edge in shapely.get_parts(shapely.line_merge(path.retaining_edge)):
        if edge.geom_type != "LineString" or edge.length < END_TAPER_M:
            continue
        edge = shapely.segmentize(
            shapely.remove_repeated_points(edge, tolerance=1e-6), 1.0
        )
        xy = shapely.get_coordinates(edge)
        delta = np.diff(xy, axis=0)
        normals = delta[:, ::-1] * [1, -1] / np.linalg.norm(delta, axis=1)[:, None]
        centre = (xy[:-1] + xy[1:]) / 2
        inside = shapely.intersects_xy(path.footprint, *(centre + 0.002 * normals).T)
        normals[inside] *= -1
        outward = np.vstack((normals[0], normals[:-1] + normals[1:], normals[-1]))
        lengths = np.linalg.norm(outward, axis=1)
        outward /= np.maximum(lengths[:, None], 1e-6)
        rim = path.surface.partition_heights(xy)
        active = np.flatnonzero(
            (lengths > 1e-6) & (abs(ground.heights(xy) - rim) >= APPROACH_CUT_MIN_M)
        )
        if not len(active):
            continue
        origins = xy[active]
        directions = outward[active]
        toes = origins[:, None] + directions[:, None] * reaches[None, :, None]
        start = np.broadcast_to((origins + 0.002 * directions)[:, None], toes.shape)
        rays = shapely.linestrings(np.stack((start, toes), axis=2).reshape(-1, 2, 2))
        free = ~shapely.intersects(occupied, rays).reshape(toes.shape[:2])
        terrain = ground.heights(toes.reshape(-1, 2)).reshape(toes.shape[:2])
        valid = free & (
            abs(terrain - rim[active, None]) <= RAIL_DAYLIGHT_GRADE * reaches
        )
        toe = xy.copy()
        toe[active] = toes[np.arange(len(active)), valid.argmax(axis=1)]
        usable = np.zeros(len(xy), dtype=bool)
        usable[active] = valid.any(axis=1)
        segments = np.flatnonzero(usable[:-1] & usable[1:])
        for run in np.split(segments, np.flatnonzero(np.diff(segments) != 1) + 1):
            if not len(run):
                continue
            contact = shapely.LineString(xy[run[0] : run[-1] + 2])
            if contact.length < END_TAPER_M:
                continue
            panels = shapely.polygons(
                np.stack((xy[run], xy[run + 1], toe[run + 1], toe[run]), axis=1)
            )
            areas = [
                area for panel in shapely.make_valid(panels) for area in polygons(panel)
            ]
            yield contact, shapely.union_all(areas, grid_size=1e-6)


def _rail_bed_pockets(path, occupied):
    if len(path.running_axes) < 2:
        return
    radius = BALLAST_WIDTH
    footprint = path.footprint
    closed = footprint.buffer(radius, quad_segs=4).buffer(-radius, quad_segs=4)
    for area in polygons(closed.difference(footprint, grid_size=1e-6)):
        if area.area < 1 or area.intersection(occupied, grid_size=1e-6).area > 1e-6:
            continue
        contact = boundary_contact(area, path.retaining_edge)
        if contact.length >= 2 * (area.length - contact.length):
            yield contact, area


def _shared_rail_banks(paths, ground, protected, extent):
    footprints = [path.footprint for path in paths]
    index = shapely.STRtree(footprints)
    beds = shapely.union_all(footprints, grid_size=BANK_OVERLAY_GRID_M)
    closed = beds.buffer(BALLAST_WIDTH, quad_segs=4).buffer(-BALLAST_WIDTH, quad_segs=4)
    free = closed.difference(protected, grid_size=BANK_OVERLAY_GRID_M)
    for area in polygons(free.intersection(extent, grid_size=BANK_OVERLAY_GRID_M)):
        if area.area < 1 or area.interiors:
            continue
        contacts = []
        owners = []
        for i in sorted(index.query(area, "dwithin", distance=2e-6)):
            edge = boundary_contact(area, paths[i].retaining_edge)
            if edge.length >= END_TAPER_M:
                contacts.append(edge)
                owners.append(paths[i])
        if len(owners) < 2:
            continue
        contact = shapely.line_merge(shapely.union_all(contacts))
        if contact.length < 2 * (area.length - contact.length):
            continue
        slope = fit_approach_bank(
            owners[0],
            ground,
            area,
            contact,
            allow_fill=True,
            adjacent=tuple(owners[1:]),
        )
        if slope is not None:
            yield slope


def approach_banks(
    paths, ground, protected, extent, *, rail=False, allow_fill=False, abutments=None
):
    if not paths:
        return
    reservations = FootprintIndex((protected,))
    accepted = []
    if rail and len(paths) > 1:
        for slope in _shared_rail_banks(paths, ground, protected, extent):
            accepted.append(slope.footprint)
            yield slope
    reach = (RAIL_BANK_REACH_M if rail else BANK_REACH_M) + 4 * BANK_OVERLAY_GRID_M
    support = (
        abutments.buffer(2e-6, cap_style="flat") if abutments is not None else None
    )
    for path in paths:
        if rail:
            left, bottom, right, top = path.footprint.bounds
        else:
            sections = path.route.sections.reshape(-1, 2)
            left, bottom = sections.min(axis=0)
            right, top = sections.max(axis=0)
        scope = shapely.box(left - reach, bottom - reach, right + reach, top + reach)
        local_extent = extent.intersection(scope, grid_size=BANK_OVERLAY_GRID_M)
        if local_extent.area == 0:
            continue
        nearby = [area for area in accepted if scope.intersects(area)]
        occupied = polygonal_area(occupied_in(scope, reservations.occupied, nearby))
        bands = (
            chain(
                _rail_bed_pockets(path, occupied),
                daylight_bands(path, ground, occupied, RAIL_BANK_REACH_M),
            )
            if rail
            else approach_bands(path, ground, occupied, support)
        )
        for slope in _fit_bands(
            path,
            ground,
            occupied,
            local_extent,
            bands,
            allow_fill=rail or allow_fill,
            support=support,
        ):
            accepted.append(slope.footprint)
            yield slope


def _fit_bands(path, ground, occupied, extent, bands, *, allow_fill, support=None):
    occupied = polygonal_area(occupied)
    for edge, strip in bands:
        available = extent.difference(occupied, grid_size=BANK_OVERLAY_GRID_M)
        free = strip.intersection(available, grid_size=BANK_OVERLAY_GRID_M)
        for area in polygons(free):
            if area.area < 1:
                continue
            contact = shapely.line_merge(
                boundary_contact(area, edge).intersection(
                    boundary_contact(area, path.retaining_edge)
                )
            )
            contact = max(
                (
                    part
                    for part in shapely.get_parts(contact)
                    if part.geom_type == "LineString"
                ),
                key=lambda part: part.length,
                default=None,
            )
            if contact is None or contact.length < END_TAPER_M:
                continue
            slope = fit_approach_bank(
                path, ground, area, contact, allow_fill=allow_fill, abutment=support
            )
            if slope is not None:
                occupied = polygonal_area(
                    occupied.union(area, grid_size=BANK_OVERLAY_GRID_M)
                )
                yield slope


def road_approach_banks(contacts, ground, protected, extent):
    reservations = FootprintIndex((protected,))
    accepted = []
    for contact in contacts:
        scope = extent.intersection(
            contact.retaining_edge.envelope.buffer(BANK_REACH_M, join_style="mitre")
        )
        if scope.is_empty:
            continue
        occupied = polygonal_area(occupied_in(scope, reservations.occupied, accepted))
        occupied = occupied.union(contact.footprint, grid_size=BANK_OVERLAY_GRID_M)
        bands = daylight_bands(contact, ground, occupied, BANK_REACH_M)
        for slope in _fit_bands(
            contact, ground, occupied, scope, bands, allow_fill=True
        ):
            accepted.append(slope.footprint)
            yield slope


def bank_rim(ground, slopes):
    heights = ground[:, 2].copy()
    points = shapely.points(ground[:, :2])
    for slope in slopes:
        shapely.prepare(slope.contact)
        hit = shapely.dwithin(slope.contact, points, 2e-6)
        if hit.any():
            if slope.surface is None:
                heights[hit] = slope.heights(ground[hit])
                continue
            contact = shapely.get_coordinates(
                shapely.get_point(shapely.shortest_line(points[hit], slope.contact), -1)
            )
            z = slope.surface.partition_heights(contact)
            missing = ~np.isfinite(z)
            if missing.any():
                z = z.copy()
                z[missing] = approach_rim(slope, ground[hit][missing])
            heights[hit] = z
    return heights


def bank_protection(source, extent, bodies, openings, roads, crossings, fixtures):
    interest = openings.buffer(BANK_REACH_M + TRANSPORT_MARGIN_M).intersection(extent)
    shapely.prepare(interest)
    buildings = [
        shapely.make_valid(geom).intersection(interest)
        for layer, geom, _ in source.features
        if layer == "building" and interest.intersects(geom)
    ]
    decks = shapely.union_all([crossing.footprint for crossing in crossings])
    tracks = [
        geom.intersection(interest).buffer(1.2, cap_style="flat").difference(decks)
        for layer, geom, tags in source.features
        if layer == "transportation"
        and tags.get("class") in {"rail", "transit"}
        and not tags.get("brunnel")
        and tags.get("layer", 0) == 0
        and interest.intersects(geom)
    ]
    land_routes = carriageway_footprint(roads).difference(decks)
    paths = shapely.union_all(
        [shape for name, shape in roads.items() if name not in CARRIAGEWAY_MATERIALS]
    ).difference(openings.buffer(0.4))
    occupied = shapely.union_all(
        [
            land_routes.intersection(interest),
            paths.intersection(interest),
            *buildings,
            *tracks,
            *(fixture.footprint.intersection(interest) for fixture in fixtures),
        ]
    )
    return occupied.buffer(TRANSPORT_MARGIN_M).union(bodies)
