"""Fit bridgehead terrain against the accepted full-width roadway contacts."""

import numpy as np
import shapely

from .bridge_junctions import BridgeJunction, patch_mesh
from .heights import HeightBudget, fit_surface_heights

BRIDGEHEAD_GRADE_M = 12.0
BRIDGEHEAD_CROSSFALL = 0.14
CONTACT_TOLERANCE_M = 2e-6
BRIDGEHEAD_SOIL_GRADE = 0.55


def _bridgehead(deck, anchor, extension, ground, protected, grade):
    ends = shapely.get_coordinates(anchor)
    centre = ends.mean(axis=0)
    width = anchor.length
    across = (ends[-1] - ends[0]) / width
    axis = np.asarray(extension.coords)
    forward = axis[-1] - axis[-2]
    forward /= np.linalg.norm(forward)
    frame = np.stack((forward, across))
    shoulder = 1.5 * width
    reach = 2 * BRIDGEHEAD_GRADE_M
    corners = [[-3, -shoulder], [reach, -shoulder], [reach, shoulder], [-3, shoulder]]
    footprint = shapely.Polygon(centre + np.asarray(corners) @ frame)
    if not protected.is_empty and footprint.intersection(protected).area > 1e-7:
        return None

    matches = shapely.dwithin(shapely.points(deck.vertices[:, :2]), anchor, 3e-6)
    seam = deck.vertices[matches]
    if len(seam) < 2:
        return None
    stations = (seam[:, :2] - centre) @ across
    order = np.argsort(stations)
    stations, height = stations[order], seam[order, 2]
    line = shapely.LineString(
        centre + np.r_[-shoulder, stations, shoulder][:, None] * across
    )
    raw = patch_mesh(footprint, ground.height, np.zeros(2), 1.25, breaks=(line,))
    xy = raw.vertices[:, :2]
    points = shapely.points(xy)
    outer = shapely.dwithin(points, footprint.boundary, CONTACT_TOLERANCE_M)
    join = shapely.dwithin(points, anchor, CONTACT_TOLERANCE_M)
    if join.sum() < 2:
        return None
    target = raw.vertices[:, 2].copy()
    target[join] = np.interp((xy[join] - centre) @ across, stations, height)
    pins = np.flatnonzero(outer | join)
    road = shapely.box(-0.001, -width / 2, BRIDGEHEAD_GRADE_M, width / 2)
    road = shapely.Polygon(centre + shapely.get_coordinates(road) @ frame)
    faces = shapely.polygons(xy[raw.triangles])
    frames = np.repeat((np.eye(2) / BRIDGEHEAD_SOIL_GRADE)[None], len(faces), axis=0)
    frames[shapely.intersects(faces, road)] = (
        frame / np.array([grade, BRIDGEHEAD_CROSSFALL])[:, None]
    )
    fitted = fit_surface_heights(
        raw,
        frames,
        fixed=dict(zip(pins, target[pins], strict=True)),
        area_weighted=True,
        budget=HeightBudget(time_limit_s=3.5),
    ).mesh
    return BridgeJunction(footprint, fitted) if fitted is not None else None


def fit_bridgeheads(top, anchors, extensions, ground, protected, grade):
    result = []
    for anchor, extension in zip(anchors, extensions, strict=True):
        apron = _bridgehead(top, anchor, extension, ground, protected, grade)
        if apron is None:
            return None
        protected = protected.union(apron.footprint)
        result.append(apron)
    return tuple(result)
