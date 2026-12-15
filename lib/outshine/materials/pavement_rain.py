"""Partition rain-exposed pavement and compute its material response."""

from itertools import groupby
from math import expm1
from operator import itemgetter

import numpy as np
import shapely

from outshine.geometry.surface_overlay import triangle_weights
from outshine.materials.roofs import ROOF_SURFACES
from outshine.terrain.forest_roadside import OCHRE_PAVEMENT_MARGIN, PAVEMENT_MARGIN
from outshine.terrain.ground_surface import project_triangles, terrain_triangles

PAVEMENT_DRY = (1.0, 0.0)
PAVEMENT_BASE = "outshine pavement base"
PAVEMENT_ALBEDO = "outshine pavement albedo factor"
RAIN_SCALE_MM_H = 2.0
SHELTER_SEPARATION_M = 0.04
_ASPHALT_RAIN = (0.48, 0.24)
_PAVEMENT_RAIN = {
    "road": _ASPHALT_RAIN,
    PAVEMENT_MARGIN: _ASPHALT_RAIN,
    OCHRE_PAVEMENT_MARGIN: _ASPHALT_RAIN,
    "sidewalk": (0.28, 0.39),
    "paving": (0.20, 0.29),
    "bridge deck": (0.32, 0.42),
    "pavement paint": (0.22, 0.24),
}
_SHELTER_MATERIALS = frozenset({
    "road", "bridge deck", "bridge structural concrete", *ROOF_SURFACES,
})


def wet_pavement_roughness(material):
    return _PAVEMENT_RAIN.get(material, _ASPHALT_RAIN)[1]


def _faces(vertices, faces):
    points = np.asarray(vertices)
    indices = np.asarray(faces)
    if indices.ndim != 2 or not indices.size:
        return np.empty((0, 3, 3))
    return points[terrain_triangles(indices) if indices.shape[1] == 4 else indices]


def _height(triangles, points):
    return np.einsum(
        "ij,ij->i", triangle_weights(triangles[:, :, :2], points), triangles[:, :, 2]
    )


def _roofs(local):
    xyz = np.concatenate(
        [_faces(*value) for name, value in local.items() if name in _SHELTER_MATERIALS],
        axis=0,
    )
    triangles = shapely.polygons(xyz[:, :, :2])
    supported = shapely.area(triangles) > 1e-9
    return shapely.STRtree(triangles[supported]), xyz[supported]


def _above(cell, signs):
    coordinates = shapely.get_coordinates(cell)[:-1]
    kept = []
    for i, point in enumerate(coordinates):
        before, after = signs[i - 1], signs[i]
        if before * after < 0:
            previous = coordinates[i - 1]
            kept.append(previous + (point - previous) * before / (before - after))
        if after >= 0:
            kept.append(point)
    return shapely.Polygon(kept) if len(kept) >= 3 else shapely.Polygon()


def _covers(faces, triangles, index, overhead):
    road, roof = index.query(faces, predicate="intersects")
    if not len(road):
        return {}
    pavement_min = triangles[:, :, 2].min(axis=1)
    cover_max = overhead[:, :, 2].max(axis=1)
    elevated = cover_max[roof] > pavement_min[road] + SHELTER_SEPARATION_M
    road, roof = road[elevated], roof[elevated]
    if not len(road):
        return {}
    candidates = shapely.intersection(faces[road], index.geometries[roof])
    valid = shapely.area(candidates) > 1e-9
    road, roof, candidates = road[valid], roof[valid], candidates[valid]
    if not len(road):
        return {}
    points, owner = shapely.get_coordinates(candidates, return_index=True)
    signs = (
        _height(overhead[roof[owner]], points)
        - _height(triangles[road[owner]], points)
        - SHELTER_SEPARATION_M
    )
    low = np.full(len(road), np.inf)
    high = np.full(len(road), -np.inf)
    np.minimum.at(low, owner, signs)
    np.maximum.at(high, owner, signs)
    edges = np.r_[0, np.cumsum(np.bincount(owner, minlength=len(road)))]
    for cell in np.flatnonzero((low < 0) & (high > 0)):
        candidates[cell] = _above(
            candidates[cell], signs[edges[cell] : edges[cell + 1] - 1]
        )
    sheltered = high > 0
    return {
        face: shapely.union_all([cell for _, cell in cover])
        for face, cover in groupby(
            sorted(
                zip(road[sheltered], candidates[sheltered], strict=True),
                key=itemgetter(0),
            ),
            key=itemgetter(0),
        )
    }


def _pieces(geometries, triangles):
    values, parents = shapely.get_parts(geometries, return_index=True)
    areas = shapely.get_type_id(values) == shapely.GeometryType.POLYGON
    return project_triangles(values[areas], triangles[parents[areas]])


def _partition(draw, index, overhead):
    indices = np.asarray(draw.faces)
    if indices.shape[1] == 4:
        indices = terrain_triangles(indices)
    triangles = _faces(draw.vertices, indices)
    faces = shapely.polygons(triangles[:, :, :2])
    covered = _covers(faces, triangles, index, overhead)
    if not covered:
        yield draw, True
        return
    affected = np.fromiter(covered, dtype=int)
    preserved = np.ones(len(faces), dtype=bool)
    preserved[affected] = False
    if preserved.any():
        yield draw._replace(faces=indices[preserved]), True
    selected = indices[affected]
    fields = [triangles[affected]]
    blend_shape = np.shape(draw.blend)[1:]
    blend_columns = 0
    if draw.blend is not None:
        blend = np.asarray(draw.blend).reshape(len(draw.vertices), -1)
        blend_columns = blend.shape[1]
        fields.append(blend[selected])
    if draw.normals is not None:
        fields.append(np.asarray(draw.normals)[selected])
    source = np.concatenate(fields, axis=2) if len(fields) > 1 else fields[0]
    under = np.asarray(list(covered.values()))
    for cells, exposed in (
        (under, False),
        (shapely.difference(faces[affected], under), True),
    ):
        samples, faces = _pieces(cells, source)
        if not len(faces):
            continue
        blend = normals = None
        if blend_columns:
            blend = samples[:, 3 : 3 + blend_columns].reshape(len(samples), *blend_shape)
        if draw.normals is not None:
            normals = samples[:, -3:]
        yield draw._replace(
            vertices=samples[:, :3], faces=faces, blend=blend, normals=normals
        ), exposed


def rain_surfaces(surfaces, local, weather):
    rain = max(0.0, weather.rain_mm_h) if weather is not None else 0.0
    wetness = -expm1(-rain / RAIN_SCALE_MM_H)
    shelter = None
    for draw in surfaces:
        if not wetness or draw.material not in _PAVEMENT_RAIN or not len(draw.faces):
            yield draw._replace(pavement=PAVEMENT_DRY)
            continue
        darkening, _ = _PAVEMENT_RAIN[draw.material]
        response = (1 - darkening * wetness, wetness)
        if shelter is None:
            shelter = (
                _roofs(local)
                if _SHELTER_MATERIALS.intersection(local)
                else (None, None)
            )
        index, overhead = shelter
        if index is None:
            yield draw._replace(pavement=response)
            continue
        for part, exposed in _partition(draw, index, overhead):
            yield part._replace(pavement=response if exposed else PAVEMENT_DRY)
