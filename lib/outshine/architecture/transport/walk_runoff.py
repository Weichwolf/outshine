"""Daylight a lowered walking apron into the downhill verge."""

from itertools import pairwise

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.route_sections import profile_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    replace_terrain_patch,
)
from outshine.terrain.wall_ground import WallGround

from .crossing_grades import clip_grade_cells
from .heights import _face_gradients
from .road_grade_contacts import pavement_seam_step, surface_index
from .road_grades import SHOULDER_GRADE

OUTLET_FALL = 0.025
VERGE_SPACING_M = 0.30


def _daylight(sections, paved, soil, blocked, extent):
    widths = np.linalg.norm(sections[:, 1] - sections[:, 0], axis=1)
    if np.any(widths <= CONTACT_TOLERANCE_M):
        return
    width = float(np.median(widths))
    reach = width * np.array([0.75, 1.0, 1.5])
    for side in (0, 1):
        rim = sections[:, side]
        if np.any(np.linalg.norm(np.diff(rim, axis=0), axis=1) <= CONTACT_TOLERANCE_M):
            continue
        outward = (rim - sections[:, 1 - side]) / widths[:, None]
        lip = paved.heights(rim, tolerance=4 * CONTACT_TOLERANCE_M)
        at_rim = soil.heights(rim, tolerance=4 * CONTACT_TOLERANCE_M)
        if not np.isfinite([lip, at_rim]).all() or not np.any(
            at_rim - lip >= OUTLET_FALL * VERGE_SPACING_M
        ):
            continue
        toes = rim[:, None] + reach[None, :, None] * outward[:, None]
        levels = soil.heights(toes.reshape(-1, 2)).reshape(toes.shape[:2])
        for column in np.flatnonzero(
            (np.isfinite(levels) & (levels <= lip[:, None] - OUTLET_FALL * reach)).all(
                axis=0
            )
        ):
            toe = toes[:, column]
            cells = shapely.polygons(
                np.stack((rim[:-1], rim[1:], toe[1:], toe[:-1]), axis=1)
            )
            if not shapely.is_valid(cells).all() or np.any(shapely.area(cells) == 0):
                continue
            strip = shapely.union_all(cells)
            interior = strip.buffer(-CONTACT_TOLERANCE_M)
            if (
                strip.geom_type == "Polygon"
                and extent.covers(strip)
                and not blocked.intersects(interior)
            ):
                yield rim, toe, strip, width
                break


def _seam_stations(ends, index):
    line = shapely.LineString(ends)
    faces = index.geometries[index.query(line, "intersects")]
    cuts = shapely.get_coordinates(shapely.intersection(shapely.boundary(faces), line))
    axis = ends[1] - ends[0]
    return (cuts - ends[0]) @ axis / (axis @ axis)


