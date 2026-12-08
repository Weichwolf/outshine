import numpy as np
import shapely

from .bridge_junctions import patch_mesh
from .heights import HeightBudget, fit_surface_heights
from .passage_pavement import MAXIMUM_GRADE
from .road_grade_contacts import TOLERANCE_M, pavement_edge_profile


def fit_pedestrian_apron(footprint, inside, outer, level, sidewalk, index, height):
    doorway, seam = shapely.LineString(inside), shapely.LineString(outer)
    profile = pavement_edge_profile(sidewalk, index, seam)
    if profile is None:
        return None
    reference = shapely.get_coordinates(profile, include_z=True)
    axis = (outer[1] - outer[0]) / seam.length
    door_axis = (inside[1] - inside[0]) / doorway.length
    door_normal = door_axis[::-1] * [-1, 1]
    seam_normal = axis[::-1] * [-1, 1]
    knots = (reference[:, :2] - outer[0]) @ axis

    def street_level(xy):
        return np.interp((xy - outer[0]) @ axis, knots, reference[:, 2])

    def prior(xy):
        from_door = np.abs((xy - inside[0]) @ door_normal)
        from_street = np.abs((xy - outer[0]) @ seam_normal)
        total = from_door + from_street
        mix = np.divide(from_door, total, out=np.zeros_like(total), where=total > 0)
        return level + mix * (street_level(xy) - level)

    panels = index.geometries[index.query(footprint, "intersects")]
    breaks = shapely.get_parts(
        shapely.intersection(shapely.boundary(panels), footprint)
    )
    initial = patch_mesh(footprint, prior, inside[0], 0.30, breaks=breaks)
    xy = initial.vertices[:, :2]
    points = shapely.points(xy)
    exterior = shapely.distance(points, seam)
    start = shapely.dwithin(points, doorway, TOLERANCE_M)
    finish = exterior <= TOLERANCE_M
    pins = {
        **{i: level for i in np.flatnonzero(start)},
        **{
            i: float(z)
            for i, z in zip(
                np.flatnonzero(finish), street_level(xy[finish]), strict=True
            )
        },
    }
    existing = height(xy)
    minimum = existing + 0.003 * np.clip(exterior / 0.30, 0, 1)
    ranges = {
        i: (float(z), float(max(z, initial.vertices[i, 2]) + 0.15))
        for i, z in enumerate(minimum)
        if np.isfinite(z) and i not in pins
    }
    if start.sum() < 2 or finish.sum() < 2 or (existing[start] > level + 2e-6).any():
        return None
    frame = np.broadcast_to(np.eye(2) / MAXIMUM_GRADE, (len(initial.triangles), 2, 2))
    return fit_surface_heights(
        initial,
        frame,
        budget=HeightBudget(time_limit_s=0.5),
        fixed=pins,
        ranges=ranges,
        area_weighted=True,
    ).mesh
