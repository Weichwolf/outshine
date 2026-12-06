"""Expose surveyed ground inside mapped tidal water at the fitted stage."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.geometry.mesh_crop import clip_at_height
from outshine.geometry.polygons import polygons
from outshine.water.coastal_shoreline import ShorelineChange


def exposed_ground(values, valid, affine, stage):
    """Contour dry terrain between neighbouring valid survey samples."""
    from affine import Affine
    from rasterio.features import shapes

    # Samples sit at pixel centres. Each mesh cell requires all four corners.
    lattice = affine * Affine.translation(0.5, 0.5)
    dry = values > stage
    cells = valid[:-1, :-1] & valid[:-1, 1:] & valid[1:, 1:] & valid[1:, :-1]
    corners = np.stack((dry[:-1, :-1], dry[:-1, 1:], dry[1:, 1:], dry[1:, :-1]), axis=-1)
    full = cells & corners.all(axis=-1)
    parts = [
        shape(polygon)
        for polygon, _ in shapes(full.astype("uint8"), mask=full, transform=lattice)
    ]
    rows, columns = np.nonzero(cells & ~full & corners.any(axis=-1))
    if len(rows):
        rows = rows[:, None] + [0, 0, 1, 1]
        columns = columns[:, None] + [0, 1, 1, 0]
        x, y = lattice * (columns.ravel(), rows.ravel())
        points = np.column_stack((x, y, values[rows, columns].ravel()))
        faces = (4 * np.arange(len(rows))[:, None, None] + [[0, 1, 2], [0, 2, 3]]).reshape(-1, 3)
        faces = faces[(points[faces, 2] > stage).any(axis=1)]
        xyz, faces = clip_at_height(points, faces, stage, above=True)
        parts.extend(shapely.polygons(xyz[faces, :2]))
    return shapely.union_all(parts, grid_size=0.001)


def refine_tidal_exposure(source, bodies, survey, source_id, levels, vertical_datum):
    """Cut positive dry evidence from the identified marine envelope."""
    from pyproj import Transformer

    key = "ocean", str(source_id)
    stage = next(
        (row for row in levels if (row["water_class"], str(row["source_id"])) == key), None,
    )
    if stage is None or not vertical_datum or stage.get("vertical_datum") != vertical_datum:
        raise ValueError("tidal exposure requires a fitted stage in the survey's vertical datum")
    targets = [
        body for body in bodies if (body.water_class, body.source_id) == key
    ]
    if not targets or any(body.control is not None or body.profile is not None for body in targets):
        raise ValueError("tidal exposure requires an uncontrolled mapped ocean")
    if not survey.crs.is_projected or survey.crs.linear_units != "metre":
        raise ValueError("tidal exposure requires a survey grid in projected metres")
    project = Transformer.from_crs(survey.crs, 4326, always_xy=True).transform

    def local(x, y):
        return tuple(source.metric(*project(x, y)).T)

    level = targets[0].level + source.datum
    dry = exposed_ground(survey.values, survey.valid, survey.affine, level)
    exposed = shapely.transform(dry, local, interleaved=False)
    fitted, changes = [], []
    for body in bodies:
        if (body.water_class, body.source_id) != key or not exposed.intersects(body.footprint):
            fitted.append(body)
            continue
        clipped = body.footprint.difference(exposed)
        dry = body.footprint.difference(clipped)
        fitted.extend(replace(body, footprint=part) for part in polygons(clipped))
        if dry.area:
            changes.append(ShorelineChange(dry, shapely.Polygon()))
    return tuple(fitted), tuple(changes)
