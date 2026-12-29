"""Fit shared walking and running grades where public paths cross embedded tracks."""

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
from .rail_crossing_surface import CrossingTrack, _grade_rows
from .rail_parameters import TRAM_BED_WIDTH_M, TRAM_GRADE_LIMIT
from .rail_switch_hardware import drape_section
from .road_grade_contacts import GRADE_CHANGE_PER_M
from .tram_grades import TRAM_CROSSLEVEL_M
from .tram_rails import RAIL_HEAD_SPACING_M
from .walk_approach_grades import PASSAGE_WIDTH_M

_HALF_BED = TRAM_BED_WIDTH_M / 2
_RUNOUT = TRAM_GRADE_LIMIT / GRADE_CHANGE_PER_M


def _walks(axes, slab, transport, roads):
    tracks = shapely.STRtree(axes)
    shapely.prepare(slab)
    seen = set()
    for line, tags in public_paved_walks(transport):
        pavement = roads.get(path_material(tags))
        if pavement is None or not _walk_can_cross(tags) or not slab.intersects(line):
            continue
        for i in tracks.query(line, "crosses"):
            track = axes[i]
            for point in shapely.get_parts(line.intersection(track)):
                if point.geom_type != "Point" or not slab.contains(point):
                    continue
                reach = _HALF_BED + PASSAGE_WIDTH_M
                direction = transverse_direction(track, line, point, reach, _HALF_BED)
                if direction is None:
                    continue
                station = line.project(point)
                guide = substring(line, max(0, station - reach), station + reach)
                # Adjacent source tiles can carry the same crossing in either direction.
                key = shapely.set_precision(guide, CONTACT_TOLERANCE_M / 2).normalize()
                if key in seen:
                    continue
                strip = guide.buffer(at_grade_width(tags) / 2, cap_style="flat")
                contact = strip.intersection(pavement).intersection(
                    slab, grid_size=1e-6
                )
                if not contact.contains(point):
                    continue
                seen.add(key)
                offset = track.project(point)
                axis = substring(track, max(0, offset - _RUNOUT), offset + _RUNOUT)
                yield point, axis, guide, direction, contact


def _fit(surface, faces, point, axis, guide, direction, road):
    bed = axis.buffer(_HALF_BED, cap_style="flat")
    walk = guide.buffer(LINK_WIDTH_M / 2, cap_style="flat")
    area = axis.buffer(_HALF_BED + 2 * JUNCTION_SPACING_M, cap_style="flat").difference(
        road
    )
    if not area.covers(walk):
        return surface, faces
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
        origin=np.asarray(point.coords[0]),
    )
    if mesh is None:
        return surface, faces
    track = CrossingTrack(
        axis, area, _HALF_BED, direction, grade=TRAM_GRADE_LIMIT, walk=True
    )
    rows = _grade_rows(
        mesh,
        [track],
        walk.buffer(-CONTACT_TOLERANCE_M),
        crosslevel=TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M,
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


def fit_tram_walks(surface, faces, axes, slab, transport, roads):
    if slab is None or slab.is_empty or not len(axes):
        return surface, faces, ()
    walks = tuple(_walks(axes, slab, transport, roads))
    for point, axis, guide, direction, _ in walks:
        surface, faces = _fit(
            surface, faces, point, axis, guide, direction, roads["road"]
        )
    # The sole spans the narrow flangeways. Share the fitted slab datum, and
    # keep the visible grooves and rail heads as separate hardware.
    contacts = []
    for _, _, guide, _, area in walks:
        v, f, panels = _local_surfaces({"ground": (surface, faces)}, area, ("ground",))[
            "ground"
        ]
        mesh = Mesh(*drape_section(v[f], shapely.STRtree(panels), area, None, 0.0))
        if len(mesh.triangles):
            contacts.append((mesh, guide))
    return surface, faces, tuple(contacts)
