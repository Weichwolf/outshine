"""Check shoulder inlets and the free passage to the receiving water."""

from itertools import pairwise

import numpy as np
import shapely
from outshine.architecture.transport.bank_drains import DROP, HEIGHT, QUAD
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.terrain.mesh_drainage import floor_drainage


def _conduit(world, drain):
    # Check the aperture below and between the grate bars, including the
    # connection at the bend. Leave one millimetre at the invert and soffit.
    pit = drain.pit[QUAD] - [0, 0, DROP]
    base = drain.floor
    inner = pit + 1e-5 * (pit.mean(axis=1, keepdims=True) - pit)
    # Inset only the sides of the duct. Keep every joint and the outlet
    # in the sweep so that a wall exactly on a section is still detected.
    narrow = drain.bed + 1e-5 * (drain.bed.mean(axis=1, keepdims=True) - drain.bed)
    sections = np.vstack([np.vstack(pair)[QUAD] for pair in pairwise(narrow)])
    clear = (
        ClearanceCut(inner + [0, 0, 0.001], DROP - 0.022),
        ClearanceCut(sections + [0, 0, 0.001], HEIGHT - 0.002),
    )
    inlet = ClearanceCut(pit + [0, 0, 0.001], DROP + 0.01)
    bounds = shapely.MultiPoint(
        np.vstack((drain.pit, base.reshape(-1, 3)))[:, :2]
    ).bounds

    def key(face):
        return tuple(sorted(map(tuple, face)))

    missing = {key(face) for face in np.vstack((pit, base))}
    blocked = []
    lids = []
    for name, (v, f) in world.items():
        if not len(f):
            continue
        near = f[scan_window_faces(v, f, bounds)]
        if not len(near):
            continue
        if name == "retaining wall":
            missing.difference_update(map(key, v[near]))
        if any(c.intersects_surface(v, near) for c in clear):
            blocked.append(name)
        lids.extend(inlet.occupied_projections(v[near]))
    mouth = shapely.LineString(drain.bed[-1, :, :2])
    v, f = world["water"]
    wet = v[f[scan_window_faces(v, f, mouth.bounds)]]
    cells = shapely.polygons(wet[:, :, :2])
    below = shapely.intersects(cells, mouth)
    gap = None
    if below.any() and shapely.union_all(cells[below]).covers(mouth):
        gap = round(float(drain.bed[-1, 0, 2] - wet[below, :, 2].max()), 5)
    return {
        "missing_bed_faces": len(missing),
        "descending": bool((np.diff(drain.bed[:, :, 2], axis=0) < 0).all()),
        "length_m": round(shapely.LineString(drain.bed.mean(axis=1)).length, 4),
        "open_inlet_m2": round(
            drain.opening.difference(shapely.union_all(lids)).area, 6
        ),
        "fall_m": round(float(base[:, :, 2].max() - base[:, :, 2].min()), 5),
        "above_water_m": gap,
        "obstructions": sorted(blocked),
    }


def bank_drainage(world, ride):
    v, f = world[ride.material]
    floor = v[f[ride.bore_faces]]
    # Weld the new vertices shared by adjacent cut faces.
    points, faces = np.unique(
        floor.reshape(-1, 3).round(8), axis=0, return_inverse=True
    )
    outlets = shapely.union_all(
        [
            shapely.MultiPoint(ride.bore.points[[0, -1], :, :2].reshape(-1, 2)),
            *(drain.opening.boundary for drain in ride.drains),
        ]
    )
    ids = np.flatnonzero(shapely.dwithin(shapely.points(points[:, :2]), outlets, 1e-7))
    flow = floor_drainage(points, faces.reshape(-1, 3), ids)
    return {
        "max_static_depth_to_rim_or_seam_m": round(float(flow.depth.max()), 6)
        if np.isfinite(flow.depth).all()
        else None,
        "closed_minima": len(flow.sinks),
        "drains": [_conduit(world, d) for d in ride.drains],
    }
