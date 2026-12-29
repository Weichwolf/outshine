"""Fit shared walking and running grades where public paths cross embedded tracks."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.polygons import projected_union
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    at_grade_width,
    path_material,
    replace_terrain_patch,
)

from .crossing_approaches import _local_surfaces
from .crossing_corridors import transverse_direction
from .ground_crosswalks import _walk_can_cross
from .junction_grade_constraints import grade_system
from .level_crossings import public_paved_walks
from .pavement_junction_fit import (
    _RETAINED_BUDGET,
    JUNCTION_SPACING_M,
    _crossing_lattice,
    _solve,
)
from .pavement_link_layouts import LINK_WIDTH_M
from .rail_crossing_surface import CrossingTrack, crossing_grade_rows
from .rail_parameters import TRAM_BED_WIDTH_M, TRAM_GRADE_LIMIT
from .rail_switch_hardware import drape_section
from .road_grade_contacts import GRADE_CHANGE_PER_M
from .tram_grades import TRAM_CROSSLEVEL_M
from .tram_rails import RAIL_HEAD_SPACING_M
from .walk_approach_grades import PASSAGE_WIDTH_M

_HALF_BED = TRAM_BED_WIDTH_M / 2
_RUNOUT = TRAM_GRADE_LIMIT / GRADE_CHANGE_PER_M
_SHOULDER = _HALF_BED + 2 * JUNCTION_SPACING_M
_APPROACH = _HALF_BED + PASSAGE_WIDTH_M


@dataclass(frozen=True, slots=True)
class _WalkContact:
    station: float
    point: shapely.Point
    track: CrossingTrack
    guide: shapely.LineString
    footprint: shapely.Geometry


def _running_section(axis, point, fixed):
    station = axis.project(point)
    track = substring(axis, max(0, station - _RUNOUT), station + _RUNOUT)
    # Terminate the fit before the running heads enter an existing road,
    # water crossing or structure. Their centreline can continue beyond it.
    blocked = fixed.query(track, "dwithin", distance=_HALF_BED)
    if len(blocked):
        obstacle = shapely.union_all(fixed.geometries[blocked])
        parts = shapely.get_parts(track.difference(obstacle.buffer(_HALF_BED)))
        for part in parts:
            if part.dwithin(point, CONTACT_TOLERANCE_M):
                return part
    return track


def _contacts(tracks, line, width, pavement, slab, fixed, seen):
    for i in tracks.query(line, "crosses"):
        axis = tracks.geometries[i]
        for point in shapely.get_parts(line.intersection(axis)):
            if point.geom_type != "Point" or not slab.contains(point):
                continue
            direction = transverse_direction(axis, line, point, _APPROACH, _HALF_BED)
            if direction is None:
                continue
            station = line.project(point)
            guide = substring(line, max(0, station - _APPROACH), station + _APPROACH)
            # The same walk can arrive reversed or clipped at a tile edge.
            if any(
                other.dwithin(point, CONTACT_TOLERANCE_M)
                and other.hausdorff_distance(guide) <= CONTACT_TOLERANCE_M
                for other in seen[i]
            ):
                continue
            # Keep the outside of a turn just past a running head.
            footprint = (
                guide.buffer(width / 2)
                .intersection(pavement)
                .intersection(slab, grid_size=1e-6)
            )
            if not footprint.contains(point):
                continue
            for owner in tracks.query(point, "dwithin", distance=CONTACT_TOLERANCE_M):
                seen[owner].append(guide)
            # A turn beyond the rails must not rotate the slope limits on the bed.
            tangent = transverse_direction(
                axis, line, point, _HALF_BED, RAIL_HEAD_SPACING_M / 2
            )
            section = _running_section(axis, point, fixed)
            track = CrossingTrack(
                section,
                section.buffer(_SHOULDER, cap_style="flat"),
                _HALF_BED,
                direction if tangent is None else tangent,
                grade=TRAM_GRADE_LIMIT,
                walk=True,
            )
            yield _WalkContact(station, point, track, guide, footprint)


def _crossings(axes, slab, transport, roads, fixed):
    tracks = shapely.STRtree(axes)
    shapely.prepare(slab)
    seen = [[] for _ in axes]
    for line, tags in public_paved_walks(transport):
        pavement = roads.get(path_material(tags))
        if pavement is None or not _walk_can_cross(tags) or not slab.intersects(line):
            continue
        hits = sorted(
            _contacts(tracks, line, at_grade_width(tags), pavement, slab, fixed, seen),
            key=lambda hit: hit.station,
        )
        # Solve overlapping runouts together so a second track cannot tilt
        # the first landing back out of grade.
        first = 0
        for end, hit in enumerate(hits, 1):
            if end < len(hits) and hits[end].station - hit.station <= 2 * _SHOULDER:
                continue
            reach = _APPROACH - LINK_WIDTH_M / 2
            span = substring(
                line, max(0, hits[first].station - reach), hit.station + reach
            )
            yield span, hits[first:end]
            first = end


def _fit(surface, faces, span, hits, fixed):
    tracks = [hit.track for hit in hits]
    bed = shapely.union_all(
        [t.axis.buffer(_HALF_BED, cap_style="flat") for t in tracks]
    )
    walk = span.buffer(LINK_WIDTH_M / 2, quad_segs=6)
    area = shapely.union_all([t.footprint for t in tracks])
    blocked = fixed.query(area, "intersects")
    if len(blocked):
        area = area.difference(shapely.union_all(fixed.geometries[blocked]))
    if not area.covers(walk):
        return surface, faces
    centre = shapely.MultiPoint([hit.point for hit in hits]).centroid
    local = _local_surfaces({"ground": (surface, faces)}, area, ("ground",))
    if (
        not projected_union(local["ground"][2], None)
        .buffer(CONTACT_TOLERANCE_M)
        .covers(area)
    ):
        return surface, faces
    mesh = _crossing_lattice(
        area,
        local,
        (walk.boundary, bed.boundary),
        JUNCTION_SPACING_M,
        origin=shapely.get_coordinates(centre)[0],
    )
    if mesh is None:
        return surface, faces
    rows = crossing_grade_rows(
        mesh,
        tracks,
        walk.buffer(-CONTACT_TOLERANCE_M),
        rail_crossfall=TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M,
        grade_change=GRADE_CHANGE_PER_M,
    )
    if rows is None:
        return surface, faces
    matrix, caps = rows
    prior = matrix @ mesh.vertices[:, 2]
    if np.all(np.abs(prior) <= caps):
        return surface, faces
    xy = mesh.vertices[:, :2]
    pinned = shapely.dwithin(shapely.points(xy), area.boundary, 3 * CONTACT_TOLERANCE_M)
    delta = _solve(
        mesh,
        shapely.polygons(xy[mesh.triangles]),
        *grade_system(matrix, np.r_[caps - prior, caps + prior]),
        pinned,
        TRAM_BED_WIDTH_M * TRAM_GRADE_LIMIT,
        budget=_RETAINED_BUDGET,
    )
    if delta is None:
        return surface, faces
    vertices = mesh.vertices.copy()
    vertices[:, 2] += delta
    return replace_terrain_patch(
        surface, faces, vertices, mesh.triangles, footprint=area
    )


def fit_tram_walks(surface, faces, axes, slab, transport, roads, *, obstacles=()):
    if slab is None or slab.is_empty or not len(axes):
        return surface, faces, ()
    fixed = shapely.STRtree([roads["road"], *obstacles])
    walks = []
    for span, group in _crossings(axes, slab, transport, roads, fixed):
        surface, faces = _fit(surface, faces, span, group, fixed)
        walks.extend(group)
    # The sole spans the narrow flangeways. Share the fitted slab datum, and
    # keep the visible grooves and rail heads as separate hardware.
    contacts = []
    for walk in walks:
        area = walk.footprint
        v, f, panels = _local_surfaces({"ground": (surface, faces)}, area, ("ground",))[
            "ground"
        ]
        mesh = Mesh(*drape_section(v[f], shapely.STRtree(panels), area, None, 0.0))
        if len(mesh.triangles):
            contacts.append((mesh, walk.guide))
    return surface, faces, tuple(contacts)