def _bank_mesh(rim, toe, width, paved, soil):
    sections = []
    for contact, outlet in zip(pairwise(rim), pairwise(toe), strict=True):
        contact, outlet = np.asarray(contact), np.asarray(outlet)
        length = max(
            np.linalg.norm(contact[1] - contact[0]),
            np.linalg.norm(outlet[1] - outlet[0]),
        )
        divisions = max(1, int(np.ceil(length / VERGE_SPACING_M)))
        stations = np.unique(
            np.r_[
                np.arange(divisions) / divisions,
                _seam_stations(contact, paved.index),
                _seam_stations(outlet, soil.index),
            ]
        )
        tolerance = CONTACT_TOLERANCE_M / length
        stations = stations[(stations >= 0) & (stations < 1 - tolerance)]
        stations = stations[np.diff(stations, prepend=-np.inf) > tolerance]
        a = contact[0] + stations[:, None] * (contact[1] - contact[0])
        b = outlet[0] + stations[:, None] * (outlet[1] - outlet[0])
        sections.append(np.stack((a, b), axis=1))
    sections = np.concatenate((*sections, np.array([[rim[-1], toe[-1]]])))
    inner, outer = sections.transpose(1, 0, 2)
    span = outer - inner
    reach = np.linalg.norm(span, axis=1)
    if np.any(reach <= CONTACT_TOLERANCE_M):
        return None
    bands = max(2, int(np.ceil(reach.max() / VERGE_SPACING_M)) + 1)
    knots = np.unique(
        np.r_[
            np.linspace(0, 1, bands),
            _seam_stations(sections[0], soil.index),
            _seam_stations(sections[-1], soil.index),
        ]
    )
    tolerance = CONTACT_TOLERANCE_M / reach.min()
    knots = knots[(knots > tolerance) & (knots < 1 - tolerance)]
    fraction = np.r_[0, knots[np.diff(knots, prepend=-np.inf) > tolerance], 1]
    bands = len(fraction)
    xy = inner[:, None] + fraction[None, :, None] * span[:, None, :]
    prior = soil.heights(xy.reshape(-1, 2), tolerance=4 * CONTACT_TOLERANCE_M).reshape(
        -1, bands
    )
    lip = paved.heights(inner - span * (12 * CONTACT_TOLERANCE_M / reach)[:, None])
    lip[[0, -1]] = prior[[0, -1], 0]
    if not np.isfinite(prior).all() or not np.isfinite(lip).all():
        return None
    target = lip[:, None] - OUTLET_FALL * reach[:, None] * fraction
    station = np.r_[0, np.linalg.norm(np.diff(inner, axis=0), axis=1).cumsum()]
    taper = np.clip(np.minimum(station, station[-1] - station) / (width / 2), 0, 1)
    height = prior + taper[:, None] * np.minimum(target - prior, 0)
    height[:, -1] = prior[:, -1]
    faces = profile_triangles(len(sections), bands)
    points = np.dstack((xy, height)).reshape(-1, 3)
    u, v = np.diff(points[faces, :2], axis=1).transpose(1, 0, 2)
    winding = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    if not (np.all(winding > 0) or np.all(winding < 0)):
        return None
    grades = np.linalg.norm(_face_gradients(points[:, :2], faces, points[:, 2]), axis=1)
    if not np.all(grades <= SHOULDER_GRADE):
        return None
    return Mesh(points, faces)


def fit_apron_runoff(aprons, surfaces, reserved, extent):
    bounds = (
        shapely.union_all([apron.footprint for apron, _ in aprons])
        .buffer(
            2
            * max(
                np.linalg.norm(
                    a.outer_sections[:, 1] - a.outer_sections[:, 0], axis=1
                ).max()
                for a, _ in aprons
            )
        )
        .bounds
    )
    local = {
        name: crop_triangles(*mesh, bounds)
        for name, mesh in surfaces.items()
        if name in (*ROUTE_MATERIALS, *SOIL_MATERIALS)
    }
    blocked = shapely.union_all(
        [
            reserved,
            *(
                shapely.union_all(shapely.polygons(points[faces, :2]))
                for name, (points, faces) in local.items()
                if name in ROUTE_MATERIALS
            ),
        ]
    )
    soil_meshes = {name: mesh for name, mesh in local.items() if name in SOIL_MATERIALS}
    triangles = np.concatenate([v[f] for v, f in soil_meshes.values()])
    soil = WallGround.from_triangles(triangles)
    points = triangles.reshape(-1, 3)
    native = Mesh(points, np.arange(len(points)).reshape(-1, 3))
    native_index = surface_index(native)
    patches = {}
    work = shapely.Polygon()
    for apron, material in aprons:
        paved = WallGround({material: apron.pavement})
        for rim, toe, area, width in _daylight(
            apron.outer_sections, paved, soil, blocked.union(work), extent
        ):
            mesh = _bank_mesh(rim, toe, width, paved, soil)
            if mesh is None:
                continue
            boundary = shapely.MultiLineString(
                [toe.tolist(), [rim[0], toe[0]], [rim[-1], toe[-1]]]
            )
            step = pavement_seam_step(
                mesh, native, boundary, indices=(surface_index(mesh), native_index)
            )
            if step is None or step > CONTACT_TOLERANCE_M:
                continue
            triangles = mesh.vertices[mesh.triangles]
            bank = shapely.polygons(triangles[..., :2])
            replacements = {}
            coverage = 0.0
            for name, (points, faces) in soil_meshes.items():
                rows, _, cells = clip_grade_cells(
                    shapely.polygons(points[faces, :2]), bank
                )
                if len(cells):
                    coverage += float(shapely.area(cells).sum())
                    replacements[name] = replace_terrain_patch(
                        *patches.get(name, surfaces[name]),
                        *project_triangles(cells, triangles[rows]),
                        footprint=area,
                    )
            if abs(coverage - area.area) <= area.length * CONTACT_TOLERANCE_M:
                patches.update(replacements)
                work = work.union(area)
    return patches, work
